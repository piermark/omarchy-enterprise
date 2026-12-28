# SPDX-License-Identifier: MIT
"""1.3.0: the bootstrap stops while an `omarchy update` is pending or a restart after a kernel update is missing."""
import io
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from oe import bootstrap

ARGS = ["--package", "/fixture", "--keyring", "/keyring", "--fingerprint", "B" * 40]


def answer(code, out=""):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, "")


class PendingUpdate(unittest.TestCase):
    def check(self, *, code, out="", kernel=False):
        with patch.object(bootstrap.Path, "is_file", return_value=True):
            return bootstrap.pending_system_update(run=answer(code, out), kernel=lambda root: kernel,
                                                   env={"HOME": "/home/user1"})

    def test_up_to_date(self):
        self.assertEqual(self.check(code=1, out="Omarchy is up to date\n"), ([], []))

    def test_a_pending_omarchy_update_is_a_reason(self):
        reasons, notes = self.check(code=0, out="omarchy 4.6.1-1 -> 4.7.0-1\n")
        self.assertEqual(reasons, ["an Omarchy update is pending (omarchy 4.6.1-1 -> 4.7.0-1)"])
        self.assertEqual(notes, [])

    def test_a_kernel_updated_without_restart_is_a_reason(self):
        reasons, _notes = self.check(code=1, kernel=True)
        self.assertEqual(reasons, ["the kernel was updated: the PC has not been restarted yet"])

    def test_a_check_that_cannot_run_does_not_block(self):
        reasons, notes = self.check(code=2)
        self.assertEqual(reasons, [])
        self.assertIn("Could not check", notes[0])

    def test_the_check_gets_the_environment_omarchy_needs(self):
        seen = {}

        def run(argv, **kw):
            seen.update(kw["env"])
            return subprocess.CompletedProcess(argv, 1, "", "")

        with patch.object(bootstrap.Path, "is_file", return_value=True):
            bootstrap.pending_system_update(run=run, kernel=lambda root: False, env={"HOME": "/home/user1"})
        self.assertEqual(seen["OMARCHY_PATH"], "/usr/share/omarchy")   # the script runs with set -u
        self.assertEqual(seen["HOME"], "/home/user1")


class Stop(unittest.TestCase):
    def test_the_message_and_force(self):
        pending = lambda: (["an Omarchy update is pending"], [])
        with self.assertRaisesRegex(ValueError, r"^Esegui omarchy update e riavvia, poi rilancia l'installazione"):
            bootstrap.require_updated_system(False, check=pending, env={"LANG": "it_IT.UTF-8"}, out=io.StringIO())
        with self.assertRaisesRegex(ValueError, "Run omarchy update and restart, then run the installation again.*--force"):
            bootstrap.require_updated_system(False, check=pending, env={"LANG": "en_US.UTF-8"}, out=io.StringIO())
        out = io.StringIO()
        bootstrap.require_updated_system(True, check=pending, env={"LANG": "it_IT.UTF-8"}, out=out)
        self.assertIn("Warning (--force)", out.getvalue())
        bootstrap.require_updated_system(False, check=lambda: ([], []), env={}, out=io.StringIO())

    def test_the_bootstrap_stops_before_verifying_or_installing(self):
        with patch.multiple(bootstrap, preflight=Mock(return_value=(None, [])), verify=Mock(),
                            rdp_installed=Mock(return_value=False),
                            pending_system_update=Mock(return_value=(["an Omarchy update is pending"], []))), \
                patch("oe.bootstrap.Path.resolve", lambda path, **_: path), \
                patch("sys.stdout", new_callable=io.StringIO) as out, patch("sys.stderr", new_callable=io.StringIO) as err, \
                patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="INSTALL"), \
                patch.dict("os.environ", {"LANG": "it_IT.UTF-8"}), patch("os.geteuid", return_value=1000):
            self.assertEqual(bootstrap.main(ARGS), 1)
            self.assertIn("Esegui omarchy update e riavvia, poi rilancia l'installazione", err.getvalue())
            bootstrap.verify.assert_not_called()
            self.assertNotIn("pacman -U", out.getvalue())
            self.assertEqual(bootstrap.main([*ARGS, "--force"]), 0)
            self.assertIn("/usr/bin/pacman -U -- /fixture", out.getvalue())

    def test_documented(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn("--force", (root / "install.sh").read_text())


if __name__ == "__main__":
    unittest.main()
