# SPDX-License-Identifier: MIT
"""Screen lock / idle timeout policy (hypridle/hyprlock) and greeter legal login banner.

Off by default. Never modifies or overwrites user ~/.config/hypr/hypridle.conf.
Runs only on the user's Hyprland at the physical screen, never in oe-rdp remote
desktop sessions. Without hypridle and hyprlock the lock is not available and is
never shown as active. Disabling removes only Omarchy Enterprise's managed policy
files and user service.
"""

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess

LOGGER = logging.getLogger(__name__)

CONFIG = "/etc/omarchy-enterprise/screen-lock.json"
HYPRIDLE_CONF = "/etc/omarchy-enterprise/hypridle-policy.conf"
BANNER_CONF = "/etc/omarchy-enterprise/login-banner.conf"
USER_SERVICE = "/etc/systemd/user/omarchy-enterprise-screen-lock.service"
USER_SERVICE_WANT = "/etc/systemd/user/graphical-session.target.wants/omarchy-enterprise-screen-lock.service"

DEFAULTS = {
    "enabled": False,
    "idle_timeout_minutes": 10,
    "dpms_off_minutes": 0,
    "lock_command": "hyprlock",
    "banner_enabled": False,
    "banner_title": "",
    "banner_text": "",
}

_ALLOWED_LOCK_COMMANDS = {"hyprlock", "loginctl lock-session"}
REQUIRED_PROGRAMS = ("hypridle", "hyprlock")
_MAX_BANNER_TITLE = 120
_MAX_BANNER_TEXT = 1000


class Invalid(ValueError):
    """Raised when screen-lock or login-banner settings fail validation."""


def _path(root: Path, absolute: str) -> Path:
    return Path(root) / absolute.lstrip("/")


def _write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _clean_text(raw, max_len: int, field: str) -> str:
    if raw is None:
        return ""
    text = str(raw).replace("\r\n", "\n").replace("\r", "\n").strip()
    if any(ord(ch) < 32 and ch not in ("\n", "\t") for ch in text):
        raise Invalid(f"{field} contains unsupported control characters")
    if len(text) > max_len:
        raise Invalid(f"{field} exceeds {max_len} characters")
    return text


def validate(document: dict) -> dict:
    if not isinstance(document, dict):
        raise Invalid("configuration must be a JSON object")
    enabled = bool(document.get("enabled", False))
    try:
        idle = int(document.get("idle_timeout_minutes", DEFAULTS["idle_timeout_minutes"]))
        dpms = int(document.get("dpms_off_minutes", DEFAULTS["dpms_off_minutes"]))
    except (TypeError, ValueError) as error:
        raise Invalid("idle_timeout_minutes and dpms_off_minutes must be integers") from error
    if not (1 <= idle <= 240):
        raise Invalid("idle_timeout_minutes must be between 1 and 240")
    if not (0 <= dpms <= 480):
        raise Invalid("dpms_off_minutes must be between 0 and 480")
    if dpms and dpms < idle:
        raise Invalid("dpms_off_minutes must be 0 or greater than or equal to idle_timeout_minutes")
    lock_cmd = str(document.get("lock_command", DEFAULTS["lock_command"])).strip() or "hyprlock"
    if lock_cmd not in _ALLOWED_LOCK_COMMANDS:
        raise Invalid(f"unsupported lock_command: {lock_cmd!r}")
    banner_enabled = bool(document.get("banner_enabled", False))
    banner_title = _clean_text(document.get("banner_title", ""), _MAX_BANNER_TITLE, "banner_title")
    banner_text = _clean_text(document.get("banner_text", ""), _MAX_BANNER_TEXT, "banner_text")
    return {
        "enabled": enabled,
        "idle_timeout_minutes": idle,
        "dpms_off_minutes": dpms,
        "lock_command": lock_cmd,
        "banner_enabled": banner_enabled,
        "banner_title": banner_title,
        "banner_text": banner_text,
    }


def read_config(root: Path = Path("/")) -> dict:
    path = _path(root, CONFIG)
    if not path.exists():
        return dict(DEFAULTS)
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, Invalid):
        return dict(DEFAULTS)


def missing_programs() -> list[str]:
    return [name for name in REQUIRED_PROGRAMS if not shutil.which(name)]


def status(root: Path = Path("/")) -> dict:
    cfg = read_config(root)
    missing = missing_programs()
    return {
        **cfg,
        "available": not missing,
        "missing": missing,
        "active": cfg["enabled"] and not missing,
        "hypridle_policy_present": _path(root, HYPRIDLE_CONF).exists(),
        "service_enabled": _path(root, USER_SERVICE_WANT).is_symlink(),
        "banner_present": _path(root, BANNER_CONF).exists(),
    }


def render_hypridle(doc: dict) -> str:
    lock_cmd = "pidof hyprlock || hyprlock" if doc["lock_command"] == "hyprlock" else doc["lock_command"]
    idle_sec = doc["idle_timeout_minutes"] * 60
    lines = [
        "# Managed by Omarchy Enterprise (screen-lock policy). Do not edit manually.",
        "general {",
        f"    lock_cmd = {lock_cmd}",
        "    before_sleep_cmd = loginctl lock-session",
        "    after_sleep_cmd = hyprctl dispatch dpms on",
        "}",
        "",
        "listener {",
        f"    timeout = {idle_sec}",
        "    on-timeout = loginctl lock-session",
        "}",
    ]
    if doc["dpms_off_minutes"]:
        dpms_sec = doc["dpms_off_minutes"] * 60
        lines += [
            "",
            "listener {",
            f"    timeout = {dpms_sec}",
            "    on-timeout = hyprctl dispatch dpms off",
            "    on-resume = hyprctl dispatch dpms on",
            "}",
        ]
    return "\n".join(lines) + "\n"


def render_banner_conf(title: str, text: str) -> str:
    # Single-line key=value format with \n escaped so greeter/greeter can source/parse safely.
    enc_title = title.replace("\\", "\\\\").replace("\n", " ")
    enc_text = text.replace("\\", "\\\\").replace("\n", "\\n")
    return f"title={enc_title}\ntext={enc_text}\n"


def _render_user_service() -> str:
    return (
        "[Unit]\n"
        "Description=Omarchy Enterprise managed screen lock idle policy\n"
        "After=graphical-session.target\n"
        "PartOf=graphical-session.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        "ExecStart=/usr/bin/omarchy-enterprise screen-lock run-idle\n"
        "Restart=on-failure\n"
        "RestartSec=5\n\n"
        "[Install]\n"
        "WantedBy=graphical-session.target\n"
    )


def is_rdp_session(env=None) -> bool:
    """Return True if the current environment belongs to an oe-rdp remote session."""
    environ = os.environ if env is None else env
    if environ.get("OE_RDP_REMOTE_SESSION") or environ.get("OE_RDP_SESSION") or environ.get("OE_RDP_SESSION_ID"):
        return True
    if (environ.get("XDG_SESSION_CLASS") or "").lower() == "rdp":
        return True
    if "oe-rdp" in (environ.get("HYPRLAND_INSTANCE_SIGNATURE") or "").lower():
        return True
    if (environ.get("WAYLAND_DISPLAY") or "").lower().startswith("oe-rdp"):
        return True
    return False


def _remote_process(pid: int, *, proc: Path, run) -> bool:
    """True if the process belongs to a logind session opened by oe-rdp (PAM service "oe-rdp")."""
    try:
        cgroup = (proc / str(pid) / "cgroup").read_text(encoding="utf-8")
    except OSError:
        return True  # gone, or not readable: never lock what cannot be recognised
    if "oe-rdp" in cgroup:
        return True
    match = re.search(r"/session-([A-Za-z0-9]+)\.scope", cgroup)
    if not match:
        return False  # started by uwsm in the user's systemd: the session at the screen
    try:
        res = run(["loginctl", "show-session", match.group(1), "-p", "Service", "--value"],
                  capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return True
    return res.returncode != 0 or res.stdout.strip() == "oe-rdp"


def hyprland_instances(env, *, proc: Path = Path("/proc"), run=subprocess.run) -> list[dict]:
    """The user's running Hyprland instances. The systemd user environment is shared by the session at the screen
    and the remote ones, so its WAYLAND_DISPLAY does not say which session it belongs to."""
    runtime = env.get("XDG_RUNTIME_DIR")
    found = []
    for lock in sorted(Path(runtime, "hypr").glob("*/hyprland.lock")) if runtime else []:
        try:
            pid, display = lock.read_text(encoding="utf-8").split()[:2]
            pid = int(pid)
        except (OSError, ValueError):
            continue
        if (proc / str(pid)).exists():
            found.append({"signature": lock.parent.name, "display": display,
                          "remote": _remote_process(pid, proc=proc, run=run)})
    return found


def run_idle(*, root: Path = Path("/"), env=None, run=subprocess.call, instances=None) -> int:
    """Run hypridle with OE's managed policy on local console sessions only (never in oe-rdp)."""
    cfg = read_config(root)
    if not cfg["enabled"]:
        return 0
    environ = dict(os.environ if env is None else env)
    instances = hyprland_instances(environ) if instances is None else instances
    local = [item for item in instances if not item["remote"]]
    if not local and (instances or is_rdp_session(environ)):
        LOGGER.info("screen lock policy: remote desktop session, nothing to do")
        return 0
    policy_path = _path(root, HYPRIDLE_CONF)
    if not policy_path.exists():
        return 0
    missing = missing_programs()
    if missing:
        LOGGER.warning("screen lock policy not active: %s not installed", ", ".join(missing))
        return 0
    command = [shutil.which("hypridle"), "-c", str(policy_path)]
    if not local:
        return int(run(command))
    return int(run(command, env=dict(environ, HYPRLAND_INSTANCE_SIGNATURE=local[0]["signature"],
                                     WAYLAND_DISPLAY=local[0]["display"])))


def without_unavailable_lock(doc: dict) -> tuple[dict, list[str]]:
    """The lock is switched off in the settings when its programs are missing (the banner does not need them)."""
    missing = missing_programs()
    if not doc["enabled"] or not missing:
        return doc, []
    return dict(doc, enabled=False), [f"Idle screen lock: not available ({', '.join(missing)} not installed)"]


def disable(*, root: Path = Path("/")) -> list[str]:
    lines: list[str] = []
    for rel in (USER_SERVICE_WANT, USER_SERVICE, HYPRIDLE_CONF, BANNER_CONF):
        target = _path(root, rel)
        if target.is_symlink() or target.exists():
            target.unlink()
            lines.append(f"removed {rel}")
    cfg_path = _path(root, CONFIG)
    if cfg_path.exists():
        cfg = read_config(root)
        if cfg["enabled"] or cfg["banner_enabled"]:
            _write_text(
                cfg_path,
                json.dumps(dict(cfg, enabled=False, banner_enabled=False), indent=2, sort_keys=True) + "\n",
                0o644,
            )
            lines.append(f"updated {CONFIG} (enabled=false, banner_enabled=false)")
    if not lines:
        lines.append("Screen lock & login banner: off (unchanged)")
    return lines


def apply(document: dict, *, root: Path = Path("/")) -> list[str]:
    doc, notes = without_unavailable_lock(validate(document))
    want_lock = doc["enabled"]
    want_banner = doc["banner_enabled"] and bool(doc["banner_text"])
    if not want_lock and not want_banner:
        return notes + disable(root=root)

    lines: list[str] = list(notes)
    _write_text(_path(root, CONFIG), json.dumps(doc, indent=2, sort_keys=True) + "\n", 0o644)
    lines.append(f"wrote {CONFIG}")

    if want_lock:
        _write_text(_path(root, HYPRIDLE_CONF), render_hypridle(doc), 0o644)
        lines.append(f"wrote {HYPRIDLE_CONF}")
        _write_text(_path(root, USER_SERVICE), _render_user_service(), 0o644)
        lines.append(f"wrote {USER_SERVICE}")
        want = _path(root, USER_SERVICE_WANT)
        want.parent.mkdir(parents=True, exist_ok=True)
        if want.is_symlink() or want.exists():
            want.unlink()
        os.symlink(USER_SERVICE, want)
        lines.append(f"enabled {USER_SERVICE}")
    else:
        for rel in (USER_SERVICE_WANT, USER_SERVICE, HYPRIDLE_CONF):
            target = _path(root, rel)
            if target.is_symlink() or target.exists():
                target.unlink()
                lines.append(f"removed {rel}")

    if want_banner:
        _write_text(_path(root, BANNER_CONF), render_banner_conf(doc["banner_title"], doc["banner_text"]), 0o644)
        lines.append(f"wrote {BANNER_CONF}")
    else:
        banner_path = _path(root, BANNER_CONF)
        if banner_path.exists():
            banner_path.unlink()
            lines.append(f"removed {BANNER_CONF}")
    return lines
