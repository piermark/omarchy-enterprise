import pathlib
import re
import os
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
VM = ROOT / "windows-vm"


FAKE_OE = (
    # 1.3.0: the launcher asks `omarchy-enterprise vm wait-rdp` whether Windows answers RDP and shows the
    # "Starting Windows…" notices through `omarchy-enterprise vm notice`; authorize runs the command it is given.
    'echo "omarchy-enterprise $*" >> {tmp}/calls\n'
    'case "$1 $2" in\n'
    '  "authorize --") shift 2; exec "$@" ;;\n'
    '  "vm wait-rdp") exit {ready} ;;\n'
    '  "vm notice") echo "notice $3" >> {tmp}/notes ;;\n'
    'esac\n'
)


class WindowsVmLauncherTests(unittest.TestCase):
    def test_launcher_is_valid_bash_and_keeps_the_password_off_the_command_line(self):
        launcher = VM / "omarchy-enterprise-windows"
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        text = launcher.read_text()
        self.assertIn("/args-from:stdin", text)
        self.assertIn("/TODO: implement/ { next }", text)
        self.assertIn('return "${PIPESTATUS[1]}"', text)
        # After a restart a GPU given to the VM is back with Omarchy: the launcher says so instead of failing.
        self.assertIn("gpu_vm_blocked", text)
        self.assertIn("/var/lib/omarchy-enterprise/gpu-vm.json", text)
        self.assertNotRegex(text, r"xfreerdp3[^\n|]*/p:")
        self.assertIn("secret-tool store", text)

    def test_polkit_rule_allows_only_the_vm_units_for_seated_users(self):
        rule = (VM / "50-omarchy-enterprise-windows.rules").read_text()
        units = set(re.findall(r'"(omarchy-enterprise-windows-[a-z]+\.service)"', rule))
        self.assertEqual(units, {"omarchy-enterprise-windows-start.service", "omarchy-enterprise-windows-stop.service",
                                 "omarchy-enterprise-windows-pause.service"})
        self.assertIn('verb == "start"', rule)
        self.assertNotIn('verb == "stop") {\n        return polkit.Result.YES;\n    }\n    if (unit == "omarchy-enterprise-windows-pause', rule)
        self.assertIn("subject.local && subject.active", rule)

    def test_units_take_the_container_from_the_configuration(self):
        for name in ("omarchy-enterprise-windows-start.service", "omarchy-enterprise-windows-stop.service"):
            unit = (VM / name).read_text()
            self.assertIn("EnvironmentFile=-/etc/omarchy-enterprise/windows-vm.conf", unit)
            self.assertIn("${CONTAINER}", unit)

    def test_the_vm_unit_follows_the_container_and_shuts_windows_down_cleanly(self):
        unit = (VM / "omarchy-enterprise-windows-start.service").read_text()
        self.assertIn("Type=exec", unit)
        self.assertIn("ExecStart=/usr/bin/docker start -a ${CONTAINER}", unit)
        self.assertIn("ExecStop=/usr/bin/docker stop -t 120 ${CONTAINER}", unit)
        self.assertIn("After=docker.service", unit)   # stopped before Docker at shutdown
        timeout = int(re.search(r"^TimeoutStopSec=(\d+)$", unit, re.M).group(1))
        self.assertGreater(timeout, 120)

    def _launch(self, *, unit_after_start, port_open, graphical=False):
        """Runs the launcher up to the VM start with fake systemctl/nc/notify-send; returns (exit code, notes, calls)."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "bin").mkdir()
            (tmp / "unit").write_text("inactive")
            fakes = {
                "systemctl": f'''echo "$*" >> {tmp}/calls
case $1 in
  is-active) [ "$(cat {tmp}/unit)" = active ] ;;
  start) echo {unit_after_start} > {tmp}/unit ;;
esac''',
                "nc": "exit " + ("0" if port_open else "1"),
                "notify-send": f'echo "${{@: -1}}" >> {tmp}/notes',
                "sleep": "exit 0",
                "secret-tool": "exit 1", "zenity": "exit 1", "xfreerdp3": "exit 0",
            }
            fakes["omarchy-enterprise"] = FAKE_OE.format(tmp=tmp, ready=0 if port_open else 1)

            for name, body in fakes.items():
                (tmp / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
                (tmp / "bin" / name).chmod(0o755)
            (tmp / "cfg").mkdir()
            (tmp / "cfg" / "omarchy-enterprise-windows.conf").write_text("WIN_USER=user1\n")
            env = {"PATH": f"{tmp}/bin:/usr/bin:/bin", "HOME": str(tmp), "USER": "user1",
                   "XDG_CONFIG_HOME": str(tmp / "cfg")}
            if graphical:
                env["WAYLAND_DISPLAY"] = "wayland-1"
            result = subprocess.run(["bash", str(VM / "omarchy-enterprise-windows")], env=env,
                                    capture_output=True, text=True, timeout=30)
            read = lambda name: (tmp / name).read_text() if (tmp / name).exists() else ""
            return result.returncode, read("notes"), read("calls")

    def test_an_open_port_without_the_vm_unit_still_starts_the_vm(self):
        # oe-rdp on 0.0.0.0:3389 answers on 127.0.0.1:3389: the launcher must not take it for the VM.
        code, notes, calls = self._launch(unit_after_start="failed", port_open=True)
        self.assertEqual(code, 1)
        self.assertIn("start omarchy-enterprise-windows-start.service", calls)
        self.assertIn("another service already uses 127.0.0.1:3389", notes)

    def test_a_vm_that_dies_while_starting_is_reported(self):
        code, notes, calls = self._launch(unit_after_start="failed", port_open=False)
        self.assertEqual(code, 1)
        self.assertIn("stopped while starting", notes)

    def test_a_running_vm_unit_is_not_started_again(self):
        code, notes, calls = self._launch(unit_after_start="active", port_open=True)
        self.assertIn("start omarchy-enterprise-windows-start.service", calls)   # first run starts it
        self.assertNotIn("cannot start", notes)

    def test_a_stopped_vm_is_started_with_a_notice_and_waited_for_over_rdp(self):
        code, notes, calls = self._launch(unit_after_start="active", port_open=True)
        self.assertIn("notice starting", notes)                      # "Starting Windows…"
        self.assertIn("omarchy-enterprise vm wait-rdp", calls)
        self.assertLess(calls.index("start omarchy-enterprise-windows-start.service"),
                        calls.index("omarchy-enterprise vm wait-rdp"))
        self.assertNotIn("cannot start", notes)

    def test_in_a_graphical_session_starting_the_vm_asks_for_authorization_in_a_window(self):
        # In a Remote Desktop session polkit's prompt would otherwise go to the physical screen.
        code, notes, calls = self._launch(unit_after_start="active", port_open=True, graphical=True)
        self.assertIn("omarchy-enterprise authorize -- systemctl start omarchy-enterprise-windows-start.service", calls)
        self.assertNotIn("cannot start", notes)

    def _run_flag(self, flag, *, running=True, paused=False, port_open=True, suspend_min="15", timer_active=True):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            (tmp / "bin").mkdir()
            (tmp / "start").write_text("active" if running else "inactive")
            (tmp / "pause").write_text("active" if paused else "inactive")
            timer_str = "active" if timer_active else "inactive"
            timer_rc = 0 if timer_active else 3
            fakes = {
                "systemctl": (
                    f'echo "$*" >> {tmp}/calls\n'
                    'case "$1 $2 $3" in\n'
                    f'  "is-active --quiet omarchy-enterprise-windows-start.service") [ "$(cat {tmp}/start)" = active ] ;;\n'
                    f'  "is-active --quiet omarchy-enterprise-windows-pause.service") [ "$(cat {tmp}/pause)" = active ] ;;\n'
                    f'  "is-active omarchy-enterprise-windows-idle.timer "*) echo {timer_str}; exit {timer_rc} ;;\n'
                    '  "is-failed --quiet omarchy-enterprise-windows-start.service") exit 1 ;;\n'
                    f'  "start omarchy-enterprise-windows-pause.service "*) echo active > {tmp}/pause ;;\n'
                    f'  "stop omarchy-enterprise-windows-pause.service "*) echo inactive > {tmp}/pause ;;\n'
                    'esac'
                ),
                "nc": "exit " + ("0" if port_open else "1"),
                "notify-send": f'echo "${{@: -1}}" >> {tmp}/notes',
                "sleep": "exit 0",
                "omarchy-enterprise": FAKE_OE.format(tmp=tmp, ready=0 if port_open else 1),
            }
            for name, body in fakes.items():
                (tmp / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
                (tmp / "bin" / name).chmod(0o755)
            (tmp / "conf").write_text(f"SUSPEND_AFTER_MINUTES={suspend_min}\n")
            text = (VM / "omarchy-enterprise-windows").read_text().replace(
                "SYS_CONF=/etc/omarchy-enterprise/windows-vm.conf", f"SYS_CONF={tmp}/conf"
            )
            env = {"PATH": f"{tmp}/bin:/usr/bin:/bin", "HOME": str(tmp), "USER": "user1"}
            res = subprocess.run(["bash", "-c", text, "omarchy-enterprise-windows", flag],
                                 env=env, capture_output=True, text=True, timeout=15)
            read = lambda n: (tmp / n).read_text() if (tmp / n).exists() else ""
            return res.returncode, res.stdout, read("notes"), read("calls")

    def test_pause_resume_and_status_flags(self):
        code, _out, notes, calls = self._run_flag("--pause", running=True, paused=False)
        self.assertEqual(code, 0)
        self.assertIn("start omarchy-enterprise-windows-pause.service", calls)
        self.assertIn("Windows VM suspended", notes)

        code, _out, notes, calls = self._run_flag("--pause", running=True, paused=True)
        self.assertEqual(code, 0)
        self.assertNotIn("start omarchy-enterprise-windows-pause.service", calls)
        self.assertIn("already suspended", notes)

        code, _out, notes, calls = self._run_flag("--pause", running=False, paused=False)
        self.assertEqual(code, 0)
        self.assertIn("not running", notes)

        code, _out, notes, calls = self._run_flag("--resume", running=True, paused=True, port_open=True)
        self.assertEqual(code, 0)
        self.assertIn("stop omarchy-enterprise-windows-pause.service", calls)
        self.assertIn("Windows VM resumed", notes)
        self.assertIn("notice resuming", notes)                      # "Resuming Windows…"
        self.assertIn("omarchy-enterprise vm wait-rdp --timeout 30", calls)

        code, _out, notes, _calls = self._run_flag("--resume", running=True, paused=True, port_open=False)
        self.assertEqual(code, 1)
        self.assertIn("not answering yet", notes)

        code, out, _notes, _calls = self._run_flag("--status", running=True, paused=True, suspend_min="10", timer_active=True)
        self.assertEqual(code, 0)
        self.assertIn("state=suspended", out)
        self.assertIn("auto_pause=10min", out)
        self.assertIn("idle_timer=active", out)

        code, out, _notes, _calls = self._run_flag("--status", running=False, paused=False, suspend_min="0", timer_active=False)
        self.assertEqual(code, 0)
        self.assertIn("state=stopped", out)
        self.assertIn("auto_pause=off", out)

    def test_prestart_never_asks_for_a_password(self):
        source = (VM / "omarchy-enterprise-windows").read_text()
        self.assertIn('systemctl start --no-block --no-ask-password "$UNIT"', source)

    def _account(self, user, netbios=""):
        lines = (VM / "omarchy-enterprise-windows").read_text().splitlines()
        start = next(n for n, line in enumerate(lines) if line.startswith("if [[ -z $WIN_USER && $DOMAIN_LOGIN"))
        block = "\n".join(lines[start:start + 3])
        script = f'USER="{user}"; DOMAIN_LOGIN=yes; DOMAIN_NETBIOS="{netbios}"; WIN_USER=""\n{block}\nprintf %s "$WIN_USER"'
        return subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True).stdout

    def test_domain_users_of_any_domain_keep_their_account(self):
        self.assertEqual(self._account("user1@example.com"), "user1@example.com")
        self.assertEqual(self._account("anna@corp.example.org"), "anna@corp.example.org")
        self.assertEqual(self._account("anna@corp.example.org", "EXAMPLE"), "EXAMPLE\\anna")
        self.assertEqual(self._account("localuser"), "")

    def test_no_site_specific_values(self):
        for path in VM.iterdir():
            text = path.read_text().lower()
            self.assertNotRegex(text, r"\b[0-9a-f]{64}\b", f"{path.name}: certificate fingerprint")
            self.assertNotRegex(text, r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b(?<!127\.0\.0\.1)", f"{path.name}: address")
            for domain in re.findall(r"\b[a-z0-9-]+\.(?:net|com|org|local|lan|it)\b", text):
                if domain != "subject.local":  # polkit API, not a domain
                    self.assertTrue(domain.startswith("example."), f"{path.name}: domain {domain}")


    def test_launcher_relaunch_preserves_queued_requests_and_scripts_avoid_pipefail_grep_race(self):
        from pathlib import Path
        repo = Path(__file__).resolve().parent.parent
        src = (repo / "windows-vm/omarchy-enterprise-windows").read_text(encoding="utf-8")
        self.assertNotIn("| grep -Eq", src)
        self.assertNotIn('rm -f "$WINAPP_RUN/connection.pid" "$QUEUE"/*.req', src)
        self.assertIn('${left:+"$left"}', src)
        ps = (repo / "windows-vm/winapps-agent.ps1").read_text(encoding="utf-8")
        self.assertIn(r"\\\.\.(\\|$)", ps)
        cert = (repo / "reference-import/omarchy-enterprise-certificates").read_text(encoding="utf-8")
        self.assertNotIn("| grep -q 'CA:TRUE'", cert)
        gr = (repo / "greeter/greeter").read_text(encoding="utf-8")
        self.assertIn('export LANG="$lang"', gr)

if __name__ == "__main__":
    unittest.main()


class PackagePathConflictTests(unittest.TestCase):
    """Files installed by the package must not belong to Omarchy or any other installed package.

    0.6.0-4 first shipped /usr/bin/omarchy-windows-vm, which Omarchy 4.5 already owns."""

    def test_no_installed_package_owns_our_paths(self):
        import shutil, subprocess
        if not shutil.which("pacman"):
            self.skipTest("pacman not available")
        pkgbuild = (ROOT / "packaging" / "PKGBUILD").read_text()
        names = {"omarchy-enterprise-windows", "omarchy-enterprise-windows-start.service",
                 "omarchy-enterprise-windows-stop.service", "omarchy-enterprise-windows.desktop",
                 "50-omarchy-enterprise-windows.rules"}
        for name in names:
            self.assertIn(name, pkgbuild)
        owned = subprocess.run(["pacman", "-Ql"], capture_output=True, text=True).stdout
        for line in owned.splitlines():
            pkg, _, path = line.partition(" ")
            if pkg.startswith("omarchy-enterprise"):
                continue
            self.assertNotIn(path.rstrip("/").rsplit("/", 1)[-1], names, f"{path} belongs to {pkg}")
