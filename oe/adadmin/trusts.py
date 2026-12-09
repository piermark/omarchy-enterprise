# SPDX-License-Identifier: MIT
"""Active Directory Domains and Trusts: domains of the forest, functional levels, operations masters,
trusts (read-only: creating a trust needs the other forest's administrator on both sides) and the
forest's alternative UPN suffixes."""
from __future__ import annotations

import re

import ldb

from . import AdminError
from ..control_center.localization import _
from .directory import all_values, first

LEVELS = {0: "Windows 2000", 1: "Windows Server 2003 interim", 2: "Windows Server 2003", 3: "Windows Server 2008",
          4: "Windows Server 2008 R2", 5: "Windows Server 2012", 6: "Windows Server 2012 R2", 7: "Windows Server 2016",
          10: "Windows Server 2025"}
DIRECTION = {0: "disabled", 1: "incoming", 2: "outgoing", 3: "two-way"}
TYPE = {1: "Windows NT (downlevel)", 2: "Active Directory", 3: "Kerberos realm (MIT)", 4: "DCE"}
SUFFIX = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))+")


def trust_flags(attributes):
    attributes = int(attributes or 0)
    flags = []
    flags.append("non-transitive" if attributes & 0x1 else "transitive")
    if attributes & 0x4:
        flags.append("SID filtering")
    if attributes & 0x8:
        flags.append("forest trust")
    if attributes & 0x20:
        flags.append("within the forest")
    if attributes & 0x10:
        flags.append("cross-organization (selective authentication)")
    return flags


def server_of(ntds_dn):
    """CN=NTDS Settings,CN=DC01,CN=Servers,... → DC01"""
    parts = (ntds_dn or "").split(",")
    return parts[1].split("=", 1)[1] if len(parts) > 1 and "=" in parts[1] else ntds_dn


class Trusts:
    def __init__(self, directory):
        self.directory = directory
        self.db = directory.db
        self.config = str(self.db.get_config_basedn())

    def _search(self, *args, **kwargs):
        return self.directory._search(*args, **kwargs)

    def forest(self):
        root = self._search("", "base", "(objectClass=*)", ["domainFunctionality", "forestFunctionality",
                                                              "rootDomainNamingContext", "schemaNamingContext"])[0]
        domains = []
        for message in self._search(f"CN=Partitions,{self.config}", "one", "(&(objectClass=crossRef)(systemFlags:1.2.840.113556.1.4.803:=2))",
                                    ["dnsRoot", "nETBIOSName", "nCName", "trustParent"]):
            domains.append({"dns": first(message, "dnsRoot"), "netbios": first(message, "nETBIOSName"),
                            "dn": first(message, "nCName"), "child": bool(first(message, "trustParent"))})
        base = self.directory.base
        schema = first(root, "schemaNamingContext")
        roles = {}
        for role, dn in (("schema", schema), ("naming", f"CN=Partitions,{self.config}"), ("pdc", base),
                         ("rid", f"CN=RID Manager$,CN=System,{base}"), ("infrastructure", f"CN=Infrastructure,{base}")):
            try:
                found = self._search(dn, "base", "(objectClass=*)", ["fSMORoleOwner"])
                roles[role] = server_of(first(found[0], "fSMORoleOwner")) if found else ""
            except AdminError:
                roles[role] = ""
        return {"forest_level": LEVELS.get(int(first(root, "forestFunctionality", "0")), first(root, "forestFunctionality")),
                "domain_level": LEVELS.get(int(first(root, "domainFunctionality", "0")), first(root, "domainFunctionality")),
                "root": first(root, "rootDomainNamingContext"), "domains": sorted(domains, key=lambda d: d["dns"]),
                "roles": roles}

    def trusts(self):
        found = self._search(f"CN=System,{self.directory.base}", "one", "(objectClass=trustedDomain)",
                             ["trustPartner", "flatName", "trustDirection", "trustType", "trustAttributes", "whenCreated"])
        return sorted(({"name": first(m, "trustPartner"), "netbios": first(m, "flatName"),
                        "direction": DIRECTION.get(int(first(m, "trustDirection", "0")), "?"),
                        "type": TYPE.get(int(first(m, "trustType", "0")), "?"),
                        "flags": trust_flags(first(m, "trustAttributes", "0")), "created": first(m, "whenCreated")}
                       for m in found), key=lambda t: t["name"].lower())

    def upn_suffixes(self):
        found = self._search(f"CN=Partitions,{self.config}", "base", "(objectClass=*)", ["uPNSuffixes"])
        return sorted(all_values(found[0], "uPNSuffixes"), key=str.lower) if found else []

    def set_upn_suffix(self, suffix, add=True):
        suffix = (suffix or "").strip().lower()
        if not SUFFIX.fullmatch(suffix):
            raise AdminError(_("A DNS-style suffix is expected (for example example.org)"))
        message = ldb.Message(ldb.Dn(self.db, f"CN=Partitions,{self.config}"))
        message["uPNSuffixes"] = ldb.MessageElement(suffix, ldb.FLAG_MOD_ADD if add else ldb.FLAG_MOD_DELETE, "uPNSuffixes")
        self.directory._modify(message)
