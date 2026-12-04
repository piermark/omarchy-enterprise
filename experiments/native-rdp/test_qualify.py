# SPDX-License-Identifier: MIT
"""Offline checks for the experimental launcher and frame boundary."""

from contextlib import redirect_stdout
from dataclasses import replace
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import qualify


def challenge_capture():
    top = b"\x00\x00\xff" * 160 + b"\xff\xff\xff" * 160
    bottom = b"\x00\xff\x00" * 160 + b"\xff\x00\x00" * 160
    return b"P6\n320 240\n255\n" + top * 120 + bottom * 120


def capture_report(data):
    records = {
        "isolation": {"mode": "patched-frame"},
        "gpu_discovery_view": {},
        "private_aquamarine_resolution": {},
        "virtual_output": {"output": "OE-LAB", "size": [320, 240], "output_count": 1,
                           "origin": [0, 0], "scale": 1, "transform": 0},
        "wayland_socket": {"socket": "wayland-oe-lab"},
        "surface_geometry": {"fixture_count": 1, "size": [320, 240], "fullscreen": 2},
        "frame_capture": {"origin": "hyprland-headless-screencopy", "socket": "wayland-oe-lab",
                          "output": "OE-LAB", "fixture": "challenge", "format": "PPM-P6-RGB888",
                          "size": [320, 240], "stride": 960, "sequence": 1,
                          "captured_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()},
        "frame_render": {},
        "surface_exit": {},
        "renderer": {"renderer": "Mesa Intel(R) UHD Graphics 770 (ADL-S GT1)"},
        "network": {"internet_sockets": 0},
        "compositor_cleanup": {"exit_code": 0},
        "qualification": {"mode": "patched-frame"},
        "synthetic_capture_retention": {"captured_bytes": len(data)},
        "scratch_cleanup": {},
    }
    return [dict(fields, stage=stage, status="REAPED" if stage == "surface_exit" else "PASS")
            for stage, fields in records.items()]


def encode_report(records):
    return b"".join(json.dumps(record).encode() + b"\n" for record in records)


class FrameTests(unittest.TestCase):
    def test_synthetic_pattern_including_edges(self):
        frame = qualify.synthetic_frame()
        self.assertEqual((frame.width, frame.height, frame.stride, frame.sequence),
                         (320, 240, 1280, 1))
        for y in range(frame.height):
            for x in (0, 159, 160, 319):
                i = y * frame.stride + x * 4
                color = frame.data[i:i+4]
                expected = ((b"\x00\x00\xff\x00", b"\x00\xff\x00\x00"),
                            (b"\xff\x00\x00\x00", b"\xff\xff\xff\x00"))
                self.assertEqual(color, expected[y >= 120][x >= 160])

    def test_bounds_and_stride(self):
        frame = qualify.synthetic_frame()
        for values in ({"width": 0}, {"width": 321}, {"height": 241}, {"stride": 1276},
                       {"stride": 1284}, {"stride": 1279}, {"width": True}, {"sequence": 0}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(frame, **values)
        padded = qualify.Frame(2, 1, 16, qualify.PIXEL_FORMAT, 1, bytes(16))
        self.assertEqual(len(padded.encode()), 36)

    def test_rejects_malformed_frame(self):
        frame = qualify.synthetic_frame()
        for format_, data in (("RGB", frame.data), (frame.pixel_format, frame.data[:-1]),
                               (frame.pixel_format, frame.data + b"x"),
                               (frame.pixel_format, bytearray(frame.data))):
            with self.subTest(format_=format_), self.assertRaises(ValueError):
                replace(frame, pixel_format=format_, data=data)

    def test_queue_replaces_pending_and_rejects_old_sequence(self):
        queue = qualify.FrameQueue()
        frame = qualify.synthetic_frame()
        self.assertFalse(queue.publish(frame))
        latest = replace(frame, sequence=2)
        self.assertTrue(queue.publish(latest))
        self.assertIs(queue.take(0), latest)
        with self.assertRaises(ValueError):
            queue.publish(frame)
        self.assertIsNone(queue.take(0))

    def test_queue_close_clears_and_rejects_writes(self):
        queue = qualify.FrameQueue()
        frame = qualify.synthetic_frame()
        queue.publish(frame)
        queue.close()
        queue.close()
        self.assertIsNone(queue.take(0))
        with self.assertRaises(RuntimeError):
            queue.publish(replace(frame, sequence=2))

    def test_wayland_handoff_requires_the_generated_target_and_exact_pixels(self):
        fixture = qualify.synthetic_frame()
        rgb = bytearray(320 * 240 * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = fixture.data[2::4], fixture.data[1::4], fixture.data[0::4]
        ppm = b"P6\n320 240\n255\n" + bytes(rgb)
        capture = Mock(return_value=ppm)
        self.assertEqual(qualify.wayland_fixture("OE-LAB", "wayland-oe-lab", capture), fixture)
        capture.assert_called_once_with()
        capture.reset_mock()
        for target in (("HDMI-A-1", "wayland-oe-lab"), ("OE-LAB", "wayland-0"),
                       ("OE-LAB", "/run/user/1/wayland-oe-lab")):
            with self.assertRaises(ValueError):
                qualify.wayland_fixture(*target, capture)
        capture.assert_not_called()
        for data in (ppm[:-1], ppm + b"x", ppm[:-1] + b"\0"):
            with self.assertRaises(ValueError):
                qualify.decode_fixture_capture(data)


class CaptureTests(unittest.TestCase):
    def test_challenge_converts_every_captured_rgb_pixel_to_bgrx(self):
        data = challenge_capture()
        frame = qualify.decode_fixture_capture(data, challenge=True)
        restored = bytearray(320 * 240 * 3)
        restored[0::3], restored[1::3], restored[2::3] = frame.data[2::4], frame.data[1::4], frame.data[0::4]
        self.assertEqual(restored, data[len(qualify.CAPTURE_HEADER):])
        self.assertEqual(frame.data[3::4], bytes(320 * 240))
        self.assertNotEqual(frame, qualify.synthetic_frame())
        bad_captures = (data.replace(b"P6", b"P3", 1), data.replace(b"320 240", b"240 320", 1),
                        data[:-1], data + b"x", data[:-1] + b"\xff")
        for invalid in bad_captures:
            with self.assertRaises(ValueError):
                qualify.decode_fixture_capture(invalid, challenge=True)
        with self.assertRaises(ValueError):
            qualify.decode_fixture_capture(data)

    def test_provenance_requires_capture_hash_and_all_isolation_evidence(self):
        data = challenge_capture()
        records = capture_report(data)
        qualify.verify_capture_report(encode_report(records), data)
        for key, value in {"origin": "synthetic", "socket": "wayland-0", "output": "HDMI-A-1",
                           "size": [240, 320], "stride": 1280, "sequence": 2, "fixture": "rgbw",
                           "format": "BGRX8888", "sha256": "0" * 64}.items():
            changed = [dict(record, **{key: value}) if record["stage"] == "frame_capture" else record
                       for record in records]
            with self.subTest(key=key), self.assertRaises(ValueError):
                qualify.verify_capture_report(encode_report(changed), data)
        for stage in ("isolation", "network", "renderer", "compositor_cleanup", "scratch_cleanup"):
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                qualify.verify_capture_report(encode_report(
                    record for record in records if record["stage"] != stage), data)
        with self.assertRaises(ValueError):
            qualify.verify_capture_report(encode_report(records + [records[0]]), data)

    def test_harness_capture_handoff_removes_artifacts_and_rejects_unsafe_files(self):
        data = challenge_capture()
        for kind in ("valid", "missing", "symlink", "hardlink", "public", "harness-failed"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                source.write_bytes(data)
                source.chmod(0o600)

                def produce(command, stdout, **_kwargs):
                    self.assertIn("--challenge", command)
                    self.assertIn("--gpu-discovery", command)
                    stdout.write(encode_report(capture_report(data)))
                    path = Path(command[-1])
                    self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
                    if kind == "symlink":
                        path.symlink_to(source)
                    elif kind == "hardlink":
                        os.link(source, path)
                    elif kind != "missing":
                        path.write_bytes(data)
                        path.chmod(0o644 if kind == "public" else 0o600)
                    if kind == "harness-failed":
                        raise subprocess.CalledProcessError(1, command)

                with patch.object(qualify.subprocess, "run", side_effect=produce) as invoke:
                    if kind == "valid":
                        frame = qualify.capture_qualified_wayland("/private/library", "a" * 64)
                        self.assertEqual(frame, qualify.decode_fixture_capture(data, challenge=True))
                    else:
                        with self.assertRaises((ValueError, OSError, subprocess.SubprocessError)):
                            qualify.capture_qualified_wayland("/private/library", "a" * 64)
                    self.assertFalse(Path(invoke.call_args.args[0][-1]).parent.exists())

    def test_only_validated_frame_crosses_read_only_and_failure_cleans_up(self):
        frame = qualify.decode_fixture_capture(challenge_capture(), challenge=True)
        programs = (Path(sys.executable), Path(sys.executable))

        def run(command, **_kwargs):
            target = command.index(str(qualify.WAYLAND_FRAME))
            artifact = Path(command[target - 1])
            self.assertEqual(command[target - 2], "--ro-bind")
            self.assertEqual(artifact.stat().st_mode & 0o777, 0o400)
            self.assertEqual(artifact.read_bytes(), frame.encode())
            digest = command[command.index("--wayland-frame-sha256") + 1]
            with patch.object(qualify, "WAYLAND_FRAME", artifact), patch.object(
                    qualify.os, "statvfs", return_value=SimpleNamespace(f_flag=os.ST_RDONLY)):
                qualify.verify_bound_frame(digest)
                with self.assertRaises(ValueError):
                    qualify.verify_bound_frame("0" * 64)
            with patch.object(qualify, "WAYLAND_FRAME", artifact), self.assertRaises(ValueError):
                qualify.verify_bound_frame(digest)
            raise subprocess.CalledProcessError(1, command)

        with patch.object(qualify.subprocess, "run", side_effect=run) as invoke:
            with self.assertRaises(subprocess.CalledProcessError):
                qualify.launch_namespace(*programs, frame)
            command = invoke.call_args.args[0]
            artifact = Path(command[command.index(str(qualify.WAYLAND_FRAME)) - 1])
            self.assertFalse(artifact.parent.exists())

    def test_main_never_launches_rdp_after_capture_failure(self):
        program = sys.executable
        cases = ((["--experimental-rdp", program, program], None),
                 (["--experimental-wayland-rdp", program, program, "/private/lib", "a" * 64],
                  FileNotFoundError()))
        for args, failure in cases:
            with patch.object(sys, "argv", ["qualify.py", *args]), patch.object(
                    qualify, "capture_qualified_wayland", side_effect=failure) as capture, patch.object(
                    qualify, "launch_namespace") as launch, redirect_stdout(io.StringIO()):
                if failure:
                    with self.assertRaises(SystemExit) as stopped:
                        qualify.main()
                    self.assertEqual(stopped.exception.code, 1)
                    capture.assert_called_once()
                    launch.assert_not_called()
                else:
                    qualify.main()
                    capture.assert_not_called()
                    launch.assert_called_once_with(Path(program).resolve(), Path(program).resolve(), None)

    def test_worker_with_missing_wayland_frame_cannot_generate_synthetic_fixture(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
                qualify, "WAYLAND_FRAME", Path(directory) / "missing"), patch.object(
                qualify, "verify_boundary"), patch.object(qualify, "limit_worker"), patch.object(
                qualify.os, "umask"), patch.object(qualify, "synthetic_frame") as synthetic, patch.object(
                qualify, "certificate") as certificate:
            with self.assertRaises(FileNotFoundError):
                qualify.worker((), "0" * 64)
            synthetic.assert_not_called()
            certificate.assert_not_called()


class BoundaryTests(unittest.TestCase):
    def test_build_and_launcher_require_explicit_opt_in(self):
        path = Path(qualify.__file__)
        for command in ([sys.executable, "-I", str(path)], ["bash", str(path.with_name("run.sh"))]):
            result = subprocess.run(command, capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 2)

    def test_namespace_rejects_host_routes_interfaces_and_caps(self):
        host = tuple("host-" + name for name in qualify.NAMESPACES)
        inside = tuple("inside-" + name for name in qualify.NAMESPACES)
        qualify.validate_namespace(host, inside, {"lo"}, [], 0)
        for current, interfaces, routes, caps in ((host, {"lo"}, [], 0),
                                                   (inside, {"eth0", "lo"}, [], 0),
                                                   (inside, {"lo"}, ["route"], 0),
                                                   (inside, {"lo"}, [], 1)):
            with self.assertRaises(RuntimeError):
                qualify.validate_namespace(host, current, interfaces, routes, caps)

    def test_denied_descriptor_probe_stops_after_one_attempt(self):
        argv = ["qualify.py", "--probe-stream-descriptor"]
        denial = PermissionError(errno.EPERM, "fixture denial")
        with patch.object(sys, "argv", argv), patch.object(qualify, "verify_descriptor_handoff",
                                                           side_effect=denial) as probe:
            with self.assertRaises(SystemExit) as stopped:
                qualify.main()
            self.assertEqual(stopped.exception.code, 1)
            probe.assert_called_once_with()

    def test_listener_uses_loopback_and_failed_setup_reaps_client(self):
        listener = Mock()
        listener.__enter__ = Mock(return_value=listener)
        listener.__exit__ = Mock(return_value=False)
        listener.accept.side_effect = TimeoutError
        child = Mock()
        child.poll.return_value = None
        with patch.object(qualify.socket, "socket", return_value=listener) as create, \
                patch.object(qualify.subprocess, "Popen", return_value=child):
            with redirect_stdout(io.StringIO()), self.assertRaises(TimeoutError):
                qualify.qualify_case("positive")
        create.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind.assert_called_once_with(("127.0.0.1", 13389))
        listener.listen.assert_called_once_with(1)
        listener.__exit__.assert_called_once()
        child.kill.assert_called_once()
        child.wait.assert_called_once_with(timeout=2)

    def test_worker_removes_private_artifacts_when_a_case_fails(self):
        before = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                with patch.object(qualify, "verify_boundary"), patch.object(qualify, "limit_worker"), \
                        patch.object(qualify.os, "umask"), patch.object(qualify, "certificate") as cert, \
                        patch.object(qualify, "qualify_case", side_effect=RuntimeError("case failed")) as case:
                    def create_cert(name):
                        Path(f"{name}.pem").touch()
                        Path(f"{name}.key.pem").touch()

                    cert.side_effect = create_cert
                    with self.assertRaisesRegex(RuntimeError, "case failed"):
                        qualify.worker(())
                    case.assert_called_once_with("wrong-pin", challenge=False)
                    self.assertEqual(list(Path(".").iterdir()), [])
            finally:
                os.chdir(before)


class LifecycleTests(unittest.TestCase):
    client = {
        "RDP_NEGOTIATION_STATUS": "TLS_SELECTED",
        "TLS_HANDSHAKE_STATUS": "PIN_VERIFIED",
        "RDP_ACTIVATION_STATUS": "CLIENT_ACTIVE",
        "FRAME_SENT_STATUS": "RGBW_VERIFIED",
        "DISCONNECT_STATUS": "CLIENT_REQUESTED",
    }
    server = {
        "AUTHENTICATION_STATUS": "DECISION_REACHED",
        "LAB_IDENTITY_STATUS": "ACCEPTED",
        "RDP_ACTIVATION_STATUS": "SERVER_ACTIVE",
        "FRAME_SENT_STATUS": "SERVER_WRITTEN",
        "DISCONNECT_STATUS": "SERVER_COMPLETE",
        "SERVER_ERROR_CATEGORY": "NONE",
    }

    def test_normal_post_frame_disconnect_requires_both_peers(self):
        self.assertTrue(qualify.case_passed("positive", 0, 0, self.client, self.server))
        for side, records in (("client", self.client), ("server", self.server)):
            for key in records:
                modified = {**records}
                del modified[key]
                with self.subTest(side=side, missing=key):
                    self.assertFalse(qualify.case_passed(
                        "positive", 0, 0, modified if side == "client" else self.client,
                        modified if side == "server" else self.server))

    def test_positive_client_with_failing_server(self):
        self.assertFalse(qualify.case_passed("positive", 0, 1, self.client, self.server))

    def test_challenge_acceptance_rejects_the_original_rgbw_marker(self):
        challenge = {**self.client, "FRAME_SENT_STATUS": "CHALLENGE_VERIFIED"}
        self.assertTrue(qualify.case_passed("positive", 0, 0, challenge, self.server, challenge=True))
        self.assertFalse(qualify.case_passed("positive", 0, 0, self.client, self.server, challenge=True))
        self.assertFalse(qualify.case_passed("positive", 0, 0, challenge, self.server))

    def test_premature_and_transport_failures_are_rejected(self):
        for disconnect, error in (("PREMATURE", "INCOMPLETE_CONNECTION"),
                                  ("FAILED", "TLS_UNCLEAN_EOF"),
                                  ("FAILED", "CONNECTION_RESET"),
                                  ("DEADLINE", "CONNECTION_DEADLINE")):
            server = {**self.server, "DISCONNECT_STATUS": disconnect, "SERVER_ERROR_CATEGORY": error}
            with self.subTest(error=error):
                self.assertFalse(qualify.case_passed("positive", 0, 0, self.client, server))

    def test_mandatory_negative_cases_require_the_expected_rejection_stage(self):
        pin_client = {"RDP_NEGOTIATION_STATUS": "TLS_SELECTED",
                      "TLS_HANDSHAKE_STATUS": "PIN_REJECTED"}
        identity_client = {**pin_client, "TLS_HANDSHAKE_STATUS": "PIN_VERIFIED"}
        pin_server = {"DISCONNECT_STATUS": "FAILED", "SERVER_ERROR_CATEGORY": "CONNECTOR"}
        identity_server = {**pin_server, "LAB_IDENTITY_STATUS": "REJECTED",
                           "AUTHENTICATION_STATUS": "DECISION_REACHED"}
        for case, client, server in (("wrong-pin", pin_client, pin_server),
                                     ("wrong-identity", identity_client, identity_server)):
            with self.subTest(case=case):
                self.assertTrue(qualify.case_passed(case, 0, 1, client, server))
                self.assertTrue(qualify.case_passed(
                    case, 0, 1, client, {**server, "SERVER_ERROR_CATEGORY": "RDP_FINALIZATION"}))
                self.assertFalse(qualify.case_passed(
                    case, 0, 1, client, {**server, "SERVER_ERROR_CATEGORY": "CREDSSP_EXCHANGE"}))
                self.assertFalse(qualify.case_passed(case, 0, 0, client, server))
                self.assertFalse(qualify.case_passed(case, 0, -9, client, server))
                self.assertFalse(qualify.case_passed(case, 0, 1, self.client, server))
                self.assertFalse(qualify.case_passed(case, 0, 1, client, self.server))

    def test_stderr_allowlist_redacts_and_caps_output(self):
        wire = (b"credentials=user:synthetic-token\n-----BEGIN PRIVATE KEY-----\n"
                b"SERVER_ERROR_CATEGORY=UNEXPECTED_EOF\n"
                b"LAB_IDENTITY_STATUS=ACCEPTED /private/location\n"
                b"LAB_IDENTITY_STATUS=REJECTED\x00\n"
                b"FRAME_SENT_STATUS=RGBW_VERIFIED\n")
        wire += b"x" * (qualify.DIAGNOSTIC_LIMIT - len(wire) - len(b"\nDISCONNECT_STATUS=FAILED"))
        wire += b"\nDISCONNECT_STATUS=FAILED\n"
        bounded = qualify.read_diagnostics(io.BytesIO(wire), qualify.SERVER_DIAGNOSTICS)
        self.assertEqual(bounded, {"SERVER_ERROR_CATEGORY": "UNEXPECTED_EOF"})
        with redirect_stdout(io.StringIO()) as output:
            qualify.report_case("positive", {}, bounded, None, None, True, True)
        self.assertIn("SERVER_ERROR_CATEGORY=UNEXPECTED_EOF\n", output.getvalue())
        for private in ("synthetic-token", "PRIVATE KEY", "/private/location"):
            self.assertNotIn(private, output.getvalue())
        conflicting = io.BytesIO(b"LAB_IDENTITY_STATUS=ACCEPTED\nLAB_IDENTITY_STATUS=REJECTED\n")
        self.assertEqual(qualify.read_diagnostics(conflicting, qualify.SERVER_DIAGNOSTICS),
                         {"LAB_IDENTITY_STATUS": "CONFLICT"})

    def test_failed_case_exports_one_client_freerdp_error(self):
        accepted = MagicMock()
        accepted.getsockname.return_value = qualify.ENDPOINT
        accepted.fileno.return_value = 7
        listener = MagicMock()
        listener.__enter__.return_value = listener
        listener.accept.return_value = (accepted, ("127.0.0.1", 49152))
        failed = Mock()
        failed.poll.return_value = 1
        failed.wait.return_value = 1
        profile = qualify.BenchmarkProfile.parse("320x240:60:10:10:movement:0:0")
        for options in ({}, {"stream_fd": 5, "profile": profile}):
            client_log = io.BytesIO(b"BENCH_FREERDP_ERROR=4294967295,0\n")
            server_log = io.BytesIO(b"BENCH_FREERDP_ERROR=0,4294967295\n")
            with self.subTest(options=options), \
                    patch.object(qualify.socket, "socket", return_value=listener), \
                    patch.object(qualify.subprocess, "Popen", return_value=failed), \
                    patch.object(qualify, "sample_rdp_processes"), \
                    patch.object(qualify, "sockets_closed", return_value=True), \
                    redirect_stdout(io.StringIO()) as output:
                with self.assertRaisesRegex(RuntimeError, "acceptance criteria"):
                    qualify.run_case("positive", client_log, server_log, **options)
                records = [line for line in output.getvalue().splitlines()
                           if line.startswith("BENCH_FREERDP_ERROR=")]
                self.assertEqual(records, ["BENCH_FREERDP_ERROR=4294967295,0"])

    def test_freerdp_error_rejects_malformed_and_duplicate_records(self):
        valid = b"BENCH_FREERDP_ERROR=0,4294967295\n"
        malformed = (
            b"4294967296,0\n", b"0,4294967296\n", b"00000000000,0\n", b"-1,0\n", b"0,+1\n",
            b"0, 1\n", b"0,\n", b"0\n", b"0,1,2\n", b"0,1\x00\n", b"0,\xff\n", b"0,1",
        )
        self.assertEqual(qualify.read_diagnostics(io.BytesIO(valid), qualify.CLIENT_DIAGNOSTICS),
                         {"BENCH_FREERDP_ERROR": "0,4294967295"})
        invalid = [b"BENCH_FREERDP_ERROR=" + value for value in malformed]
        invalid.append(b"BENCH_FREERDP_ERROR\n")
        for wire in (*invalid, valid + valid, *(valid + record for record in invalid)):
            with self.subTest(wire=wire):
                self.assertEqual(qualify.read_diagnostics(io.BytesIO(wire), qualify.CLIENT_DIAGNOSTICS), {})

    def test_freerdp_error_obeys_diagnostic_scan_limit(self):
        record = b"BENCH_FREERDP_ERROR=0,1\n"
        for offset in (qualify.DIAGNOSTIC_LIMIT - len(record) + 1, qualify.DIAGNOSTIC_LIMIT):
            with self.subTest(offset=offset):
                wire = b"x" * (offset - 1) + b"\n" + record
                self.assertEqual(qualify.read_diagnostics(io.BytesIO(wire), qualify.CLIENT_DIAGNOSTICS), {})

    def test_freerdp_source_allows_only_bounded_source_sites_from_client(self):
        prefix = b"BENCH_FREERDP_SOURCE="
        valid = prefix + b"fastpath:618,freerdp:464\n"
        self.assertEqual(qualify.read_diagnostics(io.BytesIO(valid), qualify.CLIENT_DIAGNOSTICS),
                         {"BENCH_FREERDP_SOURCE": "fastpath:618,freerdp:464"})
        self.assertEqual(qualify.read_diagnostics(io.BytesIO(valid), qualify.SERVER_DIAGNOSTICS), {})
        for wire in (valid + valid, valid[:-1], prefix + b"/private/gdi:42\n",
                     prefix + b"gdi:0\n", prefix + b"gdi:100000\n",
                     prefix + b"gdi:2," * 8 + b"gdi:2\n",
                     b"x\n" + valid):
            with self.subTest(wire=wire):
                limit = len(valid) if wire.startswith(b"x\n") else qualify.DIAGNOSTIC_LIMIT
                self.assertEqual(qualify.read_diagnostics(io.BytesIO(wire), qualify.CLIENT_DIAGNOSTICS,
                                                         limit), {})

    def test_successful_case_does_not_require_freerdp_error(self):
        wire = "".join(f"{key}={value}\n" for key, value in self.client.items()).encode("ascii")
        client = qualify.read_diagnostics(io.BytesIO(wire), qualify.CLIENT_DIAGNOSTICS)
        self.assertEqual(client, self.client)
        self.assertTrue(qualify.case_passed("positive", 0, 0, client, self.server))
        with redirect_stdout(io.StringIO()) as output:
            qualify.report_case("positive", client, self.server, None, None, True, True)
        self.assertNotIn("BENCH_FREERDP_ERROR", output.getvalue())

    def test_wait_uses_remaining_deadline_and_propagates_timeout(self):
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired("/private/child", 0.5)
        with patch.object(qualify.time, "monotonic", return_value=11.5):
            with self.assertRaises(subprocess.TimeoutExpired):
                qualify.wait_for_child(child, 12, 3)
        child.wait.assert_called_once_with(timeout=0.5)

    def test_reaps_both_children_and_checks_sockets(self):
        children = []
        try:
            for _ in range(2):
                children.append(subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"]))
            with patch.object(qualify, "sockets_closed", return_value=True) as sockets:
                self.assertEqual(qualify.cleanup_status(children), (True, True))
            sockets.assert_called_once()
            self.assertTrue(all(child.returncode == -9 for child in children))
        finally:
            for child in children:
                qualify.reap(child)

    def test_socket_cleanup_allows_time_wait_and_rejects_active_tcp_and_udp(self):
        with tempfile.TemporaryDirectory() as directory:
            proc_net = Path(directory)
            tcp, udp = proc_net / "tcp", proc_net / "udp"
            udp.write_text("header\n")
            with patch.object(qualify, "Path", return_value=proc_net):
                tcp.write_text("header\n 0: local remote 06\n")
                self.assertTrue(qualify.sockets_closed())
                tcp.write_text("header\n 0: local remote 0A\n")
                self.assertFalse(qualify.sockets_closed())
                tcp.write_text("header\n")
                udp.write_text("header\n 0: local remote 07\n")
                self.assertFalse(qualify.sockets_closed())
