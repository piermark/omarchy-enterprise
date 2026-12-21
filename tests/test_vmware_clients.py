# SPDX-License-Identifier: MIT
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from oe import services_apply, vmware_clients as vc


class FakeHost(services_apply.Host):
    def run(self, *args, input_text=None, timeout=60):
        return SimpleNamespace(returncode=1, stdout="", stderr="not installed")


class VMwareTests(unittest.TestCase):
    def setUp(self):
        self.host = FakeHost(tempfile.mkdtemp())

    def test_servers_are_plain_https_addresses(self):
        self.assertEqual(vc.server("Office=horizon.example.com", "horizon"),
                         {"name": "Office", "url": "https://horizon.example.com"})
        self.assertEqual(vc.server("https://VCenter.example.com/", "vsphere"),
                         {"name": "vcenter", "url": "https://vcenter.example.com/ui"})
        self.assertEqual(vc.server("vc=vcenter.example.com:8443/ui", "vsphere")["url"], "https://vcenter.example.com:8443/ui")
        for bad in ("http://horizon.example.com", "horizon.example.com;rm -rf", "h.example.com/%41", "a b",
                    "h.example.com:99999", "x=$(id).example.com"):
            with self.assertRaises(ValueError, msg=bad):
                vc.server(bad, "horizon")
        with self.assertRaises(ValueError):
            vc.check([f"h{n}.example.com" for n in range(vc.MAX_SERVERS + 1)], [])

    def test_menu_entries_follow_the_configuration(self):
        lines = vc.apply(self.host, services_apply._write, services_apply._restore,
                         ["Office=horizon.example.com"], ["vcenter.example.com"])
        entries = self.host.path(vc.ENTRIES)
        horizon = (entries / "omarchy-enterprise-vmware-horizon-office.desktop").read_text()
        self.assertIn("Exec=/usr/bin/horizon-client --serverURL=horizon.example.com", horizon)
        self.assertIn("TryExec=/usr/bin/horizon-client", horizon)
        vsphere = (entries / "omarchy-enterprise-vmware-vsphere-vcenter.desktop").read_text()
        self.assertIn("Exec=omarchy-launch-webapp https://vcenter.example.com/ui", vsphere)
        self.assertEqual(json.loads(self.host.path(vc.CONFIG).read_text())["horizon"][0]["name"], "Office")
        self.assertTrue(any(line.startswith("wrote") for line in lines))
        mine = entries / "someone-else.desktop"
        mine.write_text("[Desktop Entry]\n")
        lines = vc.apply(self.host, services_apply._write, services_apply._restore, [], ["vcenter.example.com"])
        self.assertFalse((entries / "omarchy-enterprise-vmware-horizon-office.desktop").exists())
        self.assertTrue((entries / "omarchy-enterprise-vmware-vsphere-vcenter.desktop").exists())
        self.assertTrue(mine.exists())
        self.assertEqual(sorted(p.name for p in entries.iterdir()),
                         ["omarchy-enterprise-vmware-vsphere-vcenter.desktop", "someone-else.desktop"])
        status = vc.status(self.host)
        self.assertEqual((status["horizon"], status["horizon_installed"], status["vmrc_installed"]), ([], False, False))

    def test_vmrc_needs_the_licence_and_the_right_file(self):
        directory = Path(tempfile.mkdtemp())
        bundle = directory / "VMware-Remote-Console-13.1.1-25665422.x86_64.bundle"
        bundle.write_text("#!/bin/sh\nexit 0\n")
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            out = "abc123  x\n" if args[0] == "sha256sum" else "Installation was successful.\n"
            return SimpleNamespace(returncode=0, stdout=out, stderr="")
        with self.assertRaisesRegex(ValueError, "licence"):
            vc.install_vmrc(self.host, str(bundle), False, run=run)
        other = directory / "setup.sh"
        other.write_text("x")
        with self.assertRaisesRegex(ValueError, "expected"):
            vc.install_vmrc(self.host, str(other), True, run=run)
        link = directory / "VMware-Remote-Console-1.0-1.x86_64.bundle"
        os.symlink(other, link)
        with self.assertRaisesRegex(ValueError, "cannot open"):
            vc.install_vmrc(self.host, str(link), True, run=run)
        self.assertEqual(calls, [])
        lines = vc.install_vmrc(self.host, str(bundle), True, run=run)
        installer = calls[-1]
        self.assertEqual(installer[0], "/bin/sh")
        self.assertNotEqual(installer[1], str(bundle))  # a private copy runs, not the user's file
        self.assertEqual(installer[2:], ["--console", "--required", "--eulas-agreed"])
        self.assertIn("sha256 abc123", lines[0])
        self.assertIn("/usr/bin/vmrc is missing", lines[-1])
        # Broadcom's own naming (dot before the build) is accepted; a file others can change is not
        dotted = directory / "VMware-Remote-Console-13.1.0.25236164.x86_64.bundle"
        dotted.write_text("#!/bin/sh\nexit 0\n")
        os.chmod(dotted, 0o600)
        vc.install_vmrc(self.host, str(dotted), True, run=run)
        os.chmod(dotted, 0o666)
        with self.assertRaisesRegex(ValueError, "other users"):
            vc.install_vmrc(self.host, str(dotted), True, run=run)
        for bad in ("VMware-Remote-Console-13.1.0.25236164.x86_64.bundle.sh", "VMware-Remote-Console-.x86_64.bundle"):
            self.assertIsNone(vc.BUNDLE.fullmatch(bad))

    def test_horizon_installs_in_a_terminal_as_the_user(self):
        started = []
        if not vc.shutil.which("omarchy-pkg-aur-add"):
            self.skipTest("omarchy-pkg-aur-add not on this PC")
        vc.install_horizon(popen=lambda args, **kw: started.append(args))
        self.assertEqual(started, [["omarchy-launch-floating-terminal-with-presentation",
                                    "omarchy-pkg-aur-add omnissa-horizon-client"]])


    def test_colliding_server_slugs_get_distinct_desktop_files(self):
        cfg = vc.check(["Office 1=https://a.example.com", "Office-1=https://b.example.com"], [])
        out = vc.entries(cfg)
        self.assertEqual(len(out), 2)
        self.assertEqual(sorted(out.keys()), [
            "omarchy-enterprise-vmware-horizon-office-1-2.desktop",
            "omarchy-enterprise-vmware-horizon-office-1.desktop",
        ])

if __name__ == "__main__":
    unittest.main()


class VMRCInstallTests(unittest.TestCase):
    def test_creates_init_dir_and_reports_installer_lines(self):
        host = FakeHost(tempfile.mkdtemp())
        folder = Path(tempfile.mkdtemp())
        bundle = folder / "VMware-Remote-Console-13.0.1.0.24954779.x86_64.bundle"
        bundle.write_bytes(b"#!/bin/sh\n"); bundle.chmod(0o600)
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[0] == "sha256sum":
                return SimpleNamespace(returncode=0, stdout="abc  x\n", stderr="")
            return SimpleNamespace(returncode=1, stderr="",
                                   stdout="Extracting VMware Installer...done.\n\x1b[1G[####] 100%\x1b[1GInstallation was unsuccessful.\n")

        with self.assertRaises(RuntimeError) as error:
            vc.install_vmrc(host, str(bundle), True, run=run)
        self.assertTrue(host.path(vc.INITDIR).is_dir())
        self.assertIn("Installation was unsuccessful.", str(error.exception))
        self.assertNotIn("\x1b", str(error.exception))

