# SPDX-License-Identifier: MIT
"""Omarchy Enterprise login screen on Omarchy 4.6: greetd with the Enterprise greeter.

Omarchy 4.6 replaced SDDM with greetd and a login screen that signs in one preconfigured user. The
Enterprise greeter (greeter/ui/greeter.qml, on Omarchy's own screen components) asks for the user name,
local or domain, then the password, through the PAM service `omarchy-enterprise-login`.

`enable` writes that PAM service (Active Directory stack when the machine is joined), lets SSSD's GPO
access control treat it as an interactive logon (a drop-in, rolled back if SSSD rejects it), writes
greetd's configuration (no autologin) and makes greetd the display manager. `disable` goes back to SDDM.
Both take effect at the next boot: the running login screen and sessions are left alone.
"""
from __future__ import annotations

import os
import re

GREETER_DIR = "/usr/lib/omarchy-enterprise/greeter"
GREETER = f"{GREETER_DIR}/greeter"
GREETER_QML = f"{GREETER_DIR}/ui/greeter.qml"
TEMPLATES = "/usr/share/omarchy-enterprise/greeter"
OMARCHY_SPLASH = "/usr/share/omarchy/default/splash/ui/Splash.qml"
PAM_SERVICE = "omarchy-enterprise-login"
PAM_PATH = f"/etc/pam.d/{PAM_SERVICE}"
AD_STACK = "/etc/pam.d/system-login-ad"
GREETD_CONFIG = "/etc/greetd/config.toml"
GREETD_UNIT = "/usr/lib/systemd/system/greetd.service"
SSSD_CONF = "/etc/sssd/sssd.conf"
SSSD_DROPIN = "/etc/sssd/conf.d/50-omarchy-enterprise-login.conf"
DISPLAY_MANAGER = "/etc/systemd/system/display-manager.service"
SMB_CONF = "/etc/samba/smb.conf"
TARGETS = "/etc/omarchy-enterprise/login-screen.conf"


def render_greetd():
    return f"""# Omarchy Enterprise login screen (user name and password, local or domain accounts), written by
# `omarchy-enterprise services-apply login-screen enable`. `omarchy-system-login` would replace it with
# Omarchy's one-user screen: run the enable command again afterwards.

[terminal]
vt = 1
text_mode = false

[general]
service = "{PAM_SERVICE}"

[default_session]
command = "{GREETER}"
user = "greeter"
"""


def ad_domains(sssd_text):
    """Names of the [domain/...] sections whose id_provider is ad."""
    domains, current = [], None
    for raw in sssd_text.splitlines():
        line = raw.strip()
        section = re.fullmatch(r"\[domain/([^\]]+)\]", line)
        if section:
            current = section.group(1)
            continue
        if line.startswith("["):
            current = None
            continue
        key, _, value = line.partition("=")
        if current and key.strip() == "id_provider" and value.strip() == "ad" and current not in domains:
            domains.append(current)
    return domains


def render_sssd_dropin(domains):
    text = (f"# Omarchy Enterprise: the login screen's PAM service is an interactive logon for GPO access\n"
            f"# control, as SDDM and the console are (\"Allow log on locally\").\n")
    for domain in domains:
        text += f"\n[domain/{domain}]\nad_gpo_map_interactive = +{PAM_SERVICE}\n"
    return text


def workgroup(smb_text):
    for raw in smb_text.splitlines():
        key, _, value = raw.strip().partition("=")
        if key.strip().lower() == "workgroup" and value.strip():
            return value.strip()
    return ""


def render_targets(suffix, label):
    """The domain a plain name signs in to (greeter launcher). Values are checked: one line each."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", suffix) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}", label):
        raise ValueError("unexpected domain name")
    return f"# Omarchy Enterprise login screen: written by services-apply login-screen enable\ndomain_label={label}\ndomain_suffix={suffix.lower()}\ndefault=domain\n"


def display_manager(host):
    link = host.path(DISPLAY_MANAGER)
    if not link.is_symlink():
        return ""
    return os.path.basename(os.readlink(link)).removesuffix(".service")


def status(host):
    config = host.path(GREETD_CONFIG)
    text = config.read_text(encoding="utf-8") if config.exists() else ""
    enterprise = f'service = "{PAM_SERVICE}"' in text and GREETER in text
    return {
        "display_manager": display_manager(host) or "none",
        "greetd_config": "enterprise" if enterprise else ("omarchy" if text else "missing"),
        "pam_service": host.path(PAM_PATH).exists(),
        "sssd_gpo_mapping": host.path(SSSD_DROPIN).exists(),
        "greeter_installed": host.path(GREETER).exists() and host.path(GREETER_QML).exists(),
        "domain_target": host.path(TARGETS).exists(),
    }


def enable(host, write, restore, ok):
    """write(host, path, text, mode) -> backup; restore(host, path, backup); ok(result) -> bool."""
    missing = [p for p in (GREETER, GREETER_QML, OMARCHY_SPLASH, GREETD_UNIT) if not host.path(p).exists()]
    if missing:
        raise RuntimeError("cannot use the greetd login screen, missing: " + ", ".join(missing))
    lines = []
    joined = host.path(AD_STACK).exists()
    template = host.path(f"{TEMPLATES}/pam-{'ad' if joined else 'standard'}").read_text(encoding="utf-8")
    write(host, PAM_PATH, template, 0o644)
    lines.append(f"wrote {PAM_PATH} ({'Active Directory' if joined else 'standard'} stack)")

    sssd = host.path(SSSD_CONF)
    domains = ad_domains(sssd.read_text(encoding="utf-8")) if sssd.exists() else []
    if domains:
        backup = write(host, SSSD_DROPIN, render_sssd_dropin(domains), 0o600)
        check = host.run("sssctl", "config-check")
        restart = host.run("systemctl", "restart", "sssd") if ok(check) else None
        if not ok(check) or not ok(restart):
            restore(host, SSSD_DROPIN, backup)
            host.run("systemctl", "restart", "sssd")
            reason = (check.stdout or check.stderr).strip() if not ok(check) else restart.stderr.strip()
            raise RuntimeError(f"SSSD rejected the login screen mapping; previous configuration restored: {reason}")
        lines += [f"wrote {SSSD_DROPIN} (GPO interactive logon: {', '.join(domains)})", "sssctl config-check: ok",
                  "systemctl restart sssd"]

    if domains:
        smb = host.path(SMB_CONF)
        label = workgroup(smb.read_text(encoding="utf-8")) if smb.exists() else ""
        write(host, TARGETS, render_targets(domains[0], label or domains[0].split(".")[0].upper()), 0o644)
        lines.append(f"wrote {TARGETS} (plain names sign in to {domains[0]})")
    elif host.path(TARGETS).exists():
        host.path(TARGETS).unlink()
        lines.append(f"removed {TARGETS} (no Active Directory domain)")

    write(host, GREETD_CONFIG, render_greetd(), 0o644)
    lines.append(f"wrote {GREETD_CONFIG}")
    for step in (("systemctl", "disable", "sddm.service"), ("systemctl", "enable", "--force", "greetd.service")):
        result = host.run(*step)
        if not ok(result) and step[2] != "sddm.service":
            raise RuntimeError(f"{' '.join(step)} failed: {result.stderr.strip()}")
        lines.append(" ".join(step))
    lines.append("the Enterprise login screen starts at the next boot")
    return lines


def disable(host, ok):
    if not host.path("/usr/lib/systemd/system/sddm.service").exists():
        raise RuntimeError("SDDM is not installed: nothing to go back to")
    lines = []
    for step in (("systemctl", "disable", "greetd.service"), ("systemctl", "enable", "--force", "sddm.service")):
        result = host.run(*step)
        if not ok(result):
            raise RuntimeError(f"{' '.join(step)} failed: {result.stderr.strip()}")
        lines.append(" ".join(step))
    lines.append("SDDM starts at the next boot (greetd configuration and PAM service kept)")
    return lines
