# SPDX-License-Identifier: MIT
"""DNS Manager: zones and records on the domain's DNS servers (the DNS server RPC, as samba-tool
and the Windows console use), signed with the administrator's Kerberos ticket."""
from __future__ import annotations

import ipaddress
import re

from . import AdminError, remote
from ..control_center.localization import _

TYPES = ("A", "AAAA", "CNAME", "PTR", "MX", "TXT", "SRV", "NS")
NAME = re.compile(r"(@|\*|[A-Za-z0-9_*]([A-Za-z0-9_.-]{0,251}[A-Za-z0-9_])?)")
HOST = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_.-]{0,251}[A-Za-z0-9_.])?")


def check_name(name):
    name = (name or "@").strip()
    if not NAME.fullmatch(name):
        raise AdminError(_("Record names are letters, digits, - _ and dots (@ for the zone itself)"))
    return name


def check_data(rtype, data):
    """The record data in samba-tool's text form, validated per type."""
    rtype, data = rtype.upper(), data.strip()
    if rtype not in TYPES:
        raise AdminError(_("Unsupported record type %s") % rtype)
    if any(ord(ch) < 32 for ch in data) or not data or len(data) > 1000:
        raise AdminError(_("The record data is required, on one line"))
    try:
        if rtype == "A":
            data = str(ipaddress.IPv4Address(data))
        elif rtype == "AAAA":
            data = str(ipaddress.IPv6Address(data))
        elif rtype in ("CNAME", "PTR", "NS"):
            if not HOST.fullmatch(data):
                raise ValueError
        elif rtype == "MX":
            host, priority = data.split()
            if not HOST.fullmatch(host) or not 0 <= int(priority) <= 65535:
                raise ValueError
        elif rtype == "SRV":
            host, port, priority, weight = data.split()
            if not HOST.fullmatch(host) or not all(0 <= int(v) <= 65535 for v in (port, priority, weight)):
                raise ValueError
    except ValueError as error:
        raise AdminError({"A": _("An IPv4 address is expected"), "AAAA": _("An IPv6 address is expected"),
                          "MX": _("Host and priority are expected (mail.example.com 10)"),
                          "SRV": _("Host, port, priority and weight are expected (dc01.example.com 389 0 100)")}.get(
                              rtype, _("A host name is expected"))) from error
    return data


ZONE = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_-]{0,62})(\.[A-Za-z0-9_]([A-Za-z0-9_-]{0,62}))*\.?")
UPDATES = {0: "none", 1: "nonsecure and secure", 2: "secure only"}


def check_zone(name):
    name = (name or "").strip().lower().rstrip(".")
    if not ZONE.fullmatch(name) or len(name) > 253:
        raise AdminError(_("A zone name is expected (for example example.com or 2.0.192.in-addr.arpa)"))
    return name


def reverse_zone(network):
    """192.0.2.0/24 → 2.0.192.in-addr.arpa (IPv4 on octet boundaries, IPv6 on nibble boundaries)."""
    try:
        net = ipaddress.ip_network(network.strip(), strict=True)
    except ValueError as error:
        raise AdminError(_("A network in CIDR form is expected (for example 192.0.2.0/24)")) from error
    if net.version == 4:
        if net.prefixlen not in (8, 16, 24):
            raise AdminError(_("IPv4 reverse zones use /8, /16 or /24"))
        octets = str(net.network_address).split(".")[: net.prefixlen // 8]
        return ".".join(reversed(octets)) + ".in-addr.arpa"
    if net.prefixlen % 4:
        raise AdminError(_("IPv6 reverse zones use a prefix length that is a multiple of 4"))
    nibbles = net.network_address.exploded.replace(":", "")[: net.prefixlen // 4]
    return ".".join(reversed(nibbles)) + ".ip6.arpa"


def record_text(rtype, record):
    """A record's data as text, in the form check_data takes."""
    data = record.data
    if rtype in ("A", "AAAA"):
        return str(data)
    if rtype in ("CNAME", "PTR", "NS"):
        return str(data.str if hasattr(data, "str") else data)
    if rtype == "MX":
        return f"{data.nameExchange.str} {data.wPreference}"
    if rtype == "SRV":
        return f"{data.nameTarget.str} {data.wPort} {data.wPriority} {data.wWeight}"
    if rtype == "TXT":
        return " ".join(f'"{s.str}"' for s in data.str)
    if rtype == "SOA":
        return f"{data.NamePrimaryServer.str} {data.ZoneAdministratorEmail.str} serial {data.dwSerialNo}"
    return "?"


class Dns:
    def __init__(self, conn, server):
        self.conn, self.server = conn, server

    @classmethod
    def connect(cls, server, lp, creds):
        from samba.dcerpc import dnsserver
        try:
            return cls(dnsserver.dnsserver(f"ncacn_ip_tcp:{server}[sign]", lp, creds), server)
        except RuntimeError as error:
            raise AdminError(_("Cannot reach the DNS server on %(server)s: %(error)s") % {"server": server, "error": error}) from error

    def _call(self, name, *args):
        try:
            return getattr(self.conn, name)(*args)
        except Exception as error:
            raise _mapped(error) from error

    def zones(self):
        from samba.dcerpc import dnsserver
        wanted = dnsserver.DNS_ZONE_REQUEST_PRIMARY | dnsserver.DNS_ZONE_REQUEST_FORWARD | dnsserver.DNS_ZONE_REQUEST_REVERSE
        _, result = self._call("DnssrvComplexOperation2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server,
                               None, "EnumZones", dnsserver.DNSSRV_TYPEID_DWORD, wanted)
        zones = []
        for zone in result.ZoneArray[: result.dwZoneCount]:
            name = zone.pszZoneName
            if name in ("..TrustAnchors", "RootDNSServers"):
                continue
            zones.append({"name": name, "reverse": name.endswith((".in-addr.arpa", ".ip6.arpa"))})
        return sorted(zones, key=lambda z: (z["reverse"], z["name"].lower()))

    def records(self, zone, name="@"):
        """Records at `name` and the names under it (one level), as the console's tree shows."""
        from samba.dcerpc import dnsp, dnsserver
        from samba import werror
        try:
            _, result = self.conn.DnssrvEnumRecords2(dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, zone,
                                                     name, None, dnsp.DNS_TYPE_ALL,
                                                     dnsserver.DNS_RPC_VIEW_AUTHORITY_DATA, None, None)
        except Exception as error:
            if getattr(error, "args", (None,))[0] == werror.WERR_DNS_ERROR_NAME_DOES_NOT_EXIST:
                return []
            raise _mapped(error) from error
        type_names = {getattr(dnsp, f"DNS_TYPE_{t}"): t for t in TYPES + ("SOA",)}
        rows = []
        for node in result.rec:
            owner = node.dnsNodeName.str or "@"
            for record in node.records:
                rtype = type_names.get(record.wType)
                if rtype is None:
                    continue
                rows.append({"name": owner if name == "@" else f"{owner}.{name}" if owner != "@" else name,
                             "type": rtype, "data": record_text(rtype, record), "ttl": record.dwTtlSeconds,
                             "static": record.dwTimeStamp == 0, "children": bool(node.dwChildCount)})
        return sorted(rows, key=lambda r: (r["name"] != name, r["name"].lower(), r["type"]))

    def _buffer(self, rtype, data):
        from samba.netcmd.dns import data_to_dns_record, dns_type_flag
        from samba.dcerpc import dnsserver
        buffer = dnsserver.DNS_RPC_RECORD_BUF()
        try:
            buffer.rec = data_to_dns_record(dns_type_flag(rtype), check_data(rtype, data))
        except AdminError:
            raise
        except Exception as error:
            raise AdminError(_("Invalid record data: %s") % error) from error
        return buffer

    def add(self, zone, name, rtype, data):
        from samba.dcerpc import dnsserver
        self._call("DnssrvUpdateRecord2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, zone,
                   check_name(name), self._buffer(rtype, data), None)

    def delete(self, zone, name, rtype, data):
        from samba.dcerpc import dnsserver
        self._call("DnssrvUpdateRecord2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, zone,
                   check_name(name), None, self._buffer(rtype, data))

    def update(self, zone, name, rtype, old_data, new_data):
        from samba.dcerpc import dnsserver
        self._call("DnssrvUpdateRecord2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, zone,
                   check_name(name), self._buffer(rtype, new_data), self._buffer(rtype, old_data))


    # Zones
    def zone_info(self, zone):
        from samba.dcerpc import dnsserver
        _type, info = self._call("DnssrvQuery2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, zone, "ZoneInfo")
        return {"zone": zone, "updates": UPDATES.get(info.fAllowUpdate, str(info.fAllowUpdate)),
                "aging": bool(info.fAging), "no_refresh_hours": info.dwNoRefreshInterval,
                "refresh_hours": info.dwRefreshInterval, "ad_integrated": bool(getattr(info, "fUseDatabase", 1)),
                "partition": getattr(info, "pszDpFqdn", "") or ""}

    def create_zone(self, zone, forest=False):
        from samba.dcerpc import dnsp, dnsserver
        info = dnsserver.DNS_RPC_ZONE_CREATE_INFO_LONGHORN()
        info.pszZoneName = check_zone(zone)
        info.dwZoneType = dnsp.DNS_ZONE_TYPE_PRIMARY
        info.fAging = 0
        info.fDsIntegrated = 1
        info.fLoadExisting = 1
        info.dwDpFlags = dnsserver.DNS_DP_FOREST_DEFAULT if forest else dnsserver.DNS_DP_DOMAIN_DEFAULT
        self._call("DnssrvOperation2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, None, 0, "ZoneCreate",
                   dnsserver.DNSSRV_TYPEID_ZONE_CREATE, info)

    def delete_zone(self, zone):
        from samba.dcerpc import dnsserver
        self._call("DnssrvOperation2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, check_zone(zone), 0,
                   "DeleteZoneFromDs", dnsserver.DNSSRV_TYPEID_NULL, None)

    def set_zone_option(self, zone, option, value):
        """option: AllowUpdate (0 none, 1 nonsecure and secure, 2 secure only), Aging (0/1),
        NoRefreshInterval / RefreshInterval (hours)."""
        from samba.dcerpc import dnsserver
        limits = {"AllowUpdate": (0, 2), "Aging": (0, 1), "NoRefreshInterval": (0, 8760), "RefreshInterval": (0, 8760)}
        if option not in limits or not limits[option][0] <= int(value) <= limits[option][1]:
            raise AdminError(_("Unsupported zone option"))
        param = dnsserver.DNS_RPC_NAME_AND_PARAM()
        param.pszNodeName = option
        param.dwParam = int(value)
        self._call("DnssrvOperation2", dnsserver.DNS_CLIENT_VERSION_LONGHORN, 0, self.server, check_zone(zone), 0,
                   "ResetDwordProperty", dnsserver.DNSSRV_TYPEID_NAME_AND_PARAM, param)


class DnsServerSettings(remote.Remote):
    """Server-wide settings the record RPC does not cover, through the DnsServer module (Windows DNS)."""
    MODULE = "DnsServer"
    SCRIPTS = {
        "forwarders": """  $f = Get-DnsServerForwarder
  [pscustomobject]@{ addresses = @($f.IPAddress | ForEach-Object { $_.IPAddressToString }); timeout = [int]$f.Timeout;
    root_hints = [bool]$f.UseRootHint } | ConvertTo-Json -Depth 3 -Compress""",
        "set_forwarders": """  if ($a.addresses.Count -gt 0) { Set-DnsServerForwarder -IPAddress $a.addresses -UseRootHint $a.root_hints }
  else { Get-DnsServerForwarder | Remove-DnsServerForwarder -Force -ErrorAction SilentlyContinue; Set-DnsServerForwarder -UseRootHint $a.root_hints }
  '[]'""",
        "conditional": """  @(Get-DnsServerZone | Where-Object { $_.ZoneType -eq 'Forwarder' } | ForEach-Object {
    [pscustomobject]@{ zone = $_.ZoneName; addresses = @($_.MasterServers | ForEach-Object { $_.IPAddressToString });
      ad_integrated = [bool]$_.IsDsIntegrated; scope = [string]$_.ReplicationScope }
  }) | ConvertTo-Json -Depth 3 -Compress""",
        "add_conditional": """  if ($a.replicate) { Add-DnsServerConditionalForwarderZone -Name $a.zone -MasterServers $a.addresses -ReplicationScope Domain }
  else { Add-DnsServerConditionalForwarderZone -Name $a.zone -MasterServers $a.addresses }
  '[]'""",
        "remove_conditional": """  $z = Get-DnsServerZone -Name $a.zone
  if ($z.ZoneType -ne 'Forwarder') { throw 'Not a conditional forwarder' }
  Remove-DnsServerZone -Name $a.zone -Force
  '[]'""",
        "scavenging": """  $s = Get-DnsServerScavenging
  [pscustomobject]@{ enabled = [bool]$s.ScavengingState; interval_hours = [int]$s.ScavengingInterval.TotalHours;
    last = if ($s.LastScavengeTime) { $s.LastScavengeTime.ToString('s') } else { '' } } | ConvertTo-Json -Compress""",
        "set_scavenging": """  if ($a.enabled) { Set-DnsServerScavenging -ScavengingState $true -ScavengingInterval ([TimeSpan]::FromHours($a.hours)) }
  else { Set-DnsServerScavenging -ScavengingState $false }
  '[]'""",
        "scavenge_now": """  Start-DnsServerScavenging -Force
  '[]'""",
        "clear_cache": """  Clear-DnsServerCache -Force
  '[]'""",
    }

    def forwarders(self):
        result = self._run("forwarders")
        return result[0] if result else {"addresses": [], "timeout": 3, "root_hints": True}

    def set_forwarders(self, addresses, root_hints=True):
        self._run("set_forwarders", addresses=[remote.address(a) for a in addresses if a.strip()], root_hints=bool(root_hints))

    def conditional_forwarders(self):
        return self._run("conditional")

    def add_conditional_forwarder(self, zone, addresses, replicate=True):
        addresses = [remote.address(a) for a in addresses if a.strip()]
        if not addresses:
            raise AdminError(_("At least one server address is required"))
        self._run("add_conditional", zone=check_zone(zone), addresses=addresses, replicate=bool(replicate))

    def remove_conditional_forwarder(self, zone):
        self._run("remove_conditional", zone=check_zone(zone))

    def scavenging(self):
        result = self._run("scavenging")
        return result[0] if result else {"enabled": False, "interval_hours": 168, "last": ""}

    def set_scavenging(self, enabled, hours=168):
        hours = int(hours)
        if not 1 <= hours <= 8760:
            raise AdminError(_("The interval goes from 1 to 8760 hours"))
        self._run("set_scavenging", enabled=bool(enabled), hours=hours)

    def scavenge_now(self):
        self._run("scavenge_now")

    def clear_cache(self):
        self._run("clear_cache")


def _mapped(error):
    from samba import werror
    code = error.args[0] if getattr(error, "args", None) else None
    messages = {werror.WERR_ACCESS_DENIED: _("Access denied: this account may not change DNS"),
                werror.WERR_DNS_ERROR_RECORD_ALREADY_EXISTS: _("The record already exists"),
                werror.WERR_DNS_ERROR_RECORD_DOES_NOT_EXIST: _("The record does not exist"),
                werror.WERR_DNS_ERROR_NAME_DOES_NOT_EXIST: _("No records with that name"),
                werror.WERR_DNS_ERROR_ZONE_DOES_NOT_EXIST: _("The zone does not exist")}
    return AdminError(messages.get(code) or _("DNS server error: %s") % error)
