# SPDX-License-Identifier: MIT
"""Active Directory Users and Computers: OUs, users, groups, computers.

LDAP through Samba's SamDB, signed and sealed with the administrator's Kerberos ticket. Writes use
SamDB's own helpers (the ones samba-tool uses) where they exist. Every value the user types goes into
LDAP as an attribute value or through ldb's escaping, never pasted into a filter or a DN unescaped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import AdminError
from ..control_center.localization import _

# userAccountControl
ACCOUNTDISABLE = 0x2
LOCKOUT = 0x10
NORMAL_ACCOUNT = 0x200
DONT_EXPIRE_PASSWORD = 0x10000
SMARTCARD_REQUIRED = 0x40000
TRUSTED_FOR_DELEGATION = 0x80000
NOT_DELEGATED = 0x100000
USE_DES_KEY_ONLY = 0x200000
DONT_REQUIRE_PREAUTH = 0x400000
TRUSTED_TO_AUTH_FOR_DELEGATION = 0x1000000
# Account options the Account tab offers: option → userAccountControl bit
UAC_OPTIONS = {"password_never_expires": DONT_EXPIRE_PASSWORD, "smartcard_required": SMARTCARD_REQUIRED,
               "trusted_for_delegation": TRUSTED_FOR_DELEGATION, "not_delegated": NOT_DELEGATED,
               "des_only": USE_DES_KEY_ONLY, "no_preauth": DONT_REQUIRE_PREAUTH}
WORKSTATION_TRUST = 0x1000
SERVER_TRUST = 0x2000

# groupType
GROUP_SCOPE = {0x2: "global", 0x4: "domain local", 0x8: "universal"}
SECURITY = 0x80000000
GROUP_TYPES = {
    ("global", True): -2147483646, ("domain local", True): -2147483644, ("universal", True): -2147483640,
    ("global", False): 2, ("domain local", False): 4, ("universal", False): 8,
}

CONTAINER_FILTER = ("(&(|(objectClass=organizationalUnit)(objectClass=container)(objectClass=builtinDomain))"
                    "(!(showInAdvancedViewOnly=TRUE)))")
CHILD_FILTER = ("(&(|(objectClass=organizationalUnit)(objectClass=container)(objectClass=builtinDomain)"
                "(objectClass=user)(objectClass=group)(objectClass=contact)(objectClass=inetOrgPerson))"
                "(!(showInAdvancedViewOnly=TRUE)))")
SUMMARY_ATTRS = ["name", "objectClass", "description", "sAMAccountName", "userAccountControl", "displayName",
                 "groupType", "lockoutTime", "operatingSystem", "dNSHostName"]
USER_ATTRS = ["givenName", "sn", "initials", "displayName", "description", "physicalDeliveryOfficeName",
              "telephoneNumber", "mail", "wWWHomePage", "title", "department", "company", "manager",
              "streetAddress", "l", "st", "postalCode", "co", "mobile", "homeDirectory", "homeDrive",
              "profilePath", "scriptPath", "sAMAccountName", "userPrincipalName", "userAccountControl",
              "lockoutTime", "pwdLastSet", "accountExpires", "lastLogonTimestamp", "badPwdCount",
              "whenCreated", "whenChanged", "memberOf", "primaryGroupID", "objectSid", "name", "objectClass",
              "operatingSystem", "operatingSystemVersion", "dNSHostName", "managedBy", "groupType", "member",
              "info", "location", "objectGUID", "distinguishedName"]
# Attributes the properties dialog edits, by kind. Anything else is shown read-only.
EDITABLE = {
    "user": ["givenName", "initials", "sn", "displayName", "description", "physicalDeliveryOfficeName",
             "telephoneNumber", "mobile", "mail", "wWWHomePage", "title", "department", "company",
             "streetAddress", "l", "st", "postalCode", "homeDirectory", "homeDrive", "profilePath",
             "scriptPath", "userPrincipalName"],
    "computer": ["description", "location"],
    "group": ["description", "mail", "info"],
    "organizationalUnit": ["description", "streetAddress", "l", "st", "postalCode"],
    "contact": ["givenName", "sn", "displayName", "description", "mail", "telephoneNumber", "title",
                "department", "company"],
}
MAX_VALUE = 1024
NEVER = 0x7FFFFFFFFFFFFFFF


def first(message, attribute, default=""):
    values = message.get(attribute) if hasattr(message, "get") else None
    if not values:
        return default
    value = values[0]
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def all_values(message, attribute):
    values = message.get(attribute) if hasattr(message, "get") else None
    return [v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v) for v in (values or [])]


def kind(classes):
    classes = {c.lower() for c in classes}
    for name in ("computer", "group", "contact", "organizationalunit", "builtindomain", "container", "user"):
        if name in classes:
            return {"organizationalunit": "organizationalUnit", "builtindomain": "container"}.get(name, name)
    return "other"


def uac_state(uac, lockout_time=0):
    uac = int(uac or 0)
    return {"disabled": bool(uac & ACCOUNTDISABLE),
            "locked": bool(uac & LOCKOUT) or int(lockout_time or 0) > 0,
            "password_never_expires": bool(uac & DONT_EXPIRE_PASSWORD)}


def group_kind(group_type):
    value = int(group_type or 0) & 0xFFFFFFFF
    scope = next((name for bit, name in GROUP_SCOPE.items() if value & bit), "")
    return scope, bool(value & SECURITY)


def filetime(value):
    """AD 100-ns intervals since 1601 → aware datetime, or None for 0/never."""
    value = int(value or 0)
    if value <= 0 or value >= NEVER:
        return None
    return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=value // 10)


def expiry(day):
    """"" → never; "YYYY-MM-DD" → the end of that day (ADUC: the account expires at the start of the next day)."""
    day = (day or "").strip()
    if not day:
        return NEVER
    try:
        moment = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
    except ValueError as error:
        raise AdminError(_("Dates are written YYYY-MM-DD")) from error
    delta = moment - datetime(1601, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 10_000_000


def summary(message):
    classes = all_values(message, "objectClass")
    what = kind(classes)
    entry = {"dn": str(message.dn), "name": first(message, "name"), "kind": what,
             "description": first(message, "description"), "account": first(message, "sAMAccountName")}
    if what in ("user", "computer"):
        entry.update(uac_state(first(message, "userAccountControl", "0"), first(message, "lockoutTime", "0")))
    if what == "group":
        entry["scope"], entry["security"] = group_kind(first(message, "groupType", "0"))
    if what == "computer":
        entry["os"] = first(message, "operatingSystem")
        entry["host"] = first(message, "dNSHostName")
    return entry


def check_value(value):
    value = value.strip()
    if len(value) > MAX_VALUE or any(ord(ch) < 32 for ch in value):
        raise AdminError(_("Values are single lines of at most 1024 characters"))
    return value


def check_name(value):
    value = check_value(value)
    if not value or len(value) > 64:
        raise AdminError(_("The name is required (at most 64 characters)"))
    return value


def check_account(value):
    value = check_name(value)
    if len(value) > 20 or any(ch in value for ch in '"/\\[]:;|=,+*?<>@'):
        raise AdminError(_('Account names have at most 20 characters, without " / \\ [ ] : ; | = , + * ? < > @'))
    return value


class Directory:
    """One connection to a domain controller."""

    def __init__(self, samdb, *, sealed=None, ldap_warning=""):
        self.db = samdb
        self.base = str(samdb.domain_dn())
        self.sealed = sealed
        self.ldap_warning = ldap_warning

    @classmethod
    def connect(cls, domain, lp, creds, *, samdb_cls=None):
        from ..laps import open_samdb
        if samdb_cls is None:
            from samba.samdb import SamDB as samdb_cls
        try:
            db, sealed, warning = open_samdb(domain.dc, lp, creds, samdb_cls=samdb_cls)
            return cls(db, sealed=sealed, ldap_warning=warning)
        except Exception as error:
            raise AdminError(_("Cannot open the directory on %(dc)s: %(error)s") % {"dc": domain.dc, "error": error}) from error

    def _search(self, base, scope, expression, attrs, controls=None):
        import ldb
        scopes = {"base": ldb.SCOPE_BASE, "one": ldb.SCOPE_ONELEVEL, "sub": ldb.SCOPE_SUBTREE}
        try:
            return self.db.search(base=base, scope=scopes[scope], expression=expression, attrs=attrs,
                                  controls=controls or [])
        except ldb.LdbError as error:
            raise AdminError(_ldb_message(error)) from error

    def containers(self, base=None):
        found = self._search(base or self.base, "one", CONTAINER_FILTER, ["name", "objectClass", "description"])
        return sorted((summary(m) for m in found), key=lambda e: (e["kind"] != "organizationalUnit", e["name"].lower()))

    def children(self, base):
        found = self._search(base, "one", CHILD_FILTER, SUMMARY_ATTRS)
        order = {"organizationalUnit": 0, "container": 1, "user": 2, "group": 3, "computer": 4, "contact": 5}
        return sorted((summary(m) for m in found), key=lambda e: (order.get(e["kind"], 9), e["name"].lower()))

    def search(self, text, limit=500):
        import ldb
        text = check_value(text)
        if len(text) < 2:
            raise AdminError(_("Type at least two characters"))
        expression = f"(&(anr={ldb.binary_encode(text)})(!(showInAdvancedViewOnly=TRUE)))"
        found = self._search(self.base, "sub", expression, SUMMARY_ATTRS, [f"paged_results:1:{limit}"])
        return sorted((summary(m) for m in found), key=lambda e: e["name"].lower())[:limit]

    def properties(self, dn):
        found = self._search(dn, "base", "(objectClass=*)", USER_ATTRS)
        if not found:
            raise AdminError(_("The object no longer exists"))
        message = found[0]
        values = {attribute: all_values(message, attribute) for attribute in USER_ATTRS if attribute not in ("objectSid", "objectGUID")}
        what = kind(values.get("objectClass", []))
        return {"dn": str(message.dn), "kind": what, "values": values, "editable": EDITABLE.get(what, []),
                **(uac_state(first(message, "userAccountControl", "0"), first(message, "lockoutTime", "0"))
                   if what in ("user", "computer") else {})}

    def modify(self, dn, changes):
        """changes: {attribute: new value or ""}; only attributes editable for the object's kind."""
        import ldb
        current = self.properties(dn)
        allowed = set(current["editable"])
        message = ldb.Message(ldb.Dn(self.db, dn))
        for attribute, value in changes.items():
            if attribute not in allowed:
                raise AdminError(_("%s cannot be changed here") % attribute)
            value = check_value(value)
            old = current["values"].get(attribute, [])
            if value == (old[0] if old else ""):
                continue
            if value:
                message[attribute] = ldb.MessageElement(value, ldb.FLAG_MOD_REPLACE, attribute)
            elif old:
                message[attribute] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE, attribute)
        if len(message) == 0:
            return False
        self._modify(message)
        return True

    def _modify(self, message, controls=None):
        import ldb
        try:
            self.db.modify(message, controls=controls or [])
        except ldb.LdbError as error:
            raise AdminError(_ldb_message(error)) from error

    def _guard(self, operation, *args, **kwargs):
        import ldb
        try:
            return operation(*args, **kwargs)
        except ldb.LdbError as error:
            raise AdminError(_ldb_message(error)) from error
        except Exception as error:  # SamDB helpers raise plain exceptions with readable text
            raise AdminError(str(error)) from error

    def _relative(self, parent_dn):
        """SamDB's create helpers take the container relative to the domain DN."""
        if parent_dn.lower() == self.base.lower():
            return None
        if not parent_dn.lower().endswith("," + self.base.lower()):
            raise AdminError(_("The container is outside the domain"))
        return parent_dn[: -(len(self.base) + 1)]

    def _filter_for(self, dn):
        import ldb
        return f"(distinguishedName={ldb.binary_encode(dn)})"

    # Users
    def create_user(self, parent_dn, account, password, *, given="", surname="", display="",
                    upn_suffix="", must_change=True, disabled=False):
        account = check_account(account)
        given, surname = check_value(given), check_value(surname)
        display = check_value(display) or " ".join(p for p in (given, surname) if p) or account
        self._guard(self.db.newuser, account, password, force_password_change_at_next_login_req=must_change,
                    userou=self._relative(parent_dn), surname=surname or None, givenname=given or None)
        found = self._search(self.base, "sub", f"(sAMAccountName={_escape(account)})", ["distinguishedName"])
        dn = str(found[0].dn)
        changes = {"displayName": display}
        if upn_suffix:
            changes["userPrincipalName"] = f"{account}@{check_value(upn_suffix)}"
        self.modify(dn, changes)
        if disabled:
            self.set_enabled(dn, False)
        return dn

    def reset_password(self, dn, password, must_change=True, unlock=True):
        if not password:
            raise AdminError(_("The password is required"))
        self._guard(self.db.setpassword, self._filter_for(dn), password, force_change_at_next_login=must_change)
        if unlock:
            self.unlock(dn)

    def set_enabled(self, dn, enabled):
        operation = self.db.enable_account if enabled else self.db.disable_account
        self._guard(operation, self._filter_for(dn))

    def unlock(self, dn):
        import ldb
        message = ldb.Message(ldb.Dn(self.db, dn))
        message["lockoutTime"] = ldb.MessageElement("0", ldb.FLAG_MOD_REPLACE, "lockoutTime")
        self._modify(message)

    # Groups
    def create_group(self, parent_dn, name, scope="global", security=True, description=""):
        name = check_account(name)
        if (scope, security) not in GROUP_TYPES:
            raise AdminError(_("Unknown group scope"))
        self._guard(self.db.newgroup, name, groupou=self._relative(parent_dn),
                    grouptype=GROUP_TYPES[(scope, security)], description=check_value(description) or None)

    def members(self, group_dn):
        found = self._search(group_dn, "base", "(objectClass=group)", ["member"])
        members = []
        for dn in all_values(found[0], "member") if found else []:
            entry = self._search(dn, "base", "(objectClass=*)", SUMMARY_ATTRS)
            members.append(summary(entry[0]) if entry else {"dn": dn, "name": dn, "kind": "other"})
        return sorted(members, key=lambda e: e["name"].lower())

    def member_of(self, dn):
        found = self._search(dn, "base", "(objectClass=*)", ["memberOf", "primaryGroupID"])
        return sorted(all_values(found[0], "memberOf"), key=str.lower) if found else []

    def set_membership(self, group_dn, member_dn, add=True):
        import ldb
        message = ldb.Message(ldb.Dn(self.db, group_dn))
        flag = ldb.FLAG_MOD_ADD if add else ldb.FLAG_MOD_DELETE
        message["member"] = ldb.MessageElement(member_dn, flag, "member")
        self._modify(message)

    # Computers and OUs
    def create_computer(self, parent_dn, name, description=""):
        name = check_account(name.rstrip("$"))
        if len(name) > 15:
            raise AdminError(_("Computer names have at most 15 characters"))
        self._guard(self.db.newcomputer, name, computerou=self._relative(parent_dn),
                    description=check_value(description) or None)

    def create_ou(self, parent_dn, name, description=""):
        import ldb
        name = check_name(name)
        dn = ldb.Dn(self.db, parent_dn)
        dn.add_child(ldb.Dn(self.db, "OU=placeholder"))
        dn.set_component(0, "OU", name)
        self._guard(self.db.create_ou, str(dn), description=check_value(description) or None)
        return str(dn)

    # Any object
    def move(self, dn, new_parent_dn):
        import ldb
        old = ldb.Dn(self.db, dn)
        new = ldb.Dn(self.db, new_parent_dn)
        new.add_child(ldb.Dn(self.db, "CN=placeholder"))
        new.set_component(0, old.get_rdn_name(), old.get_rdn_value())
        self._guard(self.db.rename, old, new)
        return str(new)

    def rename(self, dn, new_name):
        import ldb
        old = ldb.Dn(self.db, dn)
        new = old.parent()
        new.add_child(ldb.Dn(self.db, "CN=placeholder"))
        new.set_component(0, old.get_rdn_name(), check_name(new_name))
        self._guard(self.db.rename, old, new)
        return str(new)

    def delete(self, dn):
        """One object; an OU must be empty (no tree delete from here)."""
        import ldb
        self._guard(self.db.delete, ldb.Dn(self.db, dn))

    # Account tab
    def account_options(self, dn):
        found = self._search(dn, "base", "(|(objectClass=user)(objectClass=computer))",
                             ["userAccountControl", "pwdLastSet", "accountExpires", "lockoutTime", "objectClass"])
        if not found:
            raise AdminError(_("Account options exist for users and computers only"))
        message = found[0]
        uac = int(first(message, "userAccountControl", "0"))
        expires = filetime(first(message, "accountExpires", "0"))
        options = {name: bool(uac & bit) for name, bit in UAC_OPTIONS.items()}
        options.update(disabled=bool(uac & ACCOUNTDISABLE), must_change=first(message, "pwdLastSet", "1") == "0",
                       expires=(expires - timedelta(microseconds=1)).date().isoformat() if expires else "",
                       locked=int(first(message, "lockoutTime", "0") or 0) > 0,
                       computer="computer" in [c.lower() for c in all_values(message, "objectClass")])
        return options

    def set_account_options(self, dn, options):
        """options: any of UAC_OPTIONS (bool), must_change (bool), expires ("" = never, or YYYY-MM-DD)."""
        import ldb
        current = self.account_options(dn)
        found = self._search(dn, "base", "(objectClass=*)", ["userAccountControl"])
        uac = old_uac = int(first(found[0], "userAccountControl", "0"))
        for name, bit in UAC_OPTIONS.items():
            if name in options:
                uac = uac | bit if options[name] else uac & ~bit
        message = ldb.Message(ldb.Dn(self.db, dn))
        if uac != old_uac:
            message["userAccountControl"] = ldb.MessageElement(str(uac), ldb.FLAG_MOD_REPLACE, "userAccountControl")
        if "must_change" in options and bool(options["must_change"]) != current["must_change"]:
            # 0 = change at next logon; -1 = "now" (clears the flag), as ADUC writes it
            message["pwdLastSet"] = ldb.MessageElement("0" if options["must_change"] else "-1", ldb.FLAG_MOD_REPLACE,
                                                       "pwdLastSet")
        if "expires" in options and (options["expires"] or "") != current["expires"]:
            message["accountExpires"] = ldb.MessageElement(str(expiry(options["expires"])), ldb.FLAG_MOD_REPLACE,
                                                           "accountExpires")
        if len(message) == 0:
            return False
        self._modify(message)
        return True

    # LAPS (Microsoft LAPS legacy attributes; Windows LAPS clear-text msLAPS-Password if present)
    def laps(self, dn):
        """The local administrator password AD keeps for a computer, if this account may read it.

        Returned to the caller only to be shown on request; never logged or stored.
        """
        import json
        found = self._search(dn, "base", "(objectClass=computer)",
                             ["ms-Mcs-AdmPwd", "ms-Mcs-AdmPwdExpirationTime", "msLAPS-Password",
                              "msLAPS-PasswordExpirationTime", "msLAPS-EncryptedPassword"])
        if not found:
            raise AdminError(_("LAPS exists for computers only"))
        message = found[0]
        out = {"password": "", "account": "", "expires": "", "kind": "", "encrypted": "msLAPS-EncryptedPassword" in message}
        if "msLAPS-Password" in message:
            try:
                data = json.loads(first(message, "msLAPS-Password"))
                out.update(password=data.get("p", ""), account=data.get("n", ""), kind="Windows LAPS")
            except ValueError:
                pass
            expires = filetime(first(message, "msLAPS-PasswordExpirationTime", "0"))
        else:
            out.update(password=first(message, "ms-Mcs-AdmPwd"), kind="LAPS" if "ms-Mcs-AdmPwd" in message else "")
            expires = filetime(first(message, "ms-Mcs-AdmPwdExpirationTime", "0"))
        if expires:
            out["expires"] = expires.astimezone().strftime("%Y-%m-%d %H:%M")
        if not out["kind"]:
            expiration = first(message, "ms-Mcs-AdmPwdExpirationTime") or first(message, "msLAPS-PasswordExpirationTime")
            out["kind"] = "LAPS" if expiration else ""
        return out

    def laps_reset(self, dn):
        """Asks the computer for a new password at its next refresh: expiration set to now (as LAPS UI does)."""
        import ldb
        found = self._search(dn, "base", "(objectClass=computer)", ["ms-Mcs-AdmPwdExpirationTime",
                                                                     "msLAPS-PasswordExpirationTime"])
        if not found:
            raise AdminError(_("LAPS exists for computers only"))
        attribute = ("msLAPS-PasswordExpirationTime" if "msLAPS-PasswordExpirationTime" in found[0]
                     else "ms-Mcs-AdmPwdExpirationTime")
        now = int(datetime.now(timezone.utc).timestamp() * 10_000_000) + 116444736000000000
        message = ldb.Message(ldb.Dn(self.db, dn))
        message[attribute] = ldb.MessageElement(str(now), ldb.FLAG_MOD_REPLACE, attribute)
        self._modify(message)

    def domain_suffixes(self):
        """UPN suffixes: the domain's DNS name plus the forest's extra suffixes."""
        found = self._search(f"CN=Partitions,{self.db.get_config_basedn()}", "base", "(objectClass=*)", ["uPNSuffixes"])
        suffixes = all_values(found[0], "uPNSuffixes") if found else []
        dns = ".".join(part.split("=", 1)[1] for part in self.base.split(",") if part.upper().startswith("DC="))
        return [dns] + sorted(set(suffixes) - {dns})


def _escape(value):
    import ldb
    return ldb.binary_encode(value)


def _ldb_message(error):
    code, text = (error.args + ("",))[:2] if error.args else (0, "")
    known = {32: _("The object does not exist"), 50: _("Access denied: this account may not make the change"),
             53: _("The directory refused the change (for example a password that does not meet the policy, or an "
                   "OU protected from accidental deletion)"),
             66: _("The container is not empty"), 68: _("An object with that name already exists"),
             19: _("The value does not meet the directory's rules (constraint)"),
             49: _("Kerberos sign-in rejected: sign in again")}
    return known.get(code, _("Directory error %s") % code) + (f" — {text}" if text and code not in known else "")
