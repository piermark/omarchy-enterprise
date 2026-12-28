# SPDX-License-Identifier: MIT
"""Command-line and terminal console entry points."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from . import ad_diagnostics, directory, graphical, lab, operations, policy, profiles, provision, session, windows, windows_storage, wizard
from . import __version__
from . import bookmarks, deployment, pilot_desktop, pilot_publication, pilot_session, remote_desktop
from . import services_apply
from . import diagnostics as host_diagnostics, installation, legacy_review, migration
from . import phase11_cli
from . import operational_cli
from . import gpu_passthrough, monitor_standby, printer_pjl, vm_cli
from . import status as enterprise_status
from .state import Store

SYSTEM_POLICY = Path("/etc/omarchy-enterprise/smb-policy.json")


def serialize(document):
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def configuration(args):
    profile = args.profile
    if profile is None:
        if not sys.stdin.isatty():
            raise ValueError("Specify --profile for unattended use")
        for index, name in enumerate(profiles.PROFILES, 1):
            print(f"{index}. {name}")
        selection = input("Installation profile [1]: ").strip() or "1"
        if selection not in ("1", "2", "3"):
            raise ValueError("Invalid profile selection")
        profile = tuple(profiles.PROFILES)[int(selection) - 1]
    domain = args.domain
    if profile != "standalone":
        if domain is None and sys.stdin.isatty():
            domain = input("Active Directory DNS domain: ").strip()
        if domain is None or not policy.HOST.fullmatch(domain):
            raise ValueError("Specify a fully qualified Active Directory DNS domain")
    elif domain:
        raise ValueError("The standalone profile does not use a domain")
    enabled = args.windows
    if enabled is None:
        enabled = (input("Include Windows in the plan? [y/N]: ").strip().lower() == "y"
                   if sys.stdin.isatty() else False)
    return {
        "profile": profile,
        "domain": domain.lower() if domain else None,
        "windows": enabled,
        "planned_modules": profiles.modules(profile, enabled),
    }


def refresh(store, source):
    # The installed default policy belongs in an administrator-controlled directory.
    if source == SYSTEM_POLICY and not source.exists():
        resources = {}
    else:
        resources = policy.shares(policy.load_file(source.absolute(), system=source == SYSTEM_POLICY), policy.effective_groups())
    with store.locked():
        store.change(**{"resources.json": serialize(resources)})
    return resources


def doctor(store, *, network=False):
    # Diagnose an immutable snapshot without creating a lock or state directory.
    print(serialize(host_diagnostics.report()), end="")
    if not store.validate_directory():
        return report_checks({"Transaction state": True})
    pending = os.path.lexists(store.journal)
    history = store.history()
    actual = store.snapshot()
    consistent = actual == (history["after"] if history else store.empty)
    if (pending or os.path.lexists(store.journal) or not consistent
            or history != store.history()):
        return report_checks({"Transaction state": False})
    profile = json.loads(actual["profile.json"]) if actual["profile.json"] else {}
    if (not isinstance(profile, dict) or
            (profile.get("domain") is not None and
             (not isinstance(profile["domain"], str) or not policy.HOST.fullmatch(profile["domain"])))):
        return report_checks({"Saved profile": False})
    if profile.get("domain") and not network:
        print("SKIPPED AD discovery and connectivity (use --network to authorize probes)")
    return report_checks({"Transaction state": True} | profile_checks(profile, network=network))


def profile_checks(profile, *, network=True):
    checks = {}
    if network and profile.get("domain"):
        executable = shutil.which("dig")
        try:
            result = subprocess.run(
                [executable, "+short", "+time=2", "+tries=1",
                 f"_ldap._tcp.dc._msdcs.{profile['domain']}", "SRV"],
                capture_output=True, text=True, timeout=5, check=True) if executable else None
            records = [line.split() for line in result.stdout.splitlines()] if result else []
            targets = [row[3].rstrip(".") for row in records if len(row) == 4
                       and row[2] == "389" and policy.HOST.fullmatch(row[3].rstrip("."))]
            checks["AD DC discovery"] = bool(targets)
            reachable = False
            for target in list(dict.fromkeys(targets))[:4]:
                try:
                    with socket.create_connection((target, 389), timeout=2):
                        reachable = True
                        break
                except OSError:
                    continue
            checks["AD LDAP TCP connectivity"] = reachable
        except (OSError, subprocess.SubprocessError):
            checks["AD DC discovery"] = False
            checks["AD LDAP TCP connectivity"] = False
    if profile.get("windows"):
        checks["KVM device access"] = os.access("/dev/kvm", os.R_OK | os.W_OK)
        checks["Container client"] = bool(shutil.which("docker") or shutil.which("podman"))
        checks["FreeRDP"] = bool(shutil.which("xfreerdp3") or shutil.which("xfreerdp"))
    return checks


def report_checks(checks):
    for label, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'} {label}")
    return 0 if all(checks.values()) else 1


def rdp_status(*, sessions=False):
    """Readable Remote Desktop service status for the terminal and the Omarchy menu."""
    from . import diagnostics as host
    report = host.inbound_rdp(runtime=True)
    if report["product_capability"] != "AVAILABLE":
        print("Remote Desktop: the omarchy-enterprise-rdp package is not installed.")
        return 1
    live = services_apply.status(services_apply.Host())
    print(f"Remote Desktop service (oe-rdp): {live['active']}, start at boot: {live['enabled']}")
    document = live.get("document")
    by_ip = document.get("allow_ip_logon", True) if document else True
    print("Authentication: Kerberos (NLA) with the domain computer account"
          + ("; by IP address NTLMv2 verified by the domain" if by_ip else "; connections by IP address refused"))
    if document:
        mode = "multisession (like Windows Server RDS)" if document["session_mode"] == "multisession" \
            else "workstation (like Windows 11 Pro)"
        print(f"Mode: {mode}")
        print(f"Allowed AD groups: {', '.join(document['allowed_groups'])}")
        print(f"One session per user: {'yes' if document['single_session_per_user'] else 'no'}")
        print(f"Maximum sessions: {document['max_sessions']}, disconnected timeout: "
              f"{document['disconnected_timeout_minutes']} min, idle timeout: "
              f"{document.get('idle_timeout_minutes', 0) or 'never'}"
              f"{' min' if document.get('idle_timeout_minutes') else ''}")
        print(f"Per-session limits: memory {document['session_memory_max']}, CPU {document['session_cpu_quota']}, "
              f"processes {document['session_tasks_max']}")
    else:
        print("Settings: not configured — run: sudo oe-rdp-setup --allowed-group \"domain users@example.com\"")
    print(f"Console privacy: {'available' if Path('/usr/lib/oe-rdp/oe-rdp-console-privacy').exists() else 'missing'}")
    print("Change settings: Omarchy Enterprise Control Center → Remote Desktop")
    if sessions:
        print()
        return subprocess.call(["sudo", "/usr/bin/oe-rdp-sessions", "list"])
    print("Sessions: sudo oe-rdp-sessions list")
    return 0


def console(store):
    resources = refresh(store, SYSTEM_POLICY)
    with store.locked():
        saved = store.snapshot()["profile.json"]
    profile = json.loads(saved) if saved else {}
    windows_enabled = profile.get("windows", False)
    print("Omarchy Enterprise\n1. Diagnostics\n2. Remote Desktop service and sessions")
    if windows_enabled:
        print("3. Windows Remote Desktop")
    entries = list(resources.items())
    first_share = 4 if windows_enabled else 3
    for index, (label, _) in enumerate(entries, first_share):
        print(f"{index}. Network share / {label}")
    choice = input("Choose an action or press Enter to exit: ").strip()
    if not choice:
        return 0
    if choice == "1":
        return doctor(store)
    if choice == "2":
        return rdp_status(sessions=True)
    if windows_enabled and choice == "3":
        host = input("Windows certificate DNS name: ").strip()
        account = input("Windows account: ").strip()
        return subprocess.call(windows.rdp_command(host, account, 3389))
    if choice.isascii() and choice.isdecimal() and len(choice) <= 8:
        index = int(choice) - first_share
        if 0 <= index < len(entries):
            label, uri = entries[index]
            if refresh(store, SYSTEM_POLICY).get(label) != uri:
                raise ValueError("The network share policy changed. Reopen the console.")
            return subprocess.call(["gio", "open", uri])
    raise ValueError("Invalid action")


def desktop_console(store):
    dialog = graphical.Dialog()
    while True:
        resources = refresh(store, SYSTEM_POLICY)
        shares = list(resources)
        actions = graphical.REFERENCE_ACTIONS if graphical.reference_available() else {}
        entries = [(1, "Enterprise status and diagnostics"), (2, "Inventory summary")]
        entries.extend((("file-servers-manager", "File Server Manager"),
                        ("file-servers-refresh", "Refresh Nautilus SMB bookmarks"),
                        ("guided-installer", "Guided installer (offline staging)"),
                        ("printer-admin", "Printers and queue administration"),
                        ("update-readiness", "Update and rollback readiness"),
                        ("installation-review", "Existing installation review"),
                        ("legacy-preview", "Legacy compatibility and migration preview"),
                        ("windows-status", "Windows VM status (manual start only)")))
        entries.append(("remote-desktop", "Inbound Remote Desktop is OFF"))
        entries.extend((f"reference-{action}", label) for action, label in actions.items())
        entries.extend((index, label) for index, label in enumerate(shares, 3))
        choice = dialog.choose(entries)
        if choice is None:
            return 0
        if choice == "1":
            dialog.report(graphical.DIAGNOSTIC_STATES + serialize(host_diagnostics.report(runtime=True)))
        elif choice == "2":
            dialog.report(serialize(operations.inventory()))
        elif choice == "legacy-preview":
            graphical.migration_preview(dialog)
        elif choice == "installation-review":
            dialog.report(serialize(installation.review()))
        elif choice == "guided-installer":
            wizard.run(store=store)
        elif choice == "printer-admin":
            if graphical.printer_available():
                graphical.launch_printer()
            else:
                dialog.report("Printer settings require the packaged printer command and system-config-printer. "
                              "Ask your administrator to install them. Queue changes may require approval.")
        elif choice == "update-readiness":
            dialog.report(graphical.UPDATE_GUIDANCE)
        elif choice == "windows-status":
            dialog.report(graphical.WINDOWS_GUIDANCE + serialize(
                host_diagnostics.report(runtime=True)["windows_runtime"]))
        elif choice == "file-servers-manager":
            pilot_session.manager(SYSTEM_POLICY)
        elif choice == "file-servers-refresh":
            bookmarks.update(refresh(store, SYSTEM_POLICY))
            dialog.report("Managed Nautilus bookmarks refreshed.")
        elif choice == "remote-desktop":
            dialog.report("Inbound Remote Desktop is disabled. Full acceptance is blocked.\n\n"
                          + serialize(remote_desktop.diagnostics()))
        elif choice.startswith("reference-") and choice.removeprefix("reference-") in actions:
            graphical.launch_reference(choice.removeprefix("reference-"))
        else:
            index = int(choice) - 3
            if not 0 <= index < len(shares):
                raise ValueError("Invalid desktop action")
            label = shares[index]
            uri = refresh(store, SYSTEM_POLICY).get(label)
            if uri != resources[label]:
                raise ValueError("The network share policy changed. Reopen the console.")
            operations.command("gio", "open", uri)


def windows_options(parser):
    parser.add_argument("--storage-path", type=Path)
    parser.add_argument("--disk-io", choices=windows_storage.DISK_IO)
    parser.add_argument("--disk-cache", choices=windows_storage.DISK_CACHE)
    parser.add_argument("--restart", choices=windows_storage.RESTART)


def parser():
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    result = argparse.ArgumentParser(prog="omarchy-enterprise")
    result.add_argument("--version", action="version", version=f"%(prog)s v{__version__}")
    result.add_argument("--state-dir", type=Path, default=state / "omarchy-enterprise")
    commands = result.add_subparsers(dest="command", required=True)
    deployment.add_parser(commands)
    services_apply.add_parser(commands)
    gpupdate = commands.add_parser("gpupdate", help="apply Group Policy now (Omarchy Enterprise settings)")
    gpupdate.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    gpupdate.add_argument("--laps-reset", action="store_true", help="change the LAPS password of the local administrator now")
    commands.add_parser("gpresult", help="Group Policy applied to this PC")
    bsso = commands.add_parser("browser-sso", help="Kerberos SSO policy for Firefox and Chromium/Chrome")
    bsso_sub = bsso.add_subparsers(dest="bsso_action", required=True)
    bsso_sub.add_parser("status", help="show current Browser Kerberos SSO status")
    bsso_apply = bsso_sub.add_parser("apply", help="apply Browser Kerberos SSO policy")
    bsso_apply.add_argument("--allowlist", default="", help="comma-separated domain allowlist")
    bsso_apply.add_argument("--delegated", default="", help="comma-separated delegated domains")
    bsso_apply.add_argument("--allow-non-fqdn", action="store_true", help="allow non-FQDN hostnames in Firefox")
    bsso_apply.add_argument("--disable", action="store_true", help="disable Browser Kerberos SSO")
    bsso_sub.add_parser("disable", help="disable Browser Kerberos SSO and remove OE policy files")
    pexp = commands.add_parser("password-expiry", help="domain password expiry notice and password change")
    pexp_sub = pexp.add_subparsers(dest="pexp_action", required=True)
    pexp_sub.add_parser("status", help="show password expiry notice configuration")
    pexp_apply = pexp_sub.add_parser("apply", help="enable and configure password expiry notice")
    pexp_apply.add_argument("--warn-days", type=int, default=14, help="days before expiry to warn (1-90)")
    pexp_apply.add_argument("--interval-hours", type=int, default=6, help="check interval in hours (1-168)")
    pexp_sub.add_parser("disable", help="disable password expiry notice and remove user timer")
    pexp_check = pexp_sub.add_parser("check", help="check current user's AD password expiry")
    pexp_check.add_argument("--notify", action="store_true", help="send desktop notification if expiring")
    pexp_sub.add_parser("change", help="open interactive kpasswd to change domain password")
    slock = commands.add_parser("screen-lock", help="managed screen lock idle timeout and legal login banner")
    slock_sub = slock.add_subparsers(dest="slock_action", required=True)
    slock_sub.add_parser("status", help="show screen lock and login banner status")
    slock_apply = slock_sub.add_parser("apply", help="apply screen lock and/or legal login banner policy")
    slock_apply.add_argument("--enable-lock", action="store_true", help="enable managed screen lock policy")
    slock_apply.add_argument("--idle-minutes", type=int, default=10, help="idle minutes before lock (1-240)")
    slock_apply.add_argument("--dpms-minutes", type=int, default=0, help="idle minutes before DPMS off (0=disabled)")
    slock_apply.add_argument("--enable-banner", action="store_true", help="enable legal login banner on greeter")
    slock_apply.add_argument("--banner-title", default="", help="legal login banner title")
    slock_apply.add_argument("--banner-text", default="", help="legal login banner text")
    slock_sub.add_parser("disable", help="disable screen lock policy and legal login banner")
    slock_sub.add_parser("run-idle", help=argparse.SUPPRESS)
    ndrives = commands.add_parser("network-drives", help="opt-in network drives mounted at login per AD group (no PAM)")
    ndrives_sub = ndrives.add_subparsers(dest="ndrives_action", required=True)
    ndrives_sub.add_parser("status", help="show network drives configuration")
    ndrives_apply = ndrives_sub.add_parser("apply", help="enable and configure network drives at login")
    ndrives_apply.add_argument("--timeout", type=int, default=10, help="per-drive mount timeout in seconds (3-30)")
    ndrives_apply.add_argument("--drive", action="append", default=[], help="drive spec 'Name | smb://server/share | group1,group2'")
    ndrives_sub.add_parser("disable", help="disable network drives at login")
    ndrives_mount = ndrives_sub.add_parser("mount", help="mount eligible drives for the current user (non-blocking)")
    ndrives_mount.add_argument("--force", action="store_true", help="mount even if login auto-mount is off")
    ticket = commands.add_parser("kerberos-ticket", help="tell the user's services where the sign-in ticket is")
    ticket.add_argument("action", choices=("publish",))
    upol = commands.add_parser("update-policy", help="opt-in scheduled update policy (no auto-reboot)")
    upol_sub = upol.add_subparsers(dest="upol_action", required=True)
    upol_sub.add_parser("status", help="show update policy configuration and last run state")
    upol_apply = upol_sub.add_parser("apply", help="enable and configure update policy")
    upol_apply.add_argument("--mode", choices=("notify", "apply"), default="notify")
    upol_apply.add_argument("--window-start", default="02:00")
    upol_apply.add_argument("--window-end", default="05:00")
    upol_apply.add_argument("--days", default="mon,tue,wed,thu,fri,sat,sun")
    upol_apply.add_argument("--no-snapshot", action="store_true", help="do not require snapper snapshot before apply")
    upol_apply.add_argument("--allow-domain-critical", action="store_true", help="install updates even when samba, sssd, krb5, omarchy, omarchy-settings or, with omarchy-enterprise-rdp installed, hyprland, aquamarine or hyprutils are among them")
    upol_apply.add_argument("--extra-excluded", default="", help="comma-separated packages that also hold the updates back")
    upol_sub.add_parser("disable", help="disable update policy and remove timer")
    upol_run = upol_sub.add_parser("run", help="run update policy once (never reboots)")
    upol_run.add_argument("--ignore-window", action="store_true", help="run even outside schedule window")
    upol_notice = upol_sub.add_parser("notice")  # run by the policy as each signed-in user
    upol_notice.add_argument("kind", choices=("kernel", "held", "failed"))
    upol_notice.add_argument("packages", nargs="*")
    receive = commands.add_parser("migrate-receive", help=argparse.SUPPRESS)  # run by the migration as the user
    receive.add_argument("what", choices=("files", "settings"))
    receive.add_argument("kind", nargs="?")
    receive.add_argument("prefix", nargs="?")
    receive.add_argument("--outlook", action="store_true")
    winapp = commands.add_parser("winapp", help="Windows programs as Omarchy apps (Windows VM or Wine)")
    winapp_actions = winapp.add_subparsers(dest="winapp_action", required=True)
    winapp_actions.add_parser("list", help="the Windows apps in this user's menu")
    winapp_add = winapp_actions.add_parser("add", help="add a program of the Windows VM to the menu")
    winapp_add.add_argument("name")
    winapp_add.add_argument("program", help=r"path in Windows, e.g. C:\Program Files\App\app.exe")
    winapp_actions.add_parser("remove", help="remove an app from the menu").add_argument("id")
    winapp_run = winapp_actions.add_parser("run", help="open an app, with a file if given")
    winapp_run.add_argument("id")
    winapp_run.add_argument("file", nargs="?", help="file to open (VM apps: a file in the home folder)")
    winapp_open = winapp_actions.add_parser("open", help="run Windows programs, installers and PowerShell "
                                            "scripts (.exe, .msi, .ps1; Wine first, else the Windows VM)")
    winapp_open.add_argument("--notify", action="store_true", help="report errors as desktop notifications")
    winapp_open.add_argument("files", nargs="+")
    winapp_actions.add_parser("folio-status", help=argparse.SUPPRESS)
    winapp_actions.add_parser("doctor", help="why Windows apps of the VM do not open: VM, RemoteApp, sessions, account")
    winapp_watch = winapp_actions.add_parser("window-watch", help=argparse.SUPPRESS)
    winapp_watch.add_argument("run_dir")
    winapp_watch.add_argument("owner_pid", type=int)
    winapp_actions.add_parser("presets", help="ready-made programs and the registry lines for the VM")
    winapp_actions.add_parser("scan", help="list the programs of the VM's Start menu (starts the VM if needed)")
    winapp_actions.add_parser("profiles", help="ready-made profiles: what works with Wine and what needs the VM")
    winapp_wine = winapp_actions.add_parser("add-wine", help="install a program with Wine in a prefix of its own")
    winapp_wine.add_argument("installer", help="installer file (.exe or .msi) or, with --from-share, its file name")
    winapp_wine.add_argument("--profile", default="", help="profile id (see `winapp profiles`)")
    winapp_wine.add_argument("--name", help="name in the menu (default: the profile's)")
    winapp_wine.add_argument("--program", help=r"program installed in the prefix, e.g. C:\Program Files\App\app.exe")
    winapp_wine.add_argument("--from-share", action="store_true", help="take the installer from the shared folder set by Group Policy")
    winapp_wine.add_argument("--portable", action="store_true", help="the .exe is a program that runs without installation (copied)")
    winapp_wine.add_argument("--folder", action="store_true", help="with --portable: copy the program's whole folder")
    winapp_actions.add_parser("add-catalog", help="install a program of the catalog in one step (shared folder or "
                              "verified download; Windows VM if Wine fails)").add_argument("profile", help="profile id with a download (see `winapp profiles`)")
    winapp_actions.add_parser("add-web", help="add the maker's web app of a program to the menu (e.g. teams)").add_argument(
        "profile", help="profile id with a web app (see `winapp profiles`)")
    winapp_actions.add_parser("installers", help="installers in the shared folder set by Group Policy").add_argument(
        "--profile", default="")
    winapp_engine = winapp_actions.add_parser("engine", help="open an app with Wine, the VM, or automatically")
    winapp_engine.add_argument("id")
    winapp_engine.add_argument("engine", choices=("auto", "wine", "vm"))
    winapp_gpu = winapp_actions.add_parser("gpu", help="inspect or configure experimental GPU passthrough for the Windows VM")
    winapp_gpu_actions = winapp_gpu.add_subparsers(dest="gpu_action", required=True)
    winapp_gpu_actions.add_parser("status", help="show IOMMU, GPUs, SR-IOV capability and current passthrough state")
    winapp_gpu_enable = winapp_gpu_actions.add_parser("enable", help="enable experimental GPU passthrough (requires root)")
    winapp_gpu_enable.add_argument("--mode", choices=("vfio", "sriov"), required=True, help="passthrough mode")
    winapp_gpu_enable.add_argument("--pci", default=None, help="PCI address (0000:xx:yy.z), or omit to auto-pick")
    winapp_gpu_actions.add_parser("disable", help="disable GPU passthrough and restore the host driver (requires root)")
    winapp_suspend = winapp_actions.add_parser("suspend", help="inspect or configure automatic suspension of the Windows VM")
    winapp_suspend_actions = winapp_suspend.add_subparsers(dest="suspend_action", required=True)
    winapp_suspend_actions.add_parser("status", help="show automatic suspension settings and idle state")
    winapp_suspend_set = winapp_suspend_actions.add_parser("set", help="set minutes before automatic suspension (0 = off; requires root)")
    winapp_suspend_set.add_argument("minutes", type=int, help="minutes without connections before suspending (0 = off)")
    vm_cli.add_arguments(commands)
    gpu_passthrough.add_arguments(commands)
    monitor_standby.add_arguments(commands)
    printer_pjl.add_arguments(commands)
    work = commands.add_parser("workstation", help="join the domain and configure this PC like a reference workstation")
    work.add_argument("action", choices=("export", "apply", "status"))
    work.add_argument("--profile", help="workstation profile (TOML) to apply")
    work.add_argument("--output", help="export: write the profile here (default: standard output)")
    work.add_argument("--account", default="", help="apply: account allowed to join computers (password asked, or on standard input)")
    work.add_argument("--computer", help="apply: NetBIOS name (default: this PC's host name)")
    install = commands.add_parser("install")
    install.add_argument("--profile", choices=profiles.PROFILES)
    install.add_argument("--domain")
    install.add_argument("--windows", action=argparse.BooleanOptionalAction)
    install.add_argument("--dry-run", action="store_true")
    uninstall = commands.add_parser("uninstall")
    uninstall.add_argument("--component", choices=("profile", "resources", "all"), default="all")
    commands.add_parser("rollback")
    commands.add_parser("recover").add_argument("--abort", action="store_true")
    migration_cli = commands.add_parser("migration", help="discover shadow commands and preview quarantine")
    migration_cli.add_argument("action", choices=("discover", "preview"))
    migration_cli.add_argument("commands", nargs="*")
    hooks = commands.add_parser("hook-review", help="review Guard parity or stage an inert hook example")
    hook_actions = hooks.add_subparsers(dest="action", required=True)
    for action in ("stage", "rollback"):
        hook_actions.add_parser(action).add_argument("directory", type=Path)
    parity = hook_actions.add_parser("guard-parity")
    parity.add_argument("legacy", type=Path)
    parity.add_argument("packaged", type=Path)
    review = commands.add_parser("installation", help="review existing configuration or record adoption metadata")
    review.add_argument("action", choices=("review", "adopt"))
    review.add_argument("--confirm")
    diagnostics = commands.add_parser("doctor")
    diagnostics.add_argument("--summary", action="store_true")
    diagnostics.add_argument("--services", action="store_true", help="query service states with --summary")
    diagnostics.add_argument("--image-root", type=Path, help="inspect a disposable image with --summary")
    diagnostics.add_argument("--network", action="store_true",
                             help="allow DNS discovery and LDAP TCP checks for the saved AD profile")
    diagnostics.add_argument("--windows-storage")
    diagnostics.add_argument("--windows-compose", type=Path)
    diagnostics.add_argument("--btrfs-counters", action="store_true")
    diagnostics.add_argument("--file-servers", action="store_true")
    diagnostics.add_argument("--remote-desktop", action="store_true")
    diagnostics.add_argument("--rdp-policy", type=Path)
    phase11_cli.add_arguments(commands.add_parser("phase11", help="synthetic deployment and administration"))
    operational_cli.arguments(commands.add_parser("operational", help="real operating-system integration"))
    commands.add_parser("console")
    rdp = commands.add_parser("rdp-status", help="Remote Desktop service status (and sessions with --sessions)")
    rdp.add_argument("--sessions", action="store_true", help="also list sessions (asks for sudo)")
    commands.add_parser("desktop").add_argument("--zenity", action="store_true")
    commands.add_parser("inventory")
    commands.add_parser("updates")
    for action in ("guard", "compliance"):
        baseline = commands.add_parser(action)
        baseline.add_argument("root", type=Path)
        baseline.add_argument("manifest", type=Path)
    certificate = commands.add_parser("certificate")
    certificate.add_argument("path", type=Path)
    printing = commands.add_parser("print-file")
    printing.add_argument("queue")
    printing.add_argument("path", type=Path)
    domain = commands.add_parser("ad-config")
    domain.add_argument("--output-dir", type=Path)
    for field in ("domain", "workgroup", "users", "admins"):
        domain.add_argument(f"--{field}", required=True)
    domain.add_argument("--preferred-dc", action="append", default=[])
    domain.add_argument("--dc-discovery-fallback", action="store_true")
    diagnostics = commands.add_parser("ad-diagnostics")
    diagnostics.add_argument("--machine", action="store_true")
    diagnostics.add_argument("--dc", action="append", default=[])
    provisioning = commands.add_parser("lab-provision")
    provisioning.add_argument("--root", type=Path, required=True)
    actions = provisioning.add_subparsers(dest="lab_action", required=True)
    apply = actions.add_parser("apply")
    for field in ("domain", "workgroup", "users", "admins"):
        apply.add_argument(f"--{field}", required=True)
    for action in ("remove", "rollback"):
        actions.add_parser(action)
    actions.add_parser("recover").add_argument("--abort", action="store_true")
    image_install = commands.add_parser("provision-image")
    image_install.add_argument("--root", type=Path, required=True)
    image_actions = image_install.add_subparsers(dest="image_action", required=True)
    image_apply = image_actions.add_parser("apply")
    image_apply.add_argument("--profile", choices=profiles.PROFILES, required=True)
    for field in ("domain", "workgroup", "users", "admins", "printer", "image"):
        image_apply.add_argument(f"--{field}")
    image_apply.add_argument("--preferred-dc", action="append", default=[])
    image_apply.add_argument("--file-servers", type=Path)
    image_apply.add_argument("--rdp-policy", type=Path)
    image_apply.add_argument("--dc-discovery-fallback", action="store_true")
    image_apply.add_argument("--cpu", type=int, default=4)
    image_apply.add_argument("--memory", type=int, default=8)
    image_apply.add_argument("--disk", type=int, default=128)
    windows_options(image_apply)
    image_apply.add_argument("--dry-run", action="store_true")
    image_apply.add_argument("--yes", action="store_true")
    for action in ("remove", "rollback", "recover"):
        step = image_actions.add_parser(action)
        step.add_argument("--yes", action="store_true")
        if action == "remove":
            step.add_argument("--component", choices=("all", *provision.REMOVABLE, "remote-desktop"), default="all")
        if action == "recover":
            step.add_argument("--abort", action="store_true")
    gui = commands.add_parser("provision-wizard")
    gui.add_argument("--native", action="store_true", help="require the native GTK installer")
    gui.add_argument("--zenity", action="store_true")
    gui.add_argument("--root", type=Path)
    gui.add_argument("--dry-run", action="store_true")
    update = commands.add_parser("policy-refresh")
    update.add_argument("--policy", type=Path, default=SYSTEM_POLICY)
    update.add_argument("--login", action="store_true")
    compose = commands.add_parser("windows-plan")
    compose.add_argument("--image", required=True)
    compose.add_argument("--cpu", type=int, default=4)
    compose.add_argument("--memory", type=int, default=8)
    compose.add_argument("--disk", type=int, default=128)
    windows_options(compose)
    commands.add_parser("rdp-capabilities")
    commands.add_parser("windows-connect")
    remote = commands.add_parser("remote-desktop", help="inspect Remote Desktop prerequisites and review policy offline")
    remote.add_argument("--policy", type=Path, help="review an explicit policy without activating it")
    review = remote.add_mutually_exclusive_group()
    review.add_argument("--acknowledge-delegation", action="store_true", help=remote_desktop.DELEGATION_WARNING)
    review.add_argument("--deployment-plan", action="store_true", help="render a nondeploying service and firewall plan")
    review.add_argument("--graphics-toml", action="store_true", help="render managed headless lab graphics settings")
    review.add_argument("--migrate-policy", action="store_true", help="write a migrated review policy to standard output")
    review.add_argument("--require-ready", action="store_true", help="exit unsuccessfully when production is blocked")
    remote.add_argument("--check-port", action="store_true", help="include a read-only TCP listener conflict check")
    remote.add_argument("--tls-directory", type=Path, help="inspect a private workstation TLS store offline")
    windows_actions = commands.add_parser("windows-lifecycle")
    windows_actions.add_argument("action", choices=("start", "stop", "restart", "status", "settings"))
    resource_actions = commands.add_parser("file-servers")
    shared_actions = ("integrate", "rollback", "manager", "kerberos", "login-refresh", "login-worker")
    resource_actions.add_argument("action", choices=("list", "refresh", "clear", "set", "remove", *shared_actions))
    pilot_publication.add_arguments(commands.add_parser("publish-file-servers"))
    resource_actions.add_argument("--draft", type=Path)
    resource_actions.add_argument("--uri")
    resource_actions.add_argument("--label")
    resource_actions.add_argument("--group", action="append", default=[])
    pilot = commands.add_parser("pilot-session", help="opt-in Enterprise desktop integration")
    pilot.add_argument("action", choices=("integrate", "rollback", "manager", "kerberos", "login-refresh",
                                          "login-worker", "menu"))
    desktop = commands.add_parser("desktop-integration", aliases=["pilot-desktop"], help="review or selectively update native Omarchy integration")
    desktop.add_argument("target", choices=("menu", "login"))
    desktop.add_argument("action", choices=("preview", "enable", "disable"))
    desktop.add_argument("--confirm", action="store_true")
    smb = commands.add_parser("kerberos-smb-check")
    smb.add_argument("uri")
    rdp = commands.add_parser("rdp")
    rdp.add_argument("host")
    rdp.add_argument("account")
    rdp.add_argument("--port", type=int, default=3389)
    auth = rdp.add_mutually_exclusive_group()
    auth.add_argument("--kerberos-probe", action="store_true")
    auth.add_argument("--kerberos-session", action="store_true")
    return result


def install_profile(store, profile):
    checks = profile_checks(profile)
    if not all(checks.values()):
        return report_checks(checks)
    with store.locked():
        store.change(**{"profile.json": serialize(profile)})
        history = store.history()
        consistent = store.snapshot() == history["after"] and not store.journal.exists()
    return report_checks({"Transaction state": consistent} | checks)


def provision_image(args):
    target = provision.ImageStore(args.root)
    files = None
    reviewed_history = None
    if args.image_action == "apply":
        detection = installation.review(target.root, target=target)
        print(serialize(detection), end="")
        if detection["review_only"]:
            raise ValueError("Existing unmanaged integration requires review. Choose a clean staging directory.")
        history = target.history()
        reviewed_history = (history,)
        previous_profile = json.loads(history["after"]["profile.json"] or "{}") if history else {}
        rdp_policy = previous_profile.get("remote_desktop") if previous_profile.get("profile") == args.profile else None
        if args.rdp_policy:
            rdp_policy = policy.load_file(args.rdp_policy.absolute())
        files = provision.render(args.profile, domain=args.domain, workgroup=args.workgroup,
                                 users=args.users, admins=args.admins, printer=args.printer,
                                 image=args.image, cpu=args.cpu, memory=args.memory, disk=args.disk,
                                 preferred_dcs=args.preferred_dc,
                                 discovery_fallback=args.dc_discovery_fallback,
                                 storage=args.storage_path, disk_io=args.disk_io,
                                 disk_cache=args.disk_cache, restart=args.restart,
                                 windows_base=target.root / provision.CONFIG / "windows",
                                 existing_windows=target.windows_settings() if args.image else None,
                                 file_servers=policy.load_file(args.file_servers.absolute()) if args.file_servers else None,
                                 rdp_policy=rdp_policy)
        changes = target.plan(files)
        rdp_review = json.loads(files["profile.json"]).get("remote_desktop")
        print(wizard.preview(changes, provision.health(args.profile, bool(args.image)), rdp_review), end="")
        if args.dry_run:
            return int("CONFLICT" in changes.values())
        if "CONFLICT" in changes.values():
            raise ValueError("Resolve provisioning conflicts before applying")
    if args.image_action == "remove":
        print(f"Remove managed image files ({args.component}). Unrelated files and VM disks are preserved.")
    if not args.yes:
        if not sys.stdin.isatty() or input("Apply the requested transaction? [y/N]: ").strip().lower() != "y":
            raise ValueError("Explicit confirmation is required; pass --yes only after review")
    if args.image_action == "apply" and installation.review(target.root, target=target) != detection:
        raise ValueError("Installation detection changed. Review the selected target again.")
    installed = provision.mutate(args.root, args.image_action, files,
                                 abort=getattr(args, "abort", False), expected_history=reviewed_history,
                                 component=getattr(args, "component", "all"))
    print("Transaction verified")
    for destination in installed:
        print(destination)
    return 0


def connect_windows(host, account, port, *, kerberos_session=False, kerberos_probe=False):
    command = windows.rdp_command(host, account, port, kerberos_probe=kerberos_probe)
    if kerberos_probe:
        session.require_ticket()
        return subprocess.run(command, stdin=subprocess.DEVNULL, timeout=30).returncode
    if kerberos_session:
        command = windows.guarded_session(command, windows.help_text(command[0]))
        session.require_ticket()
        return subprocess.run(command, stdin=subprocess.DEVNULL, start_new_session=True).returncode
    if not sys.stdin.isatty():
        raise ValueError("Start FreeRDP from an interactive terminal")
    return subprocess.call(command)


def windows_prompt():
    if not sys.stdin.isatty():
        raise ValueError("Open this launcher from the Omarchy terminal")
    host = input("Windows certificate DNS name: ").strip()
    account = input("Windows account (local account or AD principal): ").strip()
    print("FreeRDP will request your password interactively. It is not stored.")
    return connect_windows(host, account, 3389)



def file_server_session(args, *, product=False):
    if args.action == "manager":
        return pilot_session.manager(SYSTEM_POLICY)
    if args.action == "rollback":
        return pilot_session.rollback()
    if args.action == "kerberos":
        available = pilot_session.ticket_available()
        print("Session ticket:", "available" if available else "unavailable")
        return int(not available)
    if args.action == "menu":
        print(serialize(pilot_session.menu()), end="")
        return 0
    if args.action == "login-refresh":
        return pilot_desktop.supervise_login(product=product)
    if args.action == "login-worker":
        return pilot_session.login_worker(SYSTEM_POLICY)
    return pilot_session.integrate(SYSTEM_POLICY)

def main():
    if sys.argv[1:2] == ["authorize"]:
        # Internal: used by Omarchy Enterprise scripts so that polkit prompts appear in a dialog (RDP sessions too).
        from .control_center import admin_auth
        return admin_auth.authorize_main(sys.argv[2:])
    args = parser().parse_args()
    if args.command == "services-apply":
        return services_apply.main(args)
    if args.command == "gpupdate":
        args.service, args.action = "group-policy", "update"
        return services_apply.main(args)
    if args.command == "vm":
        return vm_cli.main(args)
    if args.command == "gpu":
        return gpu_passthrough.main(args)
    if args.command == "monitors":
        return monitor_standby.main(args)
    if args.command == "printers":
        return printer_pjl.main(args)
    if args.command == "migrate-receive":
        from . import windows_migration
        if os.geteuid() == 0:
            print("migrate-receive runs as the user who receives the files", file=sys.stderr)
            return 2
        try:
            if args.what == "files":
                if args.kind not in {f[0] for f in windows_migration.FOLDERS} or not args.prefix:
                    print("migrate-receive files KIND PREFIX", file=sys.stderr)
                    return 2
                summary = windows_migration.receive_files(sys.stdin.buffer, args.kind, args.prefix, outlook=args.outlook)
                print(json.dumps(summary))
            else:
                report = json.loads(sys.stdin.read(64 * 1024 * 1024))
                for line in windows_migration.receive_settings(report):
                    print(line)
        except (OSError, ValueError, KeyError) as error:
            print(f"migrate-receive: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "winapp":
        from . import windows_apps, wine_apps
        try:
            if args.winapp_action == "list":
                for app in windows_apps.load():
                    chosen, source, note = windows_apps.effective(app)
                    runtime = ""
                    if app.get("kind") == "app":
                        runtime = f" [{wine_apps.app_runtime(app)}{' ' + app['wine_version'] if app.get('wine_version') else ''}]"
                    print(f"{app['id']}\t{app['name']}\t{app['program']}\t{chosen} ({source}){runtime}{'  ' + note if note else ''}")
            elif args.winapp_action == "profiles":
                for p in wine_apps.PROFILES:
                    detail = p.get("reason") or p.get("note") or (f"on Linux: {p['native']}" if p.get("native") else "")
                    status = ("Wine (tested)" if p.get("tested") else "Wine (reported, to be tried)") if p["engine"] == "wine" \
                        else "needs the Windows VM"
                    if p.get("download"):
                        status += f", one-click {p['download']['version']}"
                    if p.get("web"):
                        status, detail = "web app on Omarchy (recommended; winapp add-web)", p["web"]["note"]
                    print(f"{p['id']}\t{status}\t{p['name']}"
                          + (f"\t{detail}" if detail else ""))
            elif args.winapp_action == "installers":
                winapp_policy = wine_apps.read_policy()
                if not winapp_policy or not winapp_policy["installer_share"]:
                    raise RuntimeError("no shared folder of installers is set by Group Policy")
                for name in wine_apps.share_installers(winapp_policy["installer_share"], wine_apps.profile(args.profile)):
                    print(name)
            elif args.winapp_action == "add-wine":
                installer, temporary = args.installer, None
                if args.from_share:
                    winapp_policy = wine_apps.read_policy()
                    if not winapp_policy or not winapp_policy["installer_share"]:
                        raise RuntimeError("no shared folder of installers is set by Group Policy")
                    installer = temporary = wine_apps.fetch_installer(winapp_policy["installer_share"], args.installer)
                log = []
                print("installing with Wine (a few minutes)…", flush=True)
                try:
                    app = windows_apps.add_wine(wine_apps.PORTABLE if args.portable else args.profile, installer, args.name,
                                                args.program, log=log, whole_folder=args.folder)
                finally:
                    if temporary:
                        import shutil
                        shutil.rmtree(temporary.parent, ignore_errors=True)
                    for line in log:
                        print(f"  {line}")
                print(f"added {app['name']} ({app['id']}) to the menu: {app['program']}")
            elif args.winapp_action == "add-web":
                print(f"added the web app to the menu: {windows_apps.add_web(args.profile)}")
            elif args.winapp_action == "add-catalog":
                print("installing (download, then Wine: a few minutes)…", flush=True)
                log = []
                try:
                    app, fallback = windows_apps.add_from_catalog(args.profile, log=log)
                finally:
                    for line in log:
                        print(f"  {line}")
                if fallback:
                    print(f"{app['name']} ({app['id']}) was added with the Windows VM: {fallback}. Its installer "
                          "opens in Windows at the first start.")
                else:
                    print(f"added {app['name']} ({app['id']}) to the menu: {app['program']}")
            elif args.winapp_action == "engine":
                app = windows_apps.set_engine(args.id, args.engine)
                chosen, source, note = windows_apps.effective(app)
                print(f"{app['name']} opens with {chosen} ({source}){': ' + note if note else ''}")
            elif args.winapp_action == "add":
                app = windows_apps.add_vm(args.name, args.program)
                print(f"added {app['name']} ({app['id']}) to the menu")
            elif args.winapp_action == "remove":
                print(f"removed {windows_apps.remove(args.id)['name']}")
            elif args.winapp_action == "run":
                windows_apps.run(args.id, args.file)
            elif args.winapp_action == "open":
                from . import open_confirm
                failed = 0
                for name in args.files:
                    try:
                        windows_apps.open_file(name, confirm=open_confirm.ask)
                    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
                        failed += 1
                        print(f"{name}: {error}", file=sys.stderr)
                        if args.notify:
                            windows_apps.notify(f"{Path(name).name}: {error}")
                return 1 if failed else 0
            elif args.winapp_action == "folio-status":
                # Folio's plugin poll: the entry shows only where Windows apps can open something.
                print(json.dumps({"actions": ["open"] if windows_apps.available() else []}))
            elif args.winapp_action == "doctor":
                from . import winapp_doctor
                checks = winapp_doctor.diagnose()
                print(winapp_doctor.report(checks))
                return 1 if any(level == "FAIL" for level, _n, _d in checks) else 0
            elif args.winapp_action == "gpu":
                from . import winapp_doctor, windows_gpu
                if args.gpu_action == "status":
                    conf = winapp_doctor.read_conf()
                    info = windows_gpu.detect()
                    mode = conf.get("GPU_PASSTHROUGH", "off") or "off"
                    pci = conf.get("GPU_PCI", "")
                    print(f"configured={mode}" + (f" ({pci})" if pci and mode != "off" else ""))
                    print(windows_gpu.summary_line(info))
                elif args.gpu_action == "enable":
                    state = windows_gpu.enable(args.mode, args.pci)
                    print(f"enabled experimental GPU passthrough: mode={state['mode']} pci={state['pci']} "
                          f"(iommu_group={state['iommu_group']})")
                    print("note: set SUSPEND_AFTER_MINUTES=0 in /etc/omarchy-enterprise/windows-vm.conf "
                          "while VFIO GPU passthrough is active, and recreate the dockur/windows container "
                          "with the VFIO devices and ARGUMENTS.")
                else:
                    res = windows_gpu.disable()
                    restored = f" (restored {res['restored_pci']})" if res.get("restored_pci") else ""
                    print(f"disabled GPU passthrough{restored}")
            elif args.winapp_action == "suspend":
                from . import winapp_doctor
                if args.suspend_action == "status":
                    conf = winapp_doctor.read_conf()
                    minutes = conf.get("SUSPEND_AFTER_MINUTES", "15")
                    timer = winapp_doctor._active(winapp_doctor.IDLE_TIMER, subprocess.run)
                    elapsed = winapp_doctor.idle_elapsed_minutes()
                    print(f"SUSPEND_AFTER_MINUTES={minutes}")
                    print(f"idle_timer={timer}")
                    if elapsed is not None:
                        print(f"idle_minutes={elapsed}")
                else:
                    value = winapp_doctor.set_suspend_minutes(args.minutes)
                    if value == 0:
                        print("automatic suspension of the Windows VM is now off (SUSPEND_AFTER_MINUTES=0)")
                    else:
                        print(f"automatic suspension set to {value} minutes (SUSPEND_AFTER_MINUTES={value})")
            elif args.winapp_action == "window-watch":
                from . import winapp_watch as watcher
                watcher.watch(args.run_dir, args.owner_pid)
            elif args.winapp_action == "scan":
                for app in windows_apps.scan():
                    print(f"{app['name']}\t{app['program']}")
            else:
                for name, program in windows_apps.VM_PRESETS:
                    print(f"{name}\t{program}")
                print("\nRun once in the VM (administrator command prompt):\n" + windows_apps.VM_REGISTRY)
        except (ValueError, RuntimeError, OSError) as error:
            print(f"omarchy-enterprise winapp: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "browser-sso":
        from . import browser_sso
        try:
            if args.bsso_action == "status":
                print(json.dumps(browser_sso.status(), indent=2))
            elif args.bsso_action == "disable" or getattr(args, "disable", False):
                print("\n".join(browser_sso.disable()))
            else:
                doc = {
                    "enabled": True,
                    "allowlist": args.allowlist,
                    "delegated": args.delegated,
                    "allow_non_fqdn": bool(args.allow_non_fqdn),
                }
                print("\n".join(browser_sso.apply(doc)))
        except (browser_sso.Invalid, OSError) as error:
            print(f"omarchy-enterprise browser-sso: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "password-expiry":
        from . import password_expiry
        try:
            if args.pexp_action == "status":
                print(json.dumps(password_expiry.status(), indent=2))
            elif args.pexp_action == "disable":
                print("\n".join(password_expiry.disable()))
            elif args.pexp_action == "apply":
                doc = {
                    "enabled": True,
                    "warn_days": args.warn_days,
                    "check_interval_hours": args.interval_hours,
                }
                print("\n".join(password_expiry.apply(doc)))
            elif args.pexp_action == "check":
                res = password_expiry.check_expiry(force=not args.notify)
                if args.notify:
                    password_expiry.notify(res)
                else:
                    print(json.dumps(res, indent=2))
            elif args.pexp_action == "change":
                if sys.stdin.isatty():
                    return subprocess.call(password_expiry.change_command())
                password_expiry.launch_password_change()
        except (password_expiry.Invalid, OSError) as error:
            print(f"omarchy-enterprise password-expiry: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "screen-lock":
        from . import screen_lock
        try:
            if args.slock_action == "status":
                print(json.dumps(screen_lock.status(), indent=2))
            elif args.slock_action == "disable":
                print("\n".join(screen_lock.disable()))
            elif args.slock_action == "run-idle":
                return screen_lock.run_idle()
            else:
                doc = {
                    "enabled": bool(args.enable_lock),
                    "idle_timeout_minutes": args.idle_minutes,
                    "dpms_off_minutes": args.dpms_minutes,
                    "banner_enabled": bool(args.enable_banner),
                    "banner_title": args.banner_title,
                    "banner_text": args.banner_text,
                }
                print("\n".join(screen_lock.apply(doc)))
        except (screen_lock.Invalid, OSError) as error:
            print(f"omarchy-enterprise screen-lock: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "network-drives":
        from . import network_drives
        try:
            if args.ndrives_action == "status":
                print(json.dumps(network_drives.status(), indent=2))
            elif args.ndrives_action == "disable":
                print("\n".join(network_drives.disable()))
            elif args.ndrives_action == "mount":
                res = network_drives.mount_all(force=bool(args.force))
                if res:
                    print(json.dumps(res, indent=2))
                return 0
            else:
                doc = {
                    "enabled": True,
                    "timeout_seconds": args.timeout,
                    "drives": args.drive,
                }
                print("\n".join(network_drives.apply(doc)))
        except (network_drives.Invalid, OSError) as error:
            print(f"omarchy-enterprise network-drives: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "kerberos-ticket":
        from . import kerberos_ticket
        env = kerberos_ticket.environment(newest=True)
        if env is not None and kerberos_ticket.publish(env, sign_in=True):
            print("The Kerberos ticket was made known to the user's services.")
        return 0
    if args.command == "update-policy":
        from . import update_policy
        try:
            if args.upol_action == "status":
                print(json.dumps(update_policy.status(), indent=2))
            elif args.upol_action == "disable":
                print("\n".join(update_policy.disable()))
            elif args.upol_action == "notice":
                return 0 if update_policy.send_notice(args.kind, args.packages) else 1
            elif args.upol_action == "run":
                res = update_policy.run_policy(ignore_window=bool(args.ignore_window))
                print(json.dumps(res, indent=2))
                return 0 if res.get("status") in ("ok", "applied", "up_to_date", "held_critical", "disabled", "outside_window",
                                                "rdp_session_open", "already_running", *update_policy.RETRIES) else 1
            else:
                doc = {
                    "enabled": True,
                    "mode": args.mode,
                    "window_start": args.window_start,
                    "window_end": args.window_end,
                    "days": args.days,
                    "snapshot_before_apply": not bool(args.no_snapshot),
                    "allow_domain_critical": bool(args.allow_domain_critical),
                    "extra_excluded": args.extra_excluded,
                }
                print("\n".join(update_policy.apply(doc)))
        except (update_policy.Invalid, OSError) as error:
            print(f"omarchy-enterprise update-policy: {error}", file=sys.stderr)
            return 1
        return 0
    if args.command == "gpresult":
        from . import group_policy
        print(group_policy.report(group_policy.read_state(services_apply.Host())))
        return 0
    if args.command == "workstation":
        args.service = "workstation"
        stdin = None
        if args.action == "apply" and args.account and sys.stdin.isatty():
            import getpass
            import io
            stdin = io.StringIO(getpass.getpass(f"Password of {args.account}: ") + "\n")
        return services_apply.main(args, stdin=stdin)
    if args.command == "deploy":
        try:
            return deployment.execute(args)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            print(f"Deployment stopped: {error if isinstance(error, ValueError) else type(error).__name__}", file=sys.stderr)
            return 1
    if args.command == "ad-diagnostics":
        try:
            if args.machine != (os.geteuid() == 0):
                raise ValueError("Run machine diagnostics as administrator and session diagnostics as the session user")
            checks = ad_diagnostics.report(machine=args.machine, controllers=args.dc)
            print(serialize(checks), end="")
            return 0 if ad_diagnostics.passed(checks) else 1
        except ValueError as error:
            print(f"omarchy-enterprise: {error}", file=sys.stderr)
            return 1
    if args.command == "publish-file-servers":
        return pilot_publication.execute(args, product=True)
    if os.geteuid() == 0:
        print("Run as an unprivileged user.", file=sys.stderr)
        return 1
    store = Store(args.state_dir)
    try:
        if args.command == "operational":
            return operational_cli.execute(args)
        if args.command == "phase11":
            return phase11_cli.execute(args)
        if args.command == "install":
            config = configuration(args)
            print(serialize(config), end="")
            if not args.dry_run:
                return install_profile(store, config)
        elif args.command == "uninstall":
            targets = Store.names if args.component == "all" else {f"{args.component}.json"}
            with store.locked():
                store.change(**dict.fromkeys(targets))
        elif args.command == "rollback":
            with store.locked():
                print("Rolled back." if store.rollback() else "No transaction to roll back.")
        elif args.command == "recover":
            with store.locked():
                if store.recover(abort=args.abort):
                    print("Interrupted transaction cancelled." if args.abort else "Recovered.")
                else:
                    print("No interrupted transaction.")
        elif args.command == "migration":
            if args.action == "discover" and args.commands:
                raise ValueError("Select commands with migration preview")
            print(serialize(migration.Migration().preview(args.commands)), end="")
        elif args.command == "hook-review":
            return legacy_review.review_command(args)
        elif args.command == "installation":
            if (args.action == "adopt") != bool(args.confirm):
                raise ValueError("Adoption requires the explicit installation review token")
            report = installation.adopt(store, args.confirm) if args.confirm else installation.review()
            print(serialize(report), end="")
        elif args.command == "doctor":
            if not args.summary and (args.image_root is not None or args.services):
                raise ValueError("--image-root and --services require --summary")
            if args.image_root is not None and args.services:
                raise ValueError("Image summaries cannot query running host services")
            if args.rdp_policy and not args.remote_desktop:
                raise ValueError("--rdp-policy requires --remote-desktop")
            if args.summary:
                if any((args.network, args.file_servers, args.remote_desktop, args.windows_storage,
                        args.windows_compose, args.btrfs_counters)):
                    raise ValueError("Enterprise summary is a separate offline check")
                report = enterprise_status.summary(store, SYSTEM_POLICY) if args.image_root is None else (
                    enterprise_status.image_summary(args.image_root))
                if args.services:
                    runtime = host_diagnostics.report(runtime=True)
                    report.update(services=runtime["services"], windows_runtime=runtime["windows_runtime"])
                print(serialize(report), end="")
                return 0
            if args.remote_desktop:
                if any((args.network, args.file_servers, args.windows_storage,
                        args.windows_compose, args.btrfs_counters)):
                    raise ValueError("Remote Desktop diagnostics are a separate offline check")
                candidate = remote_desktop.validate(policy.load_file(args.rdp_policy.absolute())) if args.rdp_policy else None
                report = remote_desktop.diagnostics(candidate)
                report.update(host_diagnostics.inbound_rdp(candidate))
                print(serialize(report), end="")
                return 0
            if args.file_servers:
                if any((args.network, args.windows_storage, args.windows_compose, args.btrfs_counters)):
                    raise ValueError("File Servers diagnostics are a separate offline check")
                return bookmarks.diagnostics(SYSTEM_POLICY)
            if args.windows_storage is not None:
                if args.network:
                    raise ValueError("Storage diagnostics do not use --network")
                report = windows_storage.diagnostics(args.windows_storage,
                                                     compose_path=args.windows_compose,
                                                     counters=args.btrfs_counters)
                print(serialize(report), end="")
                return 0
            if args.windows_compose is not None or args.btrfs_counters:
                raise ValueError("Specify the Windows storage path for storage diagnostics")
            return doctor(store, network=args.network)
        elif args.command == "desktop":
            from .control_center.launcher import run
            return run(store, SYSTEM_POLICY, lambda: desktop_console(store), force=args.zenity)
        elif args.command == "remote-desktop":
            if args.check_port and not args.deployment_plan:
                raise ValueError("--check-port requires --deployment-plan")
            document = policy.load_file(args.policy.absolute()) if args.policy else None
            if args.tls_directory is not None and (
                    not isinstance(document, dict) or not document.keys() & {"workstation", "enterprise"}
                    or args.acknowledge_delegation or args.graphics_toml or args.migrate_policy or args.require_ready):
                raise ValueError("--tls-directory requires Enterprise RDP policy review")
            if args.acknowledge_delegation:
                print(remote_desktop.DELEGATION_WARNING, file=sys.stderr)
                print(serialize(remote_desktop.acknowledge_delegation(document)), end="")
            elif args.deployment_plan:
                print(serialize(remote_desktop.deployment_plan(
                    document, check_port=args.check_port, tls_directory=args.tls_directory)), end="")
            elif args.graphics_toml:
                from . import hypr_rdp
                candidate = remote_desktop.validate(document)
                if candidate["backend"] != hypr_rdp.BACKEND:
                    raise ValueError("Managed graphics export requires a hypr-rdp policy")
                print(hypr_rdp.managed_toml(candidate["hypr_rdp"]), end="")
            elif args.migrate_policy:
                print(serialize(remote_desktop.migrate(document)), end="")
            elif args.require_ready:
                candidate = remote_desktop.validate(document) if args.policy else remote_desktop.defaults()
                readiness = remote_desktop.production_readiness(candidate)
                print(serialize(readiness), end="")
                return 0 if readiness["ready"] else 1
            else:
                candidate = remote_desktop.validate(document) if args.policy else None
                print(serialize(remote_desktop.diagnostics(candidate, tls_directory=args.tls_directory)), end="")
        elif args.command == "inventory":
            print(serialize(operations.inventory()), end="")
        elif args.command == "updates":
            return operations.updates()
        elif args.command in ("guard", "compliance"):
            with args.manifest.open(encoding="utf-8") as stream:
                manifest = json.load(stream)
            check = operations.guard if args.command == "guard" else operations.compliance
            checks = check(args.root, manifest)
            print(serialize(checks), end="")
            return 0 if all(checks.values()) else 1
        elif args.command == "certificate":
            operations.certificate(args.path)
        elif args.command == "print-file":
            operations.print_file(args.queue, args.path)
        elif args.command == "ad-config":
            files = directory.render(args.domain, args.workgroup, args.users, args.admins,
                                     preferred_dcs=args.preferred_dc,
                                     discovery_fallback=args.dc_discovery_fallback)
            if args.output_dir:
                directory.stage(args.output_dir, files)
            else:
                print(serialize(files), end="")
        elif args.command == "lab-provision":
            inputs = ((args.domain, args.workgroup, args.users, args.admins)
                      if args.lab_action == "apply" else ())
            changed = lab.run(args.lab_action, args.root, inputs, abort=getattr(args, "abort", False))
            if not changed:
                print("No pending transaction or rollback.")
        elif args.command == "provision-image":
            return provision_image(args)
        elif args.command == "provision-wizard":
            from .control_center.launcher import run
            return run(store, SYSTEM_POLICY, lambda: wizard.run(args.root, dry_run=args.dry_run, store=store),
                       installer=True, root=args.root, dry_run=args.dry_run, force=args.zenity, require_native=args.native)
        elif args.command == "policy-refresh":
            status = graphical.apply_login_integrations() if args.login else 0
            resources = refresh(store, args.policy)
            if args.login:
                bookmarks.update(resources)
            return status
        elif args.command == "file-servers":
            if args.action in ("list", "refresh", "clear", "set", "remove"):
                return bookmarks.manage(args, SYSTEM_POLICY)
            return file_server_session(args, product=True)
        elif args.command in ("desktop-integration", "pilot-desktop"):
            return pilot_desktop.apply(args.target, args.action, args.confirm,
                                       product=args.command == "desktop-integration")
        elif args.command == "pilot-session":
            return file_server_session(args)
        elif args.command == "rdp-status":
            return rdp_status(sessions=args.sessions)
        elif args.command == "console":
            return console(store)
        elif args.command == "windows-plan":
            print(serialize(windows.compose(args.image, args.cpu, args.memory, args.disk,
                                            storage=args.storage_path, disk_io=args.disk_io,
                                            disk_cache=args.disk_cache, restart=args.restart)), end="")
        elif args.command == "rdp-capabilities":
            print(serialize(windows.capabilities()), end="")
        elif args.command == "windows-connect":
            return windows_prompt()
        elif args.command == "windows-lifecycle":
            if args.action == "status":
                print(serialize(host_diagnostics.report(runtime=True)["windows_runtime"]), end="")
                return 0
            return windows.lifecycle(args.action)
        elif args.command == "kerberos-smb-check":
            status = session.smb_status(args.uri)
            print(f"Kerberos SMB: {status}")
            return 0 if status == "PASS" else 1
        elif args.command == "rdp":
            return connect_windows(args.host, args.account, args.port,
                                   kerberos_session=args.kerberos_session,
                                   kerberos_probe=args.kerberos_probe)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.", file=sys.stderr)
        return 130
    except subprocess.SubprocessError:
        print("omarchy-enterprise: A required command failed or timed out.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        message = ("Hook review stopped. Check the reviewed input and use a private staging directory."
                   if args.command == "hook-review" and isinstance(error, OSError) else str(error))
        print(f"omarchy-enterprise: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
