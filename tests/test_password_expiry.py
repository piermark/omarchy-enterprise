# SPDX-License-Identifier: MIT
"""Unit tests for oe.password_expiry and PasswordExpiry Group Policy integration."""

from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from oe import group_policy as gp, password_expiry, services_apply as sa


class PasswordExpiryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default_writes_nothing_and_is_silent_noop(self):
        st = password_expiry.status(self.root)
        self.assertFalse(st["enabled"])
        self.assertFalse(st["timer_installed"])
        lines = password_expiry.apply({"enabled": False}, root=self.root)
        self.assertEqual(lines, ["Password expiry notice: off (unchanged)"])
        self.assertFalse((self.root / password_expiry.USER_TIMER.lstrip("/")).exists())
        self.assertEqual(password_expiry.check_expiry(root=self.root), {"status": "disabled"})

    def test_apply_and_disable_manage_user_timer(self):
        password_expiry.apply({"enabled": True, "warn_days": 10, "check_interval_hours": 4}, root=self.root)
        st = password_expiry.status(self.root)
        self.assertTrue(st["enabled"])
        self.assertTrue(st["timer_installed"])
        self.assertTrue(st["timer_enabled"])
        timer_text = (self.root / password_expiry.USER_TIMER.lstrip("/")).read_text(encoding="utf-8")
        self.assertIn("OnUnitActiveSec=4h", timer_text)

        password_expiry.disable(root=self.root)
        st2 = password_expiry.status(self.root)
        self.assertFalse(st2["enabled"])
        self.assertFalse(st2["timer_installed"])
        self.assertFalse(st2["timer_enabled"])

    def test_filetime_conversion_and_check_expiry(self):
        self.assertIsNone(password_expiry.filetime_to_epoch(0))
        self.assertIsNone(password_expiry.filetime_to_epoch(9223372036854775807))

        now_ts = 1_700_000_000.0
        # 5 days from now
        exp_ts = now_ts + 5 * 86400 + 3600
        ft = int((exp_ts + 11644473600) * 10_000_000)
        password_expiry.apply({"enabled": True, "warn_days": 14, "check_interval_hours": 6}, root=self.root)

        def fake_run(cmd, **_kwargs):
            if "klist" in cmd[0]:
                return CompletedProcess(cmd, 0, stdout="Default principal: alice@EXAMPLE.COM\n", stderr="")
            return CompletedProcess(cmd, 0, stdout=f"dn: CN=Alice,DC=example,DC=com\nmsDS-UserPasswordExpiryTimeComputed: {ft}\n", stderr="")

        with patch("oe.password_expiry.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = password_expiry.check_expiry(root=self.root, run=fake_run, now=lambda: now_ts)
        self.assertEqual(res["status"], "expiring")
        self.assertEqual(res["days_remaining"], 5)
        self.assertEqual(res["principal"], "alice@EXAMPLE.COM")

    def test_unavailable_tools_or_no_ticket_is_silent_noop(self):
        password_expiry.apply({"enabled": True, "warn_days": 14, "check_interval_hours": 6}, root=self.root)
        with patch("oe.password_expiry.shutil.which", return_value=None):
            self.assertEqual(password_expiry.check_expiry(root=self.root), {"status": "unavailable"})

        with patch("oe.password_expiry.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            res = password_expiry.check_expiry(
                root=self.root,
                run=lambda cmd, **kw: CompletedProcess(cmd, 1, stdout="", stderr="no credentials cache"),
            )
        self.assertEqual(res, {"status": "unavailable"})

    def test_missing_ticket_is_logged_and_sssd_ticket_is_used(self):
        password_expiry.apply({"enabled": True}, root=self.root)
        with patch("oe.password_expiry.shutil.which", side_effect=lambda name: f"/usr/bin/{name}"):
            with patch("oe.password_expiry.kerberos_ticket.environment", return_value=None), \
                 self.assertLogs("oe.password_expiry", "WARNING") as log:
                self.assertEqual(password_expiry.check_expiry(root=self.root), {"status": "unavailable"})
            self.assertIn("no valid Kerberos ticket", log.output[0])

            seen = []

            def fake_run(cmd, env=None, **_kwargs):
                seen.append(env["KRB5CCNAME"])
                return CompletedProcess(cmd, 0, "Default principal: alice@EXAMPLE.COM\n"
                                                "msDS-UserPasswordExpiryTimeComputed: 9223372036854775807\n", "")

            ticket = {"KRB5CCNAME": "FILE:/tmp/krb5cc_1000_AbC123"}
            with patch("oe.password_expiry.kerberos_ticket.environment", return_value=ticket):
                self.assertEqual(password_expiry.check_expiry(root=self.root, run=fake_run)["status"], "never_expires")
                self.assertEqual(password_expiry.change_command(run=fake_run), ["/usr/bin/kpasswd", "alice@EXAMPLE.COM"])
            self.assertEqual(set(seen), {ticket["KRB5CCNAME"]})

    def test_notify_sends_only_when_expiring_or_expired(self):
        calls = []
        with patch("oe.password_expiry.shutil.which", return_value="/usr/bin/notify-send"):
            self.assertFalse(password_expiry.notify({"status": "ok", "days_remaining": 30}, run=lambda c, **k: calls.append(c)))
            self.assertEqual(calls, [])
            ok = password_expiry.notify(
                {"status": "expiring", "days_remaining": 3},
                run=lambda c, **k: (calls.append(c), CompletedProcess(c, 0))[1],
            )
            self.assertTrue(ok)
            self.assertEqual(len(calls), 1)
            self.assertIn("3 day(s)", " ".join(calls[0]))

    def test_gpo_password_expiry_integration(self):
        K = "Software\\Policies\\OmarchyEnterprise"
        entry = ({"guid": "{PW}", "name": "PW", "link": "", "omarchy_settings": 3}, [
            (K + "\\PasswordExpiry", "Enabled", 1),
            (K + "\\PasswordExpiry", "WarnDays", 21),
            (K + "\\PasswordExpiry", "CheckIntervalHours", 12),
        ])
        keys = gp.merge([entry])
        cfg = gp.settings(keys, "example.com")
        self.assertEqual(cfg["password_expiry"], {"enabled": True, "warn_days": 21, "check_interval_hours": 12})
        host = sa.Host(self.root)
        lines, changed, errors = gp.apply(host, sa._write, sa._restore, sa._ok, cfg)
        self.assertEqual(errors, [])
        self.assertIn("password_expiry", changed)
        self.assertTrue(password_expiry.status(self.root)["timer_enabled"])


if __name__ == "__main__":
    unittest.main()
