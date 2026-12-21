# SPDX-License-Identifier: MIT
import io
import json
import stat
import tempfile
import types
import unittest
from pathlib import Path

from oe import enterprise_services as es
from oe import services_apply as sa


class FakeHost(sa.Host):
    def __init__(self, root, fail=()):
        super().__init__(root)
        self.calls, self.fail = [], set(fail)

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(" ".join(args))
        code = 1 if any(" ".join(args).startswith(f) for f in self.fail) else 0
        return types.SimpleNamespace(returncode=code, stdout="enabled\n" if "is-enabled" in args else "",
                                     stderr="boom" if code else "")


def document(directory, data):
    path = Path(directory) / "doc.json"
    path.write_text(json.dumps(data))
    return str(path)


LDAP = {"servers": ["ldaps://ldap.example.com"], "search_base": "dc=example,dc=com",
        "allowed_groups": ["rdp-users"], "bind_dn": "cn=reader,dc=example,dc=com"}


class ServicesApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "root"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, **values):
        return types.SimpleNamespace(**values)

    def test_rdp_writes_the_config_and_enables_the_service(self):
        host = FakeHost(self.root)
        doc = document(self.tmp.name, {"session_mode": "multisession", "allowed_groups": ["domain users@example.com"]})
        self.assertEqual(sa.main(self.args(service="rdp", document=doc), host), 0)
        written = self.root / "etc/oe-rdp/oe-rdp.toml"
        self.assertIn('session_mode = "multisession"', written.read_text())
        self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o644)
        self.assertEqual(host.calls, ["systemctl enable oe-rdp", "systemctl restart oe-rdp"])
        # A second apply keeps a backup and can disable the service.
        doc = document(self.tmp.name, {"allowed_groups": ["g"], "enabled_at_boot": False})
        self.assertEqual(sa.main(self.args(service="rdp", document=doc), host), 0)
        self.assertEqual(len(list((self.root / "etc/oe-rdp").glob("oe-rdp.toml.bak-*"))), 1)
        self.assertEqual(host.calls[-1], "systemctl disable --now oe-rdp")

    def test_changing_the_seat_resolution_restarts_the_workstation_agent(self):
        host = FakeHost(self.root)
        doc = document(self.tmp.name, {"allowed_groups": ["g"]})
        self.assertEqual(sa.main(self.args(service="rdp", document=doc), host), 0)
        self.assertNotIn("loginctl show-seat seat0 -p ActiveSession --value", host.calls)  # default unchanged
        self.assertIn('seat_resolution = "client"', (self.root / "etc/oe-rdp/oe-rdp.toml").read_text())
        doc = document(self.tmp.name, {"allowed_groups": ["g"], "seat_resolution": "monitor"})
        self.assertEqual(sa.main(self.args(service="rdp", document=doc), host), 0)
        self.assertEqual(host.calls[-1], "loginctl show-seat seat0 -p ActiveSession --value")

    def test_invalid_documents_change_nothing(self):
        host = FakeHost(self.root)
        doc = document(self.tmp.name, {"allowed_groups": []})
        self.assertEqual(sa.main(self.args(service="rdp", document=doc), host), 2)
        self.assertFalse((self.root / "etc/oe-rdp/oe-rdp.toml").exists())
        self.assertEqual(host.calls, [])

    def test_ldap_password_comes_from_stdin_into_a_private_file(self):
        host = FakeHost(self.root)
        doc = document(self.tmp.name, LDAP)
        self.assertEqual(sa.main(self.args(service="ldap", document=doc), host, io.StringIO("s3cret\n")), 0)
        snippet = self.root / es.SSSD_LDAP_SNIPPET.lstrip("/")
        self.assertEqual(stat.S_IMODE(snippet.stat().st_mode), 0o600)
        self.assertTrue(snippet.read_text().endswith("ldap_default_authtok = s3cret\n"))
        self.assertEqual(host.calls, ["sssctl config-check", "systemctl restart sssd"])

    def test_ldap_is_rolled_back_when_sssd_rejects_it(self):
        snippet = self.root / es.SSSD_LDAP_SNIPPET.lstrip("/")
        snippet.parent.mkdir(parents=True)
        snippet.write_text("previous\n")
        host = FakeHost(self.root, fail=["sssctl"])
        doc = document(self.tmp.name, LDAP)
        self.assertEqual(sa.main(self.args(service="ldap", document=doc), host, io.StringIO("")), 1)
        self.assertEqual(snippet.read_text(), "previous\n")
        self.assertEqual(host.calls[-1], "systemctl restart sssd")

    def test_thunderbird_needs_the_application_or_installs_it(self):
        host = FakeHost(self.root)
        dav = document(self.tmp.name, {"carddav_url": "https://cloud.example.com/dav/{user}/"})
        self.assertEqual(sa.main(self.args(service="thunderbird", ldap=None, dav=dav, install=False), host), 1)
        (self.root / "usr/lib/thunderbird").mkdir(parents=True)
        self.assertEqual(sa.main(self.args(service="thunderbird", ldap=None, dav=dav, install=True), host), 0)
        self.assertNotIn("pacman", " ".join(host.calls), "already installed")
        cfg = (self.root / "usr/lib/thunderbird/omarchy-enterprise.cfg").read_text()
        self.assertIn("oeUser", cfg)
        self.assertTrue((self.root / "usr/lib/thunderbird/defaults/pref/omarchy-enterprise.js").exists())

    def test_sessions_need_a_user_except_for_list(self):
        host = FakeHost(self.root)
        self.assertEqual(sa.main(self.args(service="sessions", action="close", user=None), host), 2)
        self.assertEqual(sa.main(self.args(service="sessions", action="list", user=None), host), 0)
        self.assertTrue(host.calls[-1].endswith("hypr-rdp sessions list"))

    def test_status_reads_the_current_settings(self):
        host = FakeHost(self.root)
        (self.root / "etc/oe-rdp").mkdir(parents=True)
        (self.root / "etc/oe-rdp/oe-rdp.toml").write_text(es.rdp_render({"allowed_groups": ["g"]}))
        result = sa.status(host)
        self.assertEqual(result["enabled"], "enabled")
        self.assertEqual(result["document"]["allowed_groups"], ["g"])


    def test_write_creates_private_backups_and_ldap_removes_secret_backups(self):
        # M4: backups created with target mode (0600) via O_EXCL; secret LDAP backups removed after success
        host = FakeHost(self.root)
        conf = host.path(es.SSSD_LDAP_SNIPPET)
        conf.parent.mkdir(parents=True, exist_ok=True)
        conf.write_text("ldap_default_authtok = old-secret\n", encoding="utf-8")
        conf.chmod(0o600)

        b1 = sa._write(host, es.SSSD_LDAP_SNIPPET, "mid-secret\n", 0o600)
        b2 = sa._write(host, es.SSSD_LDAP_SNIPPET, "mid-secret-2\n", 0o600)
        self.assertIsNotNone(b1)
        self.assertIsNotNone(b2)
        self.assertNotEqual(b1, b2)
        self.assertEqual(b1.stat().st_mode & 0o777, 0o600)
        self.assertEqual(b2.stat().st_mode & 0o777, 0o600)
        b1.unlink()
        b2.unlink()

        doc = {"servers": ["ldaps://ldap.example.com"], "search_base": "dc=example,dc=com",
               "bind_dn": "cn=bind,dc=example,dc=com", "use_for_login": True, "ca_certificate": "",
               "allowed_groups": ["users"]}
        sa.apply_ldap(host, doc, "new-secret")
        self.assertEqual(list(conf.parent.glob("*.bak-*")), [])

        sa.apply_ldap(host, dict(doc, use_for_login=False), "")
        self.assertFalse(conf.exists())
        self.assertEqual(list(conf.parent.glob("*.bak-*")), [])

    def test_cups_backend_unlinks_temp_file_on_io_error(self):
        # L9: cups/oe-smb must never leak root-owned temp spool files on OSError
        import importlib.machinery, importlib.util, io
        from unittest import mock
        backend_path = Path(__file__).resolve().parent.parent / "cups/oe-smb"
        loader = importlib.machinery.SourceFileLoader("oe_smb_test", str(backend_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        tmp_dir = Path(tempfile.mkdtemp())
        class BrokenStream(io.RawIOBase):
            def read(self, n=-1):
                raise OSError("disk read failed")
        fake_user = type("U", (), {"pw_name": "alice", "pw_gid": 1000, "pw_dir": str(tmp_dir)})()
        with mock.patch.object(mod.sys, "argv", ["oe-smb", "1", "alice", "t", "1", ""]),              mock.patch.object(mod.sys, "stdin", type("S", (), {"buffer": BrokenStream()})()),              mock.patch.dict(mod.os.environ, {"DEVICE_URI": "oe-smb://srv/prt", "AUTH_UID": "1000"}, clear=False),              mock.patch.object(mod.pwd, "getpwuid", return_value=fake_user),              mock.patch.object(mod, "ticket_cache", return_value="/tmp/krb5cc_1000"),              mock.patch.object(mod.tempfile, "gettempdir", return_value=str(tmp_dir)):
            rc = mod.main()
        self.assertEqual(rc, mod.FAILED)
        self.assertEqual(list(tmp_dir.glob("oe-smb-*")), [])

if __name__ == "__main__":
    unittest.main()
