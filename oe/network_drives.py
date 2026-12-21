# SPDX-License-Identifier: MIT
"""Opt-in network drive mounting at login per AD group (user systemd service, no PAM edits).

Off by default. Uses GVFS ('gio mount smb://...') with the user's Kerberos ticket
(or optional 'cifs' with sec=krb5) via an asynchronous user systemd oneshot unit
after login. A slow or failed mount never blocks or delays login. Existing SMB
bookmarks (oe.bookmarks) remain untouched.
"""

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess

from . import kerberos_ticket

LOGGER = logging.getLogger(__name__)

CONFIG = "/etc/omarchy-enterprise/network-drives.json"
USER_SERVICE = "/etc/systemd/user/omarchy-enterprise-network-drives.service"
USER_SERVICE_WANT = "/etc/systemd/user/default.target.wants/omarchy-enterprise-network-drives.service"

DEFAULTS = {
    "enabled": False,
    "timeout_seconds": 10,
    "drives": [],
}

_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$")
_SHARE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._$-]{0,79}(?:/[A-Za-z0-9][A-Za-z0-9 ._$-]{0,79})*$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
_GROUP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .@_\\-]{0,127}$")
_BACKENDS = {"gio", "cifs"}


class Invalid(ValueError):
    """Raised when network-drive configuration fails validation."""


def _path(root: Path, absolute: str) -> Path:
    return Path(root) / absolute.lstrip("/")


def _write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def normalize_uri(raw: str) -> str:
    """Normalize smb://server/share or \\\\server\\share into smb://server/share."""
    text = str(raw or "").strip()
    if text.startswith("\\\\"):
        text = "smb://" + text[2:].replace("\\", "/")
    if not text.lower().startswith("smb://"):
        raise Invalid(f"network drive URI must start with smb:// or \\\\: {raw!r}")
    rest = text[6:].strip("/")
    host, sep, share = rest.partition("/")
    host = host.lower()
    if not sep or not host or not share:
        raise Invalid(f"network drive URI must include server and share: {raw!r}")
    if ".." in share.split("/"):
        raise Invalid(f"invalid share path: {raw!r}")
    if not _HOST_RE.fullmatch(host):
        raise Invalid(f"invalid server host: {host!r}")
    if not _SHARE_RE.fullmatch(share):
        raise Invalid(f"invalid share name: {share!r}")
    return f"smb://{host}/{share}"


def parse_spec_line(line: str) -> dict:
    """Parse 'Name | smb://server/share | group1, group2' (or bare URI) into a drive entry."""
    text = line.strip()
    if not text:
        raise Invalid("empty drive specification")
    parts = [p.strip() for p in text.split("|")]
    if len(parts) == 1:
        uri = normalize_uri(parts[0])
        name = uri.rsplit("/", 1)[-1]
        groups: list[str] = []
        backend = "gio"
    elif len(parts) == 2:
        name, uri = parts[0], normalize_uri(parts[1])
        groups = []
        backend = "gio"
    else:
        name, uri = parts[0], normalize_uri(parts[1])
        groups = [g.strip() for g in parts[2].split(",") if g.strip()]
        backend = parts[3].strip().lower() if len(parts) >= 4 and parts[3].strip() else "gio"
    return {"name": name, "uri": uri, "groups": groups, "backend": backend}


def format_spec_line(drive: dict) -> str:
    groups = ", ".join(drive.get("groups") or ())
    base = f"{drive['name']} | {drive['uri']}"
    if groups:
        base += f" | {groups}"
    if drive.get("backend", "gio") != "gio":
        base += f" | {drive['backend']}" if groups else f" | | {drive['backend']}"
    return base


def validate(document: dict) -> dict:
    if not isinstance(document, dict):
        raise Invalid("configuration must be a JSON object")
    enabled = bool(document.get("enabled", False))
    try:
        timeout = int(document.get("timeout_seconds", DEFAULTS["timeout_seconds"]))
    except (TypeError, ValueError) as error:
        raise Invalid("timeout_seconds must be an integer") from error
    if not (3 <= timeout <= 30):
        raise Invalid("timeout_seconds must be between 3 and 30")

    raw_drives = document.get("drives", [])
    if not isinstance(raw_drives, list):
        raise Invalid("drives must be a list")
    drives: list[dict] = []
    seen_uris: set[str] = set()
    for item in raw_drives:
        if isinstance(item, str):
            item = parse_spec_line(item)
        if not isinstance(item, dict):
            raise Invalid("each drive entry must be an object or spec string")
        uri = normalize_uri(item.get("uri", ""))
        name = str(item.get("name") or uri.rsplit("/", 1)[-1]).strip()
        if not _NAME_RE.fullmatch(name):
            raise Invalid(f"invalid drive name: {name!r}")
        raw_groups = item.get("groups") or []
        if isinstance(raw_groups, str):
            raw_groups = [g.strip() for g in raw_groups.split(",") if g.strip()]
        if not isinstance(raw_groups, list):
            raise Invalid("drive groups must be a list")
        groups: list[str] = []
        for grp in raw_groups:
            g = str(grp).strip().lower()
            if not _GROUP_RE.fullmatch(g):
                raise Invalid(f"invalid AD group name: {grp!r}")
            if g not in groups:
                groups.append(g)
        backend = str(item.get("backend") or "gio").strip().lower()
        if backend not in _BACKENDS:
            raise Invalid(f"unsupported backend: {backend!r}")
        if uri not in seen_uris:
            seen_uris.add(uri)
            drives.append({"name": name, "uri": uri, "groups": groups, "backend": backend})
    return {
        "enabled": enabled,
        "timeout_seconds": timeout,
        "drives": drives,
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
        "service_installed": _path(root, USER_SERVICE).exists(),
        "service_enabled": _path(root, USER_SERVICE_WANT).is_symlink(),
    }


def _render_user_service() -> str:
    # Leading '-' in ExecStart ensures login/session startup NEVER fails if a share is unreachable.
    return (
        "[Unit]\n"
        "Description=Omarchy Enterprise network drives mount at login (non-blocking)\n"
        "After=graphical-session.target network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "ExecStart=-/usr/bin/omarchy-enterprise network-drives mount\n"
        "TimeoutStartSec=45\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def disable(*, root: Path = Path("/")) -> list[str]:
    lines: list[str] = []
    for rel in (USER_SERVICE_WANT, USER_SERVICE):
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
        lines.append("Network drives at login: off (unchanged)")
    return lines


def apply(document: dict, *, root: Path = Path("/")) -> list[str]:
    doc = validate(document)
    if not doc["enabled"] or not doc["drives"]:
        return disable(root=root)
    lines: list[str] = []
    _write_text(_path(root, CONFIG), json.dumps(doc, indent=2, sort_keys=True) + "\n", 0o644)
    lines.append(f"wrote {CONFIG}")
    _write_text(_path(root, USER_SERVICE), _render_user_service(), 0o644)
    lines.append(f"wrote {USER_SERVICE}")
    want = _path(root, USER_SERVICE_WANT)
    want.parent.mkdir(parents=True, exist_ok=True)
    if want.is_symlink() or want.exists():
        want.unlink()
    os.symlink(USER_SERVICE, want)
    lines.append(f"enabled {USER_SERVICE}")
    return lines


def _short_group(name: str) -> str:
    """'Domain Users@example.com' and 'EXAMPLE\\Domain Users' -> 'domain users'."""
    return name.strip().lower().rsplit("\\", 1)[-1].split("@", 1)[0]


def _group_matches(required_groups: list[str], user_groups: set[str]) -> bool:
    """Case-insensitive, with or without the domain; group names may contain spaces."""
    if not required_groups:
        return True
    names = {_short_group(g) for g in user_groups}
    return any(_short_group(req) in names for req in required_groups)


def current_user_groups(*, run=subprocess.run) -> set[str]:
    id_bin = shutil.which("id")
    if not id_bin:
        return set()
    try:
        res = run([id_bin, "-Gnz"], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return set()
    # Names end with NUL: AD groups have spaces. A group without a name (exit 1) does not hide the others.
    return {g.strip().lower() for g in res.stdout.split("\0") if g.strip()}


def eligible_drives(doc: dict, user_groups: set[str]) -> list[dict]:
    return [d for d in doc.get("drives", []) if _group_matches(d.get("groups") or [], user_groups)]


def _prepare_gvfs(env: dict, gio: str, *, run=subprocess.run) -> None:
    """GVfs mounts with the environment of its own daemon, not of 'gio mount': tell the user's systemd and D-Bus
    where the ticket is, and restart the daemon only when it has no mounts."""
    cache = env.get("KRB5CCNAME")
    if not cache or cache == os.environ.get("KRB5CCNAME"):
        return

    def step(*cmd):
        try:
            return run(list(cmd), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
                       check=False, env=dict(env, LC_ALL="C"))
        except (OSError, subprocess.SubprocessError):
            return None

    step("systemctl", "--user", "set-environment", f"KRB5CCNAME={cache}")
    step("dbus-update-activation-environment", f"KRB5CCNAME={cache}")
    mounts = step(gio, "mount", "-l")
    if mounts is not None and mounts.returncode == 0 and not re.search(r"^\s*Mount\(", mounts.stdout, re.MULTILINE):
        step("systemctl", "--user", "try-restart", "gvfs-daemon.service")


def mount_all(*, root: Path = Path("/"), run=subprocess.run, user_groups: set[str] | None = None,
              force: bool = False) -> list[dict]:
    """Attempt to mount all eligible drives with bounded timeouts. Never raises or blocks login."""
    cfg = read_config(root)
    if not cfg["enabled"] and not force:
        return []
    if not cfg["drives"]:
        return []

    if not shutil.which("klist"):
        LOGGER.warning("network drives not mounted: klist is not installed (krb5)")
        return [{"uri": d["uri"], "status": "skipped_no_klist"} for d in cfg["drives"]]
    env = kerberos_ticket.environment(run=run)
    if env is None:
        LOGGER.warning("network drives not mounted: no valid Kerberos ticket (sign in with a domain account or run kinit)")
        return [{"uri": d["uri"], "status": "skipped_no_ticket"} for d in cfg["drives"]]

    groups = current_user_groups(run=run) if user_groups is None else user_groups
    selected = eligible_drives(cfg, groups)
    timeout = cfg["timeout_seconds"]
    results: list[dict] = []
    gio = shutil.which("gio")
    if gio and any(d.get("backend", "gio") == "gio" for d in selected):
        _prepare_gvfs(env, gio, run=run)

    for drive in selected:
        uri = drive["uri"]
        backend = drive.get("backend", "gio")
        if backend == "gio":
            if not gio:
                results.append({"name": drive["name"], "uri": uri, "status": "unavailable"})
                continue
            try:
                res = run([gio, "mount", uri], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, check=False, env=dict(env, LC_ALL="C"))
                st = "mounted" if res.returncode == 0 or "already mounted" in res.stderr else "failed"
            except subprocess.TimeoutExpired:
                st = "timeout"
            except OSError:
                st = "unavailable"
            results.append({"name": drive["name"], "uri": uri, "status": st})
        else:
            # CIFS sec=krb5 into per-user runtime mount point if mount.cifs is permitted
            mount_bin = shutil.which("mount.cifs")
            if not mount_bin:
                results.append({"name": drive["name"], "uri": uri, "status": "unavailable"})
                continue
            unc = "//" + uri[6:]
            slug = re.sub(r"[^a-z0-9_-]+", "-", drive["name"].lower()).strip("-") or "drive"
            xdg_run = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
            target = xdg_run / "oe-drives" / slug
            try:
                target.mkdir(parents=True, exist_ok=True)
                uid, gid = os.getuid(), os.getgid()
                opts = f"sec=krb5,cruid={uid},uid={uid},gid={gid},nosuid,nodev"
                res = run([mount_bin, unc, str(target), "-o", opts],
                          capture_output=True, text=True, timeout=timeout, check=False, env=env)
                st = "mounted" if res.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                st = "timeout"
            except OSError:
                st = "unavailable"
            results.append({"name": drive["name"], "uri": uri, "status": st})
    for item in results:
        if item["status"] != "mounted":
            LOGGER.warning("network drive %s: %s", item["name"], item["status"])
    return results
