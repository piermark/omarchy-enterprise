# SPDX-License-Identifier: MIT
"""Opt-in workstation update policy: schedule window, notify-only vs apply, pre-update snapshot.

Off by default. Never auto-reboots and never upgrades only part of the system: either
the whole update is installed (after a snapper snapshot), the kernel included, or, when
one of CRITICAL_PACKAGES is waiting (samba, sssd, krb5, Omarchy itself and, only when
omarchy-enterprise-rdp is installed, the libraries its engine is tied to), nothing is
installed and the users are told, unless an administrator explicitly allowed it. After a kernel update the users are asked to
restart. Nothing is installed while a Remote Desktop session is open, the computer does not
shut down while pacman installs, and a failure is told to the users with the snapshot to go
back to. When nothing is installed the package databases are put back as they were:
`pacman -S name` with newer databases would be a partial upgrade.
"""

from datetime import datetime
import fcntl
import json
import logging
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import time

LOGGER = logging.getLogger(__name__)

CONFIG = "/etc/omarchy-enterprise/update-policy.json"
STATE = "/var/lib/omarchy-enterprise/update-policy-state.json"
NOTICES = "/var/lib/omarchy-enterprise/update-policy-notices.json"
LOCK = "/run/omarchy-enterprise-updates.lock"
PACMAN = "/var/lib/pacman"
SYNC_COPY = "/var/lib/omarchy-enterprise/pacman-sync-before-update"
RDP_POSTPONED_WARNING = 7 * 86400
SYSTEM_SERVICE = "/etc/systemd/system/omarchy-enterprise-updates.service"
SYSTEM_TIMER = "/etc/systemd/system/omarchy-enterprise-updates.timer"
SYSTEM_TIMER_WANT = "/etc/systemd/system/timers.target.wants/omarchy-enterprise-updates.timer"

RDP_PACKAGE = "omarchy-enterprise-rdp"
# The Remote Desktop engine works with specific versions of these: after an update it must be checked by hand.
# They hold the updates back only when RDP_PACKAGE is installed.
RDP_ENGINE_PACKAGES = ("hyprland", "aquamarine", "hyprutils")
DOMAIN_PACKAGES = ("samba", "sssd", "krb5")
# Their updates come with migrations that only `omarchy update` runs.
OMARCHY_PACKAGES = ("omarchy", "omarchy-settings")
CRITICAL_PACKAGES = RDP_ENGINE_PACKAGES + DOMAIN_PACKAGES + OMARCHY_PACKAGES

CHECK_FAILURES = ("check_failed", "unavailable")
SNAPSHOT_FAILURES = ("aborted_no_snapshot", "aborted_snapshot_failed")
# Not failures of the update: nothing was installed and the next run tries again.
RETRIES = ("pacman_busy", "shutdown_not_blocked")
FAILURES = ("failed",) + CHECK_FAILURES + SNAPSHOT_FAILURES + RETRIES

DAYS_ORDER = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MODES = ("notify", "apply")

DEFAULTS = {
    "enabled": False,
    "mode": "notify",
    "window_start": "02:00",
    "window_end": "05:00",
    "days": list(DAYS_ORDER),
    "snapshot_before_apply": True,
    "allow_domain_critical": False,
    "extra_excluded": [],
}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_PKG_RE = re.compile(r"^[a-z0-9@._+-]{1,64}$")


class Invalid(ValueError):
    """Raised when update-policy settings fail validation."""


def _path(root: Path, absolute: str) -> Path:
    return Path(root) / absolute.lstrip("/")


def _write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _clean_time(value, field: str) -> str:
    text = str(value or "").strip()
    if not _TIME_RE.fullmatch(text):
        raise Invalid(f"{field} must be HH:MM (00:00–23:59): {value!r}")
    return text


def _clean_days(raw) -> list[str]:
    if raw is None:
        return list(DAYS_ORDER)
    if isinstance(raw, str):
        items = [p.strip().lower() for p in raw.split(",") if p.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(p).strip().lower() for p in raw if str(p).strip()]
    else:
        raise Invalid("days must be a list of weekday abbreviations (mon..sun)")
    if not items:
        raise Invalid("at least one day must be selected")
    out: list[str] = []
    for day in items:
        if day not in DAYS_ORDER:
            raise Invalid(f"invalid weekday: {day!r}")
        if day not in out:
            out.append(day)
    return out


def _clean_packages(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [p.strip().lower() for p in raw.replace("\n", ",").split(",") if p.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(p).strip().lower() for p in raw if str(p).strip()]
    else:
        raise Invalid("extra_excluded must be a list of package names")
    out: list[str] = []
    for pkg in items:
        if not _PKG_RE.fullmatch(pkg):
            raise Invalid(f"invalid package name: {pkg!r}")
        if pkg not in out:
            out.append(pkg)
    return out


def validate(document: dict) -> dict:
    if not isinstance(document, dict):
        raise Invalid("configuration must be a JSON object")
    enabled = bool(document.get("enabled", False))
    mode = str(document.get("mode", DEFAULTS["mode"])).strip().lower()
    if mode not in MODES:
        raise Invalid(f"mode must be one of {', '.join(MODES)}: {mode!r}")
    window_start = _clean_time(document.get("window_start", DEFAULTS["window_start"]), "window_start")
    window_end = _clean_time(document.get("window_end", DEFAULTS["window_end"]), "window_end")
    days = _clean_days(document.get("days", DEFAULTS["days"]))
    snapshot_before_apply = bool(document.get("snapshot_before_apply", True))
    allow_domain_critical = bool(document.get("allow_domain_critical", False))
    extra_excluded = _clean_packages(document.get("extra_excluded", []))
    return {
        "enabled": enabled,
        "mode": mode,
        "window_start": window_start,
        "window_end": window_end,
        "days": days,
        "snapshot_before_apply": snapshot_before_apply,
        "allow_domain_critical": allow_domain_critical,
        "extra_excluded": extra_excluded,
    }


def rdp_installed(root: Path = Path("/")) -> bool:
    """Whether incoming Remote Desktop is installed, from pacman's local database (folders "name-version-release")."""
    return any(entry.rsplit("-", 2)[0] == RDP_PACKAGE for entry in _installed(root))


def holding_packages(doc: dict, root: Path = Path("/")) -> list[str]:
    """Packages that hold the whole update back when a new version of one of them is waiting."""
    pkgs = [] if doc.get("allow_domain_critical", False) else [
        pkg for pkg in CRITICAL_PACKAGES if pkg not in RDP_ENGINE_PACKAGES or rdp_installed(root)]
    return pkgs + [pkg for pkg in doc.get("extra_excluded", []) if pkg not in pkgs]


def in_window(doc: dict, dt: datetime | None = None) -> bool:
    """Return True if dt (default local time now) falls inside the configured schedule window."""
    current = datetime.now() if dt is None else dt
    day_name = DAYS_ORDER[current.weekday()]
    if day_name not in doc["days"]:
        return False
    sh, sm = (int(x) for x in doc["window_start"].split(":"))
    eh, em = (int(x) for x in doc["window_end"].split(":"))
    cur_m = current.hour * 60 + current.minute
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m == end_m:
        return True
    if start_m < end_m:
        return start_m <= cur_m < end_m
    # Overnight window (e.g. 23:00 - 04:00)
    return cur_m >= start_m or cur_m < end_m


def read_config(root: Path = Path("/")) -> dict:
    path = _path(root, CONFIG)
    if not path.exists():
        return dict(DEFAULTS)
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, Invalid):
        return dict(DEFAULTS)


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_state(root: Path = Path("/")) -> dict:
    return _read_object(_path(root, STATE))


def reboot_required(root: Path = Path("/"), *, run=subprocess.run) -> bool:
    """True when the running kernel is no longer the installed one (the same test as Omarchy's own updater):
    no package owns its modules any more. A restart makes it False again."""
    modules = _path(root, "/usr/lib/modules")
    pacman = shutil.which("pacman")
    if not pacman or not any(modules.glob("*/pkgbase")):
        return False
    builtin = modules / os.uname().release / "modules.builtin"
    if not builtin.is_file():
        return True
    try:
        return run([pacman, "-Qo", "--", str(builtin)],
                   capture_output=True, text=True, timeout=30, check=False).returncode != 0
    except (OSError, subprocess.SubprocessError):
        return False


def held_versions(root: Path = Path("/"), *, run=subprocess.run) -> dict:
    """{package: installed version} that held the last update back, without those updated by hand since then."""
    state = read_state(root)
    held = state.get("held_versions")
    if state.get("status") != "held_critical" or not isinstance(held, dict) or not held:
        return {}
    if not rdp_installed(root):  # removed since then: these no longer hold anything back
        extra = read_config(root)["extra_excluded"]
        held = {name: version for name, version in held.items() if name not in RDP_ENGINE_PACKAGES or name in extra}
    pacman = shutil.which("pacman")
    if not pacman or not held:
        return held
    try:
        proc = run([pacman, "-Q", "--", *held], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return held
    installed = set(proc.stdout.splitlines())
    return {name: version for name, version in held.items() if f"{name} {version}" in installed}


def failure(root: Path = Path("/")) -> dict:
    """The last run when it failed or could not start: its status, when, why and the snapshot to go back to
    (None: nothing to undo)."""
    state = read_state(root)
    if state.get("status") not in FAILURES:
        return {}
    return {key: state.get(key) for key in ("status", "timestamp", "detail", "rollback_snapshot")}


def failure_text(status: str, snapshot=None) -> str:
    from .control_center.localization import _
    if status in SNAPSHOT_FAILURES:
        text = _("The snapshot before the system update failed: nothing was installed. Tell an administrator.")
    elif status in CHECK_FAILURES:
        text = _("The check for system updates failed: nothing was installed. Tell an administrator.")
    elif status == "pacman_busy":
        text = _("Another program is installing packages: nothing was installed. The system update will be tried again at the "
                 "next run.")
    elif status == "shutdown_not_blocked":
        text = _("Shutdown and suspend could not be blocked during the update: nothing was installed. The system update will "
                 "be tried again at the next run.")
    else:
        text = _("The system update failed. Tell an administrator.")
    if snapshot:
        text += " " + _("Snapshot to go back to: {number}.").format(number=snapshot)
    return text


def rdp_session_open(*, run=subprocess.run) -> bool:
    """True while an incoming Remote Desktop session is open: a remote desktop of its own (a logind session of the
    PAM service "oe-rdp", also when its client is disconnected: the programs in it are still open) or a client
    connected to the session at the screen, which logind does not tell apart from a local one."""
    loginctl = shutil.which("loginctl")
    if not loginctl:
        raise OSError("loginctl not found")
    listed = run([loginctl, "list-sessions", "--no-legend", "--no-pager"],
                 capture_output=True, text=True, timeout=30, check=False)
    if listed.returncode != 0:
        raise OSError(f"loginctl: {(listed.stderr or listed.stdout).strip()[:200]}")
    for session in (line.split()[0] for line in listed.stdout.splitlines() if line.strip()):
        shown = run([loginctl, "show-session", session, "-p", "Service", "-p", "State"],
                    capture_output=True, text=True, timeout=30, check=False)
        values = shown.stdout.splitlines()
        if "Service=oe-rdp" in values and "State=closing" not in values:
            return True
    sessions = shutil.which("oe-rdp-sessions")
    if not sessions:
        return False
    # Fails when the Remote Desktop service is not running: then nobody is connected.
    table = run([sessions, "list"], capture_output=True, text=True, timeout=30, check=False)
    if table.returncode != 0:
        return False
    # ... CLIENT CONNECTED DISCONNECTED; the client is "-" when nobody is connected
    rows = [line.rsplit(None, 3) for line in table.stdout.splitlines()[1:]]
    return any(len(row) == 4 and row[1] != "-" for row in rows)


def rdp_postponed_days(root: Path = Path("/")) -> int | None:
    """For how many days Remote Desktop sessions have kept postponing the updates, when more than 7."""
    state = read_state(root)
    first, last = state.get("rdp_postponed_since"), state.get("rdp_skipped_at")
    if not read_config(root)["enabled"] or not isinstance(first, int) or not isinstance(last, int):
        return None
    return (last - first) // 86400 if last - first > RDP_POSTPONED_WARNING else None


def _files(directory: Path) -> dict:
    """{name: (size, time)} of the regular files of directory; {} when it does not exist."""
    if not directory.is_dir():
        return {}
    return {entry.name: (entry.stat().st_size, entry.stat().st_mtime_ns)
            for entry in os.scandir(directory) if entry.is_file(follow_symlinks=False)}


def _installed(root: Path) -> set[str]:
    """The "name-version" folders of pacman's local database: they change as soon as a package is installed."""
    local = _path(root, PACMAN) / "local"
    return set(os.listdir(local)) if local.is_dir() else set()


def _save_databases(root: Path) -> None:
    source, copy = _path(root, PACMAN) / "sync", _path(root, SYNC_COPY)
    if copy.exists():
        shutil.rmtree(copy)
    copy.mkdir(parents=True, mode=0o700)
    for name in _files(source):
        shutil.copy2(source / name, copy / name)  # with its time: pacman compares it with the server's


def _restore_databases(root: Path, installed: set[str]) -> bool:
    """Put the saved databases back, unless packages changed since then; False when that was needed but not possible."""
    source, copy = _path(root, PACMAN) / "sync", _path(root, SYNC_COPY)
    lock = _path(root, PACMAN) / "db.lck"
    try:
        saved = _files(copy)
        if _files(source) == saved:
            return True
        # pacman's own lock: no other pacman reads the databases, or installs, meanwhile
        os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o000))
        try:
            if _installed(root) != installed:
                return True  # the update started, or somebody else updated: the new databases are the right ones
            for name in saved:
                tmp = source / f".{name}.omarchy-enterprise"
                shutil.copy2(copy / name, tmp)
                os.replace(tmp, source / name)
            for name in _files(source).keys() - saved.keys():
                (source / name).unlink()
        finally:
            lock.unlink()
        return True
    except OSError as error:
        LOGGER.error("the package databases could not be put back: %s; run `omarchy update` before installing programs", error)
        return False


def status(root: Path = Path("/"), *, run=subprocess.run) -> dict:
    cfg = read_config(root)
    state = read_state(root)
    return {
        **cfg,
        "holding_packages": holding_packages(cfg),
        "timer_installed": _path(root, SYSTEM_TIMER).exists(),
        "timer_enabled": _path(root, SYSTEM_TIMER_WANT).is_symlink(),
        "last_run": state,
        "failure": failure(root),
        "rdp_skipped_at": state.get("rdp_skipped_at"),
        "rdp_postponed_days": rdp_postponed_days(root),
        "held": sorted(held_versions(root, run=run)),
        "reboot_required": reboot_required(root, run=run),
        "auto_reboot": False,
    }


def _render_service() -> str:
    return (
        "[Unit]\n"
        "Description=Omarchy Enterprise scheduled update policy (no auto-reboot)\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        # `systemctl stop` waits for the end of the update: SIGTERM would interrupt pacman half-way. A shutdown is
        # refused meanwhile (systemd-inhibit); a forced one waits here too.
        "KillSignal=SIGCONT\n"
        "TimeoutStopSec=infinity\n"
        "ExecStart=/usr/bin/omarchy-enterprise update-policy run\n"
    )


def _render_timer() -> str:
    return (
        "[Unit]\n"
        "Description=Run Omarchy Enterprise update policy check hourly\n\n"
        "[Timer]\n"
        "OnCalendar=hourly\n"
        "RandomizedDelaySec=10min\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def disable(*, root: Path = Path("/")) -> list[str]:
    lines: list[str] = []
    for rel in (SYSTEM_TIMER_WANT, SYSTEM_TIMER, SYSTEM_SERVICE):
        target = _path(root, rel)
        if target.is_symlink() or target.exists():
            target.unlink()
            lines.append(f"removed {rel}")
    cfg_path = _path(root, CONFIG)
    if cfg_path.exists():
        cfg = read_config(root)
        if cfg["enabled"]:
            _write_text(cfg_path, json.dumps(dict(cfg, enabled=False), indent=2, sort_keys=True) + "\n", 0o644)
            lines.append(f"updated {CONFIG} (enabled=false)")
    if not lines:
        lines.append("Update policy: off (unchanged)")
    return lines


def apply(document: dict, *, root: Path = Path("/")) -> list[str]:
    doc = validate(document)
    if not doc["enabled"]:
        return disable(root=root)
    lines: list[str] = []
    _write_text(_path(root, CONFIG), json.dumps(doc, indent=2, sort_keys=True) + "\n", 0o644)
    lines.append(f"wrote {CONFIG}")
    _write_text(_path(root, SYSTEM_SERVICE), _render_service(), 0o644)
    lines.append(f"wrote {SYSTEM_SERVICE}")
    _write_text(_path(root, SYSTEM_TIMER), _render_timer(), 0o644)
    lines.append(f"wrote {SYSTEM_TIMER}")
    want = _path(root, SYSTEM_TIMER_WANT)
    want.parent.mkdir(parents=True, exist_ok=True)
    if want.is_symlink() or want.exists():
        want.unlink()
    os.symlink(SYSTEM_TIMER, want)
    lines.append(f"enabled {SYSTEM_TIMER}")
    return lines


def _record_state(root: Path, payload: dict) -> None:
    _write_text(_path(root, STATE), json.dumps(payload, indent=2, sort_keys=True) + "\n", 0o644)


def send_notice(kind: str, packages=(), *, root: Path = Path("/"), run=subprocess.run) -> bool:
    """Runs as the signed-in user, so that the text is in the language of that user."""
    from .control_center.localization import _
    if kind == "kernel":
        text = _("Restart to use the new kernel")
    elif kind == "failed":
        text = failure_text(*packages[:2])
    elif rdp_installed(root):
        text = _("Updates not installed: {packages} must be updated by hand by an administrator (omarchy update), who "
                 "then checks Remote Desktop.").format(packages=", ".join(packages))
    else:
        text = _("Updates not installed: {packages} must be updated by hand by an administrator (omarchy update).").format(
            packages=", ".join(packages))
    notifier = shutil.which("notify-send")
    if not notifier:
        return False
    try:
        return run([notifier, "-a", "Omarchy Enterprise", _("System updates"), text],
                   capture_output=True, text=True, timeout=5, check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def notify_users(kind: str, packages=(), *, skip=(), root: Path = Path("/"), run=subprocess.run) -> list[int]:
    """Show the notice on the desktop of every signed-in user not in skip (this runs as root); the uids reached."""
    runuser = shutil.which("runuser")
    told: list[int] = []
    if not runuser:
        return told
    for bus in sorted(_path(root, "/run/user").glob("*/bus")):
        uid = bus.parent.name
        if not uid.isdigit() or int(uid) < 1000 or int(uid) in skip:
            continue
        try:
            account = pwd.getpwuid(int(uid))
            proc = run([runuser, "-u", account.pw_name, "--", "env", f"HOME={account.pw_dir}",
                        f"XDG_RUNTIME_DIR=/run/user/{uid}", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus",
                        "/usr/bin/omarchy-enterprise", "update-policy", "notice", kind, *packages],
                       capture_output=True, text=True, timeout=15, check=False)
        except (KeyError, OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            told.append(int(uid))
    return told


def remind(root: Path = Path("/"), *, run=subprocess.run) -> bool:
    """Tell each user once about a waiting restart, held updates or a failure; True when a restart is needed.

    The update window is usually at night: the hourly timer tells those who sign in later."""
    current = {}
    restart = reboot_required(root, run=run)
    if restart:
        current["kernel"] = (os.uname().release, ())
    held = held_versions(root, run=run)
    if held:
        current["held"] = (" ".join(f"{name}={held[name]}" for name in sorted(held)), sorted(held))
    failed = failure(root)
    if failed:
        packages = [failed["status"]] + ([failed["rollback_snapshot"]] if failed["rollback_snapshot"] else [])
        current["failed"] = (" ".join(packages), packages)
    path = _path(root, NOTICES)
    before, after = _read_object(path), {}
    for kind, (key, packages) in current.items():
        old = before.get(kind)
        told = old["uids"] if isinstance(old, dict) and old.get("key") == key and isinstance(old.get("uids"), list) else []
        after[kind] = {"key": key, "uids": told + notify_users(kind, packages, skip=told, root=root, run=run)}
    if after != before:
        _write_text(path, json.dumps(after, indent=2, sort_keys=True) + "\n", 0o644)
    return restart


def run_policy(*, root: Path = Path("/"), run=subprocess.run, now_dt: datetime | None = None,
               ignore_window: bool = False) -> dict:
    """Execute the configured update policy once, then tell the users what they need to know. Never auto-reboots."""
    if not read_config(root)["enabled"]:
        return {"status": "disabled", "timestamp": int(time.time()), "auto_reboot": False}
    lock = _path(root, LOCK)
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "already_running", "timestamp": int(time.time()), "auto_reboot": False}
        result = _run_policy(root=root, run=run, now_dt=now_dt, ignore_window=ignore_window)
        result["reboot_required"] = remind(root, run=run)
        return result
    finally:
        os.close(fd)  # releases the lock; the file stays, so that two runs always lock the same one


def _run_policy(*, root: Path, run, now_dt: datetime | None, ignore_window: bool) -> dict:
    cfg = read_config(root)
    ts = int(time.time())
    if not ignore_window and not in_window(cfg, now_dt):
        return {"status": "outside_window", "timestamp": ts, "auto_reboot": False}

    def finish(status, **extra):
        result = {"status": status, "mode": cfg["mode"], "timestamp": ts, "auto_reboot": False, **extra}
        if status not in ("ok", "applied", "up_to_date"):
            # After a failed update the next attempts start from what it left: the way back stays the snapshot before it.
            rollback = read_state(root).get("rollback_snapshot") or (extra.get("pre_snapshot") if status == "failed" else None)
            if rollback:
                result["rollback_snapshot"] = rollback
        if status in FAILURES:
            LOGGER.log(logging.WARNING if status in RETRIES else logging.ERROR,
                       "%s: %s", status, extra.get("detail") or "no details")
        _record_state(root, result)
        return result

    pacman, checker = shutil.which("pacman"), shutil.which("checkupdates")
    if cfg["mode"] == "notify":
        # checkupdates reads a copy of the databases of its own; it exits 2 (pacman -Qu 1) when there are no updates
        if not checker and not pacman:
            return finish("unavailable", detail="checkupdates (pacman-contrib) is needed")
        try:
            proc = run([checker] if checker else [pacman, "-Qu"], capture_output=True, text=True, timeout=120, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            return finish("check_failed", detail=str(error))
        if proc.returncode not in (0, 2 if checker else 1):
            return finish("check_failed", detail=(proc.stderr or proc.stdout).strip()[-300:])
        pending = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        return finish("ok", pending_count=len(pending), pending_sample=pending[:25])

    # Apply mode: always the whole system (Arch does not support partial upgrades) or nothing at all.
    try:
        if rdp_session_open(run=run):
            LOGGER.info("a Remote Desktop session is open: updates wait for the next run")
            state = read_state(root)
            _record_state(root, {**state, "rdp_skipped_at": ts, "rdp_postponed_since": state.get("rdp_postponed_since", ts)})
            return {"status": "rdp_session_open", "mode": "apply", "timestamp": ts, "auto_reboot": False}
    except (OSError, subprocess.SubprocessError) as error:
        return finish("check_failed", detail=str(error))
    snapper = shutil.which("snapper")
    if cfg["snapshot_before_apply"] and not snapper:
        return finish("aborted_no_snapshot",
                      detail="snapper is not installed; refusing to apply updates without pre-update snapshot")
    if not pacman:
        return finish("unavailable", detail="pacman not found")
    inhibit = shutil.which("systemd-inhibit")
    if not inhibit:
        return finish("shutdown_not_blocked", detail="systemd-inhibit not found")
    try:
        installed = _installed(root)
        _save_databases(root)
    except OSError as error:
        return finish("check_failed", detail=f"cannot save the package databases: {error}")

    def stop(status, **extra):
        """The end of a run that installed nothing, or not everything."""
        if not _restore_databases(root, installed):
            extra["databases_restored"] = False
        return finish(status, **extra)

    # pacman's messages in English: its exit status does not tell a busy database from other errors.
    env = {**{name: value for name, value in os.environ.items() if name != "LC_ALL"}, "LC_MESSAGES": "C"}

    def busy(proc) -> bool:
        return "unable to lock database" in proc.stderr

    # The databases are synchronised once: what is checked here is what `pacman -Su` installs below. No timeout on the
    # pacman commands that write: killing them leaves the database locked, or the system half updated.
    try:
        sync = run([pacman, "-Sy", "--noconfirm"], capture_output=True, text=True, check=False, env=env)
        if sync.returncode != 0:
            return stop("pacman_busy" if busy(sync) else "check_failed", detail=(sync.stderr or sync.stdout).strip()[-300:])
        check = run([pacman, "-Qu"], capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return stop("check_failed", detail=str(error))
    if check.returncode not in (0, 1) or (check.returncode == 1 and check.stderr.strip()):  # 1: nothing waiting
        return stop("check_failed", detail=(check.stderr or check.stdout).strip()[-300:])
    # "name installed-version -> new-version", then " [ignored]" for the packages of IgnorePkg in pacman.conf
    lines = [line for line in check.stdout.splitlines() if len(line.split()) >= 2]
    waiting = dict(line.split()[:2] for line in lines)
    count = sum(not line.rstrip().endswith("[ignored]") for line in lines)
    if not count:
        return finish("up_to_date")
    held = sorted(set(waiting).intersection(holding_packages(cfg, root)))
    if held:
        LOGGER.warning("updates not installed: %s must be updated by hand%s", ", ".join(held),
                       ", then check Remote Desktop" if rdp_installed(root) else "")
        return stop("held_critical", pending_count=count, held=held,
                    held_versions={name: waiting[name] for name in held})

    # The snapshot comes right before the update; abort on failure.
    pre_snap = None
    if cfg["snapshot_before_apply"]:
        try:
            sproc = run(
                [snapper, "create", "--type", "pre", "--cleanup-algorithm", "number",
                 "--description", "omarchy-enterprise pre-update", "--print-number"],
                capture_output=True, text=True, timeout=120, check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return stop("aborted_snapshot_failed", detail=str(error))
        pre_snap = sproc.stdout.strip()
        if sproc.returncode != 0 or not pre_snap.isdigit():
            return stop("aborted_snapshot_failed", detail=(sproc.stderr or sproc.stdout).strip()[:300])

    try:
        # Omarchy's pacman hook refuses a direct system upgrade; this is the opt-out it documents. `omarchy update`
        # itself needs a signed-in user with sudo. logind refuses to shut down, restart or suspend until pacman
        # ends.
        uproc = run([inhibit, "--what=shutdown:sleep", "--mode=block", "--who=Omarchy Enterprise",
                     "--why=System update in progress", pacman, "-Su", "--noconfirm"], capture_output=True, text=True, check=False,
                    env={**env, "OMARCHY_ALLOW_DIRECT_PACMAN": "1"})
    except OSError as error:
        return stop("shutdown_not_blocked", pre_snapshot=pre_snap, detail=str(error))
    if uproc.returncode != 0:
        # systemd-inhibit does not start pacman without the block, and only says "Failed to ..."; pacman says "error: ..."
        refused = not uproc.stdout.strip() and uproc.stderr.startswith("Failed to ")
        return stop("pacman_busy" if busy(uproc) else "shutdown_not_blocked" if refused else "failed",
                    pre_snapshot=pre_snap, returncode=uproc.returncode,
                    detail=(uproc.stderr or uproc.stdout).strip()[-300:])

    post_snap = None
    if pre_snap:
        try:
            pproc = run(
                [snapper, "create", "--type", "post", "--pre-number", pre_snap,
                 "--cleanup-algorithm", "number", "--description", "omarchy-enterprise post-update",
                 "--print-number"],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if pproc.returncode == 0:
                post_snap = pproc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return finish("applied", pre_snapshot=pre_snap, post_snapshot=post_snap, returncode=0)
