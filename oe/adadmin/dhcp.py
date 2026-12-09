# SPDX-License-Identifier: MIT
"""DHCP: Windows DHCP servers through WinRM with Kerberos (no Linux client exists for the DHCP
management RPC). Each operation is a fixed PowerShell script of the DhcpServer module, the one the
DHCP console uses; the values travel as JSON in a base64 literal, never as script text, and the
answer comes back as JSON. WinRM over HTTP with Kerberos encrypts the messages (pywinrm's
message encryption), so nothing crosses the network in clear.
"""
from __future__ import annotations

import ipaddress
import re

from . import AdminError, remote
from ..control_center.localization import _
from .directory import all_values, check_value

HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
MAC = re.compile(r"[0-9a-f]{12}")


SCRIPTS = {
    "scopes": """  $stats = @{}
  Get-DhcpServerv4ScopeStatistics | ForEach-Object { $stats[$_.ScopeId.IPAddressToString] = $_ }
  @(Get-DhcpServerv4Scope | ForEach-Object {
    $s = $stats[$_.ScopeId.IPAddressToString]
    [pscustomobject]@{ scope = $_.ScopeId.IPAddressToString; mask = $_.SubnetMask.IPAddressToString; name = $_.Name;
      state = [string]$_.State; start = $_.StartRange.IPAddressToString; end = $_.EndRange.IPAddressToString;
      lease = $_.LeaseDuration.ToString(); description = $_.Description;
      free = [int]$s.Free; used = [int]$s.InUse; percent = [double]$s.PercentageInUse }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "leases": """  @(Get-DhcpServerv4Lease -ScopeId $a.scope | ForEach-Object {
    [pscustomobject]@{ ip = $_.IPAddress.IPAddressToString; mac = $_.ClientId; host = $_.HostName;
      state = [string]$_.AddressState; expires = if ($_.LeaseExpiryTime) { $_.LeaseExpiryTime.ToString('s') } else { '' } }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "reservations": """  @(Get-DhcpServerv4Reservation -ScopeId $a.scope | ForEach-Object {
    [pscustomobject]@{ ip = $_.IPAddress.IPAddressToString; mac = $_.ClientId; name = $_.Name;
      description = $_.Description; type = [string]$_.Type }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "exclusions": """  @(Get-DhcpServerv4ExclusionRange -ScopeId $a.scope | ForEach-Object {
    [pscustomobject]@{ start = $_.StartRange.IPAddressToString; end = $_.EndRange.IPAddressToString }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "options": """  @(Get-DhcpServerv4OptionValue -ScopeId $a.scope -All | ForEach-Object {
    [pscustomobject]@{ id = $_.OptionId; name = $_.Name; value = ($_.Value -join ', ') }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "add_reservation": """  Add-DhcpServerv4Reservation -ScopeId $a.scope -IPAddress $a.ip -ClientId $a.mac -Name $a.name -Description $a.description
  '[]'""",
    "remove_reservation": """  Remove-DhcpServerv4Reservation -ScopeId $a.scope -IPAddress $a.ip
  '[]'""",
    "reserve_lease": """  Get-DhcpServerv4Lease -IPAddress $a.ip | Add-DhcpServerv4Reservation
  '[]'""",
    "remove_lease": """  Remove-DhcpServerv4Lease -IPAddress $a.ip
  '[]'""",
    "add_exclusion": """  Add-DhcpServerv4ExclusionRange -ScopeId $a.scope -StartRange $a.start -EndRange $a.end
  '[]'""",
    "remove_exclusion": """  Remove-DhcpServerv4ExclusionRange -ScopeId $a.scope -StartRange $a.start -EndRange $a.end
  '[]'""",
    "scope_state": """  Set-DhcpServerv4Scope -ScopeId $a.scope -State $a.state
  '[]'""",
    "add_scope": """  Add-DhcpServerv4Scope -Name $a.name -StartRange $a.start -EndRange $a.end -SubnetMask $a.mask `
    -LeaseDuration ([TimeSpan]::FromHours($a.hours)) -Description $a.description -State InActive
  '[]'""",
    "set_scope": """  Set-DhcpServerv4Scope -ScopeId $a.scope -Name $a.name -Description $a.description `
    -StartRange $a.start -EndRange $a.end -LeaseDuration ([TimeSpan]::FromHours($a.hours))
  '[]'""",
    "remove_scope": """  Remove-DhcpServerv4Scope -ScopeId $a.scope -Force
  '[]'""",
    "server_options": """  @(Get-DhcpServerv4OptionValue -All | ForEach-Object {
    [pscustomobject]@{ id = $_.OptionId; name = $_.Name; value = ($_.Value -join ', ') }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "set_option": """  $p = @{ OptionId = [int]$a.id; Value = [string[]]$a.values }
  if ($a.scope) { $p.ScopeId = $a.scope }
  Set-DhcpServerv4OptionValue @p
  '[]'""",
    "remove_option": """  $p = @{ OptionId = [int]$a.id }
  if ($a.scope) { $p.ScopeId = $a.scope }
  Remove-DhcpServerv4OptionValue @p
  '[]'""",
    "failover": """  @(Get-DhcpServerv4Failover -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ name = $_.Name; partner = $_.PartnerServer; mode = [string]$_.Mode; state = [string]$_.State;
      scopes = @($_.ScopeId | ForEach-Object { $_.IPAddressToString }) }
  }) | ConvertTo-Json -Depth 3 -Compress""",
    "statistics": """  $s = Get-DhcpServerv4Statistics
  [pscustomobject]@{ scopes = [int]$s.TotalScopes; addresses = [int]$s.TotalAddresses; in_use = [int]$s.AddressesInUse;
    available = [int]$s.AddressesAvailable; percent = [double]$s.PercentageInUse; discovers = [int]$s.Discovers;
    offers = [int]$s.Offers; requests = [int]$s.Requests; acks = [int]$s.Acks; naks = [int]$s.Naks;
    declines = [int]$s.Declines; releases = [int]$s.Releases;
    started = if ($s.ServerStartTime) { $s.ServerStartTime.ToString('s') } else { '' } } | ConvertTo-Json -Compress""",
}

# Options the scope/server options dialog sets: id → (name, kind) where kind is ips|text
OPTIONS = {3: ("Router", "ips"), 6: ("DNS Servers", "ips"), 15: ("DNS Domain Name", "text"),
           42: ("NTP Servers", "ips"), 44: ("WINS/NBNS Servers", "ips"), 66: ("Boot Server Host Name", "text"),
           67: ("Bootfile Name", "text"), 119: ("DNS Domain Search List", "text")}


def script(operation, arguments):
    return remote.script(Dhcp.MODULE, SCRIPTS[operation], arguments)


def ip(value):
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError as error:
        raise AdminError(_("An IPv4 address is expected")) from error


def mac(value):
    clean = re.sub(r"[\s:.-]", "", value.strip().lower())
    if not MAC.fullmatch(clean):
        raise AdminError(_("A MAC address is expected (for example 00-15-5d-01-02-03)"))
    return "-".join(clean[i:i + 2] for i in range(0, 12, 2))


def server_names(entries):
    """Authorized DHCP servers from CN=NetServices: child objects and DhcpRoot's dhcpServers values
    ("i10.0.0.5$rcn=dhcp01.example.com$..."), as host names."""
    names = []
    for entry in entries:
        name = all_values(entry, "name")
        if name and name[0].lower() != "dhcproot" and HOST.fullmatch(name[0]):
            names.append(name[0].lower())
        for value in all_values(entry, "dhcpServers"):
            match = re.search(r"\$rcn=([^$]+)\$", value)
            if match and HOST.fullmatch(match.group(1)):
                names.append(match.group(1).lower())
    return sorted(set(names))


def discover(directory):
    """Servers authorized in AD (needs only read access to the configuration partition)."""
    config = str(directory.db.get_config_basedn())
    found = directory._search(f"CN=NetServices,CN=Services,{config}", "one", "(objectClass=dHCPClass)",
                              ["name", "dhcpServers"])
    return server_names(found)


class Dhcp(remote.Remote):
    MODULE = "DhcpServer"

    def __init__(self, server, runner=None):
        if not HOST.fullmatch(server or ""):
            raise AdminError(_("Unexpected DHCP server name"))
        super().__init__(server, runner)

    def scopes(self):
        return self._run("scopes")

    def leases(self, scope):
        return self._run("leases", scope=ip(scope))

    def reservations(self, scope):
        return self._run("reservations", scope=ip(scope))

    def exclusions(self, scope):
        return self._run("exclusions", scope=ip(scope))

    def options(self, scope):
        return self._run("options", scope=ip(scope))

    def add_reservation(self, scope, address, hardware, name, description=""):
        name = check_value(name)
        if not name:
            raise AdminError(_("The reservation needs a name"))
        self._run("add_reservation", scope=ip(scope), ip=ip(address), mac=mac(hardware), name=name,
                  description=check_value(description))

    def remove_reservation(self, scope, address):
        self._run("remove_reservation", scope=ip(scope), ip=ip(address))

    def reserve_lease(self, address):
        self._run("reserve_lease", ip=ip(address))

    def remove_lease(self, address):
        self._run("remove_lease", ip=ip(address))

    def add_exclusion(self, scope, start, end):
        self._run("add_exclusion", scope=ip(scope), start=ip(start), end=ip(end))

    def remove_exclusion(self, scope, start, end):
        self._run("remove_exclusion", scope=ip(scope), start=ip(start), end=ip(end))

    def set_scope_active(self, scope, active):
        self._run("scope_state", scope=ip(scope), state="Active" if active else "InActive")

    # Scopes
    def add_scope(self, name, start, end, mask, hours=192, description=""):
        name = check_value(name)
        if not name:
            raise AdminError(_("The scope needs a name"))
        start, end, mask = ip(start), ip(end), ip(mask)
        try:
            network = ipaddress.IPv4Network(f"{start}/{mask}", strict=False)
        except ValueError as error:
            raise AdminError(_("The subnet mask is not valid")) from error
        if ipaddress.IPv4Address(end) not in network or ipaddress.IPv4Address(start) > ipaddress.IPv4Address(end):
            raise AdminError(_("The range must be inside one subnet, start before end"))
        self._run("add_scope", name=name, start=start, end=end, mask=mask, hours=lease_hours(hours),
                  description=check_value(description))

    def set_scope(self, scope, name, start, end, hours, description=""):
        self._run("set_scope", scope=ip(scope), name=check_value(name), start=ip(start), end=ip(end),
                  hours=lease_hours(hours), description=check_value(description))

    def remove_scope(self, scope):
        self._run("remove_scope", scope=ip(scope))

    # Options (scope = None: server options)
    def server_options(self):
        return self._run("server_options")

    def set_option(self, option, value, scope=None):
        option = int(option)
        if option not in OPTIONS:
            raise AdminError(_("Unsupported option"))
        kind = OPTIONS[option][1]
        if kind == "ips":
            values = [ip(v) for v in re.split(r"[\s,;]+", value or "") if v]
        else:
            values = [check_value(v) for v in re.split(r"[\s,;]+", value or "") if v] if option == 119 else [check_value(value)]
        if not values or not values[0]:
            raise AdminError(_("The option needs a value"))
        self._run("set_option", id=option, values=values, scope=ip(scope) if scope else "")

    def remove_option(self, option, scope=None):
        self._run("remove_option", id=int(option), scope=ip(scope) if scope else "")

    def failover(self):
        return self._run("failover")

    def statistics(self):
        result = self._run("statistics")
        return result[0] if result else {}


def lease_hours(value):
    try:
        hours = int(value)
    except (TypeError, ValueError) as error:
        raise AdminError(_("The lease duration is a number of hours")) from error
    if not 1 <= hours <= 24 * 999:
        raise AdminError(_("The lease duration goes from 1 hour to 999 days"))
    return hours


Dhcp.SCRIPTS = SCRIPTS
_clean = remote.clean
