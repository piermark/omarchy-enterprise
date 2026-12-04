# SPDX-License-Identifier: MIT
"""Offline policy for an inbound RDP service. No backend has been qualified."""

from dataclasses import replace
import hashlib
import ipaddress
import json
from pathlib import PurePosixPath
import re
import shutil
import subprocess

from . import directory, hypr_rdp, policy, rdp_directory_policy, rdp_multiuser, rdp_qualification, rdp_workstation_policy

BACKENDS = rdp_qualification.BACKENDS
DEVICES = ("drive", "drive_read_only", "clipboard_text", "clipboard_file", "printer",
           "audio", "microphone", "dynamic_resolution", "multiple_monitors", "smart_card")
CHANNEL_CAPABILITIES = {
    "drive": ("drive_server", "private_read_only_drives", "nautilus_drives"),
    "clipboard_text": ("clipboard_policy",), "clipboard_file": ("clipboard_policy", "clipboard_file"),
    "printer": ("printer",), "audio": ("audio",), "microphone": ("microphone",),
    "dynamic_resolution": ("dynamic_resolution",), "multiple_monitors": ("multiple_monitors",),
    "smart_card": ("smart_card",),
}
PRIVATE_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
    "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32",
)))
TLS_DIR = PurePosixPath("/etc/omarchy-enterprise/rdp")
PRODUCTION_UNIT = "omarchy-enterprise-rdp.service"
PACKAGED_ENGINE = replace(BACKENDS[hypr_rdp.BACKEND], command="omarchy-enterprise-hypr-rdp",
                          package="omarchy-enterprise-hypr-rdp")
MODES = {
    "off": "Disabled (recommended)",
    "compatibility": "Enterprise Compatibility Mode",
    "strict": "Enterprise Strict Security Mode",
}
DELEGATION_WARNING = (
    "Compatibility Mode temporarily receives a reusable AD password through CredSSP. "
    "Process memory, swap, crash dumps and library copies can expose it. "
    "Consent applies only to this policy. Runtime activation is blocked."
)
CONSENT_REVISION = 1
MATERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\.pem")


def defaults():
    return {"version": 2, "mode": "off", "delegation_consent": None, "enabled": False, "backend": None, "listen": "127.0.0.1",
            "port": hypr_rdp.PRODUCTION_PORT, "sources": [], "authorization_group": None,
            "local_accounts": False, "autostart": False, "remote_root": False,
            "tls_required": True, "nla_required": True, "certificate": None, "key": None,
            "hostname": None, "max_connections": 4, "idle_timeout": 900, "drive_write": False,
            "devices": dict.fromkeys(DEVICES, False)}


def private_subnet(network):
    return any(network.version == candidate.version and network.subnet_of(candidate)
               for candidate in PRIVATE_NETWORKS)


def _delegation_consent(values):
    """Bind a recorded acknowledgement to the full normalized review policy."""
    payload = {key: value for key, value in values.items() if key != "delegation_consent"}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("ascii")
    return {"revision": CONSENT_REVISION, "policy_sha256": hashlib.sha256(encoded).hexdigest()}


def acknowledge_delegation(document):
    """Use only after the operator explicitly accepts DELEGATION_WARNING."""
    if not isinstance(document, dict) or document.get("mode") != "compatibility":
        raise ValueError("Delegation acknowledgement requires Compatibility Mode")
    return _validate(document, acknowledge=True)


def validate(document, *, domain=None, reserved_groups=()):
    return _validate(document, domain=domain, reserved_groups=reserved_groups)


def _enterprise(document, domain, reserved_groups):
    settings = document["enterprise"]
    defaults = {"desktop_mode": "workstation", "authentication": "standalone", "allowed_groups": []}
    if not isinstance(settings, dict) or settings.keys() - (defaults.keys() | {"enable_requested",
                                                                              "disconnected_timeout",
                                                                              "disconnect_policy", "tls"}):
        raise ValueError("Invalid Enterprise Remote Desktop settings")
    values = defaults | {key: val for key, val in settings.items() if key in defaults}
    if values["desktop_mode"] not in ("workstation", "multiuser") or values["authentication"] not in (
            "standalone", "active-directory"):
        raise ValueError("Select an Enterprise desktop and authentication policy")
    values["allowed_groups"] = rdp_directory_policy.group_names(values["allowed_groups"], domain=domain)
    if {group.casefold() for group in reserved_groups} & set(values["allowed_groups"]):
        raise ValueError("Use a dedicated AD Remote Desktop authorization group")
    return values | rdp_workstation_policy.validate({key: val for key, val in settings.items() if key not in defaults})


def _validate(document, *, domain=None, reserved_groups=(), acknowledge=False):
    base = defaults()
    if (not isinstance(document, dict)
            or document.keys() - (base.keys() | {"hypr_rdp", "workstation", "enterprise", "multiuser"})
            or type(document.get("version")) is not int or document["version"] not in (1, 2)):
        raise ValueError("Invalid Remote Desktop policy schema")
    legacy = document["version"] == 1
    if legacy and document.keys() & {"mode", "delegation_consent"}:
        raise ValueError("Legacy Remote Desktop policy cannot select an authentication mode")
    if not legacy and (type(document.get("mode")) is not str or document["mode"] not in MODES):
        raise ValueError("Select an explicit Remote Desktop authentication mode")
    values = base | document
    if legacy:
        del values["mode"], values["delegation_consent"]
    elif values["enabled"] is not False:
        raise ValueError("Authentication modes are available for offline review only")
    elif values["mode"] != "compatibility" and values["delegation_consent"] is not None:
        raise ValueError("Delegation consent applies only to Compatibility Mode")
    for field in ("enabled", "local_accounts", "autostart", "remote_root", "tls_required", "nla_required", "drive_write"):
        if type(values[field]) is not bool:
            raise ValueError("Expected Boolean Remote Desktop controls")
    if values["autostart"] or values["remote_root"] or not values["tls_required"] or not values["nla_required"]:
        raise ValueError("Remote Desktop planning requires TLS and NLA, with remote root and autostart disabled")
    if values["local_accounts"]:
        raise ValueError("No qualified local-account authorization mechanism is available")
    backend = values["backend"]
    if backend is not None and (not isinstance(backend, str) or backend not in BACKENDS):
        raise ValueError("Unknown Remote Desktop backend candidate")
    if backend == hypr_rdp.BACKEND and "max_connections" not in document:
        values["max_connections"] = 1
    if "enterprise" in document:
        if (legacy or backend != hypr_rdp.BACKEND or "workstation" in document
                or values["mode"] == "compatibility" or values["authorization_group"] is not None
                or any(values[field] is not None for field in ("hostname", "certificate", "key"))):
            raise ValueError("Enterprise RDP requires the version 2 hypr-rdp policy and its own AD and TLS settings")
        requested = values["enterprise"] = _enterprise(document, domain, reserved_groups)
        if requested["desktop_mode"] == "multiuser":
            values["max_connections"] = document.get("max_connections", 2)
            values["multiuser"] = rdp_multiuser.validate(document.get("multiuser", {}), values["max_connections"])
        elif "multiuser" in document or values["max_connections"] != 1:
            raise ValueError("Workstation mode requires an exclusive desktop owner")
    elif "multiuser" in document:
        raise ValueError("Multiuser requires an Enterprise Remote Desktop policy")
    if "workstation" in document:
        if legacy or backend != hypr_rdp.BACKEND:
            raise ValueError("Workstation review requires the hypr-rdp version 2 policy")
        if values["max_connections"] != 1 or values["port"] not in (hypr_rdp.PRODUCTION_PORT, hypr_rdp.LAB_PORT):
            raise ValueError("Workstation RDP requires one owner and a production or laboratory port")
        values["workstation"] = rdp_workstation_policy.validate(values["workstation"])
    for field, lower, upper in (("port", 1024, 65535), ("max_connections", 1, 64),
                                 ("idle_timeout", 60, 86400)):
        if type(values[field]) is not int or not lower <= values[field] <= upper:
            raise ValueError("Invalid Remote Desktop numeric setting")
    if backend == hypr_rdp.BACKEND:
        if values["enabled"]:
            raise ValueError("AD_RDP_AUTHENTICATION=BLOCKED")
        values["hypr_rdp"] = hypr_rdp.validate(values.get("hypr_rdp", {}),
                                              capacity=values["max_connections"],
                                              idle_timeout=values["idle_timeout"])
    elif "hypr_rdp" in values:
        raise ValueError("hypr_rdp settings require the hypr-rdp backend")
    try:
        listen = ipaddress.ip_address(values["listen"]) if isinstance(values["listen"], str) else None
        raw_networks = values["sources"]
        if (listen is None or "%" in values["listen"] or not isinstance(raw_networks, list)
                or len(raw_networks) > 16
                or any(not isinstance(item, str) or "/" not in item or "%" in item for item in raw_networks)):
            raise ValueError
        networks = [ipaddress.ip_network(item) for item in raw_networks]
    except ValueError:
        raise ValueError("Expected an explicit listener IP and bounded source CIDRs") from None
    if ((not listen.is_loopback and not private_subnet(ipaddress.ip_network(str(listen))))
            or any(item.version != listen.version or not private_subnet(item) for item in networks)
            or (not listen.is_loopback and not networks)):
        raise ValueError("Use loopback or an explicitly scoped private listener; public access is refused")
    group = values["authorization_group"]
    if group is not None:
        name, separator, suffix = group.partition("@") if isinstance(group, str) else ("", "", "")
        if (not separator or not directory.GROUP.fullmatch(name) or not policy.HOST.fullmatch(suffix)
                or (domain and suffix.casefold() != domain.casefold())
                or group.casefold() in {item.casefold() for item in reserved_groups}):
            raise ValueError("Use a distinct qualified Remote Desktop group in the configured AD domain")
    if "workstation" in values:
        workstation = values["workstation"]
        channels = values["hypr_rdp"]
        if any(values[field] is not None for field in ("hostname", "certificate", "key")):
            raise ValueError("Configure workstation identity under workstation.tls")
        if any(channels[field] != "off" for field in ("audio_mode", "clipboard", "file_transfer_mode")):
            raise ValueError("Workstation audio, clipboard and files require qualification")
        if workstation["enable_requested"] and (values["mode"] != "strict" or not group or not workstation["tls"]):
            raise ValueError("Workstation enablement review requires strict mode, AD group and TLS identity")
    if values["hostname"] is not None and (
        not isinstance(values["hostname"], str) or not policy.HOST.fullmatch(values["hostname"])
    ):
        raise ValueError("Use a fully qualified TLS hostname")
    for field in ("certificate", "key"):
        if values[field] is None:
            continue
        if not isinstance(values[field], str):
            raise ValueError("Expected a managed TLS material path")
        path = PurePosixPath(values[field])
        if str(path) != values[field] or path.parent != TLS_DIR or not MATERIAL.fullmatch(path.name):
            raise ValueError("TLS material must use a filename in the managed Remote Desktop directory")
    if any(values[field] is not None for field in ("certificate", "key", "hostname")) and (
        not all(values[field] for field in ("certificate", "key", "hostname"))
        or values["certificate"] == values["key"]
    ):
        raise ValueError("Specify a hostname and distinct certificate and key files together")
    devices = values["devices"]
    if (not isinstance(devices, dict) or devices.keys() - set(DEVICES)
            or any(type(value) is not bool for value in devices.values())):
        raise ValueError("Invalid Remote Desktop device policy")
    values["devices"] = base["devices"] | devices
    drive = values["devices"]["drive"]
    if values["drive_write"]:
        raise ValueError("Redirected drives must be read-only")
    if not drive and devices.get("drive_read_only"):
        raise ValueError("Inconsistent redirected drive policy")
    values["devices"]["drive_read_only"] = drive
    requested = {cap for channel, capabilities in CHANNEL_CAPABILITIES.items()
                 if values["devices"][channel] for cap in capabilities}
    qualification = rdp_qualification.QUALIFIED.get(backend)
    if requested and (not values["enabled"] or qualification is None
                      or not requested <= qualification.verified):
        raise ValueError("Device redirection is blocked until its controls are qualified")
    if values["enabled"] and not all((backend, group, values["certificate"], networks)):
        raise ValueError("A review request requires a backend, AD group, source CIDRs and TLS references")
    if values.get("mode") == "compatibility":
        expected = _delegation_consent(values)
        if acknowledge:
            values["delegation_consent"] = expected
        consent = values["delegation_consent"]
        if (type(consent) is not dict or type(consent.get("revision")) is not int
                or consent != expected):
            raise ValueError("Compatibility Mode requires current administrator consent for this policy")
    return values


def migrate(document):
    """Convert reviewed legacy policy to the current schema without activating it."""
    values = validate(document)
    if values["version"] == 1:
        values["version"] = 2
        values["mode"] = "strict" if values["enabled"] else "off"
        values["enabled"] = False
    if "workstation" in values:
        workstation = values.pop("workstation")
        group = values["authorization_group"]
        values["authorization_group"] = None
        values["enterprise"] = workstation | {
            "desktop_mode": "workstation",
            "authentication": "active-directory" if group else "standalone",
            "allowed_groups": [group] if group else [],
        }
    return validate(values)


def production_readiness(values):
    settings = values.get("enterprise", values.get("workstation", {}))
    legacy_ad = ("workstation" in values or values["authorization_group"]
                 or values.get("mode") in {"strict", "compatibility"})
    authentication = settings.get("authentication", "active-directory" if legacy_ad else "standalone")
    blockers = ["RDP_AD_PROVIDER" if authentication == "active-directory" else "RDP_STANDALONE_OWNER",
                "RDP_AUTHENTICATED_ROUTING", "RDP_MSTSC_REGRESSION"]
    if settings.get("desktop_mode") == "multiuser":
        blockers.append("RDP_PRIVATE_SUPERVISOR")
    else:
        blockers.append("RDP_CONSOLE_PROTECTION")
    if authentication == "active-directory" and not (settings.get("allowed_groups") or values["authorization_group"]):
        blockers.append("RDP_AD_GROUP_POLICY")
    if not (settings.get("tls") or values["certificate"]):
        blockers.append("RDP_TLS_IDENTITY")
    if not ipaddress.ip_address(values["listen"]).is_loopback:
        blockers.append("RDP_FIREWALL_APPROVAL")
    if any(values.get("hypr_rdp", {}).get(key, "off") != "off"
           for key in ("clipboard", "file_transfer_mode", "audio_mode")):
        blockers.append("RDP_CHANNEL_ENFORCEMENT")
    return {"ready": False, "status": "BLOCKED", "blocked_by": blockers,
            "authentication": rdp_directory_policy.readiness(authentication),
            "requested": values["enabled"] or settings.get("enable_requested", False)}


def normalize_identity(value, domain, workgroup):
    if not directory.WORKGROUP.fullmatch(workgroup.upper()) or not policy.HOST.fullmatch(domain):
        raise ValueError("Use a qualified AD identity")
    if "\\" in value:
        realm, name = value.split("\\", 1)
        valid = realm.casefold() == workgroup.casefold()
    else:
        name, separator, realm = value.partition("@")
        valid = bool(separator) and realm.casefold() == domain.casefold()
    if not valid or not directory.GROUP.fullmatch(name) or name.casefold() == "root":
        raise ValueError("Use a qualified AD identity other than root")
    return f"{name.casefold()}@{domain.casefold()}"


def group_allows(groups, required):
    """Policy predicate for authenticated identity results; no session adapter calls it."""
    return bool(required and groups and required.casefold() in {group.casefold() for group in groups})


def port_conflict(port):
    """Check all current TCP listen addresses without binding or disclosing sockets."""
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Invalid Remote Desktop port")
    try:
        result = subprocess.run(["/usr/bin/ss", "-H", "-ltn", f"sport = :{port}"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=3, env={"PATH": "/usr/bin", "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return "BLOCKED"
    if result.returncode:
        return "BLOCKED"
    return "CONFLICT" if result.stdout.strip() else "AVAILABLE"


def deployment_plan(document=None, *, check_port=False, tls_directory=None):
    """Render a reviewable service and firewall plan from existing offline policy."""
    values = validate(document) if document is not None else defaults()
    port, listen = values["port"], values["listen"]
    sources = [str(ipaddress.ip_network(source)) for source in values["sources"]]
    rules = [{"source": source, "destination": listen, "port": port, "protocol": "tcp"} for source in sources]
    plan = {
        "status": "BLOCKED",
        "readiness": production_readiness(values),
        "service": PRODUCTION_UNIT,
        "enabled": False,
        "listener": {"address": listen, "port": port, "port_check": port_conflict(port) if check_port else "NOT_TESTED"},
        "authentication_mode": values.get("mode", "legacy-review"),
        "backend_configured": values["backend"] is not None,
        "certificate_references": "CONFIGURED" if values["certificate"] else "NOT_CONFIGURED",
        "tls_required": True,
        "nla_required": True,
        "firewall": {"ufw": rules, "firewalld": rules, "other": rules, "apply": False},
        "operator_gates": ["qualified production provider", "verified certificate and client policy",
                           "port conflict review", "approved source rules", "explicit activation"],
        "removal_order": ["stop admissions", "terminate or drain sessions", "verify owned resources are reaped",
                          "remove only recorded service files and firewall rules", "verify listener is absent"],
    }
    if values["backend"] == hypr_rdp.BACKEND:
        workstation = rdp_workstation_policy.review(values, tls_directory=tls_directory)
        if "enterprise" in values:
            plan["enterprise"] = enterprise_review(values)
            plan["enterprise"]["tls"] = workstation["tls"]
        if values.get("enterprise", {}).get("desktop_mode") != "multiuser":
            plan["workstation"] = workstation
        detection = detect_backend(BACKENDS[hypr_rdp.BACKEND], version=False)
        plan["hypr_rdp"] = hypr_review(values, detection["installed"], detection["command_available"])
        if tls_directory is not None:
            try:
                store = rdp_workstation_policy.certificate_store(
                    values["enterprise"] if "enterprise" in values else values["workstation"], tls_directory)
                material = hypr_rdp.deployment_tls(store)
            except (KeyError, OSError, ValueError):
                material = {"state": "BLOCKED", "material_ready": False, "client_trust": "UNVERIFIED"}
            if "upstream_options" in material:
                plan["hypr_rdp"]["upstream_options"].update(material.pop("upstream_options"))
                plan["certificate_references"] = "CONFIGURED"
                plan["hypr_rdp"]["tls_leaf_sha256"] = material.pop("leaf_sha256")
                material.pop("explicit_anchor_check")
    return plan


def detect_backend(backend, *, version):
    if backend is BACKENDS[hypr_rdp.BACKEND] and shutil.which(PACKAGED_ENGINE.command):
        backend = PACKAGED_ENGINE
    installed = rdp_qualification.detect(backend, version=version)
    return {"command_available": bool(shutil.which(backend.command)),
            "installed": installed | {"command": backend.command}}


def hypr_review(values, detected, command_available):
    candidate = hypr_rdp.review(values["hypr_rdp"], detected=detected, command_available=command_available,
                               capacity=values["max_connections"], idle_timeout=values["idle_timeout"])
    settings = values.get("enterprise", values.get("workstation"))
    if "multiuser" in values:
        candidate["limits"]["reconnect_seconds"] = values["multiuser"]["disconnected_timeout"]
    elif settings:
        candidate["desktop"] = "same-physical-desktop"
        candidate["blockers"].append("Selective physical console protection and authenticated resume are unqualified")
        candidate["limits"]["reconnect_seconds"] = settings["disconnected_timeout"]
    return candidate


def enterprise_review(values):
    settings = values["enterprise"]
    report = {"status": "BLOCKED", "desktop_mode": settings["desktop_mode"],
              "enable_requested": settings["enable_requested"], "tls_required": True, "nla_required": True,
              "authenticated_routing": "BLOCKED", "active_sessions": None,
              "allowed_ad_group_count": len(settings["allowed_groups"]),
              "authentication": rdp_directory_policy.readiness(settings["authentication"])}
    if "multiuser" in values:
        report["multiuser"] = rdp_multiuser.review(values["multiuser"], values["max_connections"])
    return report


def diagnostics(values=None, *, tls_directory=None):
    collect_versions = values is not None
    values = values if values is not None else defaults()
    candidates = {}
    for key, backend in BACKENDS.items():
        candidates[key] = {
            **detect_backend(backend, version=collect_versions),
            "scope": backend.scope,
            "upstream_ref": backend.upstream_ref,
            "upstream_capabilities": {
                "tls": backend.tls, "nla": backend.nla, "ad_nla": backend.ad_nla,
                "independent_hyprland": backend.independent_hyprland, "drive_server": backend.drive_server,
            },
        }
    selected = values["backend"]
    readiness = production_readiness(values)
    mode = values.get("mode")
    decision = (rdp_qualification.mode_readiness(mode) if mode is not None else
                rdp_qualification.readiness(selected, candidates.get(selected, {}).get("installed", {})))
    report = {
        "activation": "BLOCKED" if readiness["requested"] else "OFF",
        "mode": mode or ("legacy-review" if values["enabled"] else "off"),
        "mode_qualification": {name: rdp_qualification.mode_readiness(name) for name in MODES},
        "delegation_consent_recorded": mode == "compatibility" and values["delegation_consent"] is not None,
        "qualified_backend": decision["ready"],
        "deployment_readiness": decision,
        "production_readiness": readiness,
        "candidates": candidates,
        "authentication": readiness["authentication"]["missing"],
        "group_configured": values["authorization_group"] is not None,
        "tls": "required; material references configured" if values["certificate"] else "required; material not configured",
        "nla": "required; no qualified adapter",
        "ad_credssp_provider": "unavailable; no qualified server integration",
        "drive_redirection": "BLOCKED" if values["devices"]["drive"] else "OFF",
        "session_runtime": "blocked; no qualified session supervisor",
        "native_transport": "experimental; offline peer and channel contexts only",
        "provider_admission": "implemented; offline Unix socketpair tests only",
        "session_limits": {"sessions": values["max_connections"], "timeout_seconds": values["idle_timeout"]},
        "requested_channels": [channel for channel in CHANNEL_CAPABILITIES if values["devices"][channel]],
        "fuse_helper_available": bool(shutil.which("fusermount3")),
        "nautilus_available": bool(shutil.which("nautilus")),
        "hyprland_available": bool(shutil.which("Hyprland")),
        "audit": "policy metadata covered by existing managed configuration controls; no live RDP events",
        "service": "unmanaged; no service probe executed",
        "native_review": {
            "service": "NOT_CONFIGURED",
            "listener": {"status": "DISABLED", "port": values["port"], "source_count": len(values["sources"])},
            "authentication": {"status": "BLOCKED", "mode": mode or "legacy-review"},
            "certificate": "BLOCKED" if values["certificate"] else "NOT_CONFIGURED",
            "sessions": {"status": "BLOCKED", "list_available": False, "disconnect_available": False,
                         "active": None, "termination_available": False},
            "policy": "AVAILABLE",
            "clipboard": "DISABLED",
            "drives": "DISABLED",
            "display": {"status": "EXPERIMENTAL", "laboratory_profiles": ["1024x768", "1280x720"]},
            "performance": "NOT_CONFIGURED",
            "diagnostics": "AVAILABLE",
            "deployment": "BLOCKED",
        },
    }
    if selected == hypr_rdp.BACKEND and "hypr_rdp" in values:
        detection = candidates[selected]
        workstation = rdp_workstation_policy.review(values, tls_directory=tls_directory)
        if values.get("enterprise", {}).get("desktop_mode") != "multiuser":
            report["workstation"] = workstation
        report["hypr_rdp"] = hypr_review(values, detection["installed"], detection["command_available"])
        report["deployment_readiness"] = decision | {
            "ready": False, "reasons": decision["reasons"] + report["hypr_rdp"]["blockers"],
        }
        report["qualified_backend"] = False
        report["native_review"]["certificate"] = workstation["tls"]["readiness"]["state"]
        report["native_review"]["clipboard"] = "BLOCKED"
        report["native_review"]["display"] = {"status": "EXPERIMENTAL",
                                             "laboratory_profiles": list(hypr_rdp.RESOLUTIONS)}
        if "enterprise" in values:
            report["enterprise"] = enterprise_review(values)
            report["enterprise"]["tls"] = workstation["tls"]
    return report
