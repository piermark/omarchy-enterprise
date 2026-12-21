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

    def test_language_is_read_from_any_line(self):
        script = (ROOT / "greeter" / "greeter").read_text()
        start = script.index("lang=$(sed")
        code = script[start:script.index("\n\n", start)]
        with tempfile.TemporaryDirectory() as folder:
            conf = Path(folder) / "locale.conf"
            code = code.replace("/etc/locale.conf", str(conf)) + '\nprintf %s "${LANG:-}"'
            for text, expected in (("LANG=it_IT.UTF-8\n", "it_IT.UTF-8"),
                                   ("# comment\nLC_TIME=en_GB.UTF-8\nLANG=\"it_IT.UTF-8\"\nLC_PAPER=C\n", "it_IT.UTF-8"),
                                   ("LANGUAGE=de\n  LANG='fr_FR.UTF-8'  ", "fr_FR.UTF-8"),
                                   ("#LANG=de_DE.UTF-8\n", "C.UTF-8"), ("", "C.UTF-8")):
                conf.write_text(text)
                out = subprocess.run(["bash", "-c", code], capture_output=True, text=True, check=True,
                                     env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
                self.assertEqual(out.stdout, expected, text)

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


class CloseRemoteSessionTests(unittest.TestCase):
    """The login screen logs off a separate remote desktop of the same account before the desktop starts."""

    def run_hook(self, listing, pam_type="open_session", manager_env=None):
        import socket
        import subprocess
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as fake:
            calls = Path(fake, "calls")
            runtime = Path(fake, "run")
            bus = None
            if manager_env is not None:
                runtime.joinpath("1500").mkdir(parents=True)
                bus = socket.socket(socket.AF_UNIX)
                bus.bind(str(runtime / "1500" / "bus"))
                Path(fake, "manager-env").write_text(manager_env)
            runuser = (f'case "$*" in *show-environment*) cat {fake}/manager-env ;; '
                       f'*unset-environment*) a="$*"; echo "unset ${{a##*unset-environment }}" >> {calls} ;; esac\n')
            for name, body in (("oe-rdp-sessions", f'echo "$*" >> {calls}\n[ "$1" = list ] && printf "%b\\n" "{listing}"\n'),
                               ("id", "echo 1500\n"), ("logger", "true\n"), ("systemctl", "exit 3\n"), ("sleep", "true\n"),
                               ("runuser", runuser), ("env", 'exec "$@"\n'), ("grep", 'exec /usr/bin/grep "$@"\n')):
                Path(fake, name).write_text("#!/bin/sh\n" + body)
                Path(fake, name).chmod(0o755)
            script = (root.joinpath("greeter/close-remote-session").read_text()
                      .replace("/usr/bin/", fake + "/").replace("/run/user/", f"{runtime}/"))
            subprocess.run(["sh", "-c", script], env={"PAM_TYPE": pam_type, "PAM_USER": "user1@example.com", "PATH": "/usr/bin"},
                           check=True, timeout=10)
            return calls.read_text().split("\n")[:-1] if calls.exists() else []

    def test_remote_session_of_the_user_is_closed(self):
        listing = "UID USER KIND\\n1500 user1@example.com remote 42 - - 0h01m"
        self.assertEqual(self.run_hook(listing), ["list", "close 1500"])

    def test_remote_environment_left_in_the_user_manager_is_cleared(self):
        manager = ("HOME=/home/user1\nLD_LIBRARY_PATH=/var/lib/oe-rdp/aquamarine:/usr/lib/oe-rdp/aquamarine\n"
                   "AQ_HEADLESS_RENDER_NODE=/dev/dri/renderD128\nWAYLAND_DISPLAY=wayland-1\nLANG=it_IT.UTF-8\n")
        calls = self.run_hook("", manager_env=manager)
        self.assertEqual(calls, ["list", "unset AQ_HEADLESS_RENDER_NODE WAYLAND_DISPLAY LD_LIBRARY_PATH"])
        self.assertEqual(self.run_hook("", manager_env="HOME=/home/user1\nLD_LIBRARY_PATH=/opt/x\n"), ["list"])

    def test_seat_session_or_other_users_are_left_alone(self):
        self.assertEqual(self.run_hook("1500 user1@example.com seat 42\\n1600 user2 remote 43"), ["list"])
        self.assertEqual(self.run_hook("1500 user1@example.com remote 42", pam_type="close_session"), [])
