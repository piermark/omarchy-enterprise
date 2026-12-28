# SPDX-License-Identifier: MIT
"""oe.windows_apps: programs of the Windows VM as Omarchy menu entries (RemoteApp through the launcher)."""
import json
import shlex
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
        self.assertIn("Exec=/usr/bin/omarchy-enterprise winapp run excel %f\n", desktop)
        self.assertIn("StartupWMClass=oe-winapp-excel\n", desktop)
        self.assertIn("MimeType=application/vnd.ms-excel;", desktop)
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
        self.assertIn("x_monitors", text)  # X11 coordinates, each monitor at its own scale (RemoteAppMonitorTests)
        self.assertIn("SetWindowPos", agent)
        self.assertIn("DwmGetWindowAttribute", agent)
        # Edge: long titles arrive cut in Omarchy, the Windows title that starts with them is the same window;
        # windows on hidden workspaces are not moved in Windows
        self.assertIn("StartsWith($k,[StringComparison]::Ordinal)", agent)
        self.assertIn("activeWorkspace.id, .specialWorkspace.id", text)
        self.assertIn("special:oe-winapp-hidden", text)
        self.assertIn("connection.id", text)
        self.assertIn("restarting the starter", agent)
        self.assertIn('if($z){G;O\n', agent)  # then popups outside the monitors (test_winapps_agent_syntax)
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
                fake = Path(runtime, "bin")
                fake.mkdir()
                (fake / "xfreerdp3").write_text("#!/bin/sh\nexit 0\n")
                (fake / "xfreerdp3").chmod(0o755)
                # Never the real units: with the VM of this PC suspended, the launcher would try to resume it
                (fake / "systemctl").write_text(
                    '#!/bin/sh\n[ "$*" = "is-active --quiet omarchy-enterprise-windows-start.service" ]\n')
                (fake / "systemctl").chmod(0o755)
                env = {"PATH": f"{fake}:/usr/bin", "HOME": runtime, "USER": "u", "XDG_RUNTIME_DIR": runtime, "DISPLAY": ":99"}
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
                 ('[]', ""), ('[{"name":"DP-1","x":0,"y":0,"width":20000,"height":300}]', ""),
                 # Remote Desktop session with two client monitors: only hypr-rdp outputs, they are the desktop
                 ('[{"name":"hypr-rdp","x":-8079,"y":0,"width":1920,"height":1080},'
                  '{"name":"hypr-rdp-2","x":-9999,"y":0,"width":1920,"height":1080}]', "/size:3840x1080")]
        for monitors, expected in cases:
            with tempfile.TemporaryDirectory() as directory:
                fake = Path(directory, "hyprctl")
                fake.write_text("#!/bin/sh\ncat <<'J'\n" + monitors + "\nJ\n")
                fake.chmod(0o755)
                out = subprocess.run(["bash", "-c", "RDP_ARGS=()\n" + snippet + 'printf "%s" "${RDP_ARGS[@]}"'],
                                     capture_output=True, text=True, env={"PATH": directory + ":/usr/bin"}, timeout=10)
                self.assertEqual(out.stdout, expected, monitors)


class FileOpeningTests(unittest.TestCase):
    """Omarchy files open in the right Windows app: VM apps through the home shared as \\\\tsclient\\home."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / "c"), "XDG_DATA_HOME": str(self.home / "d"),
                                                "HOME": str(self.home)})
        self.env.start()
        self.tools = mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True})
        self.tools.start()

    def tearDown(self):
        self.tools.stop()
        self.env.stop()

    def test_vm_app_gets_the_file_and_files_outside_home_are_refused(self):
        wa.add_vm("Excel", EXCEL)
        (self.home / "Docs").mkdir()
        book = self.home / "Docs" / "a b.xlsx"
        book.write_text("x")
        calls = []
        wa.run("excel", str(book), popen=lambda args, **kw: calls.append(args))
        self.assertEqual(calls, [[wa.VM_LAUNCHER, "--app", EXCEL, "Excel", "excel", str(book.resolve())]])
        outside = Path(tempfile.mkdtemp()) / "x.xlsx"
        outside.write_text("x")
        with self.assertRaisesRegex(ValueError, "home folder"):
            wa.run("excel", str(outside), popen=lambda args, **kw: None)
        with self.assertRaisesRegex(ValueError, "not a file"):
            wa.run("excel", str(self.home / "missing.xlsx"), popen=lambda args, **kw: None)

    def test_wine_paths_use_drive_z(self):
        from oe import wine_apps
        self.assertEqual(wine_apps.windows_file(Path("/home/u/a b.txt")), "Z:\\home\\u\\a b.txt")

    def test_launcher_translates_the_path_into_the_shared_home(self):
        text = (ROOT / "windows-vm/omarchy-enterprise-windows").read_text()
        start = text.index("    if [[ -n $APP_FILE ]]; then")
        block = text[start:text.index("    unset OE_WINAPP_RAW ;;", start)]
        with tempfile.TemporaryDirectory() as home:
            Path(home, "Documenti").mkdir()
            Path(home, "Documenti", "a b.docx").write_text("x")
            other = tempfile.NamedTemporaryFile(delete=False)
            cases = ((Path(home, "Documenti", "a b.docx"), 0, "C:\\x.exe\t\\\\tsclient\\home\\Documenti\\a b.docx"),
                     (Path(other.name), 2, None), (Path(home, "nope.docx"), 2, None))
            for file, code, expected in cases:
                script = (f"note() {{ :; }}\nAPP_PATH='C:\\x.exe'; HOME='{home}'; APP_FILE='{file}'\n"
                          + block + '\nprintf %s "$APP_PATH"')
                out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
                self.assertEqual(out.returncode, code, file)
                if expected:
                    self.assertEqual(out.stdout, expected)

    def test_starter_accepts_only_files_of_the_shared_home(self):
        agent = (ROOT / "windows-vm/winapps-agent.ps1").read_text(encoding="utf-8")
        self.assertIn("^\\\\\\\\tsclient\\\\home\\\\", agent)
        self.assertIn("refused file", agent)
        self.assertNotIn('L "run $p with a file $a', agent)   # the file name is never logged


class WindowClassTests(unittest.TestCase):
    def test_each_app_window_gets_the_class_of_its_app(self):
        from oe import winapp_watch as w
        owners = {"Doc1 - Word": "C:\\Office\\WINWORD.EXE", "Untitled - Notepad": "C:\\Windows\\notepad.exe"}
        programs = {"c:\\office\\winword.exe": "word"}
        self.assertEqual(w.class_for("Doc1 - Word", owners, programs), "oe-winapp-word")
        self.assertEqual(w.class_for("Untitled - Notepad", owners, programs), "oe-winapp-notepad")
        self.assertIsNone(w.class_for("Other", owners, programs))
        long = "Page " * 60 + "- Profile 1 - Microsoft Edge"
        owners_long = {long: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"}
        self.assertEqual(w.class_for(long[:252], owners_long, {}), "oe-winapp-msedge", "cut long title")
        self.assertIsNone(w.class_for("Page", owners_long, {}), "short titles must match exactly")
        self.assertIsNone(w.class_for(long[:252], owners_long | {long + "x": "C:\\a.exe"}, {}), "ambiguous cut title")

    def test_rail_windows_are_renamed_once_shown(self):
        from oe import winapp_watch as w

        class FakeX:
            def __init__(self):
                self.cls = {1: "RAIL:0003A1B2", 2: "RAIL:0003A1C4", 3: "oe-winapp", 4: "foot", 5: "RAIL:00050A10"}
                self.titles = {1: "Untitled - Notepad", 2: "", 3: "Untitled - Notepad", 4: "Untitled - Notepad", 5: "x"}
                self.shown = {1, 2, 3, 4}
            def windows(self): return list(self.cls)
            def window_class(self, win): return self.cls[win]
            def title(self, win): return self.titles[win]
            def viewable(self, win): return win in self.shown
            def set_class(self, win, name): self.cls[win] = name

        x = FakeX()
        w.classify(x, {"Untitled - Notepad": "C:\\Windows\\notepad.exe"}, {})
        self.assertEqual(x.cls, {1: "oe-winapp-notepad", 2: "oe-winapp", 3: "oe-winapp-notepad", 4: "foot",
                                 5: "RAIL:00050A10"})
        x = FakeX()
        w.classify(x, {}, {})
        self.assertEqual((x.cls[1], x.cls[3]), ("oe-winapp", "oe-winapp"), "no owners yet: app class later")

    def test_owners_file_and_found_list_cache(self):
        from oe import winapp_watch as w
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "owners.txt").write_text("A\tC:\\a.exe\nbroken line\n\tC:\\b.exe\n", encoding="utf-8")
            self.assertEqual(w.read_owners(Path(folder, "owners.txt")), {"A": "C:\\a.exe"})
            cache = Path(folder, "found.json")
            w.save_found([{"name": "Paint", "program": "C:\\Windows\\System32\\mspaint.exe", "icon": None}], path=cache, now=5)
            self.assertEqual(oct(cache.stat().st_mode & 0o777), "0o600")
            updated, found = w.load_found(cache)
            self.assertEqual((updated, [a["name"] for a in found]), (5, ["Paint"]))
            self.assertEqual(w.load_found(Path(folder, "missing.json")), (None, []))


class VmSuspensionTests(unittest.TestCase):
    VM = ROOT / "windows-vm"

    def test_pause_unit_and_polkit(self):
        unit = (self.VM / "omarchy-enterprise-windows-pause.service").read_text()
        self.assertIn("ExecStart=/usr/bin/docker pause ${CONTAINER}", unit)
        self.assertIn("ExecStop=/usr/bin/docker unpause ${CONTAINER}", unit)
        self.assertIn("Requisite=omarchy-enterprise-windows-start.service", unit)
        start = (self.VM / "omarchy-enterprise-windows-start.service").read_text()
        self.assertLess(start.index("ExecStop=-/usr/bin/docker unpause"), start.index("ExecStop=/usr/bin/docker stop"))
        rule = (self.VM / "50-omarchy-enterprise-windows.rules").read_text()
        self.assertIn('unit == "omarchy-enterprise-windows-pause.service" && (verb == "start" || verb == "stop")', rule)
        pkgbuild = (ROOT / "packaging/PKGBUILD").read_text()
        for name in ("omarchy-enterprise-windows-pause.service", "omarchy-enterprise-windows-idle.timer",
                     "timers.target.wants", "omarchy-enterprise-windows-prestart.desktop"):
            self.assertIn(name, pkgbuild)

    def _idle(self, *, connections=0, endpoints=None, active=True, paused=False, since=None, minutes=15,
              uptime_min=60, conf_extra="", ss_fails=False, stamp=True):
        """The idle check (oe/vm_idle.py, run by the timer) with fake systemctl and ss: (result, calls, timer kept)."""
        from oe import vm_idle
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "idle.json"
            if since is not None:
                state.write_text(json.dumps({"idle_since": int(time.time()) - since * 60}))
            calls = []
            clock = 1_000_000.0
            started = clock - uptime_min * 60

            def run(argv, **kw):
                if argv[0] == "systemctl" and argv[1] == "is-active":
                    unit = argv[-1]
                    up = active if unit == vm_idle.START_UNIT else paused if unit == vm_idle.PAUSE_UNIT else True
                    return subprocess.CompletedProcess(argv, 0 if up else 3, "", "")
                if argv[0] == "systemctl" and argv[1] == "is-failed":
                    return subprocess.CompletedProcess(argv, 1, "", "")
                if argv[0] == "systemctl" and argv[1] == "show":
                    value = str(int(started * 1_000_000)) if stamp else ""
                    return subprocess.CompletedProcess(argv, 0, value + "\n", "")
                if argv[0] == "systemctl":
                    calls.append(" ".join(argv[1:]))
                    return subprocess.CompletedProcess(argv, 0, "", "")
                if argv[0].endswith("ss"):
                    if ss_fails:
                        return subprocess.CompletedProcess(argv, 1, "", "")
                    filt = argv[-1]
                    lines = []
                    for ep in (endpoints if endpoints is not None else ["127.0.0.1:3389"] * connections):
                        host, port = ep.rsplit(":", 1)
                        if f"dst {host} and dport = :{port}" in filt:
                            lines.append(f"0 0 127.0.0.1:50000 {ep}")
                    return subprocess.CompletedProcess(argv, 0, "\n".join(lines), "")
                return subprocess.CompletedProcess(argv, 1, "", "")

            conf = {"SUSPEND_AFTER_MINUTES": str(minutes)}
            for line in conf_extra.splitlines():
                key, _, value = line.partition("=")
                conf[key] = value
            with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/" + name), \
                    mock.patch.object(vm_idle.time, "monotonic", return_value=clock):
                result = vm_idle.check(conf=conf, system=vm_idle.System(run=run), state_path=state,
                                       log=lambda text: None, notify=lambda kind: None)
            kept = "idle_since" in vm_idle.load_state(state)
            return result, "".join(c + "\n" for c in calls if "pause" in c or "stop" in c), kept

    def test_idle_script_is_valid_bash(self):
        subprocess.run(["bash", "-n", str(self.VM / "omarchy-enterprise-windows-idle")], check=True)

    def test_idle_fails_closed_when_ss_fails_or_timestamp_missing(self):
        result, calls, kept = self._idle(ss_fails=True, since=30)
        self.assertEqual((result, calls, kept), ("unknown", "", True))
        result, calls, _kept = self._idle(since=30, stamp=False)
        self.assertEqual((result, calls), ("grace", ""))

    def test_idle_counts_novnc_web_port_and_ignores_outgoing_rdp_to_other_hosts(self):
        # Case A: a browser on the noVNC viewer (127.0.0.1:8006, default WEB_PORT) keeps the VM running
        result, calls, kept = self._idle(endpoints=["127.0.0.1:8006"], since=30)
        self.assertEqual((result, calls, kept), ("in-use", "", False))
        # Case B: WEB_PORT=0 ignores it
        result, calls, _ = self._idle(endpoints=["127.0.0.1:8006"], since=30, conf_extra="WEB_PORT=0")
        self.assertEqual(calls, "start omarchy-enterprise-windows-pause.service\n")
        # Case C: Remote Desktop to OTHER hosts does not count
        result, calls, _ = self._idle(endpoints=["192.0.2.40:3389", "198.51.100.50:3389"], since=30,
                                      conf_extra="HOST=127.0.0.1\nPORT=3389")
        self.assertEqual(calls, "start omarchy-enterprise-windows-pause.service\n")

    def test_idle_vm_is_suspended_after_the_set_minutes_only(self):
        pause = "start omarchy-enterprise-windows-pause.service\n"
        self.assertEqual(self._idle(since=16), ("paused", pause, True))
        self.assertEqual(self._idle(since=10), ("idle", "", True))
        self.assertEqual(self._idle(), ("idle", "", True))                    # first idle minute: noted
        self.assertEqual(self._idle(connections=2, since=30), ("in-use", "", False))  # in use: never
        self.assertEqual(self._idle(since=30, minutes=0), ("in-use", "", False))       # off
        self.assertEqual(self._idle(since=30, paused=True)[:2], ("still-paused", ""))
        self.assertEqual(self._idle(since=30, active=False), ("stopped", "", False))
        self.assertEqual(self._idle(since=30, uptime_min=3), ("grace", "", True))       # just started

    def test_prestart_only_for_users_with_vm_apps(self):
        launcher = self.VM / "omarchy-enterprise-windows"
        for apps, prestart, expected in (([{"kind": "vm"}], "apps", True), ([{"kind": "wine"}], "apps", False),
                                         ([], "all", True), ([{"kind": "vm"}], "no", False)):
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                (tmp / "bin").mkdir()
                (tmp / "bin" / "systemctl").write_text(f"#!/bin/bash\n[ \"$1\" = is-active ] && exit 3\necho \"$*\" >> {tmp}/calls\n")
                (tmp / "bin" / "systemctl").chmod(0o755)
                (tmp / "c" / "omarchy-enterprise").mkdir(parents=True)
                (tmp / "c" / "omarchy-enterprise" / "windows-apps.json").write_text(json.dumps({"apps": apps}))
                text = launcher.read_text().replace("SYS_CONF=/etc/omarchy-enterprise/windows-vm.conf", f"SYS_CONF={tmp}/conf")
                (tmp / "conf").write_text(f"PRESTART={prestart}\n")
                out = subprocess.run(["bash", "-c", text, "x", "--prestart"], capture_output=True, text=True, timeout=10,
                                     env={"PATH": f"{tmp}/bin:/usr/bin", "HOME": str(tmp), "USER": "u", "XDG_CONFIG_HOME": str(tmp / "c")})
                self.assertEqual(out.returncode, 0)
                started = (tmp / "calls").exists() and "start --no-block --no-ask-password omarchy-enterprise-windows-start.service" in (tmp / "calls").read_text()
                self.assertEqual(started, expected, (apps, prestart))


class DoctorTests(unittest.TestCase):
    def test_doctor_reports_remoteapp_off_desktop_open_and_paused_vm(self):
        from oe import winapp_doctor as d
        with tempfile.TemporaryDirectory() as runtime:
            run_dir = Path(runtime, "omarchy-enterprise-winapps")
            (run_dir / "queue").mkdir(parents=True)
            (run_dir / "connection.log").write_text("[ERROR][com.freerdp.client] RAIL exec error: execResult=RAIL_EXEC_E_NOT_IN_ALLOWLIST\n")
            (run_dir / "desktop.pid").write_text(str(os.getpid()))

            def run(args, **kw):
                if args[0] == "systemctl":
                    state = {"omarchy-enterprise-windows-start.service": "active",
                             "omarchy-enterprise-windows-pause.service": "active",
                             "omarchy-enterprise-windows-idle.timer": "active"}[args[2]]
                    return subprocess.CompletedProcess(args, 0, stdout=state + "\n")
                return subprocess.CompletedProcess(args, 1, stdout="")
            with mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True}), \
                    mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(runtime, "c")), "XDG_CACHE_HOME": str(Path(runtime, "k"))}):
                checks = d.diagnose(run=run, env={"XDG_RUNTIME_DIR": runtime, "USER": "user1@example.com", "HOME": runtime,
                                                  "DISPLAY": ":0"},
                                    conf=dict(d.DEFAULTS), port_open=lambda *a: False, which=lambda name: "/usr/bin/" + name)
            text = d.report(checks)
            self.assertIn("OK    VM: suspended", text)
            self.assertIn("FAIL  desktop:", text)
            self.assertIn("RemoteApp is not allowed in the VM", text)
            self.assertIn("account: user1@example.com", text)
            self.assertNotIn("password in the keyring", text)

    def test_stopped_vm_with_busy_port_and_failed_logon(self):
        from oe import winapp_doctor as d
        with tempfile.TemporaryDirectory() as runtime:
            run_dir = Path(runtime, "omarchy-enterprise-winapps")
            run_dir.mkdir()
            (run_dir / "connection.log").write_text("ERRCONNECT_LOGON_FAILURE\n")
            run = lambda args, **kw: subprocess.CompletedProcess(args, 3, stdout="inactive\n")
            with mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True}), \
                    mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(runtime, "k"))}):
                text = d.report(d.diagnose(run=run, env={"XDG_RUNTIME_DIR": runtime, "USER": "u", "HOME": runtime},
                                           conf=dict(d.DEFAULTS), port_open=lambda *a: True, which=lambda name: None))
            self.assertIn("INFO  VM: stopped", text)
            self.assertIn("FAIL  port:", text)
            self.assertIn("FAIL  client: FreeRDP is not installed", text)
            self.assertIn("refused the account or password", text)

    def test_doctor_checks_invalid_suspend_missing_ss_and_idle_elapsed(self):
        from oe import winapp_doctor as d
        with tempfile.TemporaryDirectory() as runtime:
            idle_file = Path(runtime, "windows-vm-idle-since")
            idle_file.write_text(str(int(time.time()) - 7 * 60))

            def run(args, **kw):
                if args[0] == "systemctl":
                    state = {"omarchy-enterprise-windows-start.service": "active",
                             "omarchy-enterprise-windows-pause.service": "inactive",
                             "omarchy-enterprise-windows-idle.timer": "active"}[args[2]]
                    return subprocess.CompletedProcess(args, 0, stdout=state + "\n")
                return subprocess.CompletedProcess(args, 1, stdout="")

            with mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True}), \
                    mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(runtime, "k"))}):
                bad_conf = dict(d.DEFAULTS, SUSPEND_AFTER_MINUTES="abc")
                text_bad = d.report(d.diagnose(run=run, env={"XDG_RUNTIME_DIR": runtime, "USER": "u", "HOME": runtime, "DISPLAY": ":0"},
                                               conf=bad_conf, port_open=lambda *a: True, which=lambda name: "/usr/bin/" + name,
                                               idle_state=idle_file))
                self.assertIn("WARN  suspend: invalid SUSPEND_AFTER_MINUTES", text_bad)

                text_no_ss = d.report(d.diagnose(run=run, env={"XDG_RUNTIME_DIR": runtime, "USER": "u", "HOME": runtime, "DISPLAY": ":0"},
                                                 conf=dict(d.DEFAULTS), port_open=lambda *a: True,
                                                 which=lambda name: None if name == "ss" else "/usr/bin/" + name,
                                                 idle_state=idle_file))
                self.assertIn("WARN  suspend: ss (iproute2) is not installed", text_no_ss)
                self.assertIn("INFO  idle: no active connections for 7 min (suspends at 15 min)", text_no_ss)


if __name__ == "__main__":
    unittest.main()


class RemoteAppMonitorTests(unittest.TestCase):
    """RemoteApp windows with one and two monitors: Windows must know every monitor, and the window rectangles sent
    to Windows are X11 coordinates (XWayland lays the monitors out in Hyprland's monitor order, not at Hyprland's
    positions; FreeRDP keeps Windows coordinates = X coordinates)."""

    LAUNCHER = ROOT / "windows-vm/omarchy-enterprise-windows"

    def functions(self, *names):
        text = self.LAUNCHER.read_text()
        out = []
        for name in names:
            start = text.index(f"\n{name}() {{\n") + 1
            end = text.index("\n}\n", start) + 3
            out.append(text[start:end])
        return "".join(out)

    def test_app_graphics(self):
        # classic by default (FreeRDP without the graphics pipeline); gfx only when the system or the user asks
        text = self.LAUNCHER.read_text()
        self.assertIn("APP_GRAPHICS=classic\n", text)
        self.assertIn("[[ $APP_GRAPHICS == classic ]] && RDP_ARGS+=(-gfx /bpp:32)", text)
        block = text[text.index("# How the app windows are drawn"):text.index("[[ $APP_GRAPHICS == gfx ]] || APP_GRAPHICS=classic") + 60]
        d = Path(tempfile.mkdtemp())
        for conf, want in (("", "classic"), ("APP_GRAPHICS=gfx\n", "gfx"), ("APP_GRAPHICS=nonsense\n", "classic"), ("APP_GRAPHICS=classic\n", "classic")):
            (d / "u.conf").write_text(conf)
            out = subprocess.run(["bash", "-c", f"APP_GRAPHICS=classic USER_CONF={d}/u.conf\n" + block.split("\n", 2)[2].rsplit("\n", 1)[0] + "\necho $APP_GRAPHICS"],
                                 capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), want, conf)
        example = (ROOT / "windows-vm/windows-vm.conf.example").read_text()
        self.assertIn("\nAPP_GRAPHICS=classic\n", example)

    def test_fixed_size_windows_float_at_their_size(self):
        launcher = (ROOT / "windows-vm" / "omarchy-enterprise-windows").read_text()
        self.assertIn('"$QUEUE"/fixed.txt', launcher)
        self.assertIn('hl.dsp.window.resize({ x = $w, y = $h, relative = false', launcher)
        self.assertIn('[[ ${sized[$a]:-} == "$w $h" && ( $fl == true || $kind == min ) ]] && continue', launcher)
        self.assertIn('[[ $kind == hidden ]]', launcher)
        self.assertIn('select(.workspace.name != "special:oe-winapp-hidden")', launcher)
        # the first window of a new app is not tiled when it cannot be resized
        settle = launcher[launcher.index("settle_new_window() {"):]
        self.assertLess(settle.index('fixed.txt" && exit 0'), settle.index('action = \\"off\\"'))

    def test_app_title_bars(self):
        # omarchy by default (Windows' title bar off); windows only when the system or the user asks
        text = self.LAUNCHER.read_text()
        self.assertIn(" APP_TITLE_BARS=omarchy\n", text)
        self.assertIn('printf \'%s\\n\' "$APP_TITLE_BARS" > "$QUEUE/titlebars.txt"', text)
        self.assertNotIn("/wm-class:", text)   # FreeRDP names the windows RAIL:<window id>
        self.assertIn('match = { class = "^(oe-winapp.*|RAIL:[0-9A-Fa-f]+)$" }', text)
        start = text.index("if [[ -r $USER_CONF ]] && grep -qE '^APP_TITLE_BARS")
        block = text[start:text.index("\n", text.index("[[ $APP_TITLE_BARS == windows ]]"))]
        d = Path(tempfile.mkdtemp())
        for conf, want in (("", "omarchy"), ("APP_TITLE_BARS=windows\n", "windows"), ("APP_TITLE_BARS=x\n", "omarchy")):
            (d / "u.conf").write_text(conf)
            out = subprocess.run(["bash", "-c", f"APP_TITLE_BARS=omarchy USER_CONF={d}/u.conf\n{block}\necho $APP_TITLE_BARS"],
                                 capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), want, conf)
        self.assertIn("\nAPP_TITLE_BARS=omarchy\n", (ROOT / "windows-vm/windows-vm.conf.example").read_text())

    def test_manage_from_a_terminal_leaves_the_password_to_systemctl(self):
        # two polkit agents for one program were refused: from a terminal systemctl asks for the password itself
        d = Path(tempfile.mkdtemp())
        for tool in ("systemctl", "omarchy-enterprise"):
            (d / tool).write_text(f"#!/bin/bash\necho {tool} \"$@\"\n")
            (d / tool).chmod(0o755)
        script = self.functions("manage") + "manage start x.service\n"
        env = {"PATH": f"{d}:/usr/bin:/bin", "DISPLAY": ":9"}
        piped = subprocess.run(["bash", "-c", script], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertEqual(piped.stdout.strip(), "omarchy-enterprise authorize -- systemctl start x.service")
        tty = subprocess.run(["script", "-qec", f"bash -c {shlex.quote(script)}", "/dev/null"], env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True)
        self.assertIn("systemctl start x.service", tty.stdout)
        self.assertNotIn("authorize", tty.stdout)

    def tools_dir(self, xrandr_lines, monitors, clients):
        d = Path(tempfile.mkdtemp())
        if xrandr_lines is None:  # xrandr missing or not answering
            (d / "xrandr").write_text("#!/bin/bash\nexit 1\n")
        else:
            (d / "xrandr").write_text("#!/bin/bash\ncat <<'X'\nMonitors: %d\n%s\nX\n" % (len(xrandr_lines), "\n".join(xrandr_lines)))
        (d / "xrandr").chmod(0o755)
        (d / "monitors.json").write_text(json.dumps(monitors))
        (d / "clients.json").write_text(json.dumps(clients))
        (d / "hyprctl").write_text(f"""#!/bin/bash
case "$1 $2" in
  "monitors -j") cat {d}/monitors.json ;;
  "clients -j") cat {d}/clients.json ;;
  *) exit 0 ;;
esac
""")
        (d / "hyprctl").chmod(0o755)
        return d

    def run_bash(self, d, script):
        env = {"PATH": f"{d}:/usr/bin:/bin", "DISPLAY": ":9", "HOME": str(d)}
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)

    def geometry(self, d):
        q = d / "queue"
        q.mkdir()
        script = self.functions("x_monitors", "sync_geometry") + f"""
QUEUE={q}; ZERO_SCALING=1
sync_geometry
for i in $(seq 1 40); do [[ -s {q}/geometry.txt ]] && break; sleep 0.1; done
sleep 0.2; kill $GEOMETRY_PID 2>/dev/null; pkill -P $GEOMETRY_PID 2>/dev/null
cat {q}/geometry.txt
"""
        r = self.run_bash(d, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [line.split("\t")[:4] for line in r.stdout.splitlines() if line]

    @staticmethod
    def mon(mid, name, x, y=0, w=1920, h=1080, scale=1):
        return {"id": mid, "name": name, "x": x, "y": y, "width": w, "height": h, "scale": scale,
                "activeWorkspace": {"id": 1}, "specialWorkspace": {"id": 0}}

    @staticmethod
    def win(title, monitor, x, y, w, h):
        return {"class": "oe-winapp-notepad", "initialClass": "oe-winapp", "mapped": True, "hidden": False, "title": title, "monitor": monitor,
                "at": [x, y], "size": [w, h], "workspace": {"id": 1}}

    def test_two_monitors_use_x11_positions(self):
        # Omarchy: HDMI-A-3 on the left (0), DP-2 on the right (1920); XWayland: DP-2 at 0, HDMI-A-3 at 1920
        d = self.tools_dir(
            [" 0: +*DP-2 1920/527x1080/296+0+0  DP-2", " 1: +HDMI-A-3 1920/527x1080/296+1920+0  HDMI-A-3"],
            [self.mon(0, "DP-2", 1920), self.mon(1, "HDMI-A-3", 0)],
            [self.win("Edge", 1, 12, 38, 941, 1030), self.win("Notepad", 0, 2395, 245, 1114, 741)])
        self.assertEqual(self.geometry(d), [["1932", "38", "941", "1030"], ["475", "245", "1114", "741"]])

    def test_different_resolutions_and_scales(self):
        # Omarchy: a 4K laptop screen at scale 2 (1920x1080 in Hyprland units) on the left, a 1080p monitor on the
        # right; XWayland in pixels: eDP-1 3840x2160 at 0, DP-1 at 3840
        d = self.tools_dir(
            [" 0: +*eDP-1 3840/344x2160/194+0+0  eDP-1", " 1: +DP-1 1920/527x1080/296+3840+0  DP-1"],
            [self.mon(0, "eDP-1", 0, 0, 3840, 2160, 2), self.mon(1, "DP-1", 1920)],
            [self.win("Word", 0, 10, 40, 900, 500), self.win("Notepad", 1, 1930, 40, 800, 600)])
        self.assertEqual(self.geometry(d), [["20", "80", "1800", "1000"], ["3850", "40", "800", "600"]])

    def test_window_id_goes_with_each_window(self):
        d = self.tools_dir([" 0: +*eDP-1 1920/344x1200/215+0+0  eDP-1"], [self.mon(0, "eDP-1", 0, 0, 1920, 1200)],
                           [self.win("Notepad", 0, 100, 50, 800, 600) | {"initialClass": "RAIL:0003A1B2"},
                            self.win("", 0, 900, 50, 400, 300) | {"class": "RAIL:0003A1C4", "initialClass": "RAIL:0003A1C4"},
                            self.win("Old", 0, 10, 10, 200, 100),
                            self.win("Other", 0, 10, 10, 200, 100) | {"class": "foot", "initialClass": "foot"}])
        q = d / "queue"
        self.geometry(d)
        lines = [line.split("\t") for line in (q / "geometry.txt").read_text().splitlines()]
        # the untitled window not named as an app (RAIL:0003A1C4: a popup) is not sent (1.3.0-13)
        self.assertEqual(lines, [["100", "50", "800", "600", "0003A1B2", "Notepad"], ["10", "10", "200", "100", "", "Old"]])

    def test_popups_keep_the_size_and_place_windows_gives_them(self):
        # Edge's hover popups were placed and sized by Hyprland (a large cascaded floating window), sent back to Windows
        # and made that large: big black boxes. A popup (fixed.txt "popup", Windows' rectangle) is never sent back and
        # is put where Windows has it. Omarchy: HDMI-A-3 left (0), DP-2 right (1920); XWayland: DP-2 at 0, HDMI-A-3 at 1920
        d = self.tools_dir(
            [" 0: +*DP-2 1920/527x1080/296+0+0  DP-2", " 1: +HDMI-A-3 1920/527x1080/296+1920+0  HDMI-A-3"],
            [self.mon(0, "DP-2", 1920), self.mon(1, "HDMI-A-3", 0)],
            [self.win("Edge", 0, 1930, 38, 1896, 1030) | {"initialClass": "RAIL:000101DA", "address": "0xa1"},
             self.win("", 0, 2402, 245, 1100, 734) | {"class": "RAIL:00030326", "initialClass": "RAIL:00030326",
                                                      "address": "0xb2", "floating": True}])
        (d / "hyprctl").write_text(f"""#!/bin/bash
case "$1 $2" in
  "monitors -j") cat {d}/monitors.json ;;
  "clients -j") cat {d}/clients.json ;;
  *) printf '%s\\n' "$*" >> {d}/calls ;;
esac
""")
        q = d / "queue"
        q.mkdir()
        (q / "fixed.txt").write_text("00030326\t322\t158\tpopup\t2100\t300\n")
        script = self.functions("x_monitors", "sync_geometry") + f"""
QUEUE={q}; ZERO_SCALING=1
sync_geometry
for i in $(seq 1 40); do [[ -s {q}/geometry.txt && -s {d}/calls ]] && break; sleep 0.1; done
sleep 0.2; kill $GEOMETRY_PID 2>/dev/null; pkill -P $GEOMETRY_PID 2>/dev/null; true
"""
        r = self.run_bash(d, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [line.split("\t")[4] for line in (q / "geometry.txt").read_text().splitlines()]
        self.assertEqual(lines, ["000101DA"])
        calls = (d / "calls").read_text()
        # X 2100,300 is on HDMI-A-3 (X 1920..3840), which Hyprland has at 0: Hyprland 180,300
        self.assertIn("x = 322, y = 158", calls)
        self.assertIn('x = 180, y = 300, relative = false, window = "address:0xb2"', calls)
        self.assertNotIn("0xa1", calls)
        # A popup whose corner is outside every monitor in Windows (left of X 0): placed on the nearest monitor (DP-2,
        # Hyprland 1920): x = 1920 - 106
        (q / "fixed.txt").write_text("00030326\t322\t158\tpopup\t-106\t1070\n")
        (d / "calls").unlink()
        r = self.run_bash(d, script)
        self.assertIn("x = 1814, y = 1070, relative = false", (d / "calls").read_text())
        (q / "fixed.txt").write_text("00030326\t322\t158\tpopup\t2100\t300\n")
        # Already where Windows has it: nothing to do. Back at Hyprland's own place (the popup was hidden and shown
        # again): placed again
        for where, again in (([180, 300], False), ([2402, 245], True)):
            clients = json.loads((d / "clients.json").read_text())
            clients[1].update({"at": where, "size": [322, 158] if not again else [1100, 734]})
            (d / "clients.json").write_text(json.dumps(clients))
            (d / "calls").unlink(missing_ok=True)
            (q / "geometry.txt").unlink(missing_ok=True)
            r = self.run_bash(d, script.replace("-s {d}/calls ]]".format(d=d), "-s {d}/calls || $i -gt 20 ]]".format(d=d)))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((d / "calls").exists(), again, where)

    def test_floating_window_past_its_monitor_is_made_to_fit_once_it_stops(self):
        # Edge floating at 2366,209 1906x1020 on DP-2 (Hyprland 1920..3840, bar 26 px on top) went 432 px past the right
        # edge: cut. Once still, it fits inside the monitor; a window being dragged (moving) is left alone.
        d = self.tools_dir(
            [" 0: +*DP-2 1920/527x1080/296+0+0  DP-2", " 1: +HDMI-A-3 1920/527x1080/296+1920+0  HDMI-A-3"],
            [self.mon(0, "DP-2", 1920) | {"reserved": [0, 26, 0, 0]}, self.mon(1, "HDMI-A-3", 0)],
            [self.win("Edge", 0, 2366, 209, 1906, 1020) | {"address": "0xc1", "floating": True},
             self.win("Notepad", 1, 100, 100, 800, 600) | {"address": "0xc2", "floating": True}])
        (d / "hyprctl").write_text(f"""#!/bin/bash
case "$1 $2" in
  "monitors -j") cat {d}/monitors.json ;;
  "clients -j") cat {d}/clients.json ;;
  *) printf '%s\\n' "$*" >> {d}/calls ;;
esac
""")
        q = d / "queue"
        q.mkdir()
        script = self.functions("x_monitors", "sync_geometry") + f"""
QUEUE={q}; ZERO_SCALING=1
sync_geometry
for i in $(seq 1 40); do [[ -s {d}/calls ]] && break; sleep 0.1; done
sleep 0.2; kill $GEOMETRY_PID 2>/dev/null; pkill -P $GEOMETRY_PID 2>/dev/null; true
"""
        r = self.run_bash(d, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = (d / "calls").read_text()
        self.assertIn('x = 1906, y = 1020, relative = false, window = "address:0xc1"', calls)
        self.assertIn('x = 1934, y = 60, relative = false, window = "address:0xc1"', calls)
        self.assertNotIn("0xc2", calls)

    def test_untitled_windows_not_yet_named_are_never_sent_to_windows(self):
        # An untitled RAIL window (a popup the starter has not listed yet) was sent to Windows at Hyprland's large
        # cascaded size: a black box. Only titled or named app windows are sent.
        d = self.tools_dir([" 0: +*eDP-1 1920/344x1200/215+0+0  eDP-1"], [self.mon(0, "eDP-1", 0, 0, 1920, 1200)],
                           [self.win("Notepad", 0, 100, 50, 800, 600),
                            self.win("", 0, 410, 173, 1100, 734) | {"class": "RAIL:000302A6", "initialClass": "RAIL:000302A6"}])
        self.assertEqual(self.geometry(d), [["100", "50", "800", "600"]])

    def test_untitled_popups_float_on_their_own_account(self):
        # Omarchy floating workspaces opened every new window at up to 1100x734: Edge link bubbles became large black
        # boxes. Proved on a test Hyprland with the Omarchy config: an untitled RAIL window keeps its own size.
        launcher = self.LAUNCHER.read_text()
        self.assertIn('o.window({ class = "^RAIL:[0-9A-Fa-f]+$", title = "^$" }, { name = "oe-winapp-popup", float = true })', launcher)
        self.assertIn("if not _G.oe_winapp_popup_rule then _G.oe_winapp_popup_rule = true;", launcher)

    def test_one_monitor(self):
        d = self.tools_dir([" 0: +*eDP-1 1920/344x1200/215+0+0  eDP-1"], [self.mon(0, "eDP-1", 0, 0, 1920, 1200)],
                           [self.win("Notepad", 0, 100, 50, 800, 600)])
        self.assertEqual(self.geometry(d), [["100", "50", "800", "600"]])

    def test_without_xrandr_the_old_way(self):
        d = self.tools_dir(None, [self.mon(0, "DP-2", 1920), self.mon(1, "HDMI-A-3", 0)],
                           [self.win("Notepad", 0, 2395, 245, 1114, 741)])
        self.assertEqual(self.geometry(d), [["2395", "245", "1114", "741"]])

    def test_freerdp_gets_every_monitor_primary_at_zero(self):
        fn = self.functions("multimon_args")
        def args(*lines):
            r = subprocess.run(["bash", "-c", fn + 'multimon_args "$@"', "x", *lines], capture_output=True, text=True)
            return r.stdout.split()
        self.assertEqual(args("0 DP-2 1920 0 1920 1080", "1 HDMI-A-3 0 0 1920 1080"), ["/multimon", "/monitors:1,0"])
        self.assertEqual(args("0 DP-2 0 0 1920 1080", "1 HDMI-A-3 1920 0 1920 1080", "2 DP-3 3840 0 1920 1080"),
                         ["/multimon", "/monitors:0,1,2"])
        self.assertEqual(args("0 eDP-1 0 0 1920 1200"), [])
        self.assertEqual(args(), [])
        self.assertEqual(args("0 A 10 0 100 100", "1 B 200 0 100 100"), [])
        self.assertIn('RDP_ARGS+=("${MULTIMON[@]}")', self.LAUNCHER.read_text())

    def test_doctor_warns_without_xrandr_on_two_monitors(self):
        from oe import winapp_doctor as d
        monitors = json.dumps([self.mon(0, "DP-2", 1920), self.mon(1, "HDMI-A-3", 0)])
        def run(args, **kw):
            if args[0] == "hyprctl":
                return subprocess.CompletedProcess(args, 0, stdout=monitors)
            return subprocess.CompletedProcess(args, 1, stdout="")
        with tempfile.TemporaryDirectory() as runtime, \
                mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True}), \
                mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(runtime, "k"))}):
            env = {"XDG_RUNTIME_DIR": runtime, "USER": "u", "HOME": runtime, "DISPLAY": ":0"}
            common = dict(run=run, env=env, port_open=lambda *a: True, sys_root=Path(runtime))
            missing = d.report(d.diagnose(which=lambda n: None if n == "xrandr" else "/usr/bin/" + n, **common))
            present = d.report(d.diagnose(which=lambda n: "/usr/bin/" + n, **common))
        self.assertIn("WARN  monitors: several monitors but no xrandr", missing)
        self.assertNotIn("monitors:", present)

    def test_omarchy_theme_goes_to_windows(self):
        d = Path(tempfile.mkdtemp())
        theme = d / "home/.local/state/omarchy/current/theme"
        theme.mkdir(parents=True)
        (theme / "colors.toml").write_text('mode = "light"\naccent = "#1e66f5"\nbackground = "#eff1f5"\nforeground = "#4c4f69"\n')
        q = d / "queue"
        q.mkdir()
        env = {"PATH": "/usr/share/omarchy/bin:/usr/bin:/bin", "HOME": str(d / "home")}
        fake = d / "bin"
        fake.mkdir()
        if not Path("/usr/share/omarchy/bin/omarchy-theme-color").exists():
            (fake / "omarchy-theme-color").write_text('#!/bin/bash\ncase "$3" in mode) echo light;; accent) echo "#1e66f5";; '
                                                       'background) echo "#eff1f5";; foreground) echo "#4c4f69";; esac\n')
            (fake / "omarchy-theme-color").chmod(0o755)
            env["PATH"] = f"{fake}:/usr/bin:/bin"
        r = subprocess.run(["bash", "-c", self.functions("write_theme") + f"QUEUE={q}; write_theme"], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((q / "theme.txt").read_text(), "mode=light\naccent=1e66f5\nbackground=eff1f5\nforeground=4c4f69\n")
        self.assertEqual(oct((q / "theme.txt").stat().st_mode & 0o777), "0o600")
        # a broken theme writes nothing (the Windows account keeps what it has)
        (theme / "colors.toml").write_text('mode = "light"\naccent = "red; rm -rf /"\n')
        subprocess.run(["bash", "-c", self.functions("write_theme") + f"QUEUE={q}; write_theme"], env=env, check=True)
        self.assertFalse((q / "theme.txt").exists())
        agent = (ROOT / "windows-vm/winapps-agent.ps1").read_text(encoding="utf-8")
        for key in ("AppsUseLightTheme", "SystemUsesLightTheme", "AccentColor", "AccentColorInactive", "AccentColorMenu"):
            self.assertIn(f"'{key}'", agent)
        self.assertIn("theme.txt", agent)
        self.assertIn("write_theme", self.LAUNCHER.read_text())
