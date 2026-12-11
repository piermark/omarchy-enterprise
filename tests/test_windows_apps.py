# SPDX-License-Identifier: MIT
"""oe.windows_apps: programs of the Windows VM as Omarchy menu entries (RemoteApp through the launcher)."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from oe import windows_apps as wa

ROOT = Path(__file__).resolve().parents[1]
EXCEL = "C:\\Program Files\\Microsoft Office\\root\\Office16\\EXCEL.EXE"


class WindowsAppsTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / "c"), "XDG_DATA_HOME": str(self.home / "d"),
                                                "XDG_RUNTIME_DIR": str(self.home)})
        self.env.start()
        self.tools = mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True})
        self.tools.start()

    def tearDown(self):
        self.tools.stop()
        self.env.stop()

    def test_add_writes_menu_entry_and_private_config(self):
        app = wa.add_vm("Excel", EXCEL)
        desktop = wa.desktop_path(app["id"]).read_text()
        self.assertIn("Exec=/usr/bin/omarchy-enterprise winapp run excel\n", desktop)
        self.assertIn("StartupWMClass=oe-winapp\n", desktop)
        self.assertEqual(oct(wa.config_path().stat().st_mode & 0o777), "0o600")
        self.assertEqual(wa.add_vm("Excel", EXCEL)["id"], "excel-2")
        wa.remove("excel")
        self.assertFalse(wa.desktop_path("excel").exists())
        self.assertEqual([a["id"] for a in wa.load()], ["excel-2"])

    def test_icon_from_the_vm_becomes_the_menu_icon(self):
        import base64
        png = wa.PNG + b"\x00" * 100
        app = wa.add_vm("Paint", "C:\\Windows\\System32\\mspaint.exe", base64.b64encode(png).decode())
        self.assertEqual(wa.icon_path(app["id"]).read_bytes(), png)
        self.assertIn(f"Icon={wa.icon_path(app['id'])}\n", wa.desktop_path(app["id"]).read_text())
        # Anything that is not a small PNG is dropped: the generic icon stays.
        for bad in ("not base64!", base64.b64encode(b"GIF89a").decode(), wa.PNG + b"\x00" * wa.MAX_ICON):
            other = wa.add_vm("Other", EXCEL, bad)
            self.assertFalse(wa.icon_path(other["id"]).exists())
            self.assertIn("Icon=windows\n", wa.desktop_path(other["id"]).read_text())
        wa.remove(app["id"])
        self.assertFalse(wa.icon_path(app["id"]).exists())

    def test_bad_paths_and_names_are_refused(self):
        for program in ("notepad.exe", "C:\\..\\x.exe", 'C:\\a"b.exe', "C:\\a\nb.exe", "C:\\script.bat"):
            with self.assertRaises(ValueError, msg=program):
                wa.add_vm("X", program)
        with self.assertRaises(ValueError):
            wa.add_vm("two\nlines", EXCEL)
        for name, program in wa.VM_PRESETS:
            self.assertTrue(wa.WINDOWS_PATH.fullmatch(program), name)

    def test_run_uses_the_launcher_with_separate_arguments(self):
        wa.add_vm("Excel", EXCEL)
        calls = []
        wa.run("excel", popen=lambda args, **kw: calls.append(args))
        self.assertEqual(calls, [[wa.VM_LAUNCHER, "--app", EXCEL, "Excel", "excel"]])

    def fake_popen(self, write=None, returncode=None):
        test = self

        class Process:
            pid = 0
            def __init__(self, args, **kw):
                test.assertEqual(args, [wa.VM_LAUNCHER, "--scan"])
                test.assertTrue(kw.get("start_new_session"))
                self.returncode = returncode
                wa.queue_dir().mkdir(parents=True, exist_ok=True)
                if write:
                    write(wa.queue_dir())
            def poll(self):
                return self.returncode
            def wait(self, timeout=None):
                return self.returncode
        return Process

    def test_scan_reads_and_filters_the_list(self):
        def write(folder):
            (folder / "apps.json").write_text("\ufeff" + json.dumps([
                {"name": "Excel", "program": EXCEL, "icon": "eA=="}, {"name": "Bad", "program": "C:\\x.bat"},
                {"name": "Excel copy", "program": EXCEL.lower()}, {"name": "Paint", "program": "C:\\Windows\\System32\\mspaint.exe"}]),
                encoding="utf-8")
        # A stale answer from an earlier scan is removed first.
        wa.queue_dir().mkdir(parents=True)
        (wa.queue_dir() / "apps.json").write_text("[]")
        found = wa.scan(popen=self.fake_popen(write, returncode=0), poll=0)
        self.assertEqual([a["name"] for a in found], ["Excel", "Paint"])
        self.assertEqual([a["icon"] for a in found], [None, None])

    def test_scan_explains_what_went_wrong(self):
        cases = [(lambda f: (f / "apps-error.txt").write_text("x"), None, 5, "could not list"),
                 (None, 131, 5, "did not open the Windows apps connection"),
                 (None, 0, 0, "did not answer in time"),
                 (None, None, 0, "did not answer in time")]
        for write, rc, timeout, text in cases:
            with self.assertRaisesRegex(RuntimeError, text):
                wa.scan(popen=self.fake_popen(write, rc), poll=0, timeout=timeout)


class LauncherTests(unittest.TestCase):
    def test_launcher_refuses_unsafe_app_arguments(self):
        launcher = ROOT / "windows-vm/omarchy-enterprise-windows"
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        for path in ('C:\\x.exe" /p:x', "notepad.exe", "C:\\a\\b.exe\n/drive:x,/"):
            result = subprocess.run(["bash", str(launcher), "--app", path, "X", "x"], capture_output=True, text=True,
                                    env={"PATH": "/usr/bin", "HOME": tempfile.mkdtemp(), "USER": "u"}, timeout=10)
            self.assertEqual(result.returncode, 2, path)
        result = subprocess.run(["bash", str(launcher), "--scan", "/nonexistent"], capture_output=True, text=True,
                                env={"PATH": "/usr/bin", "HOME": tempfile.mkdtemp(), "USER": "u"}, timeout=10)
        self.assertEqual(result.returncode, 2)

    def test_embedded_starter_is_the_reviewed_script(self):
        import base64
        text = (ROOT / "windows-vm/omarchy-enterprise-windows").read_text()
        embedded = text[text.index("\nAGENT_SCRIPT=") + 14:].split("\n", 1)[0]
        source = (ROOT / "windows-vm/winapps-bootstrap.ps1").read_text(encoding="utf-8")
        self.assertEqual(base64.b64decode(embedded).decode("utf-16-le"), source)
        self.assertIn("agent.ps1", source)
        # RemoteApp arguments are limited to 16000 bytes of UTF-16, the conhost/PowerShell prefix included
        prefix = text[text.index("\nHEADLESS_PS='") + 15:].split("'", 1)[0]
        self.assertLess(2 * (len(prefix) + 1 + len(embedded)), 16000)
        self.assertIn("winapps-agent.ps1", (ROOT / "packaging/PKGBUILD").read_text())
        self.assertNotIn("SCAN_SCRIPT", text)
        # A session left from a previous connection is logged off (it showed no window), and retried once
        agent = (ROOT / "windows-vm/winapps-agent.ps1").read_text(encoding="utf-8")
        self.assertIn("Local\\OmarchyEnterpriseWinApps", agent)
        self.assertLess(agent.index("agent.stale"), agent.index("while($true)"))
        self.assertIn("agent.stale", text)
        self.assertIn("OE_WINAPP_RELAUNCHED", text)
        # Window placement: the launcher writes the app windows' rectangles, the starter moves the Windows windows
        self.assertIn("sync_geometry", text)
        self.assertIn("geometry.txt", text)
        self.assertIn("all(.[]; .scale == 1)", text)
        self.assertIn("SetWindowPos", agent)
        self.assertIn("DwmGetWindowAttribute", agent)
        self.assertIn("connection.id", text)
        self.assertIn("restarting the starter", agent)
        self.assertIn('if($z){G}', agent)
        self.assertNotRegex(agent, r'L "placed[^"]*\$k')


class SharedConnectionTests(unittest.TestCase):
    """All apps of a user share one connection: a second --app only queues its program for the in-VM starter."""

    def test_second_app_is_queued_on_the_open_connection(self):
        launcher = ROOT / "windows-vm/omarchy-enterprise-windows"
        with tempfile.TemporaryDirectory() as runtime:
            os.chmod(runtime, 0o700)
            run = Path(runtime, "omarchy-enterprise-winapps")
            (run / "queue").mkdir(parents=True)
            holder = subprocess.Popen(["bash", "-c", 'exec -a "omarchy-enterprise-windows --app" sleep 30'])
            try:
                (run / "connection.pid").write_text(f"{holder.pid}\n")
                (run / "queue" / "agent.alive").write_text("1")  # the starter in the VM answers
                env = {"PATH": "/usr/bin", "HOME": runtime, "USER": "u", "XDG_RUNTIME_DIR": runtime}
                # A connection opened by a search is the shared connection too
                text = launcher.read_text()
                alive = text[text.index("connection_alive() {"):text.index("\n}\n", text.index("connection_alive() {")) + 3]
                for name, expected in (("omarchy-enterprise-windows --scan", 0), ("omarchy-enterprise-windows --app", 0),
                                       ("something-else", 1)):
                    other = subprocess.Popen(["bash", "-c", f'exec -a "{name}" sleep 30'])
                    try:
                        with tempfile.TemporaryDirectory() as state:
                            Path(state, "connection.pid").write_text(f"{other.pid}\n")
                            check = subprocess.run(["bash", "-c", f"WINAPP_RUN={state}\n{alive}connection_alive"], timeout=10)
                            self.assertEqual(check.returncode, expected, name)
                    finally:
                        other.kill()
                        other.wait()
                result = subprocess.run(["bash", str(launcher), "--app", EXCEL, "Excel", "excel"], env=env,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                requests = list((run / "queue").glob("*.req"))
                self.assertEqual([r.read_text() for r in requests], [EXCEL])
                text = launcher.read_text()
                gone = text[text.index("agent_gone() {"):text.index("\n}\n", text.index("agent_gone() {")) + 3]
                for files, expected in (({}, 1), ({"agent.ended": 0}, 0), ({"agent.alive": 0}, 1), ({"agent.alive": 60}, 0)):
                    with tempfile.TemporaryDirectory() as queue:
                        for name, age in files.items():
                            Path(queue, name).write_text("1")
                            os.utime(Path(queue, name), (time.time() - age, time.time() - age))
                        check = subprocess.run(["bash", "-c", f"QUEUE={queue}\n{gone}agent_gone"], timeout=10)
                        self.assertEqual(check.returncode, expected, files)
                # A scan while apps are open is one more request on the same connection
                for request in (run / "queue").glob("*.req"):
                    request.unlink()
                result = subprocess.run(["bash", str(launcher), "--scan"], env=env,
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([r.read_text() for r in (run / "queue").glob("*.req")], ["#scan"])
            finally:
                holder.kill()
                holder.wait()


class RemoteAppSizeTests(unittest.TestCase):
    def test_remoteapp_desktop_spans_the_omarchy_monitors(self):
        text = (ROOT / "windows-vm/omarchy-enterprise-windows").read_text()
        snippet = text[text.index("  APP_SIZE=$("):text.index("  fi\n", text.index("  APP_SIZE=$(")) + 5]
        cases = [('[{"name":"DP-2","x":0,"y":0,"width":2561,"height":1440},'
                  '{"name":"hypr-rdp-1","x":-9999,"y":0,"width":1920,"height":1080},'
                  '{"name":"HDMI-A-1","x":2561,"y":0,"width":1920,"height":1200}]', "/size:4480x1440"),
                 ('[]', ""), ('[{"name":"DP-1","x":0,"y":0,"width":20000,"height":300}]', "")]
        for monitors, expected in cases:
            with tempfile.TemporaryDirectory() as directory:
                fake = Path(directory, "hyprctl")
                fake.write_text("#!/bin/sh\ncat <<'J'\n" + monitors + "\nJ\n")
                fake.chmod(0o755)
                out = subprocess.run(["bash", "-c", "RDP_ARGS=()\n" + snippet + 'printf "%s" "${RDP_ARGS[@]}"'],
                                     capture_output=True, text=True, env={"PATH": directory + ":/usr/bin"}, timeout=10)
                self.assertEqual(out.stdout, expected, monitors)


if __name__ == "__main__":
    unittest.main()
