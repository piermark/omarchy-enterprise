# SPDX-License-Identifier: MIT
"""oe.laps: Microsoft LAPS (legacy) settings, rotation order (AD first), no password in logs (fake AD)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import group_policy as gp
from oe import laps
from oe import services_apply as sa

ADMPWD = "Software\\Policies\\Microsoft Services\\AdmPwd"
NOW = 1_800_000_000


class FakeDirectory:
    def __init__(self, expiration=None, writable=True):
        self.value, self.writable, self.stored = expiration, writable, []

    def expiration(self):
        return self.value

    def may_write(self):
        return self.writable

    def store(self, password, expiration):
        self.stored.append((password, expiration))
        self.value = expiration


class FakeHost(sa.Host):
    def __init__(self, root, chpasswd_fails=False, accounts=()):
        super().__init__(root)
        self.calls, self.inputs, self.fail, self.accounts = [], [], chpasswd_fails, accounts

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        if input_text is not None:
            self.inputs.append((args[0], input_text))
        code = 0
        if args[0] == "chpasswd" and self.fail:
            code = 1
        if args[:3] == ("getent", "-s", "files"):
            code = 0 if args[-1] in self.accounts else 2
        if args[:2] == ("systemctl", "is-enabled"):
            code = 1
        return SimpleNamespace(returncode=code, stdout="", stderr="")


def settings(**changes):
    return dict(laps.DEFAULTS, enabled=True, **changes)


class LapsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_policy_from_the_laps_gpo(self):
        keys = gp.merge([({"name": "laps"}, [(ADMPWD, "AdmPwdEnabled", 1), (ADMPWD, "PasswordComplexity", 3),
                                             (ADMPWD, "PasswordLength", 20), (ADMPWD, "PasswordAgeDays", 7),
                                             (ADMPWD, "PwdExpirationProtectionEnabled", 0)])])
        self.assertEqual(laps.policy(keys), {"enabled": True, "complexity": 3, "length": 20, "age_days": 7,
                                             "protection": False, "account": ""})
        self.assertFalse(laps.policy({})["enabled"])

    def test_generated_passwords_follow_the_complexity(self):
        for complexity, groups in ((1, [laps.UPPER]), (2, [laps.UPPER, laps.LOWER]),
                                   (4, [laps.UPPER, laps.LOWER, laps.DIGITS, laps.SPECIAL])):
            password = laps.generate(complexity, 14)
            self.assertEqual(len(password), 14)
            self.assertTrue(all(any(c in g for c in password) for g in groups))
            self.assertTrue(set(password) <= set("".join(groups)))
            self.assertNotIn(":", password)

    def test_rotation_writes_ad_first_then_chpasswd(self):
        host, directory = FakeHost(self.root), FakeDirectory(None)
        state = laps.run(host, settings(), directory=directory, now=lambda: NOW)
        password, expiration = directory.stored[0]
        self.assertEqual(host.inputs, [("chpasswd", f"root:{password}\n")])
        self.assertEqual(round(laps.from_filetime(expiration)), NOW + 30 * 86400)
        self.assertEqual((state["rotated"], state["account"]), (True, "root"))
        self.assertNotIn(password, json.dumps(state))

    def test_valid_password_is_kept_and_reset_or_protection_rotate(self):
        later = laps.to_filetime(NOW + 10 * 86400)
        host = FakeHost(self.root)
        self.assertFalse(laps.run(host, settings(), directory=FakeDirectory(later), now=lambda: NOW)["rotated"])
        self.assertEqual(host.inputs, [])
        self.assertEqual(laps.due(0, settings(), NOW), "reset by an administrator")
        self.assertEqual(laps.due(laps.to_filetime(NOW - 5), settings(), NOW), "expired")
        far = laps.to_filetime(NOW + 400 * 86400)
        self.assertEqual(laps.due(far, settings(), NOW), "expiration later than the policy allows")
        self.assertEqual(laps.due(far, settings(protection=False), NOW), "")

    def test_failed_local_change_marks_ad_for_a_new_attempt(self):
        directory = FakeDirectory(None)
        state = laps.run(FakeHost(self.root, chpasswd_fails=True), settings(), directory=directory, now=lambda: NOW)
        self.assertIn("chpasswd failed", state["error"])
        self.assertEqual(directory.stored[-1], (None, laps.to_filetime(NOW)))

    def test_no_permission_changes_nothing(self):
        host = FakeHost(self.root)
        state = laps.run(host, settings(), directory=FakeDirectory(None, writable=False), now=lambda: NOW)
        self.assertIn("Set-AdmPwdComputerSelfPermission", state["waiting"])
        self.assertNotIn("error", state)
        self.assertEqual(host.inputs, [])

    def test_waiting_for_permission_is_not_a_group_policy_error(self):
        (self.root / "etc/samba").mkdir(parents=True)
        (self.root / "etc/samba/smb.conf").write_text("[global]\n    realm = EXAMPLE.COM\n")
        policy = ({"guid": "{L}", "name": "laps", "omarchy_settings": 0}, [(ADMPWD, "AdmPwdEnabled", 1)])
        lines, state = gp.update(FakeHost(self.root), sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]),
                                 laps_directory=FakeDirectory(None, writable=False), now=lambda: NOW)
        self.assertEqual(state["errors"], [])
        self.assertTrue(state["laps"]["waiting"])
        self.assertTrue(any(line.startswith("LAPS: waiting for the domain's permission") for line in lines))

    def test_admin_account_name_only_if_it_exists_locally(self):
        self.assertEqual(laps.account(FakeHost(self.root, accounts=("oe-admin",)), "oe-admin"), "oe-admin")
        self.assertEqual(laps.account(FakeHost(self.root), "Administrator"), "root")
        self.assertEqual(laps.account(FakeHost(self.root), "bad;name"), "root")

    def test_gpupdate_runs_laps_and_gpresult_shows_no_password(self):
        (self.root / "etc/samba").mkdir(parents=True)
        (self.root / "etc/samba/smb.conf").write_text("[global]\n    realm = EXAMPLE.COM\n")
        host, directory = FakeHost(self.root), FakeDirectory(None)
        policy = ({"guid": "{L}", "name": "laps", "omarchy_settings": 0}, [(ADMPWD, "AdmPwdEnabled", 1)])
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]),
                                 laps_directory=directory, now=lambda: NOW)
        password = directory.stored[0][0]
        self.assertIn("laps", state["changed"])
        recorded = (self.root / gp.STATE.lstrip("/")).read_text()
        self.assertNotIn(password, recorded + "\n".join(lines) + gp.report(state))
        self.assertIn("account root, every 30 days", gp.report(state))
        lines, state = gp.update(host, sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]),
                                 laps_directory=FakeDirectory(None), dry_run=True, now=lambda: NOW)
        self.assertTrue(any("LAPS: would check the password of root" in line for line in lines))



class LdapSealFallbackTests(unittest.TestCase):
    def _fake_lp(self, initial="sign"):
        class FakeLP:
            def __init__(self, value):
                self.values = {"client ldap sasl wrapping": value}
                self.history = []

            def get(self, key):
                return self.values.get(key)

            def set(self, key, value):
                self.values[key] = value
                self.history.append((key, value))

        return FakeLP(initial)

    def test_open_samdb_uses_seal_when_supported(self):
        lp = self._fake_lp("sign")
        seen = []

        class FakeSamDB:
            def __init__(self, **kwargs):
                seen.append((kwargs["url"], kwargs["lp"].get("client ldap sasl wrapping")))

            def domain_dn(self):
                return "DC=example,DC=com"

        db, sealed, warning = laps.open_samdb("dc01.example.com", lp, object(), samdb_cls=FakeSamDB)
        self.assertIsInstance(db, FakeSamDB)
        self.assertTrue(sealed)
        self.assertEqual(warning, "")
        self.assertEqual(seen, [("ldap://dc01.example.com", "seal")])

    def test_open_samdb_falls_back_to_default_on_seal_failure(self):
        lp = self._fake_lp("sign")
        attempts = []

        class FakeSamDB:
            def __init__(self, **kwargs):
                wrapping = kwargs["lp"].get("client ldap sasl wrapping")
                attempts.append((kwargs["url"], wrapping))
                if wrapping == "seal":
                    raise RuntimeError("SASL seal rejected by DC")

            def domain_dn(self):
                return "DC=example,DC=com"

        with self.assertLogs("oe.laps", level="WARNING") as logs:
            db, sealed, warning = laps.open_samdb("dc01.example.com", lp, object(), samdb_cls=FakeSamDB)
        self.assertIsInstance(db, FakeSamDB)
        self.assertFalse(sealed)
        self.assertIn("fell back to sign", warning)
        self.assertTrue(any("fell back to sign" in msg for msg in logs.output))
        self.assertEqual(attempts, [("ldap://dc01.example.com", "seal"), ("ldap://dc01.example.com", "sign")])

    def test_adadmin_directory_connect_uses_seal_with_fallback(self):
        from oe.adadmin import directory as ad_dir
        lp = self._fake_lp("sign")
        domain = SimpleNamespace(dc="dc01.example.com")

        class FallbackSamDB:
            def __init__(self, **kwargs):
                if kwargs["lp"].get("client ldap sasl wrapping") == "seal":
                    raise RuntimeError("seal unsupported")

            def domain_dn(self):
                return "DC=example,DC=com"

        with self.assertLogs("oe.laps", level="WARNING"):
            conn = ad_dir.Directory.connect(domain, lp, object(), samdb_cls=FallbackSamDB)
        self.assertFalse(conn.sealed)
        self.assertIn("fell back", conn.ldap_warning)

    def test_group_policy_reports_ldap_seal_and_fallback_info(self):
        root = Path(tempfile.mkdtemp())
        (root / "etc/samba").mkdir(parents=True)
        (root / "etc/samba/smb.conf").write_text("[global]\n    realm = EXAMPLE.COM\n")
        policy = ({"guid": "{L}", "name": "laps", "omarchy_settings": 0}, [(ADMPWD, "AdmPwdEnabled", 1)])

        sealed_dir = FakeDirectory(None, writable=False)
        sealed_dir.sealed = True
        sealed_dir.ldap_warning = ""
        lines, state = gp.update(FakeHost(root), sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]),
                                 laps_directory=sealed_dir, now=lambda: NOW)
        self.assertTrue(state["laps"]["ldap_sealed"])
        self.assertTrue(any("INFO LDAP transport sealed" in line for line in lines))

        fb_dir = FakeDirectory(None, writable=False)
        fb_dir.sealed = False
        fb_dir.ldap_warning = "LDAP SASL seal unavailable on dc1; fell back to sign"
        lines2, state2 = gp.update(FakeHost(root), sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", [policy]),
                                   laps_directory=fb_dir, now=lambda: NOW)
        self.assertFalse(state2["laps"]["ldap_sealed"])
        self.assertTrue(any("fell back to sign" in line for line in lines2))

    def test_render_smb_enables_seal_and_pkgbuild_never_touches_existing_smb_conf(self):
        from oe import workstation_setup as ws
        profile = {"domain": {"name": "example.com", "workgroup": "EXAMPLE", "controllers": ["dc01.example.com"]}}
        rendered = ws.render_smb(profile, "ws01")
        self.assertIn("client ldap sasl wrapping = seal", rendered)
        pkgbuild = (Path(__file__).resolve().parent.parent / "packaging/PKGBUILD").read_text(encoding="utf-8")
        self.assertNotIn("smb.conf", pkgbuild)
        self.assertNotIn("install=", pkgbuild)

if __name__ == "__main__":
    unittest.main()


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def host(self):
        host = FakeHost(self.root)
        original = host.run
        def run(*args, **kw):
            if args[:2] == ("pacman", "-Q"):
                host.calls.append(args)
                return SimpleNamespace(returncode=0, stdout="omarchy-enterprise 1.0.0-15\nomarchy 4.6.1-1\n", stderr="")
            return original(*args, **kw)
        host.run = run
        return host

    def directory(self, writable=True, os=None):
        d = FakeDirectory(None)
        d.os = dict(os or {"operatingSystem": "", "operatingSystemVersion": ""})
        d.written = []
        d.can_write = lambda *a: writable
        d.set_attributes = lambda values: d.written.append(values)
        return d

    def test_publish_only_when_different_and_allowed(self):
        from oe import os_report
        host, d = self.host(), self.directory()
        self.assertIn("published", os_report.publish(host, d))
        self.assertEqual(d.written, [{"operatingSystem": "Omarchy Enterprise", "operatingSystemVersion": "1.0.0-15 (Omarchy 4.6.1)"}])
        self.assertIn("unchanged", os_report.publish(host, d))
        self.assertEqual(len(d.written), 1)
        denied = self.directory(writable=False)
        self.assertIn("may not", os_report.publish(host, denied))
        self.assertEqual(denied.written, [])

    def test_gpupdate_publishes_with_the_machine_directory(self):
        (self.root / "etc/samba").mkdir(parents=True)
        (self.root / "etc/samba/smb.conf").write_text("[global]\n    realm = EXAMPLE.COM\n")
        d = self.directory()
        lines, state = gp.update(self.host(), sa._write, sa._restore, sa._ok, fetch=lambda: ("dc1", []),
                                 laps_directory=d, now=lambda: NOW)
        self.assertTrue(any("published to Active Directory" in line for line in lines))
        self.assertEqual(state["errors"], [])
