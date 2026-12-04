# SPDX-License-Identifier: MIT
"""OpenH264 software and explicitly scoped FFmpeg VA-API AVC420 adapters."""

import ctypes
from functools import lru_cache
from pathlib import Path
import re
import subprocess

from .rdp_graphics import I420Frame, MAX_BITRATE, MAX_FRAME_BYTES


ANNEX_B = re.compile(rb"\x00\x00(?:\x00)?\x01")


@lru_cache(maxsize=1)
def host_capabilities():
    """Inspect PCI vendors and render nodes without opening devices."""
    devices = []
    for node in sorted(Path("/sys/class/drm").glob("renderD*")):
        try:
            vendor = (node / "device/vendor").read_text().strip()
        except OSError:
            vendor = None
        devices.append({"vendor": {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA"}.get(vendor),
                        "device_node_present": (Path("/dev/dri") / node.name).exists()})
    return {"render_devices": devices, "openh264": "compiled into the pinned engine",
            "vaapi": "requires a permitted render node and qualified driver",
            "nvidia_encoder": "UNAVAILABLE", "hardware_avc444": "UNAVAILABLE"}


class EncoderUnavailable(RuntimeError):
    """The selected encoder could not produce a usable access unit."""


def _access_unit(payload):
    if not 0 < len(payload) <= MAX_FRAME_BYTES or not ANNEX_B.match(payload):
        raise EncoderUnavailable("Invalid AVC420 access unit")
    units = [segment[0] & 31 for segment in ANNEX_B.split(payload) if segment]
    if 5 not in units or not {7, 8} <= set(units[:units.index(5)]):
        raise EncoderUnavailable("AVC420 access unit lacks SPS, PPS or IDR")
    return payload


class OpenH264:
    def __init__(self, library, size, bitrate, fps):
        path = Path(library)
        if not path.is_absolute():
            raise ValueError("Expected an explicit OpenH264 adapter path")
        try:
            self._lib = ctypes.CDLL(str(path))
            self._lib.oe_openh264_create.argtypes = [ctypes.c_int] * 4
            self._lib.oe_openh264_create.restype = ctypes.c_void_p
            self._lib.oe_openh264_encode.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t,
                                                     ctypes.c_void_p, ctypes.c_size_t]
            self._lib.oe_openh264_encode.restype = ctypes.c_size_t
            self._lib.oe_openh264_destroy.argtypes = [ctypes.c_void_p]
            self._lib.oe_openh264_destroy.restype = None
        except (OSError, AttributeError):
            raise EncoderUnavailable("OpenH264 adapter is unavailable") from None
        self._size = size
        self._buffer = ctypes.create_string_buffer(MAX_FRAME_BYTES)
        self._handle = self._lib.oe_openh264_create(size.width, size.height, bitrate, fps)
        if not self._handle:
            raise EncoderUnavailable("OpenH264 initialization failed")

    def encode(self, frame):
        if not self._handle or type(frame) is not I420Frame or frame.size != self._size:
            raise ValueError("OpenH264 encoder or frame is unavailable")
        length = self._lib.oe_openh264_encode(self._handle, frame.pixels, len(frame.pixels),
                                              self._buffer, len(self._buffer))
        return _access_unit(self._buffer[:length])

    def close(self):
        if self._handle:
            self._lib.oe_openh264_destroy(self._handle)
            self._handle = None


class Vaapi:
    def __init__(self, render_node, size, bitrate, fps):
        if not isinstance(render_node, str) or not re.fullmatch(r"/dev/dri/renderD[0-9]{3,5}", render_node):
            raise EncoderUnavailable("An explicitly scoped VA-API render node is required")
        self._size = size
        self._closed = False
        self._args = ["/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                      "-vaapi_device", render_node, "-f", "rawvideo", "-pixel_format", "yuv420p",
                      "-video_size", f"{size.width}x{size.height}", "-framerate", str(fps), "-i", "pipe:0",
                      "-an", "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-profile:v", "constrained_baseline",
                      "-b:v", str(bitrate), "-g", "1", "-bf", "0", "-frames:v", "1",
                      "-fs", str(MAX_FRAME_BYTES), "-f", "h264", "pipe:1"]

    def encode(self, frame):
        if self._closed or type(frame) is not I420Frame or frame.size != self._size:
            raise ValueError("VA-API encoder or frame is unavailable")
        try:
            result = subprocess.run(self._args, input=frame.pixels, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=5,
                                    env={"PATH": "/usr/bin", "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            raise EncoderUnavailable("VA-API encoding failed") from None
        if result.returncode:
            raise EncoderUnavailable("VA-API encoding failed")
        return _access_unit(result.stdout)

    def close(self):
        self._closed = True


class AutomaticEncoder:
    """Fall back once per geometry when VA-API cannot produce a usable frame."""

    def __init__(self, hardware, software):
        self._hardware = hardware
        self._software = software
        self._encoder = None
        self.backend = None
        self._closed = False

    def encode(self, frame):
        if self._closed:
            raise ValueError("Encoder is closed")
        if self.backend != "software":
            try:
                if self._encoder is None:
                    self._encoder = self._hardware()
                payload = self._encoder.encode(frame)
                self.backend = "vaapi"
                return payload
            except EncoderUnavailable:
                if self._encoder is not None:
                    self._encoder.close()
                    self._encoder = None
                self.backend = "software"
        if self._encoder is None:
            self._encoder = self._software()
        return self._encoder.encode(frame)

    def close(self):
        self._closed = True
        if self._encoder is not None:
            self._encoder.close()
            self._encoder = None


def encoder_factory(mode, *, library=None, render_node=None, bitrate=8_000_000, fps=30):
    if (mode not in ("auto", "software", "vaapi")
            or type(bitrate) is not int or not 100_000 <= bitrate <= MAX_BITRATE
            or type(fps) is not int or not 1 <= fps <= 60):
        raise ValueError("Invalid AVC420 encoder policy")

    def create(size):
        def hardware():
            return Vaapi(render_node, size, bitrate, fps)

        def software():
            if library is None:
                raise EncoderUnavailable("An OpenH264 adapter is required")
            return OpenH264(library, size, bitrate, fps)

        if mode == "auto":
            return AutomaticEncoder(hardware, software)
        return hardware() if mode == "vaapi" else software()

    return create
