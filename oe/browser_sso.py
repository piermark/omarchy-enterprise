# SPDX-License-Identifier: MIT
"""Kerberos SSO (SPNEGO / Negotiate) policy for Firefox and Chromium/Chrome.

Off by default. When disabled or when the allowlist is empty, no browser
policy files are written. Disabling removes only Omarchy Enterprise's own
managed files and keys without clobbering existing administrator policies.
"""

import json
import os
from pathlib import Path
import re

CONFIG = "/etc/omarchy-enterprise/browser-sso.json"
STATE = "/var/lib/omarchy-enterprise/browser-sso-state.json"
FIREFOX_POLICY = "/etc/firefox/policies/policies.json"
CHROMIUM_POLICIES = (
    "/etc/chromium/policies/managed/omarchy-enterprise-sso.json",
    "/etc/opt/chrome/policies/managed/omarchy-enterprise-sso.json",
)
DEFAULTS = {
    "enabled": False,
    "allowlist": [],
    "delegated": [],
    "allow_non_fqdn": False,
}

# Domain or wildcard pattern: example.com, .example.com, *.example.com, host.example.com
_PATTERN = re.compile(
    r"^(?:\*\.)?\.?[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_OE_FIREFOX_AUTH_KEYS = ("SPNEGO", "Delegated", "AllowNonFQDN")


class Invalid(ValueError):
    """Raised when Browser SSO settings fail validation."""


def _path(root: Path, absolute: str) -> Path:
    return Path(root) / absolute.lstrip("/")


def _write_json(path: Path, data: dict, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _clean_domains(raw, field_name: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in raw.replace("\n", ",").split(",") if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        raise Invalid(f"{field_name} must be a list of domain patterns")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        norm = item.lower()
        if len(norm) > 253 or not _PATTERN.fullmatch(norm):
            raise Invalid(f"invalid domain pattern in {field_name}: {item!r}")
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


def validate(document: dict) -> dict:
    if not isinstance(document, dict):
        raise Invalid("configuration must be a JSON object")
    enabled = bool(document.get("enabled", False))
    allowlist = _clean_domains(document.get("allowlist", []), "allowlist")
    delegated = _clean_domains(document.get("delegated", []), "delegated")
    allow_non_fqdn = bool(document.get("allow_non_fqdn", False))
    return {
        "enabled": enabled,
        "allowlist": allowlist,
        "delegated": delegated,
        "allow_non_fqdn": allow_non_fqdn,
    }


def _chromium_pattern(domain: str) -> str:
    if domain.startswith("*."):
        return domain
    if domain.startswith("."):
        return "*" + domain
    return domain


def _firefox_pattern(domain: str) -> str:
    if domain.startswith("*."):
        return domain[1:]  # Firefox SPNEGO uses .example.com
    return domain


def chromium_policy(doc: dict) -> dict:
    allow = ",".join(_chromium_pattern(d) for d in doc["allowlist"])
    payload = {"AuthServerAllowlist": allow}
    if doc["delegated"]:
        payload["AuthNegotiateDelegateAllowlist"] = ",".join(_chromium_pattern(d) for d in doc["delegated"])
    return payload


def read_config(root: Path = Path("/")) -> dict:
    path = _path(root, CONFIG)
    if not path.exists():
        return dict(DEFAULTS)
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, Invalid):
        return dict(DEFAULTS)


def _read_state(root: Path) -> dict:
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
    ff_path = _path(root, FIREFOX_POLICY)
    ff_active = False
    if ff_path.exists():
        try:
            data = json.loads(ff_path.read_text(encoding="utf-8"))
            auth = (data.get("policies") or {}).get("Authentication") or {}
            ff_active = bool(auth.get("SPNEGO"))
        except (OSError, json.JSONDecodeError, AttributeError):
            ff_active = False
    chromium_files = [p for p in CHROMIUM_POLICIES if _path(root, p).exists()]
    return {
        **cfg,
        "firefox_active": ff_active,
        "chromium_files": chromium_files,
    }


def _merge_firefox(root: Path, doc: dict) -> tuple[bool, bool]:
    """Merge OE Authentication keys into Firefox policies.json without clobbering other policies.

    Returns (changed, created_new_file).
    """
    path = _path(root, FIREFOX_POLICY)
    created = not path.exists()
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise Invalid(f"existing {FIREFOX_POLICY} is not valid JSON; refusing to overwrite") from error
        if not isinstance(existing, dict):
            raise Invalid(f"existing {FIREFOX_POLICY} must be a JSON object")
    else:
        existing = {}

    policies = existing.get("policies")
    if policies is None:
        policies = {}
    elif not isinstance(policies, dict):
        raise Invalid(f"existing {FIREFOX_POLICY} 'policies' field is not an object")

    auth = policies.get("Authentication")
    if auth is None:
        auth = {}
    elif not isinstance(auth, dict):
        raise Invalid(f"existing {FIREFOX_POLICY} 'Authentication' field is not an object")

    new_auth = dict(auth)
    new_auth["SPNEGO"] = [_firefox_pattern(d) for d in doc["allowlist"]]
    if doc["delegated"]:
        new_auth["Delegated"] = [_firefox_pattern(d) for d in doc["delegated"]]
    else:
        new_auth.pop("Delegated", None)
    if doc["allow_non_fqdn"]:
        new_auth["AllowNonFQDN"] = {"SPNEGO": True, "NTLM": False}
    else:
        new_auth.pop("AllowNonFQDN", None)

    new_policies = dict(policies, Authentication=new_auth)
    updated = dict(existing, policies=new_policies)
    if not created and updated == existing:
        return False, False
    _write_json(path, updated, 0o644)
    return True, created


def _clean_firefox(root: Path, state: dict) -> list[str]:
    path = _path(root, FIREFOX_POLICY)
    if not path.exists():
        return []
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [f"left {FIREFOX_POLICY} untouched (unreadable)"]
    if not isinstance(existing, dict):
        return []
    policies = existing.get("policies")
    if not isinstance(policies, dict):
        return []
    auth = policies.get("Authentication")
    if not isinstance(auth, dict):
        return []
    changed = False
    for key in _OE_FIREFOX_AUTH_KEYS:
        if key in auth:
            auth.pop(key, None)
            changed = True
    if not changed:
        return []
    if not auth:
        policies.pop("Authentication", None)
    if not policies and state.get("firefox_created"):
        path.unlink()
        return [f"removed {FIREFOX_POLICY}"]
    _write_json(path, existing, 0o644)
    return [f"removed OE SSO keys from {FIREFOX_POLICY}"]


def disable(*, root: Path = Path("/")) -> list[str]:
    """Disable Browser Kerberos SSO and remove only OE-managed files/keys."""
    lines: list[str] = []
    state = _read_state(root)
    for rel in CHROMIUM_POLICIES:
        target = _path(root, rel)
        if target.exists():
            target.unlink()
            lines.append(f"removed {rel}")
    lines.extend(_clean_firefox(root, state))
    state_path = _path(root, STATE)
    if state_path.exists():
        state_path.unlink()
    cfg_path = _path(root, CONFIG)
    if cfg_path.exists():
        cfg = read_config(root)
        if cfg["enabled"]:
            _write_json(cfg_path, dict(cfg, enabled=False), 0o644)
            lines.append(f"updated {CONFIG} (enabled=false)")
    if not lines:
        lines.append("Browser Kerberos SSO: off (unchanged)")
    return lines


def apply(document: dict, *, root: Path = Path("/")) -> list[str]:
    """Apply Browser Kerberos SSO policy. Off or empty allowlist writes no browser files."""
    doc = validate(document)
    if not doc["enabled"] or not doc["allowlist"]:
        return disable(root=root)

    lines: list[str] = []
    _write_json(_path(root, CONFIG), doc, 0o644)
    lines.append(f"wrote {CONFIG}")

    c_payload = chromium_policy(doc)
    for rel in CHROMIUM_POLICIES:
        _write_json(_path(root, rel), c_payload, 0o644)
        lines.append(f"wrote {rel}")

    ff_changed, ff_created = _merge_firefox(root, doc)
    state = _read_state(root)
    if ff_created:
        state["firefox_created"] = True
    elif "firefox_created" not in state:
        state["firefox_created"] = False
    _write_json(_path(root, STATE), state, 0o644)
    lines.append(f"updated {FIREFOX_POLICY}" if ff_changed else f"{FIREFOX_POLICY}: unchanged")
    return lines
