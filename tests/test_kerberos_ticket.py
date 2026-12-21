# SPDX-License-Identifier: MIT
"""Which ticket cache the user services take: KRB5CCNAME, the default one, then the one SSSD keeps in /tmp."""

import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

from oe import kerberos_ticket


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


if __name__ == "__main__":
    unittest.main()
