# SPDX-License-Identifier: MIT
"""Opt-in workstation update policy: schedule window, notify-only vs apply, pre-update snapshot.

Off by default. Never auto-reboots. Excludes domain-critical packages (samba, sssd,
krb5, omarchy-enterprise, oe-rdp and related packages) from automatic apply unless
explicitly allowed. Uses OE's existing snapper snapshot integration before applying
updates when snapshot_before_apply is enabled.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

CONFIG = "/etc/omarchy-enterprise/update-policy.json"
STATE = "/var/lib/omarchy-enterprise/update-policy-state.json"
SYSTEM_SERVICE = "/etc/systemd/system/omarchy-enterprise-updates.service"
SYSTEM_TIMER = "/etc/systemd/system/omarchy-enterprise-updates.timer"
SYSTEM_TIMER_WANT = "/etc/systemd/system/timers.target.wants/omarchy-enterprise-updates.timer"

DOMAIN_CRITICAL_PACKAGES = (
    "samba",
    "smbclient",
    "sssd",
    "krb5",
    "omarchy-enterprise",
    "omarchy-enterprise-rdp",
    "oe-rdp",
    "hypr-rdp",
    "freerdp",
    "winbind",
    "realmd",
    "adcli",
)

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


def effective_excluded(doc: dict) -> list[str]:
    pkgs: list[str] = []
    if not doc.get("allow_domain_critical", False):
        pkgs.extend(DOMAIN_CRITICAL_PACKAGES)
    for pkg in doc.get("extra_excluded", []):
        if pkg not in pkgs:
            pkgs.append(pkg)
    return pkgs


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


def read_state(root: Path = Path("/")) -> dict:
    path = _path(root, STATE)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def status(root: Path = Path("/")) -> dict:
    cfg = read_config(root)
    return {
        **cfg,
        "effective_excluded": effective_excluded(cfg),
        "timer_installed": _path(root, SYSTEM_TIMER).exists(),
        "timer_enabled": _path(root, SYSTEM_TIMER_WANT).is_symlink(),
        "last_run": read_state(root),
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


def run_policy(*, root: Path = Path("/"), run=subprocess.run, now_dt: datetime | None = None,
               ignore_window: bool = False) -> dict:
    """Execute the configured update policy once. Never auto-reboots."""
    cfg = read_config(root)
    ts = int(time.time())
    if not cfg["enabled"]:
        return {"status": "disabled", "timestamp": ts, "auto_reboot": False}
    if not ignore_window and not in_window(cfg, now_dt):
        return {"status": "outside_window", "timestamp": ts, "auto_reboot": False}

    if cfg["mode"] == "notify":
        checker = shutil.which("checkupdates")
        cmd = [checker] if checker else ([shutil.which("pacman"), "-Qu"] if shutil.which("pacman") else None)
        if not cmd:
            result = {"status": "unavailable", "mode": "notify", "timestamp": ts, "auto_reboot": False}
            _record_state(root, result)
            return result
        try:
            proc = run(cmd, capture_output=True, text=True, timeout=120, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            result = {"status": "failed", "mode": "notify", "detail": str(error), "timestamp": ts, "auto_reboot": False}
            _record_state(root, result)
            return result
        # checkupdates exits 2 when there are no updates; pacman -Qu exits 1 when none
        pending = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        result = {
            "status": "ok",
            "mode": "notify",
            "pending_count": len(pending),
            "pending_sample": pending[:25],
            "timestamp": ts,
            "auto_reboot": False,
        }
        _record_state(root, result)
        return result

    # Apply mode: take snapper pre-snapshot first if configured; abort on failure.
    pre_snap = None
    if cfg["snapshot_before_apply"]:
        snapper = shutil.which("snapper")
        if not snapper:
            result = {
                "status": "aborted_no_snapshot",
                "mode": "apply",
                "detail": "snapper is not installed; refusing to apply updates without pre-update snapshot",
                "timestamp": ts,
                "auto_reboot": False,
            }
            _record_state(root, result)
            return result
        try:
            sproc = run(
                [snapper, "create", "--type", "pre", "--cleanup-algorithm", "number",
                 "--description", "omarchy-enterprise pre-update", "--print-number"],
                capture_output=True, text=True, timeout=120, check=False,
            )
        except (OSError, subprocess.SubprocessError) as error:
            result = {
                "status": "aborted_snapshot_failed",
                "mode": "apply",
                "detail": str(error),
                "timestamp": ts,
                "auto_reboot": False,
            }
            _record_state(root, result)
            return result
        if sproc.returncode != 0:
            result = {
                "status": "aborted_snapshot_failed",
                "mode": "apply",
                "detail": (sproc.stderr or sproc.stdout).strip()[:300],
                "timestamp": ts,
                "auto_reboot": False,
            }
            _record_state(root, result)
            return result
        pre_snap = sproc.stdout.strip()

    pacman = shutil.which("pacman")
    if not pacman:
        result = {"status": "unavailable", "mode": "apply", "timestamp": ts, "auto_reboot": False}
        _record_state(root, result)
        return result

    excluded = effective_excluded(cfg)
    cmd = [pacman, "-Syu", "--noconfirm"]
    if excluded:
        cmd += ["--ignore", ",".join(excluded)]
    try:
        uproc = run(cmd, capture_output=True, text=True, timeout=1800, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        result = {
            "status": "failed",
            "mode": "apply",
            "pre_snapshot": pre_snap,
            "excluded": excluded,
            "detail": str(error),
            "timestamp": ts,
            "auto_reboot": False,
        }
        _record_state(root, result)
        return result

    post_snap = None
    if pre_snap and uproc.returncode == 0 and shutil.which("snapper"):
        try:
            pproc = run(
                [shutil.which("snapper"), "create", "--type", "post", "--pre-number", pre_snap,
                 "--cleanup-algorithm", "number", "--description", "omarchy-enterprise post-update",
                 "--print-number"],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if pproc.returncode == 0:
                post_snap = pproc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass

    result = {
        "status": "applied" if uproc.returncode == 0 else "failed",
        "mode": "apply",
        "pre_snapshot": pre_snap,
        "post_snapshot": post_snap,
        "excluded": excluded,
        "returncode": uproc.returncode,
        "timestamp": ts,
        "auto_reboot": False,
    }
    _record_state(root, result)
    return result
