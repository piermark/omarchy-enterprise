# SPDX-License-Identifier: MIT
"""LAPS for Omarchy: the local root password is rotated and kept in Active Directory, like the Windows PCs.

Compatible with Microsoft LAPS ("legacy" LAPS, the AdmPwd GPO extension): the same Group Policy settings
(Computer Configuration > Administrative Templates > LAPS, registry key
Software\\Policies\\Microsoft Services\\AdmPwd: AdmPwdEnabled, PasswordComplexity, PasswordLength,
PasswordAgeDays, PwdExpirationProtectionEnabled, AdminAccountName) and the same attributes of the computer
object (ms-Mcs-AdmPwd, ms-Mcs-AdmPwdExpirationTime), so the password is read with the usual tools
(LAPS UI, Get-AdmPwdPassword, the AD Users and Computers LAPS tab, Omarchy's AD console) by whoever the
domain allows to read it.

It runs at every Group Policy refresh (gpupdate), as root, with the machine account: if the expiration time
in AD is missing, past, reset by an administrator, or (with expiration protection) later than the policy
allows, a new password is generated, written to AD first (LDAP sealed with Kerberos) and only then set on the
local account with chpasswd (standard input). A password is therefore never set locally unless AD has it.
If the local change fails, the expiration in AD is set to now so the next refresh tries again.
The password is never logged, printed or written to disk.

The managed account is the one named by AdminAccountName when it exists locally, otherwise root (the
Linux equivalent of the built-in Administrator). SSH with a password for root stays off (sshd default).
"""
from __future__ import annotations

import logging
import secrets
import time

LOGGER = logging.getLogger(__name__)

LEGACY = "software\\policies\\microsoft services\\admpwd"
PASSWORD_ATTRIBUTE = "ms-Mcs-AdmPwd"
EXPIRATION_ATTRIBUTE = "ms-Mcs-AdmPwdExpirationTime"
EPOCH_AS_FILETIME = 116444736000000000
UPPER, LOWER, DIGITS = "ABCDEFGHJKLMNPQRSTUVWXYZ", "abcdefghijkmnopqrstuvwxyz", "23456789"
SPECIAL = "!#%+-.,;@_=?*"  # no quote, backslash, colon, space: safe for chpasswd and any terminal
DEFAULTS = {"enabled": False, "complexity": 4, "length": 14, "age_days": 30, "protection": True, "account": ""}


def to_filetime(seconds):
    return int(seconds * 10_000_000) + EPOCH_AS_FILETIME


def from_filetime(value):
    return (int(value) - EPOCH_AS_FILETIME) / 10_000_000


def policy(keys):
    """LAPS settings from the merged Group Policy registry values ({key: {value: data}}, lower-case names)."""
    values = keys.get(LEGACY) or {}
    def number(name, low, high, default):
        try:
            return min(max(int(values[name]), low), high)
        except (KeyError, TypeError, ValueError):
            return default
    out = dict(DEFAULTS)
    out["enabled"] = number("admpwdenabled", 0, 1, 0) == 1
    out["complexity"] = number("passwordcomplexity", 1, 4, 4)
    out["length"] = number("passwordlength", 8, 64, 14)
    out["age_days"] = number("passwordagedays", 1, 365, 30)
    out["protection"] = number("pwdexpirationprotectionenabled", 0, 1, 1) == 1
    account = values.get("adminaccountname")
    out["account"] = account.strip() if isinstance(account, str) else ""
    return out


def generate(complexity, length):
    """A random password with at least one character of every class the complexity asks for."""
    classes = [UPPER, LOWER, DIGITS, SPECIAL][:max(1, min(int(complexity), 4))]
    alphabet = "".join(classes)
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(c in group for c in password) for group in classes):
            return password


def account(host, configured):
    """The local account to manage: AdminAccountName if it exists locally, otherwise root."""
    import re
    if configured and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", configured):
        found = host.run("getent", "-s", "files", "passwd", configured)
        if found.returncode == 0:
            return configured
    return "root"


def due(expiration, settings, now):
    """Why the password must change now, or '' if it need not."""
    if expiration is None:
        return "no password in Active Directory yet"
    expires = from_filetime(expiration)
    if int(expiration) <= 0:
        return "reset by an administrator"
    if expires <= now:
        return "expired"
    if settings["protection"] and expires > now + settings["age_days"] * 86400 + 3600:
        return "expiration later than the policy allows"
    return ""


def open_samdb(dc, lp, creds, *, samdb_cls, session_info=None):
    """Opens SamDB over ldap:// trying Kerberos SASL sealing first, falling back to the previous default if needed.
    Returns (db, sealed, warning). Never requires LDAPS/StartTLS or certificates."""
    kwargs = {"url": f"ldap://{dc}", "credentials": creds, "lp": lp}
    if session_info is not None:
        kwargs["session_info"] = session_info
    previous = lp.get("client ldap sasl wrapping") if hasattr(lp, "get") else None
    try:
        lp.set("client ldap sasl wrapping", "seal")
        return samdb_cls(**kwargs), True, ""
    except Exception as seal_error:  # noqa: BLE001 - Samba/LDB errors vary; fall back cleanly
        fallback = previous if previous and str(previous).lower() != "seal" else "sign"
        lp.set("client ldap sasl wrapping", fallback)
        warning = (f"LDAP SASL seal unavailable on {dc} ({type(seal_error).__name__}: {seal_error}); "
                   f"fell back to {fallback}")
        LOGGER.warning("%s", warning)
        return samdb_cls(**kwargs), False, warning


class Directory:
    """The computer object in AD, through Samba's LDAP client with the machine account (Kerberos SASL seal with fallback)."""

    def __init__(self):
        from samba.auth import system_session
        from samba.credentials import Credentials
        from samba.gp import gpclass
        from samba.param import LoadParm
        from samba.samdb import SamDB
        import ldb
        self._ldb = ldb
        lp = LoadParm()
        lp.load_default()
        creds = Credentials()
        creds.guess(lp)
        creds.set_machine_account(lp)
        self.dc = gpclass.get_dc_hostname(creds, lp)
        self.db, self.sealed, self.ldap_warning = open_samdb(
            self.dc, lp, creds, samdb_cls=SamDB, session_info=system_session())
        found = self.db.search(self.db.domain_dn(), scope=ldb.SCOPE_SUBTREE,
                               expression=f"(sAMAccountName={ldb.binary_encode(creds.get_username())})",
                               attrs=["allowedAttributesEffective", EXPIRATION_ATTRIBUTE, "operatingSystem",
                                      "operatingSystemVersion"])
        if len(found) != 1:
            raise RuntimeError("computer object not found in Active Directory")
        self.dn = found[0].dn
        self.writable = {str(v).lower() for v in found[0].get("allowedAttributesEffective", [])}
        self._expiration = found[0].get(EXPIRATION_ATTRIBUTE, idx=0)
        self.os = {name: str(found[0].get(name, idx=0) or "") for name in ("operatingSystem", "operatingSystemVersion")}

    def can_write(self, *attributes):
        return {a.lower() for a in attributes} <= self.writable

    def set_attributes(self, values):
        ldb = self._ldb
        message = ldb.Message()
        message.dn = self.dn
        for name, value in values.items():
            message[name] = ldb.MessageElement(value, ldb.FLAG_MOD_REPLACE, name)
        self.db.modify(message)

    def expiration(self):
        return None if self._expiration is None else int(str(self._expiration))

    def may_write(self):
        return {PASSWORD_ATTRIBUTE.lower(), EXPIRATION_ATTRIBUTE.lower()} <= self.writable

    def store(self, password, expiration):
        ldb = self._ldb
        message = ldb.Message()
        message.dn = self.dn
        if password is not None:
            message[PASSWORD_ATTRIBUTE] = ldb.MessageElement(password, ldb.FLAG_MOD_REPLACE, PASSWORD_ATTRIBUTE)
        message[EXPIRATION_ATTRIBUTE] = ldb.MessageElement(str(expiration), ldb.FLAG_MOD_REPLACE, EXPIRATION_ATTRIBUTE)
        self.db.modify(message)


def run(host, settings, *, directory=None, force=False, now=time.time):
    """Checks and, when due, rotates the password. Returns a state dict for gpresult (never the password)."""
    state = {"enabled": settings["enabled"], "age_days": settings["age_days"], "length": settings["length"],
             "complexity": settings["complexity"]}
    if not settings["enabled"]:
        return state
    name = account(host, settings["account"])
    state["account"] = name
    directory = directory or Directory()
    if hasattr(directory, "sealed"):
        state["ldap_sealed"] = bool(directory.sealed)
    if getattr(directory, "ldap_warning", ""):
        state["ldap_warning"] = directory.ldap_warning
    if not directory.may_write():
        # Not an error: the domain has not granted the permission yet (computer still in CN=Computers?).
        state["waiting"] = ("waiting for the domain's permission: this computer may not write its LAPS password yet "
                            "(move it to an OU where Set-AdmPwdComputerSelfPermission was run); nothing was changed")
        return state
    current = directory.expiration()
    reason = "requested" if force else due(current, settings, now())
    if not reason:
        state["expires"] = int(from_filetime(current))
        state["rotated"] = False
        return state
    password = generate(settings["complexity"], settings["length"])
    expires = now() + settings["age_days"] * 86400
    directory.store(password, to_filetime(expires))       # Active Directory first ...
    result = host.run("chpasswd", input_text=f"{name}:{password}\n")
    del password
    if result.returncode != 0:                            # ... then the local account; if that fails, retry soon
        directory.store(None, to_filetime(now()))
        state["error"] = f"chpasswd failed for {name}; Active Directory marked for a new attempt"
        return state
    state.update(expires=int(expires), rotated=True, reason=reason)
    return state
