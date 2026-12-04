# SPDX-License-Identifier: MIT
"""Qualify private one-shot or streaming RDP delivery of OE-LAB pixels."""

import argparse
import errno
from contextlib import ExitStack, suppress
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import runpy
import secrets
import select
import signal
import socket
import stat
import struct
import subprocess
import tempfile
import threading
import time

PROFILE_SOURCE = (Path(__file__).with_name("oe_lab_profiles.py") if Path(__file__).parent == Path("/app")
                  else Path(__file__).resolve().parents[2] / "tools/oe_lab_profiles.py")
PROFILES = runpy.run_path(str(PROFILE_SOURCE))
BenchmarkProfile = PROFILES["Profile"]
BENCH_DIAGNOSTIC_LIMIT = PROFILES["DIAGNOSTIC_BYTES"]
USAGE_SAMPLE_INTERVAL = PROFILES["USAGE_SAMPLE_INTERVAL"]

WIDTH, HEIGHT = 320, 240
SEQUENCE = 1
MAX_WIDTH, MAX_HEIGHT = 320, 240
MAX_STRIDE = MAX_WIDTH * 4
FRAME_LIMIT = MAX_STRIDE * MAX_HEIGHT
PIXEL_FORMAT = "BGRX8888"
OUTPUT, WAYLAND_SOCKET = "OE-LAB", "wayland-oe-lab"
CAPTURE_HEADER = b"P6\n320 240\n255\n"
CAPTURE_SIZE = len(CAPTURE_HEADER) + WIDTH * HEIGHT * 3
CAPTURE_LOG_LIMIT = 512 * 1024
FRAME_HEADER = struct.Struct("<4sHHIQ")
STREAM_METADATA = struct.Struct("<4sIIIIIQQQQQ")
STREAM_HEADER_SIZE = STREAM_METADATA.size + 32
STREAM_FRAMES = 3
WAYLAND_FRAME = Path("/app/capture.bin")
CHALLENGE_COLORS = (b"\xff\x00\x00\x00", b"\xff\xff\xff\x00",
                    b"\x00\xff\x00\x00", b"\x00\x00\xff\x00")
ENDPOINT = ("127.0.0.1", 13389)
NAMESPACES = ("user", "mnt", "pid", "net", "ipc", "uts")
CASE_TIMEOUT = 12
SERVER_EXIT_TIMEOUT = 3
REAP_TIMEOUT = 2
DIAGNOSTIC_LIMIT = 4096
FREERDP_ERROR_KEY = "BENCH_FREERDP_ERROR"
FREERDP_SOURCE_KEY = "BENCH_FREERDP_SOURCE"
FREERDP_SOURCE_SITE = (rb"(?:freerdp|fastpath|update|transport|rdp|gdi|bitmap|surface|"
                       rb"channels|bulk|orders|gcc|mcs):[1-9][0-9]{0,4}")

SERVER_DIAGNOSTICS = {
    "AUTHENTICATION_STATUS": ("DECISION_REACHED",),
    "LAB_IDENTITY_STATUS": ("ACCEPTED", "REJECTED"),
    "RDP_ACTIVATION_STATUS": ("SERVER_ACTIVE",),
    "FRAME_SENT_STATUS": ("SERVER_WRITTEN",),
    "DISCONNECT_STATUS": ("SERVER_COMPLETE", "PREMATURE", "TLS_SHUTDOWN_INCOMPLETE",
                          "DEADLINE", "FAILED", "NOT_STARTED"),
    "SERVER_ERROR_CATEGORY": ("NONE", "INCOMPLETE_CONNECTION", "TLS_SHUTDOWN",
                              "CONNECTION_DEADLINE", "SETUP", "AUTHENTICATION_CONFIGURATION",
                              "TLS_IDENTITY", "TLS_CONFIGURATION", "CONNECTOR", "RDP_NEGOTIATION",
                              "CREDSSP_EXCHANGE", "CREDSSP_LOGON_DENIED", "ACCESS_DENIED", "RDP_FINALIZATION", "ENCODE",
                              "DECODE", "PDU", "PROTOCOL", "OTHER_SERVER_ERROR",
                              "RDP_FRAMED_EOF", "TLS_UNCLEAN_EOF", "UNEXPECTED_EOF",
                              "CONNECTION_RESET", "BROKEN_PIPE",
                              "IO_TIMEOUT", "INVALID_TRANSPORT_DATA", "TRANSPORT_IO"),
}
CLIENT_DIAGNOSTICS = {
    "RDP_NEGOTIATION_STATUS": ("TLS_SELECTED",),
    "TLS_HANDSHAKE_STATUS": ("PIN_VERIFIED", "PIN_REJECTED"),
    "RDP_ACTIVATION_STATUS": ("CLIENT_ACTIVE",),
    "FRAME_SENT_STATUS": ("RGBW_VERIFIED", "CHALLENGE_VERIFIED", "STREAM_VERIFIED"),
    "DISCONNECT_STATUS": ("CLIENT_REQUESTED",),
    FREERDP_ERROR_KEY: None,
    FREERDP_SOURCE_KEY: None,
}


@dataclass(frozen=True)
class Frame:
    width: int
    height: int
    stride: int
    pixel_format: str
    sequence: int
    data: bytes

    def __post_init__(self):
        if (any(type(value) is not int for value in
                (self.width, self.height, self.stride, self.sequence))
                or not 1 <= self.width <= MAX_WIDTH
                or not 1 <= self.height <= MAX_HEIGHT
                or not self.width * 4 <= self.stride <= MAX_STRIDE
                or self.stride % 4 or self.pixel_format != PIXEL_FORMAT
                or not 1 <= self.sequence <= (1 << 64) - 1
                or type(self.data) is not bytes
                or len(self.data) != self.stride * self.height):
            raise ValueError("Invalid laboratory frame")

    def encode(self):
        return (FRAME_HEADER.pack(b"OER1", self.width, self.height, self.stride, self.sequence)
                + self.data)


class FrameQueue:
    """A one-slot mailbox. The consumer can skip stale frames without stalling capture."""

    def __init__(self):
        self.condition = threading.Condition()
        self.pending = None
        self.sequence = 0
        self.peak_depth = 0
        self.closed = False

    def publish(self, frame):
        with self.condition:
            if self.closed:
                raise RuntimeError("Frame queue is closed")
            if not isinstance(frame, Frame) or frame.sequence <= self.sequence:
                raise ValueError("Expected a newer validated frame")
            replaced = self.pending.sequence if self.pending is not None else 0
            self.sequence = frame.sequence
            self.pending = frame
            self.peak_depth = 1
            self.condition.notify()
            return replaced

    def take(self, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.pending is not None or self.closed, timeout)
            frame, self.pending = self.pending, None
            return frame

    def close(self):
        with self.condition:
            self.closed = True
            self.pending = None
            self.condition.notify_all()


def synthetic_frame():
    top = b"\x00\x00\xff\x00" * (WIDTH // 2) + b"\x00\xff\x00\x00" * (WIDTH // 2)
    bottom = b"\xff\x00\x00\x00" * (WIDTH // 2) + b"\xff\xff\xff\x00" * (WIDTH // 2)
    return Frame(WIDTH, HEIGHT, WIDTH * 4, PIXEL_FORMAT, SEQUENCE,
                 top * (HEIGHT // 2) + bottom * (HEIGHT // 2))


def decode_fixture_capture(data, challenge=False):
    """Decode the fixed P6 output of the generated Phase 18B fixture."""
    if type(data) is not bytes or len(data) != CAPTURE_SIZE or not data.startswith(CAPTURE_HEADER):
        raise ValueError("Invalid OE-LAB capture dimensions or payload")
    rgb = data[len(CAPTURE_HEADER):]
    bgrx = bytearray(FRAME_LIMIT)
    bgrx[0::4], bgrx[1::4], bgrx[2::4] = rgb[2::3], rgb[1::3], rgb[0::3]
    frame = Frame(WIDTH, HEIGHT, WIDTH * 4, PIXEL_FORMAT, SEQUENCE, bytes(bgrx))
    if challenge:
        for y in range(HEIGHT):
            for x in range(WIDTH):
                offset = y * frame.stride + x * 4
                quadrant = 2 * (y >= HEIGHT // 2) + (x >= WIDTH // 2)
                if frame.data[offset:offset + 4] != CHALLENGE_COLORS[quadrant]:
                    raise ValueError("OE-LAB capture differs from the exact challenge fixture")
    elif frame != synthetic_frame():
        raise ValueError("OE-LAB capture differs from the exact RGBW fixture")
    return frame


def wayland_fixture(output, display, capture_once):
    """Decode the default Phase 18B RGBW fixture for regression checks."""
    if (output, display) != (OUTPUT, WAYLAND_SOCKET):
        raise ValueError("Expected the generated OE-LAB fixture")
    return decode_fixture_capture(capture_once())


def read_private_artifact(path, size, dir_fd=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1 or info.st_size != size):
            raise ValueError("Unsafe or incorrectly sized frame artifact")
        data = stream.read(size + 1)
    if len(data) != size:
        raise ValueError("Frame artifact changed during the read")
    return data


def verify_capture_report(report, data):
    """Accept evidence from the same successful harness invocation that wrote the PPM."""
    expected = {
        "isolation": {"mode": "patched-frame"},
        "gpu_discovery_view": {},
        "private_aquamarine_resolution": {},
        "virtual_output": {"output": OUTPUT, "size": [WIDTH, HEIGHT], "output_count": 1,
                           "origin": [0, 0], "scale": 1, "transform": 0},
        "wayland_socket": {"socket": WAYLAND_SOCKET},
        "surface_geometry": {"fixture_count": 1, "size": [WIDTH, HEIGHT], "fullscreen": 2},
        "frame_capture": {"origin": "hyprland-headless-screencopy", "socket": WAYLAND_SOCKET,
                          "output": OUTPUT, "fixture": "challenge", "format": "PPM-P6-RGB888",
                          "size": [WIDTH, HEIGHT], "stride": WIDTH * 3, "sequence": SEQUENCE,
                          "captured_bytes": CAPTURE_SIZE, "sha256": hashlib.sha256(data).hexdigest()},
        "frame_render": {},
        "surface_exit": {},
        "renderer": {},
        "network": {"internet_sockets": 0},
        "compositor_cleanup": {"exit_code": 0},
        "qualification": {"mode": "patched-frame"},
        "synthetic_capture_retention": {"captured_bytes": CAPTURE_SIZE},
        "scratch_cleanup": {},
    }
    if len(report) > CAPTURE_LOG_LIMIT:
        raise ValueError("Wayland qualification evidence exceeds its limit")
    seen = set()
    for line in report.splitlines():
        if not line.startswith(b"{"):
            continue
        record = json.loads(line)
        stage = record.get("stage")
        if stage in seen:
            raise ValueError("Repeated Wayland capture qualification evidence")
        if stage not in expected:
            continue
        seen.add(stage)
        fields = expected.pop(stage)
        renderer = record.get("renderer")
        status = "REAPED" if stage == "surface_exit" else "PASS"
        if (record.get("status") != status
                or any(type(record.get(key)) is not type(value) or record[key] != value
                       for key, value in fields.items())
                or (stage == "renderer" and (not isinstance(renderer, str)
                    or not re.search(r"\bIntel.*\bUHD Graphics 770\b", renderer)))):
            raise ValueError("Invalid Wayland capture qualification evidence")
    if expected:
        raise ValueError("Incomplete Wayland capture qualification evidence")


def capture_qualified_wayland(private_library, library_sha256):
    """Capture through the authorized Phase 18B entry point and verify its private handoff."""
    harness = Path(__file__).resolve().parents[2] / "tools/headless-qualification.py"
    with tempfile.TemporaryDirectory(prefix="oe-rdp-fixture-", dir="/tmp") as directory:
        os.chmod(directory, 0o700)
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(parent)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError("Expected a private capture directory")
            with tempfile.TemporaryFile(dir=directory) as report:
                subprocess.run(["/usr/bin/python3", "-I", str(harness), "--authorized-lab",
                                "patched-frame", "--gpu-discovery", "--private-aquamarine",
                                str(private_library), "--private-aquamarine-sha256", library_sha256,
                                "--challenge", "--retain-synthetic-capture", str(Path(directory) / "OE-LAB.ppm")],
                               stdin=subprocess.DEVNULL, stdout=report, stderr=subprocess.DEVNULL,
                               env={"PATH": "/usr/bin", "LC_ALL": "C"},
                               check=True, timeout=110)
                report.seek(0)
                evidence = report.read(CAPTURE_LOG_LIMIT + 1)
            data = read_private_artifact("OE-LAB.ppm", CAPTURE_SIZE, dir_fd=parent)
            verify_capture_report(evidence, data)
            return decode_fixture_capture(data, challenge=True)
        finally:
            os.close(parent)


def verify_bound_frame(expected_hash):
    wire = read_private_artifact(WAYLAND_FRAME, FRAME_HEADER.size + FRAME_LIMIT)
    expected_header = (b"OER1", WIDTH, HEIGHT, WIDTH * 4, SEQUENCE)
    if (not os.statvfs(WAYLAND_FRAME).f_flag & os.ST_RDONLY
            or hashlib.sha256(wire).hexdigest() != expected_hash
            or FRAME_HEADER.unpack_from(wire) != expected_header):
        raise ValueError("Invalid read-only Wayland frame handoff")


def namespaces():
    return tuple(os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES)


def validate_namespace(host, current, interfaces, routes, capabilities):
    if (len(host) != len(NAMESPACES) or len(current) != len(NAMESPACES)
            or any(before == after for before, after in zip(host, current))
            or interfaces != {"lo"} or routes or capabilities):
        raise RuntimeError("Private loopback boundary could not be established")


def verify_boundary(host, worker_path=None):
    interfaces = {line.partition(":")[0].strip()
                  for line in Path("/proc/net/dev").read_text().splitlines()[2:]}
    routes = Path("/proc/net/route").read_text().splitlines()[1:]
    effective = next(line.split()[1] for line in Path("/proc/self/status").read_text().splitlines()
                     if line.startswith("CapEff:"))
    validate_namespace(host, namespaces(), interfaces, routes, int(effective, 16))
    ipv6 = Path("/proc/net/ipv6_route")
    if ipv6.exists():
        for line in ipv6.read_text().splitlines():
            route = line.split()
            local = route[0] == "0" * 31 + "1" and route[1] == "80"
            if route[-1] != "lo" or not (local or int(route[-2], 16) & 0x200):
                raise RuntimeError("Unexpected usable IPv6 route")
    for table in ("tcp", "tcp6", "udp", "udp6"):
        path = Path("/proc/net") / table
        if path.exists() and len(path.read_text().splitlines()) != 1:
            raise RuntimeError("Expected an empty network namespace")
    path = Path(__file__) if worker_path is None else worker_path
    expected = Path("/app/qualify.py") if worker_path is None else Path("/app/desktop.py")
    if (Path.cwd() != Path("/lab") or path != expected
            or any(Path(path).exists() for path in ("/dev/dri", "/sys", "/run/user", "/home"))):
        raise RuntimeError("Unexpected host resource mount")


def limit_worker(profile=None):
    cpu_budget = profile.duration + 25 if profile else 25
    for kind, maximum in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, cpu_budget),
                          (resource.RLIMIT_AS, PROFILES["RDP_AS_BYTES"]),
                          (resource.RLIMIT_FSIZE, BENCH_DIAGNOSTIC_LIMIT),
                          (resource.RLIMIT_NOFILE, 128)):
        _, ceiling = resource.getrlimit(kind)
        cap = maximum if ceiling == resource.RLIM_INFINITY else min(maximum, ceiling)
        resource.setrlimit(kind, (cap, cap))


def certificate(name):
    subprocess.run(["/usr/bin/openssl", "req", "-x509", "-newkey", "ec",
                    "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
                    "-subj", "/CN=OE-LAB", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "extendedKeyUsage=serverAuth",
                    "-keyout", f"{name}.key.pem", "-out", f"{name}.pem"],
                   check=True, timeout=4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def reap(process):
    if process is not None and process.poll() is None:
        process.kill()
        process.wait(timeout=REAP_TIMEOUT)


def wait_for_child(process, deadline, limit):
    return process.wait(timeout=max(0, min(limit, deadline - time.monotonic())))


def read_diagnostics(stream, allowed, limit=DIAGNOSTIC_LIMIT):
    stream.seek(0)
    # Only exact, complete, role-specific records can reach the operator log.
    statuses = {}
    data = stream.read(limit)
    for key, values in allowed.items():
        if key == FREERDP_SOURCE_KEY:
            records = re.findall(rb"(?m)^" + key.encode("ascii") + rb"\b([^\n]*\n?)", data)
            pattern = rb"=(" + FREERDP_SOURCE_SITE + rb"(?:," + FREERDP_SOURCE_SITE + rb"){0,7})\n"
            if len(records) == 1 and (fields := re.fullmatch(pattern, records[0])):
                statuses[key] = fields[1].decode("ascii")
            continue
        if key == FREERDP_ERROR_KEY:
            records = re.finditer(rb"(?m)^" + key.encode("ascii") + rb"\b([^\n]*\n?)", data)
            record = next(records, None)
            if record is not None and next(records, None) is None:
                fields = re.fullmatch(rb"=([0-9]{1,10}),([0-9]{1,10})\n", record[1])
                if fields:
                    last_error, error_info = map(int, fields.groups())
                    if max(last_error, error_info) <= 0xFFFFFFFF:
                        statuses[key] = f"{last_error},{error_info}"
            continue
        present = [value for value in values
                   if re.search(rb"(?m)^" + re.escape(f"{key}={value}".encode("ascii")) + rb"\n", data)]
        if present:
            statuses[key] = present[0] if len(present) == 1 else "CONFLICT"
    return statuses


def case_passed(case, client_code, server_code, client, server, challenge=False, streaming=False):
    if client_code != 0:
        return False
    if case == "positive":
        return (
            server_code == 0
            and client == {
                "RDP_NEGOTIATION_STATUS": "TLS_SELECTED",
                "TLS_HANDSHAKE_STATUS": "PIN_VERIFIED",
                "RDP_ACTIVATION_STATUS": "CLIENT_ACTIVE",
                "FRAME_SENT_STATUS": ("STREAM_VERIFIED" if streaming else
                                      "CHALLENGE_VERIFIED" if challenge else "RGBW_VERIFIED"),
                "DISCONNECT_STATUS": "CLIENT_REQUESTED",
            }
            and server == {
                "AUTHENTICATION_STATUS": "DECISION_REACHED",
                "LAB_IDENTITY_STATUS": "ACCEPTED",
                "RDP_ACTIVATION_STATUS": "SERVER_ACTIVE",
                "FRAME_SENT_STATUS": "SERVER_WRITTEN",
                "DISCONNECT_STATUS": "SERVER_COMPLETE",
                "SERVER_ERROR_CATEGORY": "NONE",
            }
        )
    if server_code != 1:
        return False
    if case == "wrong-pin":
        return (
            client == {"RDP_NEGOTIATION_STATUS": "TLS_SELECTED",
                       "TLS_HANDSHAKE_STATUS": "PIN_REJECTED"}
            and server in (
                {"DISCONNECT_STATUS": "FAILED", "SERVER_ERROR_CATEGORY": "CONNECTOR"},
                {"DISCONNECT_STATUS": "FAILED", "SERVER_ERROR_CATEGORY": "RDP_FINALIZATION"},
                {"DISCONNECT_STATUS": "PREMATURE", "SERVER_ERROR_CATEGORY": "INCOMPLETE_CONNECTION"},
            )
        )
    return (
        client == {"RDP_NEGOTIATION_STATUS": "TLS_SELECTED",
                   "TLS_HANDSHAKE_STATUS": "PIN_VERIFIED"}
        and server.get("SERVER_ERROR_CATEGORY") in ("CONNECTOR", "RDP_FINALIZATION", "ACCESS_DENIED")
        and {key: value for key, value in server.items() if key != "SERVER_ERROR_CATEGORY"} == {
            "AUTHENTICATION_STATUS": "DECISION_REACHED",
            "LAB_IDENTITY_STATUS": "REJECTED",
            "DISCONNECT_STATUS": "FAILED",
        }
    )


def sockets_closed():
    for table in ("tcp", "tcp6", "udp", "udp6"):
        path = Path("/proc/net") / table
        if path.exists() and any(
            not table.startswith("tcp") or line.split()[3] != "06"
            for line in path.read_text().splitlines()[1:]
        ):
            return False
    return True


def cleanup_status(children):
    processes = True
    for child in children:
        try:
            reap(child)
        except (OSError, subprocess.SubprocessError):
            processes = False
    try:
        return processes, sockets_closed()
    except OSError:
        return processes, False


def report_case(case, client, server, client_process, server_process, processes, sockets):
    print(f"RDP_CASE={case}", flush=True)
    for key in dict.fromkeys((*CLIENT_DIAGNOSTICS, *SERVER_DIAGNOSTICS)):
        if key in (FREERDP_ERROR_KEY, FREERDP_SOURCE_KEY) and key not in client:
            continue
        values = (statuses[key] for statuses in (client, server) if key in statuses)
        print(f"{key}={','.join(values) or 'NOT_OBSERVED'}")
    for role, process in (("SERVER", server_process), ("CLIENT", client_process)):
        code = None if process is None else process.poll()
        print(f"{role}_EXIT_CODE={code if code is not None else 'NOT_AVAILABLE'}")
    print(f"PROCESS_CLEANUP_STATUS={'PASS' if processes else 'FAIL'}")
    print(f"SOCKET_CLEANUP_STATUS={'PASS' if sockets else 'FAIL'}", flush=True)


def qualify_case(case, challenge=False, stream_fd=None, profile=None):
    # These anonymous files live only in the private tmpfs and inherit the
    # worker's file-size limit. They avoid pipe backpressure during shutdown.
    with tempfile.TemporaryFile(dir=".") as client_stderr, tempfile.TemporaryFile(dir=".") as server_stderr:
        if stream_fd is None:
            run_case(case, client_stderr, server_stderr, challenge)
        else:
            run_case(case, client_stderr, server_stderr, stream_fd=stream_fd,
                     **({"profile": profile} if profile else {}))


def run_case(case, client_stderr, server_stderr, challenge=False, stream_fd=None, profile=None):
    client = server = None
    case_timeout = profile.duration + 22 if profile and case == "positive" else CASE_TIMEOUT
    deadline = time.monotonic() + case_timeout
    client_command = ["/app/client", case]
    server_command = ["/app/server", "--oe-lab-accepted-fd"]
    if challenge:
        client_command.append("--challenge")
        server_command.append("--wayland-frame")
    streaming = stream_fd is not None and case == "positive"
    server_fds = (stream_fd,) if streaming else ()
    client_fds = server_fds if not profile else ()
    stream_env = {"OE_STREAM_FD": str(stream_fd)} if streaming else {}
    if profile:
        stream_env["OE_RESOLUTION"] = profile.resolution
        if streaming:
            stream_env["OE_BENCH_DURATION"] = str(profile.duration)
        else:
            client_command += ["--geometry", profile.resolution]
    if stream_fd is not None:
        server_command.append("--wayland-stream" if streaming else "--auth-only")
        if streaming:
            if profile:
                client_command += ["--benchmark", profile.resolution, profile.workload, str(profile.duration)]
            else:
                client_command.append("--stream")
    try:
        # No address supplied by the client or the operator. The listener closes
        # after exactly one accept and the Rust server receives an established FD.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.settimeout(3)
            listener.bind(ENDPOINT)
            listener.listen(1)
            client = subprocess.Popen(client_command, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL, stderr=client_stderr,
                                      pass_fds=client_fds, env={**os.environ, **stream_env})
            accepted, peer = listener.accept()
        with accepted:
            if peer[0] != ENDPOINT[0] or accepted.getsockname() != ENDPOINT:
                raise RuntimeError("Unexpected RDP endpoint")
            server = subprocess.Popen(server_command,
                                      pass_fds=(accepted.fileno(), *server_fds),
                                      env={**os.environ, **stream_env, "OE_RDP_FD": str(accepted.fileno())},
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=server_stderr)
        if streaming:
            sample_rdp_processes(client, server, deadline, **({"profile": profile} if profile else {}))
        client_code = wait_for_child(client, deadline, case_timeout)
        server_code = wait_for_child(server, deadline, SERVER_EXIT_TIMEOUT)
    finally:
        processes, sockets = cleanup_status((client, server))
        limit = BENCH_DIAGNOSTIC_LIMIT if profile and streaming else DIAGNOSTIC_LIMIT
        client_diagnostics = read_diagnostics(client_stderr, CLIENT_DIAGNOSTICS, limit)
        server_diagnostics = read_diagnostics(server_stderr, SERVER_DIAGNOSTICS, limit)
        report_case(case, client_diagnostics, server_diagnostics, client, server, processes, sockets)
        if profile and streaming:
            complete = processes and sockets and case_passed(
                case, client.poll() if client else None, server.poll() if server else None,
                client_diagnostics, server_diagnostics, challenge, streaming)
            # A measurement collection failure is reported separately from the
            # independently verified protocol result.
            with suppress(BenchmarkDiagnosticError):
                export_benchmark_diagnostics(client_stderr, server_stderr, profile, complete=complete)
    if not processes or not sockets:
        raise RuntimeError("RDP case cleanup failed")
    if not case_passed(case, client_code, server_code, client_diagnostics, server_diagnostics,
                       challenge, streaming):
        raise RuntimeError("RDP case did not meet its acceptance criteria")
    if case == "positive":
        if streaming and not profile:
            verify_stream_diagnostics(client_stderr, server_stderr)
        fixture = "STREAM" if streaming else "CHALLENGE" if challenge else "RGBW"
        print(f"RDP_TLS_PIN_ACTIVATION_{fixture}_DISCONNECT=PASS", flush=True)
    print(f"RDP_CASE_{case.upper().replace('-', '_')}=PASS", flush=True)


def worker(host, wayland_frame_sha256=None, stream_fd=None, profile=None):
    verify_boundary(host)
    print("RDP_PRIVATE_LOOPBACK_STATUS=PASS", flush=True)
    limit_worker(**({"profile": profile} if profile else {}))
    os.umask(0o077)
    challenge = wayland_frame_sha256 is not None
    if challenge:
        verify_bound_frame(wayland_frame_sha256)
        print("WAYLAND_FRAME_HANDOFF_STATUS=PASS", flush=True)
    if stream_fd is not None:
        with socket.socket(fileno=os.dup(stream_fd)) as channel:
            validate_stream_socket(channel)
        os.set_inheritable(stream_fd, False)
    queue = FrameQueue()
    try:
        certificate("server")
        certificate("wrong-pin")
        Path("wrong-pin.key.pem").unlink()
        Path("token").write_text(secrets.token_hex(24), encoding="ascii")
        if not challenge and stream_fd is None:
            queue.publish(synthetic_frame())
            Path("frame.bin").write_bytes(queue.take(0).encode())
        for case in ("wrong-pin", "wrong-identity", "positive"):
            if stream_fd is None:
                qualify_case(case, challenge=challenge)
            else:
                qualify_case(case, stream_fd=stream_fd, **({"profile": profile} if profile else {}))
    finally:
        queue.close()
        for name in ("frame.bin", "token", "server.key.pem", "server.pem",
                     "wrong-pin.key.pem", "wrong-pin.pem"):
            Path(name).unlink(missing_ok=True)
    if any(Path(".").iterdir()):
        raise RuntimeError("Unexpected qualification artifacts")
    print("RDP_PROCESSES_SOCKETS_ARTIFACTS_CLEANUP=PASS", flush=True)


def sandbox(script, server, client, artifact=None, frame_sha256=None, stream_fd=None, benchmark=None):
    for name in (script, server, client):
        if not stat.S_ISREG(name.stat().st_mode):
            raise ValueError("Expected the experiment's regular build artifacts")
    handoff = []
    if artifact is not None:
        handoff = ["--ro-bind", str(artifact), str(WAYLAND_FRAME)]
    worker_args = ["--wayland-frame-sha256", frame_sha256] if frame_sha256 is not None else []
    if stream_fd is not None:
        worker_args += ["--stream-fd", str(stream_fd)]
    if benchmark:
        worker_args += ["--benchmark", benchmark]
    return [
        "/usr/bin/bwrap", "--unshare-user", "--disable-userns", "--unshare-pid",
        "--unshare-net", "--unshare-ipc", "--unshare-uts", "--die-with-parent",
        "--hostname", "oe-rdp-lab", "--new-session", "--cap-drop", "ALL", "--clearenv",
        "--ro-bind", "/usr/lib", "/usr/lib", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib", "/lib64",
        "--ro-bind", "/usr/bin/python3", "/usr/bin/python3",
        "--ro-bind", "/usr/bin/openssl", "/usr/bin/openssl",
        "--ro-bind", str(script), "/app/qualify.py",
        "--ro-bind", str(PROFILE_SOURCE), "/app/oe_lab_profiles.py",
        "--ro-bind", str(server), "/app/server", "--ro-bind", str(client), "/app/client",
        *handoff,
        "--proc", "/proc", "--dev", "/dev", "--size", str(8 * 1024**2), "--tmpfs", "/lab",
        "--setenv", "HOME", "/nonexistent", "--setenv", "XDG_RUNTIME_DIR", "/nonexistent",
        "--setenv", "OPENSSL_CONF", "/dev/null", "--setenv", "LC_ALL", "C",
        "--setenv", "WLOG_LEVEL", "OFF", "--chdir", "/lab",
        "/usr/bin/python3", "-I", "/app/qualify.py", "--inside-private-loopback", *namespaces(),
        *worker_args,
    ]


def launch_namespace(server, client, frame=None):
    if frame is None:
        with tempfile.TemporaryFile() as empty:
            subprocess.run(sandbox(Path(__file__).resolve(), server, client),
                           check=True, timeout=50, stdin=empty)
    else:
        launch_wayland_namespace(server, client, frame)
    print("RDP_NAMESPACE_TEARDOWN=PASS")
    print("RDP_PROTOCOL_TEST_STATUS=PASS_LIVE")


def validate_stream_socket(channel):
    if (channel.family != socket.AF_UNIX or channel.type != socket.SOCK_STREAM
            or channel.getsockname() or channel.getpeername()):
        raise ValueError("Expected a connected unnamed stream socketpair")


def verify_descriptor_handoff():
    """Exercise the same non-stdio pass_fds path through Bubblewrap's PID init."""
    with ExitStack() as stack:
        supervisor, child = (stack.enter_context(sock) for sock in socket.socketpair())
        supervisor.settimeout(4)
        fd = child.fileno()
        command = [
            "/usr/bin/bwrap", "--unshare-user", "--disable-userns", "--unshare-pid",
            "--unshare-net", "--unshare-ipc", "--unshare-uts", "--cap-drop", "ALL",
            "--die-with-parent", "--new-session", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib", "/lib64", "--proc", "/proc", "--dev", "/dev",
            "/usr/bin/python3", "-I", "-c",
            "import os,socket,sys; s=socket.socket(fileno=int(sys.argv[1])); "
            "s.settimeout(3); s.getpeername(); "
            "assert s.family==socket.AF_UNIX and s.type==socket.SOCK_STREAM; "
            "assert not os.path.exists(f'/proc/self/fd/{int(sys.argv[2])}'); "
            "assert s.recv(1)==b'P'; s.sendall(b'K'); s.close()",
            str(fd),
        ]
        # An inheritable descriptor outside pass_fds must be closed at exec.
        with tempfile.TemporaryFile() as unrelated:
            os.set_inheritable(unrelated.fileno(), True)
            command.append(str(unrelated.fileno()))
            process = stack.enter_context(subprocess.Popen(command, pass_fds=(fd,), stdin=subprocess.DEVNULL))
            child.close()
            try:
                supervisor.sendall(b"P")
                if supervisor.recv(1) != b"K" or supervisor.recv(1) != b"" or process.wait(timeout=4):
                    raise RuntimeError("Bubblewrap descriptor handoff failed")
            finally:
                reap(process)
    print("BUBBLEWRAP_DESCRIPTOR_PROBE=PASS", flush=True)


class FrameFailure(RuntimeError):
    def __init__(self, code, stage, direction="LOCAL", *, deadline=None, detail="NONE",
                 sequence=None, expected_sequence=None, expected_bytes=None, received_bytes=None,
                 frame_bytes=None):
        super().__init__(f"{stage}: {code} ({detail})")
        now = time.monotonic_ns()
        remaining = max(0, int(deadline * 10**9) - now) if deadline is not None else None
        fields = (code, stage, direction, expected_sequence, sequence, expected_bytes, received_bytes,
                  frame_bytes, now, remaining, detail)
        self.code = code
        self.observed_at = now
        self.record = PROFILES["FRAME_FAILURE_RECORD"].decode() + ",".join(
            "-" if value is None else str(value) for value in fields)


class FrameInvalid(FrameFailure, ValueError):
    pass


class FrameEOF(FrameFailure, EOFError):
    pass


class FrameTimeout(FrameFailure, TimeoutError):
    pass


def transfer_stream_bytes(channel, buffer, deadline, stage, *, writing=False, absolute_deadline=None,
                          offset=0, total_bytes=None, cancelled=None, eof_ok=False, **context):
    view = memoryview(buffer)
    span_end = offset + len(view)
    expected = span_end if total_bytes is None else total_bytes
    direction = "WRITE" if writing else "READ"
    if absolute_deadline is not None:
        deadline = min(deadline, absolute_deadline)

    def failure(error, code, detail):
        if cancelled is not None and cancelled.is_set():
            return FrameFailure("FRAME_CHANNEL_CANCELLED", stage, direction, deadline=deadline,
                                detail="CANCELLED", expected_bytes=expected,
                                received_bytes=span_end - len(view), **context)
        return error(code, stage, direction, deadline=deadline, detail=detail, expected_bytes=expected,
                     received_bytes=span_end - len(view), **context)

    def expired():
        if deadline == absolute_deadline:
            return failure(FrameTimeout, "FRAME_DEADLINE_EXPIRED", "LIFECYCLE")
        return failure(FrameTimeout, "FRAME_WRITE_TIMEOUT" if writing else "FRAME_READ_TIMEOUT", "TIMEOUT")

    while view:
        if cancelled is not None and cancelled.is_set():
            raise failure(FrameFailure, "FRAME_CHANNEL_CANCELLED", "CANCELLED")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise expired()
        try:
            try:
                count = (channel.send(view, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL) if writing
                         else channel.recv_into(view, 0, socket.MSG_DONTWAIT))
            except BlockingIOError:
                ready = select.select(() if writing else (channel,), (channel,) if writing else (), (), remaining)
                if not ready[int(writing)]:
                    raise expired()
                continue
        except InterruptedError:
            continue
        except FrameFailure:
            raise
        except TimeoutError:
            raise expired() from None
        except OSError as exc:
            detail = ("RESET" if isinstance(exc, ConnectionResetError) else
                      "BROKEN_PIPE" if isinstance(exc, BrokenPipeError) else "IO")
            raise failure(FrameFailure, "FRAME_CHANNEL_IO_ERROR", detail) from None
        if not count:
            if eof_ok and (cancelled is None or not cancelled.is_set()):
                return False
            code = "FRAME_CHANNEL_EOF"
            if span_end > len(view) and stage.endswith("_header") and not writing:
                code = "FRAME_HEADER_TRUNCATED"
            elif stage.endswith("_payload") and not writing:
                code = "FRAME_PAYLOAD_TRUNCATED"
            raise failure(FrameEOF, code, "EOF")
        view = view[count:]
    return True


def read_stream_bytes(channel, buffer, deadline, stage="capture_header", **context):
    return transfer_stream_bytes(channel, buffer, deadline, stage, **context)


@dataclass(frozen=True)
class StreamFrame(Frame):
    header: bytes
    captured_ns: int
    start_ns: int
    conversion_ns: int


@dataclass(frozen=True)
class BenchmarkFrame(StreamFrame):
    final: bool
    validation_ns: int

    def __post_init__(self):
        # The receiver creates and owns the read-only view over its freshly
        # allocated payload. No mutable reference is shared with the producer.
        if (self.stride != self.width * 4 or self.pixel_format != PIXEL_FORMAT
                or (self.width, self.height) not in PROFILES["RESOLUTIONS"].values()
                or self.sequence < 1):
            raise ValueError("Invalid benchmark frame metadata")
        if not isinstance(self.data, memoryview) or not self.data.readonly:
            raise FrameInvalid("FRAME_BUFFER_OWNERSHIP_ERROR", "capture_payload", sequence=self.sequence,
                               frame_bytes=self.stride * self.height, detail="OWNERSHIP")
        if self.data.nbytes != self.stride * self.height:
            raise FrameInvalid("FRAME_LENGTH_INVALID", "capture_payload", sequence=self.sequence,
                               expected_bytes=self.stride * self.height, received_bytes=self.data.nbytes,
                               frame_bytes=self.stride * self.height, detail="LENGTH")


def stream_layout(header, previous, profile=None, *, expected_sequence=None, deadline=None):
    magic, width, height, format_id, stride, size, seq, gen, captured, start, convert = (
        STREAM_METADATA.unpack_from(header))
    expected_size = profile.size if profile else (WIDTH, HEIGHT)
    frame_bytes = expected_size[0] * expected_size[1] * 4
    category = detail = None
    if magic != (b"OES2" if profile else b"OES1") or format_id != 1:
        category, detail = "HEADER_INVALID", "MAGIC" if magic != (b"OES2" if profile else b"OES1") else "FORMAT"
    elif (width, height) != expected_size or stride != width * 4:
        category, detail = "GEOMETRY_INVALID", "DIMENSIONS" if (width, height) != expected_size else "STRIDE"
    elif size != frame_bytes:
        category, detail = "LENGTH_INVALID", "LENGTH"
    elif gen not in ((1, 2) if profile else (1,)):
        category, detail = "SEQUENCE_INVALID", "GENERATION"
    elif (profile and seq > profile.max_sequence) or seq <= previous[0] or (
            expected_sequence is not None and seq != expected_sequence):
        category, detail = "SEQUENCE_INVALID", "SEQUENCE"
    elif captured <= previous[1] or not 0 < start <= captured or convert > 2_000_000_000:
        category, detail = "TIMESTAMP_INVALID", "TIMESTAMP"
    if category:
        raise FrameInvalid("FRAME_" + category, "capture_header", "READ", detail=detail, deadline=deadline,
                           sequence=seq, expected_sequence=expected_sequence, frame_bytes=frame_bytes,
                           expected_bytes=STREAM_HEADER_SIZE, received_bytes=STREAM_HEADER_SIZE)
    return width, height, stride, size, seq, gen, captured, start, convert


def read_stream_frame(channel, previous, timeout, message_timeout=PROFILES["FRAME_IO_SECONDS"], profile=None,
                      *, absolute_deadline=None, expected_sequence=None, cancelled=None):
    header = bytearray(STREAM_HEADER_SIZE)
    context = {"expected_sequence": expected_sequence, "frame_bytes": profile.frame_bytes if profile else FRAME_LIMIT,
               "absolute_deadline": absolute_deadline, "cancelled": cancelled}
    read_stream_bytes(channel, memoryview(header)[:1], time.monotonic() + timeout,
                      total_bytes=STREAM_HEADER_SIZE, **context)
    deadline = time.monotonic() + message_timeout
    read_stream_bytes(channel, memoryview(header)[1:], deadline, offset=1, **context)
    validation_deadline = min(deadline, absolute_deadline) if absolute_deadline is not None else deadline
    width, height, stride, size, seq, gen, captured, start, convert = stream_layout(
        header, previous, profile, expected_sequence=expected_sequence, deadline=validation_deadline)
    try:
        payload = bytearray(size)
    except MemoryError:
        raise FrameFailure("FRAME_ALLOCATION_FAILED", "capture_payload", detail="ALLOCATION",
                           sequence=seq, frame_bytes=size, deadline=validation_deadline) from None
    read_stream_bytes(channel, payload, deadline, "capture_payload", sequence=seq, **context)
    validation = time.monotonic_ns() if profile else 0
    digest = hashlib.sha256(header[:STREAM_METADATA.size])
    digest.update(payload)
    if digest.digest() != header[STREAM_METADATA.size:]:
        raise FrameInvalid("FRAME_DIGEST_MISMATCH", "capture_payload", "READ", detail="SHA256",
                           deadline=validation_deadline, sequence=seq, expected_sequence=expected_sequence,
                           expected_bytes=size, received_bytes=size, frame_bytes=size)
    if profile:
        return BenchmarkFrame(width, height, stride, PIXEL_FORMAT, seq, memoryview(payload).toreadonly(),
                              bytes(header), captured, start, convert, gen == 2, time.monotonic_ns() - validation)
    return StreamFrame(width, height, stride, PIXEL_FORMAT, seq, bytes(payload),
                       bytes(header), captured, start, convert)


class CaptureReceiver:
    """Drain the producer independently of RDP's encoder credit."""

    def __init__(self, channel, mailbox):
        self.channel, self.mailbox = channel, mailbox
        self.ready = threading.Event()
        self.failure = None
        self.produced = self.replaced = 0

    def run(self):
        previous = (0, 0)
        try:
            for _ in range(STREAM_FRAMES):
                frame = read_stream_frame(self.channel, previous, 40 if self.produced == 0 else 15)
                previous = (frame.sequence, frame.captured_ns)
                self.replaced += bool(self.mailbox.publish(frame))
                self.produced += 1
                self.ready.set()
            if not select.select((self.channel,), (), (), 15)[0]:
                raise TimeoutError("Capture channel remained open")
            if self.channel.recv(1, socket.MSG_DONTWAIT):
                raise ValueError("Unexpected capture bytes after final frame")
        except (EOFError, OSError, ValueError, RuntimeError) as exc:
            self.failure = exc
            self.mailbox.close()
        finally:
            self.ready.set()


class BenchmarkReceiver(CaptureReceiver):
    def __init__(self, channel, mailbox, profile):
        super().__init__(channel, mailbox)
        self.profile = profile
        self.cancelled = threading.Event()
        self.failure_lock = threading.Lock()

    def record_failure(self, failure):
        with self.failure_lock:
            if self.failure is None or failure.observed_at < self.failure.observed_at:
                print(failure.record, flush=True)
                self.failure = failure
                self.mailbox.close()

    def run(self, deadline):
        previous = (0, 0)
        context = {"absolute_deadline": deadline, "cancelled": self.cancelled}
        try:
            for sequence in range(1, self.profile.max_sequence + 1):
                frame = read_stream_frame(self.channel, previous, 20 if sequence == 1 else PROFILES["FRAME_IDLE_SECONDS"],
                                          profile=self.profile, expected_sequence=sequence, **context)
                previous = (frame.sequence, frame.captured_ns)
                received_at = time.monotonic_ns()
                if received_at >= int(deadline * 10**9):
                    raise FrameTimeout("FRAME_DEADLINE_EXPIRED", "capture_payload", deadline=deadline,
                                       sequence=sequence, frame_bytes=self.profile.frame_bytes, detail="LIFECYCLE")
                try:
                    replaced = self.mailbox.publish(frame)
                except RuntimeError as exc:
                    if not self.cancelled.is_set() and self.failure is None:
                        raise
                    raise FrameFailure("FRAME_CHANNEL_CANCELLED", "capture_payload", sequence=sequence,
                                       deadline=deadline, detail="CANCELLED") from exc
                if replaced:
                    self.replaced += 1
                    print(f"BENCH_REPLACED={replaced},{sequence}", flush=True)
                self.produced += 1
                final = frame.final
                print(f"BENCH_RECEIVED={sequence},{received_at},{frame.validation_ns},{int(final)}",
                      flush=True)
                del frame
                self.ready.set()
                if final:
                    if read_stream_bytes(self.channel, bytearray(1),
                                         time.monotonic() + PROFILES["FRAME_IDLE_SECONDS"], "capture_terminal",
                                         eof_ok=True, sequence=sequence, frame_bytes=self.profile.frame_bytes,
                                         **context):
                        raise FrameInvalid("FRAME_LENGTH_INVALID", "capture_terminal", "READ",
                                           sequence=sequence, expected_bytes=0, received_bytes=1,
                                           deadline=deadline, detail="EXTRA_BYTES")
                    return
            raise FrameInvalid("FRAME_SAMPLE_LIMIT", "capture_terminal", sequence=previous[0],
                               deadline=deadline, detail="SAMPLE_LIMIT")
        except FrameFailure as exc:
            # Teardown wakes in-progress reads. Keep the error that triggered teardown.
            if exc.code != "FRAME_CHANNEL_CANCELLED":
                self.record_failure(exc)
            elif self.failure is None:
                print(exc.record, flush=True)
        finally:
            self.ready.set()


def activate_benchmark(capture, rdp, profile):
    # The first RDP encoder credit follows activation. All later producer work
    # runs independently of encoder credit and of client verification.
    activation_start = time.monotonic_ns()
    control = bytearray(1)
    read_stream_bytes(rdp, control, activation_start / 10**9 + PROFILES["ACTIVATION_SECONDS"], "relay_activation")
    if control != b"R":
        raise FrameInvalid("FRAME_CONTROL_INVALID", "relay_activation", "READ", detail="CONTROL")
    started = time.monotonic()
    deadline = started + profile.duration + PROFILES["RELAY_DRAIN_SECONDS"]
    transfer_stream_bytes(capture, b"S", started + PROFILES["FRAME_IO_SECONDS"], "capture_start",
                          writing=True, absolute_deadline=deadline)
    print(f"BENCH_ACTIVATION={time.monotonic_ns() - activation_start}", flush=True)
    return deadline


def relay_benchmark(rdp, mailbox, receiver, rdp_process, profile, deadline):
    delivered = 0
    next_send = time.monotonic()
    control = bytearray(1)
    while time.monotonic() < deadline:
        if receiver.failure is not None:
            raise receiver.failure
        if rdp_process.poll() is not None:
            raise FrameFailure("FRAME_PEER_EXITED", "relay_consumer", deadline=deadline)
        sleep = next_send - time.monotonic()
        if sleep > 0:
            time.sleep(min(sleep, max(0, deadline - time.monotonic())))
        wait_until = min(time.monotonic() + PROFILES["FRAME_IDLE_SECONDS"], deadline)
        frame = mailbox.take(max(0, wait_until - time.monotonic()))
        if receiver.failure is not None:
            raise receiver.failure
        if frame is None:
            code, detail = (("FRAME_DEADLINE_EXPIRED", "LIFECYCLE") if wait_until == deadline else
                            ("FRAME_READ_TIMEOUT", "TIMEOUT"))
            raise FrameTimeout(code, "relay_mailbox", deadline=wait_until, detail=detail)
        start = time.monotonic_ns()
        write_deadline = time.monotonic() + PROFILES["FRAME_IO_SECONDS"]
        context = {"absolute_deadline": deadline, "sequence": frame.sequence, "frame_bytes": profile.frame_bytes}
        transfer_stream_bytes(rdp, frame.header, write_deadline, "relay_header", writing=True, **context)
        transfer_stream_bytes(rdp, frame.data, write_deadline, "relay_payload", writing=True, **context)
        sent = time.monotonic_ns()
        delivered += 1
        sequence, final = frame.sequence, frame.final
        del frame
        if final:
            print(f"BENCH_RELAY={sequence},{sent},{sent - start},0", flush=True)
            return delivered
        read_stream_bytes(rdp, control, time.monotonic() + 5, "relay_credit", **context)
        if control != b"R":
            raise FrameInvalid("FRAME_CONTROL_INVALID", "relay_credit", "READ", detail="CONTROL",
                               deadline=deadline, sequence=sequence, frame_bytes=profile.frame_bytes)
        credit_observed = time.monotonic_ns()
        print(f"BENCH_RELAY={sequence},{sent},{sent - start},{credit_observed}", flush=True)
        next_send = time.monotonic() + profile.slow_ms / 1000
    raise FrameTimeout("FRAME_DEADLINE_EXPIRED", "relay_mailbox", deadline=deadline, detail="LIFECYCLE")


def benchmark_usage(role, pid, profile):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    if fields[0] in ("Z", "X"):
        raise ProcessLookupError
    cpu_seconds = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    rss_kib = int(fields[21]) * os.sysconf("SC_PAGE_SIZE") // 1024
    print(f"BENCH_USAGE={role},{time.monotonic_ns()},{cpu_seconds},{rss_kib}", flush=True)
    if rss_kib > profile.rss_budget_kib[role]:
        raise RuntimeError(f"{role} RSS budget exceeded")


def monitor_supervisor(done, receiver, profile):
    try:
        while not done.is_set():
            benchmark_usage("supervisor", os.getpid(), profile)
            done.wait(USAGE_SAMPLE_INTERVAL)
    except (OSError, RuntimeError):
        receiver.record_failure(FrameFailure("FRAME_CAPTURE_FAILED", "supervisor_usage", detail="IO"))


def relay_frames(capture, rdp, mailbox, receiver, rdp_process, timeout=30):
    delivered = acknowledged = 0
    credit = False
    previous = 0
    deadline = time.monotonic() + timeout
    while acknowledged < STREAM_FRAMES:
        if receiver.failure is not None:
            raise RuntimeError("Persistent capture failed") from receiver.failure
        if time.monotonic() >= deadline or rdp_process.poll() not in (None, 0):
            raise RuntimeError("RDP consumer failed or missed its deadline")
        if credit and (frame := mailbox.take(0)) is not None:
            if frame.sequence <= previous:
                raise ValueError("Encoder received a regressing frame sequence")
            rdp.settimeout(2)
            rdp.sendall(frame.header)
            rdp.sendall(frame.data)
            sent = time.monotonic_ns()
            delivered += 1
            previous = frame.sequence
            credit = False
            print(f"STREAM_FRAME sequence={frame.sequence} capture_ns={frame.captured_ns}"
                  f" capture_duration_ns={frame.captured_ns - frame.start_ns}"
                  f" conversion_ns={frame.conversion_ns}"
                  f" capture_to_publication_ns={sent - frame.captured_ns}", flush=True)
            # Only the encoder owns this frame once the bounded socket write completes.
            del frame
        rdp.settimeout(0.05)
        try:
            command = rdp.recv(1)
        except TimeoutError:
            continue
        if command == b"R" and not credit and delivered < STREAM_FRAMES:
            credit = True
        elif acknowledged < delivered and command == bytes([ord("1") + acknowledged]):
            acknowledged += 1
            # Control messages never wait behind pixel data on this direction.
            reply = b"Q" if acknowledged == STREAM_FRAMES else command
            if capture.send(reply, socket.MSG_DONTWAIT) != 1:
                raise RuntimeError("Capture acknowledgement failed")
        else:
            raise ValueError("Unexpected encoder credit, client acknowledgement or consumer EOF")
    return delivered


def verify_stream_diagnostics(client, server):
    client.seek(0)
    server.seek(0)
    checks = re.findall(rb"^STREAM_VERIFIED=([1-3]),([1-9][0-9]{0,19})$", client.read(DIAGNOSTIC_LIMIT), re.M)
    writes = re.findall(rb"^STREAM_WRITTEN_SEQUENCE=([1-3])$", server.read(DIAGNOSTIC_LIMIT), re.M)
    timestamps = [int(ns) for _, ns in checks]
    if ([seq for seq, _ in checks] != [b"1", b"2", b"3"] or writes != [b"1", b"2", b"3"]
            or timestamps != sorted(set(timestamps))):
        raise RuntimeError("Missing or out-of-order full-frame verification evidence")
    for seq, timestamp in enumerate(timestamps, 1):
        print(f"STREAM_CLIENT_VERIFICATION sequence={seq} monotonic_ns={timestamp}", flush=True)


class BenchmarkDiagnosticError(ValueError):
    pass


def peer_diagnostic_records(stream, role, max_sequence, complete):
    fields = {key.encode(): (key, columns, maximum)
              for key, (columns, maximum) in PROFILES["peer_events"](role, max_sequence).items()}
    limit = PROFILES["peer_file_budget"](role, max_sequence)
    size = stream.seek(0, os.SEEK_END)

    def reject(code, event, expected, observed):
        print(f"BENCH_DIAGNOSTIC_ERROR={role},{code},{event},{expected},{observed}", flush=True)
        raise BenchmarkDiagnosticError(code)

    # At the inherited file-size ceiling bytes may have been lost to EFBIG.
    if size > limit or size >= BENCH_DIAGNOSTIC_LIMIT:
        reject("DIAGNOSTIC_BYTE_LIMIT", "BYTES", limit, size)
    stream.seek(0)
    counts = dict.fromkeys(fields, 0)
    while line := stream.readline(limit + 1):
        if not line.endswith(b"\n"):
            reject("DIAGNOSTIC_INCOMPLETE_LINE", "BYTES", 1, 0)
        if not line.startswith(b"BENCH_"):
            continue
        key, _, value = line[6:-1].partition(b"=")
        if key not in fields:
            continue
        event, columns, maximum = fields[key]
        counts[key] += 1
        if counts[key] > maximum:
            reject("DIAGNOSTIC_RECORD_LIMIT", event, maximum, counts[key])
        parts = value.split(b",", columns)
        if len(parts) != columns or not all(0 < len(part) <= 20 and part.isdigit() for part in parts):
            reject("DIAGNOSTIC_INVALID_RECORD", event, columns, len(parts))
        yield f"BENCH_PEER_{event}={value.decode('ascii')}"
    if complete:
        for key, count in counts.items():
            if not count:
                reject("DIAGNOSTIC_MISSING_RECORD", fields[key][0], 1, count)


def export_benchmark_diagnostics(client, server, profile, *, complete=True):
    # Peers have exited. Validate each closed writer's file before exporting
    # both in source order. The second pass avoids retaining a frame-sized list.
    peers = ((client, "client"), (server, "server"))
    # Forward bounded causal records even when independent telemetry is incomplete.
    prefix = PROFILES["FRAME_FAILURE_RECORD"]
    for stream, role in peers:
        if stream.seek(0, os.SEEK_END) > PROFILES["peer_file_budget"](role, profile.max_sequence):
            continue
        stream.seek(0)
        allowed = {"client_receive"} if role == "client" else {
            "server_credit", "server_header", "server_payload", "server_connection"}
        count = 0
        for line in stream:
            if line.startswith(prefix) and line.endswith(b"\n"):
                failure = PROFILES["parse_frame_failure"](line)
                if failure is not None and failure["stage"] in allowed:
                    print(line[:-1].decode("ascii"), flush=True)
                    count += 1
                    if count == 2:
                        break
    for stream, role in peers:
        for _ in peer_diagnostic_records(stream, role, profile.max_sequence, complete):
            pass
    for stream, role in peers:
        for record in peer_diagnostic_records(stream, role, profile.max_sequence, complete):
            print(record, flush=True)


def sample_rdp_processes(client, server, deadline, profile=None):
    if profile:
        live = {"client": client, "server": server}
        while live and time.monotonic() < deadline:
            for role, process in tuple(live.items()):
                try:
                    if process.poll() is not None:
                        raise ProcessLookupError
                    benchmark_usage(role, process.pid, profile)
                except (FileNotFoundError, ProcessLookupError):
                    print(f"BENCH_USAGE_STOPPED={role},{time.monotonic_ns()}", flush=True)
                    del live[role]
            if "client" in live:
                time.sleep(USAGE_SAMPLE_INTERVAL)
            else:
                return
        return
    samples = [[0, 0], [0, 0]]
    while client.poll() is None and time.monotonic() < deadline:
        for process, peak in zip((client, server), samples):
            try:
                fields = Path(f"/proc/{process.pid}/stat").read_text().rsplit(")", 1)[1].split()
            except FileNotFoundError:
                continue
            peak[0] = max(peak[0], int(fields[11]) + int(fields[12]))
            peak[1] = max(peak[1], int(fields[21]))
        time.sleep(0.02)
    for role, (ticks, pages) in zip(("client", "server"), samples):
        print(f"STREAM_PROCESS_USAGE role={role} sampled_cpu_seconds={ticks / os.sysconf('SC_CLK_TCK')}"
              f" sampled_peak_rss_kib={pages * os.sysconf('SC_PAGE_SIZE') // 1024}", flush=True)


def launch_streaming(server, client, capture_client, private_library, library_sha256, benchmark=None):
    profile = BenchmarkProfile.parse(benchmark) if benchmark is not None else None
    if not re.fullmatch("[0-9a-f]{64}", library_sha256):
        raise ValueError("Expected private library SHA256")
    harness = Path(__file__).resolve().parents[2] / "tools/headless-qualification.py"
    with ExitStack() as stack:
        capture, capture_child = (stack.enter_context(sock) for sock in socket.socketpair())
        rdp, rdp_child = (stack.enter_context(sock) for sock in socket.socketpair())
        mailbox = FrameQueue()
        receiver = BenchmarkReceiver(capture, mailbox, profile) if profile else CaptureReceiver(capture, mailbox)
        if profile:
            for channel in (capture, capture_child, rdp, rdp_child):
                for option in (socket.SO_SNDBUF, socket.SO_RCVBUF):
                    channel.setsockopt(socket.SOL_SOCKET, option, PROFILES["SOCKET_BUFFER_BYTES"])
        capture_fd = capture_child.fileno()
        rdp_fd = rdp_child.fileno()
        capture_command = [
            "/usr/bin/python3", "-I", str(harness), "--authorized-lab", "patched-frame",
            "--gpu-discovery", "--private-aquamarine", private_library,
            "--private-aquamarine-sha256", library_sha256, "--capture-stream-fd", str(capture_fd),
            "--capture-client", str(capture_client),
        ]
        if profile:
            capture_command += ["--benchmark", benchmark]
            capture.setblocking(False)
            rdp.setblocking(False)
        producer = subprocess.Popen(capture_command, pass_fds=(capture_fd,),
                                    env={"PATH": "/usr/bin", "LC_ALL": "C"}, stdin=subprocess.DEVNULL)
        capture_child.close()
        consumer = None
        reader = None
        done = threading.Event()
        sampler = (threading.Thread(target=monitor_supervisor, args=(done, receiver, profile),
                                    name="benchmark-usage") if profile else None)
        try:
            if profile:
                ready = bytearray(1)
                read_stream_bytes(capture, ready, time.monotonic() + PROFILES["CAPTURE_STARTUP_SECONDS"],
                                  "capture_ready")
                if ready != b"P":
                    raise FrameInvalid("FRAME_CONTROL_INVALID", "capture_ready", "READ", detail="CONTROL")
                sampler.start()
            else:
                reader = threading.Thread(target=receiver.run, name="capture-receiver")
                reader.start()
                if not receiver.ready.wait(42) or receiver.failure is not None:
                    raise RuntimeError("Persistent Wayland producer did not publish")
            consumer = subprocess.Popen(sandbox(Path(__file__).resolve(), server, client, stream_fd=rdp_fd,
                                                **({"benchmark": benchmark} if profile else {})),
                                        pass_fds=(rdp_fd,), stdin=subprocess.DEVNULL)
            rdp_child.close()
            if profile:
                deadline = activate_benchmark(capture, rdp, profile)
                reader = threading.Thread(target=receiver.run, args=(deadline + 3,), name="capture-receiver")
                reader.start()
                delivered = relay_benchmark(rdp, mailbox, receiver, consumer, profile, deadline)
            else:
                delivered = relay_frames(capture, rdp, mailbox, receiver, consumer)
            try:
                consumer_code = consumer.wait(timeout=5)
                producer_code = producer.wait(timeout=8)
            except subprocess.TimeoutExpired as exc:
                if profile:
                    stage = "relay_consumer" if consumer.poll() is None else "capture_worker"
                    raise FrameTimeout("FRAME_DEADLINE_EXPIRED", stage, detail="LIFECYCLE") from exc
                raise
            if consumer_code != 0 or producer_code != 0:
                if profile:
                    raise FrameFailure("FRAME_PEER_EXITED",
                                       "relay_consumer" if consumer_code != 0 else "capture_worker")
                raise RuntimeError("Streaming namespace failed qualification or cleanup")
            reader.join(timeout=2)
            if profile and receiver.failure is not None:
                raise receiver.failure
            if (reader.is_alive() or receiver.failure is not None
                    or (not profile and receiver.produced != STREAM_FRAMES)
                    or (profile and (receiver.produced != delivered + receiver.replaced
                                     or (profile.slow_ms and not receiver.replaced)))):
                raise RuntimeError("Capture channel or replacement accounting did not qualify")
        except FrameFailure as exc:
            if profile:
                receiver.record_failure(exc)
            raise
        finally:
            done.set()
            if profile:
                receiver.cancelled.set()
            mailbox.close()
            for channel in (capture, rdp):
                with suppress(OSError):
                    channel.shutdown(socket.SHUT_RDWR)
            try:
                if reader is not None and reader.ident is not None:
                    reader.join(timeout=3)
                if sampler is not None and sampler.ident is not None:
                    sampler.join(timeout=2)
            finally:
                for process in (consumer, producer):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            reap(process)
        print(f"STREAM_TOTALS produced={receiver.produced} delivered={delivered}"
              f" replaced={receiver.replaced} peak_pending_depth={mailbox.peak_depth}", flush=True)
    if profile:
        print("BENCHMARK_PIPELINE_STATUS=PASS", flush=True)
    print("CAPTURE_PROTOCOL_SELECTION=ext_image_copy_capture_v1")
    print("RDP_NAMESPACE_TEARDOWN=PASS")
    print("FRAME_CHANNEL_STATUS=PASS_LIVE")
    if not profile:
        print("FRAME_SEQUENCE_STATUS=PASS_LIVE")
    print("IRONRDP_STREAMING_STATUS=PASS_LIVE")
    print("MULTI_FRAME_CLIENT_STATUS=PASS_LIVE")
    print("PERFORMANCE_MEASUREMENT_STATUS=COLLECTED_LOCAL")
    print("TLS_STATUS=PASS_LIVE")
    print("NETWORK_ISOLATION_STATUS=PASS_LIVE")
    print("CLEANUP_STATUS=PASS_LIVE")
    print("PERSISTENT_CAPTURE_STATUS=PASS_LIVE", flush=True)
    if not profile:
        print("WAYLAND_STREAM_QUALIFICATION_STATUS=PASS_LIVE", flush=True)


def launch_wayland_namespace(server, client, frame):
    with tempfile.TemporaryDirectory(prefix="oe-rdp-handoff-", dir="/tmp") as directory:
        wire = frame.encode()
        frame_sha256 = hashlib.sha256(wire).hexdigest()
        artifact = Path(directory) / "capture.bin"
        fd = os.open(artifact, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        with os.fdopen(fd, "wb") as stream:
            stream.write(wire)
        with tempfile.TemporaryFile(dir=directory) as empty:
            subprocess.run(sandbox(Path(__file__).resolve(), server, client, artifact, frame_sha256),
                           check=True, timeout=50, stdin=empty)


def raise_shutdown(_signal, _frame):
    raise SystemExit(143)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--experimental-rdp", nargs=2, metavar=("SERVER", "CLIENT"))
    modes.add_argument("--experimental-wayland-rdp", nargs=4,
                       metavar=("SERVER", "CLIENT", "PRIVATE_AQUAMARINE", "LIBRARY_SHA256"))
    modes.add_argument("--experimental-wayland-stream", nargs=5,
                       metavar=("SERVER", "CLIENT", "CAPTURE_CLIENT", "PRIVATE_AQUAMARINE", "LIBRARY_SHA256"))
    modes.add_argument("--probe-stream-descriptor", action="store_true")
    modes.add_argument("--inside-private-loopback", nargs=len(NAMESPACES), help=argparse.SUPPRESS)
    parser.add_argument("--wayland-frame-sha256", help=argparse.SUPPRESS)
    parser.add_argument("--stream-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--benchmark", help=argparse.SUPPRESS)
    parser.add_argument("--prior", type=Path, action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--allow-high-resolution", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--allow-uncapped", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--allow-stress", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (args.prior or args.allow_high_resolution or args.allow_uncapped or args.allow_stress) and (
            not args.experimental_wayland_stream or not args.benchmark):
        parser.error("Benchmark admission options require a host benchmark launch")
    if args.stream_fd is not None and (
            not args.inside_private_loopback or args.wayland_frame_sha256 is not None
            or not 3 <= args.stream_fd < 128):
        parser.error("Invalid private stream descriptor")
    if args.wayland_frame_sha256 is not None and (
            not args.inside_private_loopback or not re.fullmatch("[0-9a-f]{64}", args.wayland_frame_sha256)):
        parser.error("Invalid private Wayland handoff")
    profile = None
    if args.benchmark is not None:
        if not (args.experimental_wayland_stream or args.stream_fd is not None):
            parser.error("Benchmark requires streaming")
        try:
            profile = BenchmarkProfile.parse(args.benchmark)
            if args.experimental_wayland_stream:
                admission = runpy.run_path(str(Path(__file__).with_name("benchmark.py")))
                admission["validate_admission"](profile, args)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    try:
        if args.inside_private_loopback:
            if args.stream_fd is None:
                worker(args.inside_private_loopback, args.wayland_frame_sha256)
            else:
                worker(args.inside_private_loopback, stream_fd=args.stream_fd,
                       **({"profile": profile} if profile else {}))
        elif args.probe_stream_descriptor:
            verify_descriptor_handoff()
        elif args.experimental_wayland_stream:
            mode = args.experimental_wayland_stream
            server, client, capture = (Path(path).resolve(strict=True) for path in mode[:3])
            launch_streaming(server, client, capture, *mode[3:],
                             **({"benchmark": args.benchmark} if profile else {}))
        else:
            mode = args.experimental_wayland_rdp or args.experimental_rdp
            server, client = (Path(path).resolve(strict=True) for path in mode[:2])
            frame = None
            if args.experimental_wayland_rdp:
                try:
                    frame = capture_qualified_wayland(*mode[2:])
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    print("WAYLAND_CAPTURE_PROVIDER_STATUS=FAIL", flush=True)
                    raise
                print("WAYLAND_CAPTURE_PROVIDER_STATUS=PASS", flush=True)
                print("FRAME_PROVENANCE_STATUS=PASS", flush=True)
                print("FRAME_CONVERSION_STATUS=PASS", flush=True)
            launch_namespace(server, client, frame)
            if frame is not None:
                print("CHALLENGE_FRAME_STATUS=PASS_LIVE", flush=True)
    except (TimeoutError, subprocess.TimeoutExpired):
        parser.exit(1, "RDP qualification stopped at a deadline.\n")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        if (args.probe_stream_descriptor and isinstance(error, OSError)
                and error.errno in {errno.EPERM, errno.EACCES}):
            parser.exit(1, "BUBBLEWRAP_DESCRIPTOR_PROBE=DENIED\n")
        parser.exit(1, "RDP qualification stopped. See bounded case diagnostics when available.\n")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, raise_shutdown)
    main()
