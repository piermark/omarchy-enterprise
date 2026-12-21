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
        self.assertIn("[.[].scale] | unique | length == 1", text)
        self.assertIn("SetWindowPos", agent)
        self.assertIn("DwmGetWindowAttribute", agent)
        # Edge: long titles arrive cut in Omarchy, the Windows title that starts with them is the same window;
        # windows on hidden workspaces are not moved in Windows
        self.assertIn("StartsWith($k,[StringComparison]::Ordinal)", agent)
        self.assertIn("activeWorkspace.id, .specialWorkspace.id", text)
        self.assertIn("special:oe-winapp-hidden", text)
        self.assertIn("connection.id", text)
        self.assertIn("restarting the starter", agent)
        self.assertIn('if($z){G;O}', agent)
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

    def _idle(self, *, connections, active=True, paused=False, since=None, minutes=15, uptime_min=60):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            run = tmp / "run"
            run.mkdir()
            if since is not None:
                (run / "windows-vm-idle-since").write_text(str(int(time.time()) - since * 60))
            fakes = {
                "systemctl": f'''case "$1 $3" in
  "is-active omarchy-enterprise-windows-start.service") exit {0 if active else 3} ;;
  "is-active omarchy-enterprise-windows-pause.service") exit {0 if paused else 3} ;;
esac
[ "$1" = show ] && {{ echo 0; exit 0; }}
echo "$*" >> {tmp}/calls''',
                "ss": "for i in $(seq 1 %d); do echo ESTAB; done" % connections,
            }
            for name, body in fakes.items():
                (tmp / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
                (tmp / "bin" / name).chmod(0o755)
            script = (self.VM / "omarchy-enterprise-windows-idle").read_text()
            script = script.replace("CONF=/etc/omarchy-enterprise/windows-vm.conf", f"CONF={tmp}/conf")
            script = script.replace("/run/omarchy-enterprise", str(run))
            script = script.replace("/proc/uptime", f"{tmp}/uptime")
            (tmp / "uptime").write_text(f"{uptime_min * 60}.0 0\n")
            (tmp / "conf").write_text(f"SUSPEND_AFTER_MINUTES={minutes}\n")
            out = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True,
                                 text=True, timeout=10)
            calls = (tmp / "calls").read_text() if (tmp / "calls").exists() else ""
            return out.returncode, calls, (run / "windows-vm-idle-since").exists()

    def test_idle_script_is_valid_bash(self):
        subprocess.run(["bash", "-n", str(self.VM / "omarchy-enterprise-windows-idle")], check=True)

    def test_idle_fails_closed_when_ss_fails_or_timestamp_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            run = tmp / "run"
            run.mkdir()
            (run / "windows-vm-idle-since").write_text(str(int(time.time()) - 30 * 60))
            (tmp / "bin" / "systemctl").write_text(
                "#!/bin/bash\n"
                'case "$1 $3" in\n'
                '  "is-active omarchy-enterprise-windows-start.service") exit 0 ;;\n'
                '  "is-active omarchy-enterprise-windows-pause.service") exit 3 ;;\n'
                'esac\n'
                '[ "$1" = show ] && { echo 0; exit 0; }\n'
                f'echo "$*" >> {tmp}/calls\n'
            )
            (tmp / "bin" / "systemctl").chmod(0o755)
            (tmp / "bin" / "ss").write_text("#!/bin/bash\nexit 1\n")
            (tmp / "bin" / "ss").chmod(0o755)
            script = (self.VM / "omarchy-enterprise-windows-idle").read_text()
            script = script.replace("CONF=/etc/omarchy-enterprise/windows-vm.conf", f"CONF={tmp}/conf")
            script = script.replace("/run/omarchy-enterprise", str(run))
            script = script.replace("/proc/uptime", f"{tmp}/uptime")
            (tmp / "uptime").write_text("3600.0 0\n")
            (tmp / "conf").write_text("SUSPEND_AFTER_MINUTES=15\n")
            out = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True, text=True, timeout=10)
            self.assertEqual(out.returncode, 1)
            self.assertFalse((tmp / "calls").exists())
            self.assertTrue((run / "windows-vm-idle-since").exists())

            (tmp / "bin" / "ss").write_text("#!/bin/bash\nexit 0\n")
            (tmp / "bin" / "systemctl").write_text(
                "#!/bin/bash\n"
                'case "$1 $3" in\n'
                '  "is-active omarchy-enterprise-windows-start.service") exit 0 ;;\n'
                '  "is-active omarchy-enterprise-windows-pause.service") exit 3 ;;\n'
                'esac\n'
                '[ "$1" = show ] && { echo ""; exit 0; }\n'
                f'echo "$*" >> {tmp}/calls\n'
            )
            out2 = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True, text=True, timeout=10)
            self.assertEqual(out2.returncode, 0)
            self.assertFalse((tmp / "calls").exists())

    def test_idle_counts_novnc_web_port_and_ignores_outgoing_rdp_to_other_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            run = tmp / "run"
            run.mkdir()
            (tmp / "uptime").write_text("3600.0 0\n")
            (tmp / "bin" / "systemctl").write_text(
                "#!/bin/bash\n"
                'case "$1 $3" in\n'
                '  "is-active omarchy-enterprise-windows-start.service") exit 0 ;;\n'
                '  "is-active omarchy-enterprise-windows-pause.service") exit 3 ;;\n'
                'esac\n'
                '[ "$1" = show ] && { echo 0; exit 0; }\n'
                f'echo "$*" >> {tmp}/calls\n'
            )
            (tmp / "bin" / "systemctl").chmod(0o755)
            # Fake ss that inspects the filter expression and matches against a list of active dst:port endpoints.
            (tmp / "bin" / "ss").write_text(
                "#!/bin/bash\n"
                f'filter="${{@: -1}}"\n'
                f'while IFS= read -r ep; do\n'
                '  h="${ep%:*}"; p="${ep##*:}"\n'
                '  [[ $filter == *"dst $h and dport = :$p"* ]] && echo "ESTAB 0 0 127.0.0.1:50000 $ep"\n'
                f'done < {tmp}/endpoints\n'
                'exit 0\n'
            )
            (tmp / "bin" / "ss").chmod(0o755)
            script = (self.VM / "omarchy-enterprise-windows-idle").read_text()
            script = script.replace("CONF=/etc/omarchy-enterprise/windows-vm.conf", f"CONF={tmp}/conf")
            script = script.replace("/run/omarchy-enterprise", str(run))
            script = script.replace("/proc/uptime", f"{tmp}/uptime")

            # Case A: active browser noVNC connection on 127.0.0.1:8006 -> must NOT suspend and resets state
            (tmp / "conf").write_text("SUSPEND_AFTER_MINUTES=15\n")  # legacy conf without WEB_PORT defaults to 8006
            (run / "windows-vm-idle-since").write_text(str(int(time.time()) - 30 * 60))
            (tmp / "endpoints").write_text("127.0.0.1:8006\n")
            out = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True, text=True, timeout=10)
            self.assertEqual(out.returncode, 0)
            self.assertFalse((tmp / "calls").exists())
            self.assertFalse((run / "windows-vm-idle-since").exists())

            # Case B: WEB_PORT=0 ignores 127.0.0.1:8006 -> suspends
            (tmp / "conf").write_text("SUSPEND_AFTER_MINUTES=15\nWEB_PORT=0\n")
            (run / "windows-vm-idle-since").write_text(str(int(time.time()) - 30 * 60))
            out2 = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True, text=True, timeout=10)
            self.assertEqual(out2.returncode, 0)
            self.assertIn("start omarchy-enterprise-windows-pause.service", (tmp / "calls").read_text())
            (tmp / "calls").unlink()

            # Case C: outgoing RDP sessions to OTHER hosts (e.g. 10.20.30.40:3389) are ignored -> VM still suspends
            (tmp / "conf").write_text("HOST=127.0.0.1\nPORT=3389\nSUSPEND_AFTER_MINUTES=15\n")
            (run / "windows-vm-idle-since").write_text(str(int(time.time()) - 30 * 60))
            (tmp / "endpoints").write_text("10.20.30.40:3389\n192.168.1.50:3389\n")
            out3 = subprocess.run(["bash", "-c", script], env={"PATH": f"{tmp}/bin:/usr/bin"}, capture_output=True, text=True, timeout=10)
            self.assertEqual(out3.returncode, 0)
            self.assertIn("start omarchy-enterprise-windows-pause.service", (tmp / "calls").read_text())

    def test_idle_vm_is_suspended_after_the_set_minutes_only(self):
        self.assertEqual(self._idle(connections=0, since=16), (0, "start omarchy-enterprise-windows-pause.service\n", False))
        self.assertEqual(self._idle(connections=0, since=10), (0, "", True))
        self.assertEqual(self._idle(connections=0), (0, "", True))            # first idle minute: noted
        self.assertEqual(self._idle(connections=2, since=30), (0, "", False))  # in use: never
        self.assertEqual(self._idle(connections=0, since=30, minutes=0), (0, "", False))
        self.assertEqual(self._idle(connections=0, since=30, paused=True), (0, "", False))
        self.assertEqual(self._idle(connections=0, since=30, active=False), (0, "", False))
        self.assertEqual(self._idle(connections=0, since=30, uptime_min=3), (0, "", True))   # just booted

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
