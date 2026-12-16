# SPDX-License-Identifier: MIT
"""Categorical desktop views over the reviewed backend interfaces."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .. import (__version__, ad_diagnostics, diagnostics, graphical, installation,
                operations, pilot_session, policy, remote_desktop, windows)
from ..state import read
from .jobs import run_process
from .localization import _

PAGES = {
    "overview": (_("Overview"), "view-grid-symbolic", _("Installation, services and workstation readiness.")),
    "setup": (_("Configure this PC"), "emblem-system-symbolic", _("Join the domain and apply the settings of a reference workstation.")),
    "directory": (_("Active Directory"), "system-users-symbolic", _("Configuration, services and login evidence.")),
    "domain": (_("Domain Administration"), "preferences-system-network-symbolic", _("Active Directory tools: users, DNS, DHCP, Group Policy and more.")),
    "access": (_("Sign-in & SSH"), "system-lock-screen-symbolic", _("Login screen for domain and local accounts, SSH for domain groups.")),
    "grouppolicy": (_("Group Policy"), "document-properties-symbolic", _("Settings of this PC from the domain's Group Policy Objects (gpupdate, gpresult).")),
    "firewall": (_("Firewall"), "security-high-symbolic", _("Which computers may reach Remote Desktop, SSH and other services of this PC.")),
    "proxy": (_("Proxy"), "network-server-symbolic", _("Proxy server for browsers, updates and command-line tools.")),
    "files": (_("File Servers"), "folder-remote-symbolic", _("Authorized resources and managed Nautilus bookmarks.")),
    "printers": (_("Printers"), "printer-symbolic", _("CUPS configuration and queue availability.")),
    "windows": (_("Windows VM"), "computer-symbolic", _("Start and open the Windows virtual machine.")),
    "vmware": (_("VMware"), "network-server-symbolic", _("Omnissa Horizon virtual desktops and vSphere (vCenter, VMware Remote Console).")),
    "remote": (_("Remote Desktop"), "network-workgroup-symbolic", _("Remote Desktop service, access and sessions.")),
    "contacts": (_("Contacts & Calendars"), "x-office-address-book-symbolic", _("Thunderbird with CardDAV, CalDAV and the LDAP address book.")),
    "security": (_("Security"), "security-high-symbolic", _("Integrity, audit, compliance and certificates.")),
    "inventory": (_("Inventory"), "drive-harddisk-symbolic", _("Hardware and software summary.")),
    "updates": (_("Updates & Recovery"), "software-update-available-symbolic", _("Package integrity and recovery readiness.")),
    "installer": (_("Installer"), "system-software-install-symbolic", _("Review the workstation or stage a disposable installation.")),
}

STATES = {
    "WAITING PERMISSION": _("Waiting for the domain's permission"),
    "ACTIVE": _("Active"), "AVAILABLE": _("Available"), "PASS": _("Current verified result"),
    "RECORDED": _("Previously recorded result"), "CONFIGURED": _("Configured"),
    "ACCESS RESTRICTED": _("Access restricted"), "NOT CONFIGURED": _("Not configured"),
    "OPTIONAL": _("Optional, not used"), "ON DEMAND": _("Starts on demand"), "NOT IN USE": _("Not in use"),
    "NOT TESTED": _("Not tested"), "UNAVAILABLE": _("Unavailable"), "FAILED": _("Failed"),
    "DISABLED": _("Disabled"), "BLOCKED": _("Blocked"), "UNKNOWN": _("Unknown"),
    "EXPERIMENTAL": _("Experimental"), "NOT_CONFIGURED": _("Not configured"),
    "READY": _("Ready"), "MISSING": _("Certificate missing"), "MISSING_STORE": _("TLS store missing"),
    "UNSAFE": _("Unsafe or inaccessible material"), "INVALID": _("Certificate or key invalid"),
    "EXPIRED": _("Certificate expired"), "NOT_YET_VALID": _("Certificate not yet valid"),
    "RENEWAL_DUE": _("Certificate renewal due"), "NOT_TESTED": _("Not tested"),
    "INACTIVE": _("Inactive"), "OFF": _("Off"), "UNVERIFIED": _("Unverified"),
    "ACTIVATING": _("Activating"), "DEACTIVATING": _("Deactivating"), "RELOADING": _("Reloading"),
    "RUNNING": _("Running"), "STOPPED": _("Stopped"), "PAUSED": _("Paused"),
    "RESTARTING": _("Restarting"), "REMOVING": _("Removing"), "ABSENT": _("Absent"),
    "MANUAL START ONLY": _("Manual start only"), "NO_VALID_CACHE": _("No valid ticket"),
    "OPERATION NOT PERMITTED": _("Access restricted"),
    "TIMEOUT": _("Timed out"), "CLEAN INSTALLATION": _("Clean installation"),
    "EXISTING STANDALONE": _("Existing standalone"), "EXISTING AD-INTEGRATED": _("Existing AD integration"),
    "LEGACY ENTERPRISE": _("Existing Enterprise review"), "MANAGED UPGRADE": _("Managed upgrade"),
    "OMARCHY ENTERPRISE": _("Omarchy Enterprise"), "CUSTOM THEME CONFIGURED": _("Custom theme configured"),
    "EMPTY THEME CONFIGURED": _("Empty theme setting"), "NO CURRENT THEME FOUND": _("No current theme found"),
}
PROFILE_NAMES = {"standalone": _("Standalone"), "active-directory": _("Active Directory integration preview"),
                 "full-enterprise": _("Full Enterprise")}
RDP_BLOCKERS = {
    "RDP_AD_PROVIDER": _("Verified Kerberos NLA principal, TLS binding and authoritative SID mapping are unavailable."),
    "RDP_STANDALONE_OWNER": _("The standalone service has no qualified authenticated OS owner handoff."),
    "RDP_AUTHENTICATED_ROUTING": _("The transport cannot route an admitted connection to its owned session."),
    "RDP_MSTSC_REGRESSION": _("The current engine requires an isolated Microsoft mstsc regression."),
    "RDP_PRIVATE_SUPERVISOR": _("A qualified private-session supervisor and live user isolation are required."),
    "RDP_CONSOLE_PROTECTION": _("Physical display protection, input isolation and authenticated local resume require qualification."),
    "RDP_AD_GROUP_POLICY": _("Configure a dedicated Active Directory authorization group."),
    "RDP_TLS_IDENTITY": _("Configure a TLS server identity and validate client trust."),
    "RDP_FIREWALL_APPROVAL": _("A non-loopback listener requires explicit source-scoped firewall approval."),
    "RDP_CHANNEL_ENFORCEMENT": _("The requested redirection policy requires live enforcement qualification."),
}


def prerequisite_label(key):
    names = {
        "x86_64 architecture": _("x86_64 architecture"),
        "Arch-compatible operating system": _("Arch-compatible operating system"),
        "KVM device access": _("KVM device access"),
    }
    return names.get(key, key)


@dataclass(frozen=True)
class Status:
    code: str

    @property
    def text(self):
        return STATES.get(self.code, STATES["UNKNOWN"])


@dataclass(frozen=True)
class View:
    rows: tuple
    advanced: dict | None = None
    remote_policy: dict | None = None
    # Remote Desktop: the live service rows shown on the page (rows keeps the review model).
    live: tuple | None = None


def state(code):
    return Status(code)


WINDOWS_LAUNCHER = "/usr/bin/omarchy-enterprise-windows"
WINDOWS_CONF = "/etc/omarchy-enterprise/windows-vm.conf"
CONSOLE_PRIVACY = ("/usr/lib/oe-rdp/oe-rdp-console-privacy", "/opt/oe-rdp-lab/oe-rdp-console-privacy")
UNIT_STATES = {"active": "ACTIVE", "inactive": "INACTIVE", "failed": "FAILED", "activating": "ACTIVATING",
               "deactivating": "DEACTIVATING", "reloading": "RELOADING"}


RDP_ENV = "/etc/oe-rdp/oe-rdp.env"


def _assignments(path, keys):
    values = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in keys:
                values[key.strip()] = value.strip().strip('"')
    except (OSError, UnicodeDecodeError):
        pass
    return values


def rdp_listen_address(env=RDP_ENV):
    return _assignments(env, {"OE_RDP_BIND"}).get("OE_RDP_BIND", "")


def rdp_windows_port_conflict(env=RDP_ENV, conf=WINDOWS_CONF):
    """True when oe-rdp listens on every address on the port the Windows VM publishes on the loopback.

    A wildcard listener also holds 127.0.0.1:<port>: Docker cannot publish the VM's port, and the launcher
    would reach oe-rdp instead of Windows."""
    bind = rdp_listen_address(env)
    if not bind or not Path(conf).exists():
        return False
    address, _sep, port = bind.rpartition(":")
    vm = {"HOST": "127.0.0.1", "PORT": "3389"} | _assignments(conf, {"HOST", "PORT"})
    return (address in ("0.0.0.0", "[::]") and port == vm["PORT"]
            and vm["HOST"] in ("127.0.0.1", "localhost", "::1"))


def remote_service_state():
    """State of the installed oe-rdp service, or DISABLED when the package is not installed."""
    from .. import diagnostics
    report = diagnostics.inbound_rdp(runtime=True)
    if report["product_capability"] != "AVAILABLE":
        return state("DISABLED")
    return state(report["runtime_state"] if report["runtime_state"] in STATES else "UNKNOWN")


def live_remote_rows():
    """The running Remote Desktop service (oe-rdp), readable without privileges."""
    from .. import services_apply
    live = services_apply.status(services_apply.Host())
    document = live.get("document")
    rows = [
        (_("Remote Desktop service"), state(UNIT_STATES.get(live.get("active"), "UNAVAILABLE"))),
        (_("Start automatically"), state("ACTIVE" if live.get("enabled") == "enabled" else "DISABLED")),
        (_("Authentication"), _("Kerberos (NLA) with the domain computer account")),
    ]
    if rdp_listen_address():
        rows.append((_("Listening address"), rdp_listen_address()))
    if rdp_windows_port_conflict():
        rows.append((_("Windows VM port"), _("Conflict: the service listens on every address and holds the "
                                             "Windows VM port; set OE_RDP_BIND in /etc/oe-rdp/oe-rdp.env "
                                             "to the LAN address")))
    if document:
        rows += [
            (_("Session mode"), _("Multisession (like Windows Server RDS)") if document["session_mode"] == "multisession"
             else _("Workstation (like Windows 11 Pro)")),
            (_("Allowed AD groups"), ", ".join(document["allowed_groups"])),
            (_("One session per user"), _("Yes") if document["single_session_per_user"] else _("No")),
            (_("Allow connections by IP address"), _("Yes") if document.get("allow_ip_logon", True) else _("No")),
            (_("Maximum sessions"), str(document["max_sessions"])),
            (_("Disconnected timeout (minutes, 0 = never)"), str(document["disconnected_timeout_minutes"])),
            (_("Idle timeout (minutes, 0 = never)"), str(document.get("idle_timeout_minutes", 0))),
        ]
    else:
        rows.append((_("Remote Desktop settings"), state("NOT CONFIGURED")))
    rows.append((_("Console privacy"), state("AVAILABLE" if any(Path(p).exists() for p in CONSOLE_PRIVACY)
                                              else "UNAVAILABLE")))
    return tuple(rows)


def service(units, name):
    row = units.get(name + ".service", {})
    if row.get("unit") != "CONFIGURED":
        return state(row.get("unit", "UNKNOWN"))
    # A stopped service that is not enabled is simply not used on this workstation (for example smb on a
    # domain member that shares no folders): not something to check.
    if row.get("activity") == "INACTIVE" and row.get("enabled") in ("disabled", "masked"):
        return state("NOT IN USE")
    return state(row.get("activity"))


def command_ready(name):
    return state("AVAILABLE" if os.access("/usr/bin/" + name, os.X_OK) else "UNAVAILABLE")


GUARD_BACKUPS = Path("/var/lib/omarchy-enterprise/backups")
SSSD_DIRECTORY = Path("/etc/sssd")


def windows_start_policy():
    """The packaged launcher starts the VM when a user opens it."""
    if os.access(WINDOWS_LAUNCHER, os.X_OK) and Path(WINDOWS_CONF).exists():
        return state("ON DEMAND")
    return state("MANUAL START ONLY")


def guard_state():
    """Guard's files are root-only; a saved baseline is visible as its directory."""
    if not os.access("/usr/bin/omarchy-enterprise-guard", os.X_OK):
        return state("UNAVAILABLE")
    return state("CONFIGURED" if GUARD_BACKUPS.is_dir() else "NOT CONFIGURED")


def directory_state(rows, units):
    """AD configuration; when its files are root-only, the running SSSD shows it is in use."""
    result = configured(rows)
    if result.code == "ACCESS RESTRICTED" and SSSD_DIRECTORY.is_dir():
        sssd = service(units, "sssd")
        if sssd.code == "ACTIVE":
            return sssd
    return result


def optional(status):
    """Steps of the offline installer that a managed workstation does not need."""
    return state("OPTIONAL") if getattr(status, "code", None) == "NOT CONFIGURED" else status


def admin(name):
    return state("ACCESS RESTRICTED" if os.access("/usr/bin/" + name, os.X_OK) else "UNAVAILABLE")


def configured(rows):
    codes = {row.get("metadata", "UNKNOWN") for row in rows.values()}
    return state(next((code for code in ("FAILED", "ACCESS RESTRICTED", "UNVERIFIED", "CONFIGURED")
                       if code in codes), "NOT CONFIGURED"))


def queues():
    server = diagnostics.probe(["/usr/bin/lpstat", "-r"])
    if isinstance(server, str):
        return state(server), []
    if server.returncode:
        return probe_status(server), []
    if server.stdout.strip() != "scheduler is running":
        return state("INACTIVE"), []
    result = diagnostics.probe(["/usr/bin/lpstat", "-p"])
    if isinstance(result, str):
        return state(result), []
    if result.returncode:
        if "no destinations added" in result.stderr.lower():
            return state("NOT CONFIGURED"), []
        return probe_status(result), []
    rows = []
    for line in result.stdout.splitlines():
        match = re.fullmatch(r"printer ([A-Za-z0-9][A-Za-z0-9_.-]{0,126}) (.*)", line)
        if match:
            name, message = match.groups()
            code = ("DISABLED" if re.search(r"\bdisabled\b", message) else
                    "AVAILABLE" if message.startswith(("is idle", "now printing")) else "UNKNOWN")
            rows.append((name, state(code)))
    return state("AVAILABLE" if rows else "NOT CONFIGURED"), rows


def probe_status(result):
    if isinstance(result, str):
        return state(result)
    if not result.returncode:
        return state("PASS")
    restricted = any(phrase in result.stderr.lower() for phrase in
                     ("permission denied", "operation not permitted", "not authorized", "forbidden"))
    return state("ACCESS RESTRICTED" if restricted else "FAILED")


def reviewed_profile(store):
    if not store.validate_directory():
        return {}
    if os.path.lexists(store.journal):
        raise ValueError("Profile transaction in progress")
    history = store.history()
    actual = store.snapshot()
    if (actual != (history["after"] if history else store.empty) or history != store.history()
            or os.path.lexists(store.journal)):
        raise ValueError("Profile differs from its reviewed history")
    document = json.loads(actual["profile.json"] or "{}")
    if not isinstance(document, dict):
        raise ValueError("Invalid reviewed profile")
    return document


def private_profile(store):
    try:
        name = reviewed_profile(store).get("profile")
        return PROFILE_NAMES.get(name, state("NOT CONFIGURED" if name is None else "FAILED"))
    except (AttributeError, OSError, ValueError, TypeError):
        return state("BLOCKED")


def freerdp_available():
    try:
        return bool(windows.client())
    except ValueError:
        return False


class Backend:
    def __init__(self, store, source):
        self.store, self.source = store, source

    def resources(self):
        try:
            return state("CONFIGURED"), pilot_session.active_resources(self.source)
        except FileNotFoundError:
            return state("NOT CONFIGURED"), {}
        except PermissionError:
            return state("ACCESS RESTRICTED"), {}
        except (ValueError, OSError):
            return state("FAILED"), {}

    def open_share(self, label, uri):
        pilot_session.session_ready()
        if pilot_session.active_resources(self.source).get(label) != uri:
            raise PermissionError
        subprocess.Popen(["/usr/bin/nautilus", "--", uri], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def recorded_review(self, host):
        try:
            if not self.store.validate_directory():
                return state("NOT CONFIGURED")
            receipt = self.store.read_record(self.store.directory / "installation-adoption.json")
        except PermissionError:
            return state("ACCESS RESTRICTED")
        except (OSError, ValueError):
            return state("FAILED")
        if receipt is None:
            return state("NOT CONFIGURED")
        if receipt.get("schema") != 1 or receipt.get("scope") != "metadata only" or receipt.get("managed") is not False:
            return state("FAILED")
        if receipt.get("review_token") != host["review_token"]:
            return state("UNVERIFIED")
        return state("RECORDED")

    def overview(self, token):
        host = installation.review()
        units = diagnostics.services()
        ad = diagnostics.configuration(Path("/"))
        printer = queues()[0] if not token.is_set() else state("NOT TESTED")
        rows = (
            (_("Installed Enterprise version"), __version__),
            (_("Saved installation profile"), optional(private_profile(self.store))),
            (_("Workstation detection"), state(host["workflow"])),
            (_("Recorded installation review"), optional(self.recorded_review(host))),
            (_("Active Directory configuration"), directory_state(ad["SSSD"] | ad["PAM"], units)),
            (_("Integrity Guard"), guard_state()),
            (_("File Server policy"), self.resources()[0]),
            (_("Printer availability"), printer),
            (_("Windows start policy"), windows_start_policy()),
            (_("Inbound Remote Desktop"), remote_service_state()),
            (_("Update discovery tool"), command_ready("checkupdates")),
        )
        return View(rows + tuple((unit.removesuffix(".service"), service(units, unit.removesuffix(".service")))
                                 for unit in units))

    def directory(self, token):
        report = diagnostics.report(runtime=True)
        units = report["services"]
        configuration = report["configuration"]
        sddm = configuration["SDDM"]
        rows = (
            (_("AD configuration presence"), configured(configuration["SSSD"] | configuration["PAM"])),
            (_("SSSD service"), service(units, "sssd")),
            (_("SSSD configuration validation"), admin("omarchy-enterprise-admin")),
            (_("Winbind service"), service(units, "winbind")),
            (_("Samba configuration"), configured(configuration["Samba"])),
            (_("PAM integration"), configured(configuration["PAM"])),
            (_("SDDM service"), service(units, "sddm")),
            (_("SDDM configuration"), configured(sddm["sources"])),
            (_("SDDM theme"), state(sddm["configured_theme"])),
            (_("Machine trust verification"), admin("omarchy-enterprise-ad-testjoin")),
            (_("AD authentication acceptance"), state(report["functional_acceptance"]["AD authentication"])),
            (_("PAM login acceptance"), state(report["functional_acceptance"]["PAM login"])),
            (_("SDDM login acceptance"), state(report["functional_acceptance"]["SDDM login"])),
        )
        return View(rows, report)

    def printers(self, token):
        ready, entries = queues()
        return View(((_("CUPS queues"), ready),
                     (_("Printer settings"), state("AVAILABLE" if graphical.printer_available() else "UNAVAILABLE")),
                     (_("Queue administration authorization"), state("NOT TESTED")), *entries))

    def windows(self, token):
        units = diagnostics.services()
        runtime = diagnostics.windows_runtime(activity=service(units, "docker").code, query=not token.is_set())
        container = runtime["containers"]
        return View((
            (_("Windows VM launcher"), state("AVAILABLE" if os.access(WINDOWS_LAUNCHER, os.X_OK) else "UNAVAILABLE")),
            (_("Launcher configuration"), state("CONFIGURED" if Path(WINDOWS_CONF).exists() else "NOT CONFIGURED")),
            (_("Docker runtime"), state(runtime["executable"])),
            (_("Docker service"), state(runtime["service"])),
            (_("Container query access"), state(runtime["access"])),
            (_("Windows containers"), ", ".join(state(row).text for row in container)
             if isinstance(container, list) else state(container)),
            (_("Desired start policy"), windows_start_policy()
             if runtime["desired_start_policy"] == "MANUAL START ONLY" else state(runtime["desired_start_policy"])),
            (_("Effective restart policy"), state(runtime["restart_policy"])),
            (_("Storage readiness"), state(runtime["storage"])),
            (_("FreeRDP client"), state("AVAILABLE" if freerdp_available() else "UNAVAILABLE")),
            *(((_("Windows VM port"), _("Conflict: the Remote Desktop service listens on every address and "
                                        "holds this port; set OE_RDP_BIND in /etc/oe-rdp/oe-rdp.env to the "
                                        "LAN address")),) if rdp_windows_port_conflict() else ()),
        ), runtime)

    def remote(self, token, *, policy_path=None):
        if policy_path is not None:
            values = remote_desktop.validate(policy.load_file(Path(policy_path).absolute()))
        else:
            values = None
            try:
                saved = (read(self.store.file_path("rdp-review.json"), private=True, limit=32768)
                         if self.store.validate_directory() else None)
                document = json.loads(saved) if saved is not None else reviewed_profile(self.store).get("remote_desktop")
                if document is not None:
                    values = remote_desktop.validate(document)
                policy_status = state("CONFIGURED" if values is not None else "NOT CONFIGURED")
            except (AttributeError, OSError, ValueError, TypeError):
                policy_status = state("BLOCKED")
        tls_directory = self.store.directory.absolute() / "rdp-tls"
        report = remote_desktop.diagnostics(values, tls_directory=tls_directory)
        if policy_path is not None:
            report["deployment_plan"] = remote_desktop.deployment_plan(values, tls_directory=tls_directory)
        native = report["native_review"]
        workstation = report.get("workstation")
        enterprise = report.get("enterprise")
        tls = (enterprise or workstation or {}).get("tls")
        unit = remote_desktop.PRODUCTION_UNIT
        observed = diagnostics.services(units=(unit,))
        native["service_observation"] = observed.get(unit, {})
        service_status = service(observed, unit.removesuffix(".service"))
        rows = (
            (_("Inbound RDP"), state(report["activation"])),
            (_("Remote Desktop policy file"), state("CONFIGURED")) if policy_path is not None
            else (_("Saved Remote Desktop policy"), policy_status),
            (_("hypr-rdp executable"), state("AVAILABLE" if
              report["candidates"]["hypr-rdp"]["command_available"] else "UNAVAILABLE")),
            (_("Full inbound acceptance"), state("BLOCKED")),
            (_("Qualified inbound backend"), state("AVAILABLE" if report["qualified_backend"] else "UNAVAILABLE")),
            (_("Independent remote sessions") if (enterprise or {}).get("desktop_mode") == "multiuser"
             else _("Physical console handover"),
             state("BLOCKED")),
            (_("Peripheral redirection"), state("BLOCKED")),
            (_("Native RDP service"), state(native["service"]) if service_status.code == "UNAVAILABLE"
             else service_status),
            (_("Listener"), state(native["listener"]["status"])),
            (_("Authentication provider"), state(native["authentication"]["status"])),
            (_("Certificate status"), state(tls["readiness"]["state"] if tls else native["certificate"])),
            (_("Session listing and disconnect"), state(native["sessions"]["status"])),
            (_("Administrator policy review"), state(native["policy"])),
            (_("Clipboard policy"), state(native["clipboard"])),
            (_("Drive redirection policy"), state(native["drives"])),
            (_("Display profiles"), state(native["display"]["status"])),
            (_("Performance information"), state(native["performance"])),
            (_("RDP diagnostics"), state(native["diagnostics"])),
            (_("Deployment readiness"), state(native["deployment"])),
            (_("Compatibility mode"), state("BLOCKED")),
        )
        rows += tuple((_("Readiness blocker"), RDP_BLOCKERS[code])
                      for code in report["production_readiness"]["blocked_by"])
        if tls:
            rows += (
                (_("TLS certificate policy"), _("Automatic") if tls["mode"] == "automatic" else _("Enterprise PKI")),
                (_("Certificate expiration"), tls["readiness"].get("expires_at") or state("UNAVAILABLE")),
                (_("RDP client certificate trust"), state(tls["client_trust"])),
            )
        if candidate := report.get("hypr_rdp"):
            graphics, options = candidate["graphics"], candidate["upstream_options"]
            channels, limits = candidate["channels"], candidate["limits"]
            rows += (
                (_("Planned TCP port"), str(native["listener"]["port"])),
                (_("AD RDP authentication"), state(candidate["AD_RDP_AUTHENTICATION"])),
                (_("Hardware acceleration"), state(graphics["hardware_acceleration"].replace("_", " "))),
                (_("Hardware encoding"), state(graphics["hardware_encoding"].replace("_", " "))),
                (_("H.264 encoder policy"), graphics["encoding"]),
                (_("Capture protocol"), options["capture_mode"]),
                (_("Resolution"), _("Client-selected") if graphics["dynamic_resolution"] else options["resolution"]),
                (_("Performance profile"), candidate["profile"]),
                (_("Audio playback policy"), channels["audio"]),
                (_("Requested clipboard policy"), channels["clipboard"]),
                (_("Clipboard file transfer policy"), channels["files"]),
                (_("Total session limit"), str(limits["sessions"])),
                (_("Per-owner session limit"), str(limits["per_owner"])),
                (_("Idle timeout (seconds)"), str(limits["idle_seconds"])),
                (_("Reconnect window (seconds)"), str(limits["reconnect_seconds"])),
            )
        if workstation:
            rows += (
                (_("Interactive desktop owners"), str(workstation["interactive_owners"])),
                (_("Different-user access"), _("Denied")),
                (_("Console resume"), _("Authentication required")),
                (_("Disconnected timeout (seconds)"), str(workstation["disconnected_timeout"])),
                (_("On disconnect"), _("Allow same-owner reconnect") if workstation["disconnect_policy"] == "retain"
                 else _("Require authenticated local resume")),
                (_("RDP enablement requested"), _("Yes") if workstation["enable_requested"] else _("No")),
                (_("Allowed AD group"), state("CONFIGURED" if workstation["authorization_group_configured"]
                                                else "NOT CONFIGURED")),
            )
        if enterprise:
            rows += (
                (_("Desktop mode"), _("Multiuser Mode") if enterprise["desktop_mode"] == "multiuser"
                 else _("Workstation Mode")),
                (_("Authenticated routing"), state("BLOCKED")),
                (_("Active sessions"), state("UNAVAILABLE")),
                (_("Resource consumption"), state("UNAVAILABLE")),
                (_("TLS and NLA"), _("Required")),
            )
            if multiuser := enterprise.get("multiuser"):
                rows += (
                    (_("Multiuser capacity"), str(multiuser["budgeted_capacity"])),
                    (_("Disconnected timeout (seconds)"), str(multiuser["disconnected_timeout"])),
                    (_("RDP enablement requested"), _("Yes") if enterprise["enable_requested"] else _("No")),
                )
        # The live service comes first; the earlier review model stays in the advanced diagnostics.
        report = dict(report)
        report["review_rows"] = [[str(key), getattr(value, "code", str(value))] for key, value in rows]
        return View(rows, report, values, live_remote_rows())

    def contacts(self, token):
        from .. import enterprise_services as es
        installed = Path(es.THUNDERBIRD_DIR).exists()
        configured = Path(es.THUNDERBIRD_CFG).exists()
        return View(((_("Thunderbird"), state("AVAILABLE" if installed else "UNAVAILABLE")),
                     (_("Contacts and calendars server"), state("CONFIGURED" if configured else "NOT CONFIGURED"))))

    def domain(self, token):
        import importlib.util
        found = lambda name: importlib.util.find_spec(name) is not None
        tools = os.access("/usr/bin/omarchy-enterprise-ad", os.X_OK)
        return View(((_("Active Directory tools"), state("AVAILABLE" if tools else "UNAVAILABLE")),
                     (_("Directory, DNS and Group Policy (Samba Python)"), state("AVAILABLE" if found("samba") else "UNAVAILABLE")),
                     (_("Windows servers over WinRM (DHCP, DNS settings, CA, DFS, shares)"),
                      state("AVAILABLE" if found("winrm") and found("kerberos") else "NOT CONFIGURED"))))

    def access(self, token):
        from .. import login_screen, remote_shell, services_apply
        host = services_apply.Host()
        login = login_screen.status(host)
        shell = remote_shell.status(host)
        enterprise = login["display_manager"] == "greetd" and login["greetd_config"] == "enterprise"
        return View(((_("Enterprise login screen"), state("ACTIVE" if enterprise else "OFF")),
                     (_("Display manager"), login["display_manager"]),
                     (_("SSH for domain accounts"), state("ACTIVE" if shell["domain_ssh"] else "OFF")),
                     (_("SSH with a Kerberos ticket"), state("ACTIVE" if shell["kerberos"] else "OFF"))),
                    advanced={"login_screen": login, "ssh": shell})

    def vmware(self, token):
        from .. import services_apply, vmware_clients
        current = vmware_clients.status(services_apply.Host())
        horizon = (_("Installed") + f" ({current['horizon_version']})" if current["horizon_version"] else _("Installed")) \
            if current["horizon_installed"] else _("Not installed")
        return View(((_("Horizon client"), horizon),
                     (_("Horizon servers"), str(len(current["horizon"]))),
                     (_("vCenter servers"), str(len(current["vsphere"]))),
                     (_("VMware Remote Console"), _("Installed") if current["vmrc_installed"] else _("Not installed"))),
                    advanced={"vmware": current})

    def proxy(self, token):
        from .. import proxy, services_apply
        current = proxy.status(services_apply.Host())
        server = f"{current['host']}:{current['port']}" if current["enabled"] else _("None")
        return View(((_("Proxy for every account"), state("ACTIVE" if current["enabled"] else "OFF")),
                     (_("Proxy server"), server),
                     (_("Kept through sudo (pacman)"), state("ACTIVE" if current["sudo"] else "OFF"))),
                    advanced={"proxy": current})

    def grouppolicy(self, token):
        import time as _time
        from .. import group_policy, services_apply
        current = group_policy.status(services_apply.Host())
        last = current["last"]
        when = _time.strftime("%d/%m/%Y %H:%M", _time.localtime(last["time"])) if last.get("time") else _("Never")
        code = "NOT CONFIGURED" if not last else ("FAILED" if last.get("errors") else "ACTIVE")
        return View(((_("Group Policy"), state(code)),
                     (_("Last refresh"), when),
                     (_("Group Policy Objects"), str(len(last.get("gpos") or []))),
                     (_("Configured areas"), ", ".join(sorted(last.get("settings") or {})) or _("None")),
                     (_("Automatic refresh (every 90 minutes)"), state("ACTIVE" if current["automatic"] else "OFF")),
                     (_("LAPS: local administrator password in Active Directory"),
                      state("WAITING PERMISSION" if (last.get("laps") or {}).get("waiting") else
                            "FAILED" if (last.get("laps") or {}).get("error") else
                            "ACTIVE" if (last.get("laps") or {}).get("enabled") else "NOT CONFIGURED"))),
                    advanced={"grouppolicy": current})

    def firewall(self, token):
        from .. import firewall, services_apply
        current = firewall.status(services_apply.Host())
        if not current["installed"]:
            return View(((_("Firewall (ufw)"), state("UNAVAILABLE")),), advanced={"firewall": current})
        policy = {"drop": _("Blocked without reply"), "reject": _("Refused"), "allow": _("Allowed")}.get(current["default_input"],
                                                                                         current["default_input"])
        return View(((_("Firewall (ufw)"), state("ACTIVE" if current["enabled"] else "OFF")),
                     (_("Other incoming connections"), policy),
                     (_("Rules"), str(len(current["rules"])))),
                    advanced={"firewall": current})

    def save_remote(self, token, document):
        values = remote_desktop.validate(document)
        with self.store.locked():
            if token.is_set():
                return None
            self.store.set_file("rdp-review.json", json.dumps(values, indent=2) + "\n")
        return self.remote(token)

    def security(self, token):
        return View((
            (_("Enterprise Guard"), admin("omarchy-enterprise-guard")),
            (_("Compliance"), admin("omarchy-enterprise-compliance")),
            (_("Audit service"), service(diagnostics.services(units=("auditd.service",)), "auditd")),
            (_("Audit rules and status"), admin("omarchy-enterprise-audit")),
            (_("Certificate management"), admin("omarchy-enterprise-certificates")),
            (_("Public certificate inspection"), command_ready("openssl")),
            (_("Security configuration review"), admin("omarchy-enterprise-updates")),
        ))

    def inventory(self, token):
        data = operations.inventory()
        return View(((_("Architecture"), data["architecture"]), (_("Kernel"), data["kernel"]),
                     (_("Logical CPUs"), str(data["logical_cpus"])),
                     (_("Installed package count"), str(data["installed_package_count"]))))

    def updates(self, token):
        return View((
            (_("Installed Enterprise version"), __version__),
            (_("Update discovery tool"), command_ready("checkupdates")),
            (_("Repository updates"), state("NOT TESTED")),
            (_("Live update readiness"), state("NOT TESTED")),
            (_("Package integrity"), state("NOT TESTED")),
            (_("Snapshot tool"), command_ready("snapper")),
            (_("Snapshot and backup readiness"), state("NOT TESTED")),
            (_("Recovery prerequisites"), state("NOT TESTED")),
            (_("Live legacy migration"), state("BLOCKED")),
        ))

    def discover_updates(self, token):
        executable = "/usr/bin/omarchy-enterprise-updates"
        if not os.access(executable, os.X_OK) or not shutil.which("checkupdates", path="/usr/bin"):
            return state("UNAVAILABLE")
        result = run_process([executable, "check"], token, timeout=195,
                             env={"PATH": "/usr/bin", "LC_ALL": "C"})
        if result.returncode:
            return probe_status(result)
        if "No repository updates available." in result.stdout.splitlines():
            return _("No updates found")
        found = re.search(r"(?m)^Available updates: ([0-9]+)$", result.stdout)
        return _("Available updates: {count}").format(count=found[1]) if found else state("UNKNOWN")

    def package_integrity(self, token):
        return probe_status(diagnostics.probe(["/usr/bin/pacman", "-Qk", "--", "omarchy-enterprise"]))

    def file_status(self, token):
        return self.resources(), state(ad_diagnostics.report()["Kerberos session cache"])

    def bookmark_preview(self, token):
        previous, resources, (_, desired) = pilot_session.bookmark_plan(self.source, read_only=True)
        return (previous, resources), tuple(previous[1]), tuple(desired)

    def apply_bookmarks(self, expected):
        pilot_session.integrate(self.source, expected=expected, confirm=lambda _: True)

    def rollback_bookmarks(self):
        pilot_session.rollback(confirm=lambda _: True)
