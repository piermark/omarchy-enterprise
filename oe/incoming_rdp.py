# SPDX-License-Identifier: MIT
"""The option "Incoming Remote Desktop (RDP)": on when the package omarchy-enterprise-rdp is installed.

Turning it on installs the package (from a file of the release, or from a configured repository); when it is
already on nothing is touched. Turning it off removes the package: connections to this computer stop working and
hyprland, aquamarine and hyprutils no longer hold the updates back (oe.update_policy). The settings in /etc/oe-rdp
stay, for when it is turned on again. The Windows VM and its apps do not use this package.
"""

from pathlib import Path
import re
import shutil
import tempfile

from . import enterprise_services as es
from . import update_policy

PACKAGE = update_policy.RDP_PACKAGE
SERVICE = "oe-rdp"
USER_UNITS = ("oe-rdp-agent.service", "oe-rdp-lock-guard.service")
ENVIRONMENT = "/etc/oe-rdp/oe-rdp.env"
SETUP_HINT = ('first setup still to do: "Configure this PC" in the Control Center, or '
              'sudo oe-rdp-setup --allowed-group "domain users@example.com" --sssd-gpo')


def installed(host):
    return update_policy.rdp_installed(host.root)


def status(host):
    return {"enabled": installed(host), "package": PACKAGE,
            "configured": all(host.path(path).is_file() for path in (es.RDP_CONFIG, ENVIRONMENT))}


def in_repository(host):
    """True when a configured pacman repository offers the package."""
    return host.run("pacman", "-Si", PACKAGE).returncode == 0


def _failed(result):
    return (result.stderr or result.stdout).strip()[-400:]


def _install(host, package):
    # No timeout: killing pacman leaves the database locked, or the package half installed.
    if not package:
        return host.run("pacman", "-S", "--needed", "--noconfirm", PACKAGE, timeout=None)
    source = Path(package)
    if not source.is_file():
        raise RuntimeError(f"{source}: file not found")
    # A copy that only root can write: what is checked is what is installed.
    with tempfile.TemporaryDirectory(prefix="oe-rdp-package-") as directory:
        copy = Path(directory) / "package.pkg.tar.zst"
        shutil.copyfile(source, copy)
        signature = Path(f"{source}.sig")
        if signature.is_file():
            shutil.copyfile(signature, f"{copy}.sig")
        query = host.run("pacman", "-Qp", "--", str(copy))
        if query.returncode != 0 or not re.fullmatch(re.escape(PACKAGE) + r" \S+", query.stdout.strip()):
            raise RuntimeError(f"{source.name} is not the package {PACKAGE}")
        return host.run("pacman", "-U", "--noconfirm", "--", str(copy), timeout=None)


def enable(host, package=None):
    if installed(host):
        return ["Incoming Remote Desktop (RDP): already on, settings unchanged"]
    if not package and not in_repository(host):
        raise RuntimeError(f"{PACKAGE} is not in the configured repositories: choose its package file")
    result = _install(host, package)
    if result.returncode != 0:
        raise RuntimeError(f"pacman could not install {PACKAGE}: {_failed(result)}")
    lines = [f"installed {PACKAGE}"]
    if not status(host)["configured"]:
        return lines + [SETUP_HINT]
    # Turned on again: the settings are those of before.
    lines.append("existing settings in /etc/oe-rdp kept")
    for step in (("systemctl", "--global", "enable", USER_UNITS[0]), ("systemctl", "enable", "--now", SERVICE)):
        result = host.run(*step)
        if result.returncode != 0:
            raise RuntimeError(f"{PACKAGE} is installed, but {' '.join(step)} failed: {_failed(result)}")
        lines.append(" ".join(step))
    return lines + ["the session agent starts at the next sign-in"]


def _session_open(host):
    def run(cmd, **options):
        return host.run(*cmd, timeout=options.get("timeout", 30))
    try:
        return update_policy.rdp_session_open(run=run)
    except OSError as error:
        raise RuntimeError(f"cannot tell whether a Remote Desktop session is open: {error}") from error


def _user_units(host, action):
    for bus in sorted(host.path("/run/user").glob("*/bus")):
        uid = bus.parent.name
        user = host.run("id", "-nu", "--", uid).stdout.strip() if uid.isdigit() and int(uid) >= 1000 else ""
        if user:
            host.run("runuser", "-u", user, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{uid}",
                     f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus",
                     "systemctl", "--user", action, *USER_UNITS)


def disable(host):
    if not installed(host):
        return ["Incoming Remote Desktop (RDP): already off"]
    # Its programs give the screen and keyboard back at the end of a session: they cannot go away during one.
    if _session_open(host):
        raise RuntimeError("a Remote Desktop session is open, or disconnected with its programs still running: close it "
                           "first (Remote Desktop page, or sudo oe-rdp-sessions list), and turn this off at the "
                           "computer. Nothing was changed.")
    boot = host.run("systemctl", "is-enabled", SERVICE).stdout.strip() == "enabled"
    active = host.run("systemctl", "is-active", SERVICE).stdout.strip() == "active"
    agent = host.run("systemctl", "--global", "is-enabled", USER_UNITS[0]).stdout.strip() == "enabled"

    def put_back():
        if agent:
            host.run("systemctl", "--global", "enable", USER_UNITS[0])
        if boot:
            host.run("systemctl", "enable", SERVICE)
        if active:
            host.run("systemctl", "start", SERVICE)
        if agent:
            _user_units(host, "start")

    result = host.run("systemctl", "disable", "--now", SERVICE)
    if result.returncode == 0:
        host.run("systemctl", "--global", "disable", USER_UNITS[0])
        _user_units(host, "stop")
        result = host.run("pacman", "-R", "--noconfirm", PACKAGE, timeout=None)
    if result.returncode != 0:
        put_back()
        raise RuntimeError(f"Remote Desktop stays on: {PACKAGE} could not be removed: {_failed(result)}")
    return [f"removed {PACKAGE}", "Remote Desktop connections to this computer no longer work",
            "the Windows VM and its apps are unchanged",
            "hyprland, aquamarine and hyprutils no longer hold the updates back",
            "kept for when it is turned on again: /etc/oe-rdp, firewall rules"]
