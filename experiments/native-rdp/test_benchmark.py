# SPDX-License-Identifier: MIT

from contextlib import redirect_stdout
import csv
from dataclasses import asdict
import hashlib
import io
import json
import os
import runpy
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from textwrap import dedent
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import benchmark
import qualify


def profile(name="320x240", fps=10, duration=10, delay=0, gpu=False):
    return benchmark.Profile.parse(f"{name}:60:{fps}:{duration}:movement:{delay}:{int(gpu)}")


def envelope(settings, sequence=1, final=False):
    width, height = settings.size
    return qualify.STREAM_METADATA.pack(
        b"OES2", width, height, 1, width * 4, settings.frame_bytes,
        sequence, 2 if final else 1, sequence + 100, sequence + 99, 1,
    )


class MemoryChannel:
    """A stream reader for allocation and integrity tests under the restricted sandbox."""

    def __init__(self, value, chunk=131071):
        self.remaining = memoryview(value)
        self.chunk = chunk

    def recv_into(self, target, _size, _flags):
        count = min(len(target), len(self.remaining), self.chunk)
        target[:count] = self.remaining[:count]
        self.remaining = self.remaining[count:]
        return count


class ProfileTests(unittest.TestCase):
    def test_sizes_and_matrix(self):
        for (name, rates), size in zip(benchmark.POLICY["MATRIX"].items(),
                (307200, 1228800, 3686400, 8294400, 14745600, 33177600), strict=True):
            for rate in (*rates, 0):
                settings = profile(name, rate, 120)
                self.assertEqual(settings.frame_bytes, size)
                self.assertEqual(settings.capture_file_bytes, max(4 * 1024**2, size))
                self.assertEqual(settings.max_sequence, 28_801)
                self.assertGreater(settings.rss_budget_kib["client"], 6 * size / 1024)
                self.assertLess(settings.rss_budget_kib["client"] * 1024, benchmark.POLICY["RDP_AS_BYTES"])

    def test_telemetry_capacity_for_each_high_rate_profile(self):
        policy = benchmark.POLICY
        line_bytes = policy["numeric_record_bytes"]
        for size in benchmark.RESOLUTIONS:
            for fps in (60, 0):
                for duration in policy["DURATIONS"]:
                    with self.subTest(size=size, fps=fps, duration=duration):
                        settings = profile(size, fps, duration, gpu=True)
                        frames = duration * 240 + 1
                        self.assertEqual(settings.max_sequence, frames)
                        self.assertGreaterEqual(settings.max_usage_samples, (duration + 42) * 10)
                        self.assertGreaterEqual(settings.max_gpu_samples, (duration + 42) * 2)
                        peer_files = [
                            policy["peer_file_budget"](role, frames) for role in ("client", "server")]
                        self.assertLess(sum(peer_files), 8 * 1024**2)
                        self.assertGreater(peer_files[0], frames * line_bytes("BENCH_VERIFIED", 5))
                        self.assertGreater(peer_files[1], frames * line_bytes("BENCH_WRITTEN", 4))
                        all_frame_lines = sum(line_bytes("BENCH_" + key, cols)
                                              for key, cols in policy["FRAME_EVENTS"].items())
                        all_frame_lines += line_bytes("BENCH_PEER_VERIFIED", 5) + line_bytes("BENCH_PEER_WRITTEN", 4)
                        self.assertGreater(settings.raw_log_bytes, frames * all_frame_lines)
                        self.assertLess(settings.raw_log_bytes, 32 * 1024**2)

    def test_worker_validates_the_exact_profile_specific_config(self):
        harness = runpy.run_path(str(benchmark.ROOT / "tools/headless-qualification.py"))
        settings = benchmark.Profile.parse("3840x2160:45:30:10:movement:0")
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "hyprland.lua"
            path.write_text(harness["lab_config"](settings))
            self.assertIn('mode = "3840x2160@45"', path.read_text())
            harness["validate_config"](path, settings)
            with self.assertRaises(harness["QualificationError"]):
                harness["validate_config"](path, profile())
            path.write_text(path.read_text().replace("scale = 1", "scale = 2"))
            with self.assertRaises(harness["QualificationError"]):
                harness["validate_config"](path, settings)

    def test_isolated_worker_capture_sampling(self):
        # Stage the same sibling files and use the worker's isolated Python mode.
        tools = benchmark.ROOT / "tools"
        with tempfile.TemporaryDirectory() as name:
            worker = Path(name) / "worker.py"
            shutil.copyfile(tools / "headless-qualification.py", worker)
            shutil.copyfile(tools / "oe_lab_profiles.py", worker.with_name("oe_lab_profiles.py"))
            result = subprocess.run(
                [sys.executable, "-IB", "-c", dedent("""\
                    from contextlib import contextmanager, redirect_stdout
                    import io
                    import runpy
                    import sys
                    from types import SimpleNamespace
                    import unittest
                    from unittest.mock import MagicMock, Mock, call, patch

                    worker = runpy.run_path(sys.argv[1])
                    capture_stream = worker["capture_stream"]
                    globals_ = capture_stream.__globals__

                    class Sampling(unittest.TestCase):
                        def test_modes(self):
                            for mode in ("benchmark", "original", "gpu"):
                                with self.subTest(mode=mode):
                                    self.check_sampling(mode)

                        def check_sampling(self, mode):
                            benchmark = mode != "original"
                            profile = worker["BenchmarkProfile"].parse(
                                f"320x240:60:10:10:movement:0:{int(mode == 'gpu')}"
                            ) if benchmark else None
                            surface = Mock(pid=10)
                            surface.wait.return_value = 0
                            capture = Mock(pid=11)
                            capture.poll.side_effect = [None, None, 0, 0]
                            capture.wait.return_value = 0
                            compositor = SimpleNamespace(pid=12)
                            sockets = MagicMock()
                            fixture, fixture_peer, wayland = [MagicMock() for _ in range(3)]
                            for sock, fd in zip((fixture, fixture_peer, wayland), (13, 14, 15)):
                                sock.__enter__.return_value = sock
                                sock.fileno.return_value = fd
                            sockets.socketpair.return_value = (fixture, fixture_peer)
                            sockets.socket.return_value = wayland
                            cleaned = []

                            @contextmanager
                            def owned(command, *, cleanup_stage, **kwargs):
                                try:
                                    yield {"/lab/surface": surface, "/lab/capture": capture}[command[0]]
                                finally:
                                    cleaned.append(cleanup_stage)

                            clock = SimpleNamespace(monotonic=Mock(return_value=1),
                                                    monotonic_ns=Mock(return_value=10**9), sleep=Mock())
                            sample = Mock(return_value=(0.01, 1024))
                            proc = Mock()
                            proc.return_value.iterdir.return_value = iter(())
                            with redirect_stdout(io.StringIO()), patch.dict(globals_, {
                                "socket": sockets, "owned_process": owned, "wait_for": Mock(),
                                "run_command": Mock(return_value=SimpleNamespace(stdout="[]")),
                                "fixture_geometry": Mock(return_value=(True, {})),
                                "idle_sample": sample, "time": clock, "Path": proc,
                            }):
                                capture_stream(["hyprctl"], {}, {}, compositor, 16, profile)

                            self.assertEqual(clock.sleep.call_args_list,
                                             [call(0.1 if benchmark else 0.05)] * 2)
                            self.assertEqual(cleaned, ["capture_exit", "surface_exit"])
                            if benchmark:
                                self.assertEqual(sample.call_args_list.count(call(capture.pid, live_only=True)), 2)
                            else:
                                self.assertEqual(sample.call_args_list.count(call(capture.pid)), 2)
                            if mode == "gpu":
                                proc.assert_called_once_with(f"/proc/{compositor.pid}/fd")
                            else:
                                proc.assert_not_called()

                    unittest.main(argv=[sys.argv[0]])
                    """), str(worker)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_invalid_profiles(self):
        for spec in ("640x481:60:30:10:movement:0", "320x240:61:30:10:movement:0",
                     "320x240:60:45:10:movement:0", "3840x2160:60:30:999:movement:0",
                     "320x240:60:30:10:unknown:0", "320x240:60:30:10:movement:99",
                     "4294967296x4294967296:60:0:10:movement:0",
                     "320x240:60:30:10:movement:0:2", "320x240:060:30:10:movement:0"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                benchmark.Profile.parse(spec)

    def test_staged_prerequisites_and_separate_opt_ins(self):
        allowed = SimpleNamespace(allow_high_resolution=True, allow_stress=True, allow_uncapped=True)
        for settings in (profile("2560x1440", 60), profile("320x240", 0), profile(duration=120)):
            requirements = benchmark.required_prerequisites(settings)
            self.assertTrue(requirements)
            with self.assertRaisesRegex(ValueError, "prerequisite"):
                benchmark.gate(settings, [], allowed)
            benchmark.gate(settings, requirements, allowed)
        with self.assertRaisesRegex(ValueError, "explicit opt-in"):
            benchmark.gate(profile("3840x2160", 30), [], SimpleNamespace(
                allow_high_resolution=False, allow_stress=True, allow_uncapped=True))
        self.assertIn({"resolution": "1920x1080", "fps": 30, "slow_ms": 0},
                      benchmark.required_prerequisites(profile("2560x1440", 60)))

    def test_gate_requires_private_passing_summary_from_same_source(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "summary.json"
            row = asdict(profile()) | {"schema": benchmark.SCHEMA, "qualification_status": "PASS",
                                       "measurement_status": "QUALIFIED",
                                       "source_manifest_sha256": "hash"}
            path.write_text(json.dumps(row))
            path.chmod(0o600)
            self.assertEqual(benchmark.read_prerequisite(path, "hash"), row)
            with self.assertRaises(ValueError):
                benchmark.read_prerequisite(path, "other")
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                benchmark.read_prerequisite(path, "hash")


class WireTests(unittest.TestCase):
    def test_full_hd_qhd_and_4k_fragmented_frames_without_staging_copy(self):
        for name in ("1920x1080", "2560x1440", "3840x2160"):
            settings = profile(name, 30)
            prefix = envelope(settings, 9, True)
            payload = bytes(settings.frame_bytes)
            digest = hashlib.sha256(prefix)
            digest.update(payload)
            channel = MemoryChannel(prefix + digest.digest() + payload)
            frame = qualify.read_stream_frame(channel, (4, 104), 1, profile=settings)
            self.assertEqual((frame.sequence, frame.final), (9, True))
            self.assertTrue(frame.data.readonly)
            self.assertEqual(frame.data.nbytes, settings.frame_bytes)
            self.assertFalse(channel.remaining)

    def test_invalid_lengths_geometry_overflow_and_uncapped_sequence_limit(self):
        settings = profile("3840x2160", 0)
        prefix = envelope(settings)
        for offset, code, detail in (
                (0, "HEADER", "MAGIC"), (4, "GEOMETRY", "DIMENSIONS"), (8, "GEOMETRY", "DIMENSIONS"),
                (12, "HEADER", "FORMAT"), (16, "GEOMETRY", "STRIDE"), (20, "LENGTH", "LENGTH"),
                (24, "SEQUENCE", "SEQUENCE"), (32, "SEQUENCE", "GENERATION"),
                (48, "TIMESTAMP", "TIMESTAMP"), (56, "TIMESTAMP", "TIMESTAMP")):
            with self.subTest(offset=offset):
                invalid = prefix[:offset] + bytes([255]) * 4 + prefix[offset + 4:]
                channel = MemoryChannel(invalid + bytes(33))
                with self.assertRaises(qualify.FrameInvalid) as failure:
                    qualify.read_stream_frame(channel, (0, 0), 1, profile=settings)
                record = benchmark.POLICY["parse_frame_failure"](failure.exception.record.encode())
                self.assertEqual((record["code"], record["detail"]), ("FRAME_" + code + "_INVALID", detail))
                self.assertEqual(len(channel.remaining), 1)
        with self.assertRaises(ValueError):
            qualify.stream_layout(envelope(settings, settings.max_sequence + 1), (0, 0), settings)
        with self.assertRaises(ValueError):
            qualify.stream_layout(prefix, (0, 0), profile("2560x1440", 0))

    def test_truncation_digest_and_expired_read(self):
        settings = profile()
        prefix = envelope(settings)
        for data, code, expected, received in (
                (b"", "FRAME_CHANNEL_EOF", 96, 0), (prefix[:1], "FRAME_HEADER_TRUNCATED", 96, 1),
                (prefix[:7], "FRAME_HEADER_TRUNCATED", 96, 7),
                (prefix + bytes(40), "FRAME_PAYLOAD_TRUNCATED", settings.frame_bytes, 8)):
            with self.subTest(code=code, received=received):
                with self.assertRaises(qualify.FrameEOF) as failure:
                    qualify.read_stream_frame(MemoryChannel(data, chunk=3), (0, 0), 1,
                                              profile=settings, expected_sequence=1)
                record = benchmark.POLICY["parse_frame_failure"](failure.exception.record.encode())
                self.assertEqual((record["code"], record["expected_bytes"], record["received_bytes"]),
                                 (code, expected, received))
                self.assertEqual(record["expected_sequence"], 1)
        with self.assertRaisesRegex(ValueError, "FRAME_DIGEST_MISMATCH"):
            qualify.read_stream_frame(MemoryChannel(prefix + bytes(32 + settings.frame_bytes)),
                                      (0, 0), 1, profile=settings)
        with self.assertRaises(TimeoutError):
            qualify.read_stream_bytes(MemoryChannel(b"x"), bytearray(1), 0)

    def test_producer_does_not_wait_for_encoder_or_client(self):
        settings = profile(delay=250)
        channel, mailbox = Mock(), qualify.FrameQueue()
        frames = [Mock(spec=qualify.BenchmarkFrame, sequence=s, captured_ns=s + 100,
                       final=s == 3, validation_ns=10) for s in (1, 2, 3)]
        channel.recv_into.return_value = 0
        with (patch.object(qualify, "read_stream_frame", side_effect=frames),
              redirect_stdout(io.StringIO()) as events):
            receiver = qualify.BenchmarkReceiver(channel, mailbox, settings)
            receiver.run(time.monotonic() + 1)
        self.assertIsNone(receiver.failure)
        self.assertEqual((receiver.produced, receiver.replaced, mailbox.peak_depth), (3, 2, 1))
        self.assertEqual(benchmark.numbers(events.getvalue().encode(), "BENCH_REPLACED", 2),
                         [(1, 2), (2, 3)])
        self.assertIs(mailbox.take(0), frames[-1])
        channel.send.assert_not_called()

    def test_relay_requires_activation_and_finishes_on_terminal_frame(self):
        settings = profile()
        capture, rdp, child = Mock(), Mock(), Mock()
        rdp.recv_into.side_effect = MemoryChannel(b"RR").recv_into
        capture.send.side_effect = lambda view, _: len(view)
        rdp.send.side_effect = lambda view, _: len(view)
        child.poll.return_value = None
        mailbox = qualify.FrameQueue()
        first = Mock(spec=qualify.BenchmarkFrame, sequence=1, data=b"first", header=b"header", final=False)
        last = Mock(spec=qualify.BenchmarkFrame, sequence=3, data=b"last", header=b"header", final=True)
        mailbox.publish(first)
        with patch.object(mailbox, "take", side_effect=(first, last)), redirect_stdout(io.StringIO()):
            deadline = qualify.activate_benchmark(capture, rdp, settings)
            total = qualify.relay_benchmark(rdp, mailbox, Mock(failure=None), child, settings, deadline)
        self.assertEqual(total, 2)
        capture.send.assert_called_once()
        self.assertEqual(bytes(capture.send.call_args.args[0]), b"S")
        self.assertEqual([bytes(call.args[0]) for call in rdp.send.call_args_list],
                         [b"header", b"first", b"header", b"last"])
        with self.assertRaisesRegex(qualify.FrameEOF, "relay_activation"):
            qualify.activate_benchmark(capture, rdp, settings)

    def test_fragmented_writes_retry_interruptions_and_backpressure(self):
        channel = Mock()
        written = bytearray()

        def fragment(view, _flags):
            part = view[:3]
            written.extend(part)
            return len(part)

        results = iter((InterruptedError(), BlockingIOError()))

        def send(view, flags):
            error = next(results, None)
            if error:
                raise error
            return fragment(view, flags)

        channel.send.side_effect = send
        with patch.object(qualify.select, "select", return_value=((), (channel,), ())) as ready:
            qualify.transfer_stream_bytes(channel, b"fragment me", time.monotonic() + 1,
                                          "relay_payload", writing=True)
        self.assertEqual(written, b"fragment me")
        ready.assert_called_once()

    def test_stalled_reads_writes_and_absolute_deadlines_report_progress(self):
        for writing in (False, True):
            with self.subTest(writing=writing):
                channel = Mock()
                method = channel.send if writing else channel.recv_into
                method.side_effect = (2, BlockingIOError())
                stage = "relay_payload" if writing else "capture_payload"
                with (patch.object(qualify.select, "select", return_value=((), (), ())),
                      self.assertRaises(qualify.FrameTimeout) as failure):
                    qualify.transfer_stream_bytes(channel, bytearray(7), time.monotonic() + 1,
                                                  stage, writing=writing, sequence=180, frame_bytes=7)
                record = benchmark.POLICY["parse_frame_failure"](failure.exception.record.encode())
                suffix = "WRITE" if writing else "READ"
                self.assertEqual((record["code"], record["direction"]), (f"FRAME_{suffix}_TIMEOUT", suffix))
                self.assertEqual((record["sequence"], record["received_bytes"]), (180, 2))
                with self.assertRaisesRegex(qualify.FrameTimeout, "FRAME_DEADLINE_EXPIRED"):
                    qualify.transfer_stream_bytes(channel, bytearray(7), time.monotonic() + 1,
                                                  stage, writing=writing, absolute_deadline=0)
                self.assertEqual(method.call_count, 2)

    def test_terminal_eof_and_unexpected_trailing_bytes(self):
        settings = profile("1920x1080", 20)
        prefix = envelope(settings, final=True)
        pixels = bytes(settings.frame_bytes)
        digest = hashlib.sha256(prefix)
        digest.update(pixels)
        wire = prefix + digest.digest() + pixels
        for suffix in (b"", b"x"):
            mailbox = qualify.FrameQueue()
            receiver = qualify.BenchmarkReceiver(MemoryChannel(wire + suffix), mailbox, settings)
            with redirect_stdout(io.StringIO()):
                receiver.run(time.monotonic() + 2)
            self.assertEqual(receiver.produced, 1)
            if suffix:
                self.assertEqual(receiver.failure.code, "FRAME_LENGTH_INVALID")
                self.assertIsNone(mailbox.take(0))
            else:
                self.assertIsNone(receiver.failure)
                self.assertTrue(mailbox.take(0).final)

    def test_receiver_cancellation_during_partial_payload_keeps_first_failure(self):
        settings = profile("1920x1080", 20)
        channel = Mock()
        mailbox = qualify.FrameQueue()
        receiver = qualify.BenchmarkReceiver(channel, mailbox, settings)
        first = qualify.FrameFailure("FRAME_CHANNEL_EOF", "relay_credit", "READ", sequence=180, detail="EOF")

        def partial_then_cancel(view, *args):
            count = source.recv_into(view, *args)
            if not source.remaining:
                receiver.record_failure(first)
                receiver.cancelled.set()
            return count

        source = MemoryChannel(envelope(settings) + bytes(33))
        channel.recv_into.side_effect = partial_then_cancel
        with redirect_stdout(io.StringIO()) as events:
            receiver.run(time.monotonic() + 2)
        self.assertIs(receiver.failure, first)
        self.assertEqual(receiver.produced, 0)
        self.assertTrue(mailbox.closed)
        self.assertEqual(events.getvalue().splitlines(), [first.record])

    def test_mailbox_replaces_pending_while_encoder_holds_owned_frame(self):
        settings = profile("1920x1080", 20)
        mutable = bytearray(qualify.STREAM_HEADER_SIZE + settings.frame_bytes)
        pixels = memoryview(mutable)[qualify.STREAM_HEADER_SIZE:]
        mailbox = qualify.FrameQueue()
        previous = (0, 0)
        for sequence in (1, 2, 3):
            prefix = envelope(settings, sequence, final=sequence == 3)
            pixels[:4] = bytes([sequence]) * 4
            digest = hashlib.sha256(prefix)
            digest.update(pixels)
            mutable[:qualify.STREAM_HEADER_SIZE] = prefix + digest.digest()
            frame = qualify.read_stream_frame(MemoryChannel(mutable), previous, 1, profile=settings)
            previous = (frame.sequence, frame.captured_ns)
            self.assertEqual(mailbox.publish(frame), 2 if sequence == 3 else 0)
            if sequence == 1:
                encoding = mailbox.take(0)
        self.assertEqual(bytes(encoding.data[:4]), b"\x01" * 4)
        self.assertTrue(encoding.data.readonly)
        self.assertEqual(mailbox.take(0).sequence, 3)
        self.assertEqual(mailbox.peak_depth, 1)

    def test_relay_failure_after_full_write_names_in_flight_sequence(self):
        settings = profile("1920x1080", 20)
        channel, child, receiver = Mock(), Mock(), Mock(failure=None)
        child.poll.return_value = None
        channel.recv_into.return_value = 0
        channel.send.side_effect = lambda view, _: len(view)
        prefix = envelope(settings, 180)
        payload = bytes(settings.frame_bytes)
        digest = hashlib.sha256(prefix)
        digest.update(payload)
        frame = qualify.read_stream_frame(MemoryChannel(prefix + digest.digest() + payload), (179, 279),
                                          1, profile=settings, expected_sequence=180)
        mailbox = qualify.FrameQueue()
        mailbox.publish(frame)
        with self.assertRaises(qualify.FrameEOF) as failure:
            qualify.relay_benchmark(channel, mailbox, receiver, child, settings, time.monotonic() + 1)
        record = benchmark.POLICY["parse_frame_failure"](failure.exception.record.encode())
        self.assertEqual((record["stage"], record["sequence"], record["frame_bytes"]),
                         ("relay_credit", 180, 8294400))

    def test_activation_provides_profile_lifecycle_for_10_30_and_120_seconds(self):
        for duration in (10, 30, 120):
            settings = profile(duration=duration)
            capture = Mock()
            capture.send.return_value = 1
            before = time.monotonic()
            with redirect_stdout(io.StringIO()):
                deadline = qualify.activate_benchmark(capture, MemoryChannel(b"R"), settings)
            self.assertGreaterEqual(deadline, before + duration + 12)
            self.assertLessEqual(deadline, time.monotonic() + duration + 12)

    def test_large_frames_over_real_unix_socketpairs_when_permitted(self):
        probe_sender, probe_receiver = socket.socketpair()
        with probe_sender, probe_receiver:
            try:
                probe_receiver.settimeout(1)
                probe_sender.send(b"p", socket.MSG_NOSIGNAL)
                self.assertEqual(probe_receiver.recv(1), b"p")
            except PermissionError as exc:
                self.skipTest(f"UNIX socketpair I/O is blocked: {exc}")
        for name in ("1920x1080", "2560x1440", "3840x2160"):
            with self.subTest(size=name):
                sender, reader = socket.socketpair()
                with sender, reader:
                    sender.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16 * 1024)
                    sender.setblocking(False)
                    reader.setblocking(False)
                    settings = profile(name, 30)
                    pixels = bytes(settings.frame_bytes)
                    prefix = envelope(settings, final=True)
                    digest = hashlib.sha256(prefix)
                    digest.update(pixels)
                    errors = []

                    def send():
                        try:
                            deadline = time.monotonic() + 2
                            for block in (prefix[:3], prefix[3:] + digest.digest(), pixels):
                                qualify.transfer_stream_bytes(sender, block, deadline, "relay_payload", writing=True)
                            sender.shutdown(socket.SHUT_WR)
                        except (OSError, qualify.FrameFailure) as exc:
                            errors.append(exc)

                    writer = threading.Thread(target=send, daemon=True)
                    writer.start()
                    frame = qualify.read_stream_frame(reader, (0, 0), 1, profile=settings)
                    writer.join(3)
                    self.assertFalse(writer.is_alive())
                    self.assertEqual(errors, [])
                    self.assertEqual((frame.data, frame.final), (pixels, True))


class ReportTests(unittest.TestCase):
    def evidence(self, settings, steady_frames=2, dropped=(2,)):
        start, stop = 100_000_000_000, 110_000_000_000
        terminal = steady_frames + 1
        delivered = terminal - len(dropped)
        lines = [
            f"BENCH_WINDOW={start},{stop},60000", "BENCH_ACTIVATION=42000000",
            f"BENCH_PEER_CLIENT_ACTIVE={start - 30_000_000},{start - 1_000_000}",
            f"BENCH_PRODUCER_COUNTS={terminal},{terminal},{terminal},0,0", "BENCH_STALE_READBACK=2",
            f"STREAM_TOTALS produced={terminal} delivered={delivered} replaced={len(dropped)} peak_pending_depth=1",
            "BENCHMARK_PIPELINE_STATUS=PASS", "SOURCE_INTEGRITY_STATUS=PASS",
            "RDP_CASE_WRONG_PIN=PASS", "RDP_CASE_WRONG_IDENTITY=PASS", "RDP_CASE_POSITIVE=PASS",
            "RDP_NAMESPACE_TEARDOWN=PASS", "NETWORK_ISOLATION_STATUS=PASS_LIVE",
            "CLEANUP_STATUS=PASS_LIVE", "TLS_STATUS=PASS_LIVE",
            f"BENCH_PEER_TCP_TX={delivered * 5000 + 2000},10050000000",
            f"BENCH_PEER_PAINT_COUNTS={delivered + 3},{delivered + 1},2,1,0,0,1",
        ]
        lines += [f"BENCH_REPLACED={sequence},{sequence + 1}" for sequence in dropped]
        for sequence in range(1, terminal + 1):
            final = int(sequence == terminal)
            base = stop if final else start + (sequence - 1) * 100_000_000
            lines.append(f"BENCH_CAPTURE={sequence},{base + 100},{base + 200},200,30,20,{base + 300},{base + 190},{final}")
            lines.append(f"BENCH_RECEIVED={sequence},{base + 350},25,{final}")
            if sequence not in dropped:
                complete = 0 if final else base + 800
                lines += [f"BENCH_RELAY={sequence},{base + 500},100,{complete}",
                          f"BENCH_PEER_VERIFIED={sequence},{base + 900},150,{final},100",
                          f"BENCH_PEER_WRITTEN={sequence},200,5000,50"]
        for role in settings.rss_budget_kib:
            lines += [f"BENCH_USAGE={role},{start + 1000},0.10,3000",
                      f"BENCH_USAGE={role},{stop - 1000},0.60,5000"]
        lines += [f"BENCH_GPU={start + 100},1,1000", f"BENCH_GPU={start + 500},1,1200"]
        return ("\n".join(lines) + "\n").encode()

    def test_qualified_target_shortfall_and_transport(self):
        settings = profile(delay=250, gpu=True)
        report = benchmark.summarize(settings, self.evidence(settings), 0, "source")
        self.assertEqual(report["qualification_status"], "PASS")
        self.assertEqual(report["performance_target_status"], "MISSED")
        self.assertEqual(report["actual_verified_fps"], 0.1)
        self.assertEqual(report["actual_captured_fps"], 0.2)
        self.assertEqual(report["actual_output_refresh_hz"], 60)
        self.assertEqual(report["frame_counts"]["replaced_pending"], 1)
        self.assertEqual(report["frame_counts"]["missing_sequence_numbers"], 0)
        self.assertEqual(report["frame_loss_rate"], 0)
        self.assertEqual(report["tls_transport_bytes_per_second"], 500)
        self.assertIsNone(report["rdp_application_bytes_per_second"])
        self.assertEqual(report["latency"]["p99_ms"], 0.0007)
        self.assertEqual(report["gpu_utilization"]["compositor_render_engine_percent"], 50)

    def test_missing_verified_frame_and_budget_overrun_do_not_qualify(self):
        settings = profile()
        original = self.evidence(settings)
        for invalid in (
            original.replace(b"BENCH_PEER_VERIFIED=1,", b"HIDDEN=1,"),
            original.replace(b",0.60,5000", b",0.60,999999999"),
            original.replace(b"BENCHMARK_PIPELINE_STATUS=PASS", b"BENCHMARK_PIPELINE_STATUS=FAIL"),
            original + b"BENCH_INVALID_ENVELOPE=1\n",
        ):
            with self.subTest(invalid=invalid[:80]):
                report = benchmark.summarize(settings, invalid, 0, "source")
                self.assertEqual(report["qualification_status"], "FAIL")
                self.assertEqual(report["measurement_status"], "UNQUALIFIED")
                for key in ("actual_verified_fps", "frame_pacing", "latency", "tls_transport_bytes_per_second"):
                    self.assertIsNone(report[key])

    def test_sanitized_historical_replay_uses_only_owned_peer_events(self):
        # Preserve the historical identity collision using synthetic timing and payload sizes.
        settings = profile()
        build = b"BENCH_VERIFIED=5,1,1,0,0\nBENCH_VERIFIED=9,2,1,1,0\n"
        events = self.evidence(settings, steady_frames=100, dropped=())
        peers = [line for line in events.splitlines() if line.startswith(b"BENCH_PEER_")]
        # Replay the two separate raw peer files through the actual collection path.
        client = b"".join(line.replace(b"BENCH_PEER_", b"BENCH_", 1) + b"\n" for line in peers
                          if line.startswith((b"BENCH_PEER_VERIFIED", b"BENCH_PEER_CLIENT", b"BENCH_PEER_PAINT")))
        server = b"".join(line.replace(b"BENCH_PEER_", b"BENCH_", 1) + b"\n" for line in peers
                          if line.startswith((b"BENCH_PEER_WRITTEN", b"BENCH_PEER_TCP_TX")))
        legacy = build + client
        old_ids = [row[0] for row in benchmark.numbers(legacy, "BENCH_VERIFIED", 5)]
        self.assertEqual((len(old_ids), benchmark.sequence_faults(old_ids)), (103, (2, 1)))
        with redirect_stdout(io.StringIO()) as collected:
            qualify.export_benchmark_diagnostics(io.BytesIO(client), io.BytesIO(server), settings)
        outside = b"\n".join(line for line in events.splitlines() if not line.startswith(b"BENCH_PEER_"))
        report = benchmark.summarize(settings, build + outside + b"\n" + collected.getvalue().encode(), 0, "fixture")
        self.assertEqual(report["qualification_status"], "PASS")
        self.assertEqual(report["actual_verified_fps"], 10)
        counts = report["frame_counts"]
        self.assertEqual((counts["verified"], counts["verification_records"], counts["terminal_completions"]),
                         (101, 101, 1))
        self.assertEqual(counts["steady_state_verified"], 100)
        self.assertEqual((counts["duplicate_sequence_records"], counts["out_of_order_sequence_records"]), (0, 0))

    def test_rejects_live_sequence_faults_and_missing_terminal(self):
        settings = profile()
        valid = self.evidence(settings, steady_frames=4, dropped=())
        rows = [line for line in valid.splitlines() if line.startswith(b"BENCH_PEER_VERIFIED")]
        for mutated, counter in (
                (valid + rows[1] + b"\n", "duplicate_verification_records"),
                (valid.replace(rows[1], b"SWAP").replace(rows[2], rows[1]).replace(b"SWAP", rows[2]),
                 "out_of_order_sequence_records"),
                (valid.replace(rows[3] + b"\n", b""), "missing_sequence_numbers"),
                (valid.replace(rows[-1] + b"\n", b""), "missing_sequence_numbers"),
                (valid.replace(b"BENCH_RECEIVED=2,", b"BENCH_RECEIVED=3,"), "duplicate_sequence_records"),
                (valid.replace(b"BENCH_PEER_PAINT_COUNTS=8,6,2,1,0,0,1",
                               b"BENCH_PEER_PAINT_COUNTS=9,6,2,1,1,0,1"), "sequence_regressions"),
                (valid.replace(b"BENCH_PEER_PAINT_COUNTS=8,6,2,1,0,0,1",
                               b"BENCH_PEER_PAINT_COUNTS=9,6,2,1,0,1,1"), "invalid_frames")):
            with self.subTest(counter=counter):
                report = benchmark.summarize(settings, mutated, 0, "source")
                self.assertEqual(report["qualification_status"], "FAIL")
                self.assertGreater(report["frame_counts"][counter], 0)

    def test_replacement_requires_exact_identity(self):
        settings = profile()
        valid = self.evidence(settings, steady_frames=4, dropped=(2,))
        self.assertEqual(benchmark.summarize(settings, valid, 0, "source")["qualification_status"], "PASS")
        for claimed in (b"BENCH_REPLACED=1,2", b"BENCH_REPLACED=2,4", b"HIDDEN=2,3"):
            result = benchmark.summarize(settings, valid.replace(b"BENCH_REPLACED=2,3", claimed), 0, "source")
            self.assertEqual(result["qualification_status"], "FAIL")
            self.assertEqual(result["frame_counts"]["missing_sequence_numbers"], 1)

    def test_latency_and_pacing_use_verified_window_and_capture_ready(self):
        settings = profile()
        events = self.evidence(settings, steady_frames=4, dropped=())
        changes = {2: 100_010_000_000 + 100_000_000, 3: 100_020_000_000 + 200_000_000,
                   4: 110_000_000_000}
        for seq, original, *_ in benchmark.numbers(events, "BENCH_PEER_VERIFIED", 5):
            if seq in changes:
                old = f"BENCH_PEER_VERIFIED={seq},{original},"
                new = f"BENCH_PEER_VERIFIED={seq},{changes[seq]},"
                events = events.replace(old.encode(), new.encode())
        report = benchmark.summarize(settings, events, 0, "source")
        self.assertEqual(report["qualification_status"], "PASS")
        self.assertEqual(report["actual_verified_fps"], 0.3)
        self.assertEqual(report["actual_delivered_fps"], 0.4)
        self.assertEqual(report["latency"], {"median_ms": 9.9998, "p95_ms": 19.9998, "p99_ms": 19.9998,
                                             "max_ms": 19.9998})
        self.assertEqual(report["frame_pacing"]["verified"]["intervals"]["max_ms"], 110.0)
        self.assertEqual(report["process_usage"]["client"]["sampled_cpu_seconds"], 0.5)
        self.assertEqual(report["process_usage"]["client"]["sampled_peak_rss_kib"], 5000)
        self.assertEqual(report["tls_transport_bytes_per_second"], 2000)

    def test_failed_report_serializes_without_performance_claims(self):
        settings = profile()
        report = benchmark.summarize(settings, self.evidence(settings) + b"BENCH_INVALID_ENVELOPE=1\n", 0, "source")
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            benchmark.serialize(report, directory)
            self.assertEqual(json.loads((directory / "summary.json").read_text()), report)
            with (directory / "summary.csv").open(newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertEqual((row["schema"], row["qualification_status"], row["measurement_status"]),
                             ("2", "FAIL", "UNQUALIFIED"))
            self.assertEqual(row["actual_verified_fps"], "")
            self.assertEqual(json.loads(row["frame_counts"])["invalid_frames"], 1)

    def test_blocked_and_reports_are_serializable(self):
        settings = profile()
        report = benchmark.summarize(settings, b"bwrap: loopback: Operation not permitted\n", 1, "source")
        self.assertEqual(report["qualification_status"], "BLOCKED")
        self.assertIsNone(report["actual_verified_fps"])
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            benchmark.serialize(report, directory)
            self.assertEqual(json.loads((directory / "summary.json").read_text()), report)
            with (directory / "summary.csv").open(newline="") as stream:
                self.assertEqual(next(csv.DictReader(stream))["qualification_status"], "BLOCKED")

    def test_percentiles_and_jitter(self):
        self.assertEqual(benchmark.timing(range(1, 101))["p95_ms"], 0.000095)
        self.assertEqual(benchmark.cadence([0, 1_000_000, 4_000_000])["jitter_stddev_ms"], 1)
        self.assertIsNone(benchmark.timing([]))


class TelemetryRegressionTests(unittest.TestCase):
    settings = profile("640x480", 60)
    evidence = (benchmark.DIRECTORY / "fixtures/activation-race.txt").read_bytes()

    def report(self, evidence=None, exit_code=0):
        return benchmark.summarize(self.settings, self.evidence if evidence is None else evidence,
                                   exit_code, "fixture")

    def test_historical_activation_predicate_and_full_replay(self):
        [(start, _, _)] = benchmark.numbers(self.evidence, "BENCH_WINDOW", 3)
        [(connect, active)] = benchmark.numbers(self.evidence, "BENCH_PEER_CLIENT_ACTIVE", 2)
        self.assertFalse(0 < connect <= active <= start)
        self.assertEqual(active - start, 44_524)
        report = self.report()
        self.assertEqual((report["pipeline_status"], report["frame_reconciliation_status"],
                          report["measurement_validation_status"], report["qualification_status"]),
                         ("PASS", "PASS", "PASS", "PASS"))
        self.assertEqual(report["performance_target_status"], "MISSED")
        self.assertEqual(report["frame_counts"]["verified"], 2)
        self.assertEqual(report["frame_counts"]["steady_state_verified"], 1)

    def test_client_can_verify_before_credit_observation(self):
        delayed = self.evidence.replace(b",100028376048\n", b",100029823934\n")
        report = self.report(delayed)
        self.assertEqual(report["qualification_status"], "PASS")
        self.assertEqual(report["delivery_timing_basis"], "POST_WRITE_ENCODER_CREDIT_OBSERVED")
        credit_before_send = self.report(self.evidence.replace(b",100028376048\n", b",100025846346\n"))
        self.assertEqual(credit_before_send["measurement_error"], "INVALID_CREDIT_TIMING")

    def test_half_open_window_and_endpoint_events(self):
        at_end = self.evidence.replace(b",100029823933,", b",110000000000,")
        report = self.report(at_end)
        self.assertEqual(report["measurement_error"], "NO_IN_WINDOW_VERIFICATIONS")
        self.assertEqual(report["frame_reconciliation_status"], "PASS")
        at_start = self.evidence.replace(b",100002078514,100022220074,22206239,",
                                         b",100000000000,100022220074,22220074,")
        self.assertEqual(self.report(at_start)["actual_generated_fps"], 0.1)
        credit_at_end = self.evidence.replace(b",100028376048\n", b",110000000000\n")
        report = self.report(credit_at_end)
        self.assertEqual(report["actual_delivered_fps"], 0)
        self.assertEqual(report["actual_verified_fps"], 0.1)

    def test_equal_precise_timestamps_and_negative_implied_duration(self):
        # A zero-duration relay clock observation can tie its credit.
        same = self.evidence.replace(b"100025846347,646419,100028376048", b"100025846347,0,100025846347")
        self.assertEqual(self.report(same)["qualification_status"], "PASS")
        invalid = self.report(self.evidence.replace(b",816783,0,", b",1000000000000,0,"))
        self.assertEqual(invalid["measurement_error"], "INVALID_VERIFICATION_TIMING")
        self.assertEqual(invalid["measurement_diagnostic"]["sequence"], 1)
        regression = self.report(self.evidence.replace(b",110049473055,", b",100029823932,"))
        self.assertEqual(regression["measurement_error"], "TIMESTAMP_REGRESSION")
        self.assertEqual(regression["measurement_diagnostic"]["metric"], "client_verification")

    def test_client_activation_after_verification_begins_is_invalid(self):
        report = self.report(self.evidence.replace(b",100000044524\n", b",100029007151\n"))
        diag = report["measurement_diagnostic"]
        self.assertEqual(diag["code"], "INVALID_CLIENT_ACTIVATION_TIMING")
        self.assertEqual(diag["sequence"], 1)
        self.assertEqual(diag["values"]["first_verification_start_ns"], 100029007150)
        self.assertEqual(report["frame_reconciliation_status"], "PASS")

    def test_missing_mandatory_evidence_is_typed(self):
        for key in ("BENCH_WINDOW", "BENCH_ACTIVATION", "BENCH_PEER_CLIENT_ACTIVE", "BENCH_PEER_TCP_TX",
                    "BENCH_CAPTURE", "BENCH_RECEIVED", "BENCH_RELAY", "BENCH_PEER_VERIFIED", "BENCH_PEER_WRITTEN"):
            with self.subTest(key=key):
                log = b"".join(line for line in self.evidence.splitlines(keepends=True)
                               if not line.startswith((key + "=").encode()))
                report = self.report(log)
                self.assertEqual(report["qualification_status"], "FAIL")
                diag = report["measurement_diagnostic"]
                self.assertEqual((diag["kind"], diag["metric"], diag["observed_count"]), ("MISSING", key, 0))
                self.assertGreater(diag["expected_count"], 0)

    def test_protocol_failure_after_complete_frame_evidence_does_not_qualify(self):
        failed = self.evidence.replace(b"RDP_CASE_POSITIVE=PASS", b"RDP_CASE_POSITIVE=FAIL")
        for log, code in ((failed, 0), (self.evidence, 1)):
            report = self.report(log, code)
            self.assertEqual(report["pipeline_status"], "FAIL")
            self.assertEqual(report["frame_reconciliation_status"], "PASS")
            self.assertEqual(report["qualification_status"], "FAIL")
            self.assertIsNone(report["actual_verified_fps"])

    def test_worker_failure_is_reported_before_missing_stream_totals(self):
        log = (b'{"stage": "capture_exit", "status": "REAPED", "exit_code": -15}\n'
               b'{"stage": "sandbox_exit", "status": "FAIL", "code": 1}\n'
               b'{"stage": "scratch_cleanup", "status": "PASS"}\n')
        report = self.report(log, 1)
        self.assertEqual(report["pipeline_status"], "FAIL")
        self.assertEqual(report["qualification_status"], "FAIL")
        self.assertEqual(report["frame_reconciliation_status"], "NOT_EVALUATED")
        diagnostic = report["measurement_diagnostic"]
        self.assertEqual((diagnostic["code"], diagnostic["metric"]), ("CAPTURE_WORKER_FAILED", "sandbox_exit"))
        self.assertEqual(diagnostic["values"], {"worker_exit_code": 1})
        self.assertEqual(self.report(b"")["measurement_diagnostic"]["metric"], "STREAM_TOTALS")

    def test_pipeline_failure_survives_late_export_reset_and_missing_totals(self):
        reset = b"BENCH_FRAME_FAILURE=FRAME_RDP_CONNECTION_FAILED,server_connection,LOCAL,-,180,-,-,8294400,300,0,CONNECTION_RESET\n"
        receive = b"BENCH_FRAME_FAILURE=FRAME_CLIENT_RECEIVE_FAILED,client_receive,LOCAL,-,179,-,-,8294400,200,-,EVENT_PROCESSING\n"
        cancelled = b"BENCH_FRAME_FAILURE=FRAME_CHANNEL_CANCELLED,capture_header,READ,181,-,96,0,8294400,100,50,CANCELLED\n"
        with redirect_stdout(io.StringIO()) as events, self.assertRaises(qualify.BenchmarkDiagnosticError):
            qualify.export_benchmark_diagnostics(io.BytesIO(receive + b"BENCH_VERIFIED=bad"),
                                                 io.BytesIO(reset), self.settings)
        exported = events.getvalue().encode()
        self.assertIn(receive, exported)
        self.assertIn(reset, exported)
        report = self.report(cancelled + reset + receive, 1)
        self.assertEqual(report["first_frame_failure"]["code"], "FRAME_CLIENT_RECEIVE_FAILED")
        self.assertEqual(report["measurement_diagnostic"]["metric"], "STREAM_TOTALS")
        self.assertIsNone(report["actual_verified_fps"])
        self.assertEqual(self.report(self.evidence + receive)["qualification_status"], "FAIL")

    def test_build_and_runtime_have_distinct_deadlines(self):
        for marker, code in (("", "BUILD_TIMEOUT"), ("print('BENCHMARK_BUILD_STATUS=PASS', flush=True); ",
                                                    "RUN_TIMEOUT")):
            with self.subTest(stage=code), self.assertRaises(benchmark.BenchmarkTimeout) as failure:
                benchmark.capture_log([sys.executable, "-c", marker + "import time; time.sleep(3)"],
                                      io.BytesIO(), 0.3, 4096, run_timeout=0.1)
            self.assertEqual(failure.exception.code, code)

    def test_process_sample_missing_exit_in_window_and_valid_drain(self):
        early = self.evidence.replace(b"BENCH_USAGE=client,109999999999,0.02,2048\n", b"")
        missing = self.report(early)
        self.assertEqual(missing["measurement_error"], "PROCESS_SAMPLES_MISSING")
        self.assertEqual(missing["measurement_diagnostic"]["observed_count"], 1)
        stopped = self.report(early + b"BENCH_USAGE_STOPPED=client,100100000000\n")
        self.assertEqual(stopped["measurement_error"], "PROCESS_STOPPED_IN_WINDOW")
        drained = self.report(self.evidence + b"BENCH_USAGE_STOPPED=client,110050000000\n")
        self.assertEqual(drained["qualification_status"], "PASS")

    def test_sampling_checks_process_exit_independently_for_each_peer(self):
        client = Mock(pid=100)
        server = Mock(pid=101)
        client.poll.side_effect = (None, None, 0)
        server.poll.return_value = 1
        with (patch.object(qualify, "benchmark_usage") as sample, patch.object(qualify.time, "sleep"),
              redirect_stdout(io.StringIO()) as events):
            qualify.sample_rdp_processes(client, server, qualify.time.monotonic() + 1, self.settings)
        self.assertEqual([call.args[:2] for call in sample.call_args_list], [("client", 100), ("client", 100)])
        self.assertIn("BENCH_USAGE_STOPPED=server,", events.getvalue())
        self.assertIn("BENCH_USAGE_STOPPED=client,", events.getvalue())

    def test_peer_and_outer_truncation_are_reported(self):
        settings = self.settings
        client = b"BENCH_CLIENT_ACTIVE=2,3\nBENCH_VERIFIED=1,10,1,1,0"
        for data, code in ((client, "DIAGNOSTIC_INCOMPLETE_LINE"),
                           (b"x" * (benchmark.POLICY["peer_file_budget"]("client", settings.max_sequence) + 1),
                            "DIAGNOSTIC_BYTE_LIMIT")):
            with (redirect_stdout(io.StringIO()) as events,
                  self.assertRaises(qualify.BenchmarkDiagnosticError)):
                qualify.export_benchmark_diagnostics(io.BytesIO(data), io.BytesIO(), settings)
            report = self.report(self.evidence + events.getvalue().encode())
            self.assertEqual(report["measurement_error"], code)
            self.assertEqual(report["measurement_diagnostic"]["kind"], "TRUNCATED")
            self.assertEqual(report["pipeline_status"], "PASS")
        with self.assertRaises(benchmark.RawLogLimitError):
            buffer = io.BytesIO()
            benchmark.capture_log([sys.executable, "-c", "print('x' * 128)"], buffer, 3, 128)
        self.assertEqual(len(buffer.getvalue()), 128)
        report = self.report(self.evidence + b"BENCHMARK_RUN_ERROR=RAW_LOG_TRUNCATED\n", 1)
        self.assertEqual(report["measurement_error"], "RAW_LOG_TRUNCATED")

    def test_maximum_peer_record_collection_and_count_overflow(self):
        settings = profile("3840x2160", 0, 120)
        policy = benchmark.POLICY
        max_num = str(benchmark.U64_MAX).encode()
        files = {}
        for role in ("client", "server"):
            records = []
            for event, (columns, count) in policy["peer_events"](role, settings.max_sequence).items():
                records.append((f"BENCH_{event}=".encode() + b",".join([max_num] * columns) + b"\n") * count)
            files[role] = b"".join(records)
            self.assertEqual(len(files[role]), policy["peer_diagnostic_bytes"](role, settings.max_sequence))
        with redirect_stdout(io.StringIO()) as events:
            qualify.export_benchmark_diagnostics(io.BytesIO(files["client"]), io.BytesIO(files["server"]), settings)
        collected = events.getvalue().encode()
        self.assertEqual(len(benchmark.numbers(collected, "BENCH_PEER_VERIFIED", 5, settings.max_sequence)),
                         settings.max_sequence)
        with (redirect_stdout(io.StringIO()) as events, self.assertRaises(qualify.BenchmarkDiagnosticError)):
            qualify.export_benchmark_diagnostics(io.BytesIO(files["client"] + b"BENCH_VERIFIED=1,2,3,4,5\n"),
                                                 io.BytesIO(files["server"]), settings)
        self.assertIn("DIAGNOSTIC_RECORD_LIMIT,VERIFIED,28801,28802", events.getvalue())

    def test_failed_serialization_never_publishes_prerequisite(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            with self.assertRaises(ValueError):
                benchmark.serialize(self.report() | {"latency": {"invalid": float("nan")}}, directory)
            self.assertEqual(list(directory.iterdir()), [])
            link = os.link

            def fail_json_publish(source, destination):
                if destination.suffix == ".json":
                    raise OSError("publish failed")
                return link(source, destination)

            with patch.object(benchmark.os, "link", side_effect=fail_json_publish):
                with self.assertRaises(OSError):
                    benchmark.serialize(self.report(), directory)
            self.assertEqual(list(directory.iterdir()), [])
