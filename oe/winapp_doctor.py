# SPDX-License-Identifier: MIT
"""`omarchy-enterprise winapp doctor`: why Windows apps of the VM do not open.

Looks at what this user can see without root: the VM units (running, suspended, stopped), the RDP port, the FreeRDP
client, the account and whether a password is in the keyring (never its value), an open Windows desktop window, and
the messages of the last connection and of the starter in the VM (RemoteApp not allowed, logon refused, a Windows
session left open). Each check is (level, name, detail): level OK, INFO, WARN or FAIL."""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from . import vm_idle, windows_apps

START_UNIT = "omarchy-enterprise-windows-start.service"
PAUSE_UNIT = "omarchy-enterprise-windows-pause.service"
IDLE_TIMER = "omarchy-enterprise-windows-idle.timer"
IDLE_STATE = vm_idle.STATE
DEFAULTS = {"CONTAINER": "windows", "HOST": "127.0.0.1", "PORT": "3389", "WEB_PORT": "8006", "DOMAIN_LOGIN": "yes",
            "DOMAIN_NETBIOS": "", "SUSPEND_AFTER_MINUTES": "15", "PRESTART": "apps",
            "AUTO_PAUSE": "yes", "AUTO_SHUTDOWN": "no", "SHUTDOWN_AFTER_MINUTES": "60",
            "GPU_PASSTHROUGH": "off", "GPU_PCI": ""}
# FreeRDP messages of the last connection → (level, what it means)
LOG_PATTERNS = (
    (re.compile(r"NOT_IN_ALLOWLIST|RAIL_EXEC_E_NOT_IN_ALLOWLIST"), "FAIL",
     "RemoteApp is not allowed in the VM: run the lines of 'Prepare the VM for Windows apps' as administrator"),
    (re.compile(r"RAIL exec error: execResult=(\w+)"), "FAIL", "Windows refused to start the program ({0})"),
    (re.compile(r"LOGON_FAILURE|ERRCONNECT_AUTHENTICATION_FAILED|STATUS_WRONG_PASSWORD"), "FAIL",
     "Windows refused the account or password: omarchy-enterprise-windows --forget-password, then open an app again"),
    (re.compile(r"ACCOUNT_LOCKED_OUT|STATUS_ACCOUNT_LOCKED"), "FAIL", "the Windows account is locked"),
    (re.compile(r"PASSWORD_MUST_CHANGE|PASSWORD_EXPIRED"), "FAIL", "the Windows password must be changed (sign in to the Windows desktop once)"),
    (re.compile(r"certificate.*(mismatch|changed|verify failed)|CERT_FINGERPRINT", re.I), "FAIL",
     "the VM's certificate is not the expected one (CERT_FINGERPRINT in windows-vm.conf)"),
    (re.compile(r"ERRCONNECT_CONNECT_FAILED|ERRCONNECT_CONNECT_TRANSPORT_FAILED|Connection refused"), "WARN",
     "the last connection could not reach the VM (stopped or still starting at that moment)"),
)
AGENT_PATTERNS = (
    ("previous apps session still open", "WARN",
     "a Windows session was left from an earlier connection; it was logged off (open the app again)"),
    ("bootstrap failed", "FAIL", "the starter in the VM could not load (PowerShell); see agent.log"),
    ("no window restore", "WARN", "the starter could not use the window functions of Windows"),
)


def read_conf(path=None):
    conf = dict(DEFAULTS)
    try:
        lines = Path(path or windows_apps.VM_CONF).read_text(encoding="utf-8").splitlines()
    except OSError:
        return conf
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and re.fullmatch(r"[A-Z0-9_]+", key):
            conf[key] = value.strip().strip('"')
    return conf


def windows_account(conf, user=None, env=None):
    env = env if env is not None else os.environ
    user = user or env.get("USER", "")
    base = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", str(Path.home()))) / ".config")
    try:
        for line in (base / "omarchy-enterprise-windows.conf").read_text().splitlines():
            if line.startswith("WIN_USER="):
                return line[9:].strip()
    except OSError:
        pass
    if conf.get("DOMAIN_LOGIN") == "yes" and "@" in user:
        return f"{conf['DOMAIN_NETBIOS']}\\{user.split('@')[0]}" if conf.get("DOMAIN_NETBIOS") else user
    return ""


def _active(unit, run):
    try:
        return run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _port_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _pid_alive(path):
    try:
        pid = int(Path(path).read_text().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def _tail(path, size=200_000):
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            return stream.read().decode("utf-8", "replace")
    except OSError:
        return ""


def diagnose(*, run=subprocess.run, env=None, conf=None, port_open=_port_open, which=shutil.which, idle_state=IDLE_STATE, sys_root=Path("/sys")):
    env = env if env is not None else os.environ
    conf = conf or read_conf()
    checks = []
    add = lambda level, name, detail: checks.append((level, name, detail))
    tools = windows_apps.tools()
    if not tools["vm"]:
        add("FAIL", "VM", "the Windows VM launcher is not configured (/etc/omarchy-enterprise/windows-vm.conf)")
        return checks
    # Client
    if which("xfreerdp3") and env.get("DISPLAY"):
        add("OK", "client", "xfreerdp3 on XWayland (RemoteApp)")
    elif which("sdl-freerdp3"):
        add("WARN", "client", "no xfreerdp3 or XWayland in this session: apps open in the Windows desktop (sdl-freerdp3)")
    else:
        add("FAIL", "client", "FreeRDP is not installed (sudo pacman -S freerdp)")
    # Two or more monitors: the launcher reads XWayland's monitors with xrandr to give Windows all of them
    try:
        monitors = json.loads(run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, timeout=5).stdout or "[]")
    except (OSError, ValueError, subprocess.SubprocessError):
        monitors = []
    if len([m for m in monitors if not str(m.get("name", "")).startswith("hypr-rdp")]) > 1 and not which("xrandr"):
        add("WARN", "monitors", "several monitors but no xrandr: apps on the other monitors show empty (sudo pacman -S xorg-xrandr)")
    # VM state
    state, paused = _active(START_UNIT, run), _active(PAUSE_UNIT, run) == "active"
    if state == "active" and paused:
        add("OK", "VM", "suspended: it resumes in under a second when an app opens")
    elif state == "active":
        if port_open(conf["HOST"], conf["PORT"]):
            add("OK", "VM", f"running, RDP answers on {conf['HOST']}:{conf['PORT']}")
        else:
            add("WARN", "VM", f"running but {conf['HOST']}:{conf['PORT']} does not answer yet (Windows still starting?)")
    elif state == "failed":
        add("FAIL", "VM", f"the VM failed to start: journalctl -u {START_UNIT}")
    else:
        add("INFO", "VM", "stopped: it starts with the first app (a minute or two)")
        if port_open(conf["HOST"], conf["PORT"]):
            add("FAIL", "port", f"{conf['HOST']}:{conf['PORT']} is used by another service: the VM cannot start")
    minutes = conf.get("SUSPEND_AFTER_MINUTES", "15")
    timer = _active(IDLE_TIMER, run)
    idle = vm_idle.settings(conf)
    if not re.fullmatch(r"\d+", minutes):
        add("WARN", "suspend", f"invalid SUSPEND_AFTER_MINUTES={minutes!r} in windows-vm.conf (expected a non-negative integer)")
    elif not idle["pause"]:
        add("INFO", "suspend", "automatic suspension is off (" + ("SUSPEND_AFTER_MINUTES=0" if minutes == "0" else "AUTO_PAUSE=no") + ")")
    else:
        if not which("ss"):
            add("WARN", "suspend", "ss (iproute2) is not installed: automatic suspension cannot check active connections")
        else:
            add("OK" if timer == "active" else "WARN", "suspend",
                f"after {minutes} minutes without connections" + ("" if timer == "active" else f" — but {IDLE_TIMER} is not active"))
    if idle["shutdown"]:
        add("OK" if timer == "active" else "WARN", "shutdown",
            f"Windows is shut down after {idle['shutdown_minutes']} minutes without connections (never while busy)"
            + ("" if timer == "active" else f" — but {IDLE_TIMER} is not active"))
    else:
        add("INFO", "shutdown", "automatic shutdown is off (AUTO_SHUTDOWN=no)")
    if state == "active" and idle_state is not None and (idle["pause"] or idle["shutdown"]):
        elapsed = vm_idle.idle_minutes(idle_state)
        if elapsed is not None:
            plans = []
            if idle["pause"] and not paused:
                plans.append(f"suspends at {minutes} min")
            if idle["shutdown"]:
                plans.append(f"shuts down at {idle['shutdown_minutes']} min")
            add("INFO", "idle", f"no active connections for {elapsed} min" + (f" ({', '.join(plans)})" if plans else ""))
    add("INFO", "prestart", {"no": "off", "all": "at login for every user"}.get(conf.get("PRESTART"), "at login for users with Windows apps"))
    # Read-only GPU capability check (INFO only, never WARN/FAIL for lacking a GPU)
    from . import windows_gpu
    gpu_info = windows_gpu.detect(sys_root)
    gpu_mode = conf.get("GPU_PASSTHROUGH", "off") or "off"
    gpu_pci = conf.get("GPU_PCI", "")
    gpu_cfg = f"configured={gpu_mode}" + (f" ({gpu_pci})" if gpu_pci and gpu_mode != "off" else "")
    add("INFO", "GPU", f"{gpu_cfg}; {windows_gpu.summary_line(gpu_info)}")
    if gpu_mode != "off" and minutes != "0":
        add("INFO", "GPU", "note: VM suspension (docker pause) may be incompatible with VFIO GPU passthrough")
    # Account and password (never shown)
    account = windows_account(conf, env=env)
    if not account:
        add("INFO", "account", "the Windows account is asked when the first app opens")
    else:
        try:
            found = run(["secret-tool", "lookup", "service", "omarchy-enterprise-windows", "container", conf["CONTAINER"],
                         "account", account], capture_output=True, text=True, timeout=10)
            has = found.returncode == 0 and bool(found.stdout)
        except (OSError, subprocess.SubprocessError):
            has = False
        add("OK" if has else "INFO", "account",
            f"{account}: " + ("password in the keyring" if has else "the password is asked when the first app opens"))
    # Open Windows desktop window, apps connection
    run_dir = Path(env.get("XDG_RUNTIME_DIR") or "/nonexistent") / "omarchy-enterprise-winapps"
    if _pid_alive(run_dir / "desktop.pid"):
        add("FAIL", "desktop", "the Windows desktop window is open: close it, apps cannot share the Windows session with it")
    if _pid_alive(run_dir / "connection.pid"):
        add("OK", "connection", "the Windows apps connection is open")
    log = _tail(run_dir / "connection.log")
    problems = []
    for pattern, level, text in LOG_PATTERNS:
        match = pattern.search(log)
        if match:
            problems.append((level, text.format(*match.groups())))
            if level == "FAIL":
                break
    for level, text in problems[:1]:
        add(level, "last connection", text)
    if log and not problems:
        add("OK", "last connection", "no error in FreeRDP's messages")
    agent = _tail(run_dir / "queue" / "agent.log", 50_000)
    for needle, level, text in AGENT_PATTERNS:
        if needle in agent:
            add(level, "starter in the VM", text)
    failed = sorted(set(re.findall(r"^\S+ fail (\S.*?\.exe)", agent, re.M | re.I)))
    if failed:
        add("WARN", "programs", "Windows could not start: " + ", ".join(failed[:5]))
    # Apps of the menu no longer in the VM (from the last list the VM gave)
    from . import winapp_watch
    updated, found = winapp_watch.load_found()
    if updated:
        present = {a["program"].lower() for a in found}
        missing = [a["name"] for a in windows_apps.load()
                   if a.get("kind") == "vm" and a["program"].lower() not in present
                   and a["program"].lower() not in {p.lower() for _n, p in windows_apps.VM_PRESETS}]
        if missing:
            add("WARN", "apps", "not in the VM's Start menu any more: " + ", ".join(missing[:5]))
    return checks


def report(checks):
    return "\n".join(f"{level:<5} {name}: {detail}" for level, name, detail in checks)

def idle_elapsed_minutes(idle_state=IDLE_STATE):
    """Return elapsed idle minutes from the idle state file, or None if not idle."""
    if idle_state is None:
        return None
    return vm_idle.idle_minutes(idle_state)


def set_suspend_minutes(minutes, *, conf_path=None, run=subprocess.run):
    """Update SUSPEND_AFTER_MINUTES in windows-vm.conf (0 = off, 1..1440 = minutes) and enable the idle timer."""
    try:
        value = int(minutes)
    except (TypeError, ValueError) as exc:
        raise ValueError("SUSPEND_AFTER_MINUTES must be a non-negative integer") from exc
    if not 0 <= value <= 1440:
        raise ValueError("SUSPEND_AFTER_MINUTES must be between 0 and 1440")
    target = Path(conf_path or windows_apps.VM_CONF)
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    out, seen = [], False
    for line in lines:
        key, sep, _val = line.partition("=")
        if sep and key == "SUSPEND_AFTER_MINUTES":
            out.append(f"SUSPEND_AFTER_MINUTES={value}")
            seen = True
        else:
            out.append(line)
    if not seen:
        out.append(f"SUSPEND_AFTER_MINUTES={value}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(target)
    if value > 0:
        res = run(["systemctl", "enable", "--now", IDLE_TIMER], capture_output=True, text=True, timeout=15)
        if res.returncode != 0:
            raise RuntimeError(f"Saved SUSPEND_AFTER_MINUTES={value}, but could not enable {IDLE_TIMER}: "
                               f"{(res.stderr or res.stdout).strip()}")
    return value
