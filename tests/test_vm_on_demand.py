# SPDX-License-Identifier: MIT
"""Windows VM on demand (oe/vm_idle.py): idle timer, suspension, optional shutdown, notices, RDP readiness.
Everything runs against fakes: no VM, no Docker, no systemd."""
import fcntl
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from oe import vm_idle

MIN = 60


class FakeSystem(vm_idle.System):
    """running/paused/stopped VM, a number of connections, a CPU load; records what the check asks for."""

    def __init__(self, *, state="running", connections=0, cpu=2.0, started_ago=3600):
        super().__init__(run=self._run)
        self.state, self.conns, self.cpu, self.started_ago = state, connections, cpu, started_ago
        self.calls, self.slept = [], 0

    def _run(self, argv, **_kw):
        failed = argv[:2] == ["systemctl", "is-failed"] and self.state == "failed"
        return subprocess.CompletedProcess(argv, 0 if failed else 1, "", "")

    def active(self, unit):
        if unit == vm_idle.START_UNIT:
            return self.state in ("running", "paused")
        if unit == vm_idle.PAUSE_UNIT:
            return self.state == "paused"
        return unit == vm_idle.IDLE_TIMER

    def start(self, unit):
        self.calls.append(("start", unit))
        if unit == vm_idle.PAUSE_UNIT:
            self.state = "paused"
        elif unit == vm_idle.STOP_UNIT:
            self.state = "stopped"
        return True

    def stop(self, unit):
        self.calls.append(("stop", unit))
        if unit == vm_idle.PAUSE_UNIT:
            self.state = "running"
        return True

    def connections(self, host, ports):
        return self.conns

    def seconds_since(self, unit, prop):
        return self.started_ago

    def cpu_percent(self, container):
        return self.cpu

    def sleep(self, seconds):
        self.slept += seconds


class IdleCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "idle.json"
        self.notices, self.logs = [], []

    def tearDown(self):
        self.tmp.cleanup()

    def tick(self, system, now, gpu_state=None, **conf):
        base = {"SUSPEND_AFTER_MINUTES": "15", "AUTO_PAUSE": "yes", "AUTO_SHUTDOWN": "no", "SHUTDOWN_AFTER_MINUTES": "60"}
        base.update(conf)
        return vm_idle.check(conf=base, system=system, now=now, state_path=self.state,
                             log=self.logs.append, notify=self.notices.append,
                             gpu_state=gpu_state or Path(self.tmp.name) / "no-gpu-vm.json")

    def test_a_vm_with_the_gpu_is_never_suspended(self):
        gpu = Path(self.tmp.name) / "gpu-vm.json"
        gpu.write_text("{}")
        vm = FakeSystem()
        self.assertEqual(self.tick(vm, 1000, gpu_state=gpu), "in-use")
        self.assertEqual(self.tick(vm, 1000 + 60 * MIN, gpu_state=gpu), "in-use")
        self.assertEqual(vm.calls, [])
        conf = Path(self.tmp.name) / "windows-vm.conf"
        conf.write_text("AUTO_PAUSE=no\n")
        with self.assertRaises(ValueError):
            vm_idle.configure(pause=True, conf_path=conf, gpu_state=gpu, run=mock.Mock())
        self.assertEqual(conf.read_text(), "AUTO_PAUSE=no\n")

    # --- timer and suspension

    def test_the_timer_starts_with_no_connection_and_suspends_after_the_timeout(self):
        vm = FakeSystem()
        self.assertEqual(self.tick(vm, 1000), "idle")
        self.assertEqual(self.tick(vm, 1000 + 14 * MIN), "idle")
        self.assertEqual(vm.calls, [])
        self.assertEqual(self.tick(vm, 1000 + 15 * MIN), "paused")
        self.assertEqual(vm.calls, [("start", vm_idle.PAUSE_UNIT)])
        self.assertEqual(self.notices, ["paused"])
        self.assertEqual(self.tick(vm, 1000 + 20 * MIN), "still-paused")
        self.assertEqual(len(vm.calls), 1)

    def test_the_timeout_is_configurable(self):
        vm = FakeSystem()
        self.tick(vm, 0, SUSPEND_AFTER_MINUTES="30")
        self.assertEqual(self.tick(vm, 29 * MIN, SUSPEND_AFTER_MINUTES="30"), "idle")
        self.assertEqual(self.tick(vm, 30 * MIN, SUSPEND_AFTER_MINUTES="30"), "paused")

    def test_a_connection_resets_the_timer(self):
        vm = FakeSystem()
        self.tick(vm, 0)
        vm.conns = 1
        self.assertEqual(self.tick(vm, 10 * MIN), "in-use")
        vm.conns = 0
        self.assertEqual(self.tick(vm, 11 * MIN), "idle")
        self.assertEqual(self.tick(vm, 25 * MIN), "idle")       # 14 minutes since the connection closed
        self.assertEqual(self.tick(vm, 26 * MIN), "paused")

    def test_nothing_happens_in_the_first_minutes_after_the_vm_started(self):
        vm = FakeSystem(started_ago=60)
        self.tick(vm, 0)
        self.assertEqual(self.tick(vm, 20 * MIN), "grace")
        self.assertEqual(vm.calls, [])

    def test_off_never_suspends(self):
        for conf in ({"AUTO_PAUSE": "no"}, {"SUSPEND_AFTER_MINUTES": "0"}):
            vm = FakeSystem()
            self.tick(vm, 0, **conf)
            self.assertEqual(self.tick(vm, 600 * MIN, **conf), "in-use")
            self.assertEqual(vm.calls, [])

    # --- resuming: no start/suspend loops

    def test_an_app_that_resumes_the_vm_gets_a_new_timer_and_a_grace_period(self):
        vm = FakeSystem()
        self.tick(vm, 0)
        self.tick(vm, 15 * MIN)                                  # suspended
        vm.state = "running"                                     # the launcher resumed it for an app
        self.assertEqual(self.tick(vm, 40 * MIN), "grace")
        self.assertIn("resumed", self.logs[-1])
        # the app's connection is not there yet: the timer starts, but nothing is done for 5 minutes
        self.assertEqual(self.tick(vm, 41 * MIN), "idle")
        self.assertEqual(self.tick(vm, 44 * MIN), "grace")
        self.assertEqual(self.tick(vm, 55 * MIN), "idle")
        self.assertEqual(self.tick(vm, 56 * MIN), "paused")       # only after a full timeout again
        self.assertEqual([c for c in vm.calls if c[0] == "start"], [("start", vm_idle.PAUSE_UNIT)] * 2)

    def test_a_vm_suspended_by_hand_counts_its_idle_time_from_then(self):
        vm = FakeSystem(state="paused")
        self.assertEqual(self.tick(vm, 100 * MIN, AUTO_SHUTDOWN="yes"), "still-paused")
        self.assertEqual(vm_idle.load_state(self.state)["idle_since"], 100 * MIN)

    def test_a_stopped_vm_clears_the_state(self):
        vm = FakeSystem()
        self.tick(vm, 0)
        vm.state = "stopped"
        self.assertEqual(self.tick(vm, MIN), "stopped")
        self.assertFalse(self.state.exists())

    def test_connections_that_cannot_be_counted_change_nothing(self):
        vm = FakeSystem(connections=None)
        self.assertEqual(self.tick(vm, 0), "unknown")
        self.assertEqual(self.tick(vm, 600 * MIN), "unknown")
        self.assertEqual(vm.calls, [])

    # --- shutdown

    def test_shutdown_is_off_by_default(self):
        vm = FakeSystem()
        self.tick(vm, 0)
        self.tick(vm, 15 * MIN)
        for minutes in (60, 120, 6000):
            self.assertEqual(self.tick(vm, minutes * MIN), "still-paused")
        self.assertNotIn(("start", vm_idle.STOP_UNIT), vm.calls)
        self.assertEqual(vm_idle.settings(vm_idle.DEFAULTS)["shutdown"], False)
        self.assertEqual(vm_idle.settings(vm_idle.DEFAULTS)["shutdown_minutes"], 60)

    def test_a_suspended_idle_vm_is_resumed_checked_and_shut_down_cleanly(self):
        vm = FakeSystem()
        self.tick(vm, 0, AUTO_SHUTDOWN="yes")
        self.tick(vm, 15 * MIN, AUTO_SHUTDOWN="yes")
        self.assertEqual(self.tick(vm, 59 * MIN, AUTO_SHUTDOWN="yes"), "still-paused")
        self.assertEqual(self.tick(vm, 60 * MIN, AUTO_SHUTDOWN="yes"), "shutdown")
        self.assertEqual(vm.calls[-2:], [("stop", vm_idle.PAUSE_UNIT), ("start", vm_idle.STOP_UNIT)])
        self.assertGreaterEqual(vm.slept, vm_idle.SETTLE_SECONDS)   # Windows catches up before its load is measured
        self.assertEqual(self.notices, ["paused", "shutdown"])
        self.assertFalse(self.state.exists())

    def test_a_running_idle_vm_is_shut_down_when_suspension_is_off(self):
        vm = FakeSystem()
        conf = {"AUTO_PAUSE": "no", "AUTO_SHUTDOWN": "yes", "SHUTDOWN_AFTER_MINUTES": "90"}
        self.tick(vm, 0, **conf)
        self.assertEqual(self.tick(vm, 89 * MIN, **conf), "idle")
        self.assertEqual(self.tick(vm, 90 * MIN, **conf), "shutdown")
        self.assertEqual(vm.calls, [("start", vm_idle.STOP_UNIT)])

    def test_never_shut_down_with_a_session_open(self):
        vm = FakeSystem(connections=2)
        conf = {"AUTO_SHUTDOWN": "yes", "SHUTDOWN_AFTER_MINUTES": "5"}
        for minutes in range(0, 600, 30):
            self.assertEqual(self.tick(vm, minutes * MIN, **conf), "in-use")
        self.assertEqual(vm.calls, [])

    def test_a_session_opened_while_resuming_for_the_shutdown_cancels_it(self):
        vm = FakeSystem()
        conf = {"AUTO_SHUTDOWN": "yes"}
        self.tick(vm, 0, **conf)
        self.tick(vm, 15 * MIN, **conf)
        original_stop = vm.stop

        def resume_and_connect(unit):
            vm.conns = 1                 # someone opened an app exactly then
            return original_stop(unit)

        vm.stop = resume_and_connect
        self.assertEqual(self.tick(vm, 60 * MIN, **conf), "in-use")
        self.assertNotIn(("start", vm_idle.STOP_UNIT), vm.calls)
        self.assertEqual(vm.state, "running")

    def test_a_busy_windows_is_not_shut_down_nor_suspended_and_asked_again_later(self):
        vm = FakeSystem(cpu=70.0)
        conf = {"AUTO_SHUTDOWN": "yes"}
        self.tick(vm, 0, **conf)
        self.tick(vm, 15 * MIN, **conf)
        self.assertEqual(self.tick(vm, 60 * MIN, **conf), "postponed")
        self.assertNotIn(("start", vm_idle.STOP_UNIT), vm.calls)
        self.assertEqual(vm.state, "running")                    # left running to finish its updates
        self.assertIn("postponed", self.notices)
        self.assertIn("busy", self.logs[-1])
        calls = len(vm.calls)
        self.assertEqual(self.tick(vm, 75 * MIN, **conf), "idle")  # neither suspended nor shut down meanwhile
        self.assertEqual(len(vm.calls), calls)
        vm.cpu = 3.0
        self.assertEqual(self.tick(vm, 90 * MIN, **conf), "shutdown")

    def test_an_unmeasurable_load_counts_as_busy(self):
        vm = FakeSystem(cpu=None)
        conf = {"AUTO_PAUSE": "no", "AUTO_SHUTDOWN": "yes"}
        self.tick(vm, 0, **conf)
        self.assertEqual(self.tick(vm, 60 * MIN, **conf), "postponed")
        self.assertNotIn(("start", vm_idle.STOP_UNIT), vm.calls)

    def test_a_failed_suspension_is_reported(self):
        vm = FakeSystem()
        vm.start = lambda unit: False
        self.tick(vm, 0)
        self.assertEqual(self.tick(vm, 15 * MIN), "failed")
        self.assertEqual(self.notices, [])

    # --- one check at a time, state files

    def test_only_one_check_runs_at_a_time(self):
        lock = Path(self.tmp.name) / "lock"
        with open(lock, "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            vm = FakeSystem()
            with mock.patch.object(vm_idle, "check") as check:
                self.assertEqual(vm_idle.run_check(lock_path=lock, system=vm), 0)
                check.assert_not_called()
        with mock.patch.object(vm_idle, "check", return_value="idle") as check, \
                mock.patch.object(vm_idle, "LEGACY_STATE", Path(self.tmp.name) / "legacy"):
            self.assertEqual(vm_idle.run_check(lock_path=lock), 0)
            check.assert_called_once()

    def test_the_12_state_file_is_still_read(self):
        self.state.write_text("1234\n")
        self.assertEqual(vm_idle.load_state(self.state), {"idle_since": 1234})
        self.assertEqual(vm_idle.idle_minutes(self.state, now=1234 + 7 * MIN), 7)


class Settings(unittest.TestCase):
    def test_configure_keeps_other_lines_and_enables_the_timer(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "windows-vm.conf"
            conf.write_text("# comment\nCONTAINER=windows\nSUSPEND_AFTER_MINUTES=15\n")
            calls = []
            run = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")
            got = vm_idle.configure(shutdown=True, shutdown_minutes=120, conf_path=conf, run=run)
            self.assertTrue(got["shutdown"])
            self.assertEqual(got["shutdown_minutes"], 120)
            text = conf.read_text()
            self.assertIn("# comment\nCONTAINER=windows\nSUSPEND_AFTER_MINUTES=15\n", text)
            self.assertIn("AUTO_SHUTDOWN=yes\n", text)
            self.assertIn("SHUTDOWN_AFTER_MINUTES=120\n", text)
            self.assertEqual(calls, [["systemctl", "enable", "--now", vm_idle.IDLE_TIMER]])
            # off keeps the timeout, so that "on" brings it back
            got = vm_idle.configure(pause=False, conf_path=conf, run=run)
            self.assertFalse(got["pause"])
            self.assertIn("SUSPEND_AFTER_MINUTES=15", conf.read_text())
            self.assertTrue(vm_idle.configure(pause=True, conf_path=conf, run=run)["pause"])

    def test_turning_on_after_the_12_way_off_uses_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "windows-vm.conf"
            conf.write_text("SUSPEND_AFTER_MINUTES=0\n")
            run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "", "")
            got = vm_idle.configure(pause=True, conf_path=conf, run=run)
            self.assertTrue(got["pause"])
            self.assertEqual(got["pause_minutes"], 15)

    def test_out_of_range_timeouts_are_refused_and_nothing_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "windows-vm.conf"
            conf.write_text("SUSPEND_AFTER_MINUTES=15\n")
            for kwargs in ({"pause_minutes": 0}, {"pause_minutes": 2000}, {"shutdown_minutes": 1},
                           {"shutdown_minutes": "x"}):
                with self.assertRaises(ValueError):
                    vm_idle.configure(conf_path=conf, run=None, **kwargs)
            self.assertEqual(conf.read_text(), "SUSPEND_AFTER_MINUTES=15\n")

    def test_safe_defaults_in_the_example_configuration(self):
        example = Path(__file__).resolve().parents[1] / "windows-vm" / "windows-vm.conf.example"
        cfg = vm_idle.settings(vm_idle.read_conf(example))
        self.assertTrue(cfg["pause"])
        self.assertEqual(cfg["pause_minutes"], 15)
        self.assertFalse(cfg["shutdown"])
        self.assertEqual(cfg["shutdown_minutes"], 60)

    def test_status_lines(self):
        vm = FakeSystem(state="paused")
        info = vm_idle.status(conf={"AUTO_SHUTDOWN": "yes", "SHUTDOWN_AFTER_MINUTES": "10"}, system=vm,
                              state_path=Path("/nonexistent/x"))
        text = "\n".join(vm_idle.status_lines(info))
        self.assertIn("state=paused", text)
        self.assertIn("auto_pause=on (15 min)", text)
        self.assertIn("auto_shutdown=on (10 min)", text)
        self.assertIn("idle_timer=active", text)
        self.assertIn("shut down without being suspended first", text)
        self.assertEqual(vm_idle.status(conf={}, system=FakeSystem(state="failed"))["state"], "failed")
        self.assertEqual(vm_idle.status(conf={}, system=FakeSystem(state="stopped"))["state"], "stopped")


class RdpReady(unittest.TestCase):
    def serve(self, reply):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)

        def answer():
            conn, _addr = server.accept()
            with conn:
                conn.recv(64)
                if reply:
                    conn.sendall(reply)
            server.close()

        threading.Thread(target=answer, daemon=True).start()
        return server.getsockname()[1]

    def test_a_connection_confirm_means_ready(self):
        port = self.serve(bytes.fromhex("0300001300d0000012340002000800010000 00".replace(" ", "")))
        self.assertTrue(vm_idle.rdp_ready("127.0.0.1", port))

    def test_an_open_port_that_closes_is_not_ready(self):
        # Docker's proxy accepts the connection while Windows is still booting, then closes it.
        port = self.serve(b"")
        self.assertFalse(vm_idle.rdp_ready("127.0.0.1", port))

    def test_nothing_listening_is_not_ready(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        self.assertFalse(vm_idle.rdp_ready("127.0.0.1", port, timeout=0.5))

    def test_wait_tells_once_when_it_takes_long_and_opens_when_ready(self):
        clock = iter(range(0, 1000, 2))
        answers = iter([False] * 40 + [True])
        slow = []
        self.assertTrue(vm_idle.wait_rdp("h", 1, timeout=240, slow_after=60, ready=lambda *a: next(answers),
                                         sleep=lambda s: None, clock=lambda: next(clock), on_slow=lambda: slow.append(1)))
        self.assertEqual(slow, [1])

    def test_wait_stops_when_the_vm_is_gone_or_after_the_timeout(self):
        self.assertFalse(vm_idle.wait_rdp("h", 1, ready=lambda *a: False, sleep=lambda s: None, alive=lambda: False))
        clock = iter(range(0, 1000, 5))
        self.assertFalse(vm_idle.wait_rdp("h", 1, timeout=20, ready=lambda *a: False, sleep=lambda s: None,
                                          clock=lambda: next(clock)))


class Notices(unittest.TestCase):
    def test_every_notice_has_a_text_and_an_italian_translation(self):
        import gettext
        import shutil
        if not shutil.which("msgfmt"):
            self.skipTest("gettext tooling unavailable")
        catalog = Path(__file__).resolve().parents[1] / "locale/it/LC_MESSAGES/omarchy-enterprise.po"
        with tempfile.TemporaryDirectory() as tmp:
            compiled = Path(tmp) / "c.mo"
            subprocess.run(["msgfmt", "--check", "-o", compiled, catalog], check=True)
            with compiled.open("rb") as stream:
                italian = gettext.GNUTranslations(stream)
        with mock.patch("oe.control_center.localization._", side_effect=lambda text: text):
            for kind in vm_idle.NOTICES:
                _title, text = vm_idle.notice_text(kind)
                self.assertNotEqual(italian.gettext(text), text, kind)
        self.assertTrue(italian.gettext("Starting Windows… The app opens as soon as Windows is ready.")
                        .startswith("Avvio di Windows…"))

    def test_root_shows_notices_only_to_signed_in_users(self):
        with tempfile.TemporaryDirectory() as tmp:
            for uid in ("1000", "120", "60001"):
                Path(tmp, uid).mkdir()
                Path(tmp, uid, "bus").touch()
            calls = []
            run = lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", "")
            account = mock.Mock(pw_name="user1", pw_dir="/home/user1")
            with mock.patch("shutil.which", return_value="/usr/bin/runuser"), \
                    mock.patch("pwd.getpwuid", return_value=account):
                told = vm_idle.notify_users("paused", run_root=tmp, run=run)
            self.assertEqual(told, [1000, 60001])
            self.assertEqual(calls[0][:4], ["/usr/bin/runuser", "-u", "user1", "--"])
            self.assertEqual(calls[0][-4:], ["/usr/bin/omarchy-enterprise", "vm", "notice", "paused"])
            self.assertIn(f"DBUS_SESSION_BUS_ADDRESS=unix:path={tmp}/1000/bus", calls[0])


class Diagnostics(unittest.TestCase):
    def test_host_diagnostics_show_the_on_demand_settings(self):
        from oe import diagnostics
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(diagnostics.windows_vm(root=root), {"configuration": "NOT CONFIGURED"})
            conf = root / "etc/omarchy-enterprise/windows-vm.conf"
            conf.parent.mkdir(parents=True)
            conf.write_text("AUTO_SHUTDOWN=yes\nSHUTDOWN_AFTER_MINUTES=90\n")
            got = diagnostics.windows_vm(root=root)
            self.assertEqual(got["auto_pause"], "ON (15 min)")
            self.assertEqual(got["auto_shutdown"], "ON (90 min)")
            self.assertEqual(got["state"], "NOT TESTED")

    def test_winapp_doctor_reports_state_shutdown_and_idle_time(self):
        import os
        import time
        from oe import winapp_doctor as d, windows_apps as wa
        with tempfile.TemporaryDirectory() as runtime:
            idle = Path(runtime, "idle.json")
            idle.write_text('{"idle_since": %d}' % (time.time() - 20 * MIN))
            states = {vm_idle.START_UNIT: "active", vm_idle.PAUSE_UNIT: "inactive", vm_idle.IDLE_TIMER: "active"}
            run = lambda args, **kw: subprocess.CompletedProcess(
                args, 0, stdout=states.get(args[2], "") + "\n") if args[0] == "systemctl" else \
                subprocess.CompletedProcess(args, 1, stdout="")
            conf = dict(d.DEFAULTS, AUTO_SHUTDOWN="yes", SHUTDOWN_AFTER_MINUTES="45")
            with mock.patch.object(wa, "tools", return_value={"vm": True, "freerdp": True}), \
                    mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(runtime, "k"))}):
                text = d.report(d.diagnose(run=run, env={"XDG_RUNTIME_DIR": runtime, "USER": "u", "HOME": runtime,
                                                         "DISPLAY": ":0"},
                                           conf=conf, port_open=lambda *a: True, which=lambda n: "/usr/bin/" + n,
                                           idle_state=idle, sys_root=Path(runtime)))
            self.assertIn("OK    VM: running", text)
            self.assertIn("OK    shutdown: Windows is shut down after 45 minutes", text)
            self.assertIn("INFO  idle: no active connections for 20 min (suspends at 15 min, shuts down at 45 min)", text)


class Cli(unittest.TestCase):
    def test_the_commands_exist(self):
        from oe.__main__ import parser
        p = parser()
        self.assertEqual(p.parse_args(["vm", "idle", "on", "--timeout", "20"]).timeout, 20)
        self.assertEqual(p.parse_args(["vm", "idle", "timeout", "30"]).minutes, 30)
        args = p.parse_args(["vm", "idle", "set", "--pause", "off", "--shutdown", "on", "--shutdown-timeout", "90"])
        self.assertEqual((args.pause, args.shutdown, args.shutdown_timeout), ("off", "on", 90))
        self.assertEqual(p.parse_args(["vm", "shutdown", "off"]).shutdown_action, "off")
        self.assertEqual(p.parse_args(["vm", "status"]).vm_action, "status")

    def test_changes_without_root_are_refused_outside_a_terminal(self):
        from oe import vm_cli
        from oe.__main__ import parser
        args = parser().parse_args(["vm", "idle", "off"])
        with mock.patch("os.geteuid", return_value=1000), mock.patch("sys.stdin") as stdin, \
                mock.patch.object(vm_idle, "configure") as configure, mock.patch("sys.stderr"):
            stdin.isatty.return_value = False
            self.assertEqual(vm_cli.main(args), 1)
            configure.assert_not_called()


class Units(unittest.TestCase):
    VM = Path(__file__).resolve().parents[1] / "windows-vm"

    def test_the_timer_runs_the_python_check_and_the_shutdown_waits_for_windows(self):
        script = (self.VM / "omarchy-enterprise-windows-idle").read_text()
        self.assertIn("exec /usr/bin/omarchy-enterprise vm idle check", script)
        stop = (self.VM / "omarchy-enterprise-windows-stop.service").read_text()
        self.assertIn("ExecStart=/usr/bin/docker stop -t ${SHUTDOWN_TIMEOUT} ${CONTAINER}", stop)
        self.assertIn("SHUTDOWN_TIMEOUT=300", stop)
        self.assertNotIn("docker kill", stop)


if __name__ == "__main__":
    unittest.main()
