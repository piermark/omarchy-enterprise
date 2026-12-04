# SPDX-License-Identifier: MIT
"""Single-writer session lifecycle for synthetic principals and mock backends."""
from collections import deque
from dataclasses import dataclass, replace
from enum import StrEnum
import re
import time
from typing import Protocol


class SessionState(StrEnum):
    CREATED = "CREATED"
    STARTING = "STARTING"
    READY = "READY"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    LOCAL_RESUME_REQUIRED = "LOCAL_RESUME_REQUIRED"
    TERMINATING = "TERMINATING"
    TERMINATED = "TERMINATED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Session:
    identifier: int
    owner: str
    state: SessionState = SessionState.CREATED
    attachment: int = 0
    reconnect_until: float | None = None


@dataclass(frozen=True)
class ResourcePolicy:
    """Limits for the synthetic broker. A live backend must also enforce OS quotas."""

    per_owner: int = 1
    idle_seconds: int = 0
    memory_bytes: int | None = None
    cpu_usec: int | None = None
    disk_bytes: int | None = None

    def __post_init__(self):
        if (type(self.per_owner) is not int or not 1 <= self.per_owner <= 64
                or type(self.idle_seconds) is not int or not 0 <= self.idle_seconds <= 86400
                or any(item is not None and (type(item) is not int or not 1 <= item < 2**63)
                       for item in (self.memory_bytes, self.cpu_usec, self.disk_bytes))):
            raise ValueError("Invalid synthetic resource policy")


@dataclass(frozen=True)
class ResourceUsage:
    memory_bytes: int
    cpu_usec: int
    disk_bytes: int

    def __post_init__(self):
        if any(type(item) is not int or not 0 <= item < 2**63
               for item in (self.memory_bytes, self.cpu_usec, self.disk_bytes)):
            raise ValueError("Invalid synthetic resource sample")


class Backend(Protocol):
    """Stop must be retryable after partial startup or shutdown."""

    def start(self, session: Session) -> None: ...
    def release_input(self, session: Session) -> None: ...
    def stop(self, session: Session) -> None: ...


class Sessions:
    """Isolated desktop leases with opt-in retention and bounded audit history."""

    def __init__(self, backend: Backend, capacity=8, *, reconnect_seconds=0,
                 resources=ResourcePolicy(), clock=time.monotonic):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("Invalid capacity")
        if type(reconnect_seconds) is not int or not 0 <= reconnect_seconds <= 86400:
            raise ValueError("Invalid reconnect window")
        if type(resources) is not ResourcePolicy:
            raise ValueError("Expected a synthetic resource policy")
        self._backend = backend
        self._capacity = capacity
        self._reconnect_seconds = reconnect_seconds
        self._resources = resources
        self._clock = clock
        self._next = 1
        self._sessions = {}
        self._idle_until = {}
        self._usage = {}
        self._events = deque(maxlen=256)

    @property
    def events(self):
        return tuple(self._events)

    @property
    def active(self):
        """Return the immutable descriptors that occupy a quota slot."""
        return tuple(self._sessions.values())

    def create(self, owner):
        """Drive a synchronous mock startup through its first attachment."""
        session = self.reserve(owner)
        self.start(owner, session.identifier)
        self.mark_ready(owner, session.identifier)
        return self.connect(owner, session.identifier)

    def reserve(self, owner):
        if not isinstance(owner, str) or not re.fullmatch(r"synthetic-[a-z0-9-]{1,32}", owner):
            raise ValueError("Expected a synthetic principal")
        if (len(self._sessions) >= self._capacity
                or sum(item.owner == owner for item in self.active) >= self._resources.per_owner):
            raise ValueError("Session limit reached")
        session = Session(self._next, owner)
        self._next += 1
        return self._record(session)

    def lookup(self, owner, identifier):
        if not isinstance(owner, str) or type(identifier) is not int:
            raise LookupError("Session unavailable")
        session = self._sessions.get(identifier)
        if session is None or session.owner != owner:
            raise LookupError("Session unavailable")
        return session

    def start(self, owner, identifier):
        session = self._require(owner, identifier, SessionState.CREATED)
        session = self._record(replace(session, state=SessionState.STARTING))
        try:
            self._backend.start(session)
        except Exception:
            self._stop(session, failed=True)
            raise
        return session

    def mark_ready(self, owner, identifier):
        session = self._require(owner, identifier, SessionState.STARTING)
        return self._record(replace(session, state=SessionState.READY))

    def connect(self, owner, identifier):
        session = self._require(owner, identifier, SessionState.READY)
        return self._attach(session)

    def require_attachment(self, owner, identifier, attachment):
        session = self.lookup(owner, identifier)
        if (session.state != SessionState.CONNECTED or type(attachment) is not int
                or session.attachment != attachment):
            raise ValueError("Attachment is no longer active")
        until = self._idle_until.get(identifier)
        if until is not None and self._clock() >= until:
            self._stop(session)
            raise ValueError("Session inactivity limit reached")
        return session

    def activity(self, owner, identifier, attachment):
        session = self.require_attachment(owner, identifier, attachment)
        if self._resources.idle_seconds:
            self._idle_until[identifier] = self._clock() + self._resources.idle_seconds
        return session

    def account_usage(self, owner, identifier, usage):
        """Accept a sample from the synthetic backend coordinator, with cumulative CPU use."""
        session = self.lookup(owner, identifier)
        previous = self._usage.get(identifier)
        if (session.state not in {SessionState.STARTING, SessionState.READY, SessionState.CONNECTED,
                                  SessionState.DISCONNECTED}
                or type(usage) is not ResourceUsage or (previous and usage.cpu_usec < previous.cpu_usec)):
            raise ValueError("Invalid resource sample for session state")
        self._usage[identifier] = usage
        for field in ("memory_bytes", "cpu_usec", "disk_bytes"):
            maximum = getattr(self._resources, field)
            if maximum is not None and getattr(usage, field) > maximum:
                return self._stop(session, failed=True)
        return session

    def disconnect(self, owner, identifier, attachment):
        session = self.require_attachment(owner, identifier, attachment)
        # Revoke the generation before asking the backend to release held input.
        session = self._record(replace(session, state=SessionState.DISCONNECTED))
        self._idle_until.pop(identifier, None)
        try:
            self._backend.release_input(session)
        except Exception:
            self._stop(session, failed=True)
            raise
        if self._reconnect_seconds == 0:
            return self._stop(session)
        session = replace(session, reconnect_until=self._clock() + self._reconnect_seconds)
        self._sessions[identifier] = session
        return session

    def reconnect(self, owner, identifier):
        session = self._require(owner, identifier, SessionState.DISCONNECTED)
        if session.reconnect_until is None:
            raise ValueError("Session cannot be reattached")
        if self._clock() >= session.reconnect_until:
            self._stop(session)
            raise ValueError("Reconnect window expired")
        return self._attach(session)

    def expire(self):
        """Reap expired retained sessions, leaving failed cleanup visible for retry."""
        now = self._clock()
        for session in tuple(self._sessions.values()):
            deadline = (self._idle_until.get(session.identifier) if session.state == SessionState.CONNECTED
                        else session.reconnect_until)
            if deadline is not None and now >= deadline:
                try:
                    self._stop(session)
                except Exception:
                    # The failed session still consumes its slot and can be terminated again.
                    continue

    def terminate(self, owner, identifier):
        session = self.lookup(owner, identifier)
        if session.state == SessionState.TERMINATING:
            raise ValueError("Session is already terminating")
        return self._stop(session)

    def retry_cleanup(self):
        """Retry failed cleanup while keeping a reserved slot until it succeeds."""
        for session in self.active:
            if session.state == SessionState.FAILED:
                try:
                    self._stop(session, failed=True)
                except Exception:
                    continue

    def fail(self, owner, identifier):
        session = self.lookup(owner, identifier)
        if session.state in (SessionState.TERMINATING, SessionState.FAILED):
            raise ValueError("Session is already stopping")
        return self._stop(session, failed=True)

    def _require(self, owner, identifier, state):
        session = self.lookup(owner, identifier)
        if session.state != state:
            raise ValueError(f"Expected session state {state}")
        return session

    def _attach(self, session):
        if self._resources.idle_seconds:
            self._idle_until[session.identifier] = self._clock() + self._resources.idle_seconds
        return self._record(replace(session, state=SessionState.CONNECTED,
                                    attachment=session.attachment + 1, reconnect_until=None))

    def _stop(self, session, *, failed=False):
        stopping = self._record(replace(session, state=SessionState.TERMINATING, reconnect_until=None))
        self._idle_until.pop(session.identifier, None)
        release_error = None
        if session.state == SessionState.CONNECTED:
            try:
                self._backend.release_input(stopping)
            except Exception as error:
                release_error = error
        try:
            if session.state != SessionState.CREATED:
                self._backend.stop(stopping)
        except Exception:
            self._record(replace(stopping, state=SessionState.FAILED))
            raise
        terminal = SessionState.FAILED if failed or release_error is not None else SessionState.TERMINATED
        result = self._record(replace(stopping, state=terminal))
        del self._sessions[session.identifier]
        self._usage.pop(session.identifier, None)
        if release_error is not None:
            raise release_error
        return result

    def _record(self, session):
        self._sessions[session.identifier] = session
        self._events.append(session)
        return session
