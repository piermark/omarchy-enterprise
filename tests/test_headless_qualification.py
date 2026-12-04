# SPDX-License-Identifier: MIT
"""Offline checks for the opt-in headless lab harness."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location(
    "headless_qualification", Path(__file__).resolve().parents[1] / "tools/headless-qualification.py")
lab = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lab)

SHM_PROBE = r"""
#define main run_wayland_fixture
#include "headless-surface.c"
#undef main
#include <stdarg.h>

static int pool_handle, buffer_handle, calls;
static bool challenge;

struct wl_proxy *__wrap_wl_proxy_marshal_flags(struct wl_proxy *proxy, uint32_t opcode,
        const struct wl_interface *interface, uint32_t version, uint32_t flags, ...)
{
    (void)proxy;
    (void)opcode;
    (void)version;
    (void)flags;
    ++calls;
    va_list args;
    va_start(args, flags);
    struct wl_proxy *result = NULL;
    if (interface == &wl_shm_pool_interface) {
        (void)va_arg(args, void *);
        int fd = va_arg(args, int);
        int length = va_arg(args, int);
        if (length != 320 * 240 * 4)
            abort();
        const uint8_t *pixels = mmap(NULL, length, PROT_READ, MAP_SHARED, fd, 0);
        const uint8_t colors[][4][4] = {
            {{0, 0, 255, 255}, {0, 255, 0, 255}, {255, 0, 0, 255}, {255, 255, 255, 255}},
            {{255, 0, 0, 255}, {255, 255, 255, 255}, {0, 255, 0, 255}, {0, 0, 255, 255}},
        };
        if (pixels == MAP_FAILED)
            abort();
        for (int y = 0; y < 240; ++y)
            for (int x = 0; x < 320; ++x)
                if (memcmp(pixels + y * 1280 + x * 4, colors[challenge][(y >= 120) * 2 + (x >= 160)], 4))
                    abort();
        munmap((void *)pixels, length);
        result = (struct wl_proxy *)&pool_handle;
    } else if (interface == &wl_buffer_interface) {
        (void)va_arg(args, void *);
        int offset = va_arg(args, int);
        int width = va_arg(args, int);
        int height = va_arg(args, int);
        int stride = va_arg(args, int);
        uint32_t format = va_arg(args, uint32_t);
        if (offset != 0 || width != 320 || height != 240 || stride != 1280 ||
            format != WL_SHM_FORMAT_XRGB8888)
            abort();
        result = (struct wl_proxy *)&buffer_handle;
    }
    va_end(args);
    return result;
}

uint32_t __wrap_wl_proxy_get_version(struct wl_proxy *proxy)
{
    (void)proxy;
    return 1;
}

int main(void)
{
    if ((void *)paint(NULL, false) != &buffer_handle || calls != 3)
        return EXIT_FAILURE;
    challenge = true;
    return (void *)paint(NULL, true) == &buffer_handle && calls == 6 ? EXIT_SUCCESS : EXIT_FAILURE;
}
"""


def quadrant_ppm():
    width, height = lab.SIZE
    top = b"\xff\x00\x00" * (width // 2) + b"\x00\xff\x00" * (width // 2)
    bottom = b"\x00\x00\xff" * (width // 2) + b"\xff\xff\xff" * (width // 2)
    return f"P6\n{width} {height}\n255\n".encode() + top * (height // 2) + bottom * (height // 2)


class HeadlessQualificationTests(unittest.TestCase):
    def test_interactive_shm_must_fit_the_inherited_file_limit(self):
        frame_bytes = 1280 * 720 * 4
        limits = lab.resource

        def inherited(kind):
            return (0, frame_bytes - 1 if kind == limits.RLIMIT_FSIZE else limits.RLIM_INFINITY)

        with patch.object(limits, "getrlimit", side_effect=inherited), patch.object(limits, "setrlimit") as set_limit:
            with self.assertRaisesRegex(lab.QualificationError, "Inherited file limit"):
                lab.apply_limits(minimum_file_bytes=frame_bytes)
            self.assertTrue(all(call.args[0] != limits.RLIMIT_FSIZE for call in set_limit.call_args_list))

        with (patch.object(limits, "getrlimit", return_value=(0, limits.RLIM_INFINITY)),
              patch.object(limits, "setrlimit") as set_limit):
            lab.apply_limits(minimum_file_bytes=frame_bytes)
            set_limit.assert_any_call(limits.RLIMIT_FSIZE, (lab.LOG_LIMIT, lab.LOG_LIMIT))

    def test_fixed_config_rejects_autostart_and_xwayland(self):
        with tempfile.TemporaryDirectory() as name:
            config = Path(name) / "hyprland.lua"
            config.write_text(lab.CONFIG)
            lab.validate_config(config)
            for value in (lab.CONFIG + 'hl.on("hyprland.start", function() hl.exec_cmd("external") end)\n',
                          lab.CONFIG.replace("xwayland = { enabled = false }", "xwayland = { enabled = true }")):
                config.write_text(value)
                with self.assertRaisesRegex(lab.QualificationError, "fixed lab profile"):
                    lab.validate_config(config)

    def test_supervisor_stages_fixed_lua_profile(self):
        with tempfile.TemporaryDirectory() as name:
            scratch = Path(name)
            with patch.object(lab, "network_filter", return_value=self.fake_filter()), (
                patch.object(lab.subprocess, "run", return_value=subprocess.CompletedProcess([], 0))
            ), redirect_stdout(io.StringIO()):
                self.assertEqual(lab.supervise(scratch, "software"), 2)
            self.assertEqual(list(scratch.glob("hyprland.*")), [scratch / "hyprland.lua"])
            config = (scratch / "hyprland.lua").read_text()
            self.assertEqual(config, lab.CONFIG)
            self.assertIn('hl.monitor({\n    output = "OE-LAB",\n    mode = "320x240@60",\n'
                          '    position = "0x0",\n    scale = 1,\n    transform = 0,\n})', config)
            self.assertIn("hl.config({\n    xwayland = { enabled = false },", config)

    def test_verification_and_direct_launch_select_same_lua_profile(self):
        with tempfile.TemporaryDirectory() as name:
            scratch = Path(name)
            runtime = scratch / "runtime"
            runtime.mkdir()
            config = scratch / "hyprland.lua"
            config.write_text(lab.CONFIG)
            protocol = scratch / "xdg-shell.xml"
            protocol.touch()
            with (
                patch.object(lab, "LAB", scratch),
                patch.object(lab, "RUNTIME", runtime),
                patch.object(lab, "SOCKET") as socket_path,
                patch.object(lab.socket, "socket") as socket_factory,
                patch.object(lab, "SCANNER_XML", protocol),
                patch.object(lab.os, "access", return_value=True),
                patch.object(lab, "build_fixture"),
                patch.object(lab, "run_command") as verify,
                patch.object(lab, "owned_process",
                             side_effect=lab.QualificationError("launch intercepted")) as launch,
                redirect_stdout(io.StringIO()),
            ):
                socket_path.name = "wayland-oe-lab"
                socket_path.stat.return_value = SimpleNamespace(st_uid=os.getuid(), st_mode=stat.S_IFSOCK)
                socket_factory.return_value.__enter__.return_value.fileno.return_value = 23
                with self.assertRaisesRegex(lab.QualificationError, "launch intercepted"):
                    lab.qualify({"mode": "software", "gpu": False})
            verify.assert_called_once_with(
                ["/usr/bin/Hyprland", "--verify-config", "--config", str(config)],
                capture_output=True, env=None)
            self.assertEqual(launch.call_args.kwargs["pass_fds"], (23,))
            self.assertEqual(launch.call_args.args[0],
                             ["/usr/bin/Hyprland", "--config", str(config), "--socket",
                              "wayland-oe-lab", "--wayland-fd", "23"])
            self.assertEqual(launch.call_args.kwargs["stdout"].name, str(runtime / "compositor.stdout.log"))
            self.assertEqual(launch.call_args.kwargs["stderr"], subprocess.STDOUT)

    def test_config_enables_both_log_sinks(self):
        self.assertIn("debug = { disable_logs = false, enable_stdout_logs = true },", lab.CONFIG)

    def test_config_suppresses_only_the_added_watchdog_warning(self):
        self.assertIn("misc = {\n        disable_hyprland_logo = true,\n"
                      "        disable_splash_rendering = true,\n"
                      "        disable_watchdog_warning = true,\n    },", lab.CONFIG)

    def test_config_hides_synthetic_cursor(self):
        self.assertIn("cursor = { invisible = true },", lab.CONFIG)

    def test_trace_is_scoped_to_compositor_launch(self):
        with patch.dict(os.environ, lab.ENV, clear=True):
            self.assertEqual(lab.compositor_environment(), dict(lab.ENV, AQ_TRACE="1"))
            self.assertNotIn("AQ_TRACE", os.environ)
            self.assertNotIn("AQ_TRACE", lab.sandbox(Path("/tmp/lab"), False))

    def test_log_collection_is_bounded_and_preserves_first_fatal(self):
        with tempfile.TemporaryDirectory() as name:
            runtime = Path(name)
            log = runtime / "compositor.stdout.log"
            log.touch(mode=0o600)
            log.write_bytes(
                b"\x1b[31m[CRIT from aquamarine ]: Cannot open backend: no allocator available "
                b"/home/private/person\x00\x1b[0m\n"
                b"[CRIT] CBackend::create() failed!\n"
                + b"GBM allocator: " + b"a" * 400 + b"\n" + b"x" * 512)
            output = io.StringIO()
            with patch.object(lab, "LOG_LIMIT", 640), redirect_stdout(output):
                lab.collect_logs(runtime)
            entry = json.loads(output.getvalue())
            self.assertTrue(entry["scan_limit_reached"])
            self.assertEqual(entry["bytes_read"], 640)
            self.assertEqual(entry["first_fatal"],
                             "[CRIT from aquamarine ]: Cannot open backend: no allocator available "
                             "<private-path>")
            self.assertEqual(len(entry["backend_evidence"]["gbm_allocator"][-1]),
                             lab.LOG_LINE_LIMIT)
            self.assertNotIn("private/person", output.getvalue())
            self.assertEqual(entry["backend_evidence"]["egl"], [])

    def test_private_runtime_logs_reject_links_permissions_and_wrong_owner(self):
        with tempfile.TemporaryDirectory() as name:
            runtime = Path(name)
            hypr = runtime / "hypr"
            hypr.mkdir(mode=0o700)
            instance = hypr / "test"
            instance.mkdir(mode=0o700)
            log = instance / "hyprland.log"
            log.touch(mode=0o600)
            log.write_bytes(b"[DEBUG] EGL initialized\n")
            parts = ("hypr", "test", "hyprland.log")
            self.assertIn(b"EGL initialized", lab.private_log(runtime, *parts)[0])
            output = io.StringIO()
            with redirect_stdout(output):
                lab.collect_logs(runtime)
            self.assertEqual(json.loads(output.getvalue())["source"], "hyprland")
            with patch.object(lab.os, "getuid", return_value=os.getuid() + 1):
                with self.assertRaises(lab.QualificationError):
                    lab.private_log(runtime, *parts)
            log.chmod(0o644)
            with self.assertRaises(lab.QualificationError):
                lab.private_log(runtime, *parts)
            log.chmod(0o600)
            (instance / "hardlink").hardlink_to(log)
            with self.assertRaises(lab.QualificationError):
                lab.private_log(runtime, *parts)
            (hypr / "alias").symlink_to(instance, target_is_directory=True)
            with self.assertRaises(OSError):
                lab.private_log(runtime, "hypr", "alias", "hyprland.log")
            (instance / "symlink").symlink_to(log)
            with self.assertRaises(OSError):
                lab.private_log(runtime, "hypr", "test", "symlink")

    def test_timeout_collects_only_after_isolation_was_verified(self):
        for verified in (False, True):
            with self.subTest(verified=verified), tempfile.TemporaryDirectory() as name:
                scratch = Path(name)
                if verified:
                    (scratch / "isolation-verified").touch()
                with patch.object(lab, "network_filter", return_value=self.fake_filter()), (
                    patch.object(lab.subprocess, "run",
                                 side_effect=subprocess.TimeoutExpired([], 55))
                ), patch.object(lab, "collect_logs") as collect, redirect_stdout(io.StringIO()):
                    self.assertEqual(lab.supervise(scratch, "software"), 1 if verified else 2)
                if verified:
                    collect.assert_called_once_with(scratch / "runtime")
                else:
                    collect.assert_not_called()

    def test_runtime_owner_mode_and_symlink(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            lab.private_directory(path, os.getuid())
            with self.assertRaisesRegex(lab.QualificationError, "owned"):
                lab.private_directory(path, os.getuid() + 1)
            link = path / "link"
            link.symlink_to(path)
            with self.assertRaises(lab.QualificationError):
                lab.private_directory(link, os.getuid())
            path.chmod(0o750)
            with self.assertRaisesRegex(lab.QualificationError, "0700"):
                lab.private_directory(path, os.getuid())

    def test_each_required_namespace_must_differ(self):
        host = {name: f"parent-{name}" for name in lab.NAMESPACES}
        worker = {name: f"worker-{name}" for name in lab.NAMESPACES}
        lab.validate_namespaces(host, worker)
        for name in lab.NAMESPACES:
            with self.subTest(name=name), self.assertRaises(lab.QualificationError):
                lab.validate_namespaces(host, dict(worker, **{name: host[name]}))

    def test_boundary_failure_prevents_qualification(self):
        result = io.StringIO()
        with patch.object(Path, "read_text", return_value='{"mode": "software"}'), (
            patch.object(lab, "validate_boundary", side_effect=lab.QualificationError("shared net"))
        ), patch.object(lab, "qualify") as qualify, redirect_stdout(result):
            self.assertEqual(lab.worker(), 2)
        qualify.assert_not_called()
        self.assertEqual(json.loads(result.getvalue()),
                         {"stage": "isolation", "status": "BLOCKED", "reason": "shared net"})

    def test_wrapper_rejection_and_false_success_are_blocked(self):
        for exit_code in (0, 1, 137):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as name:
                output = io.StringIO()
                with patch.object(lab.subprocess, "run", return_value=subprocess.CompletedProcess([], exit_code)), (
                    patch.object(lab, "network_filter", return_value=self.fake_filter())
                ), redirect_stdout(output):
                    self.assertEqual(lab.supervise(Path(name), "software"), 2)
                self.assertEqual(json.loads(output.getvalue())["status"], "BLOCKED")

    @staticmethod
    def fake_filter():
        from contextlib import nullcontext
        return nullcontext(99)

    def test_timeout_reaps_child_and_reports(self):
        with self.assertRaisesRegex(lab.QualificationError, "timed out after"):
            lab.run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.05)

    def test_cleanup_signals_only_child_and_reaps_on_exception(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(10)"]
        with lab.owned_process(sleeper) as other:
            with self.assertRaisesRegex(ValueError, "fixture"):
                with lab.owned_process(sleeper) as child:
                    raise ValueError("fixture")
            self.assertIsNotNone(child.poll())
            self.assertIsNone(other.poll())

    def test_owned_process_reports_signal_name_without_child_output(self):
        command = [sys.executable, "-IB", "-c", "import os, signal; "
                   "signal.signal(signal.SIGXFSZ, signal.SIG_DFL); os.kill(os.getpid(), signal.SIGXFSZ)"]
        with redirect_stdout(io.StringIO()) as evidence:
            with lab.owned_process(command, cleanup_stage="desktop_terminal_exit") as child:
                self.assertEqual(child.wait(timeout=3), -signal.SIGXFSZ)
        event = json.loads(evidence.getvalue())
        self.assertGreaterEqual(event.pop("elapsed_ms"), 0)
        self.assertEqual(event, {
            "stage": "desktop_terminal_exit", "status": "REAPED", "exit_code": -signal.SIGXFSZ,
            "signal": "SIGXFSZ", "cleanup": "NONE",
        })

    def test_application_readiness_waits_for_mapping_and_reports_elapsed_time(self):
        child = Mock()
        child.poll.return_value = None
        predicate = Mock(side_effect=(False, False, "mapped"))
        with patch.object(lab.time, "sleep"), redirect_stderr(io.StringIO()) as evidence:
            self.assertEqual(lab.wait_for(child, predicate, "terminal", application="terminal"), "mapped")
        self.assertEqual(predicate.call_count, 3)
        event = json.loads(evidence.getvalue())
        self.assertGreaterEqual(event.pop("elapsed_ms"), 0)
        self.assertEqual(event, {
            "stage": "desktop_application_readiness", "status": "READY", "application": "terminal",
        })

    def test_application_exit_during_mapping_and_readiness_timeout_are_distinct(self):
        child = Mock(returncode=230)
        child.poll.side_effect = (None, 230)
        with redirect_stderr(io.StringIO()) as evidence:
            with self.assertRaisesRegex(lab.QualificationError, "exited"):
                lab.wait_for(child, lambda: True, "terminal", application="terminal")
            with self.assertRaisesRegex(lab.QualificationError, "timed out"):
                lab.wait_for(child, lambda: False, "terminal", timeout=0, application="terminal")
        self.assertEqual([json.loads(line)["status"] for line in evidence.getvalue().splitlines()],
                         ["UNEXPECTED_EXIT", "TIMEOUT"])

    def test_forbidden_resources_and_gpu_mount(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            lab.validate_resources(root, False)
            for relative in ("run", "home", "dev/input", "dev/dri/card1", "dev/dri/renderD129"):
                item = root / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.touch()
                with self.subTest(resource=relative), self.assertRaises(lab.QualificationError):
                    lab.validate_resources(root, False)
                item.unlink()
            (root / "dev/dri/renderD128").touch()
            with self.assertRaisesRegex(lab.QualificationError, "character device"):
                lab.validate_resources(root, True)
            software = lab.sandbox(root, False)
            gpu = lab.sandbox(root, True)
            self.assertNotIn("--dev-bind", software)
            index = gpu.index("--dev-bind")
            self.assertEqual(gpu[index + 1:index + 3], [str(lab.RENDER)] * 2)
            for flag in ("--clearenv", "--unshare-net", "--unshare-pid", "--die-with-parent"):
                self.assertIn(flag, software)

    def test_workload_failure_reports_stage_and_reason(self):
        output = io.StringIO()
        with patch.object(Path, "read_text", return_value='{"mode": "gpu"}'), (
            patch.object(lab, "validate_boundary")
        ), patch.object(lab, "qualify", side_effect=lab.QualificationError("no allocator")), (
            patch.object(Path, "is_file", return_value=False)
        ), redirect_stdout(output):
            self.assertEqual(lab.worker(), 1)
        self.assertEqual(json.loads(output.getvalue()),
                         {"stage": "qualification", "status": "FAIL", "reason": "no allocator"})

    def test_frame_requires_expected_dimensions_and_four_quadrants(self):
        width, height = lab.SIZE
        header = f"P6\n{width} {height}\n255\n".encode()
        top = b"\xff\x00\x00" * (width // 2) + b"\x00\xff\x00" * (width // 2)
        pixels = quadrant_ppm()
        with redirect_stdout(io.StringIO()):
            lab.validate_frame(pixels)
            with self.assertRaisesRegex(lab.QualificationError, "quadrant"):
                lab.validate_frame(header + top * height)
            with self.assertRaisesRegex(lab.QualificationError, "length"):
                lab.validate_frame(pixels[:-3])


class FrameDiagnosticsTests(unittest.TestCase):
    def diagnose(self, data, failure=None):
        with redirect_stdout(io.StringIO()) as output:
            if failure:
                with self.assertRaisesRegex(lab.QualificationError, failure):
                    lab.validate_frame(data)
            else:
                lab.validate_frame(data)
        self.assertLess(len(output.getvalue()), 4096)
        return json.loads(output.getvalue())

    def test_deterministic_quadrants_and_existing_tolerance(self):
        image = bytearray(quadrant_ppm())
        report = self.diagnose(image)
        self.assertEqual(report["captured_size"], [320, 240])
        self.assertEqual(report["mismatch_count"], 0)
        self.assertEqual(report["samples_checked"], 68096)
        self.assertEqual(report["center"]["observed_rgb"], [255, 255, 255])
        self.assertEqual([row["center"]["observed_rgb"] for row in report["quadrants"]],
                         list(map(list, lab.COLORS)))
        self.assertEqual([row["pixels"] for row in report["dominant"]], [19200] * 4)
        start = lab.PPM_HEADER.match(image).end()
        image[start] = 0  # Outside the existing comparison region.
        offset = start + (10 * 320 + 4) * 3
        image[offset] = 247
        self.assertEqual(self.diagnose(image)["mismatch_count"], 0)
        image[offset:offset + 3] = b"\x00\x00\xff"
        report = self.diagnose(image, r"quadrant 1 at 4,10.*observed RGB \(0, 0, 255\)")
        self.assertEqual(report["first_mismatch"], {"quadrant": 1, "at": [4, 10],
                         "expected_rgb": [255, 0, 0], "observed_rgb": [0, 0, 255]})
        self.assertEqual(report["mismatch_count"], 1)

    def test_blank_and_channel_swapped_frames(self):
        image = quadrant_ppm()
        header = lab.PPM_HEADER.match(image)
        rgb = image[header.end():]
        blank = self.diagnose(header[0] + bytes(len(rgb)), "quadrant")
        self.assertEqual(blank["mismatch_count"], blank["samples_checked"])
        self.assertEqual(blank["dominant"], [{"rgb": [0, 0, 0], "pixels": 76800}])
        swapped_rgb = bytearray(rgb)
        swapped_rgb[::3], swapped_rgb[2::3] = rgb[2::3], rgb[::3]
        swapped = self.diagnose(header[0] + swapped_rgb, "quadrant")
        self.assertEqual(swapped["mismatch_count"] * 2, swapped["samples_checked"])

    def test_detects_overlay_pixels_at_interior_margin_boundaries(self):
        image = bytearray(quadrant_ppm())
        start = lab.PPM_HEADER.match(image).end()
        # A nine-level change at the interior edge of each quadrant must fail.
        for x, y, red in ((155, 115, 246), (164, 115, 9), (155, 124, 9), (164, 124, 246)):
            image[start + (y * 320 + x) * 3] = red
        report = self.diagnose(image, "quadrant 1 at 155,115")
        self.assertEqual(report["samples_checked"], 68096)
        self.assertEqual(report["excluded_margin"], 4)
        self.assertEqual(report["channel_tolerance"], 8)
        self.assertEqual(report["mismatch_count"], 4)
        self.assertEqual([row["mismatch_count"] for row in report["quadrants"]], [1] * 4)

    def test_native_fixture_packs_xrgb8888_with_expected_stride(self):
        source = Path(lab.__file__).parent
        if not (shutil.which("cc") and shutil.which("wayland-scanner")
                and Path(lab.SCANNER_XML).is_file() and Path("/usr/include/wayland-client.h").is_file()):
            self.skipTest("Wayland client development files, scanner and C compiler required")
        with tempfile.TemporaryDirectory() as name:
            probe = Path(name) / "probe.c"
            probe.write_text(SHM_PROBE)
            for action, output in (("client-header", "xdg-shell-client.h"), ("private-code", "xdg-shell.c")):
                subprocess.run(["wayland-scanner", action, lab.SCANNER_XML, output],
                               cwd=name, check=True, timeout=5)
            subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-I.", f"-I{source}",
                            "probe.c", "xdg-shell.c", "-lwayland-client", "-Wl,--wrap=wl_proxy_marshal_flags",
                            "-Wl,--wrap=wl_proxy_get_version", "-o", "probe"],
                           cwd=name, check=True, timeout=10)
            subprocess.run([str(Path(name) / "probe")], cwd=name, check=True, timeout=5)

    def test_wrong_geometry_and_high_color_count(self):
        wrong = self.diagnose(b"P6\n240 320\n255\n" + quadrant_ppm()[15:], "dimensions")
        self.assertEqual(wrong["captured_size"], [240, 320])
        header = b"P6\n320 240\n255\n"
        rgb = (pixel.to_bytes(3, "big") for pixel in range(76800))
        report = self.diagnose(header + b"".join(rgb), "quadrant")
        self.assertEqual(report["unique_colors"], 76800)
        self.assertEqual(len(report["dominant"]), 8)
        self.assertEqual(report["other_pixels"], 76792)

    def test_capture_waits_for_fullscreen_callback_and_checks_geometry(self):
        monitor = {"x": 0, "y": 0, "id": 1}
        owned_process = lab.owned_process
        client = {"class": lab.APP_ID, "at": [0, 0], "size": [320, 240], "mapped": True,
                  "visible": True, "hidden": False, "monitor": 1, "fullscreen": 2, "fullscreenClient": 2}
        for changes, captured in (({}, True), ({"at": [4, 10]}, False),
                                  ({"size": [240, 320]}, False), ({"mapped": False}, False),
                                  ({"fullscreenClient": 0}, False)):
            with self.subTest(changes=changes), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                commands = []

                def command(args, **kwargs):
                    commands.append(args)
                    if args[-1] == "clients":
                        return subprocess.CompletedProcess(
                            args, 0, stdout=json.dumps([dict(client, **changes)]).encode())
                    (root / "frame.ppm").write_bytes(quadrant_ppm())

                state = {"configured_fullscreen": True, "commit_ns": 1, "callback_ns": 2}
                sleeper = [sys.executable, "-c", "import time; time.sleep(10)"]
                with patch.object(lab, "LAB", root), patch.object(lab, "owned_process",
                    side_effect=lambda *_args, **kwargs: owned_process(sleeper, **kwargs)
                ), patch.object(lab, "surface_status", side_effect=[{}, state, state]), (
                    patch.object(lab, "run_command", side_effect=command)
                ), patch.object(lab, "validate_network"), redirect_stdout(io.StringIO()) as out:
                    if captured:
                        self.assertEqual(lab.capture_fixture(["hyprctl"], {}, monitor), quadrant_ppm())
                    else:
                        with self.assertRaisesRegex(lab.QualificationError, "mapped fullscreen"):
                            lab.capture_fixture(["hyprctl"], {}, monitor)
                self.assertEqual(len(commands), 2 if captured else 1)
                if captured:
                    self.assertEqual(commands[-1][1:-1], ["-t", "ppm", "-s", "1", "-o", "OE-LAB"])
                self.assertIn('"stage": "surface_exit", "status": "REAPED"', out.getvalue())

    def test_unsafe_capture_destinations_and_conflict_after_validation(self):
        with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as outputs:
            scratch, parent = Path(work), Path(outputs)
            (scratch / lab.CAPTURE).write_bytes(quadrant_ppm())
            alias = scratch / "alias"
            alias.symlink_to(parent, target_is_directory=True)
            (parent / "link.ppm").symlink_to(parent / "absent")
            (parent / "existing.ppm").touch()
            for path in (alias / "capture.ppm", parent / "link.ppm", parent / "existing.ppm",
                         parent / ".." / parent.name / "capture.ppm", parent / "capture.png"):
                with self.subTest(path=path), self.assertRaises((OSError, lab.QualificationError)):
                    with lab.capture_destination(path):
                        self.fail("Unsafe destination was accepted")
            final = parent / "new.ppm"
            with lab.capture_destination(final) as destination:
                final.write_bytes(b"keep")
                with self.assertRaises(FileExistsError):
                    lab.retain_capture(scratch, destination)
            self.assertEqual(final.read_bytes(), b"keep")
            parent.chmod(0o755)
            with self.assertRaisesRegex(lab.QualificationError, "0700"):
                with lab.capture_destination(parent / "public.ppm"):
                    self.fail("Public directory was accepted")

    def test_retention_refuses_wrong_dimensions_oversized_and_linked_files(self):
        with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as outputs:
            scratch, path = Path(work), Path(outputs) / "new.ppm"
            capture = scratch / lab.CAPTURE
            with lab.capture_destination(path) as destination:
                for data, error in ((b"P6\n10 20\n255\n" + bytes(600), "dimensions"),
                                    (bytes(lab.FRAME_LIMIT + 1), "size limit")):
                    capture.write_bytes(data)
                    with self.assertRaisesRegex(lab.QualificationError, error):
                        lab.retain_capture(scratch, destination)
                capture.unlink()
                capture.symlink_to(scratch / "elsewhere")
                with self.assertRaises(OSError):
                    lab.retain_capture(scratch, destination)
            self.assertFalse(path.exists())

    @unittest.skipIf(os.getuid() == 0, "Lab entry point requires an unprivileged user")
    def test_main_cleans_scratch_and_only_retains_when_requested(self):
        clean = quadrant_ppm()
        failed = clean[:15] + bytes(len(clean) - 15)
        for code, data, opt_in in ((0, clean, False), (0, clean, True), (1, failed, True),
                                   (1, None, True), (2, clean, True)):
            with self.subTest(code=code, opt_in=opt_in), tempfile.TemporaryDirectory() as outputs:
                path = Path(outputs) / "new.ppm"
                args = ["lab", "--authorized-lab", "software"]
                if opt_in:
                    args += ["--retain-synthetic-capture", str(path)]

                def supervise(scratch, *_args):
                    if data:
                        (scratch / lab.CAPTURE).write_bytes(data)
                    (scratch / "unrestricted.log").touch()
                    return code

                with patch.object(sys, "argv", args), patch.object(lab, "apply_limits"), (
                    patch.object(lab, "supervise", side_effect=supervise)
                ) as invoke, redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(lab.main(), code)
                self.assertFalse(invoke.call_args.args[0].exists())
                self.assertIn('"stage": "scratch_cleanup", "status": "PASS"', out.getvalue())
                if opt_in and data and code != 2:
                    self.assertEqual(list(Path(outputs).iterdir()), [path])
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                else:
                    self.assertEqual(list(Path(outputs).iterdir()), [])
