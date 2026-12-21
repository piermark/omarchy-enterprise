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
import tempfile
import time
from pathlib import Path

from . import enterprise_services as es
from . import login_screen
from . import firewall, group_policy, incoming_rdp, proxy
from . import remote_shell
from . import vmware_clients
from . import workstation_setup as ws

RDP_BINARY = "/usr/lib/oe-rdp/hypr-rdp"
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
        stamp = time.strftime("%Y%m%d-%H%M%S")
        raw = target.read_bytes()
        for seq in range(100):
            suffix = stamp if seq == 0 else f"{stamp}-{seq}"
            candidate = target.with_name(f"{target.name}.bak-{suffix}")
            try:
                bfd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
                break
            except FileExistsError:
                continue
        else:
            raise OSError(f"cannot create unique backup for {target}")
        with os.fdopen(bfd, "wb") as bstream:
            os.fchmod(bstream.fileno(), mode)
            bstream.write(raw)
            bstream.flush()
            os.fsync(bstream.fileno())
        backup = candidate
    tfd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".new", dir=str(target.parent))
    temporary = Path(temp_name)
    try:
        with os.fdopen(tfd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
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


def _seat_resolution(host):
    try:
        return es.rdp_parse(host.path(es.RDP_CONFIG).read_text(encoding="utf-8"))["seat_resolution"]
    except Exception:  # noqa: BLE001 - missing or old file: the agent's default
        return "client"


def _restart_seat_agent(host):
    """The seat agent's launcher reads seat_resolution when it starts: restart it in the user session at seat0."""
    session = host.run("loginctl", "show-seat", "seat0", "-p", "ActiveSession", "--value").stdout.strip()
    user = host.run("loginctl", "show-session", session, "-p", "Name", "--value").stdout.strip() if session else ""
    uid = host.run("id", "-u", "--", user).stdout.strip() if user else ""
    if not uid.isdigit():
        return "workstation agent: no user signed in at the screen (applied at the next sign-in)"
    result = host.run("runuser", "-u", user, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{uid}",
                      f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus",
                      "systemctl", "--user", "try-restart", "oe-rdp-agent.service")
    return f"workstation agent restarted for {user}" if _ok(result) else \
        f"workstation agent of {user} not restarted (applied at the next sign-in)"


def apply_rdp(host, document):
    doc = es.rdp_validate(document)
    previous = _seat_resolution(host)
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
    if doc["enabled_at_boot"] and doc["seat_resolution"] != previous:
        lines.append(_restart_seat_agent(host))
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
            if backup is not None:
                backup.unlink(missing_ok=True)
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
    if backup is not None:
        backup.unlink(missing_ok=True)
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


PARTS_ALL = ("files", "bookmarks", "drives", "printers", "apps")  # windows_migration.PARTS

def add_parser(commands):
    parser = commands.add_parser("services-apply", help="write managed RDP/LDAP/Thunderbird files (root)")
    actions = parser.add_subparsers(dest="service", required=True)
    actions.add_parser("rdp").add_argument("document")
    inc = actions.add_parser("incoming-rdp", help="incoming Remote Desktop: install or remove omarchy-enterprise-rdp")
    inc.add_argument("action", choices=("enable", "disable", "status"))
    inc.add_argument("--package", help="enable: package file (default: from the configured repositories)")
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
    wk = actions.add_parser("workstation", help="join the domain and configure this PC from a workstation profile")
    wk.add_argument("action", choices=("export", "apply", "status"))
    wk.add_argument("--profile", help="workstation profile (TOML) to apply")
    wk.add_argument("--output", help="export: write the profile here (default: standard output)")
    wk.add_argument("--account", default="", help="apply: account allowed to join computers (password on standard input)")
    wk.add_argument("--computer", help="apply: NetBIOS name (default: this PC's host name)")
    wk.add_argument("--rdp-package", help="apply: package file of omarchy-enterprise-rdp, when Remote Desktop is on and "
                    "the package is not installed yet")
    wk.add_argument("--remove-rdp", action="store_true", help="apply: turn incoming Remote Desktop off (removes the package)")
    px = actions.add_parser("proxy", help="HTTP proxy for every account (/etc/environment, kept through sudo)")
    px.add_argument("action", choices=("enable", "disable", "status"))
    px.add_argument("--host")
    px.add_argument("--port", default="3128")
    px.add_argument("--exception", action="append", default=[], help="address that bypasses the proxy (repeatable)")
    fw = actions.add_parser("firewall", help="firewall (ufw): allow a service or port from an address, delete a rule")
    fw.add_argument("action", choices=("allow", "delete", "enable", "disable", "status"))
    fw.add_argument("--service", dest="service_name", choices=tuple(firewall.SERVICES), help="allow: rdp (3389/tcp) or ssh (22/tcp)")
    fw.add_argument("--port", help="port or range (e.g. 8080 or 6000:6010)")
    fw.add_argument("--proto", default="tcp", choices=firewall.PROTOCOLS)
    fw.add_argument("--from", dest="source", default="any", help="address or network allowed (default any)")
    fw.add_argument("--to", dest="destination", default="any", help="address of this PC (default any)")
    fw.add_argument("--rule-action", default="allow", choices=firewall.ACTIONS, help="delete: action of the rule")
    vm = actions.add_parser("vmware", help="VMware: Horizon and vCenter servers (menu entries), VMware Remote Console")
    vm.add_argument("action", choices=("set", "install-vmrc", "status"))
    vm.add_argument("--horizon", action="append", default=[], help="set: Horizon server, [name=]host (repeatable)")
    vm.add_argument("--vsphere", action="append", default=[], help="set: vCenter, [name=]host[/path] (repeatable)")
    vm.add_argument("--bundle", help="install-vmrc: VMware-Remote-Console-<version>-<build>.x86_64.bundle")
    vm.add_argument("--accept-eula", action="store_true", help="install-vmrc: the VMware licence was accepted")
    mg = actions.add_parser("migrate", help="move a user's files, bookmarks, drives and printers from an old Windows PC "
                            "(read with the technician's Kerberos ticket)")
    mg.add_argument("--from", dest="old_pc", required=True, help="the old Windows PC (name of the domain)")
    mg.add_argument("--user", dest="migrate_user", required=True, help="the user: user, DOMAIN\\user or user@domain")
    mg.add_argument("--ccache", required=True, help="the technician's ticket cache (FILE:…, usually $KRB5CCNAME)")
    mg.add_argument("--only", default=",".join(PARTS_ALL), help="parts to move, comma separated: " + ",".join(PARTS_ALL))
    mg.add_argument("--dry-run", action="store_true", help="show what would be moved, change nothing")
    mg.add_argument("--outlook", action="store_true", help="also copy Outlook data files (.pst/.ost)")
    mg.add_argument("--progress", help="private file of the caller where each step is appended (Control Center)")
    gp = actions.add_parser("group-policy", help="Group Policy: apply the Omarchy Enterprise settings of the domain's GPOs")
    gp.add_argument("action", choices=("update", "status", "enable", "disable"))
    gp.add_argument("--dry-run", action="store_true", help="update: show what would change, change nothing")
    gp.add_argument("--laps-reset", action="store_true", help="update: change the LAPS password now")
    return parser


def main(args, host=None, stdin=None):
    host = host or Host()
    try:
        if args.service == "status":
            print(json.dumps(status(host), indent=2))
            return 0
        if args.service == "incoming-rdp" and args.action == "status":
            print(json.dumps(incoming_rdp.status(host), indent=2))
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
        if args.service == "firewall" and args.action == "status":
            print(json.dumps(firewall.status(host), indent=2))
            return 0
        if args.service == "vmware" and args.action == "status":
            print(json.dumps(vmware_clients.status(host), indent=2))
            return 0
        if args.service == "group-policy" and args.action == "status":
            print(json.dumps(group_policy.status(host), indent=2))
            return 0
        if args.service == "workstation" and args.action == "status":
            wh = ws.Host(host.root)
            if os.geteuid() == 0:
                member, realm = ws.joined(wh)
                trust = "verified" if member else "not verified"
            else:
                realm = ws.ini_sections(ws._read(wh, ws.SMB_CONF)).get("global", {}).get("realm", "").lower()
                trust = "run as root to verify"
            print(json.dumps({"realm": realm, "trust": trust, "computer": wh.hostname().split(".")[0].upper()},
                             indent=2))
            return 0
        if os.geteuid() != 0 and host.root == Path("/"):
            print("services-apply must run as root (the Control Center uses pkexec)", file=sys.stderr)
            return 1
        if args.service == "migrate":
            from . import windows_migration
            try:
                return windows_migration.migrate(args.old_pc, args.migrate_user, args.ccache,
                                                 parts=[p for p in args.only.split(",") if p], dry_run=args.dry_run,
                                                 outlook=args.outlook, progress=args.progress,
                                                 out=lambda line: print(line, flush=True))
            except windows_migration.MigrationError as error:
                print(f"migration: {error}", file=sys.stderr)
                return 2
        if args.service == "rdp":
            lines = apply_rdp(host, _read_document(args.document))
        elif args.service == "incoming-rdp":
            lines = incoming_rdp.enable(host, args.package) if args.action == "enable" else incoming_rdp.disable(host)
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
        elif args.service == "firewall":
            try:
                if args.action == "allow":
                    lines = firewall.allow(host, _ok, service=args.service_name, port=args.port, proto=args.proto,
                                           source=args.source, destination=args.destination)
                elif args.action == "delete":
                    lines = firewall.delete(host, _ok, action=args.rule_action, proto=args.proto, port=args.port,
                                            source=args.source, destination=args.destination)
                else:
                    lines = firewall.turn(host, _ok, args.action == "enable")
            except ValueError as error:
                raise es.Invalid(str(error)) from error
        elif args.service == "vmware":
            try:
                if args.action == "set":
                    lines = vmware_clients.apply(host, _write, _restore, args.horizon, args.vsphere)
                else:
                    lines = vmware_clients.install_vmrc(host, args.bundle or "", args.accept_eula)
            except ValueError as error:
                raise es.Invalid(str(error)) from error
        elif args.service == "group-policy":
            if args.action == "update":
                try:
                    lines, _state = group_policy.update(host, _write, _restore, _ok, dry_run=args.dry_run,
                                                        laps_reset=getattr(args, "laps_reset", False))
                except group_policy.Unavailable as error:
                    print(f"Group Policy not applied: {error}", file=sys.stderr)
                    return 2
            else:
                step = (("systemctl", "enable", "--now", group_policy.TIMER) if args.action == "enable"
                        else ("systemctl", "disable", "--now", group_policy.TIMER))
                result = host.run(*step)
                if not _ok(result):
                    raise RuntimeError(f"{' '.join(step)} failed: {result.stderr.strip()}")
                lines = [" ".join(step)]
        elif args.service == "workstation":
            wh = ws.Host(host.root)
            try:
                if args.action == "export":
                    text = ws.render(ws.export(wh))
                    if args.output:
                        target = Path(args.output)
                        target.write_text(text, encoding="utf-8")
                        os.chmod(target, 0o644)
                        lines = [f"workstation profile written to {target}"]
                    else:
                        lines = [text.rstrip()]
                else:
                    if not args.profile:
                        raise es.Invalid("--profile")
                    profile = ws.parse(Path(args.profile).read_text(encoding="utf-8")[:ws.MAX_PROFILE + 1])
                    password = (stdin or sys.stdin).readline(1024).rstrip("\n") if args.account else ""
                    lines = ws.apply(wh, _write, _restore, _ok, profile, account=args.account,
                                     password=password, computer=args.computer,
                                     rdp_package=args.rdp_package, remove_rdp=args.remove_rdp)
                    password = ""
            except ws.Invalid as error:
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
