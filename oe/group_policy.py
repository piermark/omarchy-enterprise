# SPDX-License-Identifier: MIT
"""Group Policy for Omarchy: gpupdate and gpresult for the settings of the Omarchy Enterprise ADMX.

Like Windows, the PC asks the domain which Group Policy Objects apply to its computer account (site,
domain and OU links, enforced links, blocked inheritance, security filtering: Samba's own client code
in samba.gp.gpclass, with the machine account's Kerberos credentials), copies their files from SYSVOL
(SMB with signing) and reads Machine\\Registry.pol of each one, in order of application: a later GPO
wins over an earlier one. Only values under Software\\Policies\\OmarchyEnterprise are used; they are the
policies of the OmarchyEnterprise.admx template (Computer Configuration > Administrative Templates >
Omarchy Enterprise):

  Remote Desktop   on/off, allowed AD groups, separate desktops, sessions, timeouts, logons by IP
  SSH              on/off for domain accounts, allowed groups, Kerberos tickets
  Proxy            on/off, host, port, exceptions
  Firewall         networks allowed to reach Remote Desktop (ufw rules "omarchy-enterprise: gpo rdp")
  Administrators   AD groups that administer the PC (sudo, polkit)
  Login screen     Enterprise login screen on/off
  Windows apps     engine of each app (Wine on the PC, Windows VM, automatic), whether users may change it,
                   Wine runtime (system Wine or umu-launcher), shared folder of the installers (/etc/omarchy-enterprise/windows-apps-policy.json)

Each area is applied only if a GPO configures it and only when its value differs from the PC's
(no service restart when nothing changed). A policy that is no longer configured leaves the last
value in place (the firewall rules it created and the Windows apps policy file are removed). The result is kept in
/var/lib/omarchy-enterprise/group-policy.json, readable by every user: GPO names and settings, no
secrets (policies carry none). A timer refreshes every 90 minutes, as Windows does.
"""
from __future__ import annotations

import json
import os
import re
import time

from . import browser_sso, enterprise_services as es, network_drives, password_expiry, screen_lock, update_policy
from . import firewall, laps, login_screen, os_report, proxy, remote_shell, wine_apps
from . import workstation_setup as ws

ROOT = "software\\policies\\omarchyenterprise"
STATE = "/var/lib/omarchy-enterprise/group-policy.json"
TIMER = "omarchy-enterprise-gpupdate.timer"
TEMPLATES = "/usr/share/omarchy-enterprise/group-policy"
GPO_LABEL = "gpo rdp"
GUID = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
DOMAIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
AREAS = ("rdp", "ssh", "proxy", "firewall", "admins", "login_screen", "browser_sso", "password_expiry", "screen_lock", "network_drives", "update_policy", "winapps")


class Unavailable(RuntimeError):
    """The domain or SYSVOL cannot be reached; nothing was changed."""


# ------------------------------------------------------------------ Registry.pol

REG_SZ, REG_EXPAND_SZ, REG_DWORD, REG_DWORD_BIG_ENDIAN, REG_QWORD = 1, 2, 4, 5, 11


def parse_registry_pol(raw):
    """[(key, value, data)] from a Registry.pol file ([MS-GPREG] 2.2.1: "PReg", version 1, then entries
    "[key;value;type;size;data]" with UTF-16LE text and little-endian numbers). Raises ValueError."""
    import struct
    if len(raw) < 8 or raw[:4] != b"PReg" or struct.unpack_from("<I", raw, 4)[0] != 1:
        raise ValueError("not a Registry.pol file")
    def char(position, expected):
        if raw[position:position + 2] != expected.encode("utf-16-le"):
            raise ValueError(f"malformed entry at byte {position}")
        return position + 2
    def text(position):
        end = position
        while True:
            if end + 2 > len(raw):
                raise ValueError("unterminated string")
            if raw[end:end + 2] == b"\x00\x00":
                return raw[position:end].decode("utf-16-le", "replace"), end + 2
            end += 2
    entries, position = [], 8
    while position < len(raw):
        position = char(position, "[")
        key, position = text(position)
        position = char(position, ";")
        value, position = text(position)
        position = char(position, ";")
        kind = struct.unpack_from("<I", raw, position)[0]
        position = char(position + 4, ";")
        size = struct.unpack_from("<I", raw, position)[0]
        position = char(position + 4, ";")
        data = raw[position:position + size]
        if len(data) != size:
            raise ValueError("truncated data")
        position = char(position + size, "]")
        if kind == REG_DWORD and size >= 4:
            data = struct.unpack_from("<I", data)[0]
        elif kind == REG_DWORD_BIG_ENDIAN and size >= 4:
            data = struct.unpack_from(">I", data)[0]
        elif kind == REG_QWORD and size >= 8:
            data = struct.unpack_from("<Q", data)[0]
        elif kind in (REG_SZ, REG_EXPAND_SZ):
            data = data.decode("utf-16-le", "replace").rstrip("\x00")
        entries.append((key, value, data))
    return entries


def _text(data):
    if isinstance(data, bytes):
        return data.decode("utf-16-le", "replace").rstrip("\x00")
    return str(data)


def merge(gpos):
    """[(gpo, [(key, value, data)])] in order of application → {key: {value: data}} (lower-case names)."""
    keys = {}
    for _gpo, entries in gpos:
        for key, value, data in entries:
            key = key.strip("\\").lower()
            if not key.startswith((ROOT, laps.LEGACY)):
                continue
            values = keys.setdefault(key, {})
            name = (value or "").lower()
            if name == "**delvals.":
                values.clear()
            elif name.startswith("**del."):
                values.pop(name[6:], None)
            elif name.startswith("**"):
                continue
            else:
                values[name] = data
    return keys


def _section(keys, name):
    return keys.get(f"{ROOT}\\{name}".lower())


def _list(keys, name):
    values = _section(keys, name) or {}
    def order(item):
        return (0, int(item[0])) if item[0].isdigit() else (1, item[0])
    return [_text(data).strip() for _name, data in sorted(values.items(), key=order) if _text(data).strip()]


def _flag(values, name):
    data = values.get(name.lower())
    return None if data is None else bool(int(data) if not isinstance(data, (bytes, str)) else int(_text(data) or 0))


def _number(values, name):
    data = values.get(name.lower())
    if data is None:
        return None
    return int(data) if not isinstance(data, (bytes, str)) else int(_text(data))


def _string(values, name):
    data = values.get(name.lower())
    return None if data is None else _text(data).strip()


def settings(keys, domain):
    """The Omarchy Enterprise settings configured by Group Policy ({area: values}); absent = not configured."""
    out = {}
    qualify = lambda groups: [g.lower() if "@" in g else f"{g.lower()}@{domain}" for g in groups]
    rdp = _section(keys, "RemoteDesktop")
    if rdp and _flag(rdp, "Enabled") is not None:
        area = {"enabled": _flag(rdp, "Enabled")}
        groups = qualify(_list(keys, "RemoteDesktop\\AllowedGroups"))
        if groups:
            area["allowed_groups"] = groups
        if _flag(rdp, "Multisession") is not None:
            area["session_mode"] = "multisession" if _flag(rdp, "Multisession") else "workstation"
        for name, field in (("MaxSessions", "max_sessions"), ("DisconnectedTimeoutMinutes", "disconnected_timeout_minutes"),
                            ("IdleTimeoutMinutes", "idle_timeout_minutes")):
            if _number(rdp, name) is not None:
                area[field] = _number(rdp, name)
        if _flag(rdp, "AllowIpLogon") is not None:
            area["allow_ip_logon"] = _flag(rdp, "AllowIpLogon")
        if _flag(rdp, "ClientPrinters") is not None:
            area["printer_redirection"] = _flag(rdp, "ClientPrinters")
        printer_format = (_string(rdp, "PrinterFormat") or "").lower()
        if printer_format in es.PRINTER_FORMATS:
            area["printer_format"] = printer_format
        out["rdp"] = area
    ssh = _section(keys, "SSH")
    if ssh and _flag(ssh, "Enabled") is not None:
        out["ssh"] = {"enabled": _flag(ssh, "Enabled"), "groups": qualify(_list(keys, "SSH\\Groups")),
                      "kerberos": _flag(ssh, "Kerberos") is not False}
    px = _section(keys, "Proxy")
    if px and _flag(px, "Enabled") is not None:
        out["proxy"] = {"enabled": _flag(px, "Enabled"), "host": _string(px, "Host") or "",
                        "port": _number(px, "Port") or 3128, "exceptions": _list(keys, "Proxy\\Exceptions")}
    fw = _section(keys, "Firewall")
    if fw and _flag(fw, "Enabled") is not None:
        out["firewall"] = {"enabled": _flag(fw, "Enabled"), "rdp_from": _list(keys, "Firewall\\RemoteDesktopFrom")}
    admins = _list(keys, "Administrators\\Groups")
    if admins:
        out["admins"] = {"groups": [g.split("@")[0].lower() for g in admins]}
    login = _section(keys, "LoginScreen")
    if login and _flag(login, "Enterprise") is not None:
        out["login_screen"] = {"enterprise": _flag(login, "Enterprise")}
    apps = _section(keys, "WindowsApps")
    if apps and _flag(apps, "Enabled"):
        engines = {}
        for name, data in sorted((_section(keys, "WindowsApps\\Engines") or {}).items()):
            value = _text(data).strip().lower()
            if value in wine_apps.ENGINES and re.fullmatch(r"[a-z0-9][a-z0-9 ._+-]{0,79}", name):
                engines[name] = value
        default = (_string(apps, "DefaultEngine") or "auto").lower()
        out["winapps"] = {"default_engine": default if default in wine_apps.ENGINES else "auto",
                          "allow_user_choice": _flag(apps, "AllowUserChoice") is not False,
                          "engines": engines, "installer_share": (_string(apps, "InstallerShare") or "")[:400],
                          "allow_download": _flag(apps, "AllowDownload") is not False,
                          "wine_runtime": "umu" if (_string(apps, "WineRuntime") or "").lower() == "umu" else "system"}
    bsso = _section(keys, "BrowserSSO")
    if bsso and _flag(bsso, "Enabled") is not None:
        out["browser_sso"] = {
            "enabled": _flag(bsso, "Enabled"),
            "allowlist": _list(keys, "BrowserSSO\\Allowlist"),
            "delegated": _list(keys, "BrowserSSO\\Delegated"),
            "allow_non_fqdn": bool(_flag(bsso, "AllowNonFQDN")),
        }
    pexp = _section(keys, "PasswordExpiry")
    if pexp and _flag(pexp, "Enabled") is not None:
        out["password_expiry"] = {
            "enabled": _flag(pexp, "Enabled"),
            "warn_days": _number(pexp, "WarnDays") or password_expiry.DEFAULTS["warn_days"],
            "check_interval_hours": _number(pexp, "CheckIntervalHours") or password_expiry.DEFAULTS["check_interval_hours"],
        }
    slock = _section(keys, "ScreenLock")
    if slock and (_flag(slock, "Enabled") is not None or _flag(slock, "BannerEnabled") is not None):
        out["screen_lock"] = {
            "enabled": bool(_flag(slock, "Enabled")),
            "idle_timeout_minutes": _number(slock, "IdleTimeoutMinutes") or screen_lock.DEFAULTS["idle_timeout_minutes"],
            "dpms_off_minutes": _number(slock, "DpmsOffMinutes") or 0,
            "banner_enabled": bool(_flag(slock, "BannerEnabled")),
            "banner_title": _string(slock, "BannerTitle") or "",
            "banner_text": _string(slock, "BannerText") or "",
        }
    ndrives = _section(keys, "NetworkDrives")
    if ndrives and _flag(ndrives, "Enabled") is not None:
        out["network_drives"] = {
            "enabled": _flag(ndrives, "Enabled"),
            "timeout_seconds": _number(ndrives, "TimeoutSeconds") or network_drives.DEFAULTS["timeout_seconds"],
            "drives": _list(keys, "NetworkDrives\\Drives"),
        }
    upol = _section(keys, "UpdatePolicy")
    if upol and _flag(upol, "Enabled") is not None:
        out["update_policy"] = {
            "enabled": _flag(upol, "Enabled"),
            "mode": (_string(upol, "Mode") or "notify").lower(),
            "window_start": _string(upol, "WindowStart") or update_policy.DEFAULTS["window_start"],
            "window_end": _string(upol, "WindowEnd") or update_policy.DEFAULTS["window_end"],
            "days": _string(upol, "Days") or ",".join(update_policy.DAYS_ORDER),
            "snapshot_before_apply": _flag(upol, "SnapshotBeforeApply") is not False,
            "allow_domain_critical": bool(_flag(upol, "AllowDomainCritical")),
            "extra_excluded": _list(keys, "UpdatePolicy\\ExtraExcluded"),
        }
    return out


# ------------------------------------------------------------------ applying

def _apply_rdp(host, write, restore, ok, wanted, lines):
    from . import services_apply as sa
    if not update_policy.rdp_installed(host.root):
        lines.append("Remote Desktop: " + ("not applied, omarchy-enterprise-rdp is not installed" if wanted["enabled"]
                                           else "off (unchanged)"))
        return False
    path = host.path(es.RDP_CONFIG)
    boot = ok(host.run("systemctl", "is-enabled", "--quiet", "oe-rdp"))
    try:
        current = es.rdp_parse(path.read_text(encoding="utf-8"), enabled_at_boot=boot) if path.exists() else None
    except (es.Invalid, ValueError):
        current = None
    base = dict(current or es.RDP_DEFAULTS)
    desired = dict(base, **{k: v for k, v in wanted.items() if k != "enabled"}, enabled_at_boot=wanted["enabled"])
    if not wanted["enabled"] and not desired.get("allowed_groups"):
        if not boot:
            lines.append("Remote Desktop: off (unchanged)")
            return False
        host.run("systemctl", "disable", "--now", "oe-rdp")
        lines.append("Remote Desktop: turned off")
        return True
    desired = es.rdp_validate(desired)
    if current is not None and es.rdp_validate(current) == desired:
        lines.append("Remote Desktop: unchanged")
        return False
    lines += ["Remote Desktop:"] + [f"  {line}" for line in sa.apply_rdp(host, desired)]
    return True


def _apply_ssh(host, write, restore, ok, wanted, lines):
    current = remote_shell.status(host)
    if not wanted["enabled"]:
        if not current["domain_ssh"]:
            lines.append("SSH for domain accounts: off (unchanged)")
            return False
        lines += remote_shell.disable(host, write, restore, ok)
        return True
    groups = remote_shell.check_groups(wanted["groups"])
    if current["domain_ssh"] and sorted(current["groups"]) == sorted(groups) and current["kerberos"] == wanted["kerberos"]:
        lines.append("SSH for domain accounts: unchanged")
        return False
    lines += remote_shell.enable(host, write, restore, ok, groups, kerberos=wanted["kerberos"])
    return True


def _apply_proxy(host, write, restore, ok, wanted, lines):
    current = proxy.status(host)
    if not wanted["enabled"]:
        if not current["enabled"]:
            lines.append("Proxy: off (unchanged)")
            return False
        lines += proxy.disable(host, write, restore, ok)
        return True
    chosen = proxy.check(wanted["host"], wanted["port"], wanted["exceptions"])
    if current["enabled"] and (current["host"], int(current["port"]), list(current["exceptions"])) == chosen:
        lines.append("Proxy: unchanged")
        return False
    lines += proxy.enable(host, write, restore, ok, *chosen)
    return True


def _apply_firewall(host, ok, wanted, lines):
    wanted_from = [] if not wanted or not wanted["enabled"] else [firewall.check_address(a) for a in wanted["rdp_from"]]
    ours = [r for r in firewall.status(host)["rules"] if r.get("comment") == firewall.COMMENT_PREFIX + GPO_LABEL]
    present = {r["from"] for r in ours}
    changed = False
    for source in wanted_from:
        if source not in present:
            lines += firewall.allow(host, ok, service="rdp", source=source, label=GPO_LABEL)
            changed = True
    for rule in ours:
        if rule["from"] not in wanted_from:
            lines += firewall.delete(host, ok, action=rule["action"], proto=rule["proto"], port=rule["port"],
                                     source=rule["from"], destination=rule["to"])
            changed = True
    if wanted and not changed:
        lines.append("Firewall (Remote Desktop networks): unchanged")
    return changed


def _apply_admins(host, write, restore, ok, wanted, lines):
    wh = ws.Host(host.root)
    profile = ws.export(wh)
    if sorted(profile["access"]["admin_groups"]) == sorted(wanted["groups"]):
        lines.append("Administrators: unchanged")
        return False
    profile["access"]["admin_groups"] = wanted["groups"]
    ws._administrators(wh, write, restore, ok, ws.validate(profile), lines)
    return True


def _apply_login(host, write, restore, ok, wanted, lines):
    current = login_screen.status(host)
    enterprise = current["display_manager"] == "greetd" and current["greetd_config"] == "enterprise"
    if enterprise == wanted["enterprise"]:
        lines.append("Login screen: unchanged")
        return False
    lines += (login_screen.enable(host, write, restore, ok) if wanted["enterprise"] else login_screen.disable(host, ok))
    lines.append("Login screen: takes effect at the next restart")
    return True


def _apply_browser_sso(host, wanted, lines):
    current = browser_sso.read_config(host.root)
    desired = browser_sso.validate(wanted)
    if not desired["enabled"] or not desired["allowlist"]:
        st = browser_sso.status(host.root)
        if not current["enabled"] and not st["firefox_active"] and not st["chromium_files"]:
            lines.append("Browser Kerberos SSO: off (unchanged)")
            return False
        lines += ["Browser Kerberos SSO:"] + [f"  {line}" for line in browser_sso.disable(root=host.root)]
        return True
    if current == desired and browser_sso.status(host.root)["chromium_files"]:
        lines.append("Browser Kerberos SSO: unchanged")
        return False
    lines += ["Browser Kerberos SSO:"] + [f"  {line}" for line in browser_sso.apply(desired, root=host.root)]
    return True


def _apply_password_expiry(host, wanted, lines):
    current = password_expiry.read_config(host.root)
    desired = password_expiry.validate(wanted)
    st = password_expiry.status(host.root)
    if not desired["enabled"]:
        if not current["enabled"] and not st["timer_installed"]:
            lines.append("Password expiry notice: off (unchanged)")
            return False
        lines += ["Password expiry notice:"] + [f"  {line}" for line in password_expiry.disable(root=host.root)]
        return True
    if current == desired and st["timer_enabled"]:
        lines.append("Password expiry notice: unchanged")
        return False
    lines += ["Password expiry notice:"] + [f"  {line}" for line in password_expiry.apply(desired, root=host.root)]
    return True


def _apply_screen_lock(host, wanted, lines):
    current = screen_lock.read_config(host.root)
    # Not available without hypridle/hyprlock: tried again at every refresh, so it starts once they are installed.
    desired, notes = screen_lock.without_unavailable_lock(screen_lock.validate(wanted))
    lines += notes
    st = screen_lock.status(host.root)
    want_lock = desired["enabled"]
    want_banner = desired["banner_enabled"] and bool(desired["banner_text"])
    if not want_lock and not want_banner:
        if not current["enabled"] and not current["banner_enabled"] and not st["service_enabled"] and not st["banner_present"]:
            lines.append("Screen lock & login banner: off (unchanged)")
            return False
        lines += ["Screen lock & login banner:"] + [f"  {line}" for line in screen_lock.disable(root=host.root)]
        return True
    if current == desired and st["service_enabled"] == want_lock and st["banner_present"] == want_banner:
        lines.append("Screen lock & login banner: unchanged")
        return False
    lines += ["Screen lock & login banner:"] + [f"  {line}" for line in screen_lock.apply(desired, root=host.root)]
    return True


def _apply_network_drives(host, wanted, lines):
    current = network_drives.read_config(host.root)
    desired = network_drives.validate(wanted)
    st = network_drives.status(host.root)
    if not desired["enabled"] or not desired["drives"]:
        if not current["enabled"] and not st["service_installed"]:
            lines.append("Network drives at login: off (unchanged)")
            return False
        lines += ["Network drives at login:"] + [f"  {line}" for line in network_drives.disable(root=host.root)]
        return True
    if current == desired and st["service_enabled"]:
        lines.append("Network drives at login: unchanged")
        return False
    lines += ["Network drives at login:"] + [f"  {line}" for line in network_drives.apply(desired, root=host.root)]
    return True


def _apply_update_policy(host, wanted, lines):
    current = update_policy.read_config(host.root)
    desired = update_policy.validate(wanted)
    st = update_policy.status(host.root)
    if not desired["enabled"]:
        if not current["enabled"] and not st["timer_installed"]:
            lines.append("Update policy: off (unchanged)")
            return False
        lines += ["Update policy:"] + [f"  {line}" for line in update_policy.disable(root=host.root)]
        return True
    if current == desired and st["timer_enabled"]:
        lines.append("Update policy: unchanged")
        return False
    lines += ["Update policy:"] + [f"  {line}" for line in update_policy.apply(desired, root=host.root)]
    return True


def _apply_winapps(host, write, wanted, lines):
    """Writes (or removes, when no GPO configures it any more) the Windows apps policy read by every user."""
    path = host.path(wine_apps.POLICY)
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = None
    if wanted is None:
        if current is None:
            return False
        path.unlink()
        lines.append("Windows apps: policy removed (each user chooses the engine again)")
        return True
    if current == wanted:
        lines.append("Windows apps: unchanged")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    write(host, wine_apps.POLICY, json.dumps(wanted, indent=2, sort_keys=True) + "\n", 0o644)
    lines.append(f"Windows apps: default engine {wanted['default_engine']}, {len(wanted['engines'])} app rules, "
                 + ("users may choose" if wanted["allow_user_choice"] else "users may not choose")
                 + ("" if wanted.get("allow_download", True) else ", downloads off"))
    return True


def apply(host, write, restore, ok, configured, previous=(), dry_run=False):
    """Applies the configured areas; returns (lines, changed areas, errors). One failing area does not stop the others."""
    lines, changed, errors = [], [], []
    steps = (("rdp", lambda w: _apply_rdp(host, write, restore, ok, w, lines)),
             ("ssh", lambda w: _apply_ssh(host, write, restore, ok, w, lines)),
             ("proxy", lambda w: _apply_proxy(host, write, restore, ok, w, lines)),
             ("admins", lambda w: _apply_admins(host, write, restore, ok, w, lines)),
             ("login_screen", lambda w: _apply_login(host, write, restore, ok, w, lines)),
             ("browser_sso", lambda w: _apply_browser_sso(host, w, lines)),
             ("password_expiry", lambda w: _apply_password_expiry(host, w, lines)),
             ("screen_lock", lambda w: _apply_screen_lock(host, w, lines)),
             ("network_drives", lambda w: _apply_network_drives(host, w, lines)),
             ("update_policy", lambda w: _apply_update_policy(host, w, lines)))
    for area, step in steps:
        if area not in configured:
            continue
        if dry_run:
            lines.append(f"{area}: would apply {json.dumps(configured[area], sort_keys=True)}")
            continue
        try:
            if step(configured[area]):
                changed.append(area)
        except (RuntimeError, ValueError, OSError, es.Invalid, ws.Invalid) as error:
            errors.append(f"{area}: {error}")
    if "winapps" in configured or "winapps" in previous:
        wanted = configured.get("winapps")
        if dry_run:
            lines.append(f"winapps: would apply {json.dumps(wanted, sort_keys=True)}")
        else:
            try:
                if _apply_winapps(host, write, wanted, lines):
                    changed.append("winapps")
            except (RuntimeError, ValueError, OSError) as error:
                errors.append(f"winapps: {error}")
    if ("firewall" in configured or "firewall" in previous) and firewall.status(host)["installed"]:
        if dry_run:
            lines.append(f"firewall: would apply {json.dumps(configured.get('firewall'), sort_keys=True)}")
        else:
            try:
                if _apply_firewall(host, ok, configured.get("firewall"), lines):
                    changed.append("firewall")
            except (RuntimeError, ValueError) as error:
                errors.append(f"firewall: {error}")
    return lines, changed, errors


# ------------------------------------------------------------------ the domain (Samba)

def sysvol_path(file_sys_path):
    """\\\\domain\\SysVol\\domain\\Policies\\{GUID} → ("domain/Policies/{GUID}") or None if unexpected."""
    parts = [p for p in (file_sys_path or "").replace("/", "\\").split("\\") if p]
    lower = [p.lower() for p in parts]
    if "sysvol" not in lower:
        return None
    rest = parts[lower.index("sysvol") + 1:]
    if len(rest) != 3 or rest[1].lower() != "policies" or ".." in rest or not GUID.fullmatch(rest[2]):
        return None
    if not DOMAIN.fullmatch(rest[0]):
        return None
    return "/".join(rest)


def _read_registry_pol(host, dc, path, directory):
    """Machine/Registry.pol of one GPO through smbclient with the machine account; None if absent or denied."""
    local = os.path.join(directory, "registry.pol")
    if os.path.exists(local):
        os.unlink(local)
    result = host.run("smbclient", f"//{dc}/SysVol", "--machine-pass", "-m", "SMB3",
                      "--option=client signing=required", "-c", f'get "{path}/Machine/Registry.pol" "{local}"',
                      timeout=60)
    if not os.path.exists(local):
        # smbclient also prints harmless warnings (e.g. "ldb: Failed to connect to .../secrets.ldb"): keep the NT status.
        output = (result.stdout + result.stderr).splitlines()
        status = [line.strip() for line in output if "NT_STATUS" in line]
        return None, (status[-1] if status else f"smbclient exit {result.returncode}")
    with open(local, "rb") as stream:
        return stream.read(), ""


def fetch_from_domain(host):
    """(dc, [(gpo description, [(key, value, data)])]) for this computer, from AD and SYSVOL (root: machine account).

    The list of GPOs comes from Samba's client code (samba.gp.gpclass, LDAP with the machine account); only
    Machine/Registry.pol of each GPO is copied, with smbclient and SMB signing: a GPO folder may hold files the
    computer is not allowed to read, and Samba's own copy of whole folders stops on them.
    """
    import tempfile
    try:
        from samba.credentials import Credentials
        from samba.gp import gpclass
        from samba.param import LoadParm
    except ImportError as error:
        raise Unavailable(f"Samba's Python modules are missing ({error})") from error
    lp = LoadParm()
    lp.load_default()
    creds = Credentials()
    creds.guess(lp)
    creds.set_machine_account(lp)
    try:
        dc = gpclass.get_dc_hostname(creds, lp)
        gpos = gpclass.get_gpo_list(dc, creds, lp, creds.get_username())
    except Exception as error:  # samba raises its own types (NTSTATUSError, LdbError, RuntimeError)
        raise Unavailable(f"cannot read the list of Group Policy Objects from the domain: {error}") from error
    if not DOMAIN.fullmatch(dc or ""):
        raise Unavailable(f"unexpected domain controller name: {dc!r}")
    out = []
    with tempfile.TemporaryDirectory(prefix="oe-gpo-") as directory:
        os.chmod(directory, 0o700)
        for gpo in gpos:
            if not gpo.file_sys_path:
                continue
            description = {"guid": gpo.name, "name": gpo.display_name or gpo.name}
            path = sysvol_path(gpo.file_sys_path)
            entries = []
            if path is None:
                description["note"] = "unexpected SYSVOL path: skipped"
            else:
                raw, reason = _read_registry_pol(host, dc, path, directory)
                if raw is None:
                    description["note"] = "no computer settings" if "NOT_FOUND" in reason else reason
                else:
                    try:
                        entries = parse_registry_pol(raw)
                    except (ValueError, IndexError, __import__("struct").error) as error:
                        description["note"] = f"unreadable Registry.pol: {error}"
            description["omarchy_settings"] = sum(1 for k, _v, _d in entries if k.strip("\\").lower().startswith(ROOT))
            out.append((description, entries))
    return dc, out


def update(host, write, restore, ok, *, fetch=None, dry_run=False, now=time.time, laps_directory=None, laps_reset=False):
    """gpupdate: read, apply, record. Returns the report lines and the recorded state."""
    smb = ws.ini_sections(ws._read(ws.Host(host.root), ws.SMB_CONF)).get("global", {})
    domain = smb.get("realm", "").lower()
    if not domain:
        raise Unavailable("this PC is not in a domain")
    previous = read_state(host)
    dc, gpos = fetch() if fetch else fetch_from_domain(host)
    keys = merge(gpos)
    configured = settings(keys, domain)
    laps_settings = laps.policy(keys)
    lines = [f"domain controller: {dc}", f"Group Policy Objects for this computer: {len(gpos)}"]
    lines += [f"  {g['name']} ({g['omarchy_settings']} Omarchy settings{', ' + g['note'] if g.get('note') else ''})"
              for g, _e in gpos]
    applied, changed, errors = apply(host, write, restore, ok, configured,
                                     previous=previous.get("settings", {}), dry_run=dry_run)
    laps_state = {"enabled": laps_settings["enabled"]}
    # One machine-account connection for LAPS and the inventory; with test data (fetch given) only a fake one.
    machine = [laps_directory]

    def machine_directory():
        if machine[0] is None and fetch is None:
            machine[0] = laps.Directory()
        return machine[0]

    if laps_settings["enabled"] and dry_run:
        applied.append(f"LAPS: would check the password of {laps.account(host, laps_settings['account'])} "
                       f"(every {laps_settings['age_days']} days, {laps_settings['length']} characters)")
    elif laps_settings["enabled"]:
        try:
            laps_state = laps.run(host, laps_settings, directory=machine_directory(), force=laps_reset, now=now)
        except Exception as error:  # Samba LDAP errors have their own types; LAPS must not stop the refresh
            laps_state = dict(laps_settings, error=f"{type(error).__name__}: {error}")
        if laps_state.get("ldap_sealed") is True:
            applied.append("LAPS: INFO LDAP transport sealed with Kerberos SASL")
        elif laps_state.get("ldap_sealed") is False:
            applied.append(f"LAPS: INFO {laps_state.get('ldap_warning') or 'LDAP transport fell back to default SASL wrapping'}")
        if laps_state.get("waiting"):
            applied.append(f"LAPS: {laps_state['waiting']}")
        elif laps_state.get("error"):
            errors.append(f"laps: {laps_state['error']}")
        elif laps_state.get("rotated"):
            applied.append(f"LAPS: password of {laps_state['account']} changed ({laps_state['reason']}), stored in Active Directory")
            changed.append("laps")
        else:
            applied.append(f"LAPS: password of {laps_state['account']} valid until "
                           + time.strftime("%Y-%m-%d %H:%M", time.localtime(laps_state["expires"])))
    if dry_run:
        applied.append(f"Inventory: would publish {os_report.OS_NAME} {os_report.version_text(host)}")
    else:
        try:
            directory = machine_directory()
            if directory is not None:
                applied.append(os_report.publish(host, directory))
        except Exception as error:  # never stops the refresh; not an error of the policies
            applied.append(f"Inventory: not published ({type(error).__name__}: {str(error)[:160]})")
    lines += applied + [f"ERROR {e}" for e in errors]
    state = {"time": int(now()), "dc": dc, "gpos": [g for g, _e in gpos], "settings": configured,
             "changed": changed, "errors": errors, "dry_run": dry_run, "laps": laps_state}
    if not dry_run:
        target = host.path(STATE)
        target.parent.mkdir(parents=True, exist_ok=True)
        write(host, STATE, json.dumps(state, indent=2, sort_keys=True) + "\n", 0o644)
        for old in target.parent.glob(target.name + ".bak-*"):
            old.unlink()
    return lines, state


def read_state(host):
    try:
        return json.loads(host.path(STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def status(host):
    state = read_state(host)
    timer = host.run("systemctl", "is-enabled", TIMER)
    return {"last": state, "automatic": (timer.stdout or "").strip() == "enabled"}


def report(state):
    """gpresult text."""
    if not state:
        return "Group Policy has not been applied yet: run `sudo omarchy-enterprise gpupdate`."
    lines = [f"Last refresh: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(state['time']))}"
             + (" (simulation)" if state.get("dry_run") else ""),
             f"Domain controller: {state['dc']}", "", "Applied Group Policy Objects:"]
    lines += [f"  {g['name']}  {g['guid']}" for g in state["gpos"]] or ["  none"]
    lines += ["", "Omarchy Enterprise settings from Group Policy:"]
    if not state["settings"]:
        lines.append("  none configured")
    for area, values in sorted(state["settings"].items()):
        lines.append(f"  {area}: " + ", ".join(f"{k}={v}" for k, v in sorted(values.items())))
    lap = state.get("laps") or {}
    lines += ["", "LAPS (local administrator password in Active Directory):"]
    if not lap.get("enabled"):
        lines.append("  not enabled by Group Policy")
    else:
        if lap.get("waiting"):
            lines.append(f"  {lap['waiting']}")
        lines.append(f"  account {lap.get('account', '?')}, every {lap.get('age_days')} days"
                     + (f", valid until {time.strftime('%Y-%m-%d %H:%M', time.localtime(lap['expires']))}" if lap.get("expires") else ""))
    if state.get("errors"):
        lines += ["", "Errors:"] + [f"  {e}" for e in state["errors"]]
    return "\n".join(lines)
