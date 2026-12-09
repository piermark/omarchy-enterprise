# SPDX-License-Identifier: MIT
"""Group Policy Management: GPOs, their links, status, inheritance and registry-based settings
(Administrative Templates values). Creating, deleting, linking and editing settings go through
samba-tool gpo (LDAP + the SYSVOL share over SMB), with the administrator's Kerberos ticket and
nothing else: no password is ever passed."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

import ldb

from . import AdminError
from ..control_center.localization import _
from .directory import all_values, check_value, filetime, first

GUID = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
REG_TYPES = ("REG_SZ", "REG_EXPAND_SZ", "REG_DWORD", "REG_QWORD", "REG_MULTI_SZ")
STATUS = {"enabled": 0, "user settings disabled": 1, "computer settings disabled": 2, "all settings disabled": 3}
KEY = re.compile(r"[^\\\x00-\x1f][^\x00-\x1f]{0,254}")

LINK = re.compile(r"\[LDAP://([^;\]]+);(\d+)\]", re.I)


def parse_links(gplink):
    """gPLink "[LDAP://cn={GUID},cn=policies,...;0][...]" → [(gpo dn, enabled, enforced)] in link order."""
    links = []
    for dn, options in LINK.findall(gplink or ""):
        options = int(options)
        links.append((dn, not options & 1, bool(options & 2)))
    return links


def gpo_status(flags):
    return {0: "enabled", 1: "user settings disabled", 2: "computer settings disabled", 3: "all settings disabled"}.get(
        int(flags or 0), "enabled")


def policies(directory):
    base = f"CN=Policies,CN=System,{directory.base}"
    found = directory._search(base, "one", "(objectClass=groupPolicyContainer)",
                              ["displayName", "name", "flags", "versionNumber", "whenChanged", "gPCFileSysPath"])
    gpos = {}
    for message in found:
        version = int(first(message, "versionNumber", "0"))
        gpos[str(message.dn).lower()] = {
            "dn": str(message.dn), "name": first(message, "displayName") or first(message, "name"),
            "guid": first(message, "name"), "status": gpo_status(first(message, "flags", "0")),
            "user_version": version >> 16, "computer_version": version & 0xFFFF,
            "changed": first(message, "whenChanged"), "links": []}
    linked = directory._search(directory.base, "sub", "(gPLink=*)", ["gPLink", "name", "gPOptions"])
    for message in linked:
        for dn, enabled, enforced in parse_links(first(message, "gPLink")):
            gpo = gpos.get(dn.lower())
            if gpo is not None:
                gpo["links"].append({"target": str(message.dn), "name": first(message, "name"),
                                     "enabled": enabled, "enforced": enforced})
    return sorted(gpos.values(), key=lambda g: g["name"].lower())


def inheritance_blocked(directory, dn):
    found = directory._search(dn, "base", "(objectClass=*)", ["gPOptions"])
    return bool(found) and first(found[0], "gPOptions", "0") == "1"


def check_guid(value):
    value = (value or "").strip()
    if not GUID.fullmatch(value):
        raise AdminError(_("Unexpected GPO identifier"))
    return value.upper()


def setting(cls, key, valuename, rtype, data):
    """One registry policy value, validated, in samba-tool gpo load's JSON form."""
    cls = cls.upper()
    if cls not in ("MACHINE", "USER"):
        raise AdminError(_("Settings apply to the computer or to the user"))
    key = (key or "").strip().strip("\\")
    if not key or any(not KEY.fullmatch(part) for part in key.split("\\")):
        raise AdminError(_("A registry key is expected (for example Software\\Policies\\Example)"))
    valuename = check_value(valuename or "")
    if rtype not in REG_TYPES:
        raise AdminError(_("Unsupported value type"))
    if rtype in ("REG_DWORD", "REG_QWORD"):
        try:
            number = int(str(data).strip(), 0)
        except ValueError as error:
            raise AdminError(_("A number is expected")) from error
        if not 0 <= number < (2 ** 32 if rtype == "REG_DWORD" else 2 ** 64):
            raise AdminError(_("The number is out of range"))
        data = number
    elif rtype == "REG_MULTI_SZ":
        data = [check_value(line) for line in str(data).splitlines() if line.strip()]
    else:
        data = check_value(str(data))
    return {"keyname": key, "valuename": valuename, "class": cls, "type": rtype, "data": data}


class GpoAdmin:
    """Writes go through samba-tool against the domain controller the window is connected to."""

    def __init__(self, directory, dc, runner=None):
        self.directory = directory
        self.dc = dc
        self.runner = runner or self._samba_tool

    def _samba_tool(self, args, stdin=None):
        command = ["samba-tool", "gpo", *args, "-H", f"ldap://{self.dc}", "--use-kerberos=required"]
        try:
            result = subprocess.run(command, input=stdin or "", capture_output=True, text=True, timeout=120,
                                    env={**os.environ, "LC_ALL": "C.UTF-8"})
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AdminError(_("samba-tool gpo failed: %s") % error) from error
        if result.returncode != 0:
            lines = [line.strip() for line in (result.stderr or result.stdout).splitlines() if line.strip()]
            message = next((line.split("ERROR", 1)[-1].lstrip(":( ) ") for line in reversed(lines) if "ERROR" in line),
                           lines[-1] if lines else "")
            raise AdminError(_("Group Policy: %s") % message[:300])
        return result.stdout

    def create(self, name):
        name = check_value(name)
        if not name or name.startswith("-"):
            raise AdminError(_("The GPO needs a name (not starting with -)"))
        out = self.runner(["create", name])
        match = GUID.search(out)
        if not match:
            raise AdminError(_("The GPO was created but its identifier was not reported"))
        return match.group(0)

    def delete(self, guid):
        self.runner(["del", check_guid(guid)])

    def link(self, container_dn, guid, enforced=False, disabled=False):
        args = ["setlink", self._container(container_dn), check_guid(guid)]
        if enforced:
            args.append("--enforce")
        if disabled:
            args.append("--disable")
        self.runner(args)

    def unlink(self, container_dn, guid):
        self.runner(["dellink", self._container(container_dn), check_guid(guid)])

    def set_inheritance(self, container_dn, block):
        self.runner(["setinheritance", self._container(container_dn), "block" if block else "inherit"])

    def _container(self, dn):
        base = self.directory.base.lower()
        if not (dn.lower() == base or dn.lower().endswith("," + base)):
            raise AdminError(_("The container is outside the domain"))
        return dn

    def set_status(self, gpo_dn, status):
        if status not in STATUS:
            raise AdminError(_("Unknown GPO status"))
        message = ldb.Message(ldb.Dn(self.directory.db, gpo_dn))
        message["flags"] = ldb.MessageElement(str(STATUS[status]), ldb.FLAG_MOD_REPLACE, "flags")
        self.directory._modify(message)

    def rename(self, gpo_dn, name):
        name = check_value(name)
        if not name:
            raise AdminError(_("The GPO needs a name"))
        message = ldb.Message(ldb.Dn(self.directory.db, gpo_dn))
        message["displayName"] = ldb.MessageElement(name, ldb.FLAG_MOD_REPLACE, "displayName")
        self.directory._modify(message)

    # Registry-based settings (Administrative Templates values)
    def settings(self, guid):
        out = self.runner(["show", check_guid(guid)])
        marker = out.find("Policies     :")
        if marker < 0:
            return []
        try:
            values = json.loads(out[marker + len("Policies     :"):])
        except json.JSONDecodeError as error:
            raise AdminError(_("Unexpected answer from samba-tool gpo show")) from error
        return sorted(values, key=lambda v: (v.get("class", ""), v.get("keyname", "").lower(), v.get("valuename", "").lower()))

    def _with_content(self, operation, guid, entries):
        directory = os.environ.get("XDG_RUNTIME_DIR")
        if not (directory and os.access(directory, os.W_OK)):
            directory = None
        with tempfile.NamedTemporaryFile("w", suffix=".json", dir=directory, delete=True) as stream:
            json.dump(entries, stream)
            stream.flush()
            self.runner([operation, check_guid(guid), "--content", stream.name])

    def set_setting(self, guid, cls, key, valuename, rtype, data):
        self._with_content("load", guid, [setting(cls, key, valuename, rtype, data)])

    def remove_setting(self, guid, cls, key, valuename):
        entry = setting(cls, key, valuename, "REG_SZ", "")
        self._with_content("remove", guid, [{k: entry[k] for k in ("keyname", "valuename", "class")}])


def containers(directory):
    """Domain, OUs and sites' parents a GPO can be linked to, with their links and inheritance."""
    found = directory._search(directory.base, "sub", "(|(objectClass=organizationalUnit)(objectClass=domainDNS))",
                              ["name", "gPLink", "gPOptions"])
    rows = [{"dn": str(m.dn), "name": first(m, "name"), "links": parse_links(first(m, "gPLink")),
             "blocked": first(m, "gPOptions", "0") == "1"} for m in found]
    return sorted(rows, key=lambda r: (r["dn"].lower() != directory.base.lower(), r["dn"].lower()[::-1]))


__all__ = ["parse_links", "gpo_status", "policies", "inheritance_blocked", "filetime", "all_values", "GpoAdmin",
           "setting", "containers"]
