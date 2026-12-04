# SPDX-License-Identifier: MIT
"""Fixed geometry, timing and memory policy for the isolated RDP benchmark."""

from dataclasses import dataclass

RESOLUTIONS = {
    "320x240": (320, 240),
    "640x480": (640, 480),
    "1280x720": (1280, 720),
    "1920x1080": (1920, 1080),
    "2560x1440": (2560, 1440),
    "3840x2160": (3840, 2160),
}
RATES = (10, 20, 30, 45, 60)
MATRIX = dict(zip(RESOLUTIONS, (
    (10, 20, 30, 60), (30, 60), (10, 20, 30, 60),
    (10, 20, 30, 45, 60), (30, 60), (30, 60),
), strict=True))
DURATIONS = (10, 30, 120)
WORKLOADS = ("static", "movement", "text", "animation", "entropy")
SAMPLE_LIMIT_PER_SECOND = 240
DIAGNOSTIC_BYTES = 4 * 1024**2
USAGE_SAMPLE_INTERVAL = 0.1
GPU_SAMPLE_INTERVAL = 0.5
GPU_CLIENT_LIMIT = 256  # The headless worker's open-file limit.
USAGE_ROLES = ("compositor", "fixture", "capture", "supervisor", "server", "client")
PEER_EVENTS = {
    "client": {"VERIFIED": 5, "CLIENT_ACTIVE": 2, "PAINT_COUNTS": 7},
    "server": {"WRITTEN": 4, "TCP_TX": 2},
}
PEER_FRAME_EVENTS = ("VERIFIED", "WRITTEN")
FRAME_EVENTS = {"CAPTURE": 9, "RECEIVED": 4, "RELAY": 4, "REPLACED": 2, "STALE_READBACK": 1}
SINGLETON_EVENTS = {"WINDOW": 3, "PRODUCER_COUNTS": 5, "ACTIVATION": 1, "INVALID_ENVELOPE": 1}
RAW_NON_FRAME_BYTES = 2 * 1024**2  # Build, fixed status lines and sanitized compositor diagnostics.
CAPTURE_AS_BYTES = 4 * 1024**3
RDP_AS_BYTES = 1024**3
SOCKET_BUFFER_BYTES = 256 * 1024
FRAME_IO_SECONDS = 2
FRAME_IDLE_SECONDS = 8
ACTIVATION_SECONDS = 18
RELAY_DRAIN_SECONDS = 12
CAPTURE_STARTUP_SECONDS = 42

FRAME_FAILURE_RECORD = b"BENCH_FRAME_FAILURE="
FRAME_FAILURE_LIMIT = 256
FRAME_FAILURE_CODES = frozenset("""
    FRAME_HEADER_INVALID FRAME_GEOMETRY_INVALID FRAME_LENGTH_INVALID
    FRAME_SEQUENCE_INVALID FRAME_TIMESTAMP_INVALID FRAME_DIGEST_MISMATCH
    FRAME_HEADER_TRUNCATED FRAME_PAYLOAD_TRUNCATED FRAME_READ_TIMEOUT
    FRAME_WRITE_TIMEOUT FRAME_CHANNEL_EOF FRAME_CHANNEL_CANCELLED
    FRAME_DEADLINE_EXPIRED FRAME_BUFFER_OWNERSHIP_ERROR FRAME_CHANNEL_IO_ERROR
    FRAME_CONTROL_INVALID FRAME_CAPTURE_FAILED FRAME_CLIENT_RECEIVE_FAILED
    FRAME_RDP_CONNECTION_FAILED FRAME_PEER_EXITED FRAME_SAMPLE_LIMIT FRAME_ALLOCATION_FAILED
""".split())
FRAME_FAILURE_STAGES = frozenset("""
    capture_ready capture_start capture_header capture_payload capture_terminal
    capture_wayland capture_fixture capture_convert capture_write capture_worker fixture_control fixture_wayland
    relay_activation relay_mailbox relay_header relay_payload relay_credit supervisor_usage
    relay_consumer server_credit server_header server_payload server_connection client_receive
""".split())
FRAME_FAILURE_DETAILS = frozenset("""
    NONE MAGIC FORMAT DIMENSIONS STRIDE LENGTH SEQUENCE GENERATION TIMESTAMP SHA256
    EOF TIMEOUT LIFECYCLE CANCELLED RESET BROKEN_PIPE IO CONTROL EXTRA_BYTES SAMPLE_LIMIT
    ALLOCATION OWNERSHIP FIXTURE_STEP WAYLAND_FRAME STALE_RETRY PIXEL_MARKER
    EVENT_HANDLES EVENT_WAIT EVENT_PROCESSING DRAW PAINT DISCONNECT VERIFICATION
    CLIENT_TRANSPORT CLIENT_ACTIVATION_TIMEOUT CLIENT_TLS_FAILED CLIENT_CONNECT
    RDP_FRAMED_EOF TLS_UNCLEAN_EOF UNEXPECTED_EOF CONNECTION_RESET CONNECTION_DEADLINE
    IO_TIMEOUT INVALID_TRANSPORT_DATA TRANSPORT_IO CONNECTOR ENCODE DECODE PDU PROTOCOL
    OTHER_SERVER_ERROR INCOMPLETE_CONNECTION TLS_SHUTDOWN
""".split())


def parse_frame_failure(line):
    """Accept only the bounded record emitted by the benchmark stages."""
    if not line.startswith(FRAME_FAILURE_RECORD) or len(line) > FRAME_FAILURE_LIMIT:
        return None
    parts = line[len(FRAME_FAILURE_RECORD):].rstrip(b"\n").split(b",")
    if len(parts) != 11:
        return None
    code, stage, direction, *numbers, detail = (part.decode("ascii", "replace") for part in parts)
    if (code not in FRAME_FAILURE_CODES or stage not in FRAME_FAILURE_STAGES
            or direction not in ("READ", "WRITE", "LOCAL") or detail not in FRAME_FAILURE_DETAILS):
        return None
    values = []
    for number in numbers:
        if number == "-":
            values.append(None)
        elif 0 < len(number) <= 20 and number.isascii() and number.isdecimal() and int(number) < 2**64:
            values.append(int(number))
        else:
            return None
    return {"code": code, "stage": stage, "direction": direction, "detail": detail, **dict(zip(
        ("expected_sequence", "sequence", "expected_bytes", "received_bytes", "frame_bytes",
         "monotonic_ns", "remaining_ns"), values, strict=True))}


def numeric_record_bytes(key, columns):
    """Maximum line length with unsigned 64-bit decimal fields and a newline."""
    return len(key) + 1 + columns * 21


def peer_events(role, max_sequence):
    return {key: (columns, max_sequence if key in PEER_FRAME_EVENTS else 1)
            for key, columns in PEER_EVENTS[role].items()}


def peer_diagnostic_bytes(role, max_sequence, prefix="BENCH_"):
    return sum(numeric_record_bytes(prefix + key, columns) * count
               for key, (columns, count) in peer_events(role, max_sequence).items())


def peer_file_budget(role, max_sequence):
    # Reserve room for protocol statuses and other bounded peer stderr output.
    return min(DIAGNOSTIC_BYTES, peer_diagnostic_bytes(role, max_sequence) + 64 * 1024)


@dataclass(frozen=True)
class Profile:
    resolution: str
    refresh: int
    fps: int
    duration: int
    workload: str
    slow_ms: int
    gpu_fdinfo: bool = False

    @classmethod
    def parse(cls, specification):
        values = specification.split(":")
        if len(values) not in (6, 7):
            raise ValueError("Invalid benchmark profile")
        size, refresh, rate, duration, workload, slow_ms = values[:6]
        gpu = values[6] if len(values) == 7 else "0"
        # Exact spellings also bound integer conversion before any resource allocation.
        if (size not in RESOLUTIONS or refresh not in tuple(map(str, RATES))
                or rate not in ("0", *map(str, MATRIX[size]))
                or duration not in tuple(map(str, DURATIONS)) or workload not in WORKLOADS
                or slow_ms not in ("0", "100", "250", "500", "1000") or gpu not in ("0", "1")):
            raise ValueError("Unsupported resolution, refresh, frame rate, duration, workload or delay")
        return cls(size, int(refresh), int(rate), int(duration), workload, int(slow_ms), gpu == "1")

    @property
    def size(self):
        return RESOLUTIONS[self.resolution]

    @property
    def frame_bytes(self):
        width, height = self.size
        return width * height * 4

    @property
    def capture_file_bytes(self):
        # Linux applies RLIMIT_FSIZE to ftruncate() of wl_shm memfds.
        return max(DIAGNOSTIC_BYTES, self.frame_bytes)

    @property
    def max_sequence(self):
        return self.duration * SAMPLE_LIMIT_PER_SECOND + 1

    @property
    def max_usage_samples(self):
        # The longest sampler has a duration+42-second deadline. Include a
        # margin for starting before the measurement window and for drain.
        return (self.duration + 50) * 10 + 1

    @property
    def max_gpu_samples(self):
        return (self.duration + 50) * 2 + 1

    @property
    def raw_log_bytes(self):
        frame_bytes = sum(numeric_record_bytes("BENCH_" + key, columns)
                          for key, columns in FRAME_EVENTS.items()) * self.max_sequence
        peer_bytes = sum(peer_diagnostic_bytes(role, self.max_sequence, "BENCH_PEER_") for role in PEER_EVENTS)
        usage_bytes = 80 * len(USAGE_ROLES) * self.max_usage_samples
        gpu_bytes = (numeric_record_bytes("BENCH_GPU", 3) * GPU_CLIENT_LIMIT * self.max_gpu_samples
                     if self.gpu_fdinfo else 0)
        return RAW_NON_FRAME_BYTES + frame_bytes + peer_bytes + usage_bytes + gpu_bytes

    @property
    def rss_budget_kib(self):
        # Base address-space overhead plus full-frame equivalents per process.
        # These are observed admission thresholds. AS limits are independently enforced.
        return {role: mib * 1024 + (self.frame_bytes * frames + 1023) // 1024
                for role, mib, frames in (
                    ("compositor", 256, 8), ("fixture", 48, 3), ("capture", 48, 3),
                    ("supervisor", 64, 5), ("server", 96, 8), ("client", 96, 6),
                )}
