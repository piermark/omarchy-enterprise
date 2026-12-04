# SPDX-License-Identifier: MIT
"""Offline hypr-rdp options and synthetic Session Broker integration."""

from dataclasses import asdict
import json
import shutil
import time
from typing import Protocol

from .remote_broker_model import Broker
from .remote_session_model import ResourcePolicy, ResourceUsage, Session
from .rdp_encoders import host_capabilities
from .rdp_graphics import MAX_BITRATE, METRICS, RESOLUTIONS, Size, TARGETS


BACKEND = "hypr-rdp"
UPSTREAM_REVISION = "42a80054635d32edbdf485f6f3dc8b2df6cd05d8"
IRONRDP_REVISION = "a6ed971711d392f3446d7bae2b634e24577c2c12"
PRODUCTION_PORT = 3389
LAB_PORT = 13389
AD_RDP_AUTHENTICATION = "BLOCKED"
CHOICES = {
    "capture_mode": ("wlr", "ext"),
    "h264_backend": ("auto", "software", "vaapi"),
    "keyboard_layout_policy": ("compositor", "client"),
    "audio_mode": ("off", "redirect", "mirror"),
    "clipboard": ("off", "bidirectional"),
    "file_transfer_mode": ("off", "to-client", "to-server", "both"),
    "profile": tuple(TARGETS),
    "codec": ("avc420", "avc444"),
}
DEFAULT_LIMITS = {"per_owner": 1, "memory_bytes": 1024**3, "cpu_usec": 3600 * 10**6,
                  "disk_bytes": 2 * 1024**3}


def validate(document, *, capacity, idle_timeout):
    """Normalize the hypr-rdp section of an Enterprise review policy."""
    settings = {key: choices[0] for key, choices in CHOICES.items()}
    settings.update(profile="balanced", resolution=TARGETS["balanced"][0], dynamic_resolution=False,
                    maximum_resolution="3840x2160", scale=1.0, fps=None, bitrate=None, quality=23,
                    reconnect_seconds=0, resources=DEFAULT_LIMITS.copy())
    if not isinstance(document, dict) or document.keys() - settings.keys():
        raise ValueError("Invalid hypr-rdp settings")
    settings.update(document)
    for key, choices in CHOICES.items():
        if settings[key] not in choices:
            raise ValueError(f"Invalid hypr-rdp {key}")
    target, _, _, _ = TARGETS[settings["profile"]]
    if "resolution" not in document:
        settings["resolution"] = target
    resolution = settings["resolution"]
    dynamic = settings["dynamic_resolution"]
    if type(dynamic) is not bool or dynamic != (resolution is None):
        raise ValueError("Select a fixed resolution or set resolution to null for dynamic resizing")
    maximum = Size.parse(settings["maximum_resolution"])
    settings["maximum_resolution"] = str(maximum)
    if resolution is not None:
        fixed = Size.parse(resolution)
        if not fixed.within(maximum):
            raise ValueError("Fixed resolution exceeds the configured maximum")
        settings["resolution"] = str(fixed)
    scale = settings["scale"]
    if type(scale) not in (int, float) or not 1 <= scale <= 3 or scale * 4 % 1:
        raise ValueError("Select HiDPI scale from 1 to 3 in quarter increments")
    settings["scale"] = float(scale)
    initial_geometry(settings)
    for key, lower, upper in (("fps", 1, 60), ("bitrate", 100_000, MAX_BITRATE), ("quality", 0, 51)):
        if (value := settings[key]) is not None or key == "quality":
            if type(value) is not int or not lower <= value <= upper:
                raise ValueError(f"Invalid hypr-rdp {key}")
    if settings["codec"] == "avc444" and settings["h264_backend"] == "vaapi":
        raise ValueError("Experimental AVC444 requires a software-capable encoder")
    seconds = settings["reconnect_seconds"]
    if type(seconds) is not int or not 0 <= seconds <= 300:
        raise ValueError("Invalid hypr-rdp reconnect window")
    if settings["clipboard"] == "off" and settings["file_transfer_mode"] != "off":
        raise ValueError("Clipboard file transfer requires bidirectional clipboard")
    limits = settings["resources"]
    if not isinstance(limits, dict) or limits.keys() - DEFAULT_LIMITS.keys():
        raise ValueError("Invalid hypr-rdp resource limits")
    limits = DEFAULT_LIMITS | limits
    if any(type(value) is not int for value in limits.values()) or limits["per_owner"] > capacity:
        raise ValueError("hypr-rdp requires numeric quotas within the total session limit")
    ResourcePolicy(idle_seconds=idle_timeout, **limits)
    settings["resources"] = limits
    return settings


def initial_geometry(settings):
    """Choose a bounded startup mode with integral Hyprland logical dimensions."""
    maximum = Size.parse(settings["maximum_resolution"])
    target = settings["resolution"] or TARGETS[settings["profile"]][0]
    candidates = (target,) if settings["resolution"] else (target, *reversed(RESOLUTIONS))
    for candidate in candidates:
        size = Size.parse(candidate)
        units = int(settings["scale"] * 4)
        if size.within(maximum) and size.width * 4 % units == size.height * 4 % units == 0:
            return size
    if settings["dynamic_resolution"]:
        # Hyprland needs integral logical sizes and H.264 requires even pixels.
        step = next(step for step in range(2, 26, 2) if step * 4 % units == 0)
        width, height = maximum.width // step * step, maximum.height // step * step
        if width >= 320 and height >= 200:
            return Size(width, height)
    raise ValueError("Resolution and HiDPI scale must yield an integral logical output")


def upstream_options(settings):
    """Map Enterprise settings to upstream TOML keys for review and mock startup."""
    _, fps, bitrate, frames = TARGETS[settings["profile"]]
    options = {key: settings[key] for key in ("capture_mode", "h264_backend",
               "keyboard_layout_policy", "audio_mode", "file_transfer_mode")}
    options.update(egfx_codec=settings["codec"], fps=settings["fps"] or fps, bitrate=settings["bitrate"] or bitrate,
                   quality=settings["quality"], scale=settings["scale"], max_frames_in_flight=frames)
    if not settings["dynamic_resolution"]:
        options["resolution"] = settings["resolution"]
    return options


def managed_options(settings):
    """Render options for the pinned Enterprise overlay, with no listener or credentials."""
    options = upstream_options(settings)
    options.update(headless_max_resolution=settings["maximum_resolution"],
                   clipboard_enabled=settings["clipboard"] == "bidirectional")
    if settings["dynamic_resolution"]:
        options["headless_startup_resolution"] = str(initial_geometry(settings))
    return options


def managed_toml(settings):
    values = managed_options(settings)
    return "# Graphics and channel policy for the Enterprise hypr-rdp overlay.\n" + "".join(
        f"{key} = {json.dumps(value)}\n" for key, value in values.items())


def deployment_tls(store, **kwargs):
    """Map a Phase 24 PEM bundle to the published hypr-rdp cert/key options."""
    material = store.deployment_material(**kwargs)
    if material["state"] == "READY":
        # IronRDP's PEM readers select certificates and keys independently.
        material["upstream_options"] = {"cert": str(store.bundle), "key": str(store.bundle)}
    return material


def review(settings, *, detected, command_available, capacity, idle_timeout):
    """Expose requested settings and qualification evidence without launching anything."""
    blockers = ["AD authentication with mandatory NLA and verified TLS is unqualified",
                "Upstream initializes display and virtual input before listener admission",
                "Managed headless graphics await isolated mstsc acceptance",
                "OS user ownership, private compositor and GPU isolation, quotas and admission are unqualified"]
    if settings["clipboard"] == "off":
        blockers.append("The unmodified reference always registers text and image clipboard")
    if settings["dynamic_resolution"]:
        blockers.append("The unmodified reference's initial headless size lacks Enterprise bounds")
    return {
        "status": "BLOCKED",
        "AD_RDP_AUTHENTICATION": AD_RDP_AUTHENTICATION,
        "blockers": blockers,
        "discovery": {"command_available": command_available, "target_revision": UPSTREAM_REVISION,
                      "ironrdp_revision": IRONRDP_REVISION, **detected},
        "ports": {"production": PRODUCTION_PORT, "laboratory": LAB_PORT},
        "desktop": "independent-headless",
        "graphics": {"hardware_acceleration": "NOT_TESTED", "encoding": settings["h264_backend"],
                     "hardware_encoding": "DISABLED" if settings["h264_backend"] == "software" else "NOT_TESTED",
                     "hyprland_available": bool(shutil.which("Hyprland")),
                     "dynamic_resolution": settings["dynamic_resolution"], "capabilities": host_capabilities(),
                     "maximum_resolution": settings["maximum_resolution"], "startup_resolution": str(initial_geometry(settings)),
                     "metrics": METRICS.copy(), "metric_status": "UNAVAILABLE",
                     "lab_telemetry": {"trace_target": "oe_rdp_graphics",
                                       "samples": ["acknowledged_fps", "acknowledgement_ms"]}},
        "channels": {"audio": settings["audio_mode"], "clipboard": settings["clipboard"],
                     "clipboard_disable_supported": False, "files": settings["file_transfer_mode"],
                     "device_redirection": "DISABLED",
                     "capabilities": {"clipboard_text": "IMPLEMENTED", "clipboard_images": "IMPLEMENTED",
                                      "file_transfer": "UPSTREAM", "audio_playback": "UPSTREAM",
                                      **dict.fromkeys(("microphone", "drives", "printer", "smart_card"), "UNAVAILABLE")},
                     "clipboard_formats_independent": False},
        "limits": {"sessions": capacity, "reconnect_seconds": settings["reconnect_seconds"],
                   **asdict(ResourcePolicy(idle_seconds=idle_timeout, **settings["resources"]))},
        "profile": settings["profile"],
        "upstream_options": upstream_options(settings),
        "managed_options": managed_options(settings),
    }


class FixtureProcesses(Protocol):
    """Mock compositor and server pair scoped to a synthetic owner and session ID."""

    def start(self, session: Session, options: dict) -> None: ...
    def running(self, session: Session) -> bool: ...
    def usage(self, session: Session) -> ResourceUsage: ...
    def release_input(self, session: Session) -> None: ...

    # Both operations are retryable, including after a partially failed start.
    def stop(self, session: Session, *, grace_seconds: int) -> None: ...
    def cleanup(self, session: Session) -> None: ...


class SyntheticBackend:
    """Exercise management of a private compositor and its server via mocks."""

    def __init__(self, processes: FixtureProcesses, options):
        self._processes = processes
        self._options = options
        self._running = {}

    def start(self, session):
        self._processes.start(session, self._options.copy())
        if not self._processes.running(session):
            raise RuntimeError("Synthetic desktop failed to start")
        self._running[session.identifier] = session

    def release_input(self, session):
        self._processes.release_input(session)

    def stop(self, session):
        self._running.pop(session.identifier, None)
        self._processes.stop(session, grace_seconds=10)
        self._processes.cleanup(session)

    def supervise(self, broker):
        """Check child health and reap expired leases in the broker's event loop."""
        broker.expire()
        for session in tuple(self._running.values()):
            try:
                if self._processes.running(session):
                    broker.account_usage(session.owner, session.identifier, self._processes.usage(session))
                    continue
            except Exception:
                if session.identifier not in self._running:
                    continue  # The quota check already initiated cleanup.
            try:
                broker.backend_failed(session.owner, session.identifier)
            except Exception:
                continue  # Cleanup pending remains visible in the broker.


class SyntheticBroker(Broker):
    """Run the existing broker policies against the hypr-rdp process fixture."""

    def __init__(self, processes: FixtureProcesses, bindings, roles, settings, *,
                 capacity, idle_timeout, clock=time.monotonic):
        settings = validate(settings, capacity=capacity, idle_timeout=idle_timeout)
        self._process_backend = SyntheticBackend(processes, upstream_options(settings))
        super().__init__(self._process_backend, bindings, roles, capacity=capacity, clock=clock,
                         resources=ResourcePolicy(idle_seconds=idle_timeout, **settings["resources"]),
                         reconnect_seconds=settings["reconnect_seconds"])

    def supervise(self):
        self._process_backend.supervise(self)
