# SPDX-License-Identifier: MIT
"""Unit tests for oe.screen_lock and ScreenLock Group Policy integration."""

from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from oe import group_policy as gp, screen_lock, services_apply as sa


class ScreenLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.programs = {"hypridle", "hyprlock"}
        which = patch("oe.screen_lock.shutil.which",
                      side_effect=lambda name: f"/usr/bin/{name}" if name in self.programs else None)
        which.start()
        self.addCleanup(which.stop)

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
            {"OE_RDP_REMOTE_SESSION": "1"},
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

    def test_missing_programs_are_reported_never_active(self):
        for programs, missing in (({"hyprlock"}, ["hypridle"]), ({"hypridle"}, ["hyprlock"]), (set(), ["hypridle", "hyprlock"])):
            self.programs = {"hypridle", "hyprlock"}
            screen_lock.apply({"enabled": True}, root=self.root)
            self.programs = programs  # removed after the policy was applied
            st = screen_lock.status(self.root)
            self.assertEqual((st["available"], st["active"], st["missing"]), (False, False, missing))
            with self.assertLogs("oe.screen_lock", "WARNING"):
                self.assertEqual(screen_lock.run_idle(root=self.root, env={}, run=self.fail), 0)
            lines = screen_lock.apply({"enabled": True, "banner_enabled": True, "banner_text": "Notice"}, root=self.root)
            self.assertIn("not available", lines[0])
            st = screen_lock.status(self.root)
            self.assertEqual((st["enabled"], st["service_enabled"], st["banner_present"]), (False, False, True))

    def test_hyprland_of_the_screen_is_chosen_not_the_remote_one(self):
        runtime, proc = self.root / "run", self.root / "proc"
        cgroups = {"11": "0::/user.slice/user-1000.slice/user@1000.service/session.slice/wayland-wm@hyprland.service",
                   "22": "0::/user.slice/user-1000.slice/session-7.scope"}
        for pid, display in (("11", "wayland-1"), ("22", "wayland-2"), ("33", "wayland-3")):
            folder = runtime / "hypr" / f"sig{pid}"
            folder.mkdir(parents=True)
            (folder / "hyprland.lock").write_text(f"{pid}\n{display}\n")
            if pid in cgroups:
                (proc / pid).mkdir(parents=True)
                (proc / pid / "cgroup").write_text(cgroups[pid])

        def service(name):
            return lambda cmd, **_kwargs: CompletedProcess(cmd, 0, f"{name}\n", "")

        env = {"XDG_RUNTIME_DIR": str(runtime), "WAYLAND_DISPLAY": "wayland-2"}
        both = screen_lock.hyprland_instances(env, proc=proc, run=service("oe-rdp"))
        self.assertEqual([(i["display"], i["remote"]) for i in both], [("wayland-1", False), ("wayland-2", True)])
        tty = screen_lock.hyprland_instances(env, proc=proc, run=service("login"))
        self.assertEqual([i["remote"] for i in tty], [False, False])

        screen_lock.apply({"enabled": True}, root=self.root)
        started = []

        def start(cmd, env=None):
            started.append((env["WAYLAND_DISPLAY"], env["HYPRLAND_INSTANCE_SIGNATURE"]))
            return 0

        screen_lock.run_idle(root=self.root, env=env, run=start, instances=both)
        self.assertEqual(started, [("wayland-1", "sig11")])
        screen_lock.run_idle(root=self.root, env=env, run=start, instances=both[1:])
        self.assertEqual(len(started), 1)

    def test_gpo_without_programs_reports_and_retries(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        cfg = gp.settings(gp.merge([({"guid": "{SL}", "name": "SL", "link": "", "omarchy_settings": 1},
                                     [(K + "\\ScreenLock", "Enabled", 1)])]), "example.com")
        host = sa.Host(self.root)
        self.programs = set()
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual((changed, errors), ([], []))
        self.assertIn("not available", " ".join(lines))
        self.programs = {"hypridle", "hyprlock"}
        self.assertIn("screen_lock", gp.apply(host, sa._write, sa._restore, sa._ok, cfg)[1])
        self.assertTrue(screen_lock.status(self.root)["active"])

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
