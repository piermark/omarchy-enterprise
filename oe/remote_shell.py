# SPDX-License-Identifier: MIT
"""SSH for domain accounts in chosen Active Directory groups.

Out of the box sshd's PAM service (system-remote-login → system-login) knows local accounts only.
`enable` writes /etc/pam.d/sshd on the Active Directory stack (system-login-ad) with one rule more in
the account phase: a local account passes as before, a domain account only when it belongs to one of
the chosen groups. sshd runs the account phase for every method (password and Kerberos), so the rule
holds for both. SSSD's GPO access control still applies on top ("Allow log on through Remote Desktop
Services" is the right Windows checks for sshd).

With Kerberos, sshd accepts the user's ticket (GSSAPI, no password): a drop-in enables it, and a marked
block in /etc/krb5.conf loads SSSD's localauth plugin, which maps the principal (user@REALM) to the
domain account's name as SSSD writes it. The block names the plugin module, not SSSD's generated
include file, which may not exist yet early at boot (an include of a missing file breaks krb5.conf).

Every change is checked with `sshd -t` and rolled back if sshd rejects it. `disable` puts back the
stock PAM service and removes the drop-in and the krb5.conf block.
"""
from __future__ import annotations

import re

PAM_PATH = "/etc/pam.d/sshd"
AD_STACK = "/etc/pam.d/system-login-ad"
SSHD_DROPIN = "/etc/ssh/sshd_config.d/50-omarchy-enterprise.conf"
KRB5_CONF = "/etc/krb5.conf"
LOCALAUTH_MODULE = "/usr/lib/sssd/modules/sssd_krb5_localauth_plugin.so"
BEGIN = "# BEGIN omarchy-enterprise ssh-kerberos"
END = "# END omarchy-enterprise ssh-kerberos"
MARKER = "# Omarchy Enterprise: SSH for local accounts and for domain accounts in chosen groups"

# openssh's own /etc/pam.d/sshd, restored by disable.
STOCK_PAM = """#%PAM-1.0

auth      include   system-remote-login
account   include   system-remote-login
password  include   system-remote-login
session   include   system-remote-login
"""

GROUP = re.compile(r"[^\s\[\]\\:,][^\[\]\\:,\n\r\t]{0,254}")


def check_groups(groups):
    """Group names as SSSD shows them (spaces allowed, e.g. "domain admins@example.com")."""
    clean = []
    for group in groups:
        group = group.strip()
        if not GROUP.fullmatch(group) or group.endswith(" "):
            raise ValueError(f"unexpected group name: {group!r}")
        if group not in clean:
            clean.append(group)
    if not clean:
        raise ValueError("at least one group is needed")
    return clean


def render_pam(groups):
    """Account phase: local users jump over the group rules; a domain user needs one of the groups."""
    groups = check_groups(groups)
    count = len(groups)
    lines = ["#%PAM-1.0", MARKER, "# (written by `omarchy-enterprise services-apply ssh enable`; disable restores openssh's file)",
             "", "auth      include   system-login-ad",
             f"account   [success={count + 1} default=ignore] pam_localuser.so"]
    for index, group in enumerate(groups):
        lines.append(f"account   [success={count - index} default=ignore] pam_succeed_if.so quiet user ingroup [{group}]")
    lines += ["account   requisite pam_deny.so",
              "account   include   system-login-ad",
              "password  include   system-login-ad",
              "session   include   system-login-ad", ""]
    return "\n".join(lines)


def pam_groups(text):
    if MARKER not in text:
        return []
    return re.findall(r"pam_succeed_if\.so quiet user ingroup \[([^\]]+)\]", text)


def render_sshd_dropin():
    return """# Omarchy Enterprise: SSH with the domain user's Kerberos ticket (GSSAPI), besides passwords.
# Any key of this machine's keytab is accepted: clients ask for host/<fqdn>, the hostname may be short.
GSSAPIAuthentication yes
GSSAPICleanupCredentials yes
GSSAPIStrictAcceptorCheck no
"""


def krb5_block():
    return f"""{BEGIN}
# SSSD maps a Kerberos principal to the domain account (SSH with a ticket). Remove with
# `omarchy-enterprise services-apply ssh disable`.
[plugins]
 localauth = {{
  disable = an2ln
  module = sssd:{LOCALAUTH_MODULE}
 }}
{END}
"""


def krb5_without_block(text):
    return re.sub(rf"\n?{re.escape(BEGIN)}\n.*?{re.escape(END)}\n?", "\n", text, flags=re.S).rstrip("\n") + "\n"


def krb5_with_block(text):
    base = krb5_without_block(text)
    if re.search(r"^\s*\[plugins\]", base, flags=re.M):
        raise ValueError(f"{KRB5_CONF} already has a [plugins] section: add SSSD's localauth module there by hand")
    return base + "\n" + krb5_block()


def status(host):
    pam = host.path(PAM_PATH)
    text = pam.read_text(encoding="utf-8") if pam.exists() else ""
    krb5 = host.path(KRB5_CONF)
    return {
        "domain_ssh": MARKER in text,
        "groups": pam_groups(text),
        "kerberos": host.path(SSHD_DROPIN).exists() and krb5.exists() and BEGIN in krb5.read_text(encoding="utf-8"),
    }


def _apply(host, write, restore, ok, changes, lines):
    """Write (path, content or None to remove, mode); check sshd; roll everything back on failure."""
    done = []
    try:
        for path, content, mode in changes:
            target = host.path(path)
            if content is None:
                if target.exists():
                    saved = target.read_bytes()
                    target.unlink()
                    done.append((path, ("removed", saved, mode)))
                    lines.append(f"removed {path}")
                continue
            done.append((path, write(host, path, content, mode)))
            lines.append(f"wrote {path}")
        result = host.run("sshd", "-t")
        if not ok(result):
            raise RuntimeError(f"sshd -t rejected the configuration: {(result.stderr or '').strip()[:300]}")
        lines.append("sshd -t: ok")
    except Exception:
        for path, backup in reversed(done):
            if isinstance(backup, tuple):
                host.path(path).write_bytes(backup[1])
                host.path(path).chmod(backup[2])
            else:
                restore(host, path, backup)
        raise
    if ok(host.run("systemctl", "is-active", "--quiet", "sshd.service")):
        if not ok(host.run("systemctl", "reload", "sshd.service")):
            raise RuntimeError("systemctl reload sshd failed (the files are written; check `systemctl status sshd`)")
        lines.append("systemctl reload sshd")
    return lines


def enable(host, write, restore, ok, groups, kerberos=True):
    groups = check_groups(groups)
    if not host.path(AD_STACK).exists():
        raise RuntimeError(f"{AD_STACK} is missing: the Active Directory PAM stack is not installed")
    lines = []
    for group in groups:
        found = host.run("getent", "group", group)
        if not ok(found):
            raise RuntimeError(f"group not found through SSSD: {group}")
    changes = [(PAM_PATH, render_pam(groups), 0o644)]
    krb5 = host.path(KRB5_CONF)
    current = krb5.read_text(encoding="utf-8") if krb5.exists() else ""
    if kerberos:
        if not host.path(LOCALAUTH_MODULE).exists():
            raise RuntimeError(f"{LOCALAUTH_MODULE} is missing (sssd package)")
        if not krb5.exists():
            raise RuntimeError(f"{KRB5_CONF} is missing: the machine is not set up for Kerberos")
        changes.append((SSHD_DROPIN, render_sshd_dropin(), 0o644))
        if BEGIN not in current:
            changes.append((KRB5_CONF, krb5_with_block(current), 0o644))
    else:
        changes.append((SSHD_DROPIN, None, 0o644))
        if BEGIN in current:
            changes.append((KRB5_CONF, krb5_without_block(current), 0o644))
    _apply(host, write, restore, ok, changes, lines)
    lines.append("domain accounts in " + ", ".join(groups) + " can sign in with SSH"
                 + (" (password or Kerberos ticket)" if kerberos else " (password)"))
    return lines


def disable(host, write, restore, ok):
    changes = [(PAM_PATH, STOCK_PAM, 0o644), (SSHD_DROPIN, None, 0o644)]
    krb5 = host.path(KRB5_CONF)
    if krb5.exists() and BEGIN in krb5.read_text(encoding="utf-8"):
        changes.append((KRB5_CONF, krb5_without_block(krb5.read_text(encoding="utf-8")), 0o644))
    lines = _apply(host, write, restore, ok, changes, [])
    lines.append("SSH accepts local accounts only")
    return lines
