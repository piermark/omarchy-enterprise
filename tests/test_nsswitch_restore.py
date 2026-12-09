# SPDX-License-Identifier: MIT
"""identity/nsswitch-ad-restore: directory users survive Omarchy rewriting /etc/nsswitch.conf."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "identity" / "nsswitch-ad-restore"
OMARCHY = """# Name Service Switch configuration file.
passwd: files systemd
group: files [SUCCESS=merge] systemd
shadow: files systemd

hosts: mymachines resolve [!UNAVAIL=return] files myhostname dns
netgroup: files
"""


class NsswitchRestoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.conf = self.dir / "nsswitch.conf"
        self.conf.write_text(OMARCHY)
        self.lines = self.dir / "nsswitch-ad.lines"
        self.sssd = self.dir / "sssd.conf"

    def run_script(self):
        env = dict(os.environ, OE_NSSWITCH_CONF=str(self.conf), OE_NSSWITCH_LINES=str(self.lines), OE_SSSD_CONF=str(self.sssd))
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=True).stdout

    def test_without_sssd_nothing_changes(self):
        self.assertEqual(self.run_script(), "")
        self.assertEqual(self.conf.read_text(), OMARCHY)

    def test_sssd_adds_sss_to_passwd_and_group_only(self):
        self.sssd.write_text("[sssd]\n")
        self.assertIn("restored", self.run_script())
        text = self.conf.read_text()
        self.assertIn("passwd: files systemd sss\n", text)
        self.assertIn("group: files [SUCCESS=merge] systemd sss\n", text)
        self.assertIn("shadow: files systemd\n", text)
        self.assertIn("hosts: mymachines resolve [!UNAVAIL=return] files myhostname dns\n", text)
        self.assertIn("present", self.run_script())
        self.assertEqual(self.conf.read_text(), text)

    def test_saved_lines_win_and_missing_databases_are_added(self):
        self.sssd.write_text("[sssd]\n")
        self.lines.write_text("passwd: files systemd sss\ngroup: files [SUCCESS=merge] systemd sss\nsudoers: files sss\n")
        self.run_script()
        text = self.conf.read_text()
        self.assertIn("passwd: files systemd sss\n", text)
        self.assertIn("sudoers: files sss\n", text)
        self.assertEqual(text.count("passwd:"), 1)
        self.assertEqual((self.conf.stat().st_mode & 0o777), 0o644)

    def test_comments_naming_a_database_are_kept(self):
        self.sssd.write_text("[sssd]\n")
        self.conf.write_text("# passwd: example in a comment\n" + OMARCHY)
        self.run_script()
        self.assertTrue(self.conf.read_text().startswith("# passwd: example in a comment\n"))


if __name__ == "__main__":
    unittest.main()
