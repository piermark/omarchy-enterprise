# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import create_autospec, patch

from oe import hypr_rdp, remote_desktop
from oe.control_center import model
from oe.remote_broker_model import CredSSPLogon, DirectoryRoles
from oe.remote_session_model import ResourceUsage, SessionState
from oe.state import Store


POLICY = {"version": 2, "mode": "strict", "backend": "hypr-rdp"}
ROLES = DirectoryRoles(*(f"S-1-5-21-1-2-3-{rid}" for rid in (100, 101, 102)))
OWNERS = {f"S-1-5-21-1-2-3-{rid}": rid for rid in (1000, 1001, 1002)}


class ConfigurationTests(unittest.TestCase):
    def test_default_channels_and_ports(self):
        policy = remote_desktop.validate(POLICY)
        settings = policy["hypr_rdp"]
        self.assertEqual(policy["port"], 3389)
        self.assertFalse(any(policy["devices"].values()))
        self.assertEqual((settings["audio_mode"], settings["clipboard"], settings["file_transfer_mode"]),
                         ("off", "off", "off"))
        with patch.object(remote_desktop, "port_conflict") as socket_probe:
            plan = remote_desktop.deployment_plan(POLICY | {"port": 13389})
            socket_probe.assert_not_called()
        self.assertEqual(plan["listener"]["port"], 13389)
        self.assertEqual(plan["hypr_rdp"]["ports"]["laboratory"], 13389)
        self.assertFalse(plan["enabled"])
        self.assertFalse(plan["firewall"]["apply"])
        self.assertTrue(plan["nla_required"] and plan["tls_required"])
        self.assertFalse(plan["hypr_rdp"]["channels"]["clipboard_disable_supported"])

    def test_graphics_profiles_and_upstream_configuration(self):
        for profile, fps, bitrate, frames in (("low-bandwidth", 15, 2_000_000, 2),
                                                ("balanced", 30, 10_000_000, 3),
                                                ("high-motion", 60, 16_000_000, 3)):
            with self.subTest(profile=profile):
                settings = remote_desktop.validate(POLICY | {"hypr_rdp": {"profile": profile}})["hypr_rdp"]
                options = hypr_rdp.upstream_options(settings)
                self.assertEqual((options["fps"], options["bitrate"], options["max_frames_in_flight"]),
                                 (fps, bitrate, frames))
                self.assertEqual((options["egfx_codec"], options["resolution"]), ("avc420", "1920x1080"))
        custom = {"dynamic_resolution": True, "resolution": None, "capture_mode": "ext",
                  "audio_mode": "redirect", "h264_backend": "software", "keyboard_layout_policy": "client",
                  "clipboard": "bidirectional", "file_transfer_mode": "to-client"}
        plan = remote_desktop.deployment_plan(POLICY | {"hypr_rdp": custom})["hypr_rdp"]
        options = plan["upstream_options"]
        for key in ("capture_mode", "audio_mode", "h264_backend", "keyboard_layout_policy", "file_transfer_mode"):
            self.assertEqual(options[key], custom[key])
        self.assertTrue({"resolution", "output", "clipboard", "auth_mode"}.isdisjoint(options))
        self.assertEqual(plan["graphics"]["hardware_encoding"], "DISABLED")
        self.assertTrue(any("initial headless size" in blocker for blocker in plan["blockers"]))

    def test_invalid_settings_and_activation(self):
        for custom in (None, {"output": "DP-1"}, {"h264_backend": ["auto"]}, {"capture_mode": "auto"},
                       {"resolution": "8000x8000"}, {"resolution": "641x480"}, {"resolution": None},
                       {"dynamic_resolution": True}, {"audio_mode": "microphone"}, {"file_transfer_mode": "both"},
                       {"reconnect_seconds": True}, {"reconnect_seconds": 301},
                       {"resources": {"memory_bytes": None}}, {"resources": {"disk_bytes": 0}},
                       {"resources": {"per_owner": 5}}, {"resources": {"gpu_permissions": "unrestricted"}}):
            with self.subTest(custom=custom), self.assertRaises(ValueError):
                remote_desktop.validate(POLICY | {"hypr_rdp": custom})
        for override in ({"backend": "xrdp", "hypr_rdp": {}}, {"port": True}, {"enabled": True},
                         {"nla_required": False}, {"tls_required": False}, {"devices": {"drive": True}}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                remote_desktop.validate(POLICY | override)
        with self.assertRaisesRegex(ValueError, "AD_RDP_AUTHENTICATION=BLOCKED"):
            remote_desktop.validate({"version": 1, "backend": "hypr-rdp", "enabled": True})

    def test_backend_discovery_and_control_center_remain_read_only(self):
        unit = remote_desktop.PRODUCTION_UNIT
        detected = {"executable": "trusted", "package_version": "0.1.9-1"}
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root) / "state")
            saved = remote_desktop.validate(POLICY | {"port": 13389})
            with store.locked():
                store.change(**{"profile.json": json.dumps({"remote_desktop": saved})})
            candidate_path = Path(root) / "policy.json"
            candidate_path.write_text(json.dumps(POLICY | {"port": 14489}), encoding="utf-8")
            with (patch.dict(os.environ, {"PATH": ""}),
                  patch("oe.rdp_qualification.detect", return_value=detected),
                  patch("oe.diagnostics.services",
                        return_value={unit: {"unit": "CONFIGURED", "activity": "ACTIVE"}})):
                backend = model.Backend(store, None)
                view = backend.remote(Event())
                preview = backend.remote(Event(), policy_path=candidate_path).advanced["deployment_plan"]
            self.assertEqual(preview["listener"]["port"], 14489)
            self.assertFalse(preview["enabled"])
            self.assertEqual(json.loads(store.snapshot()["profile.json"])["remote_desktop"], saved)
        report = view.advanced
        self.assertFalse(report["hypr_rdp"]["discovery"]["command_available"])
        self.assertEqual(report["hypr_rdp"]["discovery"]["package_version"], "0.1.9-1")
        self.assertEqual(report["hypr_rdp"]["AD_RDP_AUTHENTICATION"], "BLOCKED")
        self.assertFalse(report["deployment_readiness"]["ready"])
        rows = dict(view.rows)
        self.assertEqual(rows["Native RDP service"].code, "ACTIVE")
        self.assertEqual(rows["AD RDP authentication"].code, "BLOCKED")
        self.assertEqual(rows["Hardware acceleration"].code, "NOT TESTED")
        self.assertEqual(rows["Planned TCP port"], "13389")
        with (patch("shutil.which", side_effect=lambda command: command if command == "hypr-rdp" else None),
              patch("oe.rdp_qualification.detect", return_value=detected)):
            report = remote_desktop.diagnostics(remote_desktop.validate(POLICY))
        self.assertTrue(report["hypr_rdp"]["discovery"]["command_available"])
        self.assertFalse(report["qualified_backend"])


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.processes = create_autospec(hypr_rdp.FixtureProcesses, instance=True, spec_set=True)
        self.processes.running.return_value = True
        self.processes.usage.return_value = ResourceUsage(0, 0, 0)
        self.broker = hypr_rdp.SyntheticBroker(
            self.processes, OWNERS, ROLES, {"reconnect_seconds": 20, "resources": {"memory_bytes": 100}},
            capacity=2, idle_timeout=60, clock=lambda: self.now)
        self.logons = [CredSSPLogon(sid, frozenset((ROLES.login, ROLES.terminate)),
                                   True, "kerberos", True, True) for sid in OWNERS]

    def test_admission_failure_precedes_desktop_start(self):
        with self.assertRaises(PermissionError):
            self.broker.open(CredSSPLogon(next(iter(OWNERS)), frozenset((ROLES.login,)),
                                         True, "kerberos", True, False))
        self.assertEqual(self.broker.lifecycle, ())
        self.processes.start.assert_not_called()

    def test_owned_sessions_limits_disconnect_and_reconnect(self):
        first = self.broker.open(self.logons[0])
        second = self.broker.open(self.logons[1])
        self.assertNotEqual(first.owner, second.owner)
        self.assertNotEqual(first.identifier, second.identifier)
        self.assertEqual(self.processes.start.call_count, 2)
        session, options = self.processes.start.call_args.args
        self.assertEqual((session.owner, options["resolution"]), (second.owner, "1920x1080"))
        for logon in (self.logons[0], self.logons[2]):
            with self.assertRaisesRegex(ValueError, "Session limit"):
                self.broker.open(logon)
        self.assertFalse(self.broker.allows_clipboard(first, "client-to-session", "text/plain", 1))
        self.assertFalse(self.broker.allows_drive(first, "fixture-share", write=False))
        self.broker.disconnect(first)
        self.processes.release_input.assert_called_once()
        self.processes.stop.assert_not_called()
        with self.assertRaises(LookupError):
            self.broker.reconnect(self.logons[1], first.identifier)
        attached = self.broker.reconnect(self.logons[0], first.identifier)
        self.assertGreater(attached.attachment, first.attachment)
        self.assertEqual(self.processes.start.call_count, 2)
        with self.assertRaises(ValueError):
            self.broker.activity(first)
        self.assertEqual(self.broker.terminate(self.logons[0], attached.identifier).state, SessionState.TERMINATED)
        self.assertEqual(self.processes.stop.call_args.kwargs, {"grace_seconds": 10})
        self.processes.cleanup.assert_called_once()

    def test_idle_and_retention_deadlines(self):
        first = self.broker.open(self.logons[0])
        second = self.broker.open(self.logons[1])
        self.broker.disconnect(second)
        self.now = 20
        self.broker.supervise()
        self.assertEqual(self.processes.cleanup.call_args.args[0].identifier, second.identifier)
        self.now = 30
        self.broker.activity(first)
        self.now = 60
        self.broker.supervise()
        self.assertEqual(self.processes.cleanup.call_count, 1)
        self.now = 90
        self.broker.supervise()
        self.assertEqual(self.processes.cleanup.call_args.args[0].identifier, first.identifier)
        self.assertEqual(self.broker.lifecycle[-1].state, SessionState.TERMINATED)

    def test_supervisor_enforces_samples_and_reaps_process_exit(self):
        first = self.broker.open(self.logons[0])
        second = self.broker.open(self.logons[1])
        self.processes.running.side_effect = lambda session: session.owner == first.owner
        self.processes.usage.return_value = ResourceUsage(101, 0, 0)
        self.broker.supervise()
        self.assertEqual(self.processes.cleanup.call_count, 2)
        failed = [event.identifier for event in self.broker.lifecycle if event.state == SessionState.FAILED]
        self.assertEqual(failed, [first.identifier, second.identifier])

    def test_partial_start_cleanup_and_retry(self):
        self.processes.start.side_effect = RuntimeError("partial start")
        self.processes.cleanup.side_effect = OSError("fixture still busy")
        with self.assertRaises(OSError):
            self.broker.open(self.logons[0])
        failed = self.broker.lifecycle[-1]
        self.assertEqual(failed.state, SessionState.FAILED)
        self.processes.stop.assert_called_once()
        with self.assertRaisesRegex(ValueError, "Session limit"):
            self.broker.open(self.logons[0])
        self.processes.cleanup.side_effect = None
        self.broker.terminate(self.logons[0], failed.identifier)
        self.assertEqual(self.processes.cleanup.call_count, 2)
        self.processes.start.side_effect = None
        self.assertEqual(self.broker.open(self.logons[0]).state, SessionState.CONNECTED)


if __name__ == "__main__":
    unittest.main()
