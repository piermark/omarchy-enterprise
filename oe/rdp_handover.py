# SPDX-License-Identifier: MIT
"""Fail-closed physical-seat handover, driven by a trusted local supervisor."""

from dataclasses import dataclass
from typing import Protocol

from .remote_session_model import ResourceUsage


@dataclass(frozen=True)
class Desktop:
    owner: str
    instance: str


@dataclass(frozen=True)
class Protection:
    desktop: Desktop
    physical_display_protected: bool
    physical_input_isolated: bool
    authenticated_resume_required: bool


class Seat(Protocol):
    """Supervisor interface. All operations apply to the observed desktop instance."""

    def supports_selective_handover(self) -> bool: ...
    def observe(self) -> Desktop | None: ...
    def protect(self, desktop: Desktop) -> None: ...
    def independent_protection(self, desktop: Desktop) -> Protection | None: ...
    def start_agent(self, desktop: Desktop) -> None: ...
    def agent_healthy(self, desktop: Desktop) -> bool: ...
    def agent_usage(self, desktop: Desktop) -> ResourceUsage: ...
    def release_input(self, desktop: Desktop) -> None: ...
    def stop_agent(self, desktop: Desktop) -> None: ...
    def desktop_retired(self, desktop: Desktop) -> bool:
        """Confirm the old desktop has ended through the trusted session supervisor."""
        ...

    def consume_authorized_local_resume(self, desktop: Desktop) -> bool:
        """Consume a matching authentication event newer than the last protection request."""
        ...


class Handover:
    """A protection attempt never grants a lease. Only independent proof can."""

    def __init__(self, seat: Seat, desktop: Desktop):
        self.seat = seat
        self.desktop = desktop
        self._agent_may_exist = False

    def protected(self):
        if self.seat.observe() != self.desktop:
            return False
        proof = self.seat.independent_protection(self.desktop)
        return (type(proof) is Protection and proof.desktop == self.desktop
                and proof.physical_display_protected is True
                and proof.physical_input_isolated is True
                and proof.authenticated_resume_required is True)

    def attach(self):
        if self.seat.observe() != self.desktop:
            raise PermissionError("Physical desktop changed")
        self.seat.protect(self.desktop)
        if not self.protected():
            raise PermissionError("Console protection could not be verified")
        self._agent_may_exist = True
        self.seat.start_agent(self.desktop)
        if not self.healthy():
            raise PermissionError("Desktop handover could not be verified")

    def healthy(self):
        return self.protected() and self.seat.agent_healthy(self.desktop) is True

    def stop_agent(self):
        """Revoke the user agent, including after interrupted startup."""
        if self._agent_may_exist:
            try:
                self.seat.release_input(self.desktop)
            finally:
                # A successful stop must also release held input and be retryable
                # after partial startup. Never discard the lease on a failed stop.
                self.seat.stop_agent(self.desktop)
                self._agent_may_exist = False

    def retired(self):
        return self.seat.desktop_retired(self.desktop) is True

    def retain_protection(self):
        if not self.protected():
            if self.seat.observe() != self.desktop:
                raise PermissionError("Physical desktop changed")
            self.seat.protect(self.desktop)
            if not self.protected():
                raise PermissionError("Console protection could not be verified")

    def local_resume(self):
        return (not self._agent_may_exist and self.seat.observe() == self.desktop
                and self.seat.consume_authorized_local_resume(self.desktop) is True)


class HyprlandSeat:
    """Read-only integration point for stock Hyprland.

    A supervisor supplies seat observation. Stock output and session lock
    controls provide no qualified selective console-protection proof.
    """

    def __init__(self, observe):
        self.observe = observe

    def supports_selective_handover(self):
        return False

    def protect(self, desktop):
        raise PermissionError("Hyprland selective console protection is blocked")

    def independent_protection(self, desktop):
        return None

    def start_agent(self, desktop):
        raise PermissionError("Hyprland handover is blocked")

    def agent_healthy(self, desktop):
        return False

    def agent_usage(self, desktop):
        raise PermissionError("Hyprland handover is blocked")

    def release_input(self, desktop):
        raise PermissionError("Hyprland handover is blocked")

    def stop_agent(self, desktop):
        raise PermissionError("Hyprland handover is blocked")

    def desktop_retired(self, desktop):
        return False

    def consume_authorized_local_resume(self, desktop):
        return False
