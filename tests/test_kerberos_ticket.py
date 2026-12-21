# SPDX-License-Identifier: MIT
"""Which ticket cache the user services take: KRB5CCNAME, the default one, then the one SSSD keeps in /tmp."""

import os
from pathlib import Path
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

    def find(self, valid, environ):
        """valid: the KRB5CCNAME values for which klist -s succeeds (None = default cache)."""
        def run(cmd, env=None, **_kwargs):
            self.assertEqual(cmd[1:], ["-s"])
            return CompletedProcess(cmd, 0 if env.get("KRB5CCNAME") in valid else 1, "", "")
        with patch("oe.kerberos_ticket.shutil.which", return_value="/usr/bin/klist"):
            return kerberos_ticket.environment(run=run, environ=environ, dirs=(str(self.dir),))

    def test_order(self):
        sssd = f"FILE:{self.cache}"
        self.assertEqual(self.find({"FILE:/x", None, sssd}, {"KRB5CCNAME": "FILE:/x"})["KRB5CCNAME"], "FILE:/x")
        self.assertNotIn("KRB5CCNAME", self.find({None, sssd}, {"KRB5CCNAME": "FILE:/expired"}))
        self.assertEqual(self.find({sssd}, {"HOME": "/home/user1"}), {"HOME": "/home/user1", "KRB5CCNAME": sssd})
        self.assertEqual(self.find({sssd}, {"KRB5CCNAME": "FILE:/expired"})["KRB5CCNAME"], sssd)

    def test_no_valid_ticket_or_public_cache(self):
        self.assertIsNone(self.find(set(), {}))
        self.cache.chmod(0o644)
        self.assertIsNone(self.find({f"FILE:{self.cache}"}, {}))
        with patch("oe.kerberos_ticket.shutil.which", return_value=None):
            self.assertIsNone(kerberos_ticket.environment(environ={}))


class PublishTests(unittest.TestCase):
    CACHE = "FILE:/tmp/krb5cc_1000_AbC123"
    RESTART = ["systemctl", "--user", "try-restart", "gvfs-daemon.service"]

    def publish(self, *, current=None, gvfs=True, mounts="", action=None):
        calls = []

        def run(cmd, env=None, **_kwargs):
            calls.append(cmd)
            self.assertEqual(env["KRB5CCNAME"], self.CACHE)
            return CompletedProcess(cmd, 3 if "is-active" in cmd and not gvfs else 0,
                                    mounts if cmd[-2:] == ["mount", "-l"] else "", "")

        with patch.dict(os.environ):
            os.environ.pop("KRB5CCNAME", None)
            if current:
                os.environ["KRB5CCNAME"] = current
            return kerberos_ticket.publish({"KRB5CCNAME": self.CACHE}, run=run), calls

    def test_systemd_and_dbus_are_told_and_an_idle_gvfs_restarts(self):
        for current in (None, "FILE:/tmp/krb5cc_1000_old"):
            told, calls = self.publish(current=current)
            self.assertTrue(told)
            self.assertEqual(calls[:2], [["systemctl", "--user", "set-environment", f"KRB5CCNAME={self.CACHE}"],
                                         ["dbus-update-activation-environment", f"KRB5CCNAME={self.CACHE}"]])
            self.assertEqual(calls[-1], self.RESTART)

    def test_gvfs_in_use_or_stopped_is_left_alone(self):
        self.assertNotIn(self.RESTART, self.publish(mounts="Mount(0): data -> smb://fs.example.com/data/\n")[1])
        _told, calls = self.publish(gvfs=False)
        self.assertFalse([cmd for cmd in calls if cmd[0] == "gio" or cmd == self.RESTART])

    def test_nothing_to_tell(self):
        self.assertEqual(self.publish(current=self.CACHE), (False, []))
        self.assertFalse(kerberos_ticket.publish({"HOME": "/home/user1"}, run=self.fail))

    def test_command_works_with_network_drives_off_and_never_fails(self):
        argv = patch("sys.argv", ["omarchy-enterprise", "kerberos-ticket", "publish"])
        with argv, patch("oe.kerberos_ticket.environment", return_value={"KRB5CCNAME": self.CACHE}), \
             patch("oe.kerberos_ticket.publish", return_value=False) as publish, \
             patch("oe.network_drives.read_config", side_effect=AssertionError("not consulted")):
            self.assertEqual(cli.main(), 0)
        publish.assert_called_once_with({"KRB5CCNAME": self.CACHE})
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


if __name__ == "__main__":
    unittest.main()
