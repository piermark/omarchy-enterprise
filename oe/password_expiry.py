# SPDX-License-Identifier: MIT
"""Domain password expiry notifier and desktop password-change helper.

Off by default. When enabled, installs a systemd user timer that queries
Active Directory (msDS-UserPasswordExpiryTimeComputed via the user's existing
Kerberos ticket) and notifies N days before expiry. Nothing happens when disabled;
without a ticket or directory data the reason is logged.
"""

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from . import kerberos_ticket

LOGGER = logging.getLogger(__name__)

CONFIG = "/etc/omarchy-enterprise/password-expiry.json"
USER_SERVICE = "/etc/systemd/user/omarchy-enterprise-password-expiry.service"
USER_TIMER = "/etc/systemd/user/omarchy-enterprise-password-expiry.timer"
USER_TIMER_WANT = "/etc/systemd/user/default.target.wants/omarchy-enterprise-password-expiry.timer"

DEFAULTS = {
    "enabled": False,
    "warn_days": 14,
    "check_interval_hours": 6,
}

_FILETIME_EPOCH_DIFF = 11644473600
_FILETIME_NEVER = 9223372036854775807
_PRINCIPAL_RE = re.compile(r"^Default principal:\s*([^\s@]+@[^\s@]+)\s*$", re.MULTILINE)
_EXPIRY_RE = re.compile(r"^msDS-UserPasswordExpiryTimeComputed:\s*(\d+)\s*$", re.MULTILINE | re.IGNORECASE)
_TERMINALS = ("xdg-terminal-exec", "ghostty", "alacritty", "kitty", "foot", "wezterm", "gnome-terminal", "xterm")


class Invalid(ValueError):
    """Raised when password-expiry settings fail validation."""


def _path(root: Path, absolute: str) -> Path:
    return Path(root) / absolute.lstrip("/")


def _write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def validate(document: dict) -> dict:
    if not isinstance(document, dict):
        raise Invalid("configuration must be a JSON object")
    enabled = bool(document.get("enabled", False))
    try:
        warn_days = int(document.get("warn_days", DEFAULTS["warn_days"]))
        interval = int(document.get("check_interval_hours", DEFAULTS["check_interval_hours"]))
    except (TypeError, ValueError) as error:
        raise Invalid("warn_days and check_interval_hours must be integers") from error
    if not (1 <= warn_days <= 90):
        raise Invalid("warn_days must be between 1 and 90")
    if not (1 <= interval <= 168):
        raise Invalid("check_interval_hours must be between 1 and 168")
    return {
        "enabled": enabled,
        "warn_days": warn_days,
        "check_interval_hours": interval,
    }


def read_config(root: Path = Path("/")) -> dict:
    path = _path(root, CONFIG)
    if not path.exists():
        return dict(DEFAULTS)
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, Invalid):
        return dict(DEFAULTS)


def status(root: Path = Path("/")) -> dict:
    cfg = read_config(root)
    return {
        **cfg,
        "timer_installed": _path(root, USER_TIMER).exists(),
        "timer_enabled": _path(root, USER_TIMER_WANT).is_symlink(),
    }


def _render_service() -> str:
    return (
        "[Unit]\n"
        "Description=Omarchy Enterprise domain password expiry check\n"
        "After=graphical-session.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "ExecStart=/usr/bin/omarchy-enterprise password-expiry check --notify\n"
    )


def _render_timer(interval_hours: int) -> str:
    return (
        "[Unit]\n"
        "Description=Check domain password expiry periodically\n\n"
        "[Timer]\n"
        "OnStartupSec=5min\n"
        f"OnUnitActiveSec={interval_hours}h\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def disable(*, root: Path = Path("/")) -> list[str]:
    lines: list[str] = []
    for rel in (USER_TIMER_WANT, USER_TIMER, USER_SERVICE):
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
        lines.append("Password expiry notice: off (unchanged)")
    return lines


def apply(document: dict, *, root: Path = Path("/")) -> list[str]:
    doc = validate(document)
    if not doc["enabled"]:
        return disable(root=root)
    lines: list[str] = []
    _write_text(_path(root, CONFIG), json.dumps(doc, indent=2, sort_keys=True) + "\n", 0o644)
    lines.append(f"wrote {CONFIG}")
    _write_text(_path(root, USER_SERVICE), _render_service(), 0o644)
    lines.append(f"wrote {USER_SERVICE}")
    _write_text(_path(root, USER_TIMER), _render_timer(doc["check_interval_hours"]), 0o644)
    lines.append(f"wrote {USER_TIMER}")
    want = _path(root, USER_TIMER_WANT)
    want.parent.mkdir(parents=True, exist_ok=True)
    if want.is_symlink() or want.exists():
        want.unlink()
    os.symlink(USER_TIMER, want)
    lines.append(f"enabled {USER_TIMER}")
    return lines


def filetime_to_epoch(raw_value: int) -> float | None:
    """Convert a Windows FILETIME (100ns ticks since 1601-01-01) to Unix epoch, or None if never expires."""
    if raw_value <= 0 or raw_value >= _FILETIME_NEVER:
        return None
    return (raw_value / 10_000_000.0) - _FILETIME_EPOCH_DIFF


def _realm_to_base_dn(realm: str) -> str:
    parts = [part.strip() for part in realm.strip().split(".") if part.strip()]
    return ",".join(f"DC={part}" for part in parts)


def _escape_ldap_filter(value: str) -> str:
    for ch, esc in (("\\", "\\5c"), ("*", "\\2a"), ("(", "\\28"), (")", "\\29"), ("\x00", "\\00")):
        value = value.replace(ch, esc)
    return value


def _unavailable(reason: str) -> dict:
    LOGGER.warning("password expiry not checked: %s", reason)
    return {"status": "unavailable"}


def _principal(env: dict, *, run=subprocess.run) -> str:
    try:
        res = run([shutil.which("klist") or "klist"], capture_output=True, text=True, timeout=5, check=False,
                  env=dict(env, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        return ""
    match = _PRINCIPAL_RE.search(res.stdout) if res.returncode == 0 else None
    return match.group(1).strip() if match else ""


def check_expiry(*, root: Path = Path("/"), run=subprocess.run, now=time.time, force: bool = False) -> dict:
    """Check the current user's AD password expiry. No-op when disabled; logs why when unavailable."""
    cfg = read_config(root)
    if not cfg["enabled"] and not force:
        return {"status": "disabled"}

    ldapsearch = shutil.which("ldapsearch")
    if not shutil.which("klist") or not ldapsearch:
        return _unavailable("klist (krb5) and ldapsearch (openldap) are needed")
    env = kerberos_ticket.environment(run=run)
    if env is None:
        return _unavailable("no valid Kerberos ticket (sign in with a domain account or run kinit)")
    principal = _principal(env, run=run)
    user, _, realm = principal.partition("@")
    base_dn = _realm_to_base_dn(realm)
    if not user or not base_dn:
        return _unavailable("the Kerberos ticket names no domain account")

    filt = f"(|(userPrincipalName={_escape_ldap_filter(principal)})(sAMAccountName={_escape_ldap_filter(user)}))"
    try:
        lres = run(
            [ldapsearch, "-Y", "GSSAPI", "-Q", "-LLL", "-o", "ldif-wrap=no",
             "-H", f"ldap://{realm.lower()}", "-b", base_dn, filt,
             "msDS-UserPasswordExpiryTimeComputed"],
            capture_output=True, text=True, timeout=10, check=False, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return _unavailable("the domain controller did not answer")
    if lres.returncode != 0:
        return _unavailable(f"the directory search failed (ldapsearch exit {lres.returncode})")

    exp_match = _EXPIRY_RE.search(lres.stdout)
    if not exp_match:
        return _unavailable("the directory returned no expiry date for this account")
    raw_ft = int(exp_match.group(1))
    expiry_epoch = filetime_to_epoch(raw_ft)
    if expiry_epoch is None:
        return {"status": "never_expires", "principal": principal}

    days_remaining = int((expiry_epoch - now()) // 86400)
    if days_remaining < 0:
        state = "expired"
    elif days_remaining <= cfg["warn_days"]:
        state = "expiring"
    else:
        state = "ok"
    return {
        "status": state,
        "principal": principal,
        "days_remaining": days_remaining,
        "expiry_epoch": int(expiry_epoch),
        "warn_days": cfg["warn_days"],
    }


def notify(result: dict, *, run=subprocess.run) -> bool:
    """Send a desktop notification when password is expiring or expired. Silent no-op otherwise."""
    state = result.get("status")
    if state not in ("expiring", "expired"):
        return False
    notifier = shutil.which("notify-send")
    if not notifier:
        return False
    days = result.get("days_remaining", 0)
    if state == "expired":
        summary = "Domain password has expired"
        body = "Your Active Directory password has expired. Run 'omarchy-enterprise password-expiry change' or use Control Center to update it."
        urgency = "critical"
    elif days == 0:
        summary = "Domain password expires today"
        body = "Your Active Directory password expires today. Change it soon with 'kpasswd' or Control Center."
        urgency = "critical"
    else:
        summary = f"Domain password expires in {days} day(s)"
        body = "Use Control Center (Active Directory → Change domain password) or run 'kpasswd' to update it."
        urgency = "normal"
    try:
        res = run([notifier, "-u", urgency, "-a", "Omarchy Enterprise", summary, body],
                  capture_output=True, text=True, timeout=5, check=False)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def change_command(*, run=subprocess.run) -> list[str]:
    """kpasswd for the domain account of the user's ticket (without one, kpasswd uses its own default)."""
    kpasswd = shutil.which("kpasswd")
    if not kpasswd:
        raise Invalid("kpasswd is not installed (install krb5)")
    env = kerberos_ticket.environment(run=run)
    principal = _principal(env, run=run) if env else ""
    return [kpasswd, principal] if principal else [kpasswd]


def launch_password_change(*, run=subprocess.Popen) -> list[str]:
    """Open kpasswd in a terminal window so the user changes their domain password interactively."""
    change = change_command()
    for term in _TERMINALS:
        exe = shutil.which(term)
        if not exe:
            continue
        if term == "xdg-terminal-exec":
            cmd = [exe, *change]
        elif term in ("gnome-terminal",):
            cmd = [exe, "--", *change]
        else:
            cmd = [exe, "-e", *change]
        run(cmd)
        return cmd
    raise Invalid("no supported terminal emulator found; run 'kpasswd' in a terminal")
