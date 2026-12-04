# SPDX-License-Identifier: MIT
"""Offline evidence and a fail-closed boundary for inbound RDP adapters."""

from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
import re
import stat
import subprocess

from .policy import HOST


@dataclass(frozen=True)
class Backend:
    command: str
    package: str
    upstream_ref: str
    tls: bool
    nla: bool | None
    ad_nla: bool | None
    independent_hyprland: bool | None
    drive_server: bool | None
    scope: str


BACKENDS = {
    "waydesk": Backend("waydesk-server", "waydesk-server", "c7771778b99ffada47106d9cd07c057c3d4e9183",
                       True, True, False, True, False, "NLA file credentials and TLS/PAM are separate modes"),
    "hypr-rdp": Backend("hypr-rdp", "hypr-rdp", "v0.1.9", True, True, False, False, False,
                        "shares a running Hyprland instance; PAM mode has no NLA"),
    "wrdp": Backend("wrdp", "wrdp", "93cf7c40f4b2d4c4e99dd500061cd8c54a56431d",
                    True, False, False, False, None, "managed labwc sessions; no domain authentication or NLA"),
    "xrdp": Backend("xrdp", "xrdp", "v0.10.6.1", True, False, False, False, True,
                    "xorgxrdp/Xvnc sessions and upstream RDPDR/FUSE; no mandatory NLA mode"),
    "wayrdp": Backend("wayrdp", "wayrdp", "4e04701c232a7366b32f1aa8fa976cd2bdfa8875",
                      True, False, False, False, None, "shares a running wlroots session; no PAM or NLA"),
    "gnome-remote-desktop": Backend("grdctl", "gnome-remote-desktop", "51.0",
                                   True, None, False, False, None, "GDM system login with a first-stage credential"),
}
REQUIRED = ("tls", "mandatory_nla", "ad_authentication", "ad_group_authorization",
            "independent_hyprland", "session_isolation", "reconnect_binding",
            "drive_server", "private_read_only_drives", "nautilus_drives",
            "clipboard_policy", "cleanup", "resource_limits", "mstsc", "audio",
            "microphone", "printer", "dynamic_resolution", "multiple_monitors",
            "keyboard_layout", "audit")
PACKAGE_VERSION = re.compile(r"(?:[0-9]+:)?[0-9][0-9A-Za-z.+_~-]{0,63}-[0-9]+(?:\.[0-9]+)*")


@dataclass(frozen=True)
class AdapterQualification:
    """Reviewed evidence for a specific installed package, never user policy."""
    package_version: str
    verified: frozenset[str]


# No candidate is allowed to activate. Future entries require verified
# integration and runtime acceptance, independent of command discovery.
QUALIFIED: dict[str, AdapterQualification] = {}


def trusted_executable(path):
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            return "absent"
        except OSError:
            return "unknown"
        expected = stat.S_ISREG if item == path else stat.S_ISDIR
        if (not expected(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                or (item == path and not info.st_mode & 0o111)):
            return "untrusted"
    return "trusted"


def package_query(*args):
    if trusted_executable(Path("/usr/bin/pacman")) != "trusted":
        return None
    try:
        result = subprocess.run(["/usr/bin/pacman", *args], env={
            "PATH": "/usr/bin", "LC_ALL": "C", "HOME": "/nonexistent",
        }, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=3, text=True, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return result.stdout.strip() if not result.returncode else None


def detect(backend, *, version=True):
    executable = Path("/usr/bin") / backend.command
    trust = trusted_executable(executable)
    if trust != "trusted":
        return {"executable": trust, "package_version": None}
    if not version:
        return {"executable": "trusted; package not queried", "package_version": None}
    owner = package_query("-Qoq", "--", str(executable))
    if owner != backend.package:
        return {"executable": "package ownership unverified", "package_version": None}
    entry = package_query("-Q", "--", backend.package) or ""
    name, _, version = entry.partition(" ")
    return {"executable": "trusted", "package_version": version
            if name == backend.package and PACKAGE_VERSION.fullmatch(version) else None}


def readiness(backend, installed):
    approved = QUALIFIED.get(backend) if backend in BACKENDS else None
    missing = [name for name in REQUIRED if approved is None or name not in approved.verified]
    reasons = []
    if approved is None:
        reasons.append("no qualified adapter")
    elif installed.get("executable") != "trusted" or installed.get("package_version") != approved.package_version:
        reasons.append("installed release or executable trust not qualified")
    if missing:
        reasons.append("mandatory runtime evidence incomplete")
    return {"ready": not reasons, "reasons": reasons, "unverified_requirements": missing}


MODE_REQUIREMENTS = {
    "compatibility": (
        "exclusive_kerberos_before_credential_receipt", "same_peer_credssp_tls_binding",
        "delegated_identity_binding", "bounded_password_ownership_and_cleanup",
        "fresh_ad_and_pam_authorization", "private_kerberos_cache_and_gvfs_sso",
        "native_server_and_mstsc_acceptance",
    ),
    "strict": (
        "exclusive_remote_guard_before_credential_receipt", "same_peer_kerberos_and_tls_binding",
        "rdpear_server_channel", "redirected_key_authority_review",
        "session_bound_cifs_and_revocation", "native_server_and_mstsc_acceptance",
    ),
}


def mode_readiness(mode):
    """Release-owned gates. Legacy backend evidence cannot qualify either mode."""
    required = MODE_REQUIREMENTS.get(mode, ())
    return {
        "ready": False,
        "reasons": ["administratively disabled" if mode == "off" else "authentication mode unqualified"],
        "unverified_requirements": list(required),
    }


DOMAIN_ATTESTATIONS = ("domain_membership", "time_synchronized", "kdc_discovery",
                       "sssd_identity_mapping", "rdp_authorization_policy")
DNS_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
OWNER_LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")


def _check(value):
    return {True: "PASS_OFFLINE", False: "FAIL", None: "OPERATOR_REQUIRED"}[value]


def _dns_name(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value.removesuffix(".")):
        raise ValueError("Invalid DNS name in domain metadata")
    return value.removesuffix(".").lower()


def _address_set(entries):
    if type(entries) is not list or len(entries) > 32:
        raise ValueError("Invalid DNS address evidence")
    addresses = set()
    for entry in entries:
        if not isinstance(entry, str) or "%" in entry:
            raise ValueError("Expected unscoped IP addresses")
        address = ip_address(entry)
        if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
            raise ValueError("Expected unicast endpoint addresses")
        addresses.add(address)
    return addresses


def _spn_state(entries, expected_owner):
    if entries is None:
        return "OPERATOR_REQUIRED", None
    if not entries:
        return "FAIL", "MISSING"
    if len(entries) > 1:
        return "FAIL", "DUPLICATE"
    if expected_owner is None:
        return "OPERATOR_REQUIRED", None
    return ("PASS_OFFLINE", None) if entries[0] == expected_owner else ("FAIL", "CONFLICT")


def assess_domain_metadata(document):
    """Check operator-supplied metadata and return only redacted findings."""
    fields = {"schema", "short_name", "fqdn", "directory_fqdn", "endpoint_addresses", "short_dns",
              "fqdn_dns", "expected_spn_owner", "spn_owners", *DOMAIN_ATTESTATIONS}
    if (type(document) is not dict or document.keys() - fields or type(document.get("schema")) is not int
            or document["schema"] != 1):
        raise ValueError("Expected versioned domain metadata")
    checks = {}
    for name in DOMAIN_ATTESTATIONS:
        value = document.get(name)
        if value is not None and type(value) is not bool:
            raise ValueError("Expected a Boolean or unknown domain attestation")
        checks[name] = _check(value)

    short, fqdn, directory_fqdn = (
        _dns_name(document[name], pattern) if name in document else None
        for name, pattern in (("short_name", DNS_LABEL), ("fqdn", HOST), ("directory_fqdn", HOST))
    )
    checks["hostname_consistency"] = _check(
        fqdn == directory_fqdn and fqdn.partition(".")[0] == short if all((short, fqdn, directory_fqdn)) else None)

    endpoint = _address_set(document["endpoint_addresses"]) if "endpoint_addresses" in document else None
    for name in ("short_dns", "fqdn_dns"):
        addresses = _address_set(document[name]) if name in document else None
        checks[name] = _check(bool(addresses) and addresses <= endpoint
                              if addresses is not None and endpoint is not None else None)

    expected_owner = document.get("expected_spn_owner")
    if expected_owner is not None and (not isinstance(expected_owner, str) or not OWNER_LABEL.fullmatch(expected_owner)):
        raise ValueError("Expected an opaque alias for the approved service owner")
    spns = document.get("spn_owners", {})
    if type(spns) is not dict or len(spns) > 2:
        raise ValueError("Expected exact short-name and FQDN SPN query results")
    expected = {f"termsrv/{name}" for name in (short, fqdn) if name is not None}
    normalized = {}
    for spn, owners in spns.items():
        key = spn.lower() if isinstance(spn, str) else None
        if (key not in expected or key in normalized or type(owners) is not list or len(owners) > 32
                or any(not isinstance(owner, str) or not OWNER_LABEL.fullmatch(owner) for owner in owners)):
            raise ValueError("Invalid exact SPN query evidence")
        normalized[key] = owners
    spn_findings = {}
    for label, name in (("short_spn", short), ("fqdn_spn", fqdn)):
        checks[label], finding = _spn_state(normalized.get(f"termsrv/{name}"), expected_owner)
        if finding:
            spn_findings[label] = finding

    statuses = set(checks.values())
    status = ("FAIL" if "FAIL" in statuses else
              "OPERATOR_REQUIRED" if "OPERATOR_REQUIRED" in statuses else "PASS_OFFLINE")
    return {"status": status, "checks": checks, "spn_findings": spn_findings}
