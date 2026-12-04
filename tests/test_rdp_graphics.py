# SPDX-License-Identifier: MIT
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, create_autospec, patch

from oe import rdp_encoders, rdp_workstation_policy, remote_desktop
from oe.rdp_graphics import Capture, Encoder, GraphicalAgent, I420Frame, Input, Size, map_pointer
from oe.rdp_handover import Desktop, Protection, Seat
from oe.remote_session_model import ResourceUsage, SessionState
from test_rdp_workstation import BINDINGS, LOGONS, POLICY, ROLES


SIZE = Size(320, 240)
IDR = b"\x00\x00\x00\x01\x67sps\x00\x00\x01\x68pps\x00\x00\x01\x65idr"


def image(size=SIZE, luma=48):
    area = size.width * size.height
    return I420Frame(size, bytes((luma,)) * area + bytes((128,)) * (area // 2))


class GraphicsTests(unittest.TestCase):
    def setUp(self):
        self.authorize = Mock(return_value=True)
        self.capture = create_autospec(Capture, instance=True, spec_set=True)
        self.capture.configure.return_value = SIZE
        self.capture.capture.return_value = image()
        self.input = create_autospec(Input, instance=True, spec_set=True)
        self.encoder = create_autospec(Encoder, instance=True, spec_set=True)
        self.encoder.encode.return_value = IDR
        self.factory = Mock(return_value=self.encoder)

    def agent(self, **kwargs):
        agent = GraphicalAgent(authorize=self.authorize, capture=self.capture, input_sink=self.input,
                               encoder_factory=self.factory, size=SIZE, **kwargs)
        self.addCleanup(agent.shutdown)
        return agent

    def test_authorization_and_revocation_precede_capture_and_input(self):
        self.authorize.return_value = False
        with self.assertRaises(PermissionError):
            self.agent()
        self.capture.configure.assert_not_called()
        self.factory.assert_not_called()
        self.authorize.return_value = True
        agent = self.agent()
        self.authorize.return_value = False
        for action in (agent.capture_frame, agent.next_frame, lambda: agent.key(29, True, True)):
            with self.assertRaises(PermissionError):
                action()
        self.capture.capture.assert_not_called()
        self.input.key.assert_not_called()

    def test_revocation_during_encode_prevents_delivery(self):
        agent = self.agent()

        def encode(_):
            self.authorize.return_value = False
            return IDR

        self.encoder.encode.side_effect = encode
        with self.assertRaises(PermissionError):
            agent.capture_frame()
        self.assertEqual(agent.encoded_bytes, 0)

    def test_bounded_queue_and_memory_accounting(self):
        agent = self.agent(queue_limit=2)
        for _ in range(5):
            self.assertTrue(agent.capture_frame())
        self.assertEqual(agent.dropped_frames, 3)
        self.assertEqual(agent.usage(ResourceUsage(1, 2, 3)), ResourceUsage(2 * len(IDR), 2, 3))
        self.assertEqual([agent.next_frame().sequence for _ in range(2)], [4, 5])
        self.assertIsNone(agent.next_frame())
        self.assertEqual(agent.encoded_bytes, 5 * len(IDR))

    def test_transactional_resize_and_stale_capture_rejection(self):
        larger = Size(640, 480)
        agent = self.agent(dynamic_resize=True)
        agent.capture_frame()
        new_encoder = create_autospec(Encoder, instance=True)
        new_encoder.encode.return_value = IDR
        self.factory.return_value = new_encoder
        self.capture.configure.side_effect = OSError("resize unavailable")
        with self.assertRaises(OSError):
            agent.resize(larger)
        self.assertEqual(agent.size, SIZE)
        self.assertEqual(agent.next_frame().generation, 1)
        new_encoder.close.assert_called_once()
        agent.capture_frame()
        self.capture.configure.side_effect = None
        self.factory.return_value = create_autospec(Encoder, instance=True)
        self.factory.return_value.encode.return_value = IDR
        agent.resize(larger)
        self.assertIsNone(agent.next_frame())
        with self.assertRaises(ValueError):
            agent.capture_frame()
        self.capture.capture.return_value = image(larger)
        agent.capture_frame()
        self.assertEqual(agent.next_frame().generation, 2)

    def test_input_release_after_partial_send_and_retry_shutdown(self):
        activity = Mock()
        agent = self.agent(on_input=activity)
        agent.key(29, True, True)
        agent.button(0, True)
        agent.motion(0, 0)
        agent.scroll(1, -2)
        self.assertEqual(activity.call_count, 4)
        self.input.key.side_effect = OSError("sink interruption")
        with self.assertRaises(OSError):
            agent.key(42, False, True)
        self.input.close.side_effect = OSError("device still live")
        with self.assertRaisesRegex(RuntimeError, "cleanup pending"):
            agent.shutdown()
        self.capture.close.assert_called_once()
        self.encoder.close.assert_called_once()
        self.input.key.assert_any_call(42, False, False)
        self.input.key.assert_any_call(29, True, False)
        self.input.button.assert_called_with(0, False)
        self.input.key.side_effect = self.input.close.side_effect = None
        agent.shutdown()
        self.assertEqual(self.input.close.call_count, 2)
        self.assertEqual(self.capture.close.call_count, 1)
        with self.assertRaises(RuntimeError):
            agent.button(0, True)

    def test_dimensions_input_and_letterbox_mapping(self):
        agent = self.agent()
        with self.assertRaises(PermissionError):
            agent.resize(Size(640, 480))
        for dimensions in ((321, 240), (640, 2162), (False, 240)):
            with self.subTest(dimensions=dimensions), self.assertRaises(ValueError):
                Size(*dimensions)
        with self.assertRaises(ValueError):
            agent.motion(320, 10)
        with self.assertRaises(ValueError):
            agent.key(0, True, False)
        wide = Size(640, 360)
        self.assertEqual(map_pointer(wide, SIZE, 0, 0), (0, 0))
        self.assertEqual(map_pointer(wide, SIZE, 319, 239), (639, 359))
        self.assertEqual(map_pointer(wide, SIZE, 160, 120), (320, 180))

    def test_vaapi_scope_and_software_fallback(self):
        with patch("oe.rdp_encoders.subprocess.run") as command:
            with self.assertRaises(rdp_encoders.EncoderUnavailable):
                rdp_encoders.Vaapi(None, SIZE, 1_000_000, 30)
            command.assert_not_called()
            selected = rdp_encoders.Vaapi("/dev/dri/renderD128", SIZE, 1_000_000, 30)
            command.return_value = subprocess.CompletedProcess([], 0, stdout=IDR)
            self.assertEqual(selected.encode(image()), IDR)
            self.assertIn("/dev/dri/renderD128", command.call_args.args[0])
            self.assertIn("h264_vaapi", command.call_args.args[0])
            command.return_value = subprocess.CompletedProcess([], 1)
            hardware = Mock(return_value=selected)
            software = Mock(return_value=self.encoder)
            auto = rdp_encoders.AutomaticEncoder(hardware, software)
            self.assertEqual(auto.encode(image()), IDR)
            self.assertEqual(auto.encode(image()), IDR)
            self.assertEqual(auto.backend, "software")
            hardware.assert_called_once()
            software.assert_called_once()
            self.assertEqual(command.call_count, 2)
            auto.close()
            self.encoder.close.assert_called_once_with()

    def test_rejects_access_units_without_parameter_sets_and_idr(self):
        for invalid in (b"\x00\x00\x01\x65", b"prefix" + IDR, IDR[:-4],
                        b"\x00\x00\x01\x65" + IDR):
            with self.subTest(invalid=invalid), self.assertRaises(rdp_encoders.EncoderUnavailable):
                rdp_encoders._access_unit(invalid)


class OpenH264Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required = ("c++", "pkg-config", "ffprobe")
        if any(shutil.which(command) is None for command in required):
            raise unittest.SkipTest("OpenH264 build and stream inspection tools are required")
        if subprocess.run(["pkg-config", "--exists", "openh264"], check=False).returncode:
            raise unittest.SkipTest("OpenH264 headers and shared library are required")
        temp = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.work = Path(temp)
        cls.library = cls.work / "rdp-openh264.so"
        source = Path(__file__).resolve().parents[1] / "tools/rdp-openh264.cpp"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "openh264"], text=True)
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2", "-fPIC", "-shared",
                        str(source), "-o", str(cls.library), *shlex.split(flags)], check=True, timeout=30)

    def test_software_avc420_is_independently_decodable_across_frames(self):
        factory = rdp_encoders.encoder_factory("software", library=self.library, bitrate=1_000_000)
        encoder = factory(SIZE)
        self.addCleanup(encoder.close)
        for index, luma in enumerate((16, 160, 235)):
            single = self.work / f"frame-{index}.h264"
            single.write_bytes(encoder.encode(image(luma=luma)))
            evidence = subprocess.check_output(
                ["ffprobe", "-v", "error", "-f", "h264", "-show_frames", "-show_entries",
                 "frame=width,height,pix_fmt,key_frame", "-of", "json", str(single)],
                timeout=10,
            )
            self.assertEqual(json.loads(evidence)["frames"],
                             [{"key_frame": 1, "width": 320, "height": 240, "pix_fmt": "yuv420p"}])

    def test_policy_broker_and_graphical_agent_share_a_revocable_attachment(self):
        values = remote_desktop.validate(POLICY | {"hypr_rdp": {"resolution": "320x240",
                                                                  "h264_backend": "auto"}})
        desktop = Desktop("synthetic-rdp-1100", "synthetic-seat")
        seat = create_autospec(Seat, instance=True)
        seat.supports_selective_handover.return_value = True
        seat.observe.return_value = desktop
        seat.independent_protection.return_value = Protection(desktop, True, True, True)
        seat.agent_healthy.return_value = True
        seat.desktop_retired.return_value = False
        now = 0
        broker = rdp_workstation_policy.fixture_broker(values, seat, BINDINGS, ROLES, clock=lambda: now)
        lease = broker.open(LOGONS[0])
        capture = create_autospec(Capture, instance=True)
        capture.configure.return_value = SIZE
        capture.capture.return_value = image()
        sink = create_autospec(Input, instance=True)
        agent = rdp_workstation_policy.fixture_agent(
            values, broker=broker, lease=lease, capture=capture, input_sink=sink, library=self.library,
        )
        self.addCleanup(agent.shutdown)
        idle_deadline = values["idle_timeout"]
        now = idle_deadline - 1
        self.assertTrue(agent.capture_frame())
        self.assertTrue(agent.next_frame().annex_b)
        agent.key(29, True, True)
        now = idle_deadline
        self.assertTrue(agent.capture_frame())
        now = idle_deadline * 2 - 1
        with self.assertRaises(ValueError):
            agent.next_frame()
        self.assertEqual(broker.lifecycle[-1].state, SessionState.DISCONNECTED)
        agent.shutdown()
        sink.key.assert_called_with(29, True, False)
        seat.start_agent.assert_called_once_with(desktop)
