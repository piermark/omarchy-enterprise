# SPDX-License-Identifier: MIT
"""Managed enterprise services configured from the Control Center.

Pure functions (no GTK, no privileges): validate the documents the Control Center edits and render
the system files they become. `services-apply` (root, through pkexec) writes them.

- Remote Desktop service (oe-rdp): /etc/oe-rdp/oe-rdp.toml plus start at boot.
- LDAP directory: an SSSD domain for login (any LDAP server, e.g. OpenLDAP or FreeIPA) and the same
  directory as the company address book in Thunderbird.
- Contacts and calendars: CardDAV address book and CalDAV calendar preconfigured in Thunderbird.
  Each user only types their own password the first time.

Thunderbird is configured with Mozilla AutoConfig (defaultPref: users may still change values).
"""
from __future__ import annotations

import ipaddress
import json
import re
import tomllib
from urllib.parse import urlsplit

RDP_CONFIG = "/etc/oe-rdp/oe-rdp.toml"
SSSD_LDAP_SNIPPET = "/etc/sssd/conf.d/50-omarchy-enterprise-ldap.conf"
THUNDERBIRD_DIR = "/usr/lib/thunderbird"
THUNDERBIRD_PREF = THUNDERBIRD_DIR + "/defaults/pref/omarchy-enterprise.js"
THUNDERBIRD_CFG = THUNDERBIRD_DIR + "/omarchy-enterprise.cfg"
LDAP_DOMAIN = "omarchy-ldap"

_GROUP = re.compile(r"^[^\x00-\x1f\x7f,]{1,256}$")
_MEMORY = re.compile(r"^[0-9]{1,15}[KMGT%]?$")
_QUOTA = re.compile(r"^[0-9]{1,5}%$")
_DN = re.compile(r"^[A-Za-z][A-Za-z0-9-]*=[^\x00-\x1f]+$")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


class Invalid(ValueError):
    """A document field is not acceptable; the message names the field."""


def _require(condition, field):
    if not condition:
        raise Invalid(field)


def _groups(value, field="allowed_groups"):
    _require(isinstance(value, list) and all(isinstance(g, str) and _GROUP.match(g.strip()) for g in value), field)
    groups = [g.strip() for g in value]
    _require(len(groups) == len({g.lower() for g in groups}), field)
    return groups


# ------------------------------------------------------------------------------------------- RDP

RDP_DEFAULTS = {
    "enabled_at_boot": True,
    "session_mode": "workstation",
    "allowed_groups": [],
    "max_sessions": 10,
    "single_session_per_user": True,
    "disconnected_timeout_minutes": 120,
    "idle_timeout_minutes": 0,
    "allow_ip_logon": True,
    "session_memory_max": "25%",
    "session_tasks_max": 4096,
    "session_cpu_quota": "200%",
    "seat_resolution": "client",
    "drive_redirection": True,
    "printer_redirection": True,
    "printer_format": "postscript",
    "microphone_redirection": True,
}

# What the printers of the RDP client receive (a generic CUPS driver on the Omarchy side).
PRINTER_FORMATS = ("postscript", "pcl", "pdf")


def rdp_validate(document):
    """Normalizes a Remote Desktop service document; raises Invalid(field)."""
    _require(isinstance(document, dict), "document")
    unknown = set(document) - set(RDP_DEFAULTS)
    _require(not unknown, ", ".join(sorted(unknown)))
    doc = RDP_DEFAULTS | document
    _require(isinstance(doc["enabled_at_boot"], bool), "enabled_at_boot")
    _require(doc["session_mode"] in ("workstation", "multisession"), "session_mode")
    doc["allowed_groups"] = _groups(doc["allowed_groups"])
    _require(doc["allowed_groups"], "allowed_groups")
    _require(isinstance(doc["max_sessions"], int) and 1 <= doc["max_sessions"] <= 200, "max_sessions")
    _require(isinstance(doc["single_session_per_user"], bool), "single_session_per_user")
    minutes = doc["disconnected_timeout_minutes"]
    _require(isinstance(minutes, int) and 0 <= minutes <= 10080, "disconnected_timeout_minutes")
    idle = doc["idle_timeout_minutes"]
    _require(isinstance(idle, int) and 0 <= idle <= 10080, "idle_timeout_minutes")
    _require(isinstance(doc["allow_ip_logon"], bool), "allow_ip_logon")
    _require(isinstance(doc["session_memory_max"], str) and _MEMORY.match(doc["session_memory_max"]), "session_memory_max")
    tasks = doc["session_tasks_max"]
    _require(isinstance(tasks, int) and 64 <= tasks <= 1_000_000, "session_tasks_max")
    _require(isinstance(doc["session_cpu_quota"], str) and _QUOTA.match(doc["session_cpu_quota"]), "session_cpu_quota")
    _require(doc["seat_resolution"] in ("client", "monitor"), "seat_resolution")
    _require(isinstance(doc["drive_redirection"], bool), "drive_redirection")
    _require(isinstance(doc["printer_redirection"], bool), "printer_redirection")
    _require(doc["printer_format"] in PRINTER_FORMATS, "printer_format")
    _require(isinstance(doc["microphone_redirection"], bool), "microphone_redirection")
    return doc


def _toml_string(value):
    # JSON strings are valid TOML basic strings for the characters accepted above.
    return json.dumps(value, ensure_ascii=False)


def rdp_render(document):
    """The /etc/oe-rdp/oe-rdp.toml read by the oe-rdp service (start at boot is not part of it)."""
    doc = rdp_validate(document)
    lines = [
        "# Omarchy Enterprise — Remote Desktop service (oe-rdp).",
        "# Written by the Omarchy Enterprise Control Center; edit there.",
        f"session_mode = {_toml_string(doc['session_mode'])}",
        "allowed_groups = [" + ", ".join(_toml_string(g) for g in doc["allowed_groups"]) + "]",
        f"max_sessions = {doc['max_sessions']}",
        f"single_session_per_user = {'true' if doc['single_session_per_user'] else 'false'}",
        f"disconnected_timeout_minutes = {doc['disconnected_timeout_minutes']}",
        f"idle_timeout_minutes = {doc['idle_timeout_minutes']}",
        f"allow_ip_logon = {'true' if doc['allow_ip_logon'] else 'false'}",
        f"session_memory_max = {_toml_string(doc['session_memory_max'])}",
        f"session_tasks_max = {doc['session_tasks_max']}",
        f"session_cpu_quota = {_toml_string(doc['session_cpu_quota'])}",
        f"seat_resolution = {_toml_string(doc['seat_resolution'])}",
        f"drive_redirection = {'true' if doc['drive_redirection'] else 'false'}",
        f"printer_redirection = {'true' if doc['printer_redirection'] else 'false'}",
        f"printer_format = {_toml_string(doc['printer_format'])}",
        f"microphone_redirection = {'true' if doc['microphone_redirection'] else 'false'}",
    ]
    return "\n".join(lines) + "\n"


def rdp_parse(text, *, enabled_at_boot=True):
    """Reads an existing oe-rdp.toml back into a Control Center document."""
    data = tomllib.loads(text)
    document = {key: data[key] for key in RDP_DEFAULTS if key in data}
    document["enabled_at_boot"] = enabled_at_boot
    return rdp_validate(document)


# ------------------------------------------------------------------------------------------ LDAP

LDAP_DEFAULTS = {
    "servers": [],
    "search_base": "",
    "ca_certificate": "",
    "bind_dn": "",
    "allowed_groups": [],
    "use_for_login": True,
    "use_as_address_book": True,
    "address_book_name": "Company directory",
}


def _ldap_uri(uri):
    parts = urlsplit(uri)
    _require(parts.scheme in ("ldap", "ldaps") and parts.hostname and not parts.path.strip("/")
             and not parts.query and not parts.fragment and not parts.username, "servers")
    host = parts.hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        _require(_HOST.match(host), "servers")
    _require(parts.port is None or 1 <= parts.port <= 65535, "servers")
    return f"{parts.scheme}://{parts.netloc}"


def ldap_validate(document):
    """Normalizes an LDAP directory document; the bind password is never part of it."""
    _require(isinstance(document, dict), "document")
    unknown = set(document) - set(LDAP_DEFAULTS)
    _require(not unknown, ", ".join(sorted(unknown)))
    doc = LDAP_DEFAULTS | document
    _require(isinstance(doc["servers"], list) and 1 <= len(doc["servers"]) <= 8, "servers")
    doc["servers"] = [_ldap_uri(str(uri).strip()) for uri in doc["servers"]]
    base = str(doc["search_base"]).strip()
    _require(base and all(_DN.match(part.strip()) for part in base.split(",")), "search_base")
    doc["search_base"] = base
    ca = str(doc["ca_certificate"]).strip()
    _require(not ca or (ca.startswith("/") and ".." not in ca and "\n" not in ca), "ca_certificate")
    doc["ca_certificate"] = ca
    bind = str(doc["bind_dn"]).strip()
    _require(not bind or all(_DN.match(part.strip()) for part in bind.split(",")), "bind_dn")
    doc["bind_dn"] = bind
    doc["allowed_groups"] = _groups(doc["allowed_groups"])
    _require(isinstance(doc["use_for_login"], bool) and isinstance(doc["use_as_address_book"], bool), "use")
    _require(doc["use_for_login"] or doc["use_as_address_book"], "use")
    if doc["use_for_login"]:
        # Without TLS the bind and user passwords would cross the network in clear text.
        _require(all(uri.startswith("ldaps://") for uri in doc["servers"]) or doc["ca_certificate"], "servers")
        _require(doc["allowed_groups"], "allowed_groups")
    name = str(doc["address_book_name"]).strip()
    _require(0 < len(name) <= 80 and not any(c in name for c in '"\\\n'), "address_book_name")
    doc["address_book_name"] = name
    return doc


def _ini_value(value):
    _require("\n" not in value and "\r" not in value, "value")
    return value


def sssd_render(document, *, bind_password_present):
    """SSSD domain for LDAP logins (enabled by itself: the AD domain stays untouched).

    The bind password, when needed, is appended by services-apply from its standard input, so it
    never appears in the Control Center's files.
    """
    doc = ldap_validate(document)
    _require(doc["use_for_login"], "use_for_login")
    starttls = not all(uri.startswith("ldaps://") for uri in doc["servers"])
    lines = [
        "# Omarchy Enterprise — LDAP directory for logins. Written by the Control Center.",
        f"[domain/{LDAP_DOMAIN}]",
        "enabled = true",
        "id_provider = ldap",
        "auth_provider = ldap",
        "chpass_provider = ldap",
        "access_provider = simple",
        "simple_allow_groups = " + _ini_value(", ".join(doc["allowed_groups"])),
        "ldap_uri = " + ", ".join(doc["servers"]),
        "ldap_search_base = " + _ini_value(doc["search_base"]),
        "ldap_tls_reqcert = demand",
        f"ldap_id_use_start_tls = {'true' if starttls else 'false'}",
        "cache_credentials = true",
        "use_fully_qualified_names = true",
        "fallback_homedir = /home/%u",
        "default_shell = /bin/bash",
    ]
    if doc["ca_certificate"]:
        lines.append("ldap_tls_cacert = " + _ini_value(doc["ca_certificate"]))
    if doc["bind_dn"]:
        lines.append("ldap_default_bind_dn = " + _ini_value(doc["bind_dn"]))
        if bind_password_present:
            lines.append("ldap_default_authtok_type = password")
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------------- DAV (vCard)

DAV_DEFAULTS = {
    "carddav_url": "",
    "carddav_name": "Contacts",
    "caldav_url": "",
    "caldav_name": "Calendar",
}


def _dav_url(url, field):
    url = str(url).strip()
    if not url:
        return ""
    probe = url.replace("{user}", "user")
    parts = urlsplit(probe)
    _require(parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
             and not parts.fragment and '"' not in url and "\\" not in url and "\n" not in url, field)
    _require(url.count("{user}") <= 1, field)
    return url


def dav_validate(document):
    _require(isinstance(document, dict), "document")
    unknown = set(document) - set(DAV_DEFAULTS)
    _require(not unknown, ", ".join(sorted(unknown)))
    doc = DAV_DEFAULTS | document
    doc["carddav_url"] = _dav_url(doc["carddav_url"], "carddav_url")
    doc["caldav_url"] = _dav_url(doc["caldav_url"], "caldav_url")
    for field in ("carddav_name", "caldav_name"):
        name = str(doc[field]).strip()
        _require(0 < len(name) <= 80 and not any(c in name for c in '"\\\n'), field)
        doc[field] = name
    return doc


def _js_url(url):
    """JavaScript expression for a URL that may contain {user} (the login name without @domain)."""
    if "{user}" not in url:
        return json.dumps(url)
    before, after = url.split("{user}")
    return f'{json.dumps(before)} + oeUser + {json.dumps(after)}'


def thunderbird_render(ldap=None, dav=None):
    """(pref file, AutoConfig file) for Thunderbird; None when nothing is configured."""
    ldap = ldap_validate(ldap) if ldap else None
    dav = dav_validate(dav) if dav else None
    use_ldap = bool(ldap and ldap["use_as_address_book"])
    use_card = bool(dav and dav["carddav_url"])
    use_cal = bool(dav and dav["caldav_url"])
    if not (use_ldap or use_card or use_cal):
        return None
    pref = "\n".join([
        "// Omarchy Enterprise — enables the AutoConfig file below. Written by the Control Center.",
        'pref("general.config.filename", "omarchy-enterprise.cfg");',
        'pref("general.config.obscure_value", 0);',
        'pref("general.config.sandbox_enabled", true);',
    ]) + "\n"
    cfg = [
        "// Omarchy Enterprise — Thunderbird defaults. Written by the Control Center (first line must be a comment).",
        'var oeUser = (getenv("USER") || "").split("@")[0];',
    ]
    if use_ldap:
        server = ldap["servers"][0]
        cfg += [
            'defaultPref("ldap_2.servers.omarchy_ldap.description", ' + json.dumps(ldap["address_book_name"]) + ");",
            'defaultPref("ldap_2.servers.omarchy_ldap.uri", '
            + json.dumps(f"{server}/{ldap['search_base']}??sub?(objectclass=*)") + ");",
            'defaultPref("ldap_2.servers.omarchy_ldap.dirType", 0);',
            'defaultPref("ldap_2.servers.omarchy_ldap.filename", "omarchy_ldap.mab");',
            'defaultPref("ldap_2.autoComplete.useDirectory", true);',
            'defaultPref("ldap_2.autoComplete.directoryServer", "ldap_2.servers.omarchy_ldap");',
        ]
        if ldap["bind_dn"]:
            cfg.append('defaultPref("ldap_2.servers.omarchy_ldap.auth.dn", ' + json.dumps(ldap["bind_dn"]) + ");")
    if use_card:
        cfg += [
            'defaultPref("ldap_2.servers.omarchy_carddav.description", ' + json.dumps(dav["carddav_name"]) + ");",
            'defaultPref("ldap_2.servers.omarchy_carddav.dirType", 102);',
            'defaultPref("ldap_2.servers.omarchy_carddav.filename", "omarchy_carddav.sqlite");',
            'defaultPref("ldap_2.servers.omarchy_carddav.carddav.url", ' + _js_url(dav["carddav_url"]) + ");",
            'defaultPref("ldap_2.servers.omarchy_carddav.carddav.username", oeUser);',
        ]
    if use_cal:
        cfg += [
            'defaultPref("calendar.registry.omarchy-caldav.type", "caldav");',
            'defaultPref("calendar.registry.omarchy-caldav.name", ' + json.dumps(dav["caldav_name"]) + ");",
            'defaultPref("calendar.registry.omarchy-caldav.uri", ' + _js_url(dav["caldav_url"]) + ");",
            'defaultPref("calendar.registry.omarchy-caldav.username", oeUser);',
            'defaultPref("calendar.registry.omarchy-caldav.cache.enabled", true);',
        ]
    return pref, "\n".join(cfg) + "\n"


# ---------------------------------------------------------------------------------------- vCard

def vcard_count(data: bytes):
    """Number of contacts in a .vcf file; raises Invalid if it is not a vCard file."""
    _require(len(data) <= 32 * 1024 * 1024, "vcf")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    lines = [line.strip().upper() for line in text.splitlines()]
    begins = sum(1 for line in lines if line == "BEGIN:VCARD")
    ends = sum(1 for line in lines if line == "END:VCARD")
    _require(begins and begins == ends, "vcf")
    return begins
