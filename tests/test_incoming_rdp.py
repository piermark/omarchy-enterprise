# SPDX-License-Identifier: MIT
"""The option "Incoming Remote Desktop (RDP)" and what depends on it."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from oe import enterprise_services as es
from oe import group_policy, incoming_rdp, update_policy
from oe import services_apply as sa
from oe import workstation_setup as ws

CONFIG = es.rdp_render(es.rdp_validate({"allowed_groups": ["kept@example.com"]}))
LOCAL = "var/lib/pacman/local/omarchy-enterprise-rdp-1.2.3-1"


class Host(sa.Host):
    """pacman -U/-S/-R change the local database, as the real one does."""

    def __init__(self, root, fail=(), repository=False, sessions=""):
        super().__init__(root)
        self.calls, self.timeouts, self.fail = [], {}, fail
        self.repository, self.sessions, self.archive = repository, sessions, "omarchy-enterprise-rdp 1.2.3-1\n"

    def run(self, *args, input_text=None, env=None, timeout=60):
        args = (args[0].rsplit("/", 1)[-1], *args[1:])
        line = " ".join(args)
        self.calls.append(line)
        self.timeouts[" ".join(args[:2])] = timeout
        code, out = int(any(word in line for word in self.fail)), ""
        if args[:2] == ("pacman", "-Si"):
            code = int(not self.repository)
        elif args[:2] == ("pacman", "-Qp"):
            out = self.archive
        elif args[0] == "pacman" and not code:
            (self.path("/" + LOCAL).rmdir if args[1] == "-R" else
             lambda: self.path("/" + LOCAL).mkdir(parents=True, exist_ok=True))()
        elif "is-enabled" in args:
            out = "enabled\n"
        elif "is-active" in args:
            out = "active\n"
        elif args[:2] == ("loginctl", "list-sessions"):
            out = "7 1000 user1 - 1 user - no -\n"
        elif args[:2] == ("loginctl", "show-session"):
            out = self.sessions
        elif args[0] == "oe-rdp-sessions":
            code = 1
        elif args[:2] == ("id", "-nu"):
            out = "user1@example.com\n"
        return SimpleNamespace(returncode=code, stdout=out, stderr="boom" if code else "")

    # what workstation_setup's host adds
    def hostname(self):
        return "ws02.example.com"

    def which(self, tool):
        return f"/usr/bin/{tool}"


class IncomingRdp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        which = patch("oe.update_policy.shutil.which", side_effect=lambda name: f"/usr/bin/{name}")
        which.start()
        self.addCleanup(which.stop)
        self.archive = Path(tmp.name) / "omarchy-enterprise-rdp-1.2.3-1-x86_64.pkg.tar.zst"
        self.archive.write_bytes(b"package")

    def installed(self, *, settings=True):
        (self.root / LOCAL).mkdir(parents=True)
        if settings:
            self.settings()

    def settings(self):
        (self.root / "etc/oe-rdp").mkdir(parents=True)
        (self.root / "etc/oe-rdp/oe-rdp.toml").write_text(CONFIG)
        (self.root / "etc/oe-rdp/oe-rdp.env").write_text("OE_RDP_BIND=192.0.2.10:3389\n")

    def files(self):
        return {path.name: path.read_text() for path in (self.root / "etc/oe-rdp").iterdir()}

    def test_the_package_decides(self):
        (self.root / "var/lib/pacman/local/omarchy-enterprise-1.2.4-1").mkdir(parents=True)
        (self.root / "var/lib/pacman/local/omarchy-enterprise-rdp-tools-1.0-1").mkdir()
        self.assertFalse(incoming_rdp.installed(Host(self.root)))
        self.installed()
        self.assertTrue(incoming_rdp.installed(Host(self.root)))
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            sa.main(SimpleNamespace(service="incoming-rdp", action="status"), Host(self.root))
        self.assertEqual(json.loads(out.getvalue()), {"enabled": True, "package": "omarchy-enterprise-rdp", "configured": True})

    def test_hyprland_holds_the_updates_back_only_with_the_package(self):
        engine = {"hyprland", "aquamarine", "hyprutils"}
        without = update_policy.holding_packages({}, self.root)
        self.assertEqual(without, ["samba", "sssd", "krb5", "omarchy", "omarchy-settings"])
        self.assertIn("hyprland", update_policy.holding_packages({"extra_excluded": ["hyprland"]}, self.root))
        self.installed()
        self.assertEqual(set(update_policy.holding_packages({}, self.root)), engine | set(without))
        self.assertEqual(update_policy.holding_packages({"allow_domain_critical": True}, self.root), [])

    def test_already_on_touches_nothing(self):
        self.installed()
        host, before = Host(self.root), self.files()
        self.assertIn("unchanged", incoming_rdp.enable(host, str(self.archive))[0])
        self.assertEqual((host.calls, self.files()), ([], before))

    def test_turning_it_on_from_a_file(self):
        host = Host(self.root)
        Path(f"{self.archive}.sig").write_bytes(b"signature")
        lines = incoming_rdp.enable(host, str(self.archive))
        self.assertEqual(lines, ["installed omarchy-enterprise-rdp", incoming_rdp.SETUP_HINT])
        self.assertTrue(host.calls[-1].startswith("pacman -U --noconfirm -- "))
        self.assertNotIn(str(self.archive), host.calls[-1])  # a copy that the user cannot change
        self.assertIsNone(host.timeouts["pacman -U"])

    def test_another_package_is_refused(self):
        host = Host(self.root)
        host.archive = "omarchy-enterprise-rdp-evil 1-1\n"
        with self.assertRaisesRegex(RuntimeError, "is not the package"):
            incoming_rdp.enable(host, str(self.archive))
        self.assertFalse(any("-U" in call for call in host.calls))

    def test_without_a_file_the_repository_is_used(self):
        with self.assertRaisesRegex(RuntimeError, "choose its package file"):
            incoming_rdp.enable(Host(self.root))
        host = Host(self.root, repository=True)
        incoming_rdp.enable(host)
        self.assertIn("pacman -S --needed --noconfirm omarchy-enterprise-rdp", host.calls)

    def test_turning_it_on_again_starts_the_service_with_the_old_settings(self):
        self.settings()
        host, before = Host(self.root), self.files()
        incoming_rdp.enable(host, str(self.archive))
        self.assertEqual(host.calls[-2:], ["systemctl --global enable oe-rdp-agent.service", "systemctl enable --now oe-rdp"])
        self.assertEqual(self.files(), before)

    def test_turning_it_off_says_what_stops_and_keeps_the_settings(self):
        self.installed()
        (self.root / "run/user/1000").mkdir(parents=True)
        (self.root / "run/user/1000/bus").touch()
        host, before = Host(self.root), self.files()
        text = "\n".join(incoming_rdp.disable(host))
        self.assertIn("connections to this computer no longer work", text)
        self.assertIn("Windows VM and its apps are unchanged", text)
        self.assertFalse(incoming_rdp.installed(host))
        self.assertEqual(self.files(), before)
        # The programs stop before their files go away.
        stop = next(i for i, call in enumerate(host.calls) if "--user stop oe-rdp-agent.service" in call)
        self.assertLess(host.calls.index("systemctl disable --now oe-rdp"), stop)
        self.assertEqual(host.calls[-1], "pacman -R --noconfirm omarchy-enterprise-rdp")
        self.assertIsNone(host.timeouts["pacman -R"])
        self.assertEqual(incoming_rdp.disable(host), ["Incoming Remote Desktop (RDP): already off"])

    def test_it_stays_on_during_a_session(self):
        self.installed()
        host = Host(self.root, sessions="Service=oe-rdp\nState=online\n")
        with self.assertRaisesRegex(RuntimeError, "session is open"):
            incoming_rdp.disable(host)
        self.assertFalse([call for call in host.calls if call.startswith(("systemctl", "pacman"))])
        with self.assertRaisesRegex(RuntimeError, "cannot tell"):
            incoming_rdp.disable(Host(self.root, fail=("list-sessions",)))

    def test_a_failed_removal_turns_the_service_on_again(self):
        self.installed()
        host = Host(self.root, fail=("pacman -R",))
        with self.assertRaisesRegex(RuntimeError, "stays on"):
            incoming_rdp.disable(host)
        after = host.calls[host.calls.index("pacman -R --noconfirm omarchy-enterprise-rdp") + 1:]
        self.assertEqual(after, ["systemctl --global enable oe-rdp-agent.service", "systemctl enable oe-rdp",
                                 "systemctl start oe-rdp"])

    def _workstation(self, host, enabled=True, **options):
        profile = ws.default_profile()
        profile["domain"].update(name="example.com", workgroup="EXAMPLE")
        profile["login_screen"]["enabled"] = False
        profile["rdp"].update(enabled=enabled, allowed_groups=["new@example.com"])
        with patch("oe.workstation_setup.joined", return_value=(True, "example.com")), \
             patch("oe.workstation_setup._administrators"):
            return ws.apply(host, sa._write, sa._restore, sa._ok, profile, **options)

    def test_configure_this_pc_keeps_existing_settings(self):
        self.installed()
        host, before = Host(self.root), self.files()
        self.assertTrue(any("existing settings" in line for line in self._workstation(host)))
        self.assertEqual(self.files(), before)
        self.assertFalse([call for call in host.calls if "restart oe-rdp" in call or "enable" in call])

    def test_configure_this_pc_installs_and_sets_up(self):
        setup = self.root / "usr/bin/oe-rdp-setup"
        setup.parent.mkdir(parents=True)
        setup.touch()
        host = Host(self.root)
        self._workstation(host, rdp_package=str(self.archive))
        self.assertTrue(incoming_rdp.installed(host))
        self.assertTrue(any(call.startswith("oe-rdp-setup --allowed-group new@example.com") for call in host.calls))
        self.assertIn("new@example.com", self.files()["oe-rdp.toml"])

    def test_configure_this_pc_without_the_package_writes_nothing(self):
        lines = self._workstation(Host(self.root))
        self.assertTrue(any(line.startswith("Remote Desktop: FAILED") for line in lines))
        self.assertFalse((self.root / "etc/oe-rdp").exists())

    def test_configure_this_pc_removes_only_when_asked(self):
        self.installed()
        host = Host(self.root)
        self._workstation(host, enabled=False)  # a profile without Remote Desktop removes nothing
        self.assertTrue(incoming_rdp.installed(host))
        self._workstation(host, enabled=False, remove_rdp=True)
        self.assertFalse(incoming_rdp.installed(host))
        with self.assertRaises(ws.Invalid):
            self._workstation(host, remove_rdp=True)

    def test_group_policy_without_the_package_is_not_an_error(self):
        lines = []
        self.assertFalse(group_policy._apply_rdp(Host(self.root), sa._write, sa._restore, sa._ok, {"enabled": True}, lines))
        self.assertIn("not applied", lines[0])
        self.assertFalse((self.root / "etc/oe-rdp").exists())


if __name__ == "__main__":
    unittest.main()
