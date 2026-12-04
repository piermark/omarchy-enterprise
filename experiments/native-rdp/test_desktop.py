# SPDX-License-Identifier: MIT
import contextlib
from configparser import ConfigParser
import errno
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, Mock, call, patch

import desktop


class DesktopLifecycleTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        for name in desktop.BINARIES:
            artifact = self.directory / name
            artifact.touch(mode=0o500)
        self.stderr = contextlib.redirect_stderr(io.StringIO())
        self.stderr.__enter__()
        self.addCleanup(self.stderr.__exit__, None, None, None)

    def plan(self):
        def cert(prefix):
            Path(prefix + ".pem").touch(mode=0o600)
            Path(prefix + ".key.pem").touch(mode=0o600)
        # Production main sets the private umask for the token.
        old = os.umask(0o077)
        try:
            with patch.object(desktop.runpy, "run_path", return_value={"certificate": cert}):
                desktop.prepare(self.directory)
        finally:
            os.umask(old)

    def test_prepare_and_owner_claim_end_with_clean_termination(self):
        self.plan()
        self.assertEqual(len((self.directory / "token").read_text()), 48)
        with patch.object(desktop, "supervise_run") as start:
            def attempt_reuse(*_):
                with self.assertRaises(FileExistsError):
                    desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
                self.assertTrue((self.directory / "token").is_file())
            start.side_effect = attempt_reuse
            desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        start.assert_called_once()
        self.assertTrue((self.directory / "claimed").is_dir())
        self.assertTrue(all(not (self.directory / name).exists() for name in desktop.SECRET_FILES))

    def test_failure_after_claim_removes_secrets_and_prevents_reuse(self):
        self.plan()
        with patch.object(desktop, "supervise_run", side_effect=TimeoutError) as start:
            with self.assertRaises(TimeoutError):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
            with self.assertRaises(FileExistsError):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        start.assert_called_once()
        self.assertTrue(all(not (self.directory / name).exists() for name in desktop.SECRET_FILES))

    def test_expired_preparation_fails_before_launch(self):
        self.plan()
        expired = time.time() - desktop.PREPARED_SECONDS - 1
        os.utime(self.directory / "prepared", (expired, expired))
        with patch.object(desktop, "supervise_run") as start:
            with self.assertRaisesRegex(RuntimeError, "expired"):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        start.assert_not_called()
        self.assertFalse((self.directory / "token").exists())

    def test_future_dated_preparation_fails_before_launch(self):
        self.plan()
        future = time.time() + desktop.PREPARED_SECONDS
        os.utime(self.directory / "prepared", (future, future))
        with patch.object(desktop, "supervise_run") as start:
            with self.assertRaisesRegex(RuntimeError, "expired"):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        start.assert_not_called()
        self.assertFalse((self.directory / "token").exists())

    def test_cleanup_continues_after_one_secret_fails_and_reports_failure(self):
        self.plan()
        unlink = Path.unlink

        def fail_on_token(path, **kwargs):
            if path.name == "token":
                raise PermissionError("fixture")
            return unlink(path, **kwargs)

        with patch.object(desktop, "supervise_run"), patch.object(Path, "unlink", fail_on_token):
            with self.assertRaises(PermissionError):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        self.assertTrue((self.directory / "token").is_file())
        self.assertFalse((self.directory / "server.key.pem").exists())
        self.assertFalse((self.directory / "server.pem").exists())
        lines = desktop.sys.stderr.getvalue().splitlines()
        self.assertEqual(lines[-3:], ["DESKTOP_SESSION=TERMINATING", "DESKTOP_SECRETS=FAILED",
                                      "DESKTOP_SESSION=FAILED"])

    def test_unsupported_geometry_does_not_consume_preparation(self):
        self.plan()
        with self.assertRaisesRegex(ValueError, "resolution"):
            desktop.serve(self.directory, Path("/lab/lib"), "0" * 64, resolution="1920x1080")
        self.assertFalse((self.directory / "claimed").exists())
        self.assertTrue((self.directory / "token").is_file())

    def test_secret_symlink_rejected_and_target_retained(self):
        self.plan()
        token = self.directory / "token"
        outside = self.directory / "fixture"
        token.rename(outside)
        token.symlink_to(outside)
        with patch.object(desktop, "supervise_run") as start:
            with self.assertRaisesRegex(ValueError, "artifact"):
                desktop.serve(self.directory, Path("/lab/lib"), "0" * 64)
        start.assert_not_called()
        self.assertFalse(token.is_symlink())
        self.assertTrue(outside.is_file())

    def test_prepare_certificate_failure_discards_partial_output(self):
        def fail(prefix):
            Path(prefix + ".pem").touch(mode=0o600)
            raise RuntimeError("fixture failure")
        with patch.object(desktop.runpy, "run_path", return_value={"certificate": fail}):
            with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                desktop.prepare(self.directory)
        self.assertEqual(set(path.name for path in self.directory.iterdir()), set(desktop.BINARIES))

    def test_second_preparation_cannot_overwrite_first_certificate(self):
        def cert(prefix):
            Path(prefix + ".pem").touch(mode=0o600)
            with self.assertRaises(FileExistsError):
                desktop.prepare(self.directory)
            self.assertTrue(Path(prefix + ".pem").exists())
            Path(prefix + ".key.pem").touch(mode=0o600)

        old = os.umask(0o077)
        try:
            with patch.object(desktop.runpy, "run_path", return_value={"certificate": cert}):
                desktop.prepare(self.directory)
                secret = (self.directory / "token").read_bytes()
                with self.assertRaisesRegex(ValueError, "fresh"):
                    desktop.prepare(self.directory)
                self.assertEqual((self.directory / "token").read_bytes(), secret)
        finally:
            os.umask(old)
        self.assertFalse((self.directory / "preparing").exists())

    def test_foreign_or_reopened_nonprivate_directory_rejected(self):
        owner = os.getuid()
        with patch.object(desktop.os, "getuid", return_value=owner + 1):
            with self.assertRaisesRegex(ValueError, "owned"):
                desktop.owned_directory(self.directory)
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "mode-0700"):
            desktop.owned_directory(self.directory)
        self.directory.chmod(0o700)
        self.assertEqual(desktop.owned_directory(self.directory), self.directory)


class BuildStagingTests(unittest.TestCase):
    def test_build_stages_three_private_executables_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            output = directory / "output"
            output.mkdir(mode=0o700)
            binaries = [directory / name for name in desktop.BINARIES]
            for path in binaries:
                path.write_text(path.name)
            desktop.stage_build(output, *binaries)
            self.assertEqual({path.name for path in output.iterdir()}, set(desktop.BINARIES))
            for path in binaries:
                artifact = desktop.owned_file(output / path.name, executable=True)
                self.assertEqual(artifact.read_text(), path.name)
            with self.assertRaisesRegex(ValueError, "empty"):
                desktop.stage_build(output, *binaries)

    def test_failed_publication_removes_only_files_from_its_own_stage(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            source = directory / "build"
            source.write_bytes(b"fixture")
            output = directory / "output"
            output.mkdir(mode=0o700)
            link = os.link

            def publish(staged, target):
                if target.name == "capture":
                    target.touch()
                link(staged, target)

            with patch.object(desktop.os, "link", side_effect=publish):
                with self.assertRaises(FileExistsError):
                    desktop.stage_build(output, source, source, source)
            self.assertEqual(list(output.iterdir()), [output / "capture"])


class DesktopProfileTests(unittest.TestCase):
    def test_workspace_is_opt_in_and_layout_matches_compositor_configuration(self):
        base = desktop.graphics_context()["CONFIG"]
        for layout in desktop.LAYOUTS:
            terminal = desktop.desktop_config(base, "terminal", layout)
            workspace = desktop.desktop_config(base, "workspace", layout)
            self.assertIn(f'kb_layout = "{layout}"', terminal)
            self.assertIn('mode = "1280x720@60"', terminal)
            self.assertNotIn("workspace-app.sh", terminal)
            self.assertTrue(workspace.startswith(terminal))
            self.assertIn("workspace-app.sh", workspace)

    def test_workspace_bar_requires_the_lab_output_and_full_width(self):
        layer = {"namespace": "oe-lab-workspace", "w": 1280, "h": 32}
        self.assertFalse(desktop.workspace_bar_mapped({"DP-1": {"levels": {"2": [layer]}}}))
        layers = {"OE-LAB": {"levels": {"0": [], "2": [layer]}}}
        self.assertTrue(desktop.workspace_bar_mapped(layers))
        layer["w"] = 1279
        self.assertFalse(desktop.workspace_bar_mapped(layers))
        layer["w"] = 1024
        self.assertTrue(desktop.workspace_bar_mapped(layers, 1024))

    def test_fixed_desktop_profiles_fit_existing_shm_file_limit(self):
        headless = desktop.graphics_context()
        config = ConfigParser()
        config.read_string(desktop.FOOT_CONFIG)
        self.assertEqual(config["main"]["font"], "Noto Sans Mono")
        self.assertEqual(config["tweak"]["max-shm-pool-size-mb"], "0")
        self.assertEqual(config["tweak"]["surface-bit-depth"], "8-bit")
        self.assertEqual(config["tweak"].getint("min-stride-alignment"), desktop.FOOT_STRIDE_ALIGNMENT)
        expected = {"1024x768": 3145728, "1280x720": 3686400}
        for resolution, size in desktop.DESKTOP_RESOLUTIONS.items():
            with self.subTest(resolution=resolution):
                self.assertEqual(desktop.desktop_shm_file_bytes(size), expected[resolution])
                self.assertLessEqual(desktop.desktop_shm_file_bytes(size), headless["LOG_LIMIT"])
                self.assertIn(f'mode = "{resolution}@60"', desktop.desktop_config(
                    headless["CONFIG"], "workspace", "us", resolution))
        with patch.object(desktop.os, "sysconf", return_value=4096):
            self.assertEqual(desktop.desktop_shm_file_bytes((65, 17)), 12288)
        for resolution in ("1600x900", "1920x1080", "2560x1440", "3840x2160"):
            width, height = map(int, resolution.split("x"))
            self.assertGreater(width * height * 4, headless["LOG_LIMIT"])
            with self.assertRaisesRegex(ValueError, "resolution"):
                desktop.desktop_config(headless["CONFIG"], "terminal", "us", resolution)

    def test_scrolling_pool_hits_hard_limit_and_fixed_buffers_fit(self):
        headless_path = desktop.SOURCE.parents[1] / "tools/headless-qualification.py"
        fixture = """
import os, resource, runpy, signal, sys
limits = runpy.run_path(sys.argv[1])
limits['apply_limits'](minimum_file_bytes=int(sys.argv[2]))
assert resource.getrlimit(resource.RLIMIT_FSIZE) == (4194304, 4194304)
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
fd = os.memfd_create('synthetic-wayland-shm')
os.ftruncate(fd, int(sys.argv[3]))
assert os.fstat(fd).st_size == int(sys.argv[3])
"""
        for size in desktop.DESKTOP_RESOLUTIONS.values():
            required = desktop.desktop_shm_file_bytes(size)
            for pool, expected in ((512 * 1024**2, -signal.SIGXFSZ), (required, 0)):
                with self.subTest(size=size, pool=pool):
                    result = subprocess.run([sys.executable, "-IB", "-c", fixture, str(headless_path),
                                             str(required), str(pool)], capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, expected, result.stderr)


class DesktopGraphicsStartupTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        stderr = contextlib.redirect_stderr(io.StringIO())
        stderr.__enter__()
        self.addCleanup(stderr.__exit__, None, None, None)

    def test_app_diagnostics_discards_content_and_drains_overflow(self):
        sample = b"synthetic-private-output\n" * 4096
        with desktop.app_diagnostic("terminal") as stderr:
            self.assertEqual(stderr.write(sample), len(sample))
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(desktop.sys.stderr.getvalue(),
                         f"DESKTOP_APP_DIAGNOSTIC=terminal,{desktop.APP_DIAGNOSTIC_BYTES},LIMIT_REACHED\n")

    def test_graphics_worker_checks_terminal_mapping_and_transfers_owned_fds(self):
        lab = self.directory
        runtime = lab / "runtime"
        runtime.mkdir(mode=0o700)
        socket_path = runtime / "wayland-oe-lab"
        (lab / "metadata.json").write_text(json.dumps({
            "profile": "terminal", "layout": "it", "resolution": "1024x768", "discovery_minor": 128,
            "frame_fd": 10, "input_fd": 11,
        }))
        monitor = {"name": "OE-LAB", "width": 1024, "height": 768, "x": 0, "y": 0,
                   "scale": 1, "transform": 0}
        wrong_size = {"class": desktop.APP_ID, "mapped": True, "size": [800, 600]}
        unmapped = {"class": desktop.APP_ID, "mapped": False, "size": [1024, 768]}
        unrelated = {**unmapped, "class": "fixture", "mapped": True}
        mapped = {**unmapped, "mapped": True}
        clients = iter(([unmapped, unrelated, wrong_size], [mapped]))
        launches = {}
        reaped = []

        @contextlib.contextmanager
        def process(args, **opts):
            key = opts["cleanup_stage"]
            child = Mock(pid=42, returncode=0)
            launches[key] = (child, args, opts)
            yield child
            reaped.append(key)

        def command(args, **_):
            if args[0] == "/usr/bin/Hyprland":
                output = b"Hyprland 0.56.2 fixture" if "--version" in args else b""
            elif args[-2:] == ["-j", "monitors"]:
                output = json.dumps([] if not created.called else [monitor]).encode()
            elif args[-2:] == ["-j", "clients"]:
                output = json.dumps(next(clients)).encode()
            else:
                if args[-4:] == ["output", "create", "headless", "OE-LAB"]:
                    created()
                output = b"ok\n"
            return subprocess.CompletedProcess(args, 0, stdout=output)

        def wait_for(_child, predicate, label, *, application):
            self.assertIn(application, ("compositor", "terminal"))
            ready = predicate()
            if label == "Desktop terminal":
                self.assertFalse(ready)
                ready = predicate()
            self.assertTrue(ready)
            return ready

        created = Mock()
        headless = desktop.graphics_context()
        headless.update(RUNTIME=runtime, SOCKET=socket_path, owned_process=process, run_command=Mock(side_effect=command),
                        wait_for=wait_for, control_socket=lambda: runtime / "hypr" / "instance" / ".socket.sock",
                        compositor_environment=Mock(return_value={}), validate_boundary=Mock(),
                        qualify_render_node=Mock(), verify_private_resolution=Mock(), verify_renderer=Mock(),
                        validate_network=Mock(), apply_limits=Mock())
        listener, capture_wayland, input_wayland = [MagicMock() for _ in range(3)]
        for fd, channel in zip((6, 12, 13), (listener, capture_wayland, input_wayland), strict=True):
            channel.__enter__.return_value = channel
            channel.fileno.return_value = fd
        with patch.object(desktop, "LAB", lab), patch.object(desktop, "graphics_context", return_value=headless), \
                patch.object(desktop.socket, "socket", return_value=listener), \
                patch.object(desktop, "verify_wayland_socket") as verify, \
                patch.object(desktop, "connect_wayland", side_effect=[capture_wayland, input_wayland]), \
                patch.object(desktop.os, "close") as close, \
                patch.object(desktop, "wait_for_graphics_exit") as finish, \
                patch.object(desktop, "verify_wayland_shutdown") as shutdown:
            desktop.graphics_worker()
        headless["apply_limits"].assert_called_once_with(minimum_file_bytes=3145728)
        verify.assert_called_once_with(socket_path)
        shutdown.assert_called_once_with(socket_path)
        listener.close.assert_called_once()
        headless["run_command"].assert_any_call(["/usr/bin/foot", "--check-config", "-c", str(lab / "foot.ini")],
                                                 env=launches["desktop_terminal_exit"][2]["env"], capture_output=True)
        terminal, args, opts = launches["desktop_terminal_exit"]
        self.assertEqual(args[:3], ["/usr/bin/foot", "-c", str(lab / "foot.ini")])
        self.assertIn("-F", args)
        self.assertEqual(args[-5:], ["/usr/bin/bash", "--noprofile", "--rcfile", "/lab/terminal.rc", "-i"])
        self.assertEqual(opts["env"]["FONTCONFIG_FILE"], "/lab/fonts.conf")
        self.assertEqual(opts["env"]["WAYLAND_DISPLAY"], socket_path.name)
        self.assertTrue(opts["stderr"].closed)
        compositor, _, compositor_opts = launches["desktop_compositor_exit"]
        self.assertEqual(compositor_opts["pass_fds"], (6,))
        capture, args, opts = launches["desktop_capture_exit"]
        self.assertEqual(args, ["/lab/capture", "10", "--desktop", "12", "1024x768"])
        self.assertEqual(opts["pass_fds"], (10, 12))
        inputs, args, opts = launches["desktop_input_exit"]
        self.assertEqual(args, ["/lab/input", "11", "13", "it", "1024x768"])
        self.assertEqual(opts["pass_fds"], (11, 13))
        self.assertEqual(close.call_args_list, [call(10), call(11)])
        self.assertEqual(finish.call_args.args[:3], (compositor, terminal, [capture, inputs]))
        self.assertEqual(reaped, ["desktop_input_exit", "desktop_capture_exit", "desktop_terminal_exit",
                                 "desktop_compositor_exit"])
        stages = [line.partition("=")[2] for line in desktop.sys.stderr.getvalue().splitlines()
                  if line.startswith("DESKTOP_STAGE=")]
        self.assertIn("DESKTOP_SHM_REQUIRED_BYTES=3145728\n", desktop.sys.stderr.getvalue())
        self.assertEqual(stages, ["COMPOSITOR_STARTUP", "COMPOSITOR_READY", "TERMINAL_CONFIG", "TERMINAL_MAP",
                                  "TERMINAL_MAPPED", "GRAPHICS_ENDPOINTS", "CAPTURE_STARTUP", "INPUT_STARTUP"])


class DesktopTransportTests(unittest.TestCase):
    def test_wayland_socket_requires_owned_private_socket(self):
        path = Mock()
        info = path.lstat.return_value
        info.st_uid, info.st_mode = os.getuid(), stat.S_IFSOCK | 0o700
        desktop.verify_wayland_socket(path)
        for mode, uid in ((stat.S_IFLNK | 0o700, os.getuid()), (stat.S_IFSOCK | 0o755, os.getuid()),
                          (stat.S_IFSOCK | 0o700, os.getuid() + 1)):
            info.st_mode, info.st_uid = mode, uid
            with self.assertRaisesRegex(RuntimeError, "socket ownership or mode"):
                desktop.verify_wayland_socket(path)

    def test_wayland_shutdown_requires_absent_or_refused_socket(self):
        with patch.object(desktop.socket, "socket") as socket:
            probe = socket.return_value.__enter__.return_value
            for result in (errno.ENOENT, errno.ECONNREFUSED):
                probe.connect_ex.return_value = result
                desktop.verify_wayland_shutdown(Path("/lab/runtime/wayland-oe-lab"))
            for result in (0, errno.EPERM, errno.ETIMEDOUT):
                probe.connect_ex.return_value = result
                with self.assertRaisesRegex(RuntimeError, "socket shutdown"):
                    desktop.verify_wayland_shutdown(Path("/lab/runtime/wayland-oe-lab"))

    def test_graphics_half_close_requires_both_endpoints_to_stop(self):
        running = Mock()
        running.poll.return_value = None
        stopped_input = Mock()
        stopped_input.poll.return_value = 0
        with patch.object(desktop.time, "monotonic", side_effect=[9, 10, 13, 13]), \
                patch.object(desktop.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "endpoint stopped"):
                desktop.wait_for_graphics_exit(running, running, (running, stopped_input), 20)
        capture = Mock()
        capture.poll.side_effect = [None, 0]
        with patch.object(desktop.time, "monotonic", side_effect=[9, 10, 11]), \
                patch.object(desktop.time, "sleep"):
            desktop.wait_for_graphics_exit(running, running, (capture, stopped_input), 20)

    def test_required_application_exit_before_channel_close_is_unexpected(self):
        running = Mock()
        running.poll.return_value = None
        terminal = Mock()
        terminal.poll.return_value = 0
        with contextlib.redirect_stderr(io.StringIO()) as evidence:
            with self.assertRaisesRegex(RuntimeError, "application or compositor exited"):
                desktop.wait_for_graphics_exit(running, terminal, (running, running), time.monotonic() + 1)
        self.assertRegex(evidence.getvalue(), r"^DESKTOP_GRAPHICS_LIFECYCLE=terminal,UNEXPECTED_EXIT,\d+\n$")

    def test_protocol_failure_unwinds_graphics_and_all_socket_ends(self):
        frame, frame_child, inputs, input_child = (MagicMock() for _ in range(4))
        ends = (frame, frame_child, inputs, input_child)
        for index, channel in enumerate(ends, 3):
            channel.__enter__.return_value = channel
            channel.fileno.return_value = index
        graphics = Mock()
        protocol = Mock(returncode=1)
        protocol.poll.return_value = 1
        unwound = []

        def launch_graphics(stack, _directory, _library, _digest, frame_fd, input_fd, profile, layout, resolution):
            self.assertEqual((frame_fd, input_fd), (4, 6))
            self.assertEqual((profile, layout, resolution), ("terminal", "us", "1024x768"))
            stack.callback(unwound.append, "graphics")
            return graphics

        @contextlib.contextmanager
        def launch_protocol(_command, *, pass_fds, stdin, cleanup_stage, cleanup_stream):
            self.assertEqual(pass_fds, (3, 5))
            self.assertIsNone(stdin)
            self.assertEqual(cleanup_stage, "desktop_protocol_exit")
            self.assertIs(cleanup_stream, desktop.sys.stderr)
            try:
                yield protocol
            finally:
                unwound.append("protocol")

        with patch.object(desktop.socket, "socketpair", side_effect=[ends[:2], ends[2:]]), \
                patch.object(desktop, "stage_graphics", side_effect=launch_graphics), \
                patch.object(desktop, "wait_ready") as ready, \
                patch.object(desktop, "graphics_context", return_value={"owned_process": launch_protocol}), \
                patch.object(desktop, "protocol_command", return_value=["fixture"]) as command:
            with self.assertRaisesRegex(RuntimeError, "protocol namespace failed"):
                desktop.supervise_run(Path("/fixture"), Path("/library"), "0" * 64, "terminal", "us", "1024x768")
        command.assert_called_once_with(Path("/fixture"), (3, 5), "1024x768")
        self.assertEqual(ready.call_args.args[:2], (graphics, (frame, inputs)))
        self.assertEqual(unwound, ["protocol", "graphics"])
        for channel in ends:
            channel.close.assert_called_once()
            channel.__exit__.assert_called_once()

    def test_graphics_readiness_failure_cannot_create_protocol_namespace(self):
        sockets = [MagicMock() for _ in range(4)]
        for channel in sockets:
            channel.__enter__.return_value = channel
        with patch.object(desktop.socket, "socketpair", side_effect=[sockets[:2], sockets[2:]]), \
                patch.object(desktop, "stage_graphics"), \
                patch.object(desktop, "wait_ready", side_effect=TimeoutError), \
                patch.object(desktop, "protocol_command") as launch:
            with self.assertRaises(TimeoutError):
                desktop.supervise_run(Path("/fixture"), Path("/library"), "0" * 64, "terminal", "us")
        launch.assert_not_called()
        for channel in sockets:
            channel.__exit__.assert_called_once()

    def test_readiness_waits_for_both_endpoint_markers(self):
        graphics, frame, inputs = Mock(), Mock(), Mock()
        graphics.poll.return_value = None
        frame.recv.return_value = inputs.recv.return_value = b"P"
        ready = Mock()
        with patch.object(desktop.select, "select", side_effect=[([frame], [], []), ([inputs], [], [])]):
            desktop.wait_ready(graphics, (frame, inputs), time.monotonic() + 1, on_ready=ready)
        frame.recv.assert_called_once_with(1)
        inputs.recv.assert_called_once_with(1)
        self.assertEqual(ready.call_args_list, [call(frame), call(inputs)])

    def test_readiness_rejects_bad_marker_exit_and_deadline(self):
        graphics, frame, inputs = Mock(), Mock(), Mock()
        graphics.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            desktop.wait_ready(graphics, (frame, inputs), time.monotonic() + 1)
        graphics.poll.return_value = None
        with self.assertRaises(TimeoutError):
            desktop.wait_ready(graphics, (frame, inputs), time.monotonic() - 1)
        frame.recv.return_value = b""
        with patch.object(desktop.select, "select", return_value=([frame], [], [])):
            for marker, category in ((b"", "CHANNEL_CLOSED"), (b"X", "INVALID_MARKER")):
                frame.recv.return_value = marker
                with contextlib.redirect_stderr(io.StringIO()) as evidence:
                    with self.assertRaisesRegex(RuntimeError, "marker"):
                        desktop.wait_ready(graphics, (frame, inputs), time.monotonic() + 1, stage="graphics")
                self.assertRegex(evidence.getvalue(), rf"^DESKTOP_READINESS=graphics,{category},\d+\n$")

    def test_readiness_marker_does_not_hide_immediate_worker_exit(self):
        child, frame = Mock(), Mock()
        child.poll.side_effect = [None, 0]
        frame.recv.return_value = b"P"
        with patch.object(desktop.select, "select", return_value=([frame], [], [])), \
                contextlib.redirect_stderr(io.StringIO()) as evidence:
            with self.assertRaisesRegex(RuntimeError, "stopped during readiness"):
                desktop.wait_ready(child, (frame,), time.monotonic() + 1)
        self.assertIn("UNEXPECTED_WORKER_EXIT", evidence.getvalue())
        self.assertNotIn(",READY", evidence.getvalue())

    def test_protocol_setup_failure_never_exposes_windows_readiness(self):
        frame, inputs, listener, proxy, accepted, ready, ready_child = [MagicMock() for _ in range(7)]
        for channel in (frame, inputs, listener, proxy, accepted, ready, ready_child):
            channel.__enter__.return_value = channel
        accepted.fileno.return_value = 7
        ready_child.fileno.return_value = 9
        accepted.getsockname.return_value = desktop.ENDPOINT
        listener.accept.return_value = (accepted, ("127.0.0.1", 32768))
        qualify = {name: Mock() for name in ("verify_boundary", "limit_worker", "validate_stream_socket", "reap")}
        child = Mock(returncode=-signal.SIGKILL)
        child.poll.return_value = None
        with patch.object(desktop.runpy, "run_path", return_value=qualify), \
                patch.object(desktop.socket, "socket", side_effect=[frame, inputs, listener, proxy]), \
                patch.object(desktop.socket, "socketpair", return_value=(ready, ready_child)), \
                patch.object(desktop.subprocess, "Popen", return_value=child) as start, \
                patch.object(desktop, "wait_ready", side_effect=TimeoutError) as wait, \
                patch.object(desktop.os, "write") as publish, patch.object(desktop, "relay") as relay, \
                contextlib.redirect_stderr(io.StringIO()) as evidence:
            with self.assertRaises(TimeoutError):
                desktop.protocol_worker(4, 5, ("fixture",), "1024x768")
        self.assertEqual(start.call_args.kwargs["pass_fds"], (7, 4, 5, 9))
        self.assertEqual(start.call_args.kwargs["env"]["OE_DESKTOP_READY_FD"], "9")
        self.assertEqual(start.call_args.kwargs["env"]["OE_RESOLUTION"], "1024x768")
        self.assertEqual(wait.call_args.args[:2], (child, (ready,)))
        publish.assert_not_called()
        relay.assert_not_called()
        qualify["reap"].assert_called_once_with(child)
        stage_line, exit_line, channels_line = evidence.getvalue().splitlines()
        self.assertEqual(stage_line, "DESKTOP_STAGE=RDP_SETUP")
        exit_event = json.loads(exit_line)
        self.assertGreaterEqual(exit_event.pop("elapsed_ms"), 0)
        self.assertEqual(exit_event, {
            "stage": "desktop_server_exit", "status": "REAPED", "exit_code": -signal.SIGKILL,
            "signal": "SIGKILL", "cleanup": "SUPERVISOR_REAP",
        })
        self.assertEqual(channels_line, "DESKTOP_PROTOCOL_CHANNELS=SHUTDOWN_REQUESTED")
        frame.shutdown.assert_called_once_with(desktop.socket.SHUT_RDWR)
        inputs.shutdown.assert_called_once_with(desktop.socket.SHUT_WR)

    def test_transport_handles_partial_io_and_half_close(self):
        channel = Mock()
        channel.send.side_effect = [1, 2]
        channel.recv.side_effect = [b"\x00\xffz", b""]
        read_fd, write_fd = 20, 21
        ready = [
            ([read_fd], [], []), ([], [channel], []), ([], [channel], []),
            ([read_fd], [], []), ([channel], [], []), ([], [write_fd], []),
            ([], [write_fd], []), ([channel], [], []),
        ]
        with patch.object(desktop.select, "select", side_effect=ready), \
                patch.object(desktop.os, "set_blocking"), \
                patch.object(desktop.os, "read", side_effect=[b"abc", b""]), \
                patch.object(desktop.os, "write", side_effect=[2, 1]) as write:
            desktop.relay(channel, read_fd, write_fd, time.monotonic() + 1)
        self.assertEqual([call.args for call in channel.send.call_args_list], [(b"abc",), (b"bc",)])
        self.assertEqual([call.args for call in write.call_args_list], [(write_fd, b"\x00\xffz"), (write_fd, b"z")])
        first, rest = (call.args[0] for call in channel.send.call_args_list)
        self.assertIs(first.obj, rest.obj)
        first, rest = (call.args[1] for call in write.call_args_list)
        self.assertIs(first.obj, rest.obj)
        channel.shutdown.assert_called_once_with(desktop.socket.SHUT_WR)

    def test_expired_transport_never_attempts_io(self):
        with patch.object(desktop.os, "set_blocking"), patch.object(desktop.select, "select") as wait:
            with self.assertRaises(TimeoutError):
                desktop.relay(Mock(), 20, 21, time.monotonic() - 1)
        wait.assert_not_called()

    def test_relay_drains_final_output_after_peer_stops_reading(self):
        channel = Mock()
        channel.send.side_effect = BrokenPipeError
        channel.recv.side_effect = [b"synthetic-reply", b""]
        ready = [([20], [], []), ([channel], [channel], []), ([], [21], []), ([channel], [], [])]
        with patch.object(desktop.select, "select", side_effect=ready), \
                patch.object(desktop.os, "set_blocking"), \
                patch.object(desktop.os, "read", return_value=b"synthetic-request"), \
                patch.object(desktop.os, "write", return_value=15) as output, \
                contextlib.redirect_stderr(io.StringIO()) as evidence:
            desktop.relay(channel, 20, 21, time.monotonic() + 1)
        output.assert_called_once_with(21, b"synthetic-reply")
        self.assertIn("private,PEER_INPUT_CLOSED", evidence.getvalue())
        self.assertIn("private,OUTPUT_DRAINED", evidence.getvalue())
        self.assertNotIn("synthetic", evidence.getvalue())

    def test_namespace_invocation_has_private_network_and_only_required_binds(self):
        command = desktop.protocol_command(Path("/tmp/fixture"), (3, 4), "1024x768")
        start = command.index("--protocol-worker")
        self.assertEqual(command[start:start + 4], ["--protocol-worker", "3", "4", "1024x768"])
        for flag in ("--unshare-user", "--unshare-net", "--unshare-pid", "--die-with-parent", "--clearenv"):
            self.assertIn(flag, command)
        for path in ("/dev/input", "/dev/dri", "/run/user", "/home"):
            self.assertNotIn(path, command)
        self.assertNotIn("--share-net", command)
        self.assertIn("/lab/server.key.pem", command)
