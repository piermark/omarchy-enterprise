# SPDX-License-Identifier: MIT
"""Unit tests for oe.update_policy and UpdatePolicy Group Policy integration."""

from datetime import datetime
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from oe import group_policy as gp, services_apply as sa, update_policy


class UpdatePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default_writes_nothing_and_does_not_run(self):
        st = update_policy.status(self.root)
        self.assertFalse(st["enabled"])
        self.assertFalse(st["timer_installed"])
        self.assertFalse(st["auto_reboot"])
        lines = update_policy.apply({"enabled": False}, root=self.root)
        self.assertEqual(lines, ["Update policy: off (unchanged)"])
        res = update_policy.run_policy(root=self.root)
        self.assertEqual(res["status"], "disabled")
        self.assertFalse(res["auto_reboot"])

    def test_window_matching_normal_and_overnight(self):
        doc = update_policy.validate({"enabled": True, "window_start": "02:00", "window_end": "05:00", "days": ["mon"]})
        # 2026-12-21 is Monday
        self.assertTrue(update_policy.in_window(doc, datetime(2026, 12, 21, 3, 30)))
        self.assertFalse(update_policy.in_window(doc, datetime(2026, 12, 21, 5, 0)))
        self.assertFalse(update_policy.in_window(doc, datetime(2026, 12, 22, 3, 30)))  # Tuesday

        night = update_policy.validate({"enabled": True, "window_start": "23:00", "window_end": "04:00", "days": ["mon"]})
        self.assertTrue(update_policy.in_window(night, datetime(2026, 12, 21, 23, 30)))
        self.assertTrue(update_policy.in_window(night, datetime(2026, 12, 21, 1, 0)))
        self.assertFalse(update_policy.in_window(night, datetime(2026, 12, 21, 12, 0)))

    def test_notify_mode_never_runs_pacman_syu(self):
        update_policy.apply({"enabled": True, "mode": "notify", "window_start": "00:00", "window_end": "00:00"}, root=self.root)
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            return CompletedProcess(cmd, 0, stdout="bash 5.2 -> 5.3\nvim 9.0 -> 9.1\n", stderr="")

        with patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = update_policy.run_policy(root=self.root, run=fake_run)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["pending_count"], 2)
        self.assertFalse(any("-Syu" in c for c in calls))

    def test_apply_mode_aborts_if_snapshot_missing_or_fails(self):
        update_policy.apply({
            "enabled": True,
            "mode": "apply",
            "window_start": "00:00",
            "window_end": "00:00",
            "snapshot_before_apply": True,
        }, root=self.root)
        calls = []
        with patch("oe.update_policy.shutil.which", side_effect=lambda n: None if n == "snapper" else f"/usr/bin/{n}"):
            res = update_policy.run_policy(root=self.root, run=lambda c, **k: calls.append(c))
        self.assertEqual(res["status"], "aborted_no_snapshot")
        self.assertEqual(calls, [])

    def test_apply_mode_excludes_domain_critical_and_never_reboots(self):
        update_policy.apply({
            "enabled": True,
            "mode": "apply",
            "window_start": "00:00",
            "window_end": "00:00",
            "snapshot_before_apply": True,
            "allow_domain_critical": False,
            "extra_excluded": ["linux"],
        }, root=self.root)
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            if "snapper" in cmd[0]:
                return CompletedProcess(cmd, 0, stdout="42\n", stderr="")
            return CompletedProcess(cmd, 0, stdout="", stderr="")

        with patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = update_policy.run_policy(root=self.root, run=fake_run)
        self.assertEqual(res["status"], "applied")
        self.assertEqual(res["pre_snapshot"], "42")
        self.assertFalse(res["auto_reboot"])
        pacman_cmd = [c for c in calls if "pacman" in c[0]][0]
        ignore_arg = pacman_cmd[pacman_cmd.index("--ignore") + 1]
        for critical in ("samba", "sssd", "krb5", "omarchy-enterprise", "oe-rdp", "linux"):
            self.assertIn(critical, ignore_arg.split(","))
        self.assertFalse(any("reboot" in " ".join(c) or "shutdown" in " ".join(c) for c in calls))

        # Disable removes systemd timer cleanly
        update_policy.disable(root=self.root)
        self.assertFalse(update_policy.status(self.root)["timer_installed"])

    def test_gpo_update_policy_integration(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        entry = ({"guid": "{UP}", "name": "UP", "link": "", "omarchy_settings": 5}, [
            (K + "\\UpdatePolicy", "Enabled", 1),
            (K + "\\UpdatePolicy", "Mode", "notify"),
            (K + "\\UpdatePolicy", "WindowStart", "03:00"),
            (K + "\\UpdatePolicy", "WindowEnd", "05:00"),
            (K + "\\UpdatePolicy", "SnapshotBeforeApply", 1),
            (K + "\\UpdatePolicy", "AllowDomainCritical", 0),
            (K + "\\UpdatePolicy\\ExtraExcluded", "1", "linux"),
        ])
        keys = gp.merge([entry])
        cfg = gp.settings(keys, "example.com")
        host = sa.Host(self.root)
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual(errors, [])
        self.assertIn("update_policy", changed)
        self.assertTrue(update_policy.status(self.root)["timer_enabled"])


if __name__ == "__main__":
    unittest.main()
