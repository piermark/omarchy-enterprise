# SPDX-License-Identifier: MIT
"""`omarchy-enterprise services-apply`: writes the managed service files (root, through pkexec).

Every write keeps a timestamped backup, is atomic, and is verified; SSSD changes are rolled back
when `sssctl config-check` or the restart fails. Inputs are JSON documents validated by
oe.enterprise_services; secrets (LDAP bind password) arrive only on standard input.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import enterprise_services as es
from . import login_screen
from . import proxy
from . import remote_shell

RDP_BINARY = os.environ.get("OE_RDP_BINARY", "/usr/lib/oe-rdp/hypr-rdp")
MAX_INPUT = 64 * 1024


class Host:
    """File system and commands; tests replace it."""

    def __init__(self, root="/"):
        self.root = Path(root)

    def path(self, absolute):
        return self.root / absolute.lstrip("/")

    def run(self, *args, input_text=None, timeout=60):
        return subprocess.run(args, input=input_text, text=True, capture_output=True, timeout=timeout,
                              env={"PATH": "/usr/bin:/usr/sbin:/bin:/sbin", "LC_ALL": "C.UTF-8"})


def _write(host, absolute, content, mode):
    target = host.path(absolute)
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        backup = target.with_name(f"{target.name}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        backup.write_bytes(target.read_bytes())
        os.chmod(backup, mode)
    temporary = target.with_name(f".{target.name}.new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, target)
    return backup


def _restore(host, absolute, backup):
    target = host.path(absolute)
    if backup is None:
        target.unlink(missing_ok=True)
    else:
        os.replace(backup, target)


def _read_document(path):
    data = Path(path).read_bytes()
    if len(data) > MAX_INPUT:
        raise es.Invalid("document")
    return json.loads(data)


def _ok(result):
    return result.returncode == 0


def apply_rdp(host, document):
    doc = es.rdp_validate(document)
    _write(host, es.RDP_CONFIG, es.rdp_render(doc), 0o644)
    lines = [f"wrote {es.RDP_CONFIG}"]
    if doc["enabled_at_boot"]:
        steps = [("systemctl", "enable", "oe-rdp"), ("systemctl", "restart", "oe-rdp")]
    else:
        steps = [("systemctl", "disable", "--now", "oe-rdp")]
    for step in steps:
        result = host.run(*step)
        if not _ok(result):
            raise RuntimeError(f"{' '.join(step)} failed: {result.stderr.strip()}")
        lines.append(" ".join(step))
    return lines


def apply_ldap(host, document, bind_password):
    doc = es.ldap_validate(document)
    if not doc["use_for_login"]:
        target = host.path(es.SSSD_LDAP_SNIPPET)
        if target.exists():
            backup = _write(host, es.SSSD_LDAP_SNIPPET, "", 0o600)
            target.unlink()
            result = host.run("systemctl", "restart", "sssd")
            if not _ok(result):
                _restore(host, es.SSSD_LDAP_SNIPPET, backup)
                host.run("systemctl", "restart", "sssd")
                raise RuntimeError("sssd did not restart without the LDAP domain; previous file restored")
            return [f"removed {es.SSSD_LDAP_SNIPPET}", "systemctl restart sssd"]
        return ["LDAP logins not requested: SSSD unchanged"]
    if bind_password and ("\n" in bind_password or "\r" in bind_password):
        raise es.Invalid("bind_password")
    text = es.sssd_render(doc, bind_password_present=bool(doc["bind_dn"] and bind_password))
    if doc["bind_dn"] and bind_password:
        text += f"ldap_default_authtok = {bind_password}\n"
    backup = _write(host, es.SSSD_LDAP_SNIPPET, text, 0o600)
    check = host.run("sssctl", "config-check")
    restart = host.run("systemctl", "restart", "sssd") if _ok(check) else None
    if not _ok(check) or not _ok(restart):
        _restore(host, es.SSSD_LDAP_SNIPPET, backup)
        host.run("systemctl", "restart", "sssd")
        reason = check.stdout.strip() or check.stderr.strip() if not _ok(check) else restart.stderr.strip()
        raise RuntimeError(f"SSSD rejected the LDAP domain; previous configuration restored: {reason}")
    return [f"wrote {es.SSSD_LDAP_SNIPPET} (0600)", "sssctl config-check: ok", "systemctl restart sssd"]


def apply_thunderbird(host, ldap, dav, install):
    lines = []
    if install and not host.path(es.THUNDERBIRD_DIR).exists():
        result = host.run("pacman", "-S", "--needed", "--noconfirm", "thunderbird", timeout=900)
        if not _ok(result):
            raise RuntimeError(f"pacman could not install thunderbird: {result.stderr.strip()[-400:]}")
        lines.append("installed thunderbird")
    rendered = es.thunderbird_render(ldap, dav)
    if rendered is None:
        for absolute in (es.THUNDERBIRD_PREF, es.THUNDERBIRD_CFG):
            if host.path(absolute).exists():
                _write(host, absolute, "", 0o644)
                host.path(absolute).unlink()
                lines.append(f"removed {absolute}")
        return lines or ["nothing to configure"]
    if not host.path(es.THUNDERBIRD_DIR).exists():
        raise RuntimeError("Thunderbird is not installed (use --install)")
    pref, cfg = rendered
    _write(host, es.THUNDERBIRD_PREF, pref, 0o644)
    _write(host, es.THUNDERBIRD_CFG, cfg, 0o644)
    return lines + [f"wrote {es.THUNDERBIRD_PREF}", f"wrote {es.THUNDERBIRD_CFG}"]


def sessions(host, action, user):
    args = [RDP_BINARY, "sessions", action] + ([user] if user else [])
    result = host.run(*args, timeout=20)
    if not _ok(result):
        raise RuntimeError((result.stdout + result.stderr).strip())
    return [result.stdout.rstrip()]


def status(host):
    """Readable without privileges: current service settings and state."""
    enabled = host.run("systemctl", "is-enabled", "oe-rdp").stdout.strip()
    active = host.run("systemctl", "is-active", "oe-rdp").stdout.strip()
    config = host.path(es.RDP_CONFIG)
    document = None
    if config.exists():
        try:
            document = es.rdp_parse(config.read_text(encoding="utf-8"), enabled_at_boot=enabled == "enabled")
        except (ValueError, es.Invalid):
            document = None
    return {"enabled": enabled, "active": active, "document": document}


def add_parser(commands):
    parser = commands.add_parser("services-apply", help="write managed RDP/LDAP/Thunderbird files (root)")
    actions = parser.add_subparsers(dest="service", required=True)
    actions.add_parser("rdp").add_argument("document")
    ldap = actions.add_parser("ldap", help="the bind password, if any, is read from standard input")
    ldap.add_argument("document")
    tb = actions.add_parser("thunderbird")
    tb.add_argument("--ldap")
    tb.add_argument("--dav")
    tb.add_argument("--install", action="store_true")
    sess = actions.add_parser("sessions")
    sess.add_argument("action", choices=("list", "disconnect", "close"))
    sess.add_argument("user", nargs="?")
    actions.add_parser("status")
    login = actions.add_parser("login-screen", help="greetd with the Enterprise login screen (Omarchy 4.6) or SDDM")
    login.add_argument("action", choices=("enable", "disable", "status"))
    ssh = actions.add_parser("ssh", help="SSH for domain accounts in chosen AD groups (local accounts as before)")
    ssh.add_argument("action", choices=("enable", "disable", "status"))
    ssh.add_argument("--group", action="append", default=[], help="AD group as SSSD names it (repeatable)")
    ssh.add_argument("--no-kerberos", action="store_true", help="passwords only, no Kerberos ticket (GSSAPI)")
    px = actions.add_parser("proxy", help="HTTP proxy for every account (/etc/environment, kept through sudo)")
    px.add_argument("action", choices=("enable", "disable", "status"))
    px.add_argument("--host")
    px.add_argument("--port", default="3128")
    px.add_argument("--exception", action="append", default=[], help="address that bypasses the proxy (repeatable)")
    return parser


def main(args, host=None, stdin=None):
    host = host or Host()
    try:
        if args.service == "status":
            print(json.dumps(status(host), indent=2))
            return 0
        if args.service == "login-screen" and args.action == "status":
            print(json.dumps(login_screen.status(host), indent=2))
            return 0
        if args.service == "ssh" and args.action == "status":
            print(json.dumps(remote_shell.status(host), indent=2))
            return 0
        if args.service == "proxy" and args.action == "status":
            print(json.dumps(proxy.status(host), indent=2))
            return 0
        if os.geteuid() != 0 and host.root == Path("/"):
            print("services-apply must run as root (the Control Center uses pkexec)", file=sys.stderr)
            return 1
        if args.service == "rdp":
            lines = apply_rdp(host, _read_document(args.document))
        elif args.service == "ldap":
            password = (stdin or sys.stdin).read(4096).rstrip("\n")
            lines = apply_ldap(host, _read_document(args.document), password)
        elif args.service == "login-screen":
            if args.action == "enable":
                lines = login_screen.enable(host, _write, _restore, _ok)
            else:
                lines = login_screen.disable(host, _ok)
        elif args.service == "ssh":
            try:
                if args.action == "enable":
                    lines = remote_shell.enable(host, _write, _restore, _ok, args.group, kerberos=not args.no_kerberos)
                else:
                    lines = remote_shell.disable(host, _write, _restore, _ok)
            except ValueError as error:
                raise es.Invalid(str(error)) from error
        elif args.service == "proxy":
            try:
                if args.action == "enable":
                    lines = proxy.enable(host, _write, _restore, _ok, args.host, args.port, args.exception)
                else:
                    lines = proxy.disable(host, _write, _restore, _ok)
            except ValueError as error:
                raise es.Invalid(str(error)) from error
        elif args.service == "thunderbird":
            ldap = _read_document(args.ldap) if args.ldap else None
            dav = _read_document(args.dav) if args.dav else None
            lines = apply_thunderbird(host, ldap, dav, args.install)
        else:
            if args.action != "list" and not args.user:
                raise es.Invalid("user")
            lines = sessions(host, args.action, args.user)
    except es.Invalid as error:
        print(f"invalid setting: {error}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0
