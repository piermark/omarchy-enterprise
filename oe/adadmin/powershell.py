# SPDX-License-Identifier: MIT
"""PowerShell console: commands and scripts run on a Windows server through WinRM with Kerberos.

The administrator's Kerberos ticket authenticates (no password); WinRM message encryption protects the
traffic. Each run is a new PowerShell session on the server: variables do not survive between runs,
a multi-line script runs as a whole. The text typed travels base64-encoded and becomes a script block
on the server, so quotes and braces in it cannot break the wrapper. Output and errors come back as text
(Out-String), like a console window. Nothing typed is written to the operations log or to disk: the log
records only that a script ran on which server, and whether it succeeded.
"""
from __future__ import annotations

import base64
import re

from . import AdminError
from ..control_center.localization import _
from .remote import HOST

MAX_SCRIPT = 64 * 1024
MAX_FILE = 256 * 1024
MAX_OUTPUT = 2 * 1024 * 1024
WIDTH = 160
TIMEOUT = 300

WRAPPER = """$ProgressPreference = 'SilentlyContinue'
$code = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{script}'))
try {{
  & ([ScriptBlock]::Create($code)) *>&1 | Out-String -Width {width} -Stream | ForEach-Object {{ $_.TrimEnd() }}
}} catch {{
  [Console]::Error.WriteLine(($_ | Out-String -Width {width}).Trim())
  exit 1
}}
if (-not $?) {{ exit 1 }}
"""

# Ready-made commands for the snippet menu: (label, script)
SNIPPETS = (
    (_("Domain controllers"), "Get-ADDomainController -Filter * | Select-Object Name, Site, IPv4Address, OperatingSystem, IsGlobalCatalog | Format-Table -AutoSize"),
    (_("Replication summary"), "repadmin /replsummary"),
    (_("Replication failures"), "Get-ADReplicationFailure -Target (Get-ADDomain).DNSRoot -Scope Domain | Format-Table -AutoSize"),
    (_("Domain controller health (dcdiag)"), "dcdiag /q"),
    (_("FSMO role holders"), "netdom query fsmo"),
    (_("Locked-out accounts"), "Search-ADAccount -LockedOut | Select-Object Name, SamAccountName, LastLogonDate | Format-Table -AutoSize"),
    (_("Accounts inactive for 90 days"), "Search-ADAccount -AccountInactive -TimeSpan 90.00:00:00 -UsersOnly | Select-Object Name, SamAccountName, LastLogonDate | Sort-Object LastLogonDate | Format-Table -AutoSize"),
    (_("Passwords expiring in 14 days"), "Get-ADUser -Filter {Enabled -eq $true -and PasswordNeverExpires -eq $false} -Properties msDS-UserPasswordExpiryTimeComputed | Where-Object { $_.'msDS-UserPasswordExpiryTimeComputed' -gt 0 -and [DateTime]::FromFileTime($_.'msDS-UserPasswordExpiryTimeComputed') -lt (Get-Date).AddDays(14) } | Select-Object Name, SamAccountName, @{n='Expires';e={[DateTime]::FromFileTime($_.'msDS-UserPasswordExpiryTimeComputed')}} | Format-Table -AutoSize"),
    (_("Computers by operating system"), "Get-ADComputer -Filter * -Properties OperatingSystem | Group-Object OperatingSystem | Sort-Object Count -Descending | Select-Object Count, Name | Format-Table -AutoSize"),
    (_("Group Policy objects"), "Get-GPO -All | Select-Object DisplayName, GpoStatus, ModificationTime | Sort-Object DisplayName | Format-Table -AutoSize"),
    (_("DHCP scopes"), "Get-DhcpServerv4Scope | Format-Table -AutoSize"),
    (_("Services that are stopped but automatic"), "Get-CimInstance Win32_Service -Filter \"StartMode='Auto' AND State<>'Running'\" | Select-Object Name, DisplayName, State | Format-Table -AutoSize"),
    (_("Free disk space"), "Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{n='Used (GB)';e={[math]::Round($_.Used/1GB,1)}}, @{n='Free (GB)';e={[math]::Round($_.Free/1GB,1)}} | Format-Table -AutoSize"),
    (_("Last restart"), "Get-CimInstance Win32_OperatingSystem | Select-Object CSName, Caption, LastBootUpTime | Format-List"),
)


def wrap(text, width=WIDTH):
    if not text.strip():
        raise AdminError(_("Type a command"))
    if len(text.encode("utf-8")) > MAX_SCRIPT:
        raise AdminError(_("The script is too long (at most 64 KiB)"))
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    return WRAPPER.format(script=encoded, width=width)


def clixml_text(raw):
    """Error stream of powershell.exe (CLIXML) → plain lines."""
    if "#< CLIXML" not in raw:
        return raw.strip()
    parts = re.findall(r'<S S="Error">(.*?)</S>', raw, re.S)
    text = "".join(parts) if parts else re.sub(r"<[^>]+>", "", raw.replace("#< CLIXML", ""))
    text = text.replace("_x000D__x000A_", "\n").replace("_x000A_", "\n")
    text = re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), text)
    for entity, char in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
        text = text.replace(entity, char)
    return text.strip()


class Console:
    """One Windows server; run(text) → {"output", "errors", "ok"}."""

    def __init__(self, server, runner=None):
        if not HOST.fullmatch(server or ""):
            raise AdminError(_("Unexpected server name"))
        self.server = server
        self.runner = runner or self._winrm

    def _winrm(self, script):
        try:
            import winrm
            import winrm.transport
        except ImportError as error:
            raise AdminError(_("Remote management needs python-pywinrm and python-pykerberos")) from error
        if not getattr(winrm.transport, "HAVE_KERBEROS", False):
            raise AdminError(_("Remote management needs python-pywinrm and python-pykerberos"))
        session = winrm.Session(f"http://{self.server}:5985/wsman", auth=(None, None), transport="kerberos",
                                message_encryption="always", server_cert_validation="validate",
                                operation_timeout_sec=TIMEOUT, read_timeout_sec=TIMEOUT + 10)
        try:
            result = session.run_ps(script)
        except Exception as error:
            raise AdminError(_("WinRM on %(server)s: %(error)s") % {"server": self.server, "error": error}) from error
        return result.status_code, result.std_out, result.std_err

    def run(self, text):
        status, out, err = self.runner(wrap(text))
        output = out.decode("utf-8", "replace")[:MAX_OUTPUT].rstrip()
        errors = clixml_text(err.decode("utf-8", "replace"))[:MAX_OUTPUT]
        # A failing script is a normal console result (shown in red), not an exception
        return {"output": output, "errors": errors, "ok": status == 0}


def computers(directory):
    """Windows computers (servers and PCs) that are enabled and have a DNS name, for the target list."""
    from .directory import first
    found = directory._search(directory.base, "sub",
                              "(&(objectClass=computer)(operatingSystem=Windows*)(dNSHostName=*)"
                              "(!(userAccountControl:1.2.840.113556.1.4.803:=2)))", ["dNSHostName", "operatingSystem"])
    out = {}
    for m in found:
        name = first(m, "dNSHostName").lower()
        if HOST.fullmatch(name):
            out[name] = "Server" in first(m, "operatingSystem")
    return sorted(out, key=lambda n: (not out[n], n))  # servers first
