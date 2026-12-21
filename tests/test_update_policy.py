# SPDX-License-Identifier: MIT
"""Unit tests for oe.update_policy and UpdatePolicy Group Policy integration."""

from datetime import datetime
import fcntl
import os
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
            if cmd[0].endswith("loginctl"):
                self.fail("notify mode installs nothing: sessions do not matter")
            return CompletedProcess(cmd, 0, stdout="bash 5.2 -> 5.3\nvim 9.0 -> 9.1\n", stderr="")

        with patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = update_policy.run_policy(root=self.root, run=fake_run)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["pending_count"], 2)
        self.assertEqual([c for c in calls if c[0].endswith("pacman") and c[1] != "-Qo"], [])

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
            with self.assertLogs("oe.update_policy", "ERROR"):
                res = update_policy.run_policy(
                    root=self.root, run=lambda c, **k: calls.append(c) or CompletedProcess(c, 0, stdout="", stderr=""))
        self.assertEqual(res["status"], "aborted_no_snapshot")
        self.assertFalse(any("pacman" in c[0] for c in calls))

    def _run(self, pending="", code=0, *, bus=(), now=None, installed=None, fail=(), sessions=None, rdp_table=None, **settings):
        """One policy run with fake tools; bus: uids signed in; installed: what `pacman -Q` answers (default: pending);
        fail: the commands ("pacman -Su", "snapper create"...) that fail; sessions: {logind id: properties}."""
        update_policy.apply({"enabled": True, "mode": "apply", "window_start": "02:00", "window_end": "05:00",
                             **settings}, root=self.root)
        for uid in bus:
            (self.root / "run/user" / str(uid)).mkdir(parents=True, exist_ok=True)
            (self.root / "run/user" / str(uid) / "bus").touch()
        self.envs, self.timeouts, calls, notices = {}, {}, [], []
        if installed is None:
            installed = "".join(" ".join(line.split()[:2]) + "\n" for line in pending.splitlines())

        def fake_run(cmd, **kwargs):
            tool = cmd[0].rsplit("/", 1)[1]
            if tool == "runuser":
                notices.append(cmd)
                return CompletedProcess(cmd, 0, stdout="", stderr="")
            if cmd[1:2] == ["-Q"]:
                return CompletedProcess(cmd, 0, stdout=installed, stderr="")
            if cmd[1:2] == ["-Qo"]:
                return CompletedProcess(cmd, int(self.kernel_replaced), stdout="", stderr="")
            if cmd[1] == "list-sessions":
                return CompletedProcess(cmd, int("loginctl" in fail), stdout="".join(
                    f"{number} 1000 user1 - 1 user - no -\n" for number in sessions or {}), stderr="")
            if cmd[1] == "show-session":
                return CompletedProcess(cmd, 0, stdout=sessions[cmd[2]], stderr="")
            if tool == "oe-rdp-sessions":
                return CompletedProcess(cmd, int(rdp_table is None), stdout=rdp_table or "", stderr="")
            calls.append(cmd)
            if tool == "systemd-inhibit":
                tool, cmd = "pacman", cmd[-3:]
            what = f"{tool} {cmd[1]}"
            self.envs[what], self.timeouts[what] = kwargs.get("env"), kwargs.get("timeout")
            if what == "pacman -Sy":
                self._databases("new")
            if what == "pacman -Su" and self.installs:
                (self.root / "var/lib/pacman/local/bash-5.3-1").mkdir(parents=True)
            if what in fail:
                return CompletedProcess(cmd, 1, stdout="", stderr=self.errors.get(what, "error: " + what))
            if what == "pacman -Qu":
                return CompletedProcess(cmd, code or int(not pending), stdout=pending, stderr="")
            if what == "pacman -Su" and "linux-omarchy " in pending:
                self.kernel_replaced = True
            return CompletedProcess(cmd, 0, stdout=f"{self.snapshot}\n" if tool == "snapper" else "", stderr="")

        with patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"), \
             patch("oe.update_policy.pwd.getpwuid") as account:
            account.return_value.pw_name = "user1@example.com"
            account.return_value.pw_dir = "/home/example.com/user1"
            res = update_policy.run_policy(root=self.root, run=fake_run, now_dt=now or datetime(2026, 12, 21, 3, 0))
            self.status = update_policy.status(self.root, run=fake_run)
        return res, calls, notices

    def _databases(self, text):
        sync = self.root / "var/lib/pacman/sync"
        sync.mkdir(parents=True, exist_ok=True)
        (sync / "core.db").write_text(text)
        os.utime(sync / "core.db", (1000, 1000 if text == "old" else 2000))
        if text == "new":
            (sync / "added.db").write_text(text)

    errors = {}  # what the failing commands write, when it matters
    installs = False  # whether `pacman -Su` gets as far as changing a package
    kernel_replaced = False
    RDP = "var/lib/pacman/local/omarchy-enterprise-rdp-1.2.3-1"
    snapshot = 42
    SYNC, CHECK = ["/usr/bin/pacman", "-Sy", "--noconfirm"], ["/usr/bin/pacman", "-Qu"]
    UPGRADE = ["/usr/bin/systemd-inhibit", "--what=shutdown:sleep", "--mode=block", "--who=Omarchy Enterprise",
               "--why=System update in progress", "/usr/bin/pacman", "-Su", "--noconfirm"]  # no shutdown half-way
    DAY = datetime(2026, 12, 21, 9, 0)  # outside the window

    def _running_kernel(self):
        modules = self.root / "usr/lib/modules" / os.uname().release
        modules.mkdir(parents=True)
        (modules / "pkgbase").write_text("linux-omarchy\n")
        (modules / "modules.builtin").touch()

    def test_apply_mode_is_a_full_upgrade_after_the_snapshot(self):
        self._running_kernel()
        res, calls, notices = self._run("bash 5.2-1 -> 5.3-1\nlinux-firmware 1-1 -> 2-1\n", bus=(1000,))
        self.assertEqual((res["status"], res["pre_snapshot"], res["auto_reboot"]), ("applied", "42", False))
        self.assertEqual([c[0].rsplit("/", 1)[1] for c in calls], ["pacman", "pacman", "snapper", "systemd-inhibit", "snapper"])
        # One synchronisation: what is checked is what is installed.
        self.assertEqual((calls[0], calls[1], calls[3]), (self.SYNC, self.CHECK, self.UPGRADE))
        self.assertEqual(self.envs["pacman -Su"]["OMARCHY_ALLOW_DIRECT_PACMAN"], "1")  # else Omarchy's hook aborts it
        self.assertIsNone(self.timeouts["pacman -Su"])  # never killed half-way
        self.assertIsNone(self.timeouts["pacman -Sy"])  # nor with the database locked
        self.assertEqual((res["reboot_required"], notices), (False, []))
        update_policy.disable(root=self.root)
        self.assertFalse(update_policy.status(self.root)["timer_installed"])

    def test_kernel_is_updated_with_the_rest_and_only_asks_for_a_restart(self):
        self._running_kernel()
        res, calls, notices = self._run("bash 5.2-1 -> 5.3-1\nlinux-omarchy 1-1 -> 2-1\nlinux-omarchy-headers 1-1 -> 2-1\n",
                                        bus=(1000,))
        self.assertEqual((res["status"], res["reboot_required"], res["auto_reboot"]), ("applied", True, False))
        self.assertEqual([c[0].rsplit("/", 1)[1] for c in calls], ["pacman", "pacman", "snapper", "systemd-inhibit", "snapper"])
        calls.remove(self.UPGRADE)  # its --what=shutdown only refuses one
        self.assertFalse(any(word in " ".join(c) for c in calls + notices for word in ("reboot", "shutdown", "systemctl")))
        self.assertEqual([n[-2:] for n in notices], [["notice", "kernel"]])
        self.assertTrue(self.status["reboot_required"])
        # Later, outside the window: only who has not been told yet; after the restart nobody.
        self.assertEqual(self._run(now=self.DAY)[2], [])
        notices = self._run(now=self.DAY, bus=(1001,))[2]
        self.assertEqual(len(notices), 1)
        self.assertIn("XDG_RUNTIME_DIR=/run/user/1001", notices[0])
        self.kernel_replaced = False
        res, _calls, notices = self._run(now=self.DAY, bus=(1002,))
        self.assertEqual((res["reboot_required"], notices), (False, []))

    def test_reboot_is_required_when_the_running_kernel_modules_are_gone(self):
        with patch("oe.update_policy.shutil.which", return_value="/usr/bin/pacman"):
            self.assertFalse(update_policy.reboot_required(self.root))  # no kernel installed: a container
            other = self.root / "usr/lib/modules/0.0.1-other"
            other.mkdir(parents=True)
            (other / "pkgbase").write_text("linux-omarchy\n")
            self.assertTrue(update_policy.reboot_required(self.root))

    def test_without_incoming_remote_desktop_hyprland_is_updated(self):
        res, calls, _notices = self._run("hyprland 1-1 -> 2-1\naquamarine 1-1 -> 2-1\nhyprutils 1-1 -> 2-1\n")
        self.assertEqual((res["status"], calls[3]), ("applied", self.UPGRADE))

    def test_held_hyprland_is_forgotten_when_remote_desktop_is_removed(self):
        package = self.root / self.RDP
        package.mkdir(parents=True)
        with self.assertLogs("oe.update_policy", "WARNING"):
            self._run("hyprland 1-1 -> 2-1\n")
        self.assertEqual(self.status["held"], ["hyprland"])
        package.rmdir()
        self._run(now=self.DAY, installed="hyprland 1-1\n")
        self.assertEqual(self.status["held"], [])

    def test_critical_updates_install_nothing_and_warn_each_user_once(self):
        (self.root / self.RDP).mkdir(parents=True)
        for name in ("hyprland", "aquamarine", "hyprutils", "samba", "sssd", "krb5", "omarchy", "omarchy-settings"):
            with self.assertLogs("oe.update_policy", "WARNING"):
                res, calls, notices = self._run(f"linux-omarchy 1-1 -> 2-1\n{name} 1-1 -> 2-1\n", bus=(1000,))
            self.assertEqual((res["status"], res["held"], res["pending_count"]), ("held_critical", [name], 2))
            self.assertEqual(calls, [self.SYNC, self.CHECK])
            self.assertEqual([n[-3:] for n in notices], [["notice", "held", name]])
            self.assertEqual(self.status["held"], [name])
        waiting = "omarchy-settings 1-1\n"
        self.assertEqual(self._run(now=self.DAY, installed=waiting)[2], [])  # already told
        self.assertEqual(len(self._run(now=self.DAY, installed=waiting, bus=(1001,))[2]), 1)
        self.assertEqual(self._run(now=self.DAY, installed="omarchy-settings 2-1\n", bus=(1002,))[2], [])  # updated by hand
        self.assertEqual(self.status["held"], [])

    def test_extra_packages_hold_and_the_administrator_can_allow_critical_ones(self):
        with self.assertLogs("oe.update_policy", "WARNING"):
            self.assertEqual(self._run("vim 1-1 -> 2-1\n", extra_excluded=["vim"])[0]["held"], ["vim"])
        self.assertEqual(self._run("samba 1-1 -> 2-1\n", allow_domain_critical=True)[1][3], self.UPGRADE)

    def test_nothing_to_do_or_failed_check_installs_nothing(self):
        res, calls, _notices = self._run("")
        self.assertEqual((res["status"], calls), ("up_to_date", [self.SYNC, self.CHECK]))
        self.assertEqual(self._run("vim 1-1 -> 2-1 [ignored]\n")[0]["status"], "up_to_date")
        for fail in ("pacman -Sy", "pacman -Qu", "loginctl"):
            with self.assertLogs("oe.update_policy", "ERROR"):
                res, calls, _notices = self._run("bash 1-1 -> 2-1\n", fail=(fail,))
            self.assertEqual(res["status"], "check_failed")
            self.assertNotIn(self.UPGRADE, calls)

    def test_an_open_remote_desktop_session_postpones_the_update(self):
        header = "UID USER KIND AGENT CLIENT CONNECTED DISCONNECTED\n"
        remote = {"3": "Service=greetd\nState=active\n", "7": "Service=oe-rdp\nState=active\n"}
        connected = header + "1000 user 1@example.com seat 42 198.51.100.7:16214 0h05m -\n"
        with self.assertLogs("oe.update_policy", "ERROR"):
            self._run("bash 1-1 -> 2-1\n", fail=("pacman -Su",))
        for kwargs in ({"sessions": remote}, {"rdp_table": connected}):
            res, calls, _notices = self._run("bash 1-1 -> 2-1\n", **kwargs)
            self.assertEqual((res["status"], calls), ("rdp_session_open", []))
            self.assertTrue(self.status["rdp_skipped_at"])
            self.assertEqual(self.status["failure"]["rollback_snapshot"], "42")  # still to be solved
        res, calls, _notices = self._run(
            "bash 1-1 -> 2-1\n", rdp_table=header + "1000 user1 seat 42 - - 0h05m\n",
            sessions={"3": "Service=greetd\nState=active\n", "7": "Service=oe-rdp\nState=closing\n"})
        self.assertEqual((res["status"], calls[-2]), ("applied", self.UPGRADE))
        self.assertEqual((self.status["rdp_skipped_at"], self.status["failure"]), (None, {}))

    def test_the_databases_are_put_back_when_nothing_is_installed(self):
        sync, copy = self.root / "var/lib/pacman/sync", self.root / update_policy.SYNC_COPY.lstrip("/")
        lock = self.root / "var/lib/pacman/db.lck"

        def after(pending, *fail, level="ERROR"):
            for path in sync.glob("*"):
                path.unlink()
            self._databases("old")
            with self.assertLogs("oe.update_policy", level):
                res = self._run(pending, fail=fail)[0]
            self.assertEqual((copy / "core.db").read_text(), "old")
            return res, {path.name: path.read_text() for path in sync.iterdir()}

        old, new = {"core.db": "old"}, {"core.db": "new", "added.db": "new"}
        self.assertEqual(after("samba 1-1 -> 2-1\n", level="WARNING")[1], old)
        self.assertEqual((sync / "core.db").stat().st_mtime, 1000)
        for fail in ("pacman -Sy", "pacman -Qu", "snapper create", "pacman -Su"):
            self.assertEqual(after("bash 5.2-1 -> 5.3-1\n", fail)[1], old, fail)
            self.assertFalse(lock.exists())
        # Another pacman is at work: its databases are not touched, and the result says so.
        lock.touch()
        res, databases = after("samba 1-1 -> 2-1\n", level="WARNING")
        self.assertEqual((res["databases_restored"], databases, lock.exists()), (False, new, True))
        lock.unlink()
        # Packages were already replaced: the new databases are the ones that match.
        self.installs = True
        self.assertEqual(after("bash 5.2-1 -> 5.3-1\n", "pacman -Su")[1], new)

    def test_the_databases_stay_new_after_an_update_and_are_saved_before_the_synchronisation(self):
        self._databases("old")
        self.assertEqual(self._run("bash 5.2-1 -> 5.3-1\n")[0]["status"], "applied")
        self.assertEqual((self.root / "var/lib/pacman/sync/core.db").read_text(), "new")
        with patch("oe.update_policy._save_databases", side_effect=OSError("disk full")), \
             self.assertLogs("oe.update_policy", "ERROR"):
            res, calls, _notices = self._run("bash 5.2-1 -> 5.3-1\n")
        self.assertEqual((res["status"], calls), ("check_failed", []))

    def test_a_warning_after_seven_days_of_open_remote_desktop_sessions(self):
        remote, start = {"7": "Service=oe-rdp\nState=online\n"}, 1_800_000_000
        for days, expected in ((0, None), (7, None), (8, 8), (12, 12)):
            with patch("oe.update_policy.time.time", return_value=start + days * 86400):
                res, calls, notices = self._run("bash 1-1 -> 2-1\n", sessions=remote, bus=(1000,))
            self.assertEqual((res["status"], calls, notices), ("rdp_session_open", [], []))  # nothing is forced
            self.assertEqual(self.status["rdp_postponed_days"], expected)
        self._run("bash 1-1 -> 2-1\n")
        self.assertIsNone(self.status["rdp_postponed_days"])
        with patch("oe.update_policy.time.time", return_value=start + 20 * 86400):
            self._run("bash 1-1 -> 2-1\n", sessions=remote)
        self.assertIsNone(self.status["rdp_postponed_days"])  # counted again from here

    def test_failures_are_told_once_with_the_snapshot_to_go_back_to(self):
        def failed_run(*fail, **kwargs):
            with self.assertLogs("oe.update_policy", "ERROR"):
                return self._run("bash 1-1 -> 2-1\n", fail=fail, bus=(1000,), **kwargs)

        res, calls, notices = failed_run("snapper create")
        self.assertEqual((res["status"], calls[-1][0]), ("aborted_snapshot_failed", "/usr/bin/snapper"))
        self.assertEqual([n[-3:] for n in notices], [["notice", "failed", "aborted_snapshot_failed"]])
        res, _calls, notices = failed_run("pacman -Su")
        self.assertEqual((res["status"], res["returncode"], res["detail"]), ("failed", 1, "error: pacman -Su"))
        self.assertEqual([n[-4:] for n in notices], [["notice", "failed", "failed", "42"]])
        # The next attempt starts from what the first one left: the way back is still the first snapshot.
        self.snapshot = 43
        res, _calls, notices = failed_run("pacman -Su")
        self.assertEqual((res["pre_snapshot"], res["rollback_snapshot"], notices), ("43", "42", []))
        self.assertEqual([n[-1] for n in self._run(now=self.DAY, bus=(1001,))[2]], ["42"])  # who signs in later
        self.assertEqual(self._run("bash 1-1 -> 2-1\n", bus=(1002,))[2], [])
        self.assertEqual(self.status["failure"], {})

    def test_a_busy_pacman_or_a_refused_shutdown_block_is_tried_again_not_a_failure(self):
        pending = "bash 5.2-1 -> 5.3-1\n"
        locked = "error: failed to init transaction (unable to lock database)\nerror: could not lock database: File exists\n"
        refused = "Failed to inhibit: Access denied\n"
        for what, error, status in (
                ("pacman -Sy", "error: failed to synchronize all databases (unable to lock database)\n", "pacman_busy"),
                ("pacman -Su", locked, "pacman_busy"), ("pacman -Su", refused, "shutdown_not_blocked")):
            self.errors = {what: error}
            self._databases("old")
            with self.assertLogs("oe.update_policy", "WARNING") as logs:
                res, _calls, notices = self._run(pending, bus=(1000,), fail=(what,))
            self.assertEqual((res["status"], res.get("rollback_snapshot")), (status, None))
            self.assertEqual([record.levelname for record in logs.records], ["WARNING"])
            self.assertEqual((self.root / "var/lib/pacman/sync/core.db").read_text(), "old")
            self.assertEqual(self.envs["pacman -Sy"]["LC_MESSAGES"], "C")
            self.assertEqual([n[-2:] for n in notices], [["failed", status]])
            (self.root / update_policy.NOTICES.lstrip("/")).unlink()
        with patch("oe.control_center.localization._", side_effect=lambda text: text):
            for status in update_policy.RETRIES:
                text = update_policy.failure_text(status)
                self.assertIn("nothing was installed", text)
                self.assertIn("tried again at the next run", text)
                self.assertNotIn("failed", text)
        # An update that really failed keeps its way back while the next runs cannot start.
        self.errors = {}
        with self.assertLogs("oe.update_policy", "ERROR"):
            self.assertEqual(self._run(pending, fail=("pacman -Su",))[0]["rollback_snapshot"], "42")
        self.errors = {"pacman -Su": locked}
        with self.assertLogs("oe.update_policy", "WARNING"):
            self.assertEqual(self._run(pending, fail=("pacman -Su",))[0]["rollback_snapshot"], "42")
        # The next run that gets through ends it.
        self.assertEqual(self._run(pending)[0]["status"], "applied")
        self.assertEqual(self.status["failure"], {})

    def test_a_failed_check_is_a_failure_in_notify_mode_too(self):
        update_policy.apply({"enabled": True, "mode": "notify"}, root=self.root)
        with patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            for code, status in ((1, "check_failed"), (2, "ok")):
                res = update_policy._run_policy(root=self.root, now_dt=None, ignore_window=True, run=lambda cmd, **_k:
                                                CompletedProcess(cmd, code, stdout="", stderr="no network"))
                self.assertEqual(res["status"], status)
                self.assertEqual(bool(update_policy.failure(self.root)), status != "ok")

    def test_two_runs_never_overlap(self):
        self._run("")
        lock = self.root / "run/omarchy-enterprise-updates.lock"
        with open(lock, "w") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            res, calls, notices = self._run("bash 1-1 -> 2-1\n", bus=(1000,))
            self.assertEqual((res["status"], calls, notices), ("already_running", [], []))
        self.assertEqual(self._run("bash 1-1 -> 2-1\n")[0]["status"], "applied")

    def test_stopping_the_service_does_not_interrupt_pacman(self):
        update_policy.apply({"enabled": True}, root=self.root)
        unit = (self.root / update_policy.SYSTEM_SERVICE.lstrip("/")).read_text()
        self.assertIn("KillSignal=SIGCONT\nTimeoutStopSec=infinity\n", unit)

    def test_users_are_told_on_their_own_bus(self):
        self._running_kernel()
        self.kernel_replaced = True
        notices = self._run(now=self.DAY, bus=(1000, 952))[2]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0][:3], ["/usr/bin/runuser", "-u", "user1@example.com"])
        self.assertIn("HOME=/home/example.com/user1", notices[0])
        self.assertIn("DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus", notices[0])

    def test_notice_text(self):
        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            return CompletedProcess(cmd, 0)

        with patch("oe.update_policy.shutil.which", return_value="/usr/bin/notify-send"), \
             patch("oe.control_center.localization._", side_effect=lambda text: text):
            self.assertTrue(update_policy.send_notice("kernel", run=fake_run))
            (self.root / self.RDP).mkdir(parents=True)
            self.assertTrue(update_policy.send_notice("held", ["hyprland", "samba"], root=self.root, run=fake_run))
            self.assertTrue(update_policy.send_notice("failed", ["failed", "42"], run=fake_run))
            self.assertTrue(update_policy.send_notice("failed", ["check_failed"], run=fake_run))
        self.assertEqual(calls[2][-1], "The system update failed. Tell an administrator. Snapshot to go back to: 42.")
        self.assertIn("check for system updates failed: nothing was installed", calls[3][-1])
        self.assertEqual(calls[0][-1], "Restart to use the new kernel")
        self.assertIn("hyprland, samba must be updated by hand", calls[1][-1])
        self.assertIn("checks Remote Desktop", calls[1][-1])
        (self.root / self.RDP).rmdir()
        with patch("oe.update_policy.shutil.which", return_value="/usr/bin/notify-send"), \
             patch("oe.control_center.localization._", side_effect=lambda text: text):
            self.assertTrue(update_policy.send_notice("held", ["samba"], root=self.root, run=fake_run))
        self.assertNotIn("Remote Desktop", calls[-1][-1])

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
