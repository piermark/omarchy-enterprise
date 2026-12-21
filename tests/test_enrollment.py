# SPDX-License-Identifier: MIT
"""Unit tests for oe.enrollment."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from oe import enrollment, state


class FakeStore:
    def __init__(self, root: Path, managed: dict):
        self.root = root
        self.directory = root / "var/lib/omarchy-enterprise"
        self.directory.mkdir(parents=True, exist_ok=True)
        self._managed = dict(managed)
        self._krb5 = root / "etc/krb5.conf"
        self._krb5.parent.mkdir(parents=True, exist_ok=True)
        self._krb5.write_text("[libdefaults]\n  default_realm = EXAMPLE.COM\n", encoding="utf-8")

    @contextmanager
    def locked(self):
        yield

    def snapshot_expected(self):
        return dict(self._managed)

    def plan(self, _managed):
        return []

    def file_path(self, name):
        if name == "krb5.conf":
            return self._krb5
        return self.root / "etc" / name

    def read_record(self, path):
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


class FakeTty:
    def isatty(self):
        return True


def _check_path(root, rel, directory=False):
    p = root / rel
    if directory and p.exists() and not p.is_dir():
        raise ValueError("not a directory")
    return p


class EnrollmentUnitTests(unittest.TestCase):
    def test_parameters_valid_and_invalid(self):
        principal, computer, controller = enrollment.parameters(
            "example.com", "joiner@example.com", "wkst01", "DC1.Example.COM", "Workstations/Linux"
        )
        self.assertEqual(principal, "joiner@EXAMPLE.COM")
        self.assertEqual(computer, "WKST01")
        self.assertEqual(controller, "dc1.example.com")

        with self.assertRaises(ValueError):
            enrollment.parameters("corp.invalid", "joiner@corp.invalid", "wkst01", "dc1.corp.invalid", None)
        with self.assertRaises(ValueError):
            enrollment.parameters("example.com", "joiner@other.com", "wkst01", "dc1.example.com", None)
        with self.assertRaises(ValueError):
            enrollment.parameters("example.com", "joiner@example.com", "TOO-LONG-COMPUTER-NAME", "dc1.example.com", None)
        with self.assertRaises(ValueError):
            enrollment.parameters("example.com", "joiner@example.com", "wkst01", "dc1.other.com", None)
        with self.assertRaises(ValueError):
            enrollment.parameters("example.com", "joiner@example.com", "wkst01", "dc1.example.com", "Bad/OU$Name")

    def test_join_command_with_and_without_ou(self):
        cmd = enrollment.join_command(Path("/tmp/smb.conf"), "joiner@EXAMPLE.COM", "dc1.example.com", None)
        self.assertIn("--use-kerberos=required", cmd)
        self.assertNotIn("createcomputer=", " ".join(cmd))
        cmd_ou = enrollment.join_command(Path("/tmp/smb.conf"), "joiner@EXAMPLE.COM", "dc1.example.com", "Lab/PCs")
        self.assertIn("createcomputer=Lab/PCs", cmd_ou)

    def test_samba_settings_keytab_toggle(self):
        base = "[global]\n    kerberos method = secrets and keytab\n"
        no_kt = enrollment.samba_settings(base, "WKST01", Path("/tmp/priv"), keytab=False)
        self.assertIn("kerberos method = secrets only", no_kt)
        self.assertIn("sync machine password to keytab = disabled", no_kt)
        with_kt = enrollment.samba_settings(base, "WKST01", Path("/tmp/priv"), keytab=True)
        self.assertIn("/tmp/priv/machine.keytab:account_name", with_kt)

    def test_enroll_happy_path_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            managed = {
                "smb.conf": "[global]\n    workgroup = EXAMPLE\n    kerberos method = secrets and keytab\n",
                "provision.json": json.dumps({"domain": "example.com"}),
            }
            store = FakeStore(root, managed)
            args = SimpleNamespace(
                principal="joiner@example.com",
                computer="wkst01",
                controller="dc1.example.com",
                ou="Lab",
            )

            def fake_run(*cmd, capture=False, kerberos_config=None):
                if "timedatectl" in cmd[0]:
                    return CompletedProcess(cmd, 0, stdout="yes\n", stderr="")
                if "dig" in cmd[0]:
                    return CompletedProcess(cmd, 0, stdout="0 100 389 dc1.example.com.\n", stderr="")
                if "testparm" in cmd[0]:
                    return CompletedProcess(cmd, 0, stdout="", stderr="")
                if "lookup" in cmd:
                    return CompletedProcess(cmd, 0, stdout="Is writable: yes\n", stderr="")
                if "testjoin" in cmd:
                    return CompletedProcess(cmd, 0, stdout="Join is OK\n", stderr="")
                return CompletedProcess(cmd, 0, stdout="", stderr="")

            def safe_dir(path):
                path.mkdir(parents=True, exist_ok=True)
                os.chmod(path, 0o700)

            with patch("sys.stdin", FakeTty()), patch("sys.stdout", FakeTty()), patch("sys.stderr", FakeTty()),                  patch("oe.enrollment.subprocess.run", return_value=CompletedProcess(["net"], 0)):
                enrollment.enroll(store, args, run=fake_run, safe_directory=safe_dir)

            record = json.loads((store.directory / enrollment.INTENT).read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "isolated-ads-verified")
            self.assertEqual(record["computer"], "WKST01")

            # Re-enrolling when intent already exists must fail
            with self.assertRaises(ValueError):
                enrollment.enroll(store, args, run=fake_run, safe_directory=safe_dir)

    def test_enroll_refuses_existing_system_identity_and_unsynced_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            managed = {
                "smb.conf": "[global]\n    workgroup = EXAMPLE\n",
                "provision.json": json.dumps({"domain": "example.com"}),
            }
            store = FakeStore(root, managed)
            args = SimpleNamespace(principal="joiner@example.com", computer="wkst01",
                                   controller="dc1.example.com", ou=None)
            (root / "etc/sssd").mkdir(parents=True, exist_ok=True)
            (root / "etc/sssd/sssd.conf").write_text("[sssd]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                enrollment.enroll(store, args, run=lambda *a, **k: CompletedProcess(a, 0, "yes", ""),
                                  safe_directory=lambda p: p.mkdir(parents=True, exist_ok=True))

            (root / "etc/sssd/sssd.conf").unlink()
            with patch("sys.stdin", FakeTty()), patch("sys.stdout", FakeTty()), patch("sys.stderr", FakeTty()):
                with self.assertRaises(ValueError):
                    enrollment.enroll(store, args, run=lambda *a, **k: CompletedProcess(a, 0, "no\n", ""),
                                      safe_directory=lambda p: p.mkdir(parents=True, exist_ok=True))

    def test_lifecycle_prepare_keytab_verify_and_leave(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_smb = "[global]\n    workgroup = EXAMPLE\n    kerberos method = secrets and keytab\n"
            managed = {"smb.conf": base_smb, "provision.json": json.dumps({"domain": "example.com"})}
            store = FakeStore(root, managed)
            private = store.directory / enrollment.PRIVATE
            private.mkdir(parents=True, exist_ok=True)
            os.chmod(private, 0o700)
            state.write(private / "smb.conf", enrollment.samba_settings(base_smb, "WKST01", private))
            enrollment.write_intent(store, "isolated-ads-verified",
                                    computer="WKST01", domain="example.com", controller="dc1.example.com")

            def fake_run(*cmd, capture=False, kerberos_config=None):
                if "--version" in cmd:
                    return CompletedProcess(cmd, 0, stdout="Version 4.25.0\n", stderr="")
                if "keytab" in cmd:
                    kt = private / enrollment.KEYTAB
                    kt.write_bytes(b"fake-keytab")
                    os.chmod(kt, 0o600)
                    return CompletedProcess(cmd, 0, stdout="", stderr="")
                return CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

            enrollment.lifecycle(store, "prepare-keytab", run=fake_run, check_path=_check_path)
            rec = json.loads((store.directory / enrollment.INTENT).read_text(encoding="utf-8"))
            self.assertEqual(rec["status"], "isolated-keytab-verified")

            enrollment.lifecycle(store, "verify-trust", run=fake_run, check_path=_check_path)
            enrollment.lifecycle(store, "leave", run=fake_run, check_path=_check_path)
            rec = json.loads((store.directory / enrollment.INTENT).read_text(encoding="utf-8"))
            self.assertEqual(rec["status"], "isolated-left")

            # Unknown action after left must fail (status check)
            with self.assertRaises(ValueError):
                enrollment.lifecycle(store, "verify-trust", run=fake_run, check_path=_check_path)


if __name__ == "__main__":
    unittest.main()
