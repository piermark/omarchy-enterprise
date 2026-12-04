# SPDX-License-Identifier: MIT
"""Offline tests of the streaming wire, mailbox and credit loop."""

from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import socket
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import qualify


def wire(seq=1, *, width=320, size=qualify.FRAME_LIMIT, generation=1):
    payload = bytes(qualify.FRAME_LIMIT)
    metadata = qualify.STREAM_METADATA.pack(b"OES1", width, 240, 1, 1280, size,
                                           seq, generation, seq + 1, seq, 0)
    return metadata + hashlib.sha256(metadata + payload).digest() + payload


def pair(stack):
    endpoints = tuple(stack.enter_context(sock) for sock in socket.socketpair())
    for endpoint in endpoints:
        endpoint.settimeout(2)
    return endpoints


def start(target):
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


class StreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ExitStack() as stack:
            sender, reader = pair(stack)
            try:
                sender.sendall(b"K")
                if reader.recv(1) != b"K":
                    raise AssertionError("UNIX socketpair probe returned unexpected data")
                sender.shutdown(socket.SHUT_WR)
            except PermissionError as exc:
                raise unittest.SkipTest(f"UNIX socketpair I/O is blocked: {exc}") from exc

    def test_invalid_allocation_fields_rejected_before_payload_read(self):
        for fields in ({"width": 2**32 - 1}, {"size": 2**32 - 1}, {"generation": 2}):
            with self.subTest(fields=fields), ExitStack() as stack:
                sender, reader = pair(stack)
                sender.sendall(wire(**fields)[:qualify.STREAM_HEADER_SIZE])
                with self.assertRaises(ValueError):
                    qualify.read_stream_frame(reader, (0, 0), 1, message_timeout=0.05)

    def test_regression_partial_header_partial_payload_and_digest(self):
        data = wire()
        for fragment, previous, error in (
                (data[:96], (1, 0), ValueError), (data[:96], (0, 2), ValueError),
                (data[:7], (0, 0), EOFError), (data[:-1], (0, 0), EOFError),
                (data[:-1] + b"\1", (0, 0), ValueError)):
            with self.subTest(length=len(fragment), previous=previous), ExitStack() as stack:
                sender, reader = pair(stack)
                def write():
                    sender.sendall(fragment)
                    sender.shutdown(socket.SHUT_WR)
                writer = start(write)
                with self.assertRaises(error):
                    qualify.read_stream_frame(reader, previous, 1)
                writer.join(2)
                self.assertFalse(writer.is_alive())

    def test_live_partial_message_expires(self):
        with ExitStack() as stack:
            sender, reader = pair(stack)
            sender.sendall(wire()[:97])
            with self.assertRaises(TimeoutError):
                qualify.read_stream_frame(reader, (0, 0), 1, message_timeout=0.04)

    def test_slow_consumer_gets_latest_frame_with_bounded_depth(self):
        with ExitStack() as stack:
            sender, reader = pair(stack)
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(reader, mailbox)
            thread = start(receiver.run)
            for seq in range(1, 4):
                sender.sendall(wire(seq))
            sender.shutdown(socket.SHUT_WR)
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertIsNone(receiver.failure)
            self.assertEqual((receiver.produced, receiver.replaced, mailbox.peak_depth), (3, 2, 1))
            self.assertEqual(mailbox.take(0).sequence, 3)
            self.assertIsNone(mailbox.take(0))

    def test_unexpected_producer_shutdown_revokes_pending_work(self):
        with ExitStack() as stack:
            sender, reader = pair(stack)
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(reader, mailbox)
            thread = start(receiver.run)
            sender.sendall(wire())
            sender.close()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertIsInstance(receiver.failure, EOFError)
            self.assertTrue(mailbox.closed)
            self.assertIsNone(mailbox.take(0))

    def test_consumer_disconnect_then_receiver_cancellation(self):
        with ExitStack() as stack:
            _, capture = pair(stack)
            rdp, client = pair(stack)
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(capture, mailbox)
            thread = start(receiver.run)
            client.close()
            with self.assertRaises(ValueError):
                qualify.relay_frames(capture, rdp, mailbox, receiver,
                                     SimpleNamespace(poll=lambda: None), timeout=1)
            capture.shutdown(socket.SHUT_RDWR)
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertIsInstance(receiver.failure, EOFError)

    def test_early_encoder_credit_does_not_block_fixture_ack(self):
        def peer():
            try:
                client.sendall(b"R")
                for seq in range(1, 4):
                    frame = qualify.read_stream_frame(client, (seq - 1, seq), 2)
                    if seq < 3:
                        client.sendall(b"R")
                    client.sendall(bytes([ord("0") + frame.sequence]))
            except (OSError, ValueError, EOFError) as exc:
                failures.append(exc)

        def fixture():
            try:
                for seq in range(1, 4):
                    producer.sendall(wire(seq))
                    if producer.recv(1) != (b"Q" if seq == 3 else bytes([ord("0") + seq])):
                        raise ValueError("Unexpected fixture acknowledgement")
                producer.shutdown(socket.SHUT_WR)
            except (OSError, ValueError) as exc:
                failures.append(exc)

        failures = []
        with ExitStack() as stack:
            capture, producer = pair(stack)
            capture.settimeout(None)
            rdp, client = pair(stack)
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(capture, mailbox)
            threads = [start(target) for target in (receiver.run, fixture, peer)]
            with redirect_stdout(io.StringIO()):
                delivered = qualify.relay_frames(capture, rdp, mailbox, receiver,
                                                 SimpleNamespace(poll=lambda: None), timeout=3)
            for thread in threads:
                thread.join(2)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual(failures, [])
            self.assertIsNone(receiver.failure)
            self.assertEqual((delivered, receiver.produced, receiver.replaced), (3, 3, 0))

    def test_stalled_consumer_expires(self):
        with ExitStack() as stack:
            capture, _ = pair(stack)
            rdp, _ = pair(stack)
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(capture, mailbox)
            start_ns = time.monotonic()
            with self.assertRaises(RuntimeError):
                qualify.relay_frames(capture, rdp, mailbox, receiver,
                                     SimpleNamespace(poll=lambda: None), timeout=0.05)
            self.assertLess(time.monotonic() - start_ns, 1)

class StreamUnitTests(unittest.TestCase):
    def test_assembly_bounds_prefix_before_allocating_payload(self):
        for data, error in ((wire(width=2**32 - 1), ValueError), (wire()[:-1], EOFError),
                            (wire()[:-1] + b"\1", ValueError), (wire(), None)):
            with self.subTest(error=error):
                source = io.BytesIO(data)
                channel = Mock()
                channel.recv_into.side_effect = lambda view, *_: source.readinto(view)
                with patch.object(qualify.select, "select", return_value=((channel,), (), ())):
                    if error is None:
                        self.assertEqual(qualify.read_stream_frame(channel, (0, 0), 1).data,
                                         bytes(qualify.FRAME_LIMIT))
                    else:
                        with self.assertRaises(error):
                            qualify.read_stream_frame(channel, (0, 0), 1)
                if data[4:8] != (320).to_bytes(4, "little"):
                    self.assertEqual(source.tell(), qualify.STREAM_HEADER_SIZE)

    def test_receiver_keeps_only_latest_and_fails_on_abrupt_producer_exit(self):
        channel = Mock()
        channel.recv.return_value = b""
        frames = [Mock(spec=qualify.StreamFrame, sequence=index, captured_ns=index + 10)
                  for index in range(1, 4)]
        for entries, expected in ((frames, None), ([frames[0], EOFError()], EOFError)):
            mailbox = qualify.FrameQueue()
            receiver = qualify.CaptureReceiver(channel, mailbox)
            with (patch.object(qualify, "read_stream_frame", side_effect=entries),
                  patch.object(qualify.select, "select", return_value=((channel,), (), ()))):
                receiver.run()
            if expected is None:
                self.assertIsNone(receiver.failure)
                self.assertEqual((receiver.produced, receiver.replaced, mailbox.peak_depth), (3, 2, 1))
                self.assertIs(mailbox.take(0), frames[-1])
            else:
                self.assertIsInstance(receiver.failure, expected)
                self.assertTrue(mailbox.closed)
            self.assertIsNone(mailbox.take(0))

    def test_credit_may_arrive_before_acknowledgement(self):
        mailbox = qualify.FrameQueue()
        capture, rdp = Mock(), Mock()
        sequences = iter(range(1, 4))
        def publish():
            sequence = next(sequences, None)
            if sequence is not None:
                mailbox.publish(Mock(spec=qualify.StreamFrame, sequence=sequence, data=b"pixels",
                                     header=b"header", captured_ns=20, start_ns=10, conversion_ns=2))
        def advance(*_):
            publish()
            return 1
        capture.send.side_effect = advance
        rdp.recv.side_effect = [b"R", b"R", b"1", b"R", b"2", b"3"]
        publish()
        with redirect_stdout(io.StringIO()):
            count = qualify.relay_frames(capture, rdp, mailbox, SimpleNamespace(failure=None),
                                         SimpleNamespace(poll=lambda: None), timeout=1)
        self.assertEqual(count, 3)
        self.assertEqual([call.args[0] for call in capture.send.call_args_list], [b"1", b"2", b"Q"])
        self.assertEqual(rdp.sendall.call_count, 6)

    def test_disconnect_during_stream_and_stall_fail_boundedly(self):
        for result, error in ((b"", ValueError), (TimeoutError(), RuntimeError)):
            with self.subTest(result=result):
                capture, rdp = Mock(), Mock()
                mailbox = qualify.FrameQueue()
                if isinstance(result, Exception):
                    def stall(*_):
                        time.sleep(0.005)
                        raise result
                    rdp.recv.side_effect = stall
                else:
                    rdp.recv.side_effect = [b"R", result]
                    mailbox.publish(Mock(spec=qualify.StreamFrame, sequence=1, data=b"pixels",
                                         header=b"header", captured_ns=20, start_ns=10, conversion_ns=2))
                begin = time.monotonic()
                with redirect_stdout(io.StringIO()), self.assertRaises(error):
                    qualify.relay_frames(capture, rdp, mailbox, SimpleNamespace(failure=None),
                                         SimpleNamespace(poll=lambda: None), timeout=0.02)
                self.assertLess(time.monotonic() - begin, 1)
                if result == b"":
                    self.assertEqual(rdp.sendall.call_count, 2)
                capture.send.assert_not_called()

    def test_relay_failure_reaps_both_namespaces_and_closes_all_descriptors(self):
        processes = [Mock(), Mock()]
        for process in processes:
            process.poll.return_value = None
        endpoints = []
        socketpair = socket.socketpair

        def track_pair():
            pair = socketpair()
            endpoints.extend(pair)
            return pair

        def mark_ready(receiver):
            receiver.ready.set()

        with (patch.object(qualify.socket, "socketpair", side_effect=track_pair),
              patch.object(qualify, "sandbox", return_value=["rdp-worker"]),
              patch.object(qualify.subprocess, "Popen", side_effect=processes),
              patch.object(qualify.CaptureReceiver, "run", mark_ready),
              patch.object(qualify, "relay_frames", side_effect=ValueError("consumer disconnected"))):
            with self.assertRaisesRegex(ValueError, "consumer disconnected"):
                qualify.launch_streaming("server", "client", "capture", "library", "0" * 64)
        self.assertEqual([endpoint.fileno() for endpoint in endpoints], [-1] * 4)
        for process in processes:
            process.terminate.assert_called_once()
            process.wait.assert_called_once()

    def test_verified_sequences_and_timestamps_must_be_ordered(self):
        client = io.BytesIO(b"STREAM_VERIFIED=1,10\nSTREAM_VERIFIED=2,20\nSTREAM_VERIFIED=3,30\n")
        server = b"STREAM_WRITTEN_SEQUENCE=1\nSTREAM_WRITTEN_SEQUENCE=2\nSTREAM_WRITTEN_SEQUENCE=3\n"
        with redirect_stdout(io.StringIO()):
            qualify.verify_stream_diagnostics(client, io.BytesIO(server))
        with self.assertRaises(RuntimeError):
            qualify.verify_stream_diagnostics(client, io.BytesIO(server.replace(b"=2", b"=1")))

    def test_benchmark_export_uses_peer_ownership_and_preserves_file_order(self):
        client = io.BytesIO(b"BENCH_CLIENT_ACTIVE=2,3\nBENCH_VERIFIED=2,40,1,1,0\n"
                            b"BENCH_WRITTEN=9,1,1,1\nBENCH_VERIFIED=1,20,1,0,0\n"
                            b"BENCH_PAINT_COUNTS=2,2,0,0,0,0,1\n")
        server = io.BytesIO(b"BENCH_WRITTEN=1,5,50,5\nBENCH_VERIFIED=7,30,1,1,0\n"
                            b"BENCH_WRITTEN=2,10,100,10\nBENCH_TCP_TX=150,100\n")
        with redirect_stdout(io.StringIO()) as events:
            qualify.export_benchmark_diagnostics(client, server, SimpleNamespace(max_sequence=4))
        self.assertEqual(events.getvalue().splitlines(), [
            "BENCH_PEER_CLIENT_ACTIVE=2,3", "BENCH_PEER_VERIFIED=2,40,1,1,0",
            "BENCH_PEER_VERIFIED=1,20,1,0,0", "BENCH_PEER_PAINT_COUNTS=2,2,0,0,0,0,1",
            "BENCH_PEER_WRITTEN=1,5,50,5", "BENCH_PEER_WRITTEN=2,10,100,10",
            "BENCH_PEER_TCP_TX=150,100",
        ])

    def test_benchmark_export_requires_complete_success_evidence_and_bounds_fields(self):
        profile = SimpleNamespace(max_sequence=4)
        with self.assertRaises(ValueError):
            qualify.export_benchmark_diagnostics(io.BytesIO(), io.BytesIO(), profile)
        with redirect_stdout(io.StringIO()) as events:
            qualify.export_benchmark_diagnostics(io.BytesIO(b"BENCH_PAINT_COUNTS=1,1,0,1,0,0,0\n"),
                                                 io.BytesIO(), profile, complete=False)
        self.assertEqual(events.getvalue(), "BENCH_PEER_PAINT_COUNTS=1,1,0,1,0,0,0\n")
        with self.assertRaises(ValueError):
            qualify.export_benchmark_diagnostics(io.BytesIO(b"BENCH_VERIFIED=1,2,broken\n"),
                                                 io.BytesIO(), profile, complete=False)
