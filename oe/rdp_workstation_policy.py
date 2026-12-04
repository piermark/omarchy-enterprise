# SPDX-License-Identifier: MIT
"""Offline workstation policy and the synthetic broker/agent entry points."""

from dataclasses import asdict

from . import hypr_rdp
from .rdp_encoders import encoder_factory
from .rdp_graphics import GraphicalAgent, Size
from .rdp_tls import CertificateStore, Identity, MODES
from .rdp_workstation import DISCONNECT_POLICIES, WorkstationBroker
from .remote_session_model import ResourcePolicy


def validate(document):
    defaults = {"enable_requested": False, "disconnected_timeout": 900, "disconnect_policy": "retain", "tls": None}
    if not isinstance(document, dict) or document.keys() - defaults.keys():
        raise ValueError("Invalid workstation controls")
    values = defaults | document
    seconds = values["disconnected_timeout"]
    if type(values["enable_requested"]) is not bool or type(seconds) is not int or not 1 <= seconds <= 86400:
        raise ValueError("Expected a Boolean enable request and a bounded disconnected timeout")
    if values["disconnect_policy"] not in DISCONNECT_POLICIES:
        raise ValueError("Invalid workstation disconnect policy")
    tls = values["tls"]
    if tls is not None:
        defaults = {"mode": "automatic", "fqdn": None, "hostname": None, "ip_sans": [], "renew_days": 30}
        if not isinstance(tls, dict) or tls.keys() - defaults.keys():
            raise ValueError("Invalid workstation TLS settings")
        tls = defaults | tls
        identity = Identity(tls["fqdn"], tls["hostname"], tls["ip_sans"])
        if tls["mode"] not in MODES or type(tls["renew_days"]) is not int or not 1 <= tls["renew_days"] < 90:
            raise ValueError("Invalid workstation TLS lifecycle policy")
        values["tls"] = tls | asdict(identity) | {"ip_sans": list(identity.ip_sans)}
    return values


def review(values, *, tls_directory=None):
    settings = values.get("enterprise", values.get("workstation", validate({})))
    tls = settings["tls"]
    readiness = {"state": "NOT_CONFIGURED" if tls is None else "NOT_TESTED",
                 "material_ready": False, "client_trust": "UNVERIFIED"}
    if tls is not None and tls_directory is not None:
        try:
            readiness = asdict(certificate_store(settings, tls_directory).plan())
        except FileNotFoundError:
            readiness["state"] = "MISSING_STORE"
        except (OSError, ValueError):
            readiness["state"] = "UNSAFE"
    return {
        "status": "BLOCKED", "enable_requested": settings["enable_requested"],
        "session_model": "same-physical-desktop", "interactive_owners": 1,
        "different_user": "deny", "local_resume": "authenticated",
        "idle_timeout": values["idle_timeout"], "disconnected_timeout": settings["disconnected_timeout"],
        "disconnect_policy": settings["disconnect_policy"],
        "console_handover": "BLOCKED", "physical_seat_startup": "BLOCKED",
        "authorization_group_configured": bool(values["authorization_group"] or settings.get("allowed_groups")),
        "ports": {"production": hypr_rdp.PRODUCTION_PORT, "laboratory": hypr_rdp.LAB_PORT},
        "tls": {"mode": tls["mode"] if tls else "automatic",
                "identity_configured": tls is not None, "readiness": readiness,
                "approved_ip_san_count": len(tls["ip_sans"]) if tls else 0,
                "client_trust": "UNVERIFIED"},
        "channel_policy": "disabled", "lease_model": "PASS_SYNTHETIC",
        "event_sink": "in-memory", "deployment": "dry-run",
    }


def certificate_store(settings, directory):
    tls = settings["tls"]
    if tls is None:
        raise ValueError("Configure workstation TLS identity")
    return CertificateStore(directory, Identity(tls["fqdn"], tls["hostname"], tls["ip_sans"]),
                            mode=tls["mode"], renew_days=tls["renew_days"])


def fixture_broker(values, seat, bindings, roles, **kwargs):
    settings = values.get("enterprise", values.get("workstation", {}))
    if not settings.get("enable_requested") or settings.get("desktop_mode") == "multiuser":
        raise PermissionError("Workstation RDP is disabled by policy")
    if kwargs.get("directory_admission") is not None and settings.get("authentication") == "standalone":
        raise PermissionError("Directory admission requires an AD policy")
    return WorkstationBroker(seat, bindings, roles, idle_seconds=values["idle_timeout"],
                             disconnected_seconds=settings["disconnected_timeout"],
                             disconnect_policy=settings.get("disconnect_policy", "retain"),
                             resources=ResourcePolicy(**values["hypr_rdp"]["resources"]), **kwargs)


def fixture_agent(values, *, broker, lease, capture, input_sink, library=None, render_node=None):
    settings = values["hypr_rdp"]
    lifecycle = values.get("enterprise", values.get("workstation", {}))
    if not lifecycle.get("enable_requested") or lifecycle.get("desktop_mode") == "multiuser":
        raise PermissionError("Workstation RDP is disabled by policy")
    options = hypr_rdp.upstream_options(settings)
    if options["egfx_codec"] != "avc420":
        raise ValueError("The workstation fixture supports AVC420 only")
    return GraphicalAgent(authorize=lambda: broker.authorize_agent(lease),
                          on_input=lambda: broker.activity(lease), capture=capture, input_sink=input_sink,
                          encoder_factory=encoder_factory(settings["h264_backend"], library=library,
                                                          render_node=render_node, bitrate=options["bitrate"],
                                                          fps=options["fps"]),
                          size=hypr_rdp.initial_geometry(settings), dynamic_resize=settings["dynamic_resolution"],
                          maximum=Size.parse(settings["maximum_resolution"]), queue_limit=options["max_frames_in_flight"])
