# SPDX-License-Identifier: MIT
"""Configure this PC: join the Active Directory domain and apply the workstation settings.

A *workstation profile* (TOML, no secrets, nothing specific to one computer) describes the domain
and the settings of a reference workstation: who administers the PC, the login screen, Remote
Desktop, SSH and the proxy. `export` builds it from the running workstation; `apply` makes another
PC the same:

1. domain: Samba (member server, machine password synchronised to /etc/krb5.keytab with the
   host and TERMSRV service names), Kerberos, SSSD (Active Directory, GPO access control), the
   AD PAM stacks and nsswitch. A PC already in the domain keeps its trust: the join is skipped.
   The account that joins the PC is typed by the administrator; its password arrives on standard
   input, is used once by kinit for a private ticket cache and is never written or logged;
2. administrators: sudo and polkit for the chosen AD groups;
3. login screen, Remote Desktop, SSH and proxy, through the same code as the Control Center pages.

Every file is written atomically with a timestamped backup. If the join fails, the domain files
written for it are restored.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import tempfile
import tomllib

from . import enterprise_services as es
from . import incoming_rdp, login_screen, proxy, remote_shell

VERSION = 1
SMB_CONF = "/etc/samba/smb.conf"
KRB5_CONF = "/etc/krb5.conf"
SSSD_CONF = "/etc/sssd/sssd.conf"
KEYTAB = "/etc/krb5.keytab"
PAM_AUTH_AD = "/etc/pam.d/system-auth-ad"
PAM_LOGIN_AD = "/etc/pam.d/system-login-ad"
PAM_LOCK = "/etc/pam.d/omarchy-lock-password"
SUDOERS = "/etc/sudoers.d/90-active-directory"
POLKIT = "/etc/polkit-1/rules.d/10-active-directory.rules"
PROVISION = "/etc/omarchy-enterprise/provision.json"
NSS_LINES = "/etc/omarchy-enterprise/nsswitch-ad.lines"
NSS_RESTORE = "/usr/lib/omarchy-enterprise/nsswitch-ad-restore"
RDP_SETUP = "/usr/bin/oe-rdp-setup"
MAX_PROFILE = 64 * 1024

DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")
WORKGROUP = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,14}")
COMPUTER = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,14}")
ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
GROUP = re.compile(r"[^\x00-\x1f\"\\,]{1,128}")
OU_PART = re.compile(r"[^\x00-\x1f\"\\/=,+<>;#]{1,64}")
HOST = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")

PAM_AUTH_AD_TEXT = """#%PAM-1.0
# Omarchy Enterprise: domain accounts through SSSD, local accounts as before (written by `omarchy-enterprise workstation apply`).

auth     [success=1 default=ignore] pam_localuser.so
auth     [success=done default=die] pam_sss.so
auth     substack system-auth

account  [success=1 default=ignore] pam_localuser.so
account  [success=done default=die] pam_sss.so
account  substack system-auth

password [success=1 default=ignore] pam_localuser.so
password [success=done default=die] pam_sss.so
password substack system-auth

session  [success=1 default=ignore] pam_localuser.so
session  required pam_mkhomedir.so umask=0077
session  include system-auth
"""
PAM_LOGIN_AD_TEXT = """#%PAM-1.0
# Omarchy Enterprise: Arch's system-login with the domain stack (written by `omarchy-enterprise workstation apply`).

auth       required   pam_shells.so
auth       requisite  pam_nologin.so
auth       substack    system-auth-ad

account    required   pam_access.so
account    required   pam_nologin.so
account    substack    system-auth-ad

password   substack    system-auth-ad

session    optional   pam_loginuid.so
session    optional   pam_keyinit.so       force revoke
session    substack    system-auth-ad
session    optional   pam_lastlog2.so      silent
session    optional   pam_motd.so
session    optional   pam_mail.so          dir=/var/spool/mail standard quiet
session    optional   pam_umask.so
-session   optional   pam_systemd.so
session    required   pam_env.so
"""
PAM_LOCK_TEXT = """#%PAM-1.0
# Omarchy Enterprise: Omarchy's lock screen unlocks domain accounts too.

auth       substack    system-auth-ad
account    include     system-login-ad
"""
NSS_LINES_TEXT = "passwd: files systemd sss\ngroup: files [SUCCESS=merge] systemd sss\n"


class Invalid(ValueError):
    """A profile or input value that cannot be used; the message names the field."""


# ---------------------------------------------------------------- profile

def default_profile():
    return {
        "version": VERSION,
        "domain": {"name": "", "workgroup": "", "ou": "", "controllers": []},
        "access": {"admin_groups": ["domain admins"], "gpo_access_control": "enforcing",
                   "cache_credentials": False, "home": "/home/%d/%u", "shell": "/bin/bash"},
        "login_screen": {"enabled": True},
        "rdp": dict(es.RDP_DEFAULTS, enabled=False),
        "ssh": {"enabled": False, "groups": ["domain admins"], "kerberos": True},
        "proxy": {"enabled": False, "host": "", "port": 3128, "exceptions": []},
    }


def _strings(value, field, pattern=GROUP):
    if not isinstance(value, list) or not all(isinstance(v, str) and pattern.fullmatch(v.strip()) for v in value):
        raise Invalid(field)
    return [v.strip() for v in value]


def _short_group(name, domain):
    """'Domain Admins@example.com' or 'domain admins' -> 'domain admins' (SSSD names are lower case)."""
    base, _, suffix = name.strip().partition("@")
    if suffix and suffix.lower() != domain:
        raise Invalid(f"group {name!r} is not in {domain}")
    return base.strip().lower()


def validate(profile):
    """A complete, normalised profile; raises Invalid naming the first wrong field."""
    if not isinstance(profile, dict) or profile.get("version") != VERSION:
        raise Invalid("version")
    out = default_profile()
    domain = profile.get("domain") or {}
    name = str(domain.get("name", "")).strip().lower()
    if not DOMAIN.fullmatch(name):
        raise Invalid("domain.name")
    workgroup = str(domain.get("workgroup", "")).strip().upper() or name.split(".")[0].upper()[:15]
    if not WORKGROUP.fullmatch(workgroup):
        raise Invalid("domain.workgroup")
    ou = str(domain.get("ou", "")).strip()
    if ou and not all(OU_PART.fullmatch(part) for part in ou.split("/")):
        raise Invalid("domain.ou")
    controllers = [c.lower() for c in _strings(domain.get("controllers", []), "domain.controllers", HOST)]
    if any(not c.endswith("." + name) for c in controllers):
        raise Invalid("domain.controllers")
    out["domain"] = {"name": name, "workgroup": workgroup, "ou": ou, "controllers": controllers}

    access = profile.get("access") or {}
    admins = [_short_group(g, name) for g in _strings(access.get("admin_groups", out["access"]["admin_groups"]),
                                                       "access.admin_groups")]
    gpo = access.get("gpo_access_control", "enforcing")
    if gpo not in ("enforcing", "permissive", "disabled"):
        raise Invalid("access.gpo_access_control")
    home = str(access.get("home", "/home/%d/%u"))
    shell = str(access.get("shell", "/bin/bash"))
    if not re.fullmatch(r"/[A-Za-z0-9_./%-]{1,100}", home) or not re.fullmatch(r"/[A-Za-z0-9_./-]{1,100}", shell):
        raise Invalid("access.home")
    out["access"] = {"admin_groups": admins, "gpo_access_control": gpo,
                     "cache_credentials": bool(access.get("cache_credentials", False)), "home": home, "shell": shell}

    out["login_screen"] = {"enabled": bool((profile.get("login_screen") or {}).get("enabled", True))}

    rdp = dict(profile.get("rdp") or {})
    enabled = bool(rdp.pop("enabled", False))
    rdp["enabled_at_boot"] = enabled
    if enabled and not rdp.get("allowed_groups"):
        raise Invalid("rdp.allowed_groups")
    try:
        # The service document needs groups; a disabled service keeps the reference's settings without them.
        candidate = {**es.RDP_DEFAULTS, **rdp}
        if not enabled and not candidate["allowed_groups"]:
            candidate["allowed_groups"] = [f"domain users@{name}"]
            out["rdp"] = dict(es.rdp_validate(candidate), enabled=False, allowed_groups=[])
        else:
            out["rdp"] = dict(es.rdp_validate(candidate), enabled=enabled)
    except es.Invalid as error:
        raise Invalid(f"rdp.{error}") from error

    ssh = profile.get("ssh") or {}
    out["ssh"] = {"enabled": bool(ssh.get("enabled", False)),
                  "groups": [_short_group(g, name) for g in _strings(ssh.get("groups", []), "ssh.groups")],
                  "kerberos": bool(ssh.get("kerberos", True))}
    if out["ssh"]["enabled"] and not out["ssh"]["groups"]:
        raise Invalid("ssh.groups")

    px = profile.get("proxy") or {}
    out["proxy"] = {"enabled": bool(px.get("enabled", False)), "host": str(px.get("host", "")).strip(),
                    "port": int(px.get("port", 3128)),
                    "exceptions": _strings(px.get("exceptions", []), "proxy.exceptions",
                                           re.compile(r"[A-Za-z0-9.:/*_-]{1,253}"))}
    if out["proxy"]["enabled"]:
        try:
            proxy.check(out["proxy"]["host"], out["proxy"]["port"], out["proxy"]["exceptions"])
        except ValueError as error:
            raise Invalid(f"proxy: {error}") from error
    return out


def _toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def render(profile):
    profile = validate(profile)
    lines = ["# Omarchy Enterprise workstation profile: domain and settings of a reference workstation.",
             "# No passwords and nothing specific to one computer. Apply it on another PC with the Control Center",
             "# (Configure this PC) or `sudo omarchy-enterprise workstation apply --profile FILE`.",
             f"version = {VERSION}"]
    for section in ("domain", "access", "login_screen", "rdp", "ssh", "proxy"):
        lines += ["", f"[{section}]"]
        for key, value in profile[section].items():
            if section == "rdp" and key == "enabled_at_boot":
                continue
            if value is None:
                continue
            lines.append(f"{key} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def parse(text):
    if len(text.encode("utf-8")) > MAX_PROFILE:
        raise Invalid("profile too large")
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise Invalid(f"profile: {error}") from error
    rdp = document.get("rdp")
    if isinstance(rdp, dict):
        rdp["enabled_at_boot"] = bool(rdp.get("enabled", False))
    return validate(document)


# ---------------------------------------------------------------- rendering of the domain files

def ini_sections(text):
    """{section: {key: value}} of an INI-like file (smb.conf, sssd.conf); later keys win."""
    sections, current = {}, None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        match = re.fullmatch(r"\[([^\]]+)\]", line)
        if match:
            current = sections.setdefault(match.group(1).strip(), {})
            continue
        key, sep, value = line.partition("=")
        if sep and current is not None:
            current[key.strip().lower()] = value.strip()
    return sections


def render_smb(profile, computer):
    domain = profile["domain"]
    servers = " ".join(domain["controllers"]) or "*"
    return f"""# Omarchy Enterprise: Active Directory member (written by `omarchy-enterprise workstation apply`).
# The machine password is kept in Samba's secrets and synchronised to /etc/krb5.keytab with the host and
# TERMSRV (Remote Desktop) service names; Samba renews it every 30 days.
[global]
    password server = {servers}
    workgroup = {domain['workgroup']}
    realm = {domain['name'].upper()}
    security = ADS
    server role = member server
    netbios name = {computer.upper()}

    kerberos method = secrets only
    client ldap sasl wrapping = seal
    sync machine password to keytab = {KEYTAB}:spn_prefixes=host:account_name:sync_spns:sync_kvno:machine_password
    idmap config * : backend = tdb
    idmap config * : range = 2100000000-2100099999
    machine password timeout = 2592000
"""


def render_krb5(profile):
    name = profile["domain"]["name"]
    return f"""# Omarchy Enterprise (written by `omarchy-enterprise workstation apply`).
[libdefaults]
    default_realm = {name.upper()}
    dns_lookup_realm = false
    dns_lookup_kdc = true
    rdns = false
    dns_canonicalize_hostname = false
    forwardable = true

[domain_realm]
    .{name} = {name.upper()}
    {name} = {name.upper()}
"""


def render_sssd(profile, fqdn):
    name = profile["domain"]["name"]
    access = profile["access"]
    return f"""# Omarchy Enterprise: domain accounts (written by `omarchy-enterprise workstation apply`).
[sssd]
services = nss, pam
domains = {name}

[domain/{name}]
id_provider = ad
auth_provider = ad
access_provider = ad
ad_gpo_access_control = {access['gpo_access_control']}
ad_gpo_map_interactive = +omarchy-lock-password
ad_gpo_map_remote_interactive = +oe-rdp
ad_domain = {name}
krb5_realm = {name.upper()}
ad_hostname = {fqdn}
ad_enabled_domains = {name}

ldap_id_mapping = True
use_fully_qualified_names = True
full_name_format = %1$s@%2$s
cache_credentials = {'True' if access['cache_credentials'] else 'False'}
enumerate = False

fallback_homedir = {access['home']}
default_shell = {access['shell']}
dyndns_update = False
"""


def sudoers_name(group):
    return re.sub(r"([ ,:=\\#])", r"\\\1", group)


def render_sudoers(profile):
    name = profile["domain"]["name"]
    lines = ["# Omarchy Enterprise: administrators of this PC (written by `omarchy-enterprise workstation apply`)."]
    lines += [f"%{sudoers_name(f'{g}@{name}')} ALL=(ALL:ALL) ALL" for g in profile["access"]["admin_groups"]]
    return "\n".join(lines) + "\n"


def render_polkit(profile):
    name = profile["domain"]["name"]
    groups = [f"{g}@{name}" for g in profile["access"]["admin_groups"]]
    checks = " || ".join(f"subject.isInGroup({json.dumps(g)})" for g in groups) or "false"
    return f"""// Omarchy Enterprise: administrators of this PC authenticate as themselves (written by
// `omarchy-enterprise workstation apply`); everyone else needs a member of wheel.
polkit.addAdminRule(function(action, subject) {{
    if ({checks}) {{
        return ["unix-user:" + subject.user];
    }}

    return ["unix-group:wheel"];
}});
"""


def render_provision(profile):
    name = profile["domain"]["name"]
    first = profile["access"]["admin_groups"][0] if profile["access"]["admin_groups"] else "domain admins"
    return json.dumps({"domain": name, "admin_group": f"{first}@{name}"}, indent=2) + "\n"


# ---------------------------------------------------------------- export (reference workstation)

def _read(host, path):
    target = host.path(path)
    try:
        return target.read_text(encoding="utf-8") if target.is_file() else ""
    except OSError:
        return ""


def _sudoers_groups(text, domain):
    groups = []
    for line in text.splitlines():
        match = re.match(r"%((?:\\.|[^\s\\])+)\s+ALL", line.strip())
        if match:
            name = re.sub(r"\\(.)", r"\1", match.group(1))
            base, _, suffix = name.partition("@")
            if suffix.lower() == domain:
                groups.append(base.lower())
    return groups


def export(host):
    """The profile of this workstation. Needs root to read sssd.conf and sudoers (no secrets are read)."""
    smb = ini_sections(_read(host, SMB_CONF)).get("global", {})
    realm = smb.get("realm", "").lower()
    if not realm or smb.get("security", "").lower() != "ads":
        raise Invalid("this PC is not an Active Directory member (smb.conf)")
    profile = default_profile()
    servers = [s.lower() for s in smb.get("password server", "").split() if s != "*"]
    profile["domain"].update(name=realm, workgroup=smb.get("workgroup", "").upper(),
                             controllers=[s for s in servers if s.endswith("." + realm)])
    sssd = ini_sections(_read(host, SSSD_CONF)).get(f"domain/{realm}", {})
    if sssd:
        profile["access"].update(
            gpo_access_control=sssd.get("ad_gpo_access_control", "enforcing"),
            cache_credentials=sssd.get("cache_credentials", "false").lower() == "true",
            home=sssd.get("fallback_homedir", "/home/%d/%u"), shell=sssd.get("default_shell", "/bin/bash"))
    admins = _sudoers_groups(_read(host, SUDOERS), realm)
    if admins:
        profile["access"]["admin_groups"] = admins
    profile["login_screen"]["enabled"] = login_screen.status(host)["greetd_config"] == "enterprise"
    rdp_text = _read(host, es.RDP_CONFIG)
    if rdp_text:
        enabled = host.run("systemctl", "is-enabled", "oe-rdp").stdout.strip() == "enabled"
        document = es.rdp_parse(rdp_text, enabled_at_boot=enabled)
        profile["rdp"] = dict(document, enabled=enabled)
    shell = remote_shell.status(host)
    profile["ssh"] = {"enabled": shell["domain_ssh"],
                      "groups": [_short_group(g, realm) for g in shell["groups"] if g.lower().endswith("@" + realm)]
                      or ["domain admins"], "kerberos": shell["kerberos"]}
    px = proxy.status(host)
    profile["proxy"] = {"enabled": px["enabled"], "host": px.get("host", ""), "port": int(px.get("port", 3128)),
                        "exceptions": list(px.get("exceptions", []))}
    return validate(profile)


# ---------------------------------------------------------------- state of this PC

def joined(host, profile=None):
    """(True, realm) when Samba's trust with the domain verifies; profile limits it to that domain."""
    smb = ini_sections(_read(host, SMB_CONF)).get("global", {})
    realm = smb.get("realm", "").lower()
    if not realm or not host.path("/var/lib/samba/private/secrets.tdb").exists():
        return False, realm
    if profile and realm != profile["domain"]["name"]:
        return False, realm
    return host.run("net", "ads", "testjoin", "--machine-pass", timeout=30).returncode == 0, realm


def computer_name(host):
    name = host.hostname().split(".")[0]
    if not COMPUTER.fullmatch(name):
        raise Invalid("computer name (host name of this PC: letters, digits, hyphen, at most 15)")
    return name.upper()


def preflight(host, profile):
    """Problems that stop a join, as text; empty when the PC can join."""
    problems = []
    for tool in ("net", "kinit", "sssctl", "visudo", "testparm"):
        if not host.which(tool):
            problems.append(f"missing command {tool} (packages samba, sssd, krb5, sudo; install with: sudo pacman -S --needed samba sssd krb5 smbclient)")
    synced = host.run("timedatectl", "show", "-p", "NTPSynchronized", "--value").stdout.strip()
    if synced != "yes":
        problems.append("the clock is not synchronised (NTP): Kerberos needs the domain's time")
    name = profile["domain"]["name"]
    srv = host.run("resolvectl", "query", "-t", "SRV", f"_ldap._tcp.dc._msdcs.{name}", timeout=15)
    if srv.returncode != 0:
        problems.append(f"no domain controller found in DNS for {name} (_ldap._tcp.dc._msdcs): check the DNS servers")
    return problems


# ---------------------------------------------------------------- apply

def _join(host, write, restore, ok, profile, computer, account, password, lines):
    name = profile["domain"]["name"]
    realm = name.upper()
    fqdn = f"{computer.lower()}.{name}"
    if not ACCOUNT.fullmatch(account.partition("@")[0]):
        raise Invalid("account")
    if not password or "\n" in password or len(password) > 512:
        raise Invalid("password")
    principal = f"{account.partition('@')[0]}@{realm}"
    backups = [(path, write(host, path, text, mode)) for path, text, mode in (
        (KRB5_CONF, render_krb5(profile), 0o644), (SMB_CONF, render_smb(profile, computer), 0o644))]
    lines += [f"wrote {KRB5_CONF}", f"wrote {SMB_CONF} (netbios name {computer})"]
    try:
        check = host.run("testparm", "-s", host.real(SMB_CONF))
        if not ok(check):
            raise RuntimeError("testparm rejected smb.conf: " + (check.stderr or "").strip()[-300:])
        with host.private_dir() as private:
            cache = f"FILE:{private}/ccache"
            env = {"KRB5CCNAME": cache}
            ticket = host.run("kinit", principal, input_text=password + "\n", env=env, timeout=30)
            if not ok(ticket):
                raise RuntimeError(f"kinit {principal} failed: {(ticket.stderr or '').strip()[-200:]}"
                                   " (password, account or clock)")
            lines.append(f"kinit {principal}: ok (private ticket, deleted after the join)")
            from . import os_report
            join = ["net", "ads", "join", "-k", f"osName={os_report.OS_NAME}", f"osVer={os_report.version_text(host)}"]
            if profile["domain"]["ou"]:
                join.append(f"createcomputer={profile['domain']['ou']}")
            result = host.run(*join, env=env, timeout=120)
            if not ok(result):
                raise RuntimeError("net ads join failed: " + ((result.stderr or "") + (result.stdout or "")).strip()[-400:])
            lines.append(f"net ads join: {computer} joined {realm}")
            for spn in (f"TERMSRV/{fqdn}", f"TERMSRV/{computer}"):
                added = host.run("net", "ads", "setspn", "add", spn, "-k", env=env, timeout=60)
                lines.append(f"setspn {spn}: {'ok' if ok(added) else 'failed (add it as administrator)'}")
            dns = host.run("net", "ads", "dns", "register", fqdn, "-k", env=env, timeout=60)
            lines.append(f"DNS {fqdn}: {'registered' if ok(dns) else 'not registered (check DNS by hand)'}")
            host.run("kdestroy", env=env)
        keytab = host.run("net", "ads", "keytab", "create", "--machine-pass", timeout=60)
        lines.append(f"keytab {KEYTAB}: {'written' if ok(keytab) else 'NOT written'}")
        trust = host.run("net", "ads", "testjoin", "--machine-pass", timeout=30)
        if not ok(trust):
            raise RuntimeError("the join completed but the trust does not verify (net ads testjoin)")
        lines.append("net ads testjoin: ok")
    except Exception:
        for path, backup in reversed(backups):
            restore(host, path, backup)
        lines.append("domain files restored after the failure")
        raise
    return fqdn


def _identity(host, write, restore, ok, profile, fqdn, lines):
    backup = write(host, SSSD_CONF, render_sssd(profile, fqdn), 0o600)
    check = host.run("sssctl", "config-check")
    if not ok(check):
        restore(host, SSSD_CONF, backup)
        raise RuntimeError("sssctl config-check rejected sssd.conf: " + (check.stdout or check.stderr).strip()[-300:])
    lines += [f"wrote {SSSD_CONF}", "sssctl config-check: ok"]
    for path, text in ((PAM_AUTH_AD, PAM_AUTH_AD_TEXT), (PAM_LOGIN_AD, PAM_LOGIN_AD_TEXT), (PAM_LOCK, PAM_LOCK_TEXT)):
        write(host, path, text, 0o644)
        lines.append(f"wrote {path}")
    write(host, NSS_LINES, NSS_LINES_TEXT, 0o644)
    if host.path(NSS_RESTORE).exists():
        host.run(NSS_RESTORE)
    lines.append("nsswitch: passwd and group include sss")
    for step in (("systemctl", "enable", "--now", "winbind"), ("systemctl", "enable", "sssd"),
                 ("systemctl", "restart", "sssd")):
        result = host.run(*step, timeout=60)
        lines.append(f"{' '.join(step)}: {'ok' if ok(result) else 'FAILED'}")


def _administrators(host, write, restore, ok, profile, lines):
    backup = write(host, SUDOERS, render_sudoers(profile), 0o440)
    check = host.run("visudo", "-c")
    if not ok(check):
        restore(host, SUDOERS, backup)
        raise RuntimeError("visudo -c rejected the administrators file; previous one restored")
    write(host, POLKIT, render_polkit(profile), 0o644)
    write(host, PROVISION, render_provision(profile), 0o644)
    groups = ", ".join(f"{g}@{profile['domain']['name']}" for g in profile["access"]["admin_groups"])
    lines += [f"administrators (sudo, polkit): {groups}", "visudo -c: ok"]


def apply(host, write, restore, ok, profile, *, account="", password="", computer=None,
          rdp_package=None, remove_rdp=False):
    """Make this PC like the profile. Returns report lines; raises on the first blocking failure."""
    profile = validate(profile)
    lines = []
    computer = (computer or computer_name(host)).upper()
    if not COMPUTER.fullmatch(computer):
        raise Invalid("computer")
    if remove_rdp and profile["rdp"]["enabled"]:
        raise Invalid("--remove-rdp with rdp.enabled")
    is_member, realm = joined(host, profile)
    if is_member:
        fqdn = f"{computer.lower()}.{profile['domain']['name']}"
        lines.append(f"domain: this PC is already a member of {realm.upper()} (trust verified): join skipped")
    else:
        if realm and realm != profile["domain"]["name"]:
            raise RuntimeError(f"this PC is configured for {realm}: leave that domain first")
        problems = preflight(host, profile)
        if problems:
            raise RuntimeError("cannot join yet:\n- " + "\n- ".join(problems))
        if not account or not password:
            raise Invalid("an account allowed to join computers and its password are needed")
        fqdn = _join(host, write, restore, ok, profile, computer, account, password, lines)
        _identity(host, write, restore, ok, profile, fqdn, lines)
    _administrators(host, write, restore, ok, profile, lines)

    if profile["login_screen"]["enabled"]:
        lines += login_screen.enable(host, write, restore, ok)

    if profile["rdp"]["enabled"]:
        lines += _remote_desktop(host, write, ok, profile["rdp"], rdp_package)
    elif remove_rdp:
        try:
            lines += incoming_rdp.disable(host)
        except RuntimeError as error:
            lines.append(f"Remote Desktop: FAILED: {error}")

    name = profile["domain"]["name"]
    ssh = profile["ssh"]
    if ssh["enabled"]:
        lines += remote_shell.enable(host, write, restore, ok, [f"{g}@{name}" for g in ssh["groups"]],
                                     kerberos=ssh["kerberos"])
    px = profile["proxy"]
    if px["enabled"]:
        lines += proxy.enable(host, write, restore, ok, px["host"], px["port"], px["exceptions"])
    lines += verify(host, profile)
    return lines


def _remote_desktop(host, write, ok, rdp, package):
    """Installs the service when it is missing; settings that this PC already has are never changed."""
    lines = []
    if not incoming_rdp.installed(host):
        try:
            lines += [line for line in incoming_rdp.enable(host, package) if line != incoming_rdp.SETUP_HINT]
        except RuntimeError as error:
            return lines + [f"Remote Desktop: FAILED: {error}"]
    if host.path(es.RDP_CONFIG).exists():
        return lines + [f"Remote Desktop: existing settings in {es.RDP_CONFIG} kept (change them on the Remote Desktop page)"]
    if host.path(RDP_SETUP).exists():
        groups = [g for group in rdp["allowed_groups"] for g in ("--allowed-group", group)]
        setup = host.run(RDP_SETUP, *groups, "--mode", rdp["session_mode"], "--sssd-gpo", "--no-enable", timeout=120)
        lines.append(f"oe-rdp-setup: {'ok' if ok(setup) else 'FAILED: ' + (setup.stderr or '').strip()[-200:]}")
    document = {k: v for k, v in rdp.items() if k != "enabled"}
    document["enabled_at_boot"] = True
    write(host, es.RDP_CONFIG, es.rdp_render(es.rdp_validate(document)), 0o644)
    lines.append(f"wrote {es.RDP_CONFIG}")
    for step in (("systemctl", "enable", "oe-rdp"), ("systemctl", "restart", "oe-rdp")):
        result = host.run(*step)
        lines.append(f"{' '.join(step)}: {'ok' if ok(result) else 'FAILED'}")
    return lines


def verify(host, profile):
    """Checks after apply, as report lines (never fails)."""
    name = profile["domain"]["name"]
    lines = ["", "checks:"]
    trust = host.run("net", "ads", "testjoin", "--machine-pass", timeout=30)
    lines.append(f"  trust with the domain: {'ok' if trust.returncode == 0 else 'FAILED'}")
    for group in profile["access"]["admin_groups"]:
        found = host.run("getent", "group", f"{group}@{name}", timeout=30)
        lines.append(f"  group {group}@{name}: {'found' if found.returncode == 0 else 'NOT found (SSSD)'}")
    keytab = host.run("klist", "-k", KEYTAB, timeout=15)
    termsrv = "TERMSRV/" in (keytab.stdout or "")
    lines.append(f"  keytab with TERMSRV (Remote Desktop by name): {'yes' if termsrv else 'no'}")
    if profile["rdp"]["enabled"]:
        active = host.run("systemctl", "is-active", "oe-rdp").stdout.strip()
        lines.append(f"  oe-rdp: {active}")
    if profile["login_screen"]["enabled"]:
        lines.append("  login screen: takes effect at the next restart")
    return lines


# ---------------------------------------------------------------- host

class Host:
    """File system and commands of this PC; tests replace it."""

    def __init__(self, root="/"):
        from pathlib import Path
        self.root = Path(root)

    def path(self, absolute):
        return self.root / absolute.lstrip("/")

    def real(self, absolute):
        return str(self.path(absolute))

    def hostname(self):
        return socket.gethostname()

    def which(self, tool):
        return shutil.which(tool, path="/usr/bin:/usr/sbin:/bin:/sbin")

    def private_dir(self):
        return tempfile.TemporaryDirectory(prefix="oe-join-")

    def run(self, *args, input_text=None, env=None, timeout=60):
        import subprocess
        environment = {"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8", **(env or {})}
        try:
            return subprocess.run(args, input=input_text, text=True, capture_output=True, timeout=timeout,
                                  env=environment, umask=0o022 if args[0] == "pacman" else 0o077)
        except (OSError, subprocess.TimeoutExpired) as error:
            return subprocess.CompletedProcess(args, 124, "", str(error))
