# SPDX-License-Identifier: MIT
"""ADSI Edit and the Attribute Editor / Security tabs: any object in any naming context, its raw
attributes, and its access control list.

Values are edited as text, one per line. Attributes the schema marks as binary, system-only or
constructed are shown but not editable here, and nTSecurityDescriptor is changed only through the
Security functions below (whole access entries, never raw bytes).
"""
from __future__ import annotations

import ldb

from . import AdminError
from ..control_center.localization import _
from .directory import _ldb_message, all_values, check_value, first

HIDDEN_BINARY = {"objectsid", "objectguid", "ntsecuritydescriptor", "msds-generationid", "usercertificate",
                 "thumbnailphoto", "jpegphoto", "logonhours", "msexchmailboxsecuritydescriptor", "replpropertymetadata",
                 "repluptodatevector", "repsfrom", "repsto", "dnsrecord", "dnsproperty", "msds-revealedusers",
                 "sidhistory", "tokengroups", "msds-trustforesttrustinfo", "pkiexpirationperiod", "pkioverlapperiod",
                 "pkikeyusage", "cacertificate", "authorityrevocationlist", "certificaterevocationlist",
                 "msds-keycredentiallink", "unicodepwd", "dbcspwd", "ntpwdhistory", "lmpwdhistory", "supplementalcredentials",
                 "msds-managedpassword", "currentvalue", "priorvalue", "trustauthincoming", "trustauthoutgoing",
                 "initialauthincoming", "initialauthoutgoing", "schemaidguid", "attributesecurityguid", "rightsguid",
                 "invocationid", "objectclasscategory", "msds-allowedtoactonbehalfofotheridentity", "msds-replattributemetadata"}

# Well-known SIDs (the names Windows shows)
WELL_KNOWN = {"S-1-1-0": "Everyone", "S-1-5-7": "ANONYMOUS LOGON", "S-1-5-9": "ENTERPRISE DOMAIN CONTROLLERS",
              "S-1-5-10": "SELF", "S-1-5-11": "Authenticated Users", "S-1-5-18": "SYSTEM",
              "S-1-5-32-544": "BUILTIN\\Administrators", "S-1-5-32-548": "BUILTIN\\Account Operators",
              "S-1-5-32-549": "BUILTIN\\Server Operators", "S-1-5-32-550": "BUILTIN\\Print Operators",
              "S-1-5-32-554": "BUILTIN\\Pre-Windows 2000 Compatible Access",
              "S-1-5-32-560": "BUILTIN\\Windows Authorization Access Group",
              "S-1-5-32-561": "BUILTIN\\Terminal Server License Servers", "S-1-3-0": "CREATOR OWNER"}

# Permission presets offered when adding an entry (what the Security tab's check boxes write)
EXTENDED = {"reset_password": "00299570-246d-11d0-a768-00aa006e0529",
            "change_password": "ab721a53-1e2f-11d0-9819-00aa0040529b",
            "apply_group_policy": "edacfd8f-ffb3-11d1-b41d-00a0c968f939"}
PROPERTIES = {"member": "bf9679c0-0de6-11d0-a285-00aa003049e2",
              "lockoutTime": "28630ebf-41d5-11d1-a9c1-0000f80367c1",
              "userAccountControl": "bf967a68-0de6-11d0-a285-00aa003049e2"}
PRESETS = ("full_control", "read", "write", "reset_password", "change_password", "write_members",
           "unlock", "enable_disable", "apply_group_policy")


def _security():
    from samba.dcerpc import security
    return security


def mask_names(mask):
    s = _security()
    if mask & s.SEC_ADS_GENERIC_ALL_DS == s.SEC_ADS_GENERIC_ALL_DS or mask & 0x10000000:
        return ["full control"]
    names = []
    for bit, name in ((s.SEC_ADS_READ_PROP, "read properties"), (s.SEC_ADS_WRITE_PROP, "write properties"),
                      (s.SEC_ADS_CREATE_CHILD, "create child objects"), (s.SEC_ADS_DELETE_CHILD, "delete child objects"),
                      (s.SEC_ADS_LIST, "list contents"), (s.SEC_ADS_LIST_OBJECT, "list object"),
                      (s.SEC_ADS_SELF_WRITE, "validated write"), (s.SEC_ADS_CONTROL_ACCESS, "extended right"),
                      (s.SEC_ADS_DELETE_TREE, "delete subtree"), (0x00010000, "delete"),
                      (0x00020000, "read permissions"), (0x00040000, "modify permissions"),
                      (0x00080000, "modify owner")):
        if mask & bit:
            names.append(name)
    return names or [f"0x{mask:08x}"]


class Adsi:
    def __init__(self, directory):
        self.directory = directory
        self.db = directory.db
        self._names = {}
        self._guids = None

    def _search(self, *args, **kwargs):
        return self.directory._search(*args, **kwargs)

    # Tree
    def naming_contexts(self):
        root = self._search("", "base", "(objectClass=*)", ["namingContexts", "defaultNamingContext",
                                                              "configurationNamingContext", "schemaNamingContext"])[0]
        order = [first(root, "defaultNamingContext"), first(root, "configurationNamingContext"),
                 first(root, "schemaNamingContext")]
        others = sorted(set(all_values(root, "namingContexts")) - set(order), key=str.lower)
        labels = {order[0]: _("Default naming context"), order[1]: _("Configuration"), order[2]: _("Schema")}
        return [{"dn": dn, "label": labels.get(dn, dn)} for dn in order + others if dn]

    def children(self, dn, limit=2000):
        found = self._search(dn, "one", "(objectClass=*)", ["objectClass", "name"], [f"paged_results:1:{limit}"])
        rows = []
        for message in found:
            classes = all_values(message, "objectClass")
            rows.append({"dn": str(message.dn), "rdn": str(message.dn).split(",", 1)[0],
                         "class": classes[-1] if classes else ""})
        return sorted(rows, key=lambda r: r["rdn"].lower())

    # Attribute editor
    def _schema_flags(self):
        """attribute name (lower) → (single valued, editable as text)"""
        if self._guids is None:
            schema = str(self.db.get_schema_basedn())
            found = self._search(schema, "one", "(objectClass=attributeSchema)",
                                 ["lDAPDisplayName", "isSingleValued", "attributeSyntax", "systemOnly",
                                  "systemFlags"], ["paged_results:1:1000"])
            text_syntaxes = {"2.5.5.1", "2.5.5.2", "2.5.5.3", "2.5.5.4", "2.5.5.5", "2.5.5.6", "2.5.5.8", "2.5.5.9",
                             "2.5.5.11", "2.5.5.12", "2.5.5.16"}
            flags = {}
            for message in found:
                name = first(message, "lDAPDisplayName").lower()
                constructed = int(first(message, "systemFlags", "0") or 0) & 0x4
                flags[name] = (first(message, "isSingleValued") == "TRUE",
                               first(message, "attributeSyntax") in text_syntaxes
                               and first(message, "systemOnly") != "TRUE" and not constructed
                               and name not in HIDDEN_BINARY)
            self._guids = flags
        return self._guids

    def attributes(self, dn):
        found = self._search(dn, "base", "(objectClass=*)", ["*"])
        if not found:
            raise AdminError(_("The object no longer exists"))
        message = found[0]
        flags = self._schema_flags()
        rows = []
        for attribute in sorted(message.keys(), key=str.lower):
            if attribute.lower() in ("dn", "distinguishedname") and attribute != "distinguishedName":
                continue
            single, editable = flags.get(attribute.lower(), (True, False))
            values = shown_values(attribute, message[attribute])
            rows.append({"name": attribute, "values": values, "single": single,
                         "editable": editable and attribute.lower() not in HIDDEN_BINARY})
        return rows

    def set_attribute(self, dn, attribute, values):
        """values: list of strings; [] clears the attribute."""
        flags = self._schema_flags()
        single, editable = flags.get(attribute.lower(), (True, False))
        if not editable:
            raise AdminError(_("%s cannot be changed here") % attribute)
        values = [check_value(v) for v in values if v.strip()]
        if single and len(values) > 1:
            raise AdminError(_("%s takes a single value") % attribute)
        message = ldb.Message(ldb.Dn(self.db, dn))
        if values:
            message[attribute] = ldb.MessageElement(values, ldb.FLAG_MOD_REPLACE, attribute)
        else:
            message[attribute] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE, attribute)
        self.directory._modify(message)

    # Security
    def _descriptor(self, dn, which=7):
        from samba.ndr import ndr_unpack
        found = self._search(dn, "base", "(objectClass=*)", ["nTSecurityDescriptor"], [f"sd_flags:1:{which}"])
        if not found or "nTSecurityDescriptor" not in found[0]:
            raise AdminError(_("The security descriptor cannot be read with this account"))
        return ndr_unpack(_security().descriptor, found[0]["nTSecurityDescriptor"][0])

    def sid_name(self, sid):
        sid = str(sid)
        if sid in WELL_KNOWN:
            return _(WELL_KNOWN[sid])
        if sid not in self._names:
            try:
                found = self._search(f"<SID={sid}>", "base", "(objectClass=*)", ["sAMAccountName", "name"])
            except AdminError:
                found = []
            self._names[sid] = (first(found[0], "sAMAccountName") or first(found[0], "name")) if found else sid
        return self._names[sid]

    def guid_name(self, guid):
        guid = str(guid).lower()
        for table in (EXTENDED, PROPERTIES):
            for name, value in table.items():
                if value == guid:
                    return name
        if guid == "00000000-0000-0000-0000-000000000000":
            return ""
        return guid

    def access(self, dn):
        s = _security()
        sd = self._descriptor(dn)
        entries = []
        for index, ace in enumerate(sd.dacl.aces if sd.dacl else []):
            allow = ace.type in (s.SEC_ACE_TYPE_ACCESS_ALLOWED, s.SEC_ACE_TYPE_ACCESS_ALLOWED_OBJECT)
            deny = ace.type in (s.SEC_ACE_TYPE_ACCESS_DENIED, s.SEC_ACE_TYPE_ACCESS_DENIED_OBJECT)
            if not (allow or deny):
                continue
            target = ""
            inherited_type = ""
            if ace.type in (s.SEC_ACE_TYPE_ACCESS_ALLOWED_OBJECT, s.SEC_ACE_TYPE_ACCESS_DENIED_OBJECT):
                if ace.object.flags & s.SEC_ACE_OBJECT_TYPE_PRESENT:
                    target = self.guid_name(ace.object.type)
                if ace.object.flags & s.SEC_ACE_INHERITED_OBJECT_TYPE_PRESENT:
                    inherited_type = str(ace.object.inherited_type)
            entries.append({"index": index, "trustee": self.sid_name(ace.trustee), "sid": str(ace.trustee),
                            "allow": allow, "rights": mask_names(ace.access_mask), "target": target,
                            "inherited": bool(ace.flags & s.SEC_ACE_FLAG_INHERITED_ACE),
                            "applies_to_children": bool(ace.flags & s.SEC_ACE_FLAG_CONTAINER_INHERIT),
                            "only_children": bool(ace.flags & s.SEC_ACE_FLAG_INHERIT_ONLY) or bool(inherited_type)})
        return {"owner": self.sid_name(sd.owner_sid) if sd.owner_sid else "",
                "protected": bool(sd.type & s.SEC_DESC_DACL_PROTECTED), "entries": entries}

    def resolve_sid(self, name):
        """A user, group or computer name (sAMAccountName, name or UPN) → its SID."""
        from samba.ndr import ndr_unpack
        name = check_value(name)
        if not name:
            raise AdminError(_("Type a user or group name"))
        for known, label in WELL_KNOWN.items():
            if name.lower() in (label.lower(), label.split("\\")[-1].lower()):
                return known
        escaped = ldb.binary_encode(name)
        found = self._search(self.directory.base, "sub",
                             f"(&(objectSid=*)(|(sAMAccountName={escaped})(sAMAccountName={escaped}$)"
                             f"(userPrincipalName={escaped})(name={escaped})))", ["objectSid"])
        if len(found) != 1:
            raise AdminError(_("No single user or group matches “%s”") % name)
        return str(ndr_unpack(_security().dom_sid, found[0]["objectSid"][0]))

    def add_access(self, dn, trustee, preset, allow=True, children=False):
        s = _security()
        if preset not in PRESETS:
            raise AdminError(_("Unknown permission"))
        sid = self.resolve_sid(trustee)
        aces = []

        def ace(mask, object_guid=None):
            entry = s.ace()
            entry.trustee = s.dom_sid(sid)
            entry.access_mask = mask
            entry.flags = s.SEC_ACE_FLAG_CONTAINER_INHERIT if children else 0
            if object_guid:
                entry.type = s.SEC_ACE_TYPE_ACCESS_ALLOWED_OBJECT if allow else s.SEC_ACE_TYPE_ACCESS_DENIED_OBJECT
                entry.object.flags = s.SEC_ACE_OBJECT_TYPE_PRESENT
                from samba.dcerpc import misc
                entry.object.type = misc.GUID(object_guid)
            else:
                entry.type = s.SEC_ACE_TYPE_ACCESS_ALLOWED if allow else s.SEC_ACE_TYPE_ACCESS_DENIED
            aces.append(entry)

        if preset == "full_control":
            ace(s.SEC_ADS_GENERIC_ALL_DS | 0x000F0000)
        elif preset == "read":
            ace(s.SEC_ADS_READ_PROP | s.SEC_ADS_LIST | s.SEC_ADS_LIST_OBJECT | 0x00020000)
        elif preset == "write":
            ace(s.SEC_ADS_WRITE_PROP | s.SEC_ADS_SELF_WRITE)
        elif preset in EXTENDED:
            ace(s.SEC_ADS_CONTROL_ACCESS, EXTENDED[preset])
            if preset == "apply_group_policy":
                ace(s.SEC_ADS_READ_PROP | s.SEC_ADS_LIST | s.SEC_ADS_LIST_OBJECT | 0x00020000)
        elif preset == "write_members":
            ace(s.SEC_ADS_WRITE_PROP | s.SEC_ADS_READ_PROP, PROPERTIES["member"])
        elif preset == "unlock":
            ace(s.SEC_ADS_WRITE_PROP | s.SEC_ADS_READ_PROP, PROPERTIES["lockoutTime"])
        elif preset == "enable_disable":
            ace(s.SEC_ADS_WRITE_PROP | s.SEC_ADS_READ_PROP, PROPERTIES["userAccountControl"])
        sd = self._descriptor(dn, 4)
        self._write_dacl(dn, canonical(sd, list(sd.dacl.aces if sd.dacl else []) + aces))

    def remove_access(self, dn, index):
        sd = self._descriptor(dn, 4)
        aces = list(sd.dacl.aces)
        if not 0 <= index < len(aces):
            raise AdminError(_("The entry no longer exists: refresh"))
        s = _security()
        if aces[index].flags & s.SEC_ACE_FLAG_INHERITED_ACE:
            raise AdminError(_("Inherited entries are changed on the parent object"))
        self._write_dacl(dn, canonical(sd, [ace for position, ace in enumerate(aces) if position != index]))

    def _write_dacl(self, dn, sd):
        from samba.ndr import ndr_pack
        message = ldb.Message(ldb.Dn(self.db, dn))
        message["nTSecurityDescriptor"] = ldb.MessageElement(ndr_pack(sd), ldb.FLAG_MOD_REPLACE, "nTSecurityDescriptor")
        try:
            self.db.modify(message, controls=["sd_flags:1:4"])
        except ldb.LdbError as error:
            raise AdminError(_ldb_message(error)) from error


def canonical(sd, aces):
    """A new descriptor (pidl structures are not safe to edit in place) whose DACL is in Windows' canonical
    order: explicit deny, explicit allow, then the inherited entries as they were."""
    s = _security()
    deny = (s.SEC_ACE_TYPE_ACCESS_DENIED, s.SEC_ACE_TYPE_ACCESS_DENIED_OBJECT)
    explicit = [a for a in aces if not a.flags & s.SEC_ACE_FLAG_INHERITED_ACE]
    inherited = [a for a in aces if a.flags & s.SEC_ACE_FLAG_INHERITED_ACE]
    rebuilt = s.descriptor()
    rebuilt.revision = sd.revision
    for ace in [a for a in explicit if a.type in deny] + [a for a in explicit if a.type not in deny] + inherited:
        rebuilt.dacl_add(ace)
    rebuilt.type = sd.type | rebuilt.type
    return rebuilt


def shown_values(attribute, element):
    """Values as text: SIDs and GUIDs in their usual form, other binary values as hex (truncated)."""
    from samba.ndr import ndr_unpack
    name = attribute.lower()
    shown = []
    for value in element:
        raw = bytes(value) if not isinstance(value, bytes) else value
        try:
            if name in ("objectsid", "sidhistory"):
                shown.append(str(ndr_unpack(_security().dom_sid, raw)))
                continue
            if name in ("objectguid", "schemaidguid", "attributesecurityguid", "invocationid"):
                from samba.dcerpc import misc
                shown.append(str(ndr_unpack(misc.GUID, raw)))
                continue
        except Exception:
            pass
        if name in HIDDEN_BINARY:
            shown.append(_("(binary, %d bytes)") % len(raw))
            continue
        try:
            shown.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            shown.append(raw[:32].hex(" ") + (" …" if len(raw) > 32 else ""))
    return shown
