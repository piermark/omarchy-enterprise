# SPDX-License-Identifier: MIT
"""Credential-free multiuser admission and private session supervisor contracts."""

from dataclasses import dataclass
from pathlib import PurePosixPath
import time
from typing import Protocol

from . import hypr_rdp
from .remote_broker_model import Broker
from .remote_session_model import ResourcePolicy, Session
from .rdp_graphics import Size


CAPACITIES = (2, 4, 8)
MIB = 1024**2
DEFAULTS = {"memory_budget_mib": 4096, "memory_per_session_mib": 1024,
            "cpu_budget_percent": 200, "cpu_per_session_percent": 100,
            "disconnected_timeout": 900}


def validate(document, capacity):
    if (type(capacity) is not int or capacity not in CAPACITIES
            or not isinstance(document, dict) or document.keys() - DEFAULTS.keys()):
        raise ValueError("Multiuser planning requires a capacity of two, four or eight")
    values = DEFAULTS | document
    for field, lower, upper in (("memory_budget_mib", 256, 2**30), ("memory_per_session_mib", 256, 2**30),
                                ("cpu_budget_percent", 1, 100_000), ("cpu_per_session_percent", 1, 100_000),
                                ("disconnected_timeout", 1, 86_400)):
        value = values[field]
        if type(value) is not int or not lower <= value <= upper:
            raise ValueError(f"Invalid multiuser {field}")
    if slots(values) == 0:
        raise ValueError("Multiuser budgets must admit at least one session")
    return values


def slots(settings):
    return min(settings["memory_budget_mib"] // settings["memory_per_session_mib"],
               settings["cpu_budget_percent"] // settings["cpu_per_session_percent"])


@dataclass(frozen=True)
class SessionEnvironment:
    """Locations assigned by a trusted user-session manager after ownership checks."""

    runtime: PurePosixPath
    home: PurePosixPath
    wayland_socket: PurePosixPath
    audio_socket: PurePosixPath
    clipboard_scope: str
    memory_max: int
    cpu_quota_percent: int


class Supervisor(hypr_rdp.FixtureProcesses, Protocol):
    """Fixture stand-in for a scoped systemd user manager and per-user compositor."""

    def allocate(self, session: Session, environment: SessionEnvironment) -> None: ...


class PrivateSessions(hypr_rdp.SyntheticBackend):
    def __init__(self, processes: Supervisor, settings, graphics):
        super().__init__(processes, {})
        self._settings = settings
        self._graphics = graphics
        self._starting = {}

    def prepare(self, owner, size):
        if size is not None and (not self._graphics["dynamic_resolution"]
                                 or type(size) is not Size):
            raise ValueError("Client resolution requires an automatic display policy")
        options = hypr_rdp.managed_options(self._graphics)
        if size is not None:
            bounded = hypr_rdp.initial_geometry(self._graphics | {"resolution": str(size),
                                                                "dynamic_resolution": False})
            options["headless_startup_resolution"] = str(bounded)
        self._starting[owner] = options

    def forget(self, owner):
        self._starting.pop(owner, None)

    def start(self, session):
        # Pure fixture paths. A real user manager must prove UID ownership before launch.
        root = PurePosixPath("/fixture")
        runtime = root / "run" / session.owner / str(session.identifier)
        environment = SessionEnvironment(
            runtime, root / "home" / session.owner, runtime / "wayland-0",
            runtime / "pipewire-0", f"fixture-{session.identifier}",
            self._settings["memory_per_session_mib"] * MIB, self._settings["cpu_per_session_percent"],
        )
        self._processes.allocate(session, environment)
        self._processes.start(session, self._starting[session.owner].copy())
        if not self._processes.running(session):
            raise RuntimeError("Synthetic desktop failed to start")
        self._running[session.identifier] = session


class MultiuserBroker(Broker):
    """Use the existing leases and authorization with a resource-aware mock supervisor."""

    def __init__(self, processes: Supervisor, bindings, roles, values, *, clock=time.monotonic,
                 directory_admission=None):
        enterprise = values.get("enterprise", {})
        if (directory_admission is not None and
                (enterprise.get("desktop_mode") != "multiuser" or not enterprise.get("enable_requested")
                 or enterprise.get("authentication") != "active-directory")):
            raise PermissionError("Directory admission requires an explicit multiuser AD policy")
        capacity = values["max_connections"]
        settings = validate(values["multiuser"], capacity)
        graphics = hypr_rdp.validate(values["hypr_rdp"], capacity=capacity, idle_timeout=values["idle_timeout"])
        self._admission_slots = slots(settings)
        self._backend = PrivateSessions(processes, settings, graphics)
        super().__init__(self._backend, bindings, roles, capacity=capacity, clock=clock,
                         directory_admission=directory_admission,
                         reconnect_seconds=settings["disconnected_timeout"],
                         resources=ResourcePolicy(
                             idle_seconds=values["idle_timeout"], per_owner=1,
                             memory_bytes=settings["memory_per_session_mib"] * MIB,
                             cpu_usec=graphics["resources"]["cpu_usec"], disk_bytes=graphics["resources"]["disk_bytes"],
                         ))

    def open(self, logon, *, size=None):
        with self._decision("open", logon, self._roles.login) as owner:
            self.expire()
            if len(self._sessions.active) >= self._admission_slots:
                raise ValueError("CPU or memory admission budget exhausted")
            self._backend.prepare(owner, size)
            try:
                return self._sessions.create(owner)
            finally:
                self._backend.forget(owner)

    def supervise(self):
        with self._lock:
            self._sessions.retry_cleanup()
            self._backend.supervise(self)


def review(settings, capacity):
    return {"status": "BLOCKED", "routing": "BLOCKED", "live_sessions": None,
            "isolation": "OPERATOR_REQUIRED", "gpu_session_capacity": None,
            "requested_capacity": capacity, "budgeted_capacity": min(capacity, slots(settings)), **settings}
