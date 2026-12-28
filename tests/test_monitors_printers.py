# SPDX-License-Identifier: MIT
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from oe import monitor_standby as ms
from oe import printer_pjl as pp


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class MonitorTests(unittest.TestCase):
    def sysfs(self, root, entries):
        for name, status in entries.items():
            (root / name).mkdir(parents=True)
            (root / name / "status").write_text(status + "\n")

    def test_connectors_from_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.sysfs(root, {"card1-DP-2": "connected", "card1-HDMI-A-3": "connected", "card1-HDMI-A-1": "disconnected"})
            (root / "renderD128").mkdir()
            (root / "version").write_text("x")
            names = {c["name"]: c["status"] for c in ms.connectors(root)}
            self.assertEqual(names, {"DP-2": "connected", "HDMI-A-3": "connected", "HDMI-A-1": "disconnected"})

    def test_parse_held(self):
        self.assertEqual(ms.parse_held("quiet video=HDMI-A-3:e video=DP-1:1920x1080 video=eDP-1:e splash"),
                         ["HDMI-A-3", "eDP-1"])
        self.assertEqual(ms.parse_held("video=HDMI-A-3:d"), [])

    def test_flap_is_removed_then_added_back_quickly(self):
        events = [(4.9, "monitorremoved", "HDMI-A-3"), (5.3, "monitoradded", "HDMI-A-3"),
                  (8.0, "monitorremoved", "DP-2"), (19.0, "monitoradded", "DP-2")]
        self.assertEqual(ms.flapping_from_events(events), ["HDMI-A-3"])

    def test_parse_hyprland_events(self):
        self.assertEqual(ms.parse_event("monitorremovedv2>>1,HDMI-A-3,Example Monitor, Inc."),
                         ("monitorremoved", "HDMI-A-3"))
        self.assertEqual(ms.parse_event("monitoradded>>DP-2"), ("monitoradded", "DP-2"))
        self.assertIsNone(ms.parse_event("workspace>>2"))

    def test_hold_merges_validates_and_rebuilds(self):
        calls = []

        def run(args, timeout=0):
            calls.append(args)
            if args[:2] == ["omarchy-boot-cmdline", "get"]:
                return done("video=DP-1:e\n")
            return done()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.sysfs(root, {"card1-DP-1": "connected", "card1-HDMI-A-3": "connected"})
            with mock.patch.object(ms, "boot_tools", return_value=True), \
                    mock.patch.object(ms.shutil, "which", return_value="/usr/bin/x"):
                with self.assertRaises(ms.Invalid):
                    ms.hold(["HDMI-A-9"], run=run, sys_root=root)
                lines = ms.hold(["HDMI-A-3"], run=run, sys_root=root)
        self.assertIn(["omarchy-boot-cmdline", "set", ms.GROUP, "video=DP-1:e", "video=HDMI-A-3:e"], calls)
        self.assertIn(["omarchy-boot-rebuild"], calls)
        self.assertIn("restart", " ".join(lines))

    def test_release_all_unsets_the_group(self):
        calls = []

        def run(args, timeout=0):
            calls.append(args)
            if args[:2] == ["omarchy-boot-cmdline", "get"]:
                return done("video=HDMI-A-3:e\n")
            return done()
        with mock.patch.object(ms, "boot_tools", return_value=True), \
                mock.patch.object(ms.shutil, "which", return_value="/usr/bin/x"):
            ms.release([], everything=True, run=run)
        self.assertIn(["omarchy-boot-cmdline", "unset", ms.GROUP], calls)

    def test_rebuild_failure_is_reported(self):
        def run(args, timeout=0):
            if args[:2] == ["omarchy-boot-cmdline", "get"]:
                return done("")
            if args == ["omarchy-boot-rebuild"]:
                return done(returncode=1, stderr="limine failed")
            return done()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.sysfs(root, {"card1-HDMI-A-3": "connected"})
            with mock.patch.object(ms, "boot_tools", return_value=True), \
                    mock.patch.object(ms.shutil, "which", return_value="/usr/bin/x"):
                with self.assertRaisesRegex(RuntimeError, "limine failed"):
                    ms.hold(["HDMI-A-3"], run=run, sys_root=root)


GENERIC_PPD = """*PPD-Adobe: "4.3"
*Manufacturer: "Generic"
*ModelName: "Generic PostScript Printer"
*NickName: "Generic PostScript Printer"
*PSVersion: "(2016.0) 0"
*LanguageLevel: "2"
"""


class PrinterTests(unittest.TestCase):
    def test_queues_from_lpstat(self):
        run = lambda args, timeout=0: done("device for office: socket://printer.example.lan:9100\n"
                                          "device for pdf: cups-pdf:/\n")
        self.assertEqual(pp.queues(run), {"office": "socket://printer.example.lan:9100", "pdf": "cups-pdf:/"})

    def test_assess(self):
        self.assertEqual(pp.assess("office", "socket://printer.example.lan:9100", GENERIC_PPD)["advice"], "suggested")
        with_pjl = pp.add_jcl(GENERIC_PPD)
        self.assertEqual(pp.assess("office", "socket://printer.example.lan:9100", with_pjl)["advice"], "pjl")
        self.assertEqual(pp.assess("pdf", "cups-pdf:/", GENERIC_PPD)["advice"], "not-needed")
        pcl = '*PPD-Adobe: "4.3"\n*NickName: "Generic PCL Laser"\n*cupsFilter: "application/vnd.cups-raster 0 rastertopclx"\n'
        self.assertEqual(pp.assess("pcl", "socket://printer.example.lan:9100", pcl)["advice"], "not-needed")
        self.assertEqual(pp.assess("x", "socket://printer.example.lan:9100", None)["advice"], "unknown")

    def test_add_jcl_after_nickname_once(self):
        changed = pp.add_jcl(GENERIC_PPD)
        lines = changed.splitlines()
        index = lines.index('*NickName: "Generic PostScript Printer"')
        self.assertEqual(lines[index + 1:index + 4], list(pp.JCL_LINES))
        with self.assertRaises(pp.Invalid):
            pp.add_jcl(changed)
        with self.assertRaises(pp.Invalid):
            pp.add_jcl('*PPD-Adobe: "4.3"\n*NickName: "Raster"\n')

    def test_add_and_remove_keep_a_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            ppd_dir, backup_dir = Path(tmp, "ppd"), Path(tmp, "backup")
            ppd_dir.mkdir()
            (ppd_dir / "office.ppd").write_text(GENERIC_PPD)
            sent = []

            def run(args, timeout=0):
                if args[0] == "lpstat":
                    return done("device for office: socket://printer.example.lan:9100\n")
                sent.append((args, Path(args[-1]).read_text()))
                return done()
            pp.pjl_add("office", run=run, ppd_dir=ppd_dir, backup_dir=backup_dir)
            self.assertEqual(sent[0][0][:4], ["lpadmin", "-p", "office", "-P"])
            self.assertIn("ENTER LANGUAGE = POSTSCRIPT", sent[0][1])
            self.assertEqual((backup_dir / "office.ppd").read_text(), GENERIC_PPD)
            self.assertEqual([p.name for p in backup_dir.iterdir()], ["office.ppd"])  # temporary file removed
            pp.pjl_remove("office", run=run, backup_dir=backup_dir)
            self.assertEqual(sent[1][1], GENERIC_PPD)
            self.assertFalse((backup_dir / "office.ppd").exists())
            with self.assertRaises(pp.Invalid):
                pp.pjl_add("other", run=run, ppd_dir=ppd_dir, backup_dir=backup_dir)

    def test_remove_pjl_added_by_hand(self):
        with tempfile.TemporaryDirectory() as tmp:
            ppd_dir, backup_dir = Path(tmp, "ppd"), Path(tmp, "backup")
            ppd_dir.mkdir()
            (ppd_dir / "office.ppd").write_text(pp.add_jcl(GENERIC_PPD))
            sent = []

            def run(args, timeout=0):
                if args[0] == "lpstat":
                    return done("device for office: socket://printer.example.lan:9100\n")
                sent.append(Path(args[-1]).read_text())
                return done()
            pp.pjl_remove("office", run=run, ppd_dir=ppd_dir, backup_dir=backup_dir)
            self.assertEqual(sent, [GENERIC_PPD])
            self.assertEqual(list(backup_dir.iterdir()), [])
            (ppd_dir / "office.ppd").write_text(GENERIC_PPD)
            with self.assertRaises(pp.Invalid):
                pp.pjl_remove("office", run=run, ppd_dir=ppd_dir, backup_dir=backup_dir)

    def test_read_ppd_through_cups(self):
        opened = []

        def opener(url, timeout=0):
            opened.append(url)
            return io.BytesIO(GENERIC_PPD.encode())
        self.assertEqual(pp.read_ppd("office", opener), GENERIC_PPD)
        self.assertEqual(opened, ["http://localhost:631/printers/office.ppd"])
        self.assertIsNone(pp.read_ppd("../etc", opener))


if __name__ == "__main__":
    unittest.main()
