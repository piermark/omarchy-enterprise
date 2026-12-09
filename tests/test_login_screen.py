# SPDX-License-Identifier: MIT
"""oe.login_screen: greetd with the Enterprise login screen on Omarchy 4.6."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import login_screen as ls
from oe import services_apply as sa

ROOT = Path(__file__).resolve().parent.parent
SSSD = """[sssd]
domains = example.com

[domain/example.com]
id_provider = ad
ad_gpo_access_control = enforcing

[domain/local]
id_provider = files
"""


class FakeHost(sa.Host):
    def __init__(self, root, fail=()):
        super().__init__(root)
        self.calls, self.fail = [], fail

    def run(self, *args, input_text=None, timeout=60):
        self.calls.append(args)
        code = 1 if any(word in args for word in self.fail) else 0
        return SimpleNamespace(returncode=code, stdout="", stderr="refused" if code else "")


class LoginScreenTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        for path in (ls.GREETER, ls.GREETER_QML, ls.OMARCHY_SPLASH, ls.GREETD_UNIT, "/usr/lib/systemd/system/sddm.service"):
            target = self.root / path.lstrip("/")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("x")
        for kind in ("ad", "standard"):
            target = self.root / ls.TEMPLATES.lstrip("/") / f"pam-{kind}"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((ROOT / "greeter" / f"pam-{kind}").read_text())

    def put(self, path, text):
        target = self.root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def read(self, path):
        return (self.root / path.lstrip("/")).read_text()

    def enable(self, host):
        return ls.enable(host, sa._write, sa._restore, sa._ok)

    def test_ad_domains_only_ad_providers(self):
        self.assertEqual(ls.ad_domains(SSSD), ["example.com"])
        self.assertEqual(ls.ad_domains("[domain/x]\nid_provider = ldap\n"), [])

    def test_enable_on_a_joined_machine(self):
        self.put(ls.AD_STACK, "auth substack system-auth-ad\n")
        self.put(ls.SSSD_CONF, SSSD)
        self.put(ls.SMB_CONF, "[global]\n   workgroup = EXAMPLE\n   realm = EXAMPLE.COM\n")
        self.put(ls.GREETD_CONFIG, 'service = "omarchy-login"\n')
        host = FakeHost(self.root)
        lines = self.enable(host)
        self.assertIn("system-login-ad", self.read(ls.PAM_PATH))
        dropin = self.read(ls.SSSD_DROPIN)
        self.assertIn("[domain/example.com]\nad_gpo_map_interactive = +omarchy-enterprise-login", dropin)
        self.assertNotIn("domain/local", dropin)
        self.assertEqual(os.stat(self.root / ls.SSSD_DROPIN.lstrip("/")).st_mode & 0o777, 0o600)
        config = self.read(ls.GREETD_CONFIG)
        self.assertIn('service = "omarchy-enterprise-login"', config)
        self.assertIn(f'command = "{ls.GREETER}"', config)
        self.assertNotIn("initial_session", config)  # no autologin
        self.assertIn(("systemctl", "enable", "--force", "greetd.service"), host.calls)
        self.assertIn(("systemctl", "disable", "sddm.service"), host.calls)
        targets = self.read(ls.TARGETS)
        self.assertIn("domain_label=EXAMPLE\n", targets)
        self.assertIn("domain_suffix=example.com\n", targets)
        self.assertTrue(any("next boot" in line for line in lines))
        status = ls.status(host)
        self.assertEqual(status["greetd_config"], "enterprise")
        self.assertTrue(status["pam_service"] and status["sssd_gpo_mapping"])

    def test_sssd_rejection_restores_and_stops_before_greetd(self):
        self.put(ls.AD_STACK, "x\n")
        self.put(ls.SSSD_CONF, SSSD)
        self.put(ls.GREETD_CONFIG, "omarchy\n")
        host = FakeHost(self.root, fail=("config-check",))
        with self.assertRaises(RuntimeError):
            self.enable(host)
        self.assertFalse((self.root / ls.SSSD_DROPIN.lstrip("/")).exists())
        self.assertEqual(self.read(ls.GREETD_CONFIG), "omarchy\n")
        self.assertNotIn(("systemctl", "enable", "--force", "greetd.service"), host.calls)

    def test_target_values_are_checked(self):
        with self.assertRaises(ValueError):
            ls.render_targets("example.com\ndefault=local", "EXAMPLE")
        self.assertEqual(ls.workgroup("[global]\n workgroup = AB-1\n"), "AB-1")

    def test_standard_stack_without_active_directory(self):
        host = FakeHost(self.root)
        self.enable(host)
        self.assertFalse((self.root / ls.TARGETS.lstrip("/")).exists())
        self.assertIn("system-local-login", self.read(ls.PAM_PATH))
        self.assertFalse((self.root / ls.SSSD_DROPIN.lstrip("/")).exists())

    def test_missing_greeter_refuses_without_changes(self):
        (self.root / ls.GREETER_QML.lstrip("/")).unlink()
        host = FakeHost(self.root)
        with self.assertRaises(RuntimeError):
            self.enable(host)
        self.assertFalse((self.root / ls.PAM_PATH.lstrip("/")).exists())
        self.assertEqual(host.calls, [])

    def test_disable_goes_back_to_sddm(self):
        host = FakeHost(self.root)
        ls.disable(host, sa._ok)
        self.assertEqual(host.calls, [("systemctl", "disable", "greetd.service"), ("systemctl", "enable", "--force", "sddm.service")])

    def test_display_manager_reads_the_link(self):
        link = self.root / ls.DISPLAY_MANAGER.lstrip("/")
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to("/usr/lib/systemd/system/greetd.service")
        self.assertEqual(ls.display_manager(FakeHost(self.root)), "greetd")


class GreeterFilesTests(unittest.TestCase):
    def test_launcher_and_config(self):
        subprocess.run(["bash", "-n", str(ROOT / "greeter" / "greeter")], check=True)
        lua = (ROOT / "greeter" / "greeter.lua").read_text()
        self.assertIn(f"quickshell --path {ls.GREETER_QML}", lua)
        self.assertIn("/usr/lib/omarchy-enterprise/greeter/greeter.lua", (ROOT / "greeter" / "greeter").read_text())

    def test_qml_uses_omarchy_components_and_canonical_names(self):
        qml = (ROOT / "greeter" / "ui" / "greeter.qml").read_text()
        self.assertIn('import "file:///usr/share/omarchy/default/splash/ui"', qml)
        self.assertIn('["getent", "passwd", "--", typed]', qml)
        self.assertIn("Greetd.createSession(user)", qml)


if __name__ == "__main__":
    unittest.main()
