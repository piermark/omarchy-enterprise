# SPDX-License-Identifier: MIT
"""Workstation fleet: every workstation in Active Directory at a glance (Omarchy and Windows).

Read from the computer objects (LDAP, the administrator's Kerberos ticket): operating system and version
(Omarchy Enterprise PCs publish theirs at each Group Policy refresh), last logon, LAPS password state,
OU, enabled. "Online" is a short TCP connection to the RDP and SSH ports from this PC (one second at
most per port, nothing is sent). Nothing is stored.
"""
from __future__ import annotations

import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import AdminError
from ..control_center.localization import _
from .directory import ACCOUNTDISABLE, all_values, filetime, first

ATTRS = ["name", "dNSHostName", "operatingSystem", "operatingSystemVersion", "lastLogonTimestamp",
         "userAccountControl", "ms-Mcs-AdmPwdExpirationTime", "msLAPS-PasswordExpirationTime", "whenCreated",
         "description", "distinguishedName"]
WORKSTATIONS = ("(&(objectClass=computer)(!(primaryGroupID=516))(!(primaryGroupID=521))"
                "(!(operatingSystem=*Server*)))")
INACTIVE_DAYS = 30
PORTS = {"rdp": 3389, "ssh": 22}


def family(os_name):
    name = (os_name or "").lower()
    if name.startswith("omarchy"):
        return "omarchy"
    if name.startswith("windows"):
        return "windows"
    return "other"


def _ou(dn):
    parts = dn.split(",")[1:]
    names = [p.split("=", 1)[1] for p in parts if p.upper().startswith(("OU=", "CN="))]
    return "/".join(reversed(names)) or "—"


def inventory(directory, now=None):
    now = now or datetime.now(timezone.utc)
    try:  # paged: AD returns at most 1000 objects per page
        found = directory._search(directory.base, "sub", WORKSTATIONS, ATTRS, ["paged_results:1:1000"])
    except AdminError:  # a directory without paging support
        found = directory._search(directory.base, "sub", WORKSTATIONS, ATTRS)
    out = []
    for m in found:
        last = filetime(first(m, "lastLogonTimestamp", "0"))
        laps_raw = first(m, "msLAPS-PasswordExpirationTime") or first(m, "ms-Mcs-AdmPwdExpirationTime")
        laps_expiry = filetime(laps_raw or "0")
        if not laps_raw:
            laps = "missing"
        elif laps_expiry is None or laps_expiry < now:
            laps = "expired"
        else:
            laps = "ok"
        os_name = first(m, "operatingSystem")
        out.append({"dn": str(m.dn), "name": first(m, "name"), "host": first(m, "dNSHostName").lower(),
                    "os": os_name, "version": first(m, "operatingSystemVersion"), "family": family(os_name),
                    "last_logon": last, "inactive": last is None or (now - last).days >= INACTIVE_DAYS,
                    "disabled": bool(int(first(m, "userAccountControl", "0") or 0) & ACCOUNTDISABLE),
                    "laps": laps, "ou": _ou(str(m.dn)), "description": first(m, "description")})
    return sorted(out, key=lambda c: c["name"].lower())


def _version_key(text):
    import re
    head = (text or "").split(" ", 1)[0]
    return tuple(int(n) for n in re.findall(r"\d+", head)) or (0,)


def summary(computers):
    omarchy = [c for c in computers if c["family"] == "omarchy"]
    newest = max((c["version"] for c in omarchy if c["version"]), key=_version_key, default="")
    for c in omarchy:
        c["outdated"] = bool(newest and c["version"]) and _version_key(c["version"]) < _version_key(newest)
    return {"total": len(computers), "omarchy": len(omarchy),
            "windows": sum(c["family"] == "windows" for c in computers),
            "other": sum(c["family"] == "other" for c in computers),
            "inactive": sum(c["inactive"] and not c["disabled"] for c in computers),
            "disabled": sum(c["disabled"] for c in computers),
            "laps_missing": sum(c["laps"] != "ok" and not c["disabled"] for c in computers),
            "newest": newest, "outdated": sum(c.get("outdated", False) for c in omarchy)}


def _open(host, port, timeout):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(computers, timeout=1.0, connect=_open):
    """{host: {"rdp": bool, "ssh": bool}} for enabled computers with a DNS name (parallel, ≤32 at a time)."""
    hosts = [c["host"] for c in computers if c["host"] and not c["disabled"]]
    jobs = [(h, k, p) for h in hosts for k, p in PORTS.items()]
    result = {h: {} for h in hosts}
    with ThreadPoolExecutor(max_workers=32) as pool:
        for (h, k, _p), ok in zip(jobs, pool.map(lambda j: connect(j[0], j[2], timeout), jobs)):
            result[h][k] = ok
    return result


LAPS_TEXT = {"ok": _("valid"), "expired": _("expired"), "missing": _("missing")}
