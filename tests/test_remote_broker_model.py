# SPDX-License-Identifier: MIT
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from oe.remote_broker_model import AuditEvent, Broker, ChannelPolicy, CredSSPLogon, DirectoryRoles, LocalAccountLogon
from oe.remote_session_model import ResourcePolicy, ResourceUsage, SessionState


DOMAIN = "S-1-5-21-1000-2000-3000"
ROLES = DirectoryRoles(f"{DOMAIN}-2001", f"{DOMAIN}-2002", f"{DOMAIN}-2003")
ALICE, BOB, ADMIN, VIEWER = (f"{DOMAIN}-{rid}" for rid in (1001, 1002, 1003, 1004))
BINDINGS = {ALICE: 10001, BOB: 10002, ADMIN: 10003, VIEWER: 10004}


def logon(sid, *groups):
    return CredSSPLogon(sid, frozenset(groups), True, "kerberos", True, True)


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.alice = logon(ALICE, ROLES.login)
        self.bob = logon(BOB, ROLES.login)
        self.admin = logon(ADMIN, ROLES.terminate)
        self.viewer = logon(VIEWER, ROLES.inspect)
        self.broker = self.make_broker(capacity=2)

    def make_broker(self, **options):
        return Broker(self.backend, BINDINGS, ROLES, **options)

    def test_requires_verified_nla_kerberos_and_stable_sid_mapping(self):
        for invalid in (
            replace(self.alice, nla_complete=False),
            replace(self.alice, mechanism="ntlm"),
            replace(self.alice, server_identity_verified=False),
            replace(self.alice, tls_binding_verified=False),
            replace(self.alice, account_enabled=False),
            replace(self.alice, group_sids=frozenset()),
            replace(self.alice, group_sids=frozenset({ROLES.login, f"{DOMAIN}-4294967296"})),
            replace(self.alice, account_sid="S-1-5-21-1000-2000-9000-1001"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(PermissionError):
                self.broker.open(invalid)
        self.backend.start.assert_not_called()
        self.assertEqual(self.broker.lifecycle, ())
        self.assertTrue(all(event.operation == "open" and event.outcome == "denied" for event in self.broker.audit))
        for bindings in ({ALICE: 0}, {ALICE: 10001, BOB: 10001}, {f"{DOMAIN}-01001": 10001}):
            with self.assertRaises(ValueError):
                Broker(self.backend, bindings, ROLES)

    def test_control_center_view_filters_rows_and_has_separate_permissions(self):
        first = self.broker.open(self.alice)
        second = self.broker.open(self.bob)
        own = self.broker.overview(self.alice)
        self.assertIsNone(own.capacity)
        self.assertFalse(own.can_terminate)
        self.assertEqual([row.identifier for row in own.rows], [first.identifier])
        self.assertEqual(set(asdict(own.rows[0])), {"identifier", "owner", "state"})
        summary = self.broker.overview(self.viewer, all_sessions=True)
        self.assertEqual(summary.capacity, 2)
        self.assertFalse(summary.can_terminate)
        self.assertEqual([row.identifier for row in summary.rows], [first.identifier, second.identifier])
        self.assertEqual([row.state for row in summary.rows], [SessionState.CONNECTED, SessionState.CONNECTED])
        with self.assertRaises(PermissionError):
            self.broker.overview(self.admin, all_sessions=True)
        with self.assertRaises(PermissionError):
            self.broker.terminate(self.viewer, first.identifier)
        self.assertEqual(self.broker.audit[-1], AuditEvent("terminate", "synthetic-rdp-10004", first.identifier, "denied"))
        operator = logon(ADMIN, ROLES.inspect, ROLES.terminate)
        self.assertTrue(self.broker.overview(operator, all_sessions=True).can_terminate)
        self.assertEqual(self.broker.terminate(self.admin, first.identifier).state, SessionState.TERMINATED)
        self.assertEqual([row.identifier for row in self.broker.overview(self.viewer, all_sessions=True).rows],
                         [second.identifier])

    def test_failed_cleanup_revokes_attachment_and_retains_quota_until_retry(self):
        broker = self.make_broker(capacity=1)
        lease = broker.open(self.alice)
        with self.assertRaises(ValueError):
            broker.open(self.alice)

        def verify_revocation(stopping):
            self.assertEqual(stopping.state, SessionState.TERMINATING)
            with self.assertRaises(ValueError):
                broker.allows_drive(lease, "fixture-drive", write=False)
            self.backend.stop.assert_not_called()

        self.backend.release_input.side_effect = verify_revocation
        self.backend.stop.side_effect = OSError("private fixture error")
        with self.assertRaises(OSError):
            broker.terminate(self.admin, lease.identifier)
        self.backend.release_input.assert_called_once()
        self.assertEqual(broker.overview(self.viewer, all_sessions=True).rows[0].state, SessionState.FAILED)
        with self.assertRaises(ValueError):
            broker.open(self.bob)
        self.backend.stop.side_effect = None
        broker.terminate(self.admin, lease.identifier)
        self.backend.release_input.assert_called_once()
        self.assertGreater(broker.open(self.bob).identifier, lease.identifier)
        self.assertNotIn("private fixture error", repr(broker.audit))

    def test_release_failure_still_stops_backend_and_reports_failed_session(self):
        lease = self.broker.open(self.alice)
        self.backend.release_input.side_effect = OSError("release failed")
        with self.assertRaisesRegex(OSError, "release failed"):
            self.broker.terminate(self.admin, lease.identifier)
        self.backend.stop.assert_called_once()
        self.assertEqual(self.broker.audit[-1].outcome, "failed")
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.FAILED)
        self.assertEqual(self.broker.overview(self.alice).rows, ())
        self.assertGreater(self.broker.open(self.alice).identifier, lease.identifier)

    def test_reconnect_reauthorizes_owner_issues_new_lease_and_expires(self):
        clock = Mock(return_value=10)
        broker = self.make_broker(reconnect_seconds=15, clock=clock)
        lease = broker.open(self.alice)
        detached = broker.disconnect(lease)
        self.assertEqual(detached.reconnect_until, 25)
        with self.assertRaises(PermissionError):
            broker.reconnect(logon(ALICE), lease.identifier)
        with self.assertRaises(LookupError):
            broker.reconnect(self.bob, lease.identifier)
        next_lease = broker.reconnect(self.alice, lease.identifier)
        self.assertEqual(next_lease.attachment, lease.attachment + 1)
        with self.assertRaises(ValueError):
            broker.disconnect(lease)
        broker.disconnect(next_lease)
        clock.return_value = 25
        broker.expire()
        self.assertEqual(broker.overview(self.alice).rows, ())
        self.backend.stop.assert_called_once()

    def test_redirection_defaults_to_denied_and_grants_are_lease_scoped(self):
        lease = self.broker.open(self.alice)
        self.assertFalse(self.broker.allows_drive(lease, "fixture-share", write=False))
        self.assertFalse(self.broker.allows_clipboard(lease, "client-to-session", "text/plain", 0))
        rules = ChannelPolicy(frozenset({"client-to-session"}), 512, frozenset({"fixture-share"}))
        broker = self.make_broker(channels=rules)
        other_lease = broker.open(self.alice)
        self.assertEqual(other_lease, lease)
        with self.assertRaises(ValueError):
            broker.allows_drive(lease, "fixture-share", write=False)
        self.assertTrue(broker.allows_drive(other_lease, "fixture-share", write=False))
        self.assertFalse(broker.allows_drive(other_lease, "fixture-share", write=True))
        self.assertFalse(broker.allows_drive(other_lease, "fixture-share/../file", write=False))
        self.assertTrue(broker.allows_clipboard(other_lease, "client-to-session", "text/plain", 512))
        for direction, mime, size in (("session-to-client", "text/plain", 8), ("client-to-session", "text/html", 8),
                                      ("client-to-session", "text/plain", 513), ("client-to-session", "text/plain", True)):
            self.assertFalse(broker.allows_clipboard(other_lease, direction, mime, size))
        self.assertEqual(broker.disconnect(other_lease).state, SessionState.TERMINATED)
        with self.assertRaises(LookupError):
            broker.allows_clipboard(other_lease, "client-to-session", "text/plain", 8)

    def test_policy_rejects_unbounded_or_ambiguous_grants(self):
        with self.assertRaises(ValueError):
            DirectoryRoles(ROLES.login, ROLES.login, ROLES.terminate)
        for options in ({"clipboard_bytes": 1}, {"clipboard_directions": frozenset({"both"}), "clipboard_bytes": 1},
                        {"clipboard_directions": frozenset({"client-to-session"}), "clipboard_bytes": 65537},
                        {"read_only_drives": frozenset({"fixture-path/../escape"})},
                        {"read_only_drives": frozenset(f"fixture-{index}" for index in range(17))}):
            with self.assertRaises(ValueError):
                ChannelPolicy(**options)

    def test_audit_history_is_bounded_and_excludes_unverified_claims(self):
        invalid = replace(self.alice, account_sid="invalid-claim")
        for _ in range(300):
            with self.assertRaises(PermissionError):
                self.broker.terminate(invalid, "unverified-target")
        self.assertEqual(self.broker.audit, (AuditEvent("terminate", None, None, "denied"),) * 256)

    def test_quota_inactivity_and_retention_are_independent_for_each_desktop(self):
        clock = Mock(return_value=10)
        broker = self.make_broker(capacity=3, reconnect_seconds=30,
                                  resources=ResourcePolicy(per_owner=2, idle_seconds=5), clock=clock)
        first, second = broker.open(self.alice), broker.open(self.alice)
        with self.assertRaises(ValueError):
            broker.open(self.alice)
        with self.assertRaises(LookupError):
            broker.reconnect(self.bob, first.identifier)
        clock.return_value = 14
        broker.activity(second)
        clock.return_value = 15
        broker.expire()
        self.assertEqual([row.identifier for row in broker.overview(self.alice).rows], [second.identifier])
        retained = broker.disconnect(second)
        self.assertEqual(retained.reconnect_until, 45)
        clock.return_value = 20
        resumed = broker.reconnect(self.alice, second.identifier)
        with self.assertRaises(ValueError):
            broker.activity(second)
        broker.activity(resumed)

    def test_resource_accounting_revokes_only_the_over_budget_desktop(self):
        for sample in (ResourceUsage(11, 7, 3), ResourceUsage(1, 21, 3), ResourceUsage(1, 7, 31)):
            with self.subTest(sample=sample):
                broker = self.make_broker(resources=ResourcePolicy(memory_bytes=10, cpu_usec=20, disk_bytes=30))
                first, second = broker.open(self.alice), broker.open(self.bob)
                self.assertIs(broker.account_usage(first.owner, first.identifier, ResourceUsage(1, 6, 3)), first)
                with self.assertRaises(ValueError):
                    broker.account_usage(first.owner, first.identifier, ResourceUsage(1, 5, 3))
                self.assertEqual(broker.account_usage(first.owner, first.identifier, sample).state,
                                 SessionState.FAILED)
                with self.assertRaises(LookupError):
                    broker.activity(first)
                broker.activity(second)

    def test_synthetic_local_evidence_cannot_gain_domain_role_or_session(self):
        account, group = "synthetic-local-alice", "synthetic-local-remote"
        broker = self.make_broker(local_bindings={account: 11000}, local_login_group=group,
                                  reconnect_seconds=30)
        logon = LocalAccountLogon(account, frozenset({group}), True, True, True, True, True)
        for invalid in (replace(logon, pam_account_checked=False), replace(logon, account_enabled=False),
                        replace(logon, groups=frozenset()), replace(logon, tls_binding_verified=False)):
            with self.assertRaises(PermissionError):
                broker.open(invalid)
        with self.assertRaises(ValueError):
            self.make_broker(local_bindings={account: BINDINGS[ALICE]}, local_login_group=group)
        local = broker.open(logon)
        domain = broker.open(self.alice)
        self.assertEqual(len(broker.overview(logon).rows), 1)
        with self.assertRaises(PermissionError):
            broker.overview(logon, all_sessions=True)
        with self.assertRaises(PermissionError):
            broker.terminate(logon, domain.identifier)
        broker.disconnect(local)
        with self.assertRaises(LookupError):
            broker.reconnect(self.alice, local.identifier)
        self.assertEqual(broker.reconnect(logon, local.identifier).identifier, local.identifier)

    def test_clipboard_and_drive_fixtures_are_owned_by_the_attachment(self):
        rules = ChannelPolicy(frozenset({"client-to-session"}), 5, frozenset({"fixture-share"}))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            broker = self.make_broker(channels=rules, fixture_root=root)
            alice, bob = broker.open(self.alice), broker.open(self.bob)
            for lease, data in ((alice, b"alice"), (bob, b"bob")):
                session = root / "sessions" / str(lease.identifier)
                session.mkdir(mode=0o700)
                drive = session / "fixture-share"
                drive.mkdir(mode=0o700)
                file = drive / "sample"
                file.write_bytes(data)
                file.chmod(0o600)
            self.assertEqual(broker.read_drive_fixture(alice, "fixture-share", "sample"), b"alice")
            self.assertEqual(broker.read_drive_fixture(bob, "fixture-share", "sample"), b"bob")
            self.assertEqual(broker.clipboard_text(alice, "client-to-session", "èł"), "èł".encode())
            with self.assertRaises(PermissionError):
                broker.clipboard_text(alice, "client-to-session", "èłè")
            with self.assertRaises(PermissionError):
                broker.read_drive_fixture(bob, "fixture-share", "../../1/fixture-share/sample")
            bob_drive = root / "sessions" / str(bob.identifier) / "fixture-share"
            (bob_drive / "link").symlink_to(root / "sessions" / str(alice.identifier) / "fixture-share/sample")
            with self.assertRaises(OSError):
                broker.read_drive_fixture(bob, "fixture-share", "link")
            broker.disconnect(alice)
            with self.assertRaises(LookupError):
                broker.read_drive_fixture(alice, "fixture-share", "sample")
            with self.assertRaises(FileExistsError):
                self.make_broker(channels=rules, fixture_root=root)
