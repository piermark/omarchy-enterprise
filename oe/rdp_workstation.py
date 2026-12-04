# SPDX-License-Identifier: MIT
"""One physical desktop and at most one broker attachment per workstation."""

from collections import deque
from dataclasses import dataclass, replace
from threading import Lock
import time

from .rdp_handover import Desktop, Handover
from .remote_broker_model import Broker
from .remote_session_model import ResourcePolicy, ResourceUsage, Session, SessionState


DISCONNECT_POLICIES = ("retain", "local-resume")


class StartupRequired(PermissionError):
    """Authorized request requires a future physical-seat login."""

    plan = "AUTHORIZED_PHYSICAL_SEAT_START_REQUIRED"


@dataclass(frozen=True)
class LifecycleEvent:
    identifier: int
    state: SessionState
    reason: str


class WorkstationSessions:
    """Transactional remote lease for a supervisor-observed, already running desktop."""

    def __init__(self, backend, capacity, *, reconnect_seconds, resources, clock, disconnect_policy="retain"):
        if (type(capacity) is not int or capacity != 1
                or type(resources) is not ResourcePolicy or resources.per_owner != 1
                or type(reconnect_seconds) is not int or not 1 <= reconnect_seconds <= 86400
                or disconnect_policy not in DISCONNECT_POLICIES):
            raise ValueError("Expected one owner and a bounded disconnected timeout")
        self._seat = backend
        self._clock = clock
        self._resources = resources
        self._retention = reconnect_seconds
        self._disconnect_policy = disconnect_policy
        self._lock = Lock()
        self._session = None
        self._handover = None
        self._next = 1
        self._idle_until = None
        self._cpu = None
        self._events = deque(maxlen=256)

    @property
    def events(self):
        with self._lock:
            return tuple(self._events)

    @property
    def active(self):
        with self._lock:
            return () if self._session is None else (self._session,)

    def _record(self, state, reason, **changes):
        self._session = replace(self._session, state=state, **changes)
        self._events.append(LifecycleEvent(self._session.identifier, state, reason))
        return self._session

    def _lookup(self, owner, identifier):
        session = self._session
        if session is None or session.owner != owner or type(identifier) is not int or session.identifier != identifier:
            raise LookupError("Workstation session unavailable")
        return session

    def create(self, owner):
        with self._lock:
            if self._session and self._session.state in {SessionState.DISCONNECTED, SessionState.LOCAL_RESUME_REQUIRED}:
                self._advance()
            if self._session is not None:
                raise PermissionError("Workstation seat is already reserved")
            desktop = self._seat.observe()
            if desktop is None:
                raise StartupRequired("Authorized physical-seat login support is required")
            if type(desktop) is not Desktop or desktop.owner != owner or not desktop.instance:
                raise PermissionError("Workstation seat belongs to a different owner")
            if self._seat.supports_selective_handover() is not True:
                raise PermissionError("Selective console protection is blocked")
            self._handover = Handover(self._seat, desktop)
            self._session = Session(self._next, owner)
            self._next += 1
            return self._attach("initial-handover")

    def _attach(self, reason):
        self._record(SessionState.STARTING, reason, reconnect_until=None)
        try:
            self._handover.attach()
        except BaseException:
            self._drain("handover-failed", retain=False)
            raise
        self._mark_activity()
        self._cpu = None
        return self._record(SessionState.CONNECTED, "attached", attachment=self._session.attachment + 1)

    def _mark_activity(self):
        seconds = self._resources.idle_seconds
        self._idle_until = self._clock() + seconds if seconds else None

    def _drain(self, reason, *, retain):
        self._idle_until = None
        deadline = self._clock() + self._retention if retain and self._disconnect_policy == "retain" else None
        self._record(SessionState.TERMINATING, reason, reconnect_until=deadline)
        return self._recover()

    def _recover(self):
        try:
            self._handover.stop_agent()
            if self._handover.retired():
                return self._release("desktop-retired")
            if self._handover.local_resume():
                return self._release("authenticated-local-resume")
            self._handover.retain_protection()
        except Exception:
            return self._record(SessionState.FAILED, "cleanup-pending")
        until = self._session.reconnect_until
        if until is not None and self._clock() < until:
            return self._record(SessionState.DISCONNECTED, "agent-detached")
        return self._record(SessionState.LOCAL_RESUME_REQUIRED, "agent-detached", reconnect_until=None)

    def _release(self, reason):
        ended = self._record(SessionState.TERMINATED, reason, reconnect_until=None)
        self._session = self._handover = None
        return ended

    def reconnect(self, owner, identifier):
        with self._lock:
            self._advance()
            session = self._lookup(owner, identifier)
            if session.state != SessionState.DISCONNECTED:
                raise PermissionError("Workstation reconnect window is unavailable")
            return self._attach("remote-reconnect")

    def require_attachment(self, owner, identifier, attachment):
        with self._lock:
            return self._require_attachment(owner, identifier, attachment)

    def _check_attachment(self, owner, identifier, attachment):
        session = self._lookup(owner, identifier)
        if session.state != SessionState.CONNECTED or type(attachment) is not int or session.attachment != attachment:
            raise ValueError("Attachment is no longer active")
        return session

    def _require_attachment(self, owner, identifier, attachment):
        session = self._check_attachment(owner, identifier, attachment)
        self._advance()
        if self._session is not session:
            raise ValueError("Attachment is no longer active")
        return session

    def activity(self, owner, identifier, attachment):
        with self._lock:
            session = self._require_attachment(owner, identifier, attachment)
            self._mark_activity()
            return session

    def disconnect(self, owner, identifier, attachment, *, reason="transport-disconnected"):
        with self._lock:
            self._check_attachment(owner, identifier, attachment)
            return self._drain(reason, retain=True)

    def terminate(self, owner, identifier):
        with self._lock:
            self._lookup(owner, identifier)
            return self._drain("remote-access-ended", retain=False)

    def fail(self, owner, identifier, attachment):
        with self._lock:
            self._check_attachment(owner, identifier, attachment)
            return self._drain("agent-failed", retain=True)

    def account_usage(self, owner, identifier, usage, attachment):
        with self._lock:
            self._require_attachment(owner, identifier, attachment)
            return self._account(usage)

    def _account(self, usage):
        if type(usage) is not ResourceUsage or (self._cpu is not None and usage.cpu_usec < self._cpu):
            return self._drain("invalid-resource-sample", retain=False)
        self._cpu = usage.cpu_usec
        for field in ("memory_bytes", "cpu_usec", "disk_bytes"):
            limit = getattr(self._resources, field)
            if limit is not None and getattr(usage, field) > limit:
                return self._drain("resource-limit", retain=False)
        return self._session

    def expire(self):
        with self._lock:
            self._advance()

    def _advance(self):
        session = self._session
        if session is None:
            return
        if session.state in {SessionState.TERMINATING, SessionState.FAILED}:
            self._recover()
        elif session.state == SessionState.CONNECTED:
            try:
                healthy = self._handover.healthy()
            except Exception:
                healthy = False
            if not healthy:
                self._drain("agent-or-protection-lost", retain=True)
            elif self._idle_until is not None and self._clock() >= self._idle_until:
                self._drain("idle-timeout", retain=True)
        else:
            try:
                if self._handover.retired():
                    self._release("desktop-retired")
                    return
                if self._handover.local_resume():
                    self._release("authenticated-local-resume")
                    return
                protected = self._handover.protected()
            except Exception:
                protected = False
            if not protected:
                self._drain("disconnected-protection-lost", retain=False)
            elif session.reconnect_until is not None and self._clock() >= session.reconnect_until:
                self._record(SessionState.LOCAL_RESUME_REQUIRED, "disconnected-timeout", reconnect_until=None)

    def supervise(self):
        with self._lock:
            self._advance()
            if self._session is not None and self._session.state == SessionState.CONNECTED:
                try:
                    usage = self._seat.agent_usage(self._handover.desktop)
                except Exception:
                    usage = None
                self._account(usage)


class WorkstationBroker(Broker):
    """Reuse the existing SID-to-UID admission gate and broker lease API."""

    _session_model = WorkstationSessions

    def __init__(self, seat, bindings, roles, *, idle_seconds=900, disconnected_seconds=900,
                 resources=None, clock=time.monotonic, disconnect_policy="retain", directory_admission=None):
        resources = (ResourcePolicy(idle_seconds=idle_seconds) if resources is None
                     else replace(resources, idle_seconds=idle_seconds))
        super().__init__(seat, bindings, roles, capacity=1, reconnect_seconds=disconnected_seconds,
                         resources=resources, clock=clock, directory_admission=directory_admission,
                         session_options={"disconnect_policy": disconnect_policy})

    def authorize_agent(self, lease):
        """Check the current remote attachment without resetting its idle deadline."""
        self._require_lease(lease)
        return True

    def transport_failed(self, lease):
        with self._lock:
            self._require_lease(lease)
            return self._sessions.disconnect(lease.owner, lease.identifier, lease.attachment,
                                             reason="transport-failed")

    def backend_failed(self, owner, identifier, *, attachment=None):
        with self._lock:
            return self._sessions.fail(owner, identifier, attachment)

    def account_usage(self, owner, identifier, usage, *, attachment=None):
        with self._lock:
            return self._sessions.account_usage(owner, identifier, usage, attachment)

    def supervise(self):
        with self._lock:
            self._sessions.supervise()
