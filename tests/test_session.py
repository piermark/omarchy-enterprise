# SPDX-License-Identifier: MIT
"""kerberos-smb-check: the ticket SSSD keeps in /tmp is found and smbclient really uses it."""

import contextlib
import io
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from oe import __main__ as cli, ad_diagnostics, session

URI = "smb://fs.example.com/data"
CACHE = "FILE:/tmp/krb5cc_1000_AbC123"


class SmbCheckTests(unittest.TestCase):
    def check(self, ticket, returncode=0, stderr=""):
        calls = []

        def run(cmd, env=None, **_kwargs):
            calls.append((cmd, env))
            return CompletedProcess(cmd, returncode, "", stderr)

        out = io.StringIO()
        with patch("oe.session.kerberos_ticket.environment", return_value=ticket), \
             patch("oe.ad_diagnostics.shutil.which", side_effect=lambda name, path=None: f"/usr/bin/{name}"), \
             patch("oe.ad_diagnostics.subprocess.run", side_effect=run), \
             patch("sys.argv", ["omarchy-enterprise", "kerberos-smb-check", URI]), contextlib.redirect_stdout(out):
            code = cli.main()
        return code, out.getvalue().strip(), calls

    def test_smbclient_gets_the_sssd_ticket_and_no_empty_password(self):
        code, out, calls = self.check({"HOME": "/home/user1", "KRB5CCNAME": CACHE})
        self.assertEqual((code, out), (0, "Kerberos SMB: PASS"))
        [(cmd, env)] = calls
        self.assertEqual(cmd, ["/usr/bin/smbclient", "//fs.example.com/data", "--use-kerberos=required", "-c", "quit"])
        self.assertEqual(env, {"HOME": "/home/user1", "KRB5CCNAME": CACHE, "LC_ALL": "C"})

    def test_an_expired_cache_name_is_not_inherited(self):
        with patch.dict("os.environ", {"KRB5CCNAME": "FILE:/expired"}):
            _code, _out, calls = self.check({"HOME": "/home/user1"})
        self.assertNotIn("KRB5CCNAME", calls[0][1])

    def test_root_keeps_the_clean_environment(self):
        with patch("oe.ad_diagnostics.os.geteuid", return_value=0), \
             patch("oe.ad_diagnostics.subprocess.run", return_value=CompletedProcess([], 0, "", "")) as run:
            ad_diagnostics.execute("true", ticket={"LD_PRELOAD": "/x", "KRB5CCNAME": CACHE})
        self.assertEqual(run.call_args.kwargs["env"], {"PATH": "/usr/bin:/usr/sbin", "LC_ALL": "C",
                                                       "HOME": "/nonexistent", "KRB5CCNAME": CACHE})

    def test_real_failures_are_still_reported(self):
        self.assertEqual(self.check({}, 1, "NT_STATUS_ACCESS_DENIED")[:2], (1, "Kerberos SMB: AUTHENTICATION_FAILED"))
        self.assertEqual(self.check({}, 1, "NT_STATUS_BAD_NETWORK_NAME")[:2], (1, "Kerberos SMB: FAILED"))
        code, out, calls = self.check(None)
        self.assertEqual((code, out, calls), (1, "Kerberos SMB: NO_VALID_CACHE", []))
        with patch("oe.session.kerberos_ticket.environment", return_value=None), \
             patch("oe.session.shutil.which", return_value=None):
            self.assertEqual(session.smb_status(URI), "UNAVAILABLE")

    def test_execute_without_a_ticket_is_unchanged(self):
        with patch("oe.ad_diagnostics.os.geteuid", return_value=1000), \
             patch.dict("os.environ", {"KRB5CCNAME": CACHE}, clear=True), \
             patch("oe.ad_diagnostics.subprocess.run", return_value=CompletedProcess([], 0, "", "")) as run:
            ad_diagnostics.execute("true")
        self.assertEqual(run.call_args.kwargs["env"], {"KRB5CCNAME": CACHE, "LC_ALL": "C"})


if __name__ == "__main__":
    unittest.main()
