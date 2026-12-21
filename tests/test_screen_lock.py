# SPDX-License-Identifier: MIT
"""Unit tests for oe.screen_lock and ScreenLock Group Policy integration."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from oe import group_policy as gp, screen_lock, services_apply as sa


class ScreenLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default_writes_nothing(self):
        st = screen_lock.status(self.root)
        self.assertFalse(st["enabled"])
        self.assertFalse(st["banner_present"])
        self.assertFalse(st["service_enabled"])
        lines = screen_lock.apply({"enabled": False, "banner_enabled": False}, root=self.root)
        self.assertEqual(lines, ["Screen lock & login banner: off (unchanged)"])
        self.assertFalse((self.root / screen_lock.HYPRIDLE_CONF.lstrip("/")).exists())
        self.assertFalse((self.root / screen_lock.BANNER_CONF.lstrip("/")).exists())

    def test_apply_lock_and_banner_and_disable_cleanly(self):
        screen_lock.apply({
            "enabled": True,
            "idle_timeout_minutes": 15,
            "dpms_off_minutes": 20,
            "banner_enabled": True,
            "banner_title": "Authorized Use Only",
            "banner_text": "All activity may be monitored.",
        }, root=self.root)
        st = screen_lock.status(self.root)
        self.assertTrue(st["enabled"])
        self.assertTrue(st["hypridle_policy_present"])
        self.assertTrue(st["service_enabled"])
        self.assertTrue(st["banner_present"])

        conf = (self.root / screen_lock.HYPRIDLE_CONF.lstrip("/")).read_text(encoding="utf-8")
        self.assertIn("timeout = 900", conf)
        self.assertIn("timeout = 1200", conf)
        banner = (self.root / screen_lock.BANNER_CONF.lstrip("/")).read_text(encoding="utf-8")
        self.assertIn("title=Authorized Use Only", banner)
        self.assertIn("text=All activity may be monitored.", banner)

        screen_lock.disable(root=self.root)
        st2 = screen_lock.status(self.root)
        self.assertFalse(st2["enabled"])
        self.assertFalse(st2["hypridle_policy_present"])
        self.assertFalse(st2["service_enabled"])
        self.assertFalse(st2["banner_present"])

    def test_rdp_sessions_are_always_excluded(self):
        screen_lock.apply({"enabled": True, "idle_timeout_minutes": 5}, root=self.root)
        calls = []
        rdp_envs = [
            {"OE_RDP_SESSION": "1"},
            {"OE_RDP_SESSION_ID": "abc"},
            {"XDG_SESSION_CLASS": "rdp"},
            {"HYPRLAND_INSTANCE_SIGNATURE": "oe-rdp-123"},
            {"WAYLAND_DISPLAY": "oe-rdp-0"},
        ]
        with patch("oe.screen_lock.shutil.which", return_value="/usr/bin/hypridle"):
            for env in rdp_envs:
                self.assertTrue(screen_lock.is_rdp_session(env))
                self.assertEqual(screen_lock.run_idle(root=self.root, env=env, run=lambda c: calls.append(c) or 0), 0)
            self.assertEqual(calls, [])

            # Local console session runs hypridle with OE's managed config (never touching user config)
            self.assertFalse(screen_lock.is_rdp_session({"WAYLAND_DISPLAY": "wayland-1"}))
            screen_lock.run_idle(root=self.root, env={"WAYLAND_DISPLAY": "wayland-1"}, run=lambda c: calls.append(c) or 0)
            self.assertEqual(len(calls), 1)
            self.assertIn(str(self.root / screen_lock.HYPRIDLE_CONF.lstrip("/")), calls[0])

    def test_validation_rejects_bad_values(self):
        with self.assertRaises(screen_lock.Invalid):
            screen_lock.validate({"enabled": True, "idle_timeout_minutes": 0})
        with self.assertRaises(screen_lock.Invalid):
            screen_lock.validate({"enabled": True, "idle_timeout_minutes": 15, "dpms_off_minutes": 5})
        with self.assertRaises(screen_lock.Invalid):
            screen_lock.validate({"enabled": True, "lock_command": "rm -rf /"})

    def test_gpo_screen_lock_integration(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        entry = ({"guid": "{SL}", "name": "SL", "link": "", "omarchy_settings": 5}, [
            (K + "\\ScreenLock", "Enabled", 1),
            (K + "\\ScreenLock", "IdleTimeoutMinutes", 10),
            (K + "\\ScreenLock", "DpmsOffMinutes", 15),
            (K + "\\ScreenLock", "BannerEnabled", 1),
            (K + "\\ScreenLock", "BannerTitle", "Notice"),
            (K + "\\ScreenLock", "BannerText", "Authorized personnel only."),
        ])
        keys = gp.merge([entry])
        cfg = gp.settings(keys, "example.com")
        host = sa.Host(self.root)
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual(errors, [])
        self.assertIn("screen_lock", changed)
        self.assertTrue(screen_lock.status(self.root)["banner_present"])


if __name__ == "__main__":
    unittest.main()
