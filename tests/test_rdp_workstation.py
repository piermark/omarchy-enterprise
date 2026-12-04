# SPDX-License-Identifier: MIT
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import json
import runpy
import subprocess
import sys
import tempfile
from threading import Barrier, Event
import unittest
from unittest.mock import create_autospec, patch

from oe import rdp_workstation_policy, remote_desktop
from oe.control_center import model
from oe.rdp_handover import Desktop, HyprlandSeat, Protection, Seat
from oe.rdp_workstation import StartupRequired, WorkstationBroker
from oe.remote_broker_model import CredSSPLogon, DirectoryRoles
from oe.remote_session_model import ResourcePolicy, ResourceUsage, SessionState
from oe.state import Store


ROLES = DirectoryRoles(*(f"S-1-5-21-1-2-3-{rid}" for rid in (100, 101, 102)))
BINDINGS = {f"S-1-5-21-1-2-3-{uid}": uid for uid in (1100, 1101)}
LOGONS = tuple(CredSSPLogon(sid, frozenset((ROLES.login, ROLES.terminate)),
                          True, "kerberos", True, True) for sid in BINDINGS)
POLICY = {"version": 2, "mode": "strict", "backend": "hypr-rdp", "port": 13389,
          "authorization_group": "rdp-users@example.test",
          "workstation": {"enable_requested": True, "disconnected_timeout": 20,
                          "tls": {"fqdn": "seat.example.test"}}}


class WorkstationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.desktop = Desktop("synthetic-rdp-1100", "synthetic-seat-a")
        self.seat = create_autospec(Seat, instance=True, spec_set=True)
        self.seat.supports_selective_handover.return_value = True
        self.seat.observe.return_value = self.desktop
        self.seat.independent_protection.return_value = Protection(self.desktop, True, True, True)
        self.seat.agent_healthy.return_value = True
        self.seat.agent_usage.return_value = ResourceUsage(1, 1, 0)
        self.seat.desktop_retired.return_value = False
        self.seat.consume_authorized_local_resume.return_value = False
        self.broker = WorkstationBroker(self.seat, BINDINGS, ROLES, idle_seconds=10, disconnected_seconds=20,
                                        resources=ResourcePolicy(memory_bytes=10), clock=lambda: self.now)

    def test_same_desktop_disconnect_and_fresh_reconnect(self):
        first = self.broker.open(LOGONS[0])
        self.assertEqual(first.state, SessionState.CONNECTED)
        self.assertEqual(self.seat.start_agent.call_args.args, (self.desktop,))
        self.assertFalse(self.broker.allows_clipboard(first, "client-to-session", "text/plain", 5))
        self.assertFalse(self.broker.allows_drive(first, "fixture-share", write=False))
        self.assertEqual(self.broker.disconnect(first).state, SessionState.DISCONNECTED)
        self.seat.release_input.assert_called_once_with(self.desktop)
        self.seat.stop_agent.assert_called_once_with(self.desktop)
        with self.assertRaises(PermissionError):
            self.broker.reconnect(replace(LOGONS[0], nla_complete=False), first.identifier)
        with self.assertRaises(LookupError):
            self.broker.reconnect(LOGONS[1], first.identifier)
        resumed = self.broker.reconnect(replace(LOGONS[0]), first.identifier)
        self.assertEqual(resumed.identifier, first.identifier)
        self.assertGreater(resumed.attachment, first.attachment)
        self.assertEqual([call.args for call in self.seat.start_agent.call_args_list], [(self.desktop,)] * 2)
        with self.assertRaises(ValueError):
            self.broker.disconnect(first)
        for event in (lambda: self.broker.backend_failed(first.owner, first.identifier, attachment=first.attachment),
                      lambda: self.broker.account_usage(first.owner, first.identifier, ResourceUsage(11, 0, 0),
                                                        attachment=first.attachment)):
            with self.assertRaises(ValueError):
                event()
        self.broker.activity(resumed)

    def test_local_resume_policy_preserves_desktop_without_remote_reconnect(self):
        broker = WorkstationBroker(self.seat, BINDINGS, ROLES, disconnect_policy="local-resume",
                                   clock=lambda: self.now)
        lease = broker.open(LOGONS[0])
        retained = broker.disconnect(lease)
        self.assertEqual(retained.state, SessionState.LOCAL_RESUME_REQUIRED)
        self.assertIsNone(retained.reconnect_until)
        with self.assertRaises(PermissionError):
            broker.reconnect(LOGONS[0], lease.identifier)
        self.seat.stop_agent.assert_called_once_with(self.desktop)
        self.seat.consume_authorized_local_resume.return_value = True
        broker.expire()
        self.assertEqual(broker.overview(LOGONS[0]).rows, ())

    def test_different_owner_and_untrusted_logon_never_touch_console(self):
        with self.assertRaises(PermissionError):
            self.broker.open(replace(LOGONS[0], tls_binding_verified=False))
        self.seat.observe.assert_not_called()
        for logon in (LOGONS[1], replace(LOGONS[0], group_sids=frozenset())):
            with self.assertRaises(PermissionError):
                self.broker.open(logon)
        self.seat.protect.assert_not_called()
        self.seat.start_agent.assert_not_called()
        self.assertEqual(self.broker.lifecycle, ())

    def test_vacant_seat_returns_startup_plan_without_login(self):
        self.seat.observe.return_value = None
        with self.assertRaises(StartupRequired) as denied:
            self.broker.open(LOGONS[0])
        self.assertEqual(denied.exception.plan, "AUTHORIZED_PHYSICAL_SEAT_START_REQUIRED")
        self.seat.start_agent.assert_not_called()
        self.seat.protect.assert_not_called()
        self.assertEqual(self.broker.lifecycle, ())

    def test_idle_disconnect_timeout_retains_owner_until_authenticated_resume(self):
        attachment = self.broker.open(LOGONS[0])
        self.now = 9
        self.broker.activity(attachment)
        self.now = 18
        self.broker.supervise()
        self.seat.stop_agent.assert_not_called()
        self.now = 19
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-2].reason, "idle-timeout")
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.DISCONNECTED)
        self.now = 39
        with self.assertRaises(PermissionError):
            self.broker.reconnect(LOGONS[0], attachment.identifier)
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.LOCAL_RESUME_REQUIRED)
        with self.assertRaises(PermissionError):
            self.broker.open(LOGONS[0])
        self.seat.consume_authorized_local_resume.return_value = True
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-1].reason, "authenticated-local-resume")
        self.seat.consume_authorized_local_resume.return_value = False
        self.assertNotEqual(self.broker.open(LOGONS[0]).identifier, attachment.identifier)

    def test_authenticated_local_resume_during_transport_cleanup_wins(self):
        first = self.broker.open(LOGONS[0])
        self.seat.independent_protection.return_value = None
        self.seat.consume_authorized_local_resume.return_value = True
        self.broker.supervise()
        self.seat.stop_agent.assert_called_once_with(self.desktop)
        self.seat.protect.assert_called_once_with(self.desktop)
        self.assertEqual(self.broker.lifecycle[-1].reason, "authenticated-local-resume")
        with self.assertRaises(LookupError):
            self.broker.reconnect(LOGONS[0], first.identifier)

    def test_concurrent_open_reserves_only_one_attachment(self):
        start = Barrier(2, timeout=5)

        def connect():
            start.wait()
            try:
                return self.broker.open(LOGONS[0])
            except PermissionError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: connect(), (1, 2)))
        self.assertEqual(sum(outcome is not None for outcome in outcomes), 1)
        self.seat.start_agent.assert_called_once_with(self.desktop)

    def test_incomplete_or_wrong_protection_never_starts_agent(self):
        for proof in (None, Protection(self.desktop, True, False, True),
                      Protection(replace(self.desktop, instance="old-seat"), True, True, True)):
            with self.subTest(proof=proof):
                self.seat.independent_protection.return_value = proof
                broker = WorkstationBroker(self.seat, BINDINGS, ROLES)
                with self.assertRaises(PermissionError):
                    broker.open(LOGONS[0])
                self.assertEqual(broker.lifecycle[-1].state, SessionState.FAILED)
        self.seat.start_agent.assert_not_called()

    def test_interrupted_handover_revokes_and_retries_partial_cleanup(self):
        self.seat.start_agent.side_effect = KeyboardInterrupt
        self.seat.stop_agent.side_effect = OSError("fixture process still running")
        with self.assertRaises(KeyboardInterrupt):
            self.broker.open(LOGONS[0])
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.FAILED)
        with self.assertRaises(PermissionError):
            self.broker.open(LOGONS[0])
        self.seat.consume_authorized_local_resume.assert_not_called()
        self.seat.stop_agent.side_effect = None
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.LOCAL_RESUME_REQUIRED)
        self.assertEqual(self.seat.stop_agent.call_count, 2)

    def test_agent_or_protection_loss_revokes_lease_and_recovers(self):
        first = self.broker.open(LOGONS[0])
        self.seat.agent_healthy.return_value = False
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-2].reason, "agent-or-protection-lost")
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.DISCONNECTED)
        with self.assertRaises(ValueError):
            self.broker.activity(first)
        self.seat.agent_healthy.return_value = True
        resumed = self.broker.reconnect(LOGONS[0], first.identifier)
        self.seat.independent_protection.return_value = None
        with self.assertRaises(ValueError):
            self.broker.activity(resumed)
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.FAILED)
        self.seat.independent_protection.return_value = Protection(self.desktop, True, True, True)
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.DISCONNECTED)

    def test_transport_cleanup_failure_prevents_reconnect(self):
        first = self.broker.open(LOGONS[0])
        self.seat.release_input.side_effect = OSError("partial release")
        self.seat.stop_agent.side_effect = OSError("partial stop")
        self.assertEqual(self.broker.transport_failed(first).state, SessionState.FAILED)
        self.assertEqual(self.broker.lifecycle[-2].reason, "transport-failed")
        with self.assertRaises(PermissionError):
            self.broker.reconnect(LOGONS[0], first.identifier)
        self.seat.stop_agent.side_effect = None
        with self.assertRaises(PermissionError):
            self.broker.reconnect(LOGONS[0], first.identifier)
        self.seat.release_input.side_effect = None
        self.assertEqual(self.broker.reconnect(LOGONS[0], first.identifier).state, SessionState.CONNECTED)

    def test_desktop_replacement_does_not_authorize_new_console(self):
        first = self.broker.open(LOGONS[0])
        self.broker.disconnect(first)
        self.seat.observe.return_value = replace(self.desktop, instance="new-seat")
        with self.assertRaises(PermissionError):
            self.broker.reconnect(LOGONS[0], first.identifier)
        self.seat.protect.assert_called_once_with(self.desktop)
        self.seat.start_agent.assert_called_once_with(self.desktop)
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.FAILED)

    def test_trusted_retirement_releases_reservation_after_agent_stops(self):
        first = self.broker.open(LOGONS[0])
        self.seat.observe.return_value = None
        self.seat.desktop_retired.return_value = True
        self.broker.supervise()
        self.seat.stop_agent.assert_called_once_with(self.desktop)
        self.assertEqual(self.broker.lifecycle[-1].reason, "desktop-retired")
        with self.assertRaises(StartupRequired):
            self.broker.open(LOGONS[1])
        replacement = Desktop("synthetic-rdp-1101", "synthetic-seat-b")
        self.seat.observe.return_value = replacement
        self.seat.desktop_retired.return_value = False
        self.seat.independent_protection.return_value = Protection(replacement, True, True, True)
        self.assertNotEqual(self.broker.open(LOGONS[1]).identifier, first.identifier)

    def test_resource_limit_ends_remote_access_and_preserves_desktop(self):
        first = self.broker.open(LOGONS[0])
        self.seat.agent_usage.return_value = ResourceUsage(11, 2, 0)
        self.broker.supervise()
        self.assertEqual(self.broker.lifecycle[-2].reason, "resource-limit")
        with self.assertRaises(PermissionError):
            self.broker.reconnect(LOGONS[0], first.identifier)
        self.seat.stop_agent.assert_called_once_with(self.desktop)
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.LOCAL_RESUME_REQUIRED)

    def test_stock_hyprland_fails_closed(self):
        broker = WorkstationBroker(HyprlandSeat(lambda: self.desktop), BINDINGS, ROLES)
        with self.assertRaisesRegex(PermissionError, "Selective console protection is blocked"):
            broker.open(LOGONS[0])
        self.assertEqual(broker.lifecycle, ())


class WorkstationPolicyTests(unittest.TestCase):
    def test_deployment_and_control_center_remain_offline(self):
        values = remote_desktop.validate(POLICY)
        self.assertEqual(remote_desktop.validate(values), values)
        plan = remote_desktop.deployment_plan(values)
        self.assertFalse(plan["enabled"] or plan["firewall"]["apply"])
        self.assertTrue(plan["tls_required"] and plan["nla_required"])
        self.assertEqual(plan["workstation"]["interactive_owners"], 1)
        self.assertEqual(plan["workstation"]["console_handover"], "BLOCKED")
        self.assertEqual(plan["hypr_rdp"]["limits"]["reconnect_seconds"], 20)
        with (patch("oe.diagnostics.services", return_value={}),
              patch("oe.remote_desktop.rdp_qualification.detect", return_value={})):
            with tempfile.TemporaryDirectory() as work:
                policy = Path(work) / "policy.json"
                policy.write_text(json.dumps(POLICY), encoding="utf-8")
                view = model.Backend(Store(Path(work) / "state"), None).remote(Event(), policy_path=policy)
            self.assertEqual(dict(view.rows)["Interactive desktop owners"], "1")
            self.assertEqual(dict(view.rows)["Disconnected timeout (seconds)"], "20")
            self.assertEqual(dict(view.rows)["Inbound RDP"].code, "BLOCKED")
            self.assertEqual(dict(view.rows)["Certificate status"].code, "MISSING_STORE")
            self.assertIn("RDP_CONSOLE_PROTECTION", view.advanced["production_readiness"]["blocked_by"])

    def test_tls_cli_and_deployment_review_use_the_same_policy_identity(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            policy = root / "policy.json"
            policy.write_text(json.dumps(POLICY), encoding="utf-8")
            state_dir = root / "state"
            state_dir.mkdir(mode=0o700)
            store = state_dir / "rdp-tls"
            store.mkdir(mode=0o700)
            ready = subprocess.check_output(
                [sys.executable, "-B", "-m", "oe.rdp_tls", "prepare", "--policy", str(policy),
                 "--directory", str(store)], timeout=15)
            self.assertEqual(json.loads(ready)["state"], "READY")
            review = subprocess.check_output(
                [sys.executable, "-B", "-m", "oe", "remote-desktop", "--deployment-plan",
                 "--policy", str(policy), "--tls-directory", str(store)], timeout=15)
            report = json.loads(review)
            self.assertFalse(report["enabled"])
            self.assertEqual(report["workstation"]["tls"]["readiness"], json.loads(ready))
            with patch("oe.diagnostics.services", return_value={}):
                view = model.Backend(Store(state_dir), None).remote(Event(), policy_path=policy)
            self.assertEqual(dict(view.rows)["Certificate expiration"], json.loads(ready)["expires_at"])

    def test_invalid_activation_channels_group_and_unbounded_policy(self):
        for overrides in ({"enabled": True}, {"mode": "off"}, {"nla_required": False},
                          {"authorization_group": None}, {"max_connections": 2}, {"port": 14489},
                          {"hypr_rdp": {"clipboard": "bidirectional"}},
                          {"workstation": {"disconnected_timeout": 0}}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                remote_desktop.validate(POLICY | overrides)

    def test_disabled_fixture_policy_denies_startup(self):
        values = remote_desktop.validate(POLICY | {"workstation": {}})
        seat = create_autospec(Seat, instance=True)
        with self.assertRaises(PermissionError):
            rdp_workstation_policy.fixture_broker(values, seat, BINDINGS, ROLES)
        seat.observe.assert_not_called()

    def test_read_only_harness_reports_only_counts_and_blockers(self):
        source = Path(__file__).resolve().parents[1] / "tools/rdp-workstation-seat.py"
        inventory = runpy.run_path(str(source))["inventory"]
        with patch("subprocess.run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=b'[{"name":"fixture-display","dpmsStatus":false}]',
                stderr=b"")) as command:
            report = inventory("dedicated-instance", "/tmp/runtime")
            command.assert_called_once()
            self.assertEqual(command.call_args.args[0][-2:], ["monitors", "all"])
            self.assertEqual(report["listed_output_count"], 1)
            self.assertEqual(report["selective_console_protection"], "BLOCKED")
            self.assertNotIn("fixture-display", str(report))
            with self.assertRaises(ValueError):
                inventory("..", "/tmp/runtime")
