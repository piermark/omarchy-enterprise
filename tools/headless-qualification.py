#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Qualify an isolated Hyprland desktop in an authorized disposable lab VM."""

import argparse
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import runpy
import shlex
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack, contextmanager, suppress
from itertools import islice

STREAM_PROFILES = runpy.run_path(str(Path(__file__).with_name("oe_lab_profiles.py")))
BenchmarkProfile = STREAM_PROFILES["Profile"]
CAPTURE_AS_BYTES = STREAM_PROFILES["CAPTURE_AS_BYTES"]

OUTPUT = "OE-LAB"
RENDER = Path("/dev/dri/renderD128")
RENDER_MODES = ("render-node", "patched-frame")
GPU_SLOT = "0000:00:02.0"
GPU_PCI = Path("sys/devices/pci0000:00") / GPU_SLOT
PCI_FIELDS = ("uevent", "vendor", "device", "subsystem_vendor", "subsystem_device", "revision")
PRIVATE_AQUAMARINE = Path("/lab/private/libaquamarine.so.14")
SIZE = (320, 240)
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255))
CHALLENGE_COLORS = (COLORS[2], COLORS[3], COLORS[1], COLORS[0])
PPM_HEADER = re.compile(rb"P6\n([1-9][0-9]{0,8}) ([1-9][0-9]{0,8})\n255\n")
FRAME_LIMIT = SIZE[0] * SIZE[1] * 3 + 64
CAPTURE = "synthetic-frame.ppm"
APP_ID = "oe-lab-fixture"
CONFIG_NAME = "hyprland.lua"
CONFIG = """hl.monitor({
    output = "OE-LAB",
    mode = "320x240@60",
    position = "0x0",
    scale = 1,
    transform = 0,
})

hl.config({
    xwayland = { enabled = false },
    general = { border_size = 0, gaps_in = 0, gaps_out = 0 },
    decoration = {
        rounding = 0,
        active_opacity = 1.0,
        inactive_opacity = 1.0,
        fullscreen_opacity = 1.0,
        shadow = { enabled = false },
        blur = { enabled = false },
    },
    animations = { enabled = false },
    render = { cm_enabled = false },
    ecosystem = { no_update_news = true, no_donation_nag = true },
    debug = { disable_logs = false, enable_stdout_logs = true },
    misc = {
        disable_hyprland_logo = true,
        disable_splash_rendering = true,
        disable_watchdog_warning = true,
    },
    cursor = { invisible = true },
})
"""
NAMESPACES = ("user", "pid", "mnt", "net", "ipc", "uts")
LAB = Path("/lab")
RUNTIME = LAB / "runtime"
SOCKET = RUNTIME / "wayland-oe-lab"
ENV = {
    "PATH": "/usr/bin", "LANG": "C.UTF-8", "HOME": "/lab/home",
    "USER": "oe-lab", "LOGNAME": "oe-lab", "XDG_RUNTIME_DIR": str(RUNTIME),
    "XDG_CONFIG_HOME": "/lab/config", "XDG_DATA_HOME": "/lab/data",
    "XDG_CACHE_HOME": "/lab/cache", "XDG_STATE_HOME": "/lab/state",
    "XDG_CONFIG_DIRS": "/lab/config", "XDG_DATA_DIRS": "/usr/share",
    "XDG_SESSION_TYPE": "wayland", "HYPRLAND_NO_RT": "1", "HYPRLAND_NO_CRASHREPORTER": "1",
    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/lab/no-session-bus",
    "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/lab/no-system-bus",
    "LP_NUM_THREADS": "2",
}
FORBIDDEN = ("/home", "/root", "/run", "/var", "/sys", "/etc",
             "/dev/input", "/dev/dri/card*", "/dev/tty[0-9]*", "/tmp/.X11-unix")
SCANNER_XML = "/usr/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml"
LOG_LIMIT = 4 * 1024**2
LOG_LINE_LIMIT = 320
BACKEND_STAGES = {
    "backend_candidates": r"aquamarine backend|requested backend",
    "drm_backend": r"\bdrm\b.*backend|backend.*\bdrm\b|libseat|open a session",
    "headless_backend": r"headless",
    "wayland_backend": r"wayland backend|binding to global|missing protocols",
    "render_node": r"render.?node|/dev/dri|drmGetDeviceFromDevId|main device",
    "drm_fd": r"drm.?fd|with fd|reopenDRMNode|drm file descriptor",
    "gbm_allocator": r"\bgbm\b|allocator",
    "egl": r"\begl\b|eglInitialize|Renderer:",
}
FATAL = re.compile(r"\[\s*(?:CRIT|CRITICAL|FATAL)\b|\bwhat\(\):|"
                   r"\bfatal error\b|\bassertion failed\b", re.IGNORECASE)
ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PRIVATE_PATH = re.compile(
    r"/lab/runtime/hypr/[^/\s]+|/tmp/oe-headless-[^/\s]+|"
    r"/(?:home|root|run/user|var/home|lab/home)(?:/[^\s'\"]*)?"
)


class QualificationError(RuntimeError):
    pass


def emit(stage, status, *, stream=None, **evidence):
    print(json.dumps({"stage": stage, "status": status, **evidence}), file=stream, flush=True)


def require(condition, message):
    if not condition:
        raise QualificationError(message)


def lab_config(profile=None):
    if profile is None:
        return CONFIG
    return CONFIG.replace("320x240@60", f"{profile.resolution}@{profile.refresh}")


def validate_config(path, profile=None):
    require(path.read_bytes() == lab_config(profile).encode(), "Configuration differs from the fixed lab profile")


def private_directory(path, uid):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == uid
            and stat.S_IMODE(info.st_mode) == 0o700,
            f"{path} must be an owned, nonsymlink directory with mode 0700")


def private_log(path, *parts):
    """Read an owned regular file without following components outside the runtime."""
    with ExitStack() as stack:
        parent = None
        for name in (path, *parts[:-1]):
            parent = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
            info = os.fstat(parent)
            require(info.st_uid == os.getuid() and not info.st_mode & 0o022,
                    "Unsafe diagnostic directory")
            if name == path:
                require(stat.S_IMODE(info.st_mode) == 0o700, "Runtime is not private")
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077, "Unsafe diagnostic file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(LOG_LIMIT + 1)
    return data[:LOG_LIMIT], len(data) > LOG_LIMIT


def sanitize_log_line(raw):
    line = ESCAPE.sub("", raw.decode(errors="replace"))
    line = "".join(char for char in line if char.isprintable() or char == "\t")
    return PRIVATE_PATH.sub("<private-path>", line).strip()


def summarize_log(data):
    patterns = {stage: re.compile(pattern, re.IGNORECASE)
                for stage, pattern in BACKEND_STAGES.items()}
    evidence = {stage: [] for stage in patterns}
    first_fatal = None
    for raw in data.split(b"\n"):
        line = sanitize_log_line(raw)
        bounded = line[:LOG_LINE_LIMIT]
        if first_fatal is None and FATAL.search(line):
            first_fatal = bounded
        for stage, pattern in patterns.items():
            lines = evidence[stage]
            if len(lines) < 4 and pattern.search(line) and bounded not in lines:
                lines.append(bounded)
    return evidence, first_fatal


def collect_logs(runtime):
    sources = [("stdout", ("compositor.stdout.log",))]
    try:
        private_directory(runtime, os.getuid())
        instances = runtime / "hypr"
        if stat.S_ISDIR(instances.lstat().st_mode):
            with os.scandir(instances) as entries:
                for entry in islice(entries, 4):
                    if entry.is_dir(follow_symlinks=False):
                        sources.append(("hyprland", ("hypr", entry.name, "hyprland.log")))
    except FileNotFoundError:
        pass
    except (QualificationError, OSError):
        emit("diagnostic_log", "REJECTED", source="hyprland")
    for source, parts in sources:
        try:
            data, truncated = private_log(runtime, *parts)
        except FileNotFoundError:
            continue
        except (QualificationError, OSError):
            emit("diagnostic_log", "REJECTED", source=source)
            continue
        stages, first_fatal = summarize_log(data)
        emit("diagnostic_log", "COLLECTED", source=source, bytes_read=len(data),
             scan_limit_reached=truncated or len(data) == LOG_LIMIT,
             backend_evidence=stages, first_fatal=first_fatal)


def namespaces():
    return {name: os.readlink(f"/proc/self/ns/{name}") for name in NAMESPACES}


def validate_namespaces(host, current):
    require(set(host) == set(current) == set(NAMESPACES)
            and all(host[name] != current[name] for name in NAMESPACES),
            "Parent and worker do not have distinct required namespaces")


def validate_render_device(node, minor):
    info = node.lstat()
    require(stat.S_ISCHR(info.st_mode) and os.major(info.st_rdev) == 226
            and os.minor(info.st_rdev) == minor and os.access(node, os.R_OK | os.W_OK),
            f"{node.name} is not an accessible DRM render character device")


def discovery_layout(minor):
    render = GPU_PCI / "drm" / f"renderD{minor}"
    links = {
        Path(f"sys/dev/char/226:{minor}"): render,
        Path("sys/class/drm") / render.name: render,
        Path("sys/bus/pci/devices") / GPU_SLOT: GPU_PCI,
        render / "device": GPU_PCI,
        render / "subsystem": Path("sys/class/drm"),
        GPU_PCI / "subsystem": Path("sys/bus/pci"),
        GPU_PCI / "driver": Path("sys/bus/pci/drivers/i915"),
    }
    files = {GPU_PCI / field for field in PCI_FIELDS} | {render / "dev", render / "uevent"}
    return links, files


def validate_discovery_metadata(base, minor):
    links, files = discovery_layout(minor)
    for link, target in links.items():
        path = base / link
        require(path.is_symlink() and path.resolve(strict=True) == base / target
                and (base / target).is_dir() and (base / target).resolve(strict=True) == base / target,
                f"Unexpected GPU discovery link: /{link}")
    for name in files:
        path = base / name
        require(stat.S_ISREG(path.lstat().st_mode) and path.resolve(strict=True) == path,
                f"Unexpected GPU discovery attribute: /{name}")
    pci = base / GPU_PCI
    require((pci / "vendor").read_text().strip() == "0x8086"
            and (pci / "device").read_text().strip() == "0x4680", "Unexpected GPU PCI identity")
    event = (pci / "uevent").read_text().splitlines()
    require({"DRIVER=i915", f"PCI_SLOT_NAME={GPU_SLOT}", "PCI_ID=8086:4680"} <= set(event),
            "Unexpected GPU PCI uevent")
    render = pci / "drm" / f"renderD{minor}"
    require((render / "dev").read_text().strip() == f"226:{minor}"
            and {f"MAJOR=226", f"MINOR={minor}", f"DEVNAME=dri/{render.name}", "DEVTYPE=drm_minor"}
            <= set((render / "uevent").read_text().splitlines()), "Unexpected DRM render metadata")


def resolve_gpu_discovery(base):
    drm = base / GPU_PCI / "drm"
    require(drm.resolve(strict=True) == drm, "Unexpected canonical PCI DRM directory")
    candidates = [path for path in drm.iterdir() if re.fullmatch(r"renderD[0-9]+", path.name)]
    require(len(candidates) == 1, "Expected one render node for the authorized PCI function")
    minor = int(candidates[0].name.removeprefix("renderD"))
    require(128 <= minor <= 191 and candidates[0].name == f"renderD{minor}",
            "GPU metadata does not name a DRM render minor")
    validate_discovery_metadata(base, minor)
    validate_render_device(base / "dev/dri" / candidates[0].name, minor)
    return minor


def validate_discovery_view(base, minor, mountinfo):
    require(resolve_gpu_discovery(base) == minor, "Mounted render node differs from the authorized node")
    links, files = discovery_layout(minor)
    expected = set(links) | set(links.values()) | files
    expected |= {parent for path in expected for parent in path.parents if parent != Path(".")}
    require({path.relative_to(base) for path in (base / "sys").rglob("*")} == expected - {Path("sys")},
            "Unexpected entry in the GPU discovery view")
    mounts = {}
    for line in mountinfo.splitlines():
        fields, source = line.split(" - ", 1)
        _, _, _, root, path, options, *_ = fields.split()
        if path == "/sys" or path.startswith("/sys/"):
            require(path not in mounts and "ro" in options.split(","),
                    f"Stacked or writable GPU discovery mount: {path}")
            mounts[path] = (source.split()[0], root)
    expected_mounts = {"/sys": ("tmpfs", "/")}
    expected_mounts.update({f"/{path}": ("sysfs", f"/{path.relative_to('sys')}") for path in files})
    require(mounts == expected_mounts,
            "Unexpected GPU discovery mount allowlist")


def validate_devices(base, gpu, minor=128):
    nodes = set((base / "dev/dri").glob("*"))
    expected = {base / "dev/dri" / f"renderD{minor}"} if gpu else set()
    require(nodes == expected, "Unexpected DRM devices")
    if gpu:
        validate_render_device(expected.pop(), minor)


def validate_resources(base, gpu, discovery_minor=None):
    for pattern in FORBIDDEN:
        if pattern == "/sys" and discovery_minor is not None:
            continue
        require(not list(base.glob(pattern.lstrip("/"))), f"Forbidden resource is visible: {pattern}")
    validate_devices(base, gpu, discovery_minor if discovery_minor is not None else 128)


def validate_network():
    interfaces = Path("/proc/net/dev").read_text().splitlines()[2:]
    require({line.split(":")[0].strip() for line in interfaces} == {"lo"},
            "Network namespace has interfaces besides loopback")
    for table in ("tcp", "tcp6", "udp", "udp6", "raw", "raw6"):
        path = Path("/proc/net") / table
        if path.exists():
            require(len(path.read_text().splitlines()) == 1, f"Unexpected Internet socket in {table}")


def validate_network_filter():
    for family in (socket.AF_INET, socket.AF_INET6, socket.AF_PACKET):
        try:
            with socket.socket(family, socket.SOCK_DGRAM):
                pass
        except OSError as exc:
            require(exc.errno == errno.EPERM, "Network filter did not return EPERM")
        else:
            raise QualificationError("Unexpected ability to open a network socket")


def sandbox(scratch, gpu, discovery_minor=None):
    command = ["/usr/bin/bwrap", "--unshare-user", "--disable-userns", "--unshare-pid",
               "--unshare-net", "--unshare-ipc", "--unshare-uts", "--die-with-parent",
               "--new-session", "--cap-drop", "ALL", "--clearenv",
               "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
               "--symlink", "usr/lib", "/lib64", "--symlink", "usr/bin", "/bin",
               "--proc", "/proc", "--dev", "/dev", "--size", str(16 * 1024**2),
               "--tmpfs", "/tmp", "--bind", str(scratch), "/lab", "--chdir", "/lab"]
    if discovery_minor is not None:
        require(gpu and type(discovery_minor) is int and 128 <= discovery_minor <= 191,
                "GPU discovery requires a valid render minor")
    if gpu:
        node = str(RENDER if discovery_minor is None else RENDER.with_name(f"renderD{discovery_minor}"))
        command += ["--dev-bind", node, node]
    if discovery_minor is not None:
        links, files = discovery_layout(discovery_minor)
        command += ["--tmpfs", "/sys"]
        for path in sorted(files):
            command += ["--ro-bind", f"/{path}", f"/{path}"]
        for path, target in links.items():
            command += ["--dir", f"/{target}", "--symlink", os.path.relpath(target, path.parent), f"/{path}"]
        command += ["--remount-ro", "/sys"]
    for key, value in ENV.items():
        command += ["--setenv", key, value]
    if not gpu:
        command += ["--setenv", "LIBGL_ALWAYS_SOFTWARE", "1"]
    return command


def validate_boundary(metadata):
    require(os.getuid() == metadata["uid"] != 0, "Unexpected worker UID")
    validate_namespaces(metadata["namespaces"], namespaces())
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    require(int(status["CapEff"], 16) == 0 and int(status["CapPrm"], 16) == 0
            and status["NoNewPrivs"].strip() == "1", "Worker has privileges or can acquire them")
    require(all(os.environ.get(key) == value for key, value in ENV.items())
            and not any(key in os.environ for key in ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET",
                                                       "HYPRLAND_INSTANCE_SIGNATURE", "SSH_AUTH_SOCK")),
            "Worker inherited host session state")
    discovery_minor = metadata.get("discovery_minor")
    require(discovery_minor is None or (metadata["mode"] in RENDER_MODES and metadata["gpu"]
                                       and type(discovery_minor) is int and 128 <= discovery_minor <= 191),
            "Invalid GPU discovery profile")
    validate_resources(Path("/"), metadata["gpu"], discovery_minor)
    require(os.statvfs("/usr").f_flag & os.ST_RDONLY, "/usr is writable")
    mountinfo = Path("/proc/self/mountinfo").read_text()
    mounts = [line.split()[4] for line in mountinfo.splitlines()]
    require(not any(path.startswith(("/usr/", "/lab/")) for path in mounts),
            "Unexpected nested mount in the binary or scratch tree")
    for name in ("home", "config", "data", "cache", "state", "runtime"):
        private_directory(LAB / name, metadata["uid"])
    require(not any(RUNTIME.iterdir()), "Private runtime must start empty")
    require(resource.getrlimit(resource.RLIMIT_CORE) == (0, 0), "Core limit was not inherited")
    validate_network_filter()
    validate_network()
    if discovery_minor is not None:
        try:
            validate_discovery_view(Path("/"), discovery_minor, mountinfo)
        except (QualificationError, OSError) as exc:
            emit("gpu_discovery_view", "FAIL", reason=str(exc))
            raise
        emit("gpu_discovery_view", "PASS", render_node=f"/dev/dri/renderD{discovery_minor}",
             pci_slot=GPU_SLOT)
    (LAB / "isolation-verified").touch(exist_ok=False)
    emit("isolation", "PASS", mode=metadata["mode"])


def run_command(args, *, timeout=5, **kwargs):
    try:
        return subprocess.run(args, check=True, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise QualificationError(f"{Path(args[0]).name} timed out after {timeout}s") from exc
    except subprocess.CalledProcessError as exc:
        detail = sanitize_log_line((exc.stderr or b"")[:LOG_LINE_LIMIT])
        raise QualificationError(f"{Path(args[0]).name} exited with status {exc.returncode}"
                                 + (f" ({detail})" if detail else "")) from exc


@contextmanager
def owned_process(args, *, cleanup_stage=None, cleanup_stream=None, stdin=subprocess.DEVNULL, **kwargs):
    start = time.monotonic()
    child = subprocess.Popen(args, stdin=stdin, **kwargs)
    try:
        yield child
    finally:
        cleanup = "NONE"
        if child.poll() is None:
            cleanup = "SIGTERM"
            with suppress(ProcessLookupError):
                child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                cleanup = "SIGKILL"
                with suppress(ProcessLookupError):
                    child.kill()
                child.wait(timeout=2)
        if cleanup_stage:
            name = None
            if child.returncode < 0:
                name = "UNKNOWN"
                with suppress(ValueError):
                    name = signal.Signals(-child.returncode).name
            emit(cleanup_stage, "FORCED" if cleanup == "SIGKILL" else "REAPED", stream=cleanup_stream,
                 exit_code=child.returncode, signal=name, cleanup=cleanup,
                 elapsed_ms=int((time.monotonic() - start) * 1000))
        if cleanup == "SIGKILL" and sys.exc_info()[0] is None:
            raise QualificationError(f"{Path(args[0]).name} required forced cleanup")


def wait_for(child, predicate, label, timeout=8, *, application=None):
    start = time.monotonic()
    deadline = start + timeout
    status = "TIMEOUT"
    while time.monotonic() < deadline:
        if child.poll() is not None:
            status = "UNEXPECTED_EXIT"
            break
        try:
            result = predicate()
        except (OSError, ValueError, QualificationError) as error:
            if application is not None:
                status = "TIMEOUT" if isinstance(error.__cause__, subprocess.TimeoutExpired) else "CHECK_FAILED"
                emit("desktop_application_readiness", status, stream=sys.stderr, application=application,
                     elapsed_ms=int((time.monotonic() - start) * 1000))
            raise
        if result and time.monotonic() < deadline:
            if child.poll() is None:
                status = "READY"
                break
            status = "UNEXPECTED_EXIT"
            break
        time.sleep(0.05)
    if application is not None:
        emit("desktop_application_readiness", status, stream=sys.stderr, application=application,
             elapsed_ms=int((time.monotonic() - start) * 1000))
    if status == "READY":
        return result
    if status == "UNEXPECTED_EXIT":
        raise QualificationError(f"{label}: child exited with status {child.returncode}")
    raise QualificationError(f"{label} timed out after {timeout}s")


def control_socket():
    sockets = [path for path in RUNTIME.glob("hypr/*/.socket.sock")
               if stat.S_ISSOCK(path.lstat().st_mode) and path.stat().st_uid == os.getuid()]
    require(len(sockets) <= 1, "Unexpected Hyprland instance count")
    return sockets[0] if sockets else None


def bounded_file(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1,
                "Unsafe synthetic diagnostic file")
        require(info.st_size <= limit, "Synthetic diagnostic file exceeds size limit")
        data = stream.read(limit + 1)
        require(len(data) <= limit, "Synthetic diagnostic file exceeds size limit")
        return data


def ppm_dimensions(header):
    return tuple(map(int, header.groups())) if header else None


def complete_ppm(data, header):
    return ppm_dimensions(header) == SIZE and len(data) == header.end() + SIZE[0] * SIZE[1] * 3


def decode_frame(data, header):
    require(len(data) <= FRAME_LIMIT, "Captured PPM exceeds size limit")
    require(complete_ppm(data, header), "Captured PPM dimensions or length are invalid")
    return memoryview(data)[header.end():]


def distribution(counts, limit):
    dominant = counts.most_common(limit)
    return {"dominant": [{"rgb": rgb, "pixels": count} for rgb, count in dominant],
            "other_pixels": counts.total() - sum(count for _, count in dominant),
            "unique_colors": len(counts)}


def validate_frame(data, colors=COLORS):
    header = PPM_HEADER.match(data[:64])
    try:
        pixels = decode_frame(data, header)
    except QualificationError as exc:
        emit("frame_diagnostics", "FAIL", captured_size=ppm_dimensions(header),
             expected_size=SIZE, captured_bytes=len(data), reason=str(exc))
        raise
    width, height = SIZE
    half_width, half_height = width // 2, height // 2
    margin, tolerance = 4, 8  # Keep the existing acceptance criteria.
    total_colors = Counter()
    quadrants = []
    first = None
    for index, expected in enumerate(colors):
        left, top = index % 2 * half_width, index // 2 * half_height
        counts = Counter()
        first_in_quadrant = None
        mismatches = 0

        def sample(x, y):
            offset = (y * width + x) * 3
            return {"at": (x, y), "expected_rgb": expected,
                    "observed_rgb": tuple(pixels[offset:offset + 3])}

        for y in range(top, top + half_height):
            for x in range(left, left + half_width):
                offset = (y * width + x) * 3
                rgb = tuple(pixels[offset:offset + 3])
                counts[rgb] += 1
                if (left + margin <= x < left + half_width - margin
                        and top + margin <= y < top + half_height - margin
                        and any(abs(a - b) > tolerance for a, b in zip(rgb, expected))):
                    mismatches += 1
                    if first_in_quadrant is None:
                        first_in_quadrant = sample(x, y)
                        if first is None:
                            first = {"quadrant": index + 1, **first_in_quadrant}
        total_colors.update(counts)
        quadrants.append({"quadrant": index + 1, "expected_rgb": expected,
                          "center": sample(left + half_width // 2, top + half_height // 2),
                          "interior": [sample(left + margin, top + margin),
                                       sample(left + half_width - margin - 1,
                                              top + half_height - margin - 1)],
                          "first_mismatch": first_in_quadrant, "mismatch_count": mismatches,
                          **distribution(counts, 3)})
    emit("frame_diagnostics", "FAIL" if first else "PASS", captured_size=SIZE, expected_size=SIZE,
         captured_bytes=len(data), samples_checked=4 * (half_width - 2 * margin) * (half_height - 2 * margin),
         total_pixels=width * height, channel_tolerance=tolerance, excluded_margin=margin,
         mismatch_count=sum(q["mismatch_count"] for q in quadrants), first_mismatch=first,
         center={"at": (half_width, half_height), "expected_rgb": colors[3],
                 "observed_rgb": tuple(pixels[(half_height * width + half_width) * 3:][:3])},
         quadrants=quadrants, **distribution(total_colors, 8))
    if first:
        x, y = first["at"]
        raise QualificationError(f"Captured frame differs in quadrant {first['quadrant']} at {x},{y}: "
                                 f"expected RGB {first['expected_rgb']}, observed RGB {first['observed_rgb']}")


def build_fixture():
    for action, name in (("client-header", "xdg-shell-client.h"), ("private-code", "xdg-shell.c")):
        run_command(["/usr/bin/wayland-scanner", action, SCANNER_XML, name])
    run_command(["/usr/bin/cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", "surface",
                 "surface.c", "xdg-shell.c", "-lwayland-client"], timeout=12)


def qualify_render_node(discovery_minor=None):
    packages = ("gbm", "egl >= 1.5", "glesv2", "libdrm")
    try:
        flags = run_command(["/usr/bin/pkg-config", "--print-errors", "--cflags", "--libs",
                             *packages], capture_output=True).stdout.decode()
        run_command(["/usr/bin/cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                     "-o", "render-node", "render-node.c", *shlex.split(flags)],
                    timeout=12, capture_output=True)
    except (QualificationError, OSError) as exc:
        emit("render_node_build", "BLOCKED", reason=str(exc))
        raise
    emit("render_node_build", "PASS")
    command = ["/lab/render-node"]
    if discovery_minor is not None:
        command += ["--gpu-discovery", str(RENDER.with_name(f"renderD{discovery_minor}"))]
    with owned_process(command, env=dict(os.environ, EGL_LOG_LEVEL="debug", LIBGL_DEBUG="verbose"),
                       cleanup_stage="render_node_process_cleanup") as child:
        try:
            code = child.wait(timeout=15)
        except subprocess.TimeoutExpired as exc:
            raise QualificationError("Render node fixture timed out after 15s") from exc
        require(code == 0, f"Render node fixture exit status {code}")
    validate_network()


def idle_sample(pid, *, live_only=False):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    if live_only and fields[0] in ("Z", "X"):
        raise ProcessLookupError
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"), (
        int(fields[21]) * os.sysconf("SC_PAGE_SIZE") // 1024)


def compositor_environment(patched=False, discovery_minor=None):
    environment = dict(os.environ, AQ_TRACE="1")
    if patched:
        environment.update(LD_LIBRARY_PATH=str(PRIVATE_AQUAMARINE.parent), LD_BIND_NOW="1",
                           AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE="1")
        if discovery_minor is not None:
            environment["AQ_EXPERIMENTAL_HEADLESS_RENDER_NODE_PATH"] = str(
                RENDER.with_name(f"renderD{discovery_minor}"))
    return environment


def verify_private_resolution(environment):
    listing = run_command(["/lib64/ld-linux-x86-64.so.2", "--list", "/usr/bin/Hyprland"],
                          env=environment, capture_output=True).stdout.decode()
    require(any(line.split()[:3] == ["libaquamarine.so.14", "=>", str(PRIVATE_AQUAMARINE)]
                for line in listing.splitlines()), "Hyprland did not resolve the private Aquamarine SONAME")
    emit("private_aquamarine_resolution", "PASS", library=str(PRIVATE_AQUAMARINE))


def surface_status():
    try:
        return json.loads(bounded_file(LAB / "surface-status.json", 512))
    except FileNotFoundError:
        return {}


def fixture_geometry(clients, monitor, size=SIZE):
    fixtures = [client for client in clients if client.get("class") == APP_ID]
    keys = ("at", "size", "mapped", "visible", "hidden", "monitor", "fullscreen", "fullscreenClient")
    state = {key: fixtures[0].get(key) for key in keys} if len(fixtures) == 1 else {}
    ready = (len(clients) == 1 and len(fixtures) == 1 and state["mapped"] is True
             and state["visible"] is True and state["hidden"] is False
             and state["at"] == [monitor["x"], monitor["y"]] and state["size"] == list(size)
             and state["monitor"] == monitor["id"] and state["fullscreen"] == 2
             and state["fullscreenClient"] == 2)
    return ready, {"client_count": len(clients), "fixture_count": len(fixtures), **state}


def capture_fixture(ctl, environment, monitor, challenge=False):
    def fullscreen_callback():
        state = surface_status()
        if state.get("configured_fullscreen") is True and 0 < state["commit_ns"] <= state["callback_ns"]:
            return state
        return None

    def report_geometry():
        clients = json.loads(run_command(ctl + ["-j", "clients"], env=environment,
                                         capture_output=True).stdout)
        ready, geometry = fixture_geometry(clients, monitor)
        emit("surface_geometry", "PASS" if ready else "FAIL", **geometry)
        return ready

    command = ["/lab/surface", "--challenge"] if challenge else ["/lab/surface"]
    with owned_process(command, env=environment, cleanup_stage="surface_exit") as surface:
        try:
            initial = wait_for(surface, fullscreen_callback, "Fullscreen Wayland frame callback")
        except QualificationError:
            emit("surface_commit", "FAIL", **surface_status())
            try:
                report_geometry()
            except (QualificationError, OSError, ValueError, KeyError):
                emit("surface_geometry", "UNAVAILABLE")
            raise
        emit("surface_commit", "PASS", **initial)
        emit("wayland_socket", "PASS", socket=SOCKET.name)
        require(report_geometry(), "Expected only the mapped fullscreen synthetic surface on OE-LAB")
        state = fullscreen_callback()
        require(surface.poll() is None and state, "Fullscreen fixture lost readiness")
        started = time.monotonic_ns()
        frame_path = LAB / "frame.ppm"
        try:
            run_command(["/usr/bin/grim", "-t", "ppm", "-s", "1", "-o", OUTPUT, str(frame_path)],
                        env=environment)
            finished = time.monotonic_ns()
            emit("frame_timing", "PASS", capture_start_ns=started, capture_end_ns=finished,
                 capture_ms=round((finished - started) / 1e6, 3),
                 commit_to_callback_ms=round((state["callback_ns"] - state["commit_ns"]) / 1e6, 3),
                 callback_to_capture_ms=round((started - state["callback_ns"]) / 1e6, 3))
            frame = bounded_file(frame_path, FRAME_LIMIT)
        except (QualificationError, OSError) as exc:
            emit("frame_capture", "FAIL", reason=sanitize_log_line(str(exc).encode()))
            raise
        emit("frame_capture", "PASS", sha256=hashlib.sha256(frame).hexdigest(), captured_bytes=len(frame),
             origin="hyprland-headless-screencopy", socket=SOCKET.name, output=OUTPUT,
             fixture="challenge" if challenge else "rgbw", format="PPM-P6-RGB888",
             size=SIZE, stride=SIZE[0] * 3, sequence=1)
        validate_network()
        return frame


def verify_renderer(pid, gpu, patched, discovery_minor):
    details = private_log(RUNTIME, "compositor.stdout.log")[0].decode(errors="replace")
    if patched:
        require("Headless render node: GBM allocator ready" in details,
                "Aquamarine did not confirm experimental allocator initialization")
    renderer = re.search(r"Renderer: ([^\r\n]+)", details)
    require(renderer, "Compositor did not report its GL renderer")
    software = re.search(r"llvmpipe|softpipe|swrast|software rasterizer",
                         renderer[1], re.IGNORECASE)
    if gpu:
        require(not software and re.search(r"\bIntel\b", renderer[1], re.IGNORECASE),
                "Renderer is not the expected Intel hardware renderer")
        node = RENDER if discovery_minor is None else RENDER.with_name(f"renderD{discovery_minor}")
        require(any(link.is_symlink() and os.readlink(link) == str(node)
                    for link in Path(f"/proc/{pid}/fd").iterdir()),
                "Compositor does not hold the authorized render node open")
    else:
        require(software, "Software renderer could not be confirmed")
    emit("renderer", "PASS", renderer=sanitize_log_line(renderer[1].encode())[:LOG_LINE_LIMIT])


def render_engine_sample(pid):
    """Read only the compositor's already-authorized DRM file descriptors."""
    clients = {}
    try:
        for fd in islice(Path(f"/proc/{pid}/fd").iterdir(), STREAM_PROFILES["GPU_CLIENT_LIMIT"]):
            if not re.fullmatch(r"/dev/dri/renderD[0-9]+", os.readlink(fd)):
                continue
            with (fd.parent.parent / "fdinfo" / fd.name).open("rb") as stream:
                info = stream.read(4096)
            client = re.search(rb"(?m)^drm-client-id:\s*([0-9]{1,20})$", info)
            engine = re.search(rb"(?m)^drm-engine-render:[ \t]*([0-9]{1,20}) ns$", info)
            if client and engine:
                clients[int(client[1])] = int(engine[1])
    except OSError:
        return
    if clients:
        now = time.monotonic_ns()
        for client, busy_ns in clients.items():
            print(f"BENCH_GPU={now},{client},{busy_ns}", flush=True)


def capture_stream(ctl, environment, monitor, compositor, stream_fd, profile=None):
    with ExitStack() as stack, socket.socket(socket.AF_UNIX) as wayland:
        fixture_end = tuple(stack.enter_context(sock) for sock in socket.socketpair())
        surface_command = ["/lab/surface", "--stream"] if profile is None else [
            "/lab/surface", "--benchmark", profile.resolution, profile.workload, str(profile.duration),
        ]
        with owned_process(surface_command, stdin=fixture_end[0], env=environment,
                           cleanup_stage="surface_exit") as surface:
            fixture_end[0].close()

            def mapped_fixture():
                state = surface_status()
                return (state.get("configured_fullscreen") is True
                        and 0 < state["commit_ns"] <= state["callback_ns"])

            wait_for(surface, mapped_fixture, "Streaming Wayland fixture callback")
            clients = json.loads(run_command(ctl + ["-j", "clients"], env=environment,
                                             capture_output=True).stdout)
            valid, geometry = fixture_geometry(clients, monitor, profile.size if profile else SIZE)
            require(valid, "Expected only the mapped fullscreen streaming fixture on OE-LAB")
            emit("surface_geometry", "PASS", **geometry)
            # Connect specifically to the freshly created compositor socket.
            wayland.settimeout(2)
            wayland.connect(str(SOCKET))
            wayland.settimeout(None)
            descriptors = (stream_fd, fixture_end[1].fileno(), wayland.fileno())
            compositor_start, _ = idle_sample(compositor.pid)
            capture_command = ["/lab/capture", *(str(fd) for fd in descriptors)]
            if profile:
                capture_command += [profile.resolution, str(profile.fps), str(profile.duration)]
            with owned_process(capture_command,
                               pass_fds=descriptors, env=environment,
                               cleanup_stage="capture_exit") as capture:
                fixture_end[1].close()
                wayland.close()
                peak_rss = peak_capture_cpu = 0
                next_gpu_sample = 0
                deadline = time.monotonic() + (profile.duration + 42 if profile else 40)
                roles = {"fixture": surface.pid, "compositor": compositor.pid}
                capture_stopped = False
                while capture.poll() is None and time.monotonic() < deadline:
                    try:
                        cpu, rss = idle_sample(capture.pid, live_only=True) if profile else idle_sample(capture.pid)
                    except (FileNotFoundError, ProcessLookupError):
                        capture_stopped = True
                        break
                    peak_rss, peak_capture_cpu = max(peak_rss, rss), max(peak_capture_cpu, cpu)
                    if profile:
                        for role, pid in (("capture", capture.pid), *roles.items()):
                            try:
                                seconds, rss_kib = (cpu, rss) if role == "capture" else idle_sample(pid, live_only=True)
                            except (FileNotFoundError, ProcessLookupError):
                                print(f"BENCH_USAGE_STOPPED={role},{time.monotonic_ns()}", flush=True)
                                del roles[role]
                                continue
                            print(f"BENCH_USAGE={role},{time.monotonic_ns()},{seconds},{rss_kib}", flush=True)
                            require(rss_kib <= profile.rss_budget_kib[role], f"{role} RSS budget exceeded")
                        if profile.gpu_fdinfo and time.monotonic() >= next_gpu_sample:
                            render_engine_sample(compositor.pid)
                            next_gpu_sample = time.monotonic() + STREAM_PROFILES["GPU_SAMPLE_INTERVAL"]
                    time.sleep(STREAM_PROFILES["USAGE_SAMPLE_INTERVAL"] if profile else 0.05)
                if profile and (capture_stopped or capture.poll() is not None):
                    print(f"BENCH_USAGE_STOPPED=capture,{time.monotonic_ns()}", flush=True)
                require(capture.wait(timeout=1) == 0, "Native streaming capture failed")
            require(surface.wait(timeout=2) == 0, "Streaming fixture did not complete")
            compositor_end, compositor_rss = idle_sample(compositor.pid)
            emit("stream_process_usage", "PASS", compositor_cpu_seconds=compositor_end - compositor_start,
                 compositor_rss_kib=compositor_rss, capture_cpu_seconds_sampled=peak_capture_cpu,
                 capture_peak_rss_kib_sampled=peak_rss)
            emit("persistent_capture", "PASS", protocol="ext_image_copy_capture_v1",
                 **({"mode": "benchmark"} if profile else {"frames": 3}))


def cap_compositor_logs():
    # Keep logs at the existing limit while fixture and capture memfds can
    # reach the admitted frame size under their inherited file limit.
    soft, _ = resource.getrlimit(resource.RLIMIT_FSIZE)
    cap = LOG_LIMIT if soft == resource.RLIM_INFINITY else min(soft, LOG_LIMIT)
    resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))


def qualify(metadata):
    config = LAB / CONFIG_NAME
    profile = BenchmarkProfile.parse(metadata["benchmark"]) if metadata.get("benchmark") else None
    streaming = metadata.get("stream_fd") is not None
    if profile:
        require(streaming and metadata["mode"] == "patched-frame", "Benchmark requires patched streaming")
    validate_config(config, profile)
    tools = ("Hyprland", "hyprctl", "cc", "wayland-scanner")
    size = profile.size if profile else SIZE
    if not streaming:
        tools += ("grim",)
    for name in tools:
        require(os.access(f"/usr/bin/{name}", os.X_OK), f"Missing lab dependency: {name}")
    require(Path(SCANNER_XML).is_file(), "Missing xdg-shell protocol XML")
    build_fixture()
    patched = metadata["mode"] == "patched-frame"
    discovery_minor = metadata.get("discovery_minor")
    environment = compositor_environment(patched, discovery_minor)
    if patched:
        verify_private_resolution(environment)
    if streaming:
        version = run_command(["/usr/bin/Hyprland", "--version"], env=environment,
                              capture_output=True).stdout.splitlines()
        require(version and version[0].startswith(b"Hyprland 0.56.2 "),
                "Streaming requires the source-verified Hyprland 0.56.2 protocol")
    run_command(["/usr/bin/Hyprland", "--verify-config", "--config", str(config)],
                capture_output=True, env=environment if patched else None)
    emit("configuration", "PASS")
    emit("backend_candidates", "SOURCE_EXPECTED", headless="mandatory",
         drm="disabled" if patched else "if_available",
         wayland="disabled" if patched else "fallback", render_node_visible=metadata["gpu"])
    with socket.socket(socket.AF_UNIX) as listener, (
        RUNTIME / "compositor.stdout.log"
    ).open("xb") as log:
        listener.bind(str(SOCKET))
        listener.listen(16)
        require(SOCKET.stat().st_uid == os.getuid() and stat.S_ISSOCK(SOCKET.stat().st_mode),
                "Wayland socket ownership or type is invalid")
        started = time.monotonic()
        with owned_process(["/usr/bin/Hyprland", "--config", str(config), "--socket", SOCKET.name,
                            "--wayland-fd", str(listener.fileno())], pass_fds=(listener.fileno(),),
                           env=environment, stdout=log, stderr=subprocess.STDOUT,
                           cleanup_stage="compositor_exit",
                           **({"preexec_fn": cap_compositor_logs} if profile else {})) as compositor:
            listener.close()
            control = wait_for(compositor, control_socket, "Compositor startup")
            if patched:
                mappings = Path(f"/proc/{compositor.pid}/maps").read_text().splitlines()
                require(any(line.endswith(f" {PRIVATE_AQUAMARINE}") for line in mappings),
                        "Compositor did not map the private Aquamarine library")
            instance = control.parent.name
            client_env = dict(os.environ, WAYLAND_DISPLAY=SOCKET.name,
                              HYPRLAND_INSTANCE_SIGNATURE=instance)
            ctl = ["/usr/bin/hyprctl", "-i", instance]
            monitors = json.loads(run_command(ctl + ["-j", "monitors"], env=client_env,
                                              capture_output=True).stdout)
            emit("startup", "PASS", seconds=round(time.monotonic() - started, 3))
            require(not monitors, "Unexpected output before virtual output creation")
            response = run_command(ctl + ["output", "create", "headless", OUTPUT],
                                   env=client_env, capture_output=True).stdout
            require(response.strip() == b"ok", "Compositor rejected headless output creation")
            monitors = json.loads(run_command(ctl + ["-j", "monitors"], env=client_env,
                                              capture_output=True).stdout)
            monitor = monitors[0] if len(monitors) == 1 else {}
            mode = [monitor.get(key) for key in ("name", "width", "height", "x", "y", "scale", "transform")]
            correct_mode = mode == [OUTPUT, *size, 0, 0, 1, 0]
            emit("virtual_output", "PASS" if correct_mode else "FAIL", output_count=len(monitors),
                 output=mode[0], size=mode[1:3], origin=mode[3:5], scale=mode[5], transform=mode[6],
                 color_preset=monitor.get("colorManagementPreset"), pixel_format=monitor.get("currentFormat"),
                 requested_refresh_hz=profile.refresh if profile else 60,
                 actual_refresh_hz=monitor.get("refreshRate"))
            require(correct_mode, "Expected exactly one untransformed lab output at the requested size and scale 1")
            cpu_start, _ = idle_sample(compositor.pid)
            time.sleep(1)
            cpu_end, rss = idle_sample(compositor.pid)
            emit("idle", "PASS", cpu_seconds=round(cpu_end - cpu_start, 3), rss_kib=rss, wall_seconds=1)
            frame_error = None
            stream_fd = metadata.get("stream_fd")
            if stream_fd is not None:
                verify_renderer(compositor.pid, metadata["gpu"], patched, discovery_minor)
                if profile:
                    response = run_command(
                        ctl + ["eval", "hl.config({ debug = { disable_logs = true, enable_stdout_logs = false } })"],
                        env=client_env, capture_output=True).stdout
                    require(response.strip() == b"ok", "Could not disable steady-state trace logging")
                capture_stream(ctl, client_env, monitor, compositor, stream_fd, profile)
            else:
                challenge = metadata.get("challenge", False)
                frame = capture_fixture(ctl, client_env, monitor, challenge)
                header = PPM_HEADER.match(frame[:64])
                # Only a complete capture of the verified synthetic output is eligible for retention.
                if complete_ppm(frame, header):
                    (LAB / "frame.ppm").rename(LAB / CAPTURE)
                try:
                    validate_frame(frame, CHALLENGE_COLORS if challenge else COLORS)
                except QualificationError as exc:
                    frame_error = exc
                emit("frame_render", "FAIL" if frame_error else "PASS", quadrants=4)
                verify_renderer(compositor.pid, metadata["gpu"], patched, discovery_minor)
            validate_network()
            emit("network", "PASS", internet_sockets=0)
        require(compositor.returncode == 0, f"Compositor shutdown status {compositor.returncode}")
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(1)
            require(probe.connect_ex(str(SOCKET)) in (errno.ENOENT, errno.ECONNREFUSED),
                    "Wayland socket still accepts connections after compositor exit")
        emit("compositor_cleanup", "PASS", exit_code=compositor.returncode)
        if frame_error:
            raise frame_error


def apply_limits(profile=None, *, minimum_file_bytes=0):
    cpu_budget = profile.duration + 20 if profile else 20
    file_budget = profile.capture_file_bytes if profile else LOG_LIMIT
    required_file_bytes = profile.frame_bytes if profile else minimum_file_bytes
    for kind, limit in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, cpu_budget),
                        (resource.RLIMIT_FSIZE, file_budget), (resource.RLIMIT_NOFILE, 256),
                        (resource.RLIMIT_AS, CAPTURE_AS_BYTES)):
        _, hard = resource.getrlimit(kind)
        limit = min(limit, hard) if hard != resource.RLIM_INFINITY else limit
        if kind == resource.RLIMIT_FSIZE:
            require(limit >= required_file_bytes, "Inherited file limit cannot fit this SHM profile")
        resource.setrlimit(kind, (limit, limit))


def worker():
    metadata = json.loads((LAB / "metadata.json").read_text())
    try:
        validate_boundary(metadata)
    except (QualificationError, OSError) as exc:
        emit("isolation", "BLOCKED", reason=str(exc))
        return 2
    stream_fd = metadata.get("stream_fd")
    if metadata["mode"] == "preflight":
        return 0
    try:
        if stream_fd is not None:
            with socket.socket(fileno=os.dup(stream_fd)) as channel:
                require(channel.family == socket.AF_UNIX and channel.type == socket.SOCK_STREAM
                        and not channel.getsockname() and not channel.getpeername(),
                        "Expected the inherited local capture socketpair")
            os.set_inheritable(stream_fd, False)
        if metadata["mode"] in RENDER_MODES:
            if metadata.get("discovery_minor") is None:
                qualify_render_node()
            else:
                qualify_render_node(metadata["discovery_minor"])
        if metadata["mode"] != "render-node":
            qualify(metadata)
    except (QualificationError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        emit("qualification", "FAIL", reason=str(exc))
        return 1
    emit("qualification", "PASS", mode=metadata["mode"])
    return 0


@contextmanager
def network_filter():
    """Export a native seccomp filter for Bubblewrap to load after namespace setup."""
    class Argument(ctypes.Structure):
        _fields_ = [("index", ctypes.c_uint), ("operation", ctypes.c_int),
                    ("value", ctypes.c_uint64), ("unused", ctypes.c_uint64)]

    lib = ctypes.CDLL("/usr/lib/libseccomp.so.2")
    lib.seccomp_init.argtypes = (ctypes.c_uint32,)
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_release.argtypes = (ctypes.c_void_p,)
    lib.seccomp_syscall_resolve_name.argtypes = (ctypes.c_char_p,)
    lib.seccomp_rule_add_array.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                           ctypes.c_uint, ctypes.POINTER(Argument))
    lib.seccomp_export_bpf.argtypes = (ctypes.c_void_p, ctypes.c_int)
    allow, deny, equal = 0x7fff0000, 0x00050000 | errno.EPERM, 4
    context = lib.seccomp_init(allow)
    require(context, "Could not initialize the network syscall filter")
    try:
        syscall = lib.seccomp_syscall_resolve_name(b"socket")
        require(syscall >= 0, "Cannot resolve the native socket syscall")
        for family in (socket.AF_INET, socket.AF_INET6, socket.AF_PACKET):
            argument = Argument(0, equal, family, 0)
            require(lib.seccomp_rule_add_array(context, deny, syscall, 1, ctypes.byref(argument)) == 0,
                    "Could not add a network socket filter rule")
        syscall = lib.seccomp_syscall_resolve_name(b"io_uring_setup")
        require(syscall >= 0 and lib.seccomp_rule_add_array(context, deny, syscall, 0, None) == 0,
                "Could not filter io_uring_setup")
        with os.fdopen(os.memfd_create("oe-lab-seccomp", os.MFD_CLOEXEC), "rb") as rules:
            require(lib.seccomp_export_bpf(context, rules.fileno()) == 0, "Could not export seccomp rules")
            rules.seek(0)
            yield rules.fileno()
    finally:
        lib.seccomp_release(context)


def stage_render_node_source(scratch):
    source = Path(__file__).with_name("render-node-qualification.c")
    (scratch / "render-node.c").write_bytes(source.read_bytes())


def stage_private_library(scratch, source, expected_sha256=None):
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as library:
        info = os.fstat(library.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o022 and 0 < info.st_size <= 32 * 1024**2,
                "Private Aquamarine must be a user-owned, non-writable-by-others regular file")
        data = library.read(info.st_size + 1)
        require(len(data) == info.st_size and data.startswith(b"\x7fELF"),
                "Private Aquamarine file is invalid or changed during staging")
        if expected_sha256 is not None:
            require(hashlib.sha256(data).hexdigest() == expected_sha256,
                    "Private Aquamarine checksum mismatch")
    destination = scratch / PRIVATE_AQUAMARINE.relative_to(LAB)
    destination.parent.mkdir(mode=0o700)
    destination.write_bytes(data)
    destination.chmod(0o400)


def supervise(scratch, mode, private_library=None, gpu_discovery=False, challenge=False,
              private_library_sha256=None, stream_fd=None, capture_client=None, benchmark=None):
    gpu = mode == "gpu" or mode in RENDER_MODES
    discovery_minor = None
    if gpu_discovery:
        require(mode in RENDER_MODES, "GPU discovery requires a render fixture mode")
        try:
            discovery_minor = resolve_gpu_discovery(Path("/"))
        except (QualificationError, OSError) as exc:
            emit("gpu_discovery_host", "BLOCKED", reason=str(exc))
            raise
        emit("gpu_discovery_host", "PASS", render_node=f"/dev/dri/renderD{discovery_minor}",
             pci_slot=GPU_SLOT)
    for name in ("home", "config", "data", "cache", "state", "runtime"):
        (scratch / name).mkdir(mode=0o700)
        private_directory(scratch / name, os.getuid())
    profile = BenchmarkProfile.parse(benchmark) if benchmark is not None else None
    if profile:
        require(stream_fd is not None and mode == "patched-frame", "Benchmark requires patched streaming")
    (scratch / "metadata.json").write_text(json.dumps({
        "mode": mode, "gpu": gpu, "uid": os.getuid(), "namespaces": namespaces(),
        "discovery_minor": discovery_minor, "challenge": challenge, "stream_fd": stream_fd,
        "benchmark": benchmark}))
    (scratch / CONFIG_NAME).write_text(lab_config(profile))
    (scratch / "worker.py").write_bytes(Path(__file__).read_bytes())
    (scratch / "oe_lab_profiles.py").write_bytes(Path(__file__).with_name("oe_lab_profiles.py").read_bytes())
    if mode in RENDER_MODES:
        stage_render_node_source(scratch)
    if mode != "render-node":
        (scratch / "surface.c").write_bytes(Path(__file__).with_name("headless-surface.c").read_bytes())
        (scratch / "oe-lab-frame.h").write_bytes(Path(__file__).with_name("oe-lab-frame.h").read_bytes())
    if stream_fd is not None:
        (scratch / "capture").write_bytes(capture_client.read_bytes())
        (scratch / "capture").chmod(0o500)
    if mode == "patched-frame":
        stage_private_library(scratch, private_library, private_library_sha256)
    code = None
    try:
        with network_filter() as filter_fd:
            command = sandbox(scratch, gpu, discovery_minor) + ["--seccomp", str(filter_fd), "--",
                                               "/usr/bin/python", "-I", "/lab/worker.py", "--worker"]
            result = subprocess.run(command, stdin=subprocess.DEVNULL, env={"PATH": "/usr/bin"},
                                    timeout=profile.duration + 90 if profile else {"preflight": 10, "patched-frame": 90}.get(mode, 55),
                                    check=False,
                                    pass_fds=((filter_fd,) if stream_fd is None else (filter_fd, stream_fd)))
            code = result.returncode
    except subprocess.TimeoutExpired as exc:
        emit("deadline", "FAIL", seconds=exc.timeout)
    if not (scratch / "isolation-verified").is_file():
        emit("sandbox_exit", "BLOCKED", code=code,
             reason="Worker did not establish the required isolation boundary")
        return 2
    if mode not in ("preflight", "render-node"):
        collect_logs(scratch / "runtime")
    if code != 0:
        emit("sandbox_exit", "FAIL", code=code)
        return 1
    return 0


@contextmanager
def capture_destination(path):
    path = Path.cwd() / path
    require(path.anchor == "/" and ".." not in path.parts and path.suffix == ".ppm",
            "Choose a new .ppm file in a private directory without parent traversal")
    with ExitStack() as stack:
        parent = None
        for component in path.parent.parts:
            parent = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            stack.callback(os.close, parent)
        info = os.fstat(parent)
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
                "Capture destination directory must be operator-owned with mode 0700")
        try:
            os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise QualificationError("Capture destination already exists")
        yield parent, path.name


def retain_capture(scratch, destination):
    try:
        data = bounded_file(scratch / CAPTURE, FRAME_LIMIT)
    except FileNotFoundError:
        emit("synthetic_capture_retention", "UNAVAILABLE")
        return
    decode_frame(data, PPM_HEADER.match(data[:64]))
    parent, name = destination
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BaseException:
        os.unlink(name, dir_fd=parent)
        raise
    emit("synthetic_capture_retention", "PASS", captured_bytes=len(data))


def main():
    if sys.argv[1:] == ["--worker"] and Path(__file__) == LAB / "worker.py":
        return worker()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-lab", action="store_true", required=True)
    parser.add_argument("mode", choices=("preflight", "software", "gpu", *RENDER_MODES))
    parser.add_argument("--private-aquamarine", type=Path)
    parser.add_argument("--private-aquamarine-sha256")
    parser.add_argument("--capture-stream-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--capture-client", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--benchmark", help=argparse.SUPPRESS)
    parser.add_argument("--challenge", action="store_true",
                        help="Use the distinct RDP challenge pattern in patched-frame mode")
    parser.add_argument("--gpu-discovery", action="store_true",
                        help="Expose the read-only discovery view for the authorized Intel render node")
    parser.add_argument("--retain-synthetic-capture", type=Path, metavar="FILE.ppm",
                        help="Keep one OE-LAB PPM at a new path in an operator-owned mode-0700 directory")
    args = parser.parse_args()
    if (args.mode == "patched-frame") != (args.private_aquamarine is not None):
        parser.error("--private-aquamarine is required for patched-frame only")
    if args.private_aquamarine_sha256 is not None and (
            args.mode != "patched-frame" or not re.fullmatch("[0-9a-f]{64}", args.private_aquamarine_sha256)):
        parser.error("Expected a lowercase SHA256 for the patched-frame private library")
    if (args.capture_stream_fd is not None or args.capture_client is not None) and (
            args.capture_stream_fd is None or args.capture_stream_fd < 3 or args.capture_client is None
            or args.mode != "patched-frame" or not args.gpu_discovery
            or not args.private_aquamarine_sha256 or args.challenge or args.retain_synthetic_capture):
        parser.error("Streaming requires a private descriptor, capture client and checked GPU overlay")
    if args.challenge and (args.mode != "patched-frame" or not args.gpu_discovery
                           or not args.retain_synthetic_capture or not args.private_aquamarine_sha256):
        parser.error("--challenge requires patched-frame with GPU discovery, library SHA256 and capture retention")
    if args.gpu_discovery and args.mode not in RENDER_MODES:
        parser.error("--gpu-discovery requires render-node or patched-frame")
    if args.retain_synthetic_capture and args.mode in ("preflight", "render-node"):
        parser.error("--retain-synthetic-capture requires a frame mode")
    profile = None
    if args.benchmark is not None:
        if args.capture_stream_fd is None:
            parser.error("Benchmark requires streaming")
        try:
            profile = BenchmarkProfile.parse(args.benchmark)
        except ValueError as exc:
            parser.error(str(exc))
    os.umask(0o077)
    outcome = 2
    try:
        require(os.getuid() != 0, "Run as an unprivileged lab user")
        apply_limits(**({"profile": profile} if profile else {}))
        if not args.gpu_discovery and (args.mode == "gpu" or args.mode in RENDER_MODES):
            validate_render_device(RENDER, 128)
        scratch = None
        try:
            with ExitStack() as stack:
                destination = (stack.enter_context(capture_destination(args.retain_synthetic_capture))
                               if args.retain_synthetic_capture else None)
                name = stack.enter_context(tempfile.TemporaryDirectory(prefix="oe-headless-", dir="/tmp"))
                scratch = Path(name)
                private_directory(scratch, os.getuid())
                outcome = supervise(scratch, args.mode, args.private_aquamarine, args.gpu_discovery,
                                    args.challenge, args.private_aquamarine_sha256,
                                    args.capture_stream_fd, args.capture_client,
                                     **({"benchmark": args.benchmark} if profile else {}))
                if destination is not None and (outcome == 0 or (outcome == 1 and not args.challenge)):
                    retain_capture(scratch, destination)
        finally:
            if scratch is not None:
                removed = not scratch.exists()
                emit("scratch_cleanup", "PASS" if removed else "FAIL")
                require(removed, "Lab scratch directory survived cleanup")
    except (QualificationError, OSError) as exc:
        emit("laboratory", "BLOCKED", reason=str(exc))
        return 2
    return outcome


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    raise SystemExit(main())
