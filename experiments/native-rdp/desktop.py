#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""One supervised desktop over binary stdio and two private namespaces."""

import argparse
from contextlib import ExitStack, contextmanager, suppress
import errno
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time

SOURCE = Path(__file__).resolve().parent
LAB = Path("/lab")
DEFAULT_RESOLUTION = "1280x720"
DESKTOP_RESOLUTIONS = {"1024x768": (1024, 768), DEFAULT_RESOLUTION: (1280, 720)}
ENDPOINT = ("127.0.0.1", 13389)
APP_ID = "oe-lab-desktop"
SECRET_FILES = ("token", "server.pem", "server.key.pem")
BINARIES = ("server", "capture", "input")
PROFILES = ("terminal", "workspace")
LAYOUTS = ("us", "it", "pl")
WORKSPACE_FILES = ("workspace.qml", "workspace-app.sh")
FOOT_CONFIG_NAME = "foot.ini"
FOOT_STRIDE_ALIGNMENT = 256
FOOT_CONFIG = f"""[main]
font=Noto Sans Mono

[tweak]
max-shm-pool-size-mb=0
surface-bit-depth=8-bit
min-stride-alignment={FOOT_STRIDE_ALIGNMENT}
"""
WORKSPACE_CONFIG = """
hl.config({
    general = { layout = "dwindle", border_size = 2, gaps_in = 4, gaps_out = 8 },
    misc = { disable_hyprland_logo = false, force_default_wallpaper = 0 },
})
hl.bind("CTRL + ALT + Return", hl.dsp.exec_cmd("/usr/bin/bash /lab/workspace-app.sh terminal"))
hl.bind("CTRL + ALT + F2", hl.dsp.exec_cmd("/usr/bin/bash /lab/workspace-app.sh editor"))
hl.bind("CTRL + ALT + F4", hl.dsp.window.close())
for _, direction in ipairs({ "left", "right", "up", "down" }) do
    hl.bind("CTRL + ALT + " .. direction, hl.dsp.focus({ direction = direction }))
end
"""
STARTUP_SECONDS = 35
SERVER_SETUP_SECONDS = 5
CONNECTION_SECONDS = 150
PREPARED_SECONDS = 900
BUFFER_BYTES = 64 * 1024
APP_DIAGNOSTIC_BYTES = 16 * 1024


def status(key, value):
    print(f"{key}={value}", file=sys.stderr, flush=True)


def timed_status(key, value, start):
    status(key, f"{value},{int((time.monotonic() - start) * 1000)}")


def desktop_shm_file_bytes(size):
    # Foot's 8-bit grid uses one 32-bit pixel buffer per pool with scrolling
    # pools disabled. Its stride and backing file are aligned separately.
    width, height = size
    stride_blocks = (width * 4 + FOOT_STRIDE_ALIGNMENT - 1) // FOOT_STRIDE_ALIGNMENT
    buffer_bytes = stride_blocks * FOOT_STRIDE_ALIGNMENT * height
    page_size = os.sysconf("SC_PAGE_SIZE")
    pages = (buffer_bytes + page_size - 1) // page_size
    return pages * page_size


@contextmanager
def app_diagnostic(name):
    """Drain stderr continuously and report only a capped byte count."""
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb", buffering=0) as pipe, os.fdopen(write_fd, "wb", buffering=0) as stderr:
        stopped = Event()
        observed = 0

        def drain():
            nonlocal observed
            while True:
                stopping = stopped.is_set()
                if select.select([read_fd], [], [], 0 if stopping else 0.1)[0]:
                    block = pipe.read(BUFFER_BYTES)
                    if not block:
                        break
                    observed = min(APP_DIAGNOSTIC_BYTES, observed + len(block))
                if stopping:
                    break

        reader = Thread(target=drain)
        reader.start()
        try:
            yield stderr
        finally:
            stderr.close()
            stopped.set()
            reader.join()
            state = "LIMIT_REACHED" if observed == APP_DIAGNOSTIC_BYTES else "DISCARDED"
            status("DESKTOP_APP_DIAGNOSTIC", f"{name},{observed},{state}")


def owned_application(stack, headless, name, command, environment):
    stderr = stack.enter_context(app_diagnostic(name))
    child = stack.enter_context(headless["owned_process"](
        command, env=environment, stdout=subprocess.DEVNULL, stderr=stderr,
        cleanup_stage=f"desktop_{name}_exit"))
    stderr.close()
    return child


def owned_directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Expected an owned mode-0700 lab directory")
    return path.resolve(strict=True)


def owned_file(path, executable=False):
    info = path.lstat()
    modes = (0o500,) if executable else (0o400, 0o600)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) not in modes:
        raise ValueError("Unexpected laboratory artifact")
    return path


def remove_secrets(path):
    failure = None
    for name in SECRET_FILES:
        try:
            (path / name).unlink(missing_ok=True)
        except OSError as error:
            if failure is None:
                failure = error
    if failure is not None:
        raise failure


def stage_build(directory, server, capture, inputs):
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=directory) as staging:
        stage = Path(staging)
        if set(directory.iterdir()) != {stage}:
            raise ValueError("Expected an empty desktop build directory")
        for name, source in zip(BINARIES, (server, capture, inputs), strict=True):
            artifact = stage / name
            shutil.copyfile(source, artifact)
            artifact.chmod(0o500)
            owned_file(artifact, executable=True)
        published = []
        try:
            for name in BINARIES:
                target = directory / name
                os.link(stage / name, target)
                published.append(target)
        except BaseException:
            for target in published:
                target.unlink(missing_ok=True)
            raise


def prepare(directory):
    preparing = directory / "preparing"
    preparing.mkdir(mode=0o700)
    try:
        if {item.name for item in directory.iterdir()} != {*BINARIES, preparing.name}:
            raise ValueError("Expected a fresh desktop build directory")
        for name in BINARIES:
            owned_file(directory / name, executable=True)
        qualify = runpy.run_path(str(SOURCE / "qualify.py"))
        try:
            qualify["certificate"](str(directory / "server"))
            with (directory / "token").open("x", encoding="ascii") as token:
                token.write(secrets.token_hex(24))
            for name in SECRET_FILES:
                owned_file(directory / name)
            (directory / "prepared").mkdir(mode=0o700)
        except BaseException:
            remove_secrets(directory)
            raise
    finally:
        preparing.rmdir()
    status("DESKTOP_SESSION", "PREPARED")


def graphics_context():
    path = LAB / "headless-qualification.py" if SOURCE == LAB else SOURCE.parents[1] / "tools/headless-qualification.py"
    return runpy.run_path(str(path))


def connect_wayland(path):
    channel = socket.socket(socket.AF_UNIX)
    try:
        channel.settimeout(2)
        channel.connect(str(path))
        channel.settimeout(None)
        return channel
    except BaseException:
        channel.close()
        raise


def verify_wayland_socket(path):
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("Unexpected desktop Wayland socket ownership or mode")


def wait_for_graphics_exit(compositor, required_app, children, deadline, *, app_name="terminal"):
    start = time.monotonic()
    drain_deadline = None
    while (now := time.monotonic()) < deadline:
        for name, process in (("compositor", compositor), (app_name, required_app)):
            if process.poll() is not None:
                timed_status("DESKTOP_GRAPHICS_LIFECYCLE", f"{name},UNEXPECTED_EXIT", start)
                raise RuntimeError("Desktop application or compositor exited")
        results = [child.poll() for child in children]
        for name, code in zip(("capture", "input"), results, strict=True):
            if code not in (0, None):
                timed_status("DESKTOP_GRAPHICS_LIFECYCLE", f"{name},UNEXPECTED_EXIT", start)
                raise RuntimeError("Desktop capture or input failed")
        if results == [0, 0]:
            return
        if 0 in results:
            if drain_deadline is None:
                drain_deadline = now + 3
            elif now >= drain_deadline:
                timed_status("DESKTOP_GRAPHICS_LIFECYCLE", "ENDPOINT_DRAIN_TIMEOUT", start)
                raise RuntimeError("One desktop endpoint stopped while the other was active")
        time.sleep(0.05)
    timed_status("DESKTOP_GRAPHICS_LIFECYCLE", "TIMEOUT", start)
    raise TimeoutError("Desktop graphics deadline expired")


def desktop_config(base, profile, layout, resolution=DEFAULT_RESOLUTION):
    if resolution not in DESKTOP_RESOLUTIONS:
        raise ValueError("Unexpected desktop resolution")
    config = base.replace("320x240@60", f"{resolution}@60").replace("invisible = true", "invisible = false")
    config += f'\nhl.config({{ input = {{ kb_layout = "{layout}" }} }})\n'
    if profile == "workspace":
        config += WORKSPACE_CONFIG
    return config


def workspace_bar_mapped(layers, width=DESKTOP_RESOLUTIONS[DEFAULT_RESOLUTION][0]):
    return any(layer.get("namespace") == "oe-lab-workspace" and layer.get("w") == width
               and layer.get("h") == 32
               for group in layers.get("OE-LAB", {}).get("levels", {}).values() for layer in group)


def verify_wayland_shutdown(socket_path):
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1)
        if probe.connect_ex(str(socket_path)) not in (errno.ENOENT, errno.ECONNREFUSED):
            raise RuntimeError("Could not verify desktop Wayland socket shutdown")


def graphics_worker():
    headless = graphics_context()
    metadata = json.loads((LAB / "metadata.json").read_text())
    headless["validate_boundary"](metadata)
    status("DESKTOP_GRAPHICS", "BOUNDARY_VERIFIED")
    profile, layout, resolution = metadata["profile"], metadata["layout"], metadata["resolution"]
    if profile not in PROFILES or layout not in LAYOUTS or resolution not in DESKTOP_RESOLUTIONS:
        raise ValueError("Unexpected desktop profile, layout or resolution")
    size = DESKTOP_RESOLUTIONS[resolution]
    minor = metadata["discovery_minor"]
    headless["qualify_render_node"](minor)
    # Capture's tightly packed frame is no larger than the aligned Foot pool.
    required_bytes = desktop_shm_file_bytes(size)
    status("DESKTOP_SHM_REQUIRED_BYTES", required_bytes)
    headless["apply_limits"](minimum_file_bytes=required_bytes)
    config = LAB / headless["CONFIG_NAME"]
    environment = headless["compositor_environment"](True, minor)
    environment["FONTCONFIG_FILE"] = "/lab/fonts.conf"
    status("DESKTOP_STAGE", "COMPOSITOR_STARTUP")
    headless["verify_private_resolution"](environment)
    run = headless["run_command"]
    version = run(["/usr/bin/Hyprland", "--version"], env=environment, capture_output=True).stdout
    if not version.startswith(b"Hyprland 0.56.2 "):
        raise RuntimeError("Unexpected compositor version")
    run(["/usr/bin/Hyprland", "--verify-config", "--config", str(config)],
        env=environment, capture_output=True)
    socket_path = headless["SOCKET"]
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket(socket.AF_UNIX))
        listener.bind(str(socket_path))
        verify_wayland_socket(socket_path)
        listener.listen(16)
        log = stack.enter_context((headless["RUNTIME"] / "compositor.stdout.log").open("xb"))
        compositor = stack.enter_context(headless["owned_process"](
            ["/usr/bin/Hyprland", "--config", str(config), "--socket", socket_path.name,
             "--wayland-fd", str(listener.fileno())],
            pass_fds=(listener.fileno(),), env=environment, stdout=log, stderr=subprocess.STDOUT,
            cleanup_stage="desktop_compositor_exit"))
        listener.close()
        control = headless["wait_for"](compositor, headless["control_socket"], "Desktop compositor",
                                       application="compositor")
        instance = control.parent.name
        ctl = ["/usr/bin/hyprctl", "-i", instance]
        client_env = dict(os.environ, WAYLAND_DISPLAY=socket_path.name,
                          HYPRLAND_INSTANCE_SIGNATURE=instance, FONTCONFIG_FILE="/lab/fonts.conf")
        def hyprctl(*args):
            return run(ctl + list(args), env=client_env, capture_output=True).stdout
        if json.loads(hyprctl("-j", "monitors")) or hyprctl("output", "create", "headless", "OE-LAB").strip() != b"ok":
            raise RuntimeError("Could not create the isolated output")
        monitors = json.loads(hyprctl("-j", "monitors"))
        keys = ("name", "width", "height", "x", "y", "scale", "transform")
        if len(monitors) != 1 or tuple(monitors[0].get(key) for key in keys) != ("OE-LAB", *size, 0, 0, 1, 0):
            raise RuntimeError("Unexpected desktop output geometry")
        headless["verify_renderer"](compositor.pid, True, True, minor)
        status("DESKTOP_STAGE", "COMPOSITOR_READY")
        status("DESKTOP_STAGE", "TERMINAL_CONFIG")
        foot_config = str(LAB / FOOT_CONFIG_NAME)
        run(["/usr/bin/foot", "--check-config", "-c", foot_config], env=client_env, capture_output=True)
        fullscreen = profile == "terminal"
        required_app = None
        if not fullscreen:
            status("DESKTOP_STAGE", "WORKSPACE_BAR")
            required_app = owned_application(stack, headless, "workspace_bar",
                ["/usr/bin/quickshell", "--no-duplicate", "--no-color", "--path", "/lab/workspace.qml"],
                dict(client_env, QT_QPA_PLATFORM="wayland"))
            headless["wait_for"](required_app, lambda: workspace_bar_mapped(json.loads(hyprctl("-j", "layers")), size[0]),
                                 "Desktop workspace bar", application="workspace_bar")
        terminal_command = (
            ["/usr/bin/foot", "-c", foot_config, "-t", "xterm-256color", "-T",
             "Omarchy Enterprise | Independent Lab", "-a", APP_ID, "-F", "-D", "/lab/home",
             "/usr/bin/bash", "--noprofile", "--rcfile", "/lab/terminal.rc", "-i"]
            if fullscreen else ["/usr/bin/bash", "/lab/workspace-app.sh", "terminal"]
        )
        status("DESKTOP_STAGE", "TERMINAL_MAP")
        terminal = owned_application(stack, headless, "terminal", terminal_command, client_env)

        def terminal_mapped():
            clients = json.loads(hyprctl("-j", "clients"))
            for client in clients:
                if client.get("class") != APP_ID or client.get("mapped") is not True:
                    continue
                width, height = client.get("size", (0, 0))
                if ((fullscreen and (width, height) == size)
                        or (not fullscreen and 0 < width < size[0] and 0 < height < size[1])):
                    return True
            return False

        headless["wait_for"](terminal, terminal_mapped, "Desktop terminal", application="terminal")
        status("DESKTOP_STAGE", "TERMINAL_MAPPED")
        if hyprctl("eval", "hl.config({ debug = { disable_logs = true, enable_stdout_logs = false } })").strip() != b"ok":
            raise RuntimeError("Could not bound compositor logs")
        status("DESKTOP_STAGE", "GRAPHICS_ENDPOINTS")
        children = []
        for name, fd, args in (
            ("capture", metadata["frame_fd"], ("--desktop",)),
            ("input", metadata["input_fd"], ()),
        ):
            status("DESKTOP_STAGE", f"{name.upper()}_STARTUP")
            with connect_wayland(socket_path) as wayland:
                descriptors = (fd, wayland.fileno())
                children.append(stack.enter_context(headless["owned_process"](
                    [f"/lab/{name}", str(fd), *args, str(wayland.fileno()),
                     *([layout] if name == "input" else []), resolution],
                    pass_fds=descriptors, env=client_env, cleanup_stage=f"desktop_{name}_exit")))
            os.close(fd)
        wait_for_graphics_exit(compositor, required_app or terminal, children,
                               time.monotonic() + CONNECTION_SECONDS + SERVER_SETUP_SECONDS + 4,
                               app_name="terminal" if fullscreen else "workspace_bar")
        headless["validate_network"]()
    if compositor.returncode != 0:
        raise RuntimeError("Desktop compositor did not stop cleanly")
    verify_wayland_shutdown(socket_path)
    status("DESKTOP_GRAPHICS", "STOPPED")


def stage_graphics(stack, directory, library, digest, frame_fd, input_fd, profile, layout, resolution):
    headless = graphics_context()
    if profile == "workspace":
        for program in ("quickshell", "nano"):
            if not os.access(f"/usr/bin/{program}", os.X_OK):
                status("DESKTOP_MISSING_COMPONENT", program)
                raise RuntimeError("Workspace component unavailable")
    minor = headless["resolve_gpu_discovery"](Path("/"))
    scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="oe-desktop-", dir="/tmp")))
    for name in ("home", "config", "data", "cache", "state", "runtime"):
        (scratch / name).mkdir(mode=0o700)
    tools = SOURCE.parents[1] / "tools"
    for name in ("headless-qualification.py", "oe_lab_profiles.py"):
        (scratch / name).write_bytes((tools / name).read_bytes())
    headless["stage_render_node_source"](scratch)
    for name in ("desktop.py", *(WORKSPACE_FILES if profile == "workspace" else ())):
        (scratch / name).write_bytes((SOURCE / name).read_bytes())
    for name in ("capture", "input"):
        (scratch / name).write_bytes(owned_file(directory / name, executable=True).read_bytes())
        (scratch / name).chmod(0o500)
    (scratch / "metadata.json").write_text(json.dumps({
        "mode": "patched-frame", "gpu": True, "uid": os.getuid(), "namespaces": headless["namespaces"](),
        "discovery_minor": minor, "frame_fd": frame_fd, "input_fd": input_fd,
        "profile": profile, "layout": layout, "resolution": resolution,
    }), encoding="utf-8")
    config = desktop_config(headless["CONFIG"], profile, layout, resolution)
    (scratch / headless["CONFIG_NAME"]).write_text(config, encoding="utf-8")
    (scratch / FOOT_CONFIG_NAME).write_text(FOOT_CONFIG, encoding="utf-8")
    (scratch / "fonts.conf").write_text(
        '<?xml version="1.0"?><fontconfig><dir>/usr/share/fonts/noto</dir>'
        '<cachedir>/lab/cache/fontconfig</cachedir></fontconfig>', encoding="utf-8")
    (scratch / "terminal.rc").write_text(
        "export PS1='oe-lab$ '\nprintf '%s\\n' 'Omarchy Enterprise independent desktop' "
        "'Private Hyprland lab | keyboard and mouse acceptance'\n", encoding="utf-8")
    headless["stage_private_library"](scratch, library, digest)
    with headless["network_filter"]() as rules:
        command = headless["sandbox"](scratch, True, minor) + [
            "--seccomp", str(rules), "--", "/usr/bin/python3", "-I", "/lab/desktop.py", "--graphics-worker",
        ]
        return stack.enter_context(headless["owned_process"](
            command, pass_fds=(rules, frame_fd, input_fd), env={"PATH": "/usr/bin"},
            stdout=sys.stderr, stderr=sys.stderr, cleanup_stage="desktop_graphics_exit", cleanup_stream=sys.stderr))


def wait_ready(process, channels, deadline, check=None, on_ready=None, *, stage="worker"):
    start = time.monotonic()
    pending = set(channels)
    while pending:
        if check is not None:
            check()
        if process.poll() is not None:
            timed_status("DESKTOP_READINESS", f"{stage},UNEXPECTED_WORKER_EXIT", start)
            raise RuntimeError("Desktop worker stopped before readiness")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_status("DESKTOP_READINESS", f"{stage},TIMEOUT", start)
            raise TimeoutError("Desktop worker did not become ready")
        for channel in select.select(list(pending), [], [], min(0.1, remaining))[0]:
            marker = channel.recv(1)
            if not marker:
                timed_status("DESKTOP_READINESS", f"{stage},CHANNEL_CLOSED", start)
                raise RuntimeError("Desktop readiness channel closed before its marker")
            if marker != b"P":
                timed_status("DESKTOP_READINESS", f"{stage},INVALID_MARKER", start)
                raise RuntimeError("Invalid desktop readiness marker")
            pending.remove(channel)
            if on_ready is not None:
                on_ready(channel)
    if process.poll() is not None:
        timed_status("DESKTOP_READINESS", f"{stage},UNEXPECTED_WORKER_EXIT", start)
        raise RuntimeError("Desktop worker stopped during readiness")
    timed_status("DESKTOP_READINESS", f"{stage},READY", start)


def relay(channel, read_fd, write_fd, deadline, check=None, *, name="private"):
    """Bound each direction to one buffer and drain server output before return."""
    start = time.monotonic()
    for fd in (read_fd, write_fd):
        os.set_blocking(fd, False)
    channel.setblocking(False)
    incoming = outgoing = b""
    input_eof = output_eof = write_closed = False
    while not output_eof or outgoing:
        if check is not None:
            check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_status("DESKTOP_RELAY", f"{name},TIMEOUT", start)
            raise TimeoutError("Desktop transport deadline expired")
        read = ([] if input_eof or incoming or output_eof else [read_fd])
        if not output_eof and not outgoing:
            read.append(channel)
        write = ([channel] if incoming and not output_eof else []) + ([write_fd] if outgoing else [])
        readable, writable, _ = select.select(read, write, [], min(0.1, remaining) if check else remaining)
        if read_fd in readable:
            with suppress(BlockingIOError):
                incoming = memoryview(os.read(read_fd, BUFFER_BYTES))
                input_eof = not incoming
        if channel in readable:
            with suppress(BlockingIOError):
                outgoing = memoryview(channel.recv(BUFFER_BYTES))
                output_eof = not outgoing
        if channel in writable and not output_eof:
            try:
                incoming = incoming[channel.send(incoming):]
            except BlockingIOError:
                pass
            except BrokenPipeError:
                # The peer may have stopped reading with output still queued.
                incoming = b""
                input_eof = write_closed = True
                timed_status("DESKTOP_RELAY", f"{name},PEER_INPUT_CLOSED", start)
        if input_eof and not incoming and not write_closed:
            try:
                channel.shutdown(socket.SHUT_WR)
            except OSError as error:
                if error.errno not in (errno.ENOTCONN, errno.EPIPE):
                    raise
            write_closed = True
            timed_status("DESKTOP_RELAY", f"{name},INPUT_EOF", start)
        if write_fd in writable:
            with suppress(BlockingIOError):
                outgoing = outgoing[os.write(write_fd, outgoing):]
    timed_status("DESKTOP_RELAY", f"{name},OUTPUT_DRAINED", start)


def protocol_worker(frame_fd, input_fd, host, resolution=DEFAULT_RESOLUTION, *, direct=False):
    if resolution not in DESKTOP_RESOLUTIONS:
        raise ValueError("Unexpected desktop resolution")
    qualify = runpy.run_path("/app/qualify.py")
    qualify["verify_boundary"](host, worker_path=Path("/app/desktop.py"))
    qualify["limit_worker"]()
    status("DESKTOP_STAGE", "RDP_SETUP")
    with ExitStack() as stack:
        # The worker owns extra references long enough to signal EOF even if
        # Bubblewrap's PID namespace init retains an inherited descriptor.
        channels = [stack.enter_context(socket.socket(fileno=fd)) for fd in (frame_fd, input_fd)]
        for channel in channels:
            qualify["validate_stream_socket"](channel)
        try:
            with socket.socket() as listener, socket.socket() as proxy, ExitStack() as readiness:
                listener.bind(ENDPOINT)
                listener.listen(1)
                proxy.settimeout(2)
                proxy.connect(ENDPOINT)
                listener.settimeout(2)
                accepted, peer = listener.accept()
                listener.close()
                with accepted:
                    if peer[0] != ENDPOINT[0] or accepted.getsockname() != ENDPOINT:
                        raise RuntimeError("Unexpected private peer")
                    if direct:
                        for transport in (accepted, proxy):
                            transport.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    fd = accepted.fileno()
                    ready, ready_child = (readiness.enter_context(sock) for sock in socket.socketpair())
                    ready_fd = ready_child.fileno()
                    child_start = time.monotonic()
                    child = subprocess.Popen(
                        ["/app/server", "--oe-lab-accepted-fd", "--desktop-direct" if direct else "--desktop"],
                        pass_fds=(fd, frame_fd, input_fd, ready_fd), stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, env={**os.environ, "OE_RDP_FD": str(fd),
                            "OE_STREAM_FD": str(frame_fd), "OE_INPUT_FD": str(input_fd),
                            "OE_DESKTOP_READY_FD": str(ready_fd),
                            "OE_RESOLUTION": resolution})
                try:
                    ready_child.close()
                    wait_ready(child, (ready,), time.monotonic() + SERVER_SETUP_SECONDS, stage="rdp_server")
                    ready.close()
                    timed_status("DESKTOP_PROTOCOL", "CONFIGURED", child_start)
                    # The supervisor consumes this marker before listening.
                    if os.write(1, b"P") != 1:
                        raise RuntimeError("Could not announce transport readiness")
                    relay(proxy, 0, 1, time.monotonic() + CONNECTION_SECONDS + 1)
                    child.wait(timeout=3)
                finally:
                    forced = child.poll() is None
                    if forced:
                        qualify["reap"](child)
                    code = child.returncode
                    name = None
                    if code is not None and code < 0:
                        name = "UNKNOWN"
                        with suppress(ValueError):
                            name = signal.Signals(-code).name
                    print(json.dumps({"stage": "desktop_server_exit", "status": "REAPED",
                                      "exit_code": code, "signal": name,
                                      "cleanup": "SUPERVISOR_REAP" if forced else "NONE",
                                      "elapsed_ms": int((time.monotonic() - child_start) * 1000)}),
                          file=sys.stderr, flush=True)
        finally:
            # Stop capture writes once the encoder has exited. Let the input
            # worker drain the queued input and release held keys on EOF.
            status("DESKTOP_PROTOCOL_CHANNELS", "SHUTDOWN_REQUESTED")
            for channel, how in zip(channels, (socket.SHUT_RDWR, socket.SHUT_WR), strict=True):
                with suppress(OSError):
                    channel.shutdown(how)
    if code != 0:
        raise RuntimeError("RDP server did not report complete disconnect")
    status("DESKTOP_SESSION", "DISCONNECTED")


def protocol_command(directory, fds, resolution=DEFAULT_RESOLUTION, *, direct_secrets=None, credential_domain=None):
    qualify = runpy.run_path(str(SOURCE / "qualify.py"))
    command = [
        "/usr/bin/bwrap", "--unshare-user", "--disable-userns", "--unshare-pid", "--unshare-net",
        "--unshare-ipc", "--unshare-uts", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
        "--clearenv", "--ro-bind", "/usr/lib", "/usr/lib", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib", "/lib64", "--proc", "/proc", "--dev", "/dev",
        "--size", str(8 * 1024**2), "--tmpfs", "/lab", "--chdir", "/lab",
        "--ro-bind", "/usr/bin/python3", "/usr/bin/python3",
        "--ro-bind", str(SOURCE / "desktop.py"), "/app/desktop.py",
        "--ro-bind", str(SOURCE / "qualify.py"), "/app/qualify.py",
        "--ro-bind", str(qualify["PROFILE_SOURCE"]), "/app/oe_lab_profiles.py",
        "--ro-bind", str(directory / "server"), "/app/server",
    ]
    for name in SECRET_FILES:
        command += ["--ro-bind", str((direct_secrets or directory) / name), f"/lab/{name}"]
    worker = "--protocol-worker"
    if direct_secrets is not None:
        command += ["--setenv", "OE_LAB_CREDENTIAL_DOMAIN", credential_domain]
        worker = "--protocol-direct-worker"
    return command + ["/usr/bin/python3", "-I", "/app/desktop.py", worker,
                      *(str(fd) for fd in fds), resolution, *qualify["namespaces"]()]


def supervise_run(directory, library, digest, profile, layout, resolution=DEFAULT_RESOLUTION, *,
                  direct_transport=None, check=None):
    with ExitStack() as stack:
        frame, frame_child = (stack.enter_context(sock) for sock in socket.socketpair())
        inputs, input_child = (stack.enter_context(sock) for sock in socket.socketpair())
        status("DESKTOP_STAGE", "GRAPHICS_STARTUP")
        graphics = stage_graphics(stack, directory, library, digest, frame_child.fileno(), input_child.fileno(),
                                  profile, layout, resolution)
        frame_child.close()
        input_child.close()
        endpoint_names = {frame: "CAPTURE_READY", inputs: "INPUT_READY"}
        try:
            wait_ready(graphics, tuple(endpoint_names), time.monotonic() + STARTUP_SECONDS, check,
                       on_ready=lambda channel: status("DESKTOP_ENDPOINT", endpoint_names[channel]),
                       stage="graphics")
        except BaseException:
            for channel in endpoint_names:
                with suppress(OSError):
                    channel.shutdown(socket.SHUT_RDWR)
            raise
        status("DESKTOP_STAGE", "CAPTURE_AND_INPUT_READY")
        if direct_transport is not None:
            direct_transport(graphics, frame, inputs)
            return
        fds = (frame.fileno(), inputs.fileno())
        owned_process = graphics_context()["owned_process"]
        status("DESKTOP_STAGE", "PROTOCOL_STARTUP")
        with owned_process(protocol_command(directory, fds, resolution), pass_fds=fds, stdin=None,
                           cleanup_stage="desktop_protocol_exit", cleanup_stream=sys.stderr) as protocol:
            frame.close()
            inputs.close()
            deadline = time.monotonic() + CONNECTION_SECONDS + SERVER_SETUP_SECONDS + 6
            while protocol.poll() is None:
                if graphics.poll() not in (0, None):
                    raise RuntimeError("Graphics namespace failed during the connection")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Desktop lifetime expired")
                time.sleep(0.05)
            if protocol.returncode != 0:
                raise RuntimeError("Desktop protocol namespace failed")
            if graphics.wait(timeout=5) != 0:
                raise RuntimeError("Graphics namespace did not clean up")


def serve(directory, library, digest, profile="terminal", layout="us", resolution=DEFAULT_RESOLUTION):
    if profile not in PROFILES or layout not in LAYOUTS or resolution not in DESKTOP_RESOLUTIONS:
        raise ValueError("Unexpected desktop profile, layout or resolution")
    prepared = owned_directory(directory / "prepared")
    (directory / "claimed").mkdir(mode=0o700)
    try:
        try:
            if not 0 <= time.time() - prepared.stat().st_mtime <= PREPARED_SECONDS:
                raise RuntimeError("Prepared desktop expired")
            for name in SECRET_FILES:
                owned_file(directory / name)
            owned_file(directory / "server", executable=True)
            status("DESKTOP_SESSION", "STARTING")
            status("DESKTOP_PROFILE", f"{profile},{layout}")
            status("DESKTOP_RESOLUTION", resolution)
            supervise_run(directory, library, digest, profile, layout, resolution)
        finally:
            with suppress(OSError):
                status("DESKTOP_SESSION", "TERMINATING")
            try:
                remove_secrets(directory)
            except OSError:
                status("DESKTOP_SECRETS", "FAILED")
                raise
            status("DESKTOP_SECRETS", "REMOVED")
    except BaseException:
        status("DESKTOP_SESSION", "FAILED")
        raise
    status("DESKTOP_SESSION", "TERMINATED")


def main():
    os.umask(0o077)
    args = sys.argv[1:]
    if args == ["--graphics-worker"] and SOURCE == LAB:
        graphics_worker()
        return
    if len(args) == 10 and args[0] in ("--protocol-worker", "--protocol-direct-worker") and SOURCE == Path("/app"):
        protocol_worker(int(args[1]), int(args[2]), args[4:], args[3], direct=args[0] == "--protocol-direct-worker")
        return
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare").add_argument("directory", type=Path)
    build = sub.add_parser("stage-build")
    build.add_argument("directory", type=Path)
    for name in BINARIES:
        build.add_argument(name, type=Path)
    start = sub.add_parser("serve")
    start.add_argument("directory", type=Path)
    start.add_argument("--private-library", type=Path, required=True)
    start.add_argument("--library-sha256", required=True)
    start.add_argument("--profile", choices=PROFILES, default="terminal")
    start.add_argument("--keyboard-layout", choices=LAYOUTS, default="us")
    start.add_argument("--resolution", choices=DESKTOP_RESOLUTIONS, default=DEFAULT_RESOLUTION)
    ns = parser.parse_args()
    if os.getuid() == 0:
        parser.error("Use an unprivileged laboratory account")
    directory = owned_directory(ns.directory)
    if ns.command == "prepare":
        prepare(directory)
    elif ns.command == "stage-build":
        stage_build(directory, ns.server, ns.capture, ns.input)
    elif not ns.private_library.is_absolute() or not re.fullmatch(r"[a-f0-9]{64}", ns.library_sha256):
        parser.error("Expected an absolute library path and lowercase SHA-256")
    else:
        serve(directory, ns.private_library, ns.library_sha256, ns.profile, ns.keyboard_layout, ns.resolution)


if __name__ == "__main__":
    def terminate(_signal, _frame):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, terminate)
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        status("DESKTOP_FAILURE", type(error).__name__)
        sys.exit(1)
