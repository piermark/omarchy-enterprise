# SPDX-License-Identifier: MIT
"""In-memory broker design for synthetic directory claims and mock desktops."""

from collections import deque
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from threading import RLock
import time

from .remote_session_model import Backend, ResourcePolicy, Session, Sessions, SessionState


def _domain_sid(value):
    return (isinstance(value, str) and len(value) <= 52
            and re.fullmatch(r"S-1-5-21(?:-(?:0|[1-9][0-9]{0,9})){4}", value) is not None
            and all(int(part) <= 0xFFFFFFFF for part in value.split("-")[4:]))


@dataclass(frozen=True)
class CredSSPLogon:
    """Evidence a future trusted authentication and directory adapter must supply."""

    account_sid: str
    group_sids: frozenset[str]
    nla_complete: bool
    mechanism: str
    server_identity_verified: bool
    tls_binding_verified: bool
    account_enabled: bool = True


@dataclass(frozen=True)
class LocalAccountLogon:
    """Synthetic evidence from an NLA provider and the separate local account checker."""

    account: str
    groups: frozenset[str]
    nla_complete: bool
    server_identity_verified: bool
    tls_binding_verified: bool
    account_enabled: bool
    pam_account_checked: bool


@dataclass(frozen=True)
class DirectoryRoles:
    login: str
    inspect: str
    terminate: str

    def __post_init__(self):
        groups = (self.login, self.inspect, self.terminate)
        if not all(map(_domain_sid, groups)) or len(set(groups)) != len(groups):
            raise ValueError("Expected distinct group SIDs")


@dataclass(frozen=True)
class ChannelPolicy:
    clipboard_directions: frozenset[str] = frozenset()
    clipboard_bytes: int = 0
    read_only_drives: frozenset[str] = frozenset()

    def __post_init__(self):
        if (type(self.clipboard_directions) is not frozenset
                or not self.clipboard_directions <= {"client-to-session", "session-to-client"}
                or type(self.clipboard_bytes) is not int or not 0 <= self.clipboard_bytes <= 65536
                or bool(self.clipboard_bytes) != bool(self.clipboard_directions)):
            raise ValueError("Invalid fixture clipboard policy")
        if (type(self.read_only_drives) is not frozenset or len(self.read_only_drives) > 16
                or any(not isinstance(drive, str) or not re.fullmatch(r"fixture-[a-z0-9-]{1,32}", drive)
                       for drive in self.read_only_drives)):
            raise ValueError("Invalid fixture drive policy")


@dataclass(frozen=True)
class AuditEvent:
    operation: str
    actor: str | None
    identifier: int | None
    outcome: str


@dataclass(frozen=True)
class SessionRow:
    identifier: int
    owner: str
    state: SessionState


@dataclass(frozen=True)
class Overview:
    """Read-only Control Center data with independent list and terminate grants."""

    rows: tuple[SessionRow, ...]
    capacity: int | None
    can_terminate: bool


class Broker:
    """Single-writer authorization around the session lifecycle model."""

    _session_model = Sessions

    def __init__(self, backend: Backend, bindings: Mapping[str, int], roles: DirectoryRoles, *,
                 capacity=8, channels=ChannelPolicy(), reconnect_seconds=0,
                 resources=ResourcePolicy(), clock=time.monotonic,
                 local_bindings=None, local_login_group=None, fixture_root=None, directory_admission=None,
                 session_options=None):
        if not isinstance(bindings, Mapping):
            raise ValueError("Expected an explicit account-to-UID mapping")
        bindings = dict(bindings)
        if (any(not _domain_sid(sid) or type(uid) is not int or not 1000 <= uid < 2**31
                for sid, uid in bindings.items()) or len(set(bindings.values())) != len(bindings)):
            raise ValueError("Expected one synthetic UID per account SID")
        self._bindings = bindings
        self._owners = {sid: f"synthetic-rdp-{uid}" for sid, uid in bindings.items()}
        self._directory_admission = directory_admission
        self._lock = RLock()
        local = {} if local_bindings is None else dict(local_bindings)
        if (bool(local) != (local_login_group is not None)
                or (local and not self._local_name(local_login_group))
                or any(not self._local_name(name) or type(uid) is not int or not 1000 <= uid < 2**31
                       for name, uid in local.items())
                or len(set(local.values()) | set(bindings.values())) != len(local) + len(bindings)):
            raise ValueError("Expected distinct synthetic local bindings and authorization group")
        self._local_owners = {name: f"synthetic-rdp-{uid}" for name, uid in local.items()}
        self._local_login_group = local_login_group
        self._fixture_root = None
        if fixture_root is not None:
            path = Path(fixture_root)
            if not path.is_absolute() or path.resolve(strict=True) != path:
                raise ValueError("Expected a private canonical fixture directory")
            with self._fixture_directory(path) as root_fd:
                os.mkdir("sessions", mode=0o700, dir_fd=root_fd)
            self._fixture_root = path / "sessions"
        self._roles = roles
        self._channels = channels
        self._capacity = capacity
        self._sessions = self._session_model(backend, capacity, reconnect_seconds=reconnect_seconds,
                                             resources=resources, clock=clock, **(session_options or {}))
        self._audit = deque(maxlen=256)

    @property
    def audit(self):
        with self._lock:
            return tuple(self._audit)

    @property
    def lifecycle(self):
        with self._lock:
            return self._sessions.events

    def open(self, logon):
        with self._decision("open", logon, self._roles.login) as owner:
            return self._sessions.create(owner)

    def reconnect(self, logon, identifier):
        with self._decision("reconnect", logon, self._roles.login, identifier) as owner:
            return self._sessions.reconnect(owner, identifier)

    def disconnect(self, lease):
        with self._lock:
            self._require_lease(lease)
            return self._sessions.disconnect(lease.owner, lease.identifier, lease.attachment)

    def expire(self):
        with self._lock:
            self._sessions.expire()

    def activity(self, lease):
        with self._lock:
            self._require_lease(lease)
            self._sessions.activity(lease.owner, lease.identifier, lease.attachment)

    def account_usage(self, owner, identifier, usage):
        """Private mock-backend entry point. Desktop clients cannot submit metrics."""
        with self._lock:
            return self._sessions.account_usage(owner, identifier, usage)

    def backend_failed(self, owner, identifier):
        """Record a process exit reported by the synthetic supervisor."""
        with self._lock:
            return self._sessions.fail(owner, identifier)

    def overview(self, logon, *, all_sessions=False):
        operation = "inspect-all" if all_sessions else "inspect-own"
        group = self._roles.inspect if all_sessions else self._roles.login
        with self._decision(operation, logon, group) as owner:
            rows = tuple(SessionRow(item.identifier, item.owner, item.state) for item in self._sessions.active
                         if all_sessions or item.owner == owner)
            can_terminate = type(logon) is CredSSPLogon and self._roles.terminate in logon.group_sids
            return Overview(rows, self._capacity if all_sessions else None, can_terminate)

    def terminate(self, logon, identifier):
        with self._decision("terminate", logon, self._roles.terminate, identifier):
            if type(identifier) is int:
                for session in self._sessions.active:
                    if session.identifier == identifier:
                        return self._sessions.terminate(session.owner, identifier)
            raise LookupError("Session unavailable")

    def allows_clipboard(self, lease, direction, mime, size):
        self._require_lease(lease)
        return (isinstance(direction, str) and direction in self._channels.clipboard_directions
                and mime == "text/plain" and type(size) is int and 0 <= size <= self._channels.clipboard_bytes)

    def allows_drive(self, lease, drive, *, write):
        self._require_lease(lease)
        return write is False and isinstance(drive, str) and drive in self._channels.read_only_drives

    def clipboard_text(self, lease, direction, text):
        if not isinstance(text, str) or len(text) > self._channels.clipboard_bytes:
            raise PermissionError("Clipboard text unavailable")
        try:
            payload = text.encode("utf-8")
        except UnicodeError:
            raise PermissionError("Clipboard text unavailable") from None
        if not self.allows_clipboard(lease, direction, "text/plain", len(payload)):
            raise PermissionError("Clipboard text unavailable")
        return payload

    @contextmanager
    def _fixture_directory(self, path, *, parent=None):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise PermissionError("Drive fixture directory unavailable")
            yield fd
        finally:
            os.close(fd)

    def read_drive_fixture(self, lease, drive, filename):
        """Read a small file from the fixture directory assigned to this lease's desktop."""
        if (not self.allows_drive(lease, drive, write=False) or self._fixture_root is None
                or not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", filename)):
            raise PermissionError("Drive fixture unavailable")
        with self._fixture_directory(self._fixture_root) as root_fd, \
                self._fixture_directory(str(lease.identifier), parent=root_fd) as session_fd, \
                self._fixture_directory(drive, parent=session_fd) as drive_fd:
            fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=drive_fd)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                        or stat.S_IMODE(info.st_mode) not in (0o400, 0o600) or info.st_size > 65536):
                    raise PermissionError("Drive fixture file unavailable")
                with os.fdopen(fd, "rb", closefd=False) as file:
                    data = file.read(65537)
                if len(data) > 65536:
                    raise PermissionError("Drive fixture file unavailable")
                return data
            finally:
                os.close(fd)

    def _require_lease(self, lease):
        with self._lock:
            if (type(lease) is not Session or self._sessions.require_attachment(
                    lease.owner, lease.identifier, lease.attachment) is not lease):
                raise ValueError("Attachment is no longer active")

    def _directory_owner(self, operation, logon):
        from .rdp_directory_policy import AdmissionDenied, SessionOwner

        # A trusted adapter binds its callback to the current accepted connection.
        # The directory login grant has no authority over administrative operations.
        if logon is not None or operation not in {"open", "reconnect", "inspect-own"}:
            raise AdmissionDenied("DIRECTORY_LOGIN_CONTEXT_REQUIRED")
        owner = self._directory_admission.authorize()
        if type(owner) is not SessionOwner or self._bindings.get(owner.sid) != owner.uid:
            raise AdmissionDenied("BROKER_OWNER_MAPPING_MISMATCH")
        return self._owners[owner.sid]

    def _principal(self, logon):
        if (type(logon) is CredSSPLogon and logon.nla_complete is True and logon.mechanism == "kerberos"
                and logon.server_identity_verified is True and logon.tls_binding_verified is True
                and logon.account_enabled is True
                and _domain_sid(logon.account_sid) and type(logon.group_sids) is frozenset
                and len(logon.group_sids) <= 128 and all(map(_domain_sid, logon.group_sids))):
            return self._owners.get(logon.account_sid)
        if (type(logon) is LocalAccountLogon and self._local_name(logon.account)
                and logon.nla_complete is True and logon.server_identity_verified is True
                and logon.tls_binding_verified is True and logon.account_enabled is True
                and logon.pam_account_checked is True and type(logon.groups) is frozenset
                and len(logon.groups) <= 128 and all(map(self._local_name, logon.groups))):
            return self._local_owners.get(logon.account)
        return None

    @staticmethod
    def _local_name(value):
        return isinstance(value, str) and re.fullmatch(r"synthetic-local-[a-z0-9-]{1,32}", value) is not None

    @contextmanager
    def _decision(self, operation, logon, group, identifier=None):
        if type(identifier) is not int or not 1 <= identifier < 2**63:
            identifier = None
        with self._lock:
            actor = None
            try:
                if self._directory_admission is not None:
                    actor = self._directory_owner(operation, logon)
                else:
                    actor = self._principal(logon)
                    if type(logon) is LocalAccountLogon:
                        allowed = bool(actor and group == self._roles.login and self._local_login_group in logon.groups)
                    else:
                        allowed = bool(actor and group in logon.group_sids)
                    if not allowed:
                        raise PermissionError("Remote session action unavailable")
            except PermissionError:
                self._audit.append(AuditEvent(operation, actor, identifier, "denied"))
                raise
            try:
                yield actor
            except Exception:
                self._audit.append(AuditEvent(operation, actor, identifier, "failed"))
                raise
            else:
                self._audit.append(AuditEvent(operation, actor, identifier, "allowed"))
