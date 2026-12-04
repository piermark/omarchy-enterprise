# SPDX-License-Identifier: MIT
"""Credential-free admission policy for a future supported RDP provider."""

from dataclasses import dataclass
from enum import StrEnum
import grp
import os
import pwd
from typing import Protocol

from . import directory, policy
from .remote_broker_model import _domain_sid


@dataclass(frozen=True)
class VerifiedPeer:
    """Claims obtained by the server from its authenticated connection context."""

    principal: str
    account_sid: str
    mechanism: str
    nla_complete: bool
    tls_binding_verified: bool


@dataclass(frozen=True)
class UnixAccount:
    name: str
    uid: int
    home: str


@dataclass(frozen=True)
class SessionOwner:
    """Use SID for reconnect ownership and the verified UID for OS isolation."""

    sid: str
    uid: int


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "ACCOUNT_DISABLED"
    UNKNOWN = "ACCOUNT_UNKNOWN"
    WRONG_MAPPING = "SID_UID_MISMATCH"
    UNAVAILABLE = "DIRECTORY_LOOKUP_UNAVAILABLE"


class AccountResolver(Protocol):
    def lookup(self, canonical_name: str) -> UnixAccount: ...
    def member(self, account: UnixAccount, qualified_group: str) -> bool: ...
    def active(self, account: UnixAccount, expected_sid: str) -> AccountStatus | bool: ...


class AdmissionDenied(PermissionError):
    """Stable administrator-facing denial code without peer data."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class NSSAccounts:
    """Use the host's configured NSS/SSSD mapping and a separate status authority."""

    def __init__(self, account_status):
        self._account_status = account_status

    def lookup(self, canonical_name):
        record = pwd.getpwnam(canonical_name)
        return UnixAccount(record.pw_name, record.pw_uid, record.pw_dir)

    def member(self, account, qualified_group):
        group = grp.getgrnam(qualified_group)
        record = pwd.getpwnam(account.name)
        if (group.gr_name.casefold() != qualified_group.casefold() or record.pw_uid != account.uid
                or record.pw_name.casefold() != account.name.casefold()):
            return False
        return group.gr_gid in os.getgrouplist(account.name, record.pw_gid)

    def active(self, account, expected_sid):
        # The authority must check current account status and the exact SID and UID.
        return self._account_status(account, expected_sid)


def group_names(groups, *, domain=None):
    if type(groups) is not list or len(groups) > 16:
        raise ValueError("Expected up to sixteen qualified AD groups")
    names = []
    for group in groups:
        name, separator, suffix = group.partition("@") if isinstance(group, str) else ("", "", "")
        if (not separator or not directory.GROUP.fullmatch(name) or not policy.HOST.fullmatch(suffix)
                or (domain is not None and suffix.casefold() != domain.casefold())):
            raise ValueError("Expected qualified AD authorization groups")
        names.append(group.casefold())
    if len(set(names)) != len(names):
        raise ValueError("Duplicate AD authorization group")
    return names


class DirectoryAdmission:
    """Call only from an authenticated transport adapter using its own claims."""

    def __init__(self, *, domain, workgroup, allowed_groups, accounts: AccountResolver, verified_peer):
        from .remote_desktop import normalize_identity
        normalize_identity(f"validation@{domain}", domain, workgroup)
        self._qualify = lambda name: normalize_identity(name, domain, workgroup)
        self._groups = group_names(allowed_groups, domain=domain)
        self._accounts = accounts
        self._verified_peer = verified_peer

    def authorize(self):
        try:
            peer = self._verified_peer()
        except (OSError, LookupError, RuntimeError, TypeError, ValueError):
            raise AdmissionDenied("PROVIDER_UNAVAILABLE") from None
        if (type(peer) is not VerifiedPeer or peer.mechanism != "kerberos"
                or peer.nla_complete is not True or peer.tls_binding_verified is not True
                or not _domain_sid(peer.account_sid)):
            raise AdmissionDenied("AUTHENTICATED_KERBEROS_REQUIRED")
        try:
            name = self._qualify(peer.principal)
        except (AttributeError, TypeError, ValueError):
            raise AdmissionDenied("IDENTITY_OUTSIDE_DIRECTORY") from None
        try:
            account = self._accounts.lookup(name)
        except KeyError:
            # NSS may return no mapping even when the directory is offline.
            raise AdmissionDenied("UNIX_MAPPING_NOT_FOUND") from None
        except (OSError, TypeError, ValueError):
            raise AdmissionDenied("DIRECTORY_LOOKUP_UNAVAILABLE") from None
        try:
            if (type(account) is not UnixAccount or not isinstance(account.name, str) or account.name.casefold() != name
                    or type(account.uid) is not int or not 1000 <= account.uid < 2**31
                    or not isinstance(account.home, str) or not os.path.isabs(account.home)
                    or os.path.normpath(account.home) != account.home or not account.home.strip("/")):
                raise AdmissionDenied("INVALID_UNIX_MAPPING")
            status = self._accounts.active(account, peer.account_sid)
            if type(status) is AccountStatus and status is not AccountStatus.ACTIVE:
                raise AdmissionDenied(status.value)
            if status is not True and status is not AccountStatus.ACTIVE:
                raise AdmissionDenied("ACCOUNT_NOT_AUTHORIZED")
            for group in self._groups:
                try:
                    if self._accounts.member(account, group) is True:
                        return SessionOwner(peer.account_sid, account.uid)
                except KeyError:
                    continue
        except AdmissionDenied:
            raise
        except (OSError, KeyError, TypeError, ValueError):
            raise AdmissionDenied("DIRECTORY_LOOKUP_UNAVAILABLE") from None
        raise AdmissionDenied("AD_GROUP_REQUIRED")


def readiness(method):
    if method == "standalone":
        return {"status": "BLOCKED", "mechanism": "NTLMv2",
                "missing": "qualified TLS/NLA policy and authenticated OS owner handoff"}
    return {"status": "BLOCKED", "mechanism": "Kerberos",
            "missing": "post-NLA accepted-connection callback carrying the verified Kerberos principal, "
                       "account SID and TLS binding, an authoritative current SID-to-UID account decision, "
                       "and a route that can withhold the desktop until admission succeeds"}
