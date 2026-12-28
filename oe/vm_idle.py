# SPDX-License-Identifier: MIT
"""Windows VM on demand: suspend it, and optionally shut it down, when nobody uses it.

`omarchy-enterprise vm idle check` runs every minute as root (omarchy-enterprise-windows-idle.timer). While the VM runs
and no RemoteApp, Windows desktop or web viewer connection is open from this PC, an idle timer runs:

- after SUSPEND_AFTER_MINUTES (default 15, AUTO_PAUSE=yes) the VM is suspended (docker pause: memory and open programs
  are kept, it resumes in under a second when the next app opens);
- after SHUTDOWN_AFTER_MINUTES (default 60, AUTO_SHUTDOWN=no: off unless turned on) Windows is shut down cleanly
  (docker stop: the container asks Windows for an ACPI shutdown, it is not killed), never while a connection is open
  and never while Windows looks busy (its processor load, for example while installing updates: then it is left
  running, neither suspended nor shut down, and asked again 30 minutes later).

Safeguards: one check at a time (a lock), nothing in the first minutes after the VM started or was resumed (no
start/suspend loops), a shutdown that Windows refuses because it is busy is postponed. Every action is logged to the
journal and shown on the desktops of the signed-in users, in their language.

The launcher (omarchy-enterprise-windows) starts or resumes the VM when an app, "Open with Windows" or the Windows
desktop is opened, and waits with `vm wait-rdp` until Windows answers RDP (not only until the port is open: Docker
opens it before Windows is ready)."""
from __future__ import annotations

import fcntl
import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import windows_apps

START_UNIT = "omarchy-enterprise-windows-start.service"
PAUSE_UNIT = "omarchy-enterprise-windows-pause.service"
STOP_UNIT = "omarchy-enterprise-windows-stop.service"
IDLE_TIMER = "omarchy-enterprise-windows-idle.timer"
RUN_DIR = Path("/run/omarchy-enterprise")
STATE = RUN_DIR / "windows-vm-idle.json"
LOCK = RUN_DIR / "windows-vm-idle.lock"
LEGACY_STATE = RUN_DIR / "windows-vm-idle-since"

DEFAULTS = {"CONTAINER": "windows", "HOST": "127.0.0.1", "PORT": "3389", "WEB_PORT": "8006",
            "AUTO_PAUSE": "yes", "SUSPEND_AFTER_MINUTES": "15",
            "AUTO_SHUTDOWN": "no", "SHUTDOWN_AFTER_MINUTES": "60", "BUSY_CPU_PERCENT": "25"}
PAUSE_RANGE = (1, 1440)          # minutes
SHUTDOWN_RANGE = (5, 10080)      # minutes (a week)
GRACE_SECONDS = 300              # no action in the first 5 minutes after a start or a resume
POSTPONE_SECONDS = 1800          # a busy Windows is asked again 30 minutes later
SETTLE_SECONDS = 60              # after resuming for a shutdown, let Windows catch up before measuring its load
SAMPLES = 3                      # CPU samples (one every 10 s) to decide whether Windows is busy

NOTICES = ("starting", "resuming", "paused", "shutdown", "postponed", "slow")


# ---------------------------------------------------------------- configuration

def read_conf(path=None) -> dict:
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


def _int(value, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def settings(conf: dict) -> dict:
    """The effective idle settings. SUSPEND_AFTER_MINUTES=0 (the 1.2 way to turn suspension off) still means off."""
    pause_minutes = _int(conf.get("SUSPEND_AFTER_MINUTES"), 15)
    shutdown_minutes = _int(conf.get("SHUTDOWN_AFTER_MINUTES"), 60)
    pause = conf.get("AUTO_PAUSE", "yes").lower() not in ("no", "off", "0", "false") and pause_minutes > 0
    shutdown = conf.get("AUTO_SHUTDOWN", "no").lower() in ("yes", "on", "1", "true") and shutdown_minutes > 0
    return {
        "pause": pause,
        "pause_minutes": pause_minutes if pause_minutes > 0 else 15,
        "shutdown": shutdown,
        "shutdown_minutes": shutdown_minutes if shutdown_minutes > 0 else 60,
        "busy_cpu": max(1, min(100, _int(conf.get("BUSY_CPU_PERCENT"), 25))),
        "host": conf.get("HOST", "127.0.0.1"),
        "ports": [p for p in (_int(conf.get("PORT"), 3389), _int(conf.get("WEB_PORT"), 8006)) if p > 0],
        "container": conf.get("CONTAINER", "windows"),
    }


def update_conf(updates: dict, *, conf_path=None) -> None:
    """Change KEY=value lines of windows-vm.conf in place (atomic), keeping every other line and comment."""
    target = Path(conf_path or windows_apps.VM_CONF)
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    seen, out = set(), []
    for line in lines:
        key, sep, _value = line.partition("=")
        if sep and key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    out += [f"{key}={value}" for key, value in updates.items() if key not in seen]
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(target)


def _minutes(value, valid: tuple[int, int], what: str) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what}: expected a number of minutes") from exc
    if not valid[0] <= minutes <= valid[1]:
        raise ValueError(f"{what}: between {valid[0]} and {valid[1]} minutes")
    return minutes


GPU_VM_STATE = Path("/var/lib/omarchy-enterprise/gpu-vm.json")   # oe.gpu_vm.STATE: the GPU is in the VM


def gpu_in_vm(path=None) -> bool:
    """docker pause does not work with a GPU passed through to the VM: then the VM is never suspended."""
    return Path(path or GPU_VM_STATE).exists()


def configure(*, pause=None, pause_minutes=None, shutdown=None, shutdown_minutes=None,
              conf_path=None, run=subprocess.run, gpu_state=None) -> dict:
    """Change the idle settings (root). The timer is enabled while one of the two actions is on."""
    if pause and gpu_in_vm(gpu_state):
        raise ValueError("the GPU is in the Windows VM, which cannot be suspended: automatic suspension stays off "
                         "(it comes back when the GPU is given back to Omarchy)")
    updates = {}
    if pause_minutes is not None:
        updates["SUSPEND_AFTER_MINUTES"] = str(_minutes(pause_minutes, PAUSE_RANGE, "suspend timeout"))
    if shutdown_minutes is not None:
        updates["SHUTDOWN_AFTER_MINUTES"] = str(_minutes(shutdown_minutes, SHUTDOWN_RANGE, "shutdown timeout"))
    current = read_conf(conf_path)
    if pause is not None:
        updates["AUTO_PAUSE"] = "yes" if pause else "no"
        if pause and _int(current.get("SUSPEND_AFTER_MINUTES"), 0) <= 0 and "SUSPEND_AFTER_MINUTES" not in updates:
            updates["SUSPEND_AFTER_MINUTES"] = "15"   # was turned off the 1.2 way (0)
    if shutdown is not None:
        updates["AUTO_SHUTDOWN"] = "yes" if shutdown else "no"
    if not updates:
        return settings(current)
    update_conf(updates, conf_path=conf_path)
    effective = settings(read_conf(conf_path))
    if effective["pause"] or effective["shutdown"]:
        done = run(["systemctl", "enable", "--now", IDLE_TIMER], capture_output=True, text=True, timeout=30)
        if done.returncode != 0:
            raise RuntimeError(f"settings saved, but {IDLE_TIMER} could not be enabled: "
                               f"{(done.stderr or done.stdout).strip()[:200]}")
    return effective


# ---------------------------------------------------------------- the machine

class System:
    """What the check needs from the host; tests replace it with a fake."""

    def __init__(self, run=subprocess.run):
        self.run = run

    def active(self, unit: str) -> bool:
        try:
            return self.run(["systemctl", "is-active", "--quiet", unit], timeout=15).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def start(self, unit: str) -> bool:
        try:
            return self.run(["systemctl", "start", unit], capture_output=True, text=True, timeout=None).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def stop(self, unit: str) -> bool:
        try:
            return self.run(["systemctl", "stop", unit], capture_output=True, text=True, timeout=60).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def connections(self, host: str, ports) -> int | None:
        """Established TCP connections from this PC to the VM (RDP, web viewer); None when it cannot be told."""
        ss = shutil.which("ss")
        if not ss:
            return None
        total = 0
        for port in ports:
            try:
                done = self.run([ss, "-Htn", "state", "established", f"( dst {host} and dport = :{port} )"],
                                capture_output=True, text=True, timeout=15)
            except (OSError, subprocess.SubprocessError):
                return None
            if done.returncode != 0:
                return None
            total += sum(1 for line in done.stdout.splitlines() if line.strip())
        return total

    def seconds_since(self, unit: str, prop: str) -> float | None:
        """Seconds since a monotonic timestamp of a unit (ActiveEnterTimestampMonotonic…), None if unknown."""
        try:
            value = self.run(["systemctl", "show", "-P", prop, unit], capture_output=True, text=True,
                             timeout=15).stdout.strip()
            stamp = int(value)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None
        if stamp <= 0:
            return None
        return max(0.0, time.monotonic() - stamp / 1_000_000)

    def cpu_percent(self, container: str) -> float | None:
        try:
            done = self.run(["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", container],
                            capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        match = re.match(r"\s*([0-9.]+)%", done.stdout or "")
        return float(match.group(1)) if done.returncode == 0 and match else None

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def vm_state(system: System) -> str:
    """running, paused, stopped or failed."""
    if system.active(START_UNIT):
        return "paused" if system.active(PAUSE_UNIT) else "running"
    try:
        failed = system.run(["systemctl", "is-failed", "--quiet", START_UNIT], timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        failed = False
    return "failed" if failed else "stopped"


# ---------------------------------------------------------------- state between checks

def load_state(path=STATE) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    if text.isdigit():  # the 1.2 state file: only the start of the idle time
        return {"idle_since": int(text)}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def save_state(data: dict, path=STATE) -> None:
    path = Path(path)
    if not data:
        for stale in (path, path.with_name(path.name + ".tmp")):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(path)


def idle_minutes(path=STATE, *, now=None) -> int | None:
    since = load_state(path).get("idle_since")
    if not isinstance(since, (int, float)):
        return None
    return max(0, int(((now or time.time()) - since) // 60))


# ---------------------------------------------------------------- the check

def check(*, conf=None, system=None, now=None, state_path=STATE, log=None, notify=None, gpu_state=None) -> str:
    """One run of the idle check. Returns what it did: stopped, in-use, idle, grace, paused, still-paused,
    shutdown, postponed, unknown (connections could not be counted: nothing done) or failed."""
    conf = conf if conf is not None else read_conf()
    system = system or System()
    now = time.time() if now is None else now
    log = log or (lambda text: print(text, flush=True))
    notify = notify or (lambda kind: notify_users(kind))
    cfg = settings(conf)
    if cfg["pause"] and gpu_in_vm(gpu_state):
        cfg["pause"] = False   # a VM with a passed-through GPU is never suspended (AUTO_PAUSE edited by hand)
    state = load_state(state_path)

    vm = vm_state(system)
    if vm in ("stopped", "failed"):
        save_state({}, state_path)
        return "stopped"
    if not (cfg["pause"] or cfg["shutdown"]):
        save_state({}, state_path)
        return "in-use" if vm == "running" else "still-paused"

    if vm == "paused":
        if not state.get("paused"):
            # Suspended by hand (or from an older version): the idle time counts from now.
            state = {"idle_since": now, "paused": True}
        state.setdefault("idle_since", now)
        save_state(state, state_path)
        if cfg["shutdown"] and _due(state, cfg["shutdown_minutes"], now) and not _postponed(state, now):
            return _shutdown(cfg, system, state, now, state_path, log, notify, paused=True)
        return "still-paused"

    # Running. Resumed since the last check (an app opened): the timer starts again, after a grace period.
    if state.get("paused"):
        log("the Windows VM was resumed: idle timer reset")
        state = {"resumed_at": now}
        save_state(state, state_path)
        return "grace"

    connections = system.connections(cfg["host"], cfg["ports"])
    if connections is None:
        log("cannot count the connections to the Windows VM (ss): nothing done")
        return "unknown"
    if connections > 0:
        if "idle_since" in state:
            log(f"connection to the Windows VM ({connections}): idle timer reset")
        keep = {k: v for k, v in state.items() if k == "resumed_at"}
        save_state(keep, state_path)
        return "in-use"
    if not isinstance(state.get("idle_since"), (int, float)):
        state["idle_since"] = now
        save_state(state, state_path)
        log("no connection to the Windows VM: idle timer started" + _plan(cfg))
        return "idle"

    # Never right after a start or a resume: Windows may still be booting, or an app may be just opening.
    started = system.seconds_since(START_UNIT, "ActiveEnterTimestampMonotonic")
    if started is None or started < GRACE_SECONDS:
        return "grace"
    resumed = state.get("resumed_at")
    if isinstance(resumed, (int, float)) and now - resumed < GRACE_SECONDS:
        return "grace"

    if cfg["shutdown"] and _due(state, cfg["shutdown_minutes"], now) and not _postponed(state, now):
        return _shutdown(cfg, system, state, now, state_path, log, notify, paused=False)
    if cfg["pause"] and _due(state, cfg["pause_minutes"], now) and not _postponed(state, now):
        minutes = int((now - state["idle_since"]) // 60)
        log(f"no connection to the Windows VM for {minutes} min: suspending it")
        if not system.start(PAUSE_UNIT):
            log("could not suspend the Windows VM")
            return "failed"
        state["paused"] = True
        save_state(state, state_path)
        notify("paused")
        return "paused"
    return "idle"


def _due(state: dict, minutes: int, now: float) -> bool:
    since = state.get("idle_since")
    return isinstance(since, (int, float)) and now - since >= minutes * 60


def _postponed(state: dict, now: float) -> bool:
    until = state.get("shutdown_postponed_until")
    return isinstance(until, (int, float)) and now < until


def _plan(cfg: dict) -> str:
    parts = []
    if cfg["pause"]:
        parts.append(f"suspend after {cfg['pause_minutes']} min")
    if cfg["shutdown"]:
        parts.append(f"shut down after {cfg['shutdown_minutes']} min")
    return f" ({', '.join(parts)})" if parts else ""


def _shutdown(cfg, system, state, now, state_path, log, notify, *, paused: bool) -> str:
    if paused:
        # A frozen Windows can be neither measured nor shut down: resume it first, let it catch up.
        log("Windows VM idle long enough to be shut down: resuming it to check that it is not busy")
        if not system.stop(PAUSE_UNIT):
            log("could not resume the Windows VM to shut it down")
            return "failed"
        system.sleep(SETTLE_SECONDS)
    # Last check right before: nobody may have connected in the meantime.
    connections = system.connections(cfg["host"], cfg["ports"])
    if connections != 0:
        log("a connection to the Windows VM was opened: shutdown cancelled" if connections
            else "cannot count the connections to the Windows VM: shutdown cancelled")
        save_state({"resumed_at": now} if paused else {k: v for k, v in state.items() if k == "resumed_at"}, state_path)
        return "in-use"
    busy = _busy(cfg, system)
    if busy is not None:
        log(f"Windows is busy (CPU {busy:.0f}%, perhaps installing updates): shutdown postponed by "
            f"{POSTPONE_SECONDS // 60} min")
        # Left running, so that Windows can finish its work: a suspended Windows would not install anything.
        # Neither suspended nor shut down until the postponement ends.
        state["shutdown_postponed_until"] = now + POSTPONE_SECONDS
        state.pop("paused", None)
        save_state(state, state_path)
        notify("postponed")
        return "postponed"
    minutes = int((now - state["idle_since"]) // 60)
    log(f"no connection to the Windows VM for {minutes} min: shutting Windows down")
    if not system.start(STOP_UNIT):
        log("the Windows VM did not shut down cleanly (see: journalctl -u " + STOP_UNIT + ")")
        save_state({}, state_path)
        return "failed"
    save_state({}, state_path)
    notify("shutdown")
    return "shutdown"


def _busy(cfg, system) -> float | None:
    """Average CPU of the VM when Windows looks busy (for example installing updates), otherwise None. When the load
    cannot be measured the VM counts as busy: an unknown state never leads to a shutdown."""
    samples = []
    for index in range(SAMPLES):
        if index:
            system.sleep(10)
        value = system.cpu_percent(cfg["container"])
        if value is None:
            return 100.0
        samples.append(value)
    average = sum(samples) / len(samples)
    return average if average >= cfg["busy_cpu"] else None


def run_check(*, lock_path=LOCK, **kwargs) -> int:
    """The timer's entry point: one check at a time."""
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another Windows VM idle check is running: skipped", flush=True)
            return 0
        try:
            LEGACY_STATE.unlink()  # 1.2 state file, replaced by windows-vm-idle.json
        except OSError:
            pass
        result = check(**kwargs)
    return 1 if result in ("failed", "unknown") else 0


# ---------------------------------------------------------------- notifications

def notice_text(kind: str) -> tuple[str, str]:
    from .control_center.localization import _
    texts = {
        "starting": _("Starting Windows… The app opens as soon as Windows is ready."),
        "resuming": _("Resuming Windows…"),
        "slow": _("Windows is taking longer than usual to start. The app opens as soon as it is ready."),
        "paused": _("Windows was suspended because no Windows app was open. It resumes by itself with the next app."),
        "shutdown": _("Windows was shut down because no Windows app was used for a long time. It starts again with the "
                      "next app."),
        "postponed": _("Windows looks busy (perhaps installing updates): it was not shut down. Trying again later."),
    }
    if kind not in texts:
        raise ValueError(f"unknown notice {kind!r}")
    return _("Windows"), texts[kind]


def send_notice(kind: str, *, run=subprocess.run) -> bool:
    """Runs as the user (from the launcher, or from root through notify_users), so the text is in that user's
    language."""
    title, text = notice_text(kind)
    notifier = shutil.which("notify-send")
    if not notifier:
        print(f"{title}: {text}", file=sys.stderr)
        return False
    try:
        return run([notifier, "-a", title, "-i", "windows", title, text],
                   capture_output=True, text=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def notify_users(kind: str, *, run_root=Path("/run/user"), run=subprocess.run) -> list[int]:
    """From root: show a notice on the desktop of every signed-in user."""
    runuser = shutil.which("runuser")
    told: list[int] = []
    if not runuser:
        return told
    for bus in sorted(Path(run_root).glob("*/bus")):
        uid = bus.parent.name
        if not uid.isdigit() or int(uid) < 1000:
            continue
        try:
            account = pwd.getpwuid(int(uid))
            done = run([runuser, "-u", account.pw_name, "--", "env", f"HOME={account.pw_dir}",
                        f"XDG_RUNTIME_DIR={bus.parent}", f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus}",
                        "/usr/bin/omarchy-enterprise", "vm", "notice", kind],
                       capture_output=True, text=True, timeout=15)
        except (KeyError, OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0:
            told.append(int(uid))
    return told


# ---------------------------------------------------------------- RDP ready

# TPKT + X.224 Connection Request with an RDP negotiation request (TLS | CredSSP).
_X224_REQUEST = bytes.fromhex("030000130ee000000000000100080003000000")


def rdp_ready(host: str, port: int, *, timeout: float = 3.0, connect=socket.create_connection) -> bool:
    """True when Windows itself answers RDP. Docker opens the published port as soon as the container runs, long
    before Windows has booted: a TCP connection alone proves nothing, the X.224 Connection Confirm does."""
    try:
        with connect((host, int(port)), timeout=timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(_X224_REQUEST)
            reply = b""
            while len(reply) < 6:
                chunk = conn.recv(64)
                if not chunk:
                    break
                reply += chunk
    except (OSError, ValueError):
        return False
    return len(reply) >= 6 and reply[0] == 3 and reply[1] == 0 and reply[5] & 0xF0 == 0xD0


def wait_rdp(host: str, port: int, *, timeout: float = 240, slow_after: float = 60, interval: float = 2,
             ready=rdp_ready, sleep=time.sleep, clock=time.monotonic, on_slow=None, alive=None) -> bool:
    """Wait until Windows answers RDP. Once, after slow_after seconds, on_slow() tells the user it takes longer.
    alive() (optional) stops the wait early when the VM is no longer running."""
    start = clock()
    warned = False
    while True:
        if ready(host, port):
            return True
        elapsed = clock() - start
        if elapsed >= timeout:
            return False
        if alive is not None and not alive():
            return False
        if not warned and elapsed >= slow_after and on_slow is not None:
            warned = True
            on_slow()
        sleep(interval)


# ---------------------------------------------------------------- status

def status(*, conf=None, system=None, state_path=STATE, now=None) -> dict:
    conf = conf if conf is not None else read_conf()
    system = system or System()
    cfg = settings(conf)
    vm = vm_state(system)
    state = load_state(state_path)
    result = {
        "state": vm,
        "auto_pause": cfg["pause"],
        "suspend_after_minutes": cfg["pause_minutes"],
        "auto_shutdown": cfg["shutdown"],
        "shutdown_after_minutes": cfg["shutdown_minutes"],
        "idle_timer": "active" if system.active(IDLE_TIMER) else "inactive",
        "idle_minutes": None,
    }
    if vm in ("running", "paused"):
        result["idle_minutes"] = idle_minutes(state_path, now=now)
        postponed = state.get("shutdown_postponed_until")
        if isinstance(postponed, (int, float)) and postponed > (now or time.time()):
            result["shutdown_postponed_minutes"] = int((postponed - (now or time.time())) // 60) + 1
    return result


def status_lines(info: dict) -> list[str]:
    lines = [f"state={info['state']}",
             f"auto_pause={'on' if info['auto_pause'] else 'off'} ({info['suspend_after_minutes']} min)",
             f"auto_shutdown={'on' if info['auto_shutdown'] else 'off'} ({info['shutdown_after_minutes']} min)",
             f"idle_timer={info['idle_timer']}"]
    if info.get("idle_minutes") is not None:
        lines.append(f"idle_minutes={info['idle_minutes']}")
    if info.get("shutdown_postponed_minutes"):
        lines.append(f"shutdown_postponed_minutes={info['shutdown_postponed_minutes']}")
    if info["auto_shutdown"] and info["auto_pause"] and info["shutdown_after_minutes"] <= info["suspend_after_minutes"]:
        lines.append("note: the shutdown timeout is not longer than the suspend timeout: the VM is shut down without "
                     "being suspended first")
    return lines
