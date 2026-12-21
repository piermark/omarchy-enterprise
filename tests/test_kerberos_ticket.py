# SPDX-License-Identifier: MIT
"""Which ticket cache the user services take: KRB5CCNAME, the default one, then the one SSSD keeps in /tmp."""

import os
from pathlib import Path
import subprocess
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from oe import __main__ as cli, kerberos_ticket

ROOT = Path(__file__).resolve().parent.parent


class TicketTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.cache = self.dir / f"krb5cc_{os.getuid()}_AbC123"
        self.cache.write_text("fixture")
        self.cache.chmod(0o600)

    def find(self, valid, environ, **options):
        """valid: the KRB5CCNAME values for which klist -s succeeds (None = default cache)."""
        def run(cmd, env=None, **_kwargs):
            self.assertEqual(cmd[1:], ["-s"])
            return CompletedProcess(cmd, 0 if env.get("KRB5CCNAME") in valid else 1, "", "")
        with patch("oe.kerberos_ticket.shutil.which", return_value="/usr/bin/klist"):
            return kerberos_ticket.environment(run=run, environ=environ, dirs=(str(self.dir),), **options)

    def test_order(self):
        sssd = f"FILE:{self.cache}"
        self.assertEqual(self.find({"FILE:/x", None, sssd}, {"KRB5CCNAME": "FILE:/x"})["KRB5CCNAME"], "FILE:/x")
        self.assertNotIn("KRB5CCNAME", self.find({None, sssd}, {"KRB5CCNAME": "FILE:/expired"}))
        self.assertEqual(self.find({sssd}, {"HOME": "/home/user1"}), {"HOME": "/home/user1", "KRB5CCNAME": sssd})
        self.assertEqual(self.find({sssd}, {"KRB5CCNAME": "FILE:/expired"})["KRB5CCNAME"], sssd)

    def test_a_new_sign_in_takes_the_newest_sssd_cache(self):
        sssd, old = f"FILE:{self.cache}", f"FILE:{self.dir}/krb5cc_{os.getuid()}_old"
        both = {sssd, old, "KCM:1000"}
        self.assertEqual(self.find(both, {"KRB5CCNAME": old})["KRB5CCNAME"], old)
        self.assertEqual(self.find(both, {"KRB5CCNAME": old}, newest=True)["KRB5CCNAME"], sssd)
        self.assertEqual(self.find({old}, {"KRB5CCNAME": old}, newest=True)["KRB5CCNAME"], old)  # newest one expired
        self.assertEqual(self.find(both, {"KRB5CCNAME": "KCM:1000"}, newest=True)["KRB5CCNAME"], "KCM:1000")

    def test_no_valid_ticket_or_public_cache(self):
        self.assertIsNone(self.find(set(), {}))
        self.cache.chmod(0o644)
        self.assertIsNone(self.find({f"FILE:{self.cache}"}, {}))
        with patch("oe.kerberos_ticket.shutil.which", return_value=None):
            self.assertIsNone(kerberos_ticket.environment(environ={}))


class PublishTests(unittest.TestCase):
    CACHE = "FILE:/tmp/krb5cc_1000_AbC123"
    OLD = "FILE:/tmp/krb5cc_1000_old"
    SET = ["systemctl", "--user", "set-environment", f"KRB5CCNAME={CACHE}"]
    DBUS = ["dbus-update-activation-environment", f"KRB5CCNAME={CACHE}"]
    RESTART = ["systemctl", "--user", "try-restart", "gvfs-daemon.service"]
    MOUNTS = ("Drive(0): Disk\n  Mount(0): USB -> file:///run/media/user1/USB\n"
              "Mount(1): data on fs.example.com -> smb://fs.example.com/data/\n")

    def publish(self, *, manager=None, gvfs=None, mounts="", environ_readable=True, sign_in=True):
        """manager: KRB5CCNAME of the user's systemd; gvfs: that of the running gvfsd ("" = none, None = not running)."""
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            if gvfs is not None and environ_readable:
                (proc / "42").mkdir()
                (proc / "42/environ").write_bytes(b"HOME=/home/user1\0" + (f"KRB5CCNAME={gvfs}\0".encode() if gvfs else b""))

            def run(cmd, env=None, **_kwargs):
                calls.append(cmd)
                self.assertEqual(env["KRB5CCNAME"], self.CACHE)
                out = ""
                if "show-environment" in cmd:
                    out = "HOME=/home/user1\n" + (f"KRB5CCNAME={manager}\n" if manager else "")
                elif "--property=MainPID" in cmd:
                    out = "0\n" if gvfs is None else "42\n"
                elif cmd == ["gio", "mount", "-l"]:
                    out = mounts
                return CompletedProcess(cmd, 0, out, "")

            return kerberos_ticket.publish({"KRB5CCNAME": self.CACHE}, run=run, proc=proc,
                                           sign_in=sign_in), calls

    def test_systemd_dbus_and_a_gvfs_with_another_cache_are_updated(self):
        for old in ("", self.OLD):
            told, calls = self.publish(manager=old, gvfs=old)
            self.assertTrue(told)
            self.assertLess(calls.index(self.SET), calls.index(self.RESTART))
            self.assertLess(calls.index(self.DBUS), calls.index(self.RESTART))

    def test_gvfs_of_the_previous_sign_in_restarts_when_systemd_already_knows(self):
        told, calls = self.publish(manager=self.CACHE, gvfs=self.OLD)
        self.assertTrue(told)
        self.assertNotIn(self.SET, calls)
        self.assertIn(self.RESTART, calls)

    def test_the_caller_environment_does_not_hide_a_manager_without_the_ticket(self):
        with patch.dict(os.environ, KRB5CCNAME=self.CACHE):
            self.assertIn(self.SET, self.publish()[1])

    def test_shares_are_mounted_again_after_the_restart(self):
        _told, calls = self.publish(manager=self.OLD, gvfs=self.OLD, mounts=self.MOUNTS)
        self.assertEqual(calls[calls.index(self.RESTART):], [self.RESTART, ["gio", "mount", "smb://fs.example.com/data/"]])
        self.assertNotIn(self.RESTART, self.publish(manager=self.OLD, gvfs=self.OLD, mounts=self.MOUNTS, sign_in=False)[1])

    def test_gvfs_with_the_same_cache_or_stopped_is_left_alone(self):
        for gvfs in (None, self.CACHE):
            told, calls = self.publish(manager=self.OLD, gvfs=gvfs, mounts=self.MOUNTS)
            self.assertTrue(told)
            self.assertFalse([cmd for cmd in calls if cmd[0] == "gio" or cmd == self.RESTART])
        self.assertNotIn(self.RESTART, self.publish(manager=self.CACHE, gvfs="", environ_readable=False)[1])

    def test_nothing_to_tell(self):
        self.assertFalse(self.publish(manager=self.CACHE, gvfs=self.CACHE)[0])
        self.assertFalse(kerberos_ticket.publish({"HOME": "/home/user1"}, run=self.fail))

    def test_command_works_with_network_drives_off_and_never_fails(self):
        argv = patch("sys.argv", ["omarchy-enterprise", "kerberos-ticket", "publish"])
        with argv, patch("oe.kerberos_ticket.environment", return_value={"KRB5CCNAME": self.CACHE}) as find, \
             patch("oe.kerberos_ticket.publish", return_value=False) as publish, \
             patch("oe.network_drives.read_config", side_effect=AssertionError("not consulted")):
            self.assertEqual(cli.main(), 0)
        find.assert_called_once_with(newest=True)
        publish.assert_called_once_with({"KRB5CCNAME": self.CACHE}, sign_in=True)
        with argv, patch("oe.kerberos_ticket.environment", return_value=None):
            self.assertEqual(cli.main(), 0)

    def test_the_package_starts_it_at_every_sign_in(self):
        unit = (ROOT / "identity/omarchy-enterprise-kerberos-ticket.service").read_text(encoding="utf-8")
        self.assertIn("ExecStart=-/usr/bin/omarchy-enterprise kerberos-ticket publish\n", unit)
        self.assertIn("ConditionPathExistsGlob=/tmp/krb5cc_%U*\n", unit)
        self.assertNotIn("RemainAfterExit", unit)  # it runs again when the desktop starts again
        pkgbuild = (ROOT / "packaging/PKGBUILD").read_text(encoding="utf-8")
        self.assertIn("identity/omarchy-enterprise-kerberos-ticket.service", pkgbuild)
        self.assertIn("for target in default.target graphical-session.target; do", pkgbuild)
        self.assertIn('"$pkgdir/usr/share/uwsm/env.d" identity/50-omarchy-enterprise-kerberos\n', pkgbuild)

    def test_every_desktop_start_starts_it_and_a_failure_is_harmless(self):
        """Sourced as uwsm (sh) and hyprland-remote (bash) do, twice: two sign-ins on one systemd manager."""
        snippet = ROOT / "identity/50-omarchy-enterprise-kerberos"
        for shell in ("sh", "bash"):
            for status in (0, 1):
                with tempfile.TemporaryDirectory() as folder:
                    log, fake = Path(folder, "log"), Path(folder, "systemctl")
                    fake.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\necho noise; echo noise >&2\nexit {status}\n')
                    fake.chmod(0o755)
                    for _sign_in in range(2):
                        result = subprocess.run([shell, "-euc", '. "$1"; echo desktop', shell, str(snippet)],
                                                env={"PATH": f"{folder}:/usr/bin", "HOME": folder}, capture_output=True, text=True,
                                                timeout=10, check=False)
                        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "desktop\n", ""))
                    self.assertEqual(log.read_text().splitlines(),
                                     ["--user --no-block restart omarchy-enterprise-kerberos-ticket.service"] * 2)


if __name__ == "__main__":
    unittest.main()
