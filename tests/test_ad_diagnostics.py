# SPDX-License-Identifier: MIT
"""Unit tests for oe.ad_diagnostics."""

import os
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
import tempfile
import unittest
from unittest.mock import mock_open, patch

from oe import ad_diagnostics


class AdDiagnosticsExecuteTests(unittest.TestCase):
    def test_unavailable_when_binary_missing(self):
        with patch("oe.ad_diagnostics.shutil.which", return_value=None):
            self.assertEqual(ad_diagnostics.execute("klist", "-s"), ("UNAVAILABLE", ""))

    def test_pass_returns_stdout(self):
        proc = CompletedProcess(["/usr/bin/klist", "-s"], 0, stdout="ok\n", stderr="")
        with patch("oe.ad_diagnostics.shutil.which", return_value="/usr/bin/klist"),              patch("oe.ad_diagnostics.subprocess.run", return_value=proc):
            self.assertEqual(ad_diagnostics.execute("klist", "-s"), ("PASS", "ok\n"))

    def test_timeout_exception_classified(self):
        with patch("oe.ad_diagnostics.shutil.which", return_value="/usr/bin/net"),              patch("oe.ad_diagnostics.subprocess.run", side_effect=TimeoutExpired("net", 12)):
            self.assertEqual(ad_diagnostics.execute("net", "ads", "testjoin"), ("TIMEOUT", ""))

    def test_oserror_classified_as_unavailable(self):
        with patch("oe.ad_diagnostics.shutil.which", return_value="/usr/bin/net"),              patch("oe.ad_diagnostics.subprocess.run", side_effect=OSError("exec failed")):
            self.assertEqual(ad_diagnostics.execute("net", "ads", "testjoin"), ("UNAVAILABLE", ""))

    def test_error_classifications(self):
        cases = [
            ("NT_STATUS_IO_TIMEOUT while contacting DC", "TIMEOUT"),
            ("NT_STATUS_NO_TRUST_SAM_ACCOUNT", "TRUST_ACCOUNT_UNAVAILABLE"),
            ("NT_STATUS_LOGON_FAILURE", "AUTHENTICATION_FAILED"),
            ("Client not found in Kerberos database", "AUTHENTICATION_FAILED"),
            ("Cannot contact any KDC for realm", "UNREACHABLE"),
            ("some unknown failure", "FAILED"),
        ]
        for stderr, expected in cases:
            with self.subTest(stderr=stderr):
                proc = CompletedProcess(["/usr/bin/net"], 1, stdout="", stderr=stderr)
                with patch("oe.ad_diagnostics.shutil.which", return_value="/usr/bin/net"),                      patch("oe.ad_diagnostics.subprocess.run", return_value=proc):
                    self.assertEqual(ad_diagnostics.execute("net"), (expected, ""))


class AdDiagnosticsRoleAndReportTests(unittest.TestCase):
    def test_controller_role(self):
        self.assertEqual(ad_diagnostics.controller_role("Is writable: yes\n"), "WRITABLE")
        self.assertEqual(ad_diagnostics.controller_role("Is writable: no\n"), "READ_ONLY")
        self.assertEqual(ad_diagnostics.controller_role("Is writable: yes\nIs writable: no\n"), "UNKNOWN")
        self.assertEqual(ad_diagnostics.controller_role("no flag here"), "UNKNOWN")

    def test_user_report_cache_states(self):
        with patch("oe.ad_diagnostics.execute", return_value=("PASS", "")):
            self.assertEqual(ad_diagnostics.report(machine=False), {"Kerberos session cache": "PASS"})
        with patch("oe.ad_diagnostics.execute", return_value=("FAILED", "")):
            self.assertEqual(ad_diagnostics.report(machine=False), {"Kerberos session cache": "NO_VALID_CACHE"})

    def test_user_report_finds_the_sssd_ticket_without_krb5ccname(self):
        """The sign-in ticket is in /tmp/krb5cc_<uid>_<random>, which plain klist -s does not look at."""
        with tempfile.TemporaryDirectory() as folder:
            cache = f"FILE:{folder}/krb5cc_1000_AbCdEf"
            klist = Path(folder, "klist")
            klist.write_text(f'#!/bin/sh\n[ "$1" = -s ] && [ "$KRB5CCNAME" = "{cache}" ]\n')
            klist.chmod(0o700)
            environ = {key: value for key, value in os.environ.items() if key != "KRB5CCNAME"}
            for found, expected in ((cache, "PASS"), (None, "NO_VALID_CACHE")):
                with self.subTest(found=found), patch.dict(os.environ, environ, clear=True), \
                        patch("oe.ad_diagnostics.shutil.which", return_value=str(klist)), \
                        patch("oe.kerberos_ticket.own_ticket_cache", return_value=found):
                    self.assertEqual(ad_diagnostics.report(), {"Kerberos session cache": expected})
                    self.assertNotIn("KRB5CCNAME", os.environ)

    def test_user_report_rejects_explicit_controllers(self):
        with self.assertRaises(ValueError):
            ad_diagnostics.report(machine=False, controllers=("dc1.example.com",))

    def test_machine_report_detects_smb_seal_and_rodc_guidance(self):
        smb_conf = "[global]\n    client ldap sasl wrapping = seal\n"
        responses = [
            ("PASS", ""),                       # ads testjoin
            ("PASS", ""),                       # wbinfo --check-secret
            ("PASS", ""),                       # ads kerberos kinit
            ("PASS", "Is writable: no\n"),     # DC 1 ads lookup
            ("PASS", ""),                       # DC 1 ads testjoin
            ("TRUST_ACCOUNT_UNAVAILABLE", ""),  # DC 1 rpc testjoin
        ]
        with patch("builtins.open", mock_open(read_data=smb_conf)),              patch("oe.ad_diagnostics.execute", side_effect=responses):
            checks = ad_diagnostics.report(machine=True, controllers=("rodc1.example.com",))
        self.assertEqual(checks["LDAP SASL wrapping"], "INFO: sealed (smb.conf)")
        self.assertEqual(checks["ADS membership"], "PASS")
        self.assertEqual(checks["DC 1 advertised role"], "READ_ONLY")
        self.assertEqual(checks["DC 1 RPC NETLOGON"], "TRUST_ACCOUNT_UNAVAILABLE")
        self.assertEqual(checks["DC 1 guidance"], "REVIEW_PREFERRED_WRITABLE_CONTROLLERS")
        self.assertFalse(ad_diagnostics.passed(checks))

    def test_machine_report_default_wrapping_when_smb_missing(self):
        with patch("builtins.open", side_effect=OSError("missing")),              patch("oe.ad_diagnostics.execute", return_value=("PASS", "")):
            checks = ad_diagnostics.report(machine=True)
        self.assertEqual(checks["LDAP SASL wrapping"], "INFO: default (runtime seal with fallback)")

    def test_passed_helper(self):
        self.assertTrue(ad_diagnostics.passed({"a": "PASS", "b": "WRITABLE", "c": "READ_ONLY"}))
        self.assertFalse(ad_diagnostics.passed({"a": "PASS", "b": "FAILED"}))


if __name__ == "__main__":
    unittest.main()
