# SPDX-License-Identifier: MIT
"""Windows servers through WinRM with Kerberos, for the consoles that have no Linux client protocol
(DHCP, DNS server settings, certificate authority, DFS, file shares).

Each operation is a fixed PowerShell script of the module the Windows console itself uses; the values
travel as JSON in a base64 literal, never as script text, and the answer comes back as JSON. WinRM over
HTTP with Kerberos encrypts the messages (pywinrm's message encryption), so nothing crosses the network
in clear. No password is involved: the administrator's Kerberos ticket authenticates.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import re

from . import AdminError
from ..control_center.localization import _
from .directory import check_value

HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")

PROLOGUE = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$a = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{args}')) | ConvertFrom-Json
try {{
{imports}{body}
}} catch {{ [Console]::Error.WriteLine($_.Exception.Message); exit 1 }}
"""


def script(module, body, arguments):
    encoded = base64.b64encode(json.dumps(arguments).encode("utf-8")).decode("ascii")
    imports = "".join(f"  Import-Module {name}\n" for name in (module.split() if module else []))
    return PROLOGUE.format(args=encoded, imports=imports, body=body)


def host(value):
    value = (value or "").strip().lower()
    if not HOST.fullmatch(value):
        raise AdminError(_("A host name is expected"))
    return value


def ipv4(value):
    try:
        return str(ipaddress.IPv4Address((value or "").strip()))
    except ValueError as error:
        raise AdminError(_("An IPv4 address is expected")) from error


def address(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError as error:
        raise AdminError(_("An IP address is expected")) from error


def text(value, required=False, what=None):
    value = check_value(value or "")
    if required and not value:
        raise AdminError(_("%s is required") % (what or _("The value")))
    return value


def unc(value):
    r"""\\server\share[\path] with ordinary characters only."""
    value = (value or "").strip()
    if not re.fullmatch(r"\\\\[A-Za-z0-9.-]+\\[^\\/:*?\"<>|\x00-\x1f]+(\\[^\\/:*?\"<>|\x00-\x1f]+)*", value):
        raise AdminError(_(r"A network path is expected (\\server\share\folder)"))
    return value


def local_path(value):
    r"""C:\folder[\sub] on the server."""
    value = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z]:\\([^\\/:*?\"<>|\x00-\x1f]+\\?)*", value):
        raise AdminError(_(r"A folder on the server is expected (for example D:\Shares\Office)"))
    return value


class Remote:
    """One Windows server; subclasses give MODULE and SCRIPTS."""
    MODULE = ""
    SCRIPTS: dict = {}

    def __init__(self, server, runner=None):
        if not HOST.fullmatch(server or ""):
            raise AdminError(_("Unexpected server name"))
        self.server = server
        self.runner = runner or self._winrm

    def _winrm(self, text):
        try:
            import winrm
            import winrm.transport
        except ImportError as error:
            raise AdminError(_("Remote management needs python-pywinrm and python-pykerberos")) from error
        # pywinrm uses its own copy of requests-kerberos, which needs the "kerberos" module (python-pykerberos)
        if not getattr(winrm.transport, "HAVE_KERBEROS", False):
            raise AdminError(_("Remote management needs python-pywinrm and python-pykerberos"))
        session = winrm.Session(f"http://{self.server}:5985/wsman", auth=(None, None), transport="kerberos",
                                message_encryption="always", server_cert_validation="validate")
        try:
            result = session.run_ps(text)
        except Exception as error:
            raise AdminError(_("WinRM on %(server)s: %(error)s") % {"server": self.server, "error": error}) from error
        if result.status_code != 0:
            raw = result.std_err.decode("utf-8", "replace")
            lines = [line for line in raw.splitlines() if line.strip() and not line.startswith("#< CLIXML")]
            raise AdminError(clean(lines[0] if lines else _("PowerShell failed on %s") % self.server))
        return result.std_out.decode("utf-8", "replace")

    def script(self, operation, arguments):
        return script(self.MODULE, self.SCRIPTS[operation], arguments)

    def _run(self, operation, **arguments):
        out = self.runner(self.script(operation, arguments)).strip()
        if not out:
            return []
        try:
            value = json.loads(out)
        except json.JSONDecodeError as error:
            raise AdminError(_("Unexpected answer from %s") % self.server) from error
        return value if isinstance(value, list) else [value]


def clean(text):
    """PowerShell CLIXML error text → one readable line."""
    text = re.sub(r"<[^>]+>", " ", text).replace("_x000D__x000A_", " ")
    return re.sub(r"\s+", " ", text).strip()[:300]
