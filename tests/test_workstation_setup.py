# SPDX-License-Identifier: MIT
"""oe.workstation_setup: workstation profile, export, join and apply (fake host, no real system)."""
import contextlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import enterprise_services as es
from oe import services_apply as sa
from oe import workstation_setup as ws

SMB = """[global]
    password server = dc01.example.com dc02.example.com
    workgroup = EXAMPLE
    realm = EXAMPLE.COM
    security = ADS
    netbios name = WS01
"""
SSSD = """[sssd]
domains = example.com
[domain/example.com]
id_provider = ad
ad_gpo_access_control = enforcing
cache_credentials = False
fallback_homedir = /home/%d/%u
default_shell = /bin/bash
"""


class FakeHost(ws.Host):
    def __init__(self, root, *, member=False, fail=(), synced=True):
        super().__init__(root)
        self.calls, self.inputs, self.member, self.fail, self.synced = [], [], member, fail, synced

    def hostname(self):
        return "ws02.example.com"

    def which(self, tool):
        return f"/usr/bin/{tool}"

    def private_dir(self):
        directory = Path(tempfile.mkdtemp())
        return contextlib.nullcontext(str(directory))

    def run(self, *args, input_text=None, env=None, timeout=60):
        self.calls.append(args)
        if input_text is not None:
            self.inputs.append((args[0], input_text))
        code = 1 if any(word in " ".join(args) for word in self.fail) else 0
        out = ""
        if args[:3] == ("net", "ads", "testjoin"):
            code = 0 if self.member else 1
        if args[:2] == ("net", "ads") and args[2] == "join" and code == 0:
            self.member = True
            secrets = self.path("/var/lib/samba/private/secrets.tdb")
            secrets.parent.mkdir(parents=True, exist_ok=True)
            secrets.write_text("x")
        if args[0] == "timedatectl":
            out = "yes\n" if self.synced else "no\n"
        if args[:2] == ("systemctl", "is-enabled"):
            out = "enabled\n"
        if args[:2] == ("klist", "-k"):
            out = "1 TERMSRV/ws02.example.com@EXAMPLE.COM\n"
        return SimpleNamespace(returncode=code, stdout=out, stderr="error" if code else "")


def profile(**overrides):
    document = ws.default_profile()
    document["domain"].update(name="example.com", workgroup="EXAMPLE")
    document["login_screen"]["enabled"] = False
    for key, value in overrides.items():
        document[key].update(value)
    return document


class ProfileTests(unittest.TestCase):
    def test_render_and_parse_round_trip_without_secrets(self):
        source = profile(rdp={"enabled": True, "allowed_groups": ["domain users@example.com"],
                              "session_mode": "multisession"},
                         ssh={"enabled": True, "groups": ["Domain Admins@example.com"]},
                         proxy={"enabled": True, "host": "proxy.example.com", "port": 3128,
                                "exceptions": [".example.com"]})
        text = ws.render(source)
        again = ws.parse(text)
        self.assertEqual(again, ws.validate(source))
        self.assertEqual(again["ssh"]["groups"], ["domain admins"])
        self.assertTrue(again["rdp"]["enabled"])
        settings = "\n".join(line for line in text.lower().splitlines() if not line.startswith("#"))
        for word in ("password", "secret", "ws01", "192.0.2"):
            self.assertNotIn(word, settings)

    def test_rejects_wrong_values(self):
        for change in ({"domain": {"name": "not a domain"}}, {"domain": {"ou": "a/b=c"}},
                       {"access": {"admin_groups": ["admins@other.com"]}},
                       {"rdp": {"enabled": True, "allowed_groups": []}},
                       {"ssh": {"enabled": True, "groups": []}},
                       {"domain": {"controllers": ["dc.other.com"]}}):
            document = profile()
            for section, values in change.items():
                document[section].update(values)
            with self.subTest(change=change), self.assertRaises(ws.Invalid):
                ws.validate(document)
        with self.assertRaises(ws.Invalid):
            ws.parse("version = 2\n")

    def test_domain_files_match_the_reference_workstation(self):
        document = ws.validate(profile(domain={"controllers": ["dc01.example.com"]}))
        smb = ws.render_smb(document, "ws02")
        self.assertIn("netbios name = WS02", smb)
        self.assertIn("kerberos method = secrets only", smb)
        self.assertIn("spn_prefixes=host:account_name:sync_spns", smb)
        self.assertIn("password server = dc01.example.com", smb)
        sssd = ws.render_sssd(document, "ws02.example.com")
        for line in ("access_provider = ad", "ad_gpo_map_remote_interactive = +oe-rdp",
                     "ad_hostname = ws02.example.com", "use_fully_qualified_names = True"):
            self.assertIn(line, sssd)
        self.assertIn("%domain\\ admins@example.com ALL=(ALL:ALL) ALL", ws.render_sudoers(document))
        self.assertIn('subject.isInGroup("domain admins@example.com")', ws.render_polkit(document))


class HostTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def put(self, path, text):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def read(self, path):
        return (self.root / path.lstrip("/")).read_text()

    def test_export_reads_the_reference_workstation(self):
        self.put(ws.SMB_CONF, SMB)
        self.put(ws.SSSD_CONF, SSSD)
        self.put(ws.SUDOERS, "%domain\\ admins@example.com ALL=(ALL:ALL) ALL\n%it\\ staff@example.com ALL=(ALL:ALL) ALL\n")
        self.put(es.RDP_CONFIG, es.rdp_render(es.rdp_validate({"allowed_groups": ["domain users@example.com"]})))
        exported = ws.export(FakeHost(self.root))
        self.assertEqual(exported["domain"]["name"], "example.com")
        self.assertEqual(exported["domain"]["controllers"], ["dc01.example.com", "dc02.example.com"])
        self.assertEqual(exported["access"]["admin_groups"], ["domain admins", "it staff"])
        self.assertTrue(exported["rdp"]["enabled"])
        self.assertNotIn("WS01", ws.render(exported))

    def test_export_refuses_a_pc_outside_the_domain(self):
        with self.assertRaises(ws.Invalid):
            ws.export(FakeHost(self.root))

    def test_join_uses_the_password_once_and_configures_the_domain(self):
        self.put(ws.PAM_LOGIN_AD, "")  # remote_shell is not used here; ssh disabled
        host = FakeHost(self.root)
        lines = ws.apply(host, sa._write, sa._restore, sa._ok, profile(), account="joiner",
                         password="S3cret-value")
        self.assertEqual(host.inputs, [("kinit", "S3cret-value\n")])
        joins = [c for c in host.calls if c[:3] == ("net", "ads", "join")]
        self.assertEqual(joins, [("net", "ads", "join", "-k", "osName=Omarchy Enterprise", "osVer=unknown")])
        self.assertTrue(any(c[:4] == ("net", "ads", "setspn", "add") and c[4] == "TERMSRV/ws02.example.com"
                            for c in host.calls))
        self.assertIn("netbios name = WS02", self.read(ws.SMB_CONF))
        self.assertIn("ad_hostname = ws02.example.com", self.read(ws.SSSD_CONF))
        self.assertEqual(oct((self.root / ws.SSSD_CONF.lstrip("/")).stat().st_mode & 0o777), "0o600")
        self.assertIn("pam_sss.so", self.read(ws.PAM_AUTH_AD))
        self.assertIn("sss", self.read(ws.NSS_LINES))
        everything = "\n".join(lines) + "".join(p.read_text(errors="ignore") for p in self.root.rglob("*") if p.is_file())
        self.assertNotIn("S3cret-value", everything)
        self.assertIn("  trust with the domain: ok", lines)

    def test_join_failure_restores_the_domain_files(self):
        self.put(ws.SMB_CONF, "[global]\n    workgroup = OLD\n")
        host = FakeHost(self.root, fail=("ads join",))
        with self.assertRaises(RuntimeError):
            ws.apply(host, sa._write, sa._restore, sa._ok, profile(), account="joiner", password="pw")
        self.assertEqual(self.read(ws.SMB_CONF), "[global]\n    workgroup = OLD\n")
        self.assertFalse((self.root / ws.KRB5_CONF.lstrip("/")).exists())
        self.assertFalse((self.root / ws.SSSD_CONF.lstrip("/")).exists())

    def test_member_skips_the_join_and_needs_no_password(self):
        self.put(ws.SMB_CONF, SMB)
        self.put("/var/lib/samba/private/secrets.tdb", "x")
        host = FakeHost(self.root, member=True)
        lines = ws.apply(host, sa._write, sa._restore, sa._ok, profile())
        self.assertTrue(any("join skipped" in line for line in lines))
        self.assertFalse(any(c[:1] == ("kinit",) for c in host.calls))
        self.assertEqual(self.read(ws.SMB_CONF), SMB, "a member keeps its Samba configuration")

    def test_preflight_stops_before_touching_anything(self):
        host = FakeHost(self.root, synced=False)
        with self.assertRaises(RuntimeError) as raised:
            ws.apply(host, sa._write, sa._restore, sa._ok, profile(), account="joiner", password="pw")
        self.assertIn("clock", str(raised.exception))
        self.assertFalse(any(self.root.rglob("*.conf")))

    def test_other_domain_is_refused(self):
        self.put(ws.SMB_CONF, SMB.replace("EXAMPLE.COM", "OTHER.ORG"))
        with self.assertRaises(RuntimeError):
            ws.apply(FakeHost(self.root), sa._write, sa._restore, sa._ok, profile(), account="a", password="p")


if __name__ == "__main__":
    unittest.main()
