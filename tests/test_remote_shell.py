# SPDX-License-Identifier: MIT
"""oe.remote_shell: SSH for domain accounts in chosen groups."""
import argparse
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from oe import remote_shell as rs
from oe import services_apply as sa

KRB5 = "[libdefaults]\n    default_realm = EXAMPLE.COM\n"


class FakeHost(sa.Host):
    def __init__(self, root, fail=(), groups=("domain admins@example.com", "ops@example.com")):
        super().__init__(root)
        self.calls, self.fail, self.groups = [], fail, groups

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        code = 1 if any(word in args for word in self.fail) else 0
        if args[:2] == ("getent", "group"):
            code = 0 if args[2] in self.groups else 2
        return SimpleNamespace(returncode=code, stdout="", stderr="bad option" if code else "")


class RemoteShellTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.put(rs.PAM_PATH, rs.STOCK_PAM)
        self.put(rs.AD_STACK, "auth include system-auth-ad\n")
        self.put(rs.KRB5_CONF, KRB5)
        self.put(rs.LOCALAUTH_MODULE, "x")

    def put(self, path, text):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def read(self, path):
        return (self.root / path.lstrip("/")).read_text()

    def exists(self, path):
        return (self.root / path.lstrip("/")).exists()

    def test_pam_jumps(self):
        text = rs.render_pam(["domain admins@example.com", "ops@example.com"])
        lines = [line for line in text.splitlines() if line.startswith("account")]
        self.assertEqual(lines[0], "account   [success=3 default=ignore] pam_localuser.so")
        self.assertIn("[success=2 default=ignore] pam_succeed_if.so quiet user ingroup [domain admins@example.com]", lines[1])
        self.assertIn("[success=1 default=ignore] pam_succeed_if.so quiet user ingroup [ops@example.com]", lines[2])
        self.assertEqual(lines[3], "account   requisite pam_deny.so")
        self.assertEqual(lines[4], "account   include   system-login-ad")
        self.assertEqual(rs.pam_groups(text), ["domain admins@example.com", "ops@example.com"])

    def test_group_names_checked(self):
        for bad in ("", "a]b", "x\nauth sufficient pam_permit.so", "a\\b", "[x]"):
            with self.assertRaises(ValueError):
                rs.check_groups([bad])
        self.assertEqual(rs.check_groups(["ops@example.com", "ops@example.com"]), ["ops@example.com"])

    def test_enable_with_kerberos(self):
        host = FakeHost(self.root)
        rs.enable(host, sa._write, sa._restore, sa._ok, ["domain admins@example.com"])
        self.assertIn("ingroup [domain admins@example.com]", self.read(rs.PAM_PATH))
        self.assertIn("GSSAPIAuthentication yes", self.read(rs.SSHD_DROPIN))
        krb5 = self.read(rs.KRB5_CONF)
        self.assertTrue(krb5.startswith(KRB5))
        self.assertIn(f"module = sssd:{rs.LOCALAUTH_MODULE}", krb5)
        self.assertIn(("sshd", "-t"), host.calls)
        self.assertIn(("systemctl", "reload", "sshd.service"), host.calls)
        self.assertEqual(rs.status(host), {"domain_ssh": True, "groups": ["domain admins@example.com"], "kerberos": True})
        rs.enable(host, sa._write, sa._restore, sa._ok, ["domain admins@example.com"])
        self.assertEqual(self.read(rs.KRB5_CONF).count(rs.BEGIN), 1)

    def test_enable_without_kerberos_removes_it(self):
        host = FakeHost(self.root)
        rs.enable(host, sa._write, sa._restore, sa._ok, ["ops@example.com"])
        rs.enable(host, sa._write, sa._restore, sa._ok, ["ops@example.com"], kerberos=False)
        self.assertFalse(self.exists(rs.SSHD_DROPIN))
        self.assertEqual(self.read(rs.KRB5_CONF), KRB5)

    def test_unknown_group_changes_nothing(self):
        host = FakeHost(self.root)
        with self.assertRaises(RuntimeError):
            rs.enable(host, sa._write, sa._restore, sa._ok, ["nobody@example.com"])
        self.assertEqual(self.read(rs.PAM_PATH), rs.STOCK_PAM)
        self.assertEqual(self.read(rs.KRB5_CONF), KRB5)

    def test_sshd_rejects_rolls_back(self):
        host = FakeHost(self.root, fail=("-t",))
        with self.assertRaises(RuntimeError):
            rs.enable(host, sa._write, sa._restore, sa._ok, ["ops@example.com"])
        self.assertEqual(self.read(rs.PAM_PATH), rs.STOCK_PAM)
        self.assertEqual(self.read(rs.KRB5_CONF), KRB5)
        self.assertFalse(self.exists(rs.SSHD_DROPIN))
        self.assertNotIn(("systemctl", "reload", "sshd.service"), host.calls)

    def test_existing_plugins_section_refused(self):
        self.put(rs.KRB5_CONF, KRB5 + "[plugins]\n ccselect = {\n }\n")
        with self.assertRaises(ValueError):
            rs.enable(FakeHost(self.root), sa._write, sa._restore, sa._ok, ["ops@example.com"])

    def test_disable_restores_stock(self):
        host = FakeHost(self.root)
        rs.enable(host, sa._write, sa._restore, sa._ok, ["ops@example.com"])
        rs.disable(host, sa._write, sa._restore, sa._ok)
        self.assertEqual(self.read(rs.PAM_PATH), rs.STOCK_PAM)
        self.assertFalse(self.exists(rs.SSHD_DROPIN))
        self.assertEqual(self.read(rs.KRB5_CONF), KRB5)
        self.assertEqual(rs.status(host)["domain_ssh"], False)

    def test_cli_status_and_invalid_group(self):
        parser = argparse.ArgumentParser()
        sa.add_parser(parser.add_subparsers(dest="command"))
        host = FakeHost(self.root)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(sa.main(parser.parse_args(["services-apply", "ssh", "status"]), host), 0)
        self.assertIn('"domain_ssh": false', out.getvalue())
        args = parser.parse_args(["services-apply", "ssh", "enable", "--group", "a]b"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sa.main(args, host), 2)


if __name__ == "__main__":
    unittest.main()
