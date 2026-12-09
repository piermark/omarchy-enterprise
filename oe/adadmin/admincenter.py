# SPDX-License-Identifier: MIT
"""Active Directory Administrative Center: the AD Recycle Bin and password policies (the domain's
policy, read-only here because the Default Domain Policy GPO owns it, and fine-grained Password
Settings Objects)."""
from __future__ import annotations

import ldb

from . import AdminError
from ..control_center.localization import _
from .directory import all_values, check_name, first

RECYCLE_BIN_GUID = "766ddcd8-acd0-445e-f3b9-a7f9b6744f2a"
TICKS_PER_MINUTE = 600_000_000
TICKS_PER_DAY = TICKS_PER_MINUTE * 60 * 24

# Password Settings Object fields: key → (attribute, unit) where unit is count|bool|days|minutes
PSO_FIELDS = {
    "precedence": ("msDS-PasswordSettingsPrecedence", "count"),
    "min_length": ("msDS-MinimumPasswordLength", "count"),
    "history": ("msDS-PasswordHistoryLength", "count"),
    "complexity": ("msDS-PasswordComplexityEnabled", "bool"),
    "reversible": ("msDS-PasswordReversibleEncryptionEnabled", "bool"),
    "min_age_days": ("msDS-MinimumPasswordAge", "days"),
    "max_age_days": ("msDS-MaximumPasswordAge", "days"),
    "lockout_threshold": ("msDS-LockoutThreshold", "count"),
    "lockout_window_minutes": ("msDS-LockoutObservationWindow", "minutes"),
    "lockout_duration_minutes": ("msDS-LockoutDuration", "minutes"),
}
PSO_DEFAULTS = {"precedence": 10, "min_length": 12, "history": 24, "complexity": True, "reversible": False,
                "min_age_days": 1, "max_age_days": 90, "lockout_threshold": 10, "lockout_window_minutes": 15,
                "lockout_duration_minutes": 15}


def from_ticks(value, unit):
    """AD stores intervals as negative 100-ns counts; 'never' is the minimum 64-bit value."""
    value = abs(int(value or 0))
    if value >= 0x7FFFFFFFFFFFFFFF:
        return 0
    return value // (TICKS_PER_DAY if unit == "days" else TICKS_PER_MINUTE)


def to_ticks(value, unit):
    return str(-int(value) * (TICKS_PER_DAY if unit == "days" else TICKS_PER_MINUTE))


def decode(message, key):
    attribute, unit = PSO_FIELDS[key]
    raw = first(message, attribute)
    if unit == "bool":
        return raw.upper() == "TRUE"
    if unit in ("days", "minutes"):
        return from_ticks(raw, unit)
    return int(raw or 0)


def encode(key, value):
    attribute, unit = PSO_FIELDS[key]
    if unit == "bool":
        return attribute, "TRUE" if value else "FALSE"
    try:
        number = int(str(value).strip())
    except ValueError as error:
        raise AdminError(_("%s must be a whole number") % key) from error
    limits = {"precedence": (1, 2 ** 31 - 1), "min_length": (0, 255), "history": (0, 1024),
              "lockout_threshold": (0, 65535)}
    low, high = limits.get(key, (0, 99999))
    if not low <= number <= high:
        raise AdminError(_("%(key)s must be between %(low)s and %(high)s") % {"key": key, "low": low, "high": high})
    return attribute, (to_ticks(number, unit) if unit in ("days", "minutes") else str(number))


class AdminCenter:
    def __init__(self, directory):
        self.directory = directory
        self.db = directory.db
        self.config = str(self.db.get_config_basedn())

    def _search(self, *args, **kwargs):
        return self.directory._search(*args, **kwargs)

    # Recycle Bin
    @property
    def feature_dn(self):
        return f"CN=Recycle Bin Feature,CN=Optional Features,CN=Directory Service,CN=Windows NT,CN=Services,{self.config}"

    def recycle_bin_enabled(self):
        found = self._search(f"CN=Partitions,{self.config}", "base", "(objectClass=*)", ["msDS-EnabledFeature"])
        return any(v.lower() == self.feature_dn.lower() for v in all_values(found[0], "msDS-EnabledFeature")) if found else False

    def enable_recycle_bin(self):
        """Forest-wide and irreversible (as in Windows): the caller must have confirmed."""
        message = ldb.Message(ldb.Dn(self.db, ""))
        message["enableOptionalFeature"] = ldb.MessageElement(f"CN=Partitions,{self.config}:{RECYCLE_BIN_GUID}",
                                                              ldb.FLAG_MOD_ADD, "enableOptionalFeature")
        self.directory._modify(message)

    def deleted_objects(self, text="", limit=1000):
        expression = "(&(isDeleted=TRUE)(!(isRecycled=TRUE)))"
        if text.strip():
            expression = f"(&{expression}(msDS-LastKnownRDN=*{ldb.binary_encode(text.strip())}*))"
        found = self._search(f"CN=Deleted Objects,{self.directory.base}", "one", expression,
                             ["msDS-LastKnownRDN", "lastKnownParent", "objectClass", "whenChanged"],
                             ["show_deleted:1", f"paged_results:1:{limit}"])
        rows = []
        for message in found:
            classes = all_values(message, "objectClass")
            rows.append({"dn": str(message.dn), "name": first(message, "msDS-LastKnownRDN"),
                         "parent": first(message, "lastKnownParent"), "class": classes[-1] if classes else "",
                         "deleted": first(message, "whenChanged")})
        return sorted(rows, key=lambda r: r["deleted"], reverse=True)

    def restore(self, dn, name, parent, new_parent=None):
        """Back to its last parent (or new_parent) with its last name, like Restore / Restore To."""
        deleted = ldb.Dn(self.db, dn)
        target = ldb.Dn(self.db, new_parent or parent)
        target.add_child(ldb.Dn(self.db, "CN=placeholder"))
        target.set_component(0, deleted.get_rdn_name(), name)
        message = ldb.Message(deleted)
        message["isDeleted"] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE, "isDeleted")
        message["distinguishedName"] = ldb.MessageElement(str(target), ldb.FLAG_MOD_REPLACE, "distinguishedName")
        self.directory._modify(message, ["show_deleted:1"])
        return str(target)

    # Password policies
    def domain_policy(self):
        found = self._search(self.directory.base, "base", "(objectClass=*)",
                             ["minPwdLength", "pwdHistoryLength", "pwdProperties", "maxPwdAge", "minPwdAge",
                              "lockoutThreshold", "lockoutDuration", "lockOutObservationWindow"])
        message = found[0]
        return {"min_length": int(first(message, "minPwdLength", "0")),
                "history": int(first(message, "pwdHistoryLength", "0")),
                "complexity": bool(int(first(message, "pwdProperties", "0")) & 1),
                "reversible": bool(int(first(message, "pwdProperties", "0")) & 16),
                "min_age_days": from_ticks(first(message, "minPwdAge"), "days"),
                "max_age_days": from_ticks(first(message, "maxPwdAge"), "days"),
                "lockout_threshold": int(first(message, "lockoutThreshold", "0")),
                "lockout_window_minutes": from_ticks(first(message, "lockOutObservationWindow"), "minutes"),
                "lockout_duration_minutes": from_ticks(first(message, "lockoutDuration"), "minutes")}

    @property
    def pso_container(self):
        return f"CN=Password Settings Container,CN=System,{self.directory.base}"

    def password_settings(self):
        attributes = [a for a, _u in PSO_FIELDS.values()] + ["name", "msDS-PSOAppliesTo", "description"]
        found = self._search(self.pso_container, "one", "(objectClass=msDS-PasswordSettings)", attributes)
        rows = []
        for message in found:
            row = {key: decode(message, key) for key in PSO_FIELDS}
            row.update(dn=str(message.dn), name=first(message, "name") or message.dn.get_rdn_value(), description=first(message, "description"),
                       applies_to=all_values(message, "msDS-PSOAppliesTo"))
            rows.append(row)
        return sorted(rows, key=lambda r: (r["precedence"], r["name"].lower()))

    def create_password_settings(self, name, values):
        name = check_name(name)
        dn = ldb.Dn(self.db, self.pso_container)
        dn.add_child(ldb.Dn(self.db, "CN=placeholder"))
        dn.set_component(0, "CN", name)
        message = {"dn": str(dn), "objectClass": "msDS-PasswordSettings"}
        for key in PSO_FIELDS:
            attribute, value = encode(key, values.get(key, PSO_DEFAULTS[key]))
            message[attribute] = value
        self.directory._guard(self.db.add, message)
        return str(dn)

    def update_password_settings(self, dn, values):
        message = ldb.Message(ldb.Dn(self.db, dn))
        for key, value in values.items():
            if key in PSO_FIELDS:
                attribute, encoded = encode(key, value)
                message[attribute] = ldb.MessageElement(encoded, ldb.FLAG_MOD_REPLACE, attribute)
        if len(message):
            self.directory._modify(message)

    def set_applies_to(self, dn, target_dn, add=True):
        message = ldb.Message(ldb.Dn(self.db, dn))
        message["msDS-PSOAppliesTo"] = ldb.MessageElement(target_dn, ldb.FLAG_MOD_ADD if add else ldb.FLAG_MOD_DELETE,
                                                          "msDS-PSOAppliesTo")
        self.directory._modify(message)
