# SPDX-License-Identifier: MIT
"""User-agent capture, AVC420 and input interfaces. The broker owns RDP."""

from collections import deque
from dataclasses import dataclass
import re
import time
from typing import Protocol

from .remote_session_model import ResourceUsage


MAX_FRAME_BYTES = 4 * 1024**2
MAX_QUEUED_FRAMES = 3
MAX_BITRATE = 60_000_000
RESOLUTIONS = ("1280x720", "1600x900", "1920x1080", "1920x1200", "2560x1440",
               "2560x1600", "3440x1440", "3840x2160")
TARGETS = {
    "hd": ("1600x900", 30, 10_000_000, 3),
    "balanced": ("1920x1080", 30, 10_000_000, 3),
    "performance": ("1920x1080", 60, 15_000_000, 3),
    "qhd": ("2560x1440", 60, 25_000_000, 3),
    "ultrawide": ("3440x1440", 60, 30_000_000, 3),
    "4k": ("3840x2160", 30, 40_000_000, 3),
    "4k-performance": ("3840x2160", 60, 60_000_000, 3),
    "low-bandwidth": ("1920x1080", 15, 2_000_000, 2),
    "high-motion": ("1920x1080", 60, 16_000_000, 3),
}
METRICS = dict.fromkeys(("delivered_fps", "capture_ms", "encode_ms", "acknowledgement_ms",
                        "dropped_frames", "cpu_usec", "memory_bytes", "gpu_usage", "network_bps"))


@dataclass(frozen=True)
class Size:
    width: int
    height: int

    def __post_init__(self):
        if (type(self.width) is not int or type(self.height) is not int
                or not 320 <= self.width <= 3840 or not 200 <= self.height <= 2160
                or self.width % 2 or self.height % 2):
            raise ValueError("Expected bounded even AVC420 dimensions")

    @classmethod
    def parse(cls, value):
        match = re.fullmatch(r"([0-9]{3,4})x([0-9]{3,4})", value) if isinstance(value, str) else None
        if match is None:
            raise ValueError("Expected a resolution in WxH form")
        return cls(*map(int, match.groups()))

    def within(self, limit):
        return self.width <= limit.width and self.height <= limit.height

    def __str__(self):
        return f"{self.width}x{self.height}"


@dataclass(frozen=True)
class I420Frame:
    size: Size
    pixels: bytes

    def __post_init__(self):
        if (type(self.size) is not Size or type(self.pixels) is not bytes
                or len(self.pixels) != self.size.width * self.size.height * 3 // 2):
            raise ValueError("Incorrect size for contiguous I420 planes")


@dataclass(frozen=True)
class EncodedFrame:
    size: Size
    generation: int
    sequence: int
    annex_b: bytes


class Capture(Protocol):
    """Provide I420 in presentation size, with aspect ratio and centered padding."""

    def configure(self, size: Size) -> Size:
        """Return source extent. On error, retain the previous configuration."""
        ...

    def capture(self) -> I420Frame | None: ...
    def close(self) -> None: ...


class Input(Protocol):
    """Emit normalized events for the already-authorized compositor connection."""

    def key(self, code: int, extended: bool, pressed: bool) -> None: ...
    def button(self, code: int, pressed: bool) -> None: ...
    def motion(self, x: int, y: int) -> None: ...
    def scroll(self, x: int, y: int) -> None: ...
    def close(self) -> None:
        """Close the virtual devices and release their remaining held input."""
        ...


class Encoder(Protocol):
    def encode(self, frame: I420Frame) -> bytes:
        """Return an independently decodable, parameter-set-prefixed IDR access unit."""
        ...

    def close(self) -> None: ...


# Adapted from hypr-rdp v0.1.9 src/display/geometry.rs (MIT, copyright 2026 munenick).
def map_pointer(source, presentation, x, y):
    sw, sh, pw, ph = source.width, source.height, presentation.width, presentation.height
    if sw * ph > pw * sh:
        width, height = pw, max(1, pw * sh // sw)
    else:
        width, height = max(1, ph * sw // sh), ph

    def map_axis(point, origin, visible, extent):
        offset = min(max(point - origin, 0), visible - 1)
        return extent - 1 if offset == visible - 1 else offset * extent // visible

    return (map_axis(x, (pw - width) // 2, width, sw),
            map_axis(y, (ph - height) // 2, height, sh))


class GraphicalAgent:
    """Single-event-loop user agent for a trusted, revocable broker attachment."""

    def __init__(self, *, authorize, capture: Capture, input_sink: Input, encoder_factory,
                 size: Size, dynamic_resize=False, queue_limit=MAX_QUEUED_FRAMES, on_input=None,
                 maximum=Size(3840, 2160), clock=time.monotonic):
        if (type(queue_limit) is not int or not 1 <= queue_limit <= MAX_QUEUED_FRAMES
                or type(size) is not Size or type(dynamic_resize) is not bool
                or type(maximum) is not Size or not size.within(maximum)):
            raise ValueError("Invalid graphical agent configuration")
        self._authorize = authorize
        self._verify_attachment()
        self._on_input = on_input
        self._capture = capture
        self._input = input_sink
        self._factory = encoder_factory
        self._encoder = None
        self._retired_encoder = None
        self._frames = deque()
        self._limit = queue_limit
        self._dynamic = dynamic_resize
        self._maximum = maximum
        self._clock = clock
        self._metrics = METRICS.copy()
        self._generation = 0
        self._sequence = 0
        self._held_keys = {}
        self._held_buttons = {}
        self._closing = False
        self._capture_closed = False
        self._input_closed = False
        self.dropped_frames = 0
        self.encoded_bytes = 0
        try:
            self._configure(size)
        except Exception:
            self.shutdown()
            raise

    def _active(self):
        if self._closing:
            raise RuntimeError("Graphical agent is shutting down")
        self._verify_attachment()

    def _verify_attachment(self):
        if self._authorize() is not True:
            raise PermissionError("Graphical agent attachment is unavailable")

    def _activity(self):
        if self._on_input is not None:
            self._on_input()

    def _configure(self, size):
        if self._retired_encoder is not None:
            self._retired_encoder.close()
            self._retired_encoder = None
        candidate = self._factory(size)
        try:
            source = self._capture.configure(size)
            if type(source) is not Size:
                self._closing = True
                raise RuntimeError("Capture returned invalid geometry")
        except Exception:
            self._retired_encoder = candidate
            self._retired_encoder.close()
            self._retired_encoder = None
            raise
        self._retired_encoder, self._encoder = self._encoder, candidate
        self._source, self.size = source, size
        self._generation += 1
        self._discard_frames()

    def resize(self, size):
        self._active()
        if not self._dynamic:
            raise PermissionError("Dynamic resolution is disabled")
        if type(size) is not Size or not size.within(self._maximum):
            raise ValueError("Resolution exceeds the configured AVC420 limits")
        if size != self.size:
            self._configure(size)

    def capture_frame(self):
        self._active()
        start = self._clock()
        frame = self._capture.capture()
        if frame is None:
            return False
        if type(frame) is not I420Frame or frame.size != self.size:
            raise ValueError("Capture frame does not match the active display")
        captured = self._clock()
        payload = self._encoder.encode(frame)
        self._metrics["capture_ms"] = (captured - start) * 1000
        self._metrics["encode_ms"] = (self._clock() - captured) * 1000
        self._active()
        if type(payload) is not bytes or not 0 < len(payload) <= MAX_FRAME_BYTES:
            raise ValueError("Invalid encoded frame")
        if len(self._frames) == self._limit:
            self._frames.popleft()
            self.dropped_frames += 1
        self._sequence += 1
        self.encoded_bytes += len(payload)
        self._frames.append(EncodedFrame(self.size, self._generation, self._sequence, payload))
        return True

    def next_frame(self):
        self._active()
        return self._frames.popleft() if self._frames else None

    def _discard_frames(self):
        self.dropped_frames += len(self._frames)
        self._frames.clear()

    def motion(self, x, y):
        self._active()
        if (type(x) is not int or type(y) is not int
                or not 0 <= x < self.size.width or not 0 <= y < self.size.height):
            raise ValueError("Pointer coordinates outside the active display")
        self._input.motion(*map_pointer(self._source, self.size, x, y))
        self._activity()

    def scroll(self, x, y):
        self._active()
        if any(type(value) is not int or not -32768 <= value <= 32767 for value in (x, y)):
            raise ValueError("Invalid scroll delta")
        self._input.scroll(x, y)
        self._activity()

    def key(self, code, extended, pressed):
        self._active()
        if type(code) is not int or not 1 <= code <= 255 or type(extended) is not bool or type(pressed) is not bool:
            raise ValueError("Invalid keyboard event")
        self._tracked(self._held_keys, (code, extended), pressed, self._input.key)
        self._activity()

    def button(self, code, pressed):
        self._active()
        if type(code) is not int or not 0 <= code <= 4 or type(pressed) is not bool:
            raise ValueError("Invalid mouse button")
        self._tracked(self._held_buttons, (code,), pressed, self._input.button)
        self._activity()

    def _tracked(self, held, key, pressed, emit):
        # Track first because a failing sink may already have emitted the press.
        if pressed:
            held[key] = None
        emit(*key, pressed)
        if not pressed:
            held.pop(key, None)

    def usage(self, process_sample: ResourceUsage):
        """Use trusted process totals and account for queued encoded memory."""
        if type(process_sample) is not ResourceUsage:
            raise ValueError("Expected trusted user-agent process totals")
        queued = sum(len(frame.annex_b) for frame in self._frames)
        self._metrics.update(memory_bytes=max(process_sample.memory_bytes, queued),
                             cpu_usec=process_sample.cpu_usec)
        return ResourceUsage(self._metrics["memory_bytes"], process_sample.cpu_usec, process_sample.disk_bytes)

    def metrics(self):
        """Report timings from the last encoded frame and trusted process totals."""
        self._active()
        return self._metrics | {"dropped_frames": self.dropped_frames}

    def shutdown(self):
        """Revoke ingress, clear frames and retry only cleanup still outstanding."""
        self._closing = True
        self._discard_frames()
        failures = []
        if not self._input_closed:
            for held, emit in ((self._held_keys, self._input.key), (self._held_buttons, self._input.button)):
                for key in reversed(tuple(held)):
                    try:
                        emit(*key, False)
                        del held[key]
                    except Exception:
                        continue
            try:
                self._input.close()
                self._input_closed = True
                self._held_keys.clear()
                self._held_buttons.clear()
            except Exception as error:
                failures.append(error)
        if not self._capture_closed:
            try:
                self._capture.close()
                self._capture_closed = True
            except Exception as error:
                failures.append(error)
        for name in ("_encoder", "_retired_encoder"):
            encoder = getattr(self, name)
            if encoder is not None:
                try:
                    encoder.close()
                    setattr(self, name, None)
                except Exception as error:
                    failures.append(error)
        if failures:
            raise RuntimeError("Graphical agent cleanup pending") from failures[0]
