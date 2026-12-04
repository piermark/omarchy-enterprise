# SPDX-License-Identifier: MIT
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from oe import bookmarks, identity_design, operational, operational_cli, pilot_session, rollback_preview, state
from oe.remote_graphics_model import Surface
from oe.remote_session_model import Sessions, SessionState


class SessionTest(unittest.TestCase):
    def test_lifecycle_and_attachment_generation(self):
        backend = Mock()
        model = Sessions(backend, reconnect_seconds=30, clock=lambda: 10)
        created = model.reserve("synthetic-one")
        key = (created.owner, created.identifier)
        with self.assertRaises(ValueError):
            model.connect(*key)
        starting = model.start(*key)
        ready = model.mark_ready(*key)
        self.assertEqual(ready.attachment, 0)
        session = model.connect(*key)
        disconnected = model.disconnect(*key, session.attachment)
        self.assertEqual(disconnected.reconnect_until, 40)
        resumed = model.reconnect(session.owner, session.identifier)
        self.assertEqual(resumed.identifier, session.identifier)
        self.assertEqual(resumed.attachment, session.attachment + 1)
        with self.assertRaises(ValueError):
            model.require_attachment(*key, session.attachment)
        self.assertEqual(model.require_attachment(*key, resumed.attachment), resumed)
        model.terminate(*key)
        backend.start.assert_called_once_with(starting)
        released = [call.args[0] for call in backend.release_input.call_args_list]
        self.assertEqual([(item.state, item.attachment) for item in released],
                         [(SessionState.DISCONNECTED, session.attachment),
                          (SessionState.TERMINATING, resumed.attachment)])
        self.assertEqual(backend.stop.call_args.args[0].state, SessionState.TERMINATING)
        self.assertEqual([event.state for event in model.events],
                         [SessionState.CREATED, SessionState.STARTING, SessionState.READY, SessionState.CONNECTED,
                          SessionState.DISCONNECTED, SessionState.CONNECTED, SessionState.TERMINATING,
                          SessionState.TERMINATED])

    def test_cross_user_and_backend_failure(self):
        backend = Mock()
        model = Sessions(backend, capacity=2)
        first = model.create("synthetic-one")
        second = model.create("synthetic-two")
        for operation in (model.lookup, model.reconnect, model.terminate):
            with self.assertRaises(LookupError):
                operation(second.owner, first.identifier)
        with self.assertRaises(ValueError):
            model.create("synthetic-three")
        backend.stop.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            model.terminate(first.owner, first.identifier)
        self.assertEqual(model.lookup(first.owner, first.identifier).state, SessionState.FAILED)
        with self.assertRaises(ValueError):
            model.create("synthetic-three")
        with self.assertRaises(ValueError):
            model.require_attachment(first.owner, first.identifier, first.attachment)
        backend.stop.side_effect = None
        model.terminate(first.owner, first.identifier)
        self.assertGreater(model.create("synthetic-three").identifier, second.identifier)

    def test_expiry_at_deadline_releases_quota_for_each_owner(self):
        clock = Mock(return_value=10)
        backend = Mock()
        model = Sessions(backend, capacity=2, reconnect_seconds=20, clock=clock)
        first = model.create("synthetic-one")
        second = model.create("synthetic-two")
        model.disconnect(first.owner, first.identifier, first.attachment)
        model.disconnect(second.owner, second.identifier, second.attachment)
        clock.return_value = 30
        with self.assertRaisesRegex(ValueError, "window expired"):
            model.reconnect(first.owner, first.identifier)
        model.expire()
        self.assertEqual(backend.stop.call_count, 2)
        with self.assertRaises(LookupError):
            model.lookup(second.owner, second.identifier)
        self.assertGreater(model.create(second.owner).identifier, second.identifier)

    def test_default_disconnect_revokes_input_before_stopping(self):
        backend = Mock()
        model = Sessions(backend)
        session = model.create("synthetic-one")

        def verify_revocation(detached):
            with self.assertRaises(ValueError):
                model.require_attachment(detached.owner, detached.identifier, detached.attachment)
            with self.assertRaises(ValueError):
                model.reconnect(detached.owner, detached.identifier)
            backend.stop.assert_not_called()

        backend.release_input.side_effect = verify_revocation
        ended = model.disconnect(session.owner, session.identifier, session.attachment)
        self.assertEqual(ended.state, SessionState.TERMINATED)
        backend.stop.assert_called_once()
        with self.assertRaises(LookupError):
            model.reconnect(session.owner, session.identifier)

    def test_expiry_continues_if_another_owner_fails_cleanup(self):
        clock = Mock(return_value=10)
        backend = Mock()
        model = Sessions(backend, capacity=2, reconnect_seconds=20, clock=clock)
        first = model.create("synthetic-one")
        second = model.create("synthetic-two")
        model.disconnect(first.owner, first.identifier, first.attachment)
        model.disconnect(second.owner, second.identifier, second.attachment)
        clock.return_value = 30
        backend.stop.side_effect = [OSError("cleanup failed"), None]
        model.expire()
        self.assertEqual(model.lookup(first.owner, first.identifier).state, SessionState.FAILED)
        with self.assertRaises(LookupError):
            model.lookup(second.owner, second.identifier)
        backend.stop.side_effect = None
        model.terminate(first.owner, first.identifier)

    def test_startup_failure_terminates_partial_backend(self):
        backend = Mock()
        backend.start.side_effect = RuntimeError("partial startup")
        model = Sessions(backend, capacity=1)
        session = model.reserve("synthetic-one")
        with self.assertRaisesRegex(RuntimeError, "partial startup"):
            model.start(session.owner, session.identifier)
        backend.stop.assert_called_once()
        self.assertEqual(model.events[-1].state, SessionState.FAILED)
        with self.assertRaises(LookupError):
            model.lookup(session.owner, session.identifier)
        model.reserve("synthetic-two")

    def test_input_release_failure_never_retains_session(self):
        backend = Mock()
        backend.release_input.side_effect = RuntimeError("release failed")
        model = Sessions(backend, reconnect_seconds=30)
        session = model.create("synthetic-one")
        key = (session.owner, session.identifier)
        with self.assertRaisesRegex(RuntimeError, "release failed"):
            model.disconnect(*key, session.attachment)
        backend.stop.assert_called_once()
        self.assertEqual(model.events[-1].state, SessionState.FAILED)
        with self.assertRaises(LookupError):
            model.reconnect(*key)

    def test_reserved_failure_does_not_stop_backend_and_audit_is_bounded(self):
        backend = Mock()
        model = Sessions(backend, capacity=1)
        for _ in range(100):
            session = model.reserve("synthetic-one")
            model.fail(session.owner, session.identifier)
        backend.start.assert_not_called()
        backend.stop.assert_not_called()
        self.assertEqual(len(model.events), 256)
        self.assertEqual(model.events[-1].state, SessionState.FAILED)


class GraphicsTest(unittest.TestCase):
    def test_damage_geometry_and_invalidation(self):
        owner = object()
        surface = Surface(owner)
        pixels = bytearray(65 * 35 * 4)
        self.assertEqual(surface.submit(owner, pixels, 65, 35).rectangles, ((0, 0, 65, 35),))
        self.assertEqual(surface.submit(owner, pixels, 65, 35).rectangles, ())
        moved = surface.submit(owner, pixels, 65, 35, x=2)
        self.assertEqual(moved.rectangles, ())
        self.assertTrue(moved.geometry_changed)
        pixels[-1] = 42
        self.assertEqual(surface.submit(owner, pixels, 65, 35, x=2).rectangles, ((64, 32, 1, 3),))
        surface.invalidate(owner)
        self.assertEqual(surface.submit(owner, pixels, 65, 35).rectangles, ((0, 0, 65, 35),))
        self.assertEqual(surface.submit(owner, pixels, 35, 65).rectangles, ((0, 0, 35, 65),))

    def test_isolation_and_rectangle_budget(self):
        first, second = object(), object()
        surface = Surface(first)
        size = 320
        clear = bytes(size * size * 4)
        surface.submit(first, clear, size, size)
        with self.assertRaises(LookupError):
            surface.submit(second, clear, size, size)
        other = Surface(second)
        self.assertEqual(other.submit(second, clear, size, size).rectangles, ((0, 0, size, size),))
        self.assertIsNot(surface._frame[1], other._frame[1])
        self.assertEqual(surface.submit(first, bytes([1]) * len(clear), size, size).rectangles,
                         ((0, 0, size, size),))


class RollbackPreviewTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "config"

    def bookmark_fixture(self):
        bookmarks.update({"Old": "smb://fixture.example.test/old"}, self.config, operational=True)
        before = bookmarks.snapshot(*bookmarks.locations(self.config, operational=True))
        pilot_session.stage_bookmarks({"New": "smb://fixture.example.test/new"}, self.config,
                                      before, operational=True)
        return bookmarks.locations(self.config, operational=True)

    def test_missing_and_restricted(self):
        previews = rollback_preview.desktop(self.config)
        self.assertEqual(previews["bookmarks"].status, "missing")
        self.assertEqual(previews["configuration"].status, "restricted")
        self.assertEqual(previews["cups"].status, "restricted")
        self.assertFalse(self.config.exists())

    def test_read_only_redacted_comparison(self):
        self.bookmark_fixture()
        before = {p: p.read_bytes() for p in self.config.rglob("*") if p.is_file()}
        with patch("oe.state.write") as write, patch("oe.bookmarks.recover") as recover:
            result = rollback_preview.desktop(self.config)["bookmarks"]
        write.assert_not_called()
        recover.assert_not_called()
        self.assertEqual((result.status, result.current, result.restored, result.removed, result.added),
                         ("available", 1, 1, 1, 1))
        self.assertNotIn("fixture.example.test", repr(result))
        self.assertEqual(before, {p: p.read_bytes() for p in self.config.rglob("*") if p.is_file()})

    def test_bookmark_drift_and_ownership(self):
        book, ledger = self.bookmark_fixture()
        book.write_text(book.read_text().replace(" New", " Edited"))
        result = rollback_preview.managed_bookmarks(self.config, operational_bookmarks=True)
        self.assertTrue(result.external)
        state.write(ledger / "managed.json", "[]")
        self.assertTrue(rollback_preview.managed_bookmarks(self.config, operational_bookmarks=True).ownership)

    def test_pending_journal_stays_untouched(self):
        _, ledger = self.bookmark_fixture()
        journal = state.Store(ledger).journal
        state.write(journal, "synthetic journal")
        result = rollback_preview.managed_bookmarks(self.config, operational_bookmarks=True)
        self.assertEqual(result.status, "pending")
        self.assertEqual(journal.read_text(), "synthetic journal")

    def test_configuration_projection_and_stale_review(self):
        store = operational.Deployment(self.root)
        store.directory.mkdir(mode=0o700, parents=True)
        files = store.empty | {"profile.json": "synthetic confidential content"}
        store.commit(store.empty, files, store.checkpoint(store.empty, files))
        preview = rollback_preview.configuration(store)
        self.assertEqual(preview.status, "available")
        self.assertIn(rollback_preview.FileChange("profile.json", True, False, "remove"), preview.files)
        self.assertNotIn("confidential", repr(preview))
        with self.assertRaises(ValueError):
            operational.require_approval({}, preview)
        actual = store.snapshot()
        with patch.object(store, "snapshot", side_effect=[actual, store.empty]):
            self.assertEqual(rollback_preview.configuration(store).status, "changed")
        store.set_file("profile.json", "external synthetic change")
        self.assertTrue(rollback_preview.configuration(store).external)

    def test_cli_requires_administrator_and_rejects_approval(self):
        args = SimpleNamespace(operation="rollback-preview", approve="stale-fixture")
        with (patch.object(operational, "administrator", side_effect=ValueError("administrator")) as gate,
              patch.object(rollback_preview, "system") as system):
            with self.assertRaisesRegex(ValueError, "administrator"):
                operational_cli.admin_action(args)
            gate.side_effect = None
            with self.assertRaisesRegex(ValueError, "does not accept approval"):
                operational_cli.admin_action(args)
            system.assert_not_called()
            system.return_value = {"cups": rollback_preview.Preview("restricted", True)}
            args.approve = None
            result = operational_cli.admin_action(args)
            self.assertNotIn("approval", result)
            self.assertEqual(result["cups"]["status"], "restricted")

    def test_cups_projection_redacts_commands(self):
        journal, adapter = Mock(), Mock()
        journal.read.return_value = {"status": "complete", "created": ["Fixture"]}
        adapter.rollback_plan.return_value = {"commands": [["lpadmin", "-x", "Fixture"]]}
        result = rollback_preview.cups(journal, adapter)
        self.assertEqual(result.removed, 1)
        self.assertTrue(result.administrator)
        self.assertNotIn("Fixture", repr(result))
        self.assertEqual([call[0] for call in adapter.mock_calls], ["rollback_plan"])


class IdentityTest(unittest.TestCase):
    def test_directory_profiles(self):
        document = {"provider": "ipa", "endpoint": "ldaps://ipa.example.test",
                    "ca_reference": "synthetic-ca", "mapping": "posix"}
        self.assertEqual(identity_design.directory_profile(document), ("ipa", "posix"))
        for update in ({"credential": "fixture"}, {"mapping": "sid"}, {"endpoint": "ldap://ipa.example.test"}):
            with self.assertRaises(ValueError):
                identity_design.directory_profile(document | update)

    def test_agent_policy(self):
        document = {"agent": "synthetic-agent-reader", "owner": "synthetic-human-owner",
                    "expires": "2030-01-02", "revoked": False,
                    "grants": [{"resource": "fixture/docs", "action": "read", "approval": "none"}]}
        today = date(2030, 1, 1)
        self.assertEqual(identity_design.agent_policy(document, today=today), "reviewable")
        self.assertEqual(identity_design.agent_policy(document | {"revoked": True}, today=today), "inactive")
        self.assertEqual(identity_design.agent_policy(document, today=date(2030, 1, 2)), "inactive")
        with self.assertRaises(ValueError):
            identity_design.agent_policy(document | {"grants": [
                {"resource": "fixture/docs", "action": "write", "approval": "none"}]}, today=today)
