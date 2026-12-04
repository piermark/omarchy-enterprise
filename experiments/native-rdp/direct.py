#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare and supervise one explicitly authorized native RDP connection."""

import argparse
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import asdict, dataclass
import fcntl
import hashlib
from ipaddress import IPv4Address, ip_address
import json
import os
from pathlib import Path
import re
import resource
import runpy
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

desktop = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("desktop.py"))))
PORT = 13389
ADMISSION_SECONDS = 30
SESSION_SECONDS = 110
POLL_SECONDS = 0.1
COMMAND_SECONDS = 5
STOP_SECONDS = 15
STATES = {"PREPARED", "STARTING", "LISTENING", "ATTACHED", "COMPLETE", "STOPPED", "FAILED"}
ACTIVE = {"STARTING", "LISTENING", "ATTACHED"}


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Configuration:
    build: str
    bind_ip: str
    client_ip: str
    port: int
    profile: str
    resolution: str
    keyboard_layout: str
    private_library: str
    library_sha256: str
    credential_domain: str
    certificate_name: str | None = None

    @property
    def endpoint(self):
        return self.bind_ip, self.port


def unicast(address):
    ip = IPv4Address(address)
    if (str(ip) != address or ip.packed[0] == 0 or ip.is_loopback or ip.is_link_local
            or ip.is_multicast or ip.is_reserved):
        raise ValueError("Expected an explicit routable IPv4 unicast address")
    return ip


def validate(config):
    if (unicast(config.bind_ip) == unicast(config.client_ip) or type(config.port) is not int or config.port != PORT
            or config.profile not in desktop.PROFILES or config.resolution not in desktop.DESKTOP_RESOLUTIONS
            or config.keyboard_layout not in desktop.LAYOUTS):
        raise ValueError("Unexpected direct endpoint or desktop settings")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,14}", config.credential_domain):
        raise ValueError("Expected the approved Windows client computer name as the NTLM credential domain")
    if config.certificate_name is not None:
        verify_certificate_name(config.certificate_name, config.bind_ip)
    build, library = Path(config.build), Path(config.private_library)
    if (not build.is_absolute() or not library.is_absolute()
            or not re.fullmatch(r"[a-f0-9]{64}", config.library_sha256)):
        raise ValueError("Expected absolute paths and lowercase SHA-256")
    build = desktop.owned_directory(build)
    for name in desktop.BINARIES:
        desktop.owned_file(build / name, executable=True)
    # Use the same verifier as the graphics namespace staging path.
    with tempfile.TemporaryDirectory(prefix="oe-direct-library-", dir="/tmp") as scratch:
        desktop.graphics_context()["stage_private_library"](Path(scratch), library, config.library_sha256)
    desktop.status("DIRECT_CONFIG", "VALIDATED")
    desktop.status("DIRECT_SERVER", f"{config.bind_ip}:{config.port}")
    return build


def command(*args):
    return subprocess.run(args, check=True, timeout=COMMAND_SECONDS, env={"PATH": "/usr/bin", "LC_ALL": "C"},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def verify_local_bind(address):
    interfaces = json.loads(command("/usr/bin/ip", "-j", "-4", "address", "show"))
    if not any(item.get("local") == address and item.get("scope") == "global"
               for interface in interfaces if "UP" in interface.get("flags", ())
               for item in interface.get("addr_info", ())):
        raise ValueError("Bind address must be assigned to an up local interface")


def verify_certificate_name(name, bind_ip):
    try:
        address = ip_address(name)
    except ValueError:
        label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
        if (len(name) > 253 or not re.fullmatch(rf"(?:{label}\.)+{label}", name)
                or not any(c.isalpha() for c in name.rsplit(".", 1)[1])):
            raise ValueError("Expected the bind IP or a fully qualified certificate DNS name") from None
    else:
        if str(address) != bind_ip:
            raise ValueError("IP certificate identity must equal the bind IP")


def stage_tls_material(directory, material):
    for source, name, maximum in zip(material, ("server.pem", "server.key.pem", "ca.pem"),
                                     (8192, 8192, 65536), strict=True):
        source = desktop.owned_file(source)
        with source.open("rb") as stream:
            data = stream.read(maximum + 1)
        if not 0 < len(data) <= maximum:
            raise ValueError("Invalid trusted TLS artifact size")
        with (directory / name).open("xb") as target:
            target.write(data)


def make_secrets(directory, config, material=None):
    if (config.certificate_name is None) != (material is None):
        raise ValueError("Provide the endpoint name, full chain, key and explicit trust together")
    if material is not None:
        stage_tls_material(directory, material)
    else:
        command("/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-days", "1", "-subj", f"/CN={config.bind_ip}",
                "-addext", f"subjectAltName=IP:{config.bind_ip}", "-addext", "extendedKeyUsage=serverAuth",
                "-addext", "keyUsage=digitalSignature,keyEncipherment", "-addext", "basicConstraints=critical,CA:FALSE",
                "-keyout", str(directory / "server.key.pem"), "-out", str(directory / "server.pem"))
    with (directory / "token").open("x", encoding="ascii") as output:
        output.write(secrets.token_hex(24))


def verified_peer_leaf(server, trust, name):
    # Verify the exact server chain and key via TLS without opening a socket.
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.hostname_checks_common_name = False
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    roots = trust.read_text(encoding="ascii")
    client.load_verify_locations(cadata=roots)
    authorities = client.get_ca_certs(binary_form=True)
    if not authorities or len(authorities) != roots.count("-----BEGIN CERTIFICATE-----"):
        raise ValueError("Expected distinct CA certificates in the explicit trust bundle")
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    peer_in, peer_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    server_side = server.wrap_bio(incoming, outgoing, server_side=True)
    client_side = client.wrap_bio(peer_in, peer_out, server_hostname=name)
    pending = [server_side, client_side]
    for _ in range(12):
        for side, source, target in ((client_side, peer_out, incoming), (server_side, outgoing, peer_in)):
            if side in pending:
                try:
                    side.do_handshake()
                except ssl.SSLWantReadError:
                    pass
                else:
                    pending.remove(side)
            if source.pending:
                target.write(source.read())
        if not pending:
            leaf = client_side.getpeercert(binary_form=True)
            if leaf in authorities:
                raise ValueError("Server leaf must be issued by the trusted CA")
            names = client_side.getpeercert().get("subjectAltName", ())
            if not any(kind in ("DNS", "IP Address") and value.lower() == name.lower()
                       for kind, value in names):
                raise ValueError("Server leaf must specify the exact endpoint in its SAN")
            return leaf
    raise ValueError("Trusted TLS handshake did not finish")


def verify_tls(directory, bind_ip, name):
    cert, key = (desktop.owned_file(directory / item) for item in ("server.pem", "server.key.pem"))
    if any(not 0 < item.stat().st_size <= 8192 for item in (cert, key)):
        raise ValueError("Invalid laboratory TLS artifact size")
    if name is not None and not key.read_bytes().startswith(b"-----BEGIN PRIVATE KEY-----"):
        raise ValueError("The IronRDP TLS helper requires an unencrypted PEM PKCS#8 private key")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key, password=lambda: "")
    if name is not None:
        verify_certificate_name(name, bind_ip)
        trust = desktop.owned_file(directory / "ca.pem")
        if not 0 < trust.stat().st_size <= 65536:
            raise ValueError("Invalid TLS trust bundle size")
        leaf = verified_peer_leaf(server, trust, name)
        command("/usr/bin/openssl", "x509", "-in", str(cert), "-noout", "-checkend",
                str(desktop.STARTUP_SECONDS + ADMISSION_SECONDS + SESSION_SECONDS))
        properties = command("/usr/bin/openssl", "x509", "-in", str(cert), "-noout", "-ext",
                             "basicConstraints,keyUsage,extendedKeyUsage").decode("ascii").splitlines()
        values = {label.split(":")[0]: value.strip()
                  for label, value in zip(properties, properties[1:]) if label.startswith("X509v3 ")}
        if (values.get("X509v3 Basic Constraints") != "CA:FALSE"
                or "Digital Signature" not in values.get("X509v3 Key Usage", "").split(", ")
                or "TLS Web Server Authentication" not in values.get("X509v3 Extended Key Usage", "").split(", ")):
            raise ValueError("The leaf must specify CA:FALSE, digitalSignature and serverAuth")
        return hashlib.sha256(leaf).hexdigest()
    pem = cert.read_text(encoding="ascii")
    if pem.count("-----BEGIN CERTIFICATE-----") != 1 or pem.count("-----END CERTIFICATE-----") != 1:
        raise ValueError("Expected one laboratory TLS certificate")
    der = ssl.PEM_cert_to_DER_cert(pem)
    command("/usr/bin/openssl", "verify", "-check_ss_sig", "-purpose", "sslserver", "-verify_ip",
            bind_ip, "-no-CApath", "-no-CAstore", "-CAfile", str(cert), str(cert))
    return hashlib.sha256(der).hexdigest()


def certificate_readiness(directory, bind_ip, name, material):
    unicast(bind_ip)
    verify_certificate_name(name, bind_ip)
    with tempfile.TemporaryDirectory(prefix="tls-", dir=directory) as work:
        work = Path(work)
        stage_tls_material(work, material)
        return verify_tls(work, bind_ip, name)


def verify_secrets(directory, config):
    token = desktop.owned_file(directory / "token")
    with token.open("rb") as stream:
        if not re.fullmatch(rb"[0-9a-f]{48}", stream.read(49)):
            raise ValueError("Invalid one-time laboratory credential")
    return verify_tls(directory, config.bind_ip, config.certificate_name)


@contextmanager
def lock(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def write_record(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as record:
        try:
            json.dump(value, record)
            record.close()
            os.replace(record.name, path)
        finally:
            Path(record.name).unlink(missing_ok=True)


def read_record(path, limit):
    with desktop.owned_file(path).open(encoding="ascii") as record:
        contents = record.read(limit + 1)
    if len(contents) > limit:
        raise ValueError("Unexpected laboratory status size")
    return json.loads(contents)


def set_state(directory, state):
    write_record(directory / "state.json", state)
    desktop.status("DIRECT_STATE", state)


def get_state(directory):
    try:
        state = read_record(directory / "state.json", 32)
    except FileNotFoundError:
        return "EMPTY"
    if state not in STATES:
        raise ValueError("Unexpected laboratory status")
    return state


def prepare(directory, config, material=None):
    with lock(directory) as acquired:
        if not acquired or any(directory.iterdir()):
            raise ValueError("Expected an empty private direct session directory")
        validate(config)
        try:
            if material is None:
                make_secrets(directory, config)
            else:
                make_secrets(directory, config, material)
            fingerprint = verify_secrets(directory, config)
            write_record(directory / "config.json", asdict(config))
            set_state(directory, "PREPARED")
        except BaseException:
            remove_secrets(directory)
            (directory / "config.json").unlink(missing_ok=True)
            (directory / "state.json").unlink(missing_ok=True)
            raise
    desktop.status("DIRECT_CERT_SHA256", fingerprint)


def load_config(directory):
    return Configuration(**read_record(directory / "config.json", 16384))


def inspect(directory):
    with lock(directory) as acquired:
        state = get_state(directory)
        if state in ACTIVE and acquired:
            state = "INTERRUPTED"
        desktop.status("DIRECT_STATE", state)
        if state == "PREPARED" and acquired:
            config = load_config(directory)
            age = time.time() - (directory / "state.json").stat().st_mtime
            desktop.status("DIRECT_PREPARATION", "CURRENT" if 0 <= age <= desktop.PREPARED_SECONDS else "EXPIRED")
            desktop.status("DIRECT_CERT_SHA256", verify_secrets(directory, config))


def remove_secrets(directory):
    try:
        desktop.remove_secrets(directory)
    finally:
        (directory / "ca.pem").unlink(missing_ok=True)


def cleanup(directory):
    try:
        remove_secrets(directory)
    except OSError:
        desktop.status("DIRECT_SECRETS", "FAILED")
        raise
    desktop.status("DIRECT_SECRETS", "REMOVED")


def stop(directory):
    deadline = time.monotonic() + STOP_SECONDS
    if get_state(directory) == "EMPTY":
        raise ValueError("No direct session to stop")
    (directory / "stop-requested").mkdir(mode=0o700, exist_ok=True)
    while True:
        with lock(directory) as acquired:
            if acquired:
                state = get_state(directory)
                cleanup(directory)
                if state in ACTIVE or state == "PREPARED":
                    state = "STOPPED"
                    set_state(directory, state)
                desktop.status("DIRECT_STOP", state)
                return
        if time.monotonic() >= deadline:
            raise TimeoutError("Direct session did not finish stopping")
        time.sleep(POLL_SECONDS)


def accept_approved(listener, config, deadline, check):
    denied = False
    while True:
        check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            desktop.status("DIRECT_ADMISSION", "EXPIRED")
            raise TimeoutError("Approved client did not connect")
        listener.settimeout(min(POLL_SECONDS, remaining))
        try:
            client, peer = listener.accept()
        except (ConnectionAbortedError, TimeoutError):
            continue
        try:
            if peer[0] == config.client_ip and client.getsockname() == config.endpoint:
                check()
                return client
        except BaseException:
            client.close()
            raise
        client.close()
        if not denied:
            desktop.status("DIRECT_ADMISSION", "SOURCE_REFUSED")
            denied = True


def ingress(directory, config, upstream, check, *, admission_check=None):
    start = time.monotonic()
    check_pending = admission_check or check
    with ExitStack() as connection:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                check_pending()
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(config.endpoint)
                listener.listen(1)
                desktop.status("DIRECT_LISTENER", "OPEN")
                set_state(directory, "LISTENING")
                client = connection.enter_context(
                    accept_approved(listener, config, time.monotonic() + ADMISSION_SECONDS, check_pending))
        finally:
            desktop.status("DIRECT_LISTENER", "CLOSED")
        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        set_state(directory, "ATTACHED")
        desktop.status("DIRECT_ADMISSION", "SOURCE_APPROVED")
        desktop.timed_status("DIRECT_TRANSPORT", "ACCEPTED", start)
        fd = client.fileno()
        attached = time.monotonic()
        result = "FAILED"
        try:
            desktop.relay(upstream, fd, fd, attached + SESSION_SECONDS, check, name="direct")
        except Stopped:
            result = "STOPPED"
            raise
        except TimeoutError:
            result = "TIMEOUT"
            raise
        else:
            result = "DRAINED"
        finally:
            desktop.timed_status("DIRECT_TRANSPORT_EXIT", result, attached)


def run_private_protocol(directory, build, config, graphics, frame, inputs, check):
    desktop.status("DESKTOP_STAGE", "PROTOCOL_STARTUP")
    start = time.monotonic()
    owned_process = desktop.graphics_context()["owned_process"]

    def graphics_ready():
        check()
        if graphics.poll() is not None:
            desktop.timed_status("DIRECT_WORKER_EXIT", "GRAPHICS,BEFORE_ADMISSION", start)
            raise RuntimeError("Graphics worker stopped before client attachment")

    upstream, child_channel = socket.socketpair()
    with upstream, child_channel:
        fds = (frame.fileno(), inputs.fileno())
        args = desktop.protocol_command(build, fds, config.resolution, direct_secrets=directory,
                                        credential_domain=config.credential_domain)
        protocol = None
        try:
            with owned_process(args, pass_fds=fds, stdin=child_channel, stdout=child_channel,
                               cleanup_stage="desktop_protocol_exit", cleanup_stream=sys.stderr) as protocol:
                child_channel.close()
                frame.close()
                inputs.close()
                try:
                    desktop.wait_ready(protocol, (upstream,), time.monotonic() + desktop.SERVER_SETUP_SECONDS,
                                       graphics_ready, stage="protocol_namespace")
                    desktop.status("DIRECT_PROTOCOL", "CONFIGURED_FOR_TLS_AND_CREDSSP")

                    def check_admission():
                        graphics_ready()
                        if protocol.poll() is not None:
                            desktop.timed_status("DIRECT_WORKER_EXIT", "PROTOCOL,BEFORE_ADMISSION", start)
                            raise RuntimeError("Protocol worker stopped before client attachment")

                    def monitor():
                        check()
                        if graphics.poll() not in (0, None) and protocol.poll() is None:
                            desktop.timed_status("DIRECT_WORKER_EXIT", "GRAPHICS,DURING_TRANSPORT", start)
                            raise RuntimeError("Graphics worker failed during the connection")

                    # Once attached, let relay drain queued protocol bytes even
                    # when the protocol process has already returned nonzero.
                    ingress(directory, config, upstream, monitor, admission_check=check_admission)
                finally:
                    # Let EOF reach the server before forced teardown. Its
                    # channel closure lets the input bridge release held keys.
                    upstream.close()
                    with suppress(subprocess.TimeoutExpired):
                        protocol.wait(timeout=4)
        finally:
            frame.close()
            inputs.close()
            with suppress(subprocess.TimeoutExpired):
                graphics.wait(timeout=5)
            if protocol is not None and protocol.returncode is not None and graphics.returncode is not None:
                desktop.status("DIRECT_WORKERS", "REAPED")
        if protocol.returncode != 0 or graphics.returncode != 0:
            desktop.timed_status("DIRECT_SESSION_RESULT", "INCOMPLETE", start)
            raise RuntimeError("Private desktop worker did not report complete disconnect")
    desktop.timed_status("DIRECT_SESSION_RESULT", "NORMAL_SHUTDOWN", start)


def start(directory, interrupted):
    with lock(directory) as acquired:
        if not acquired or get_state(directory) != "PREPARED":
            raise ValueError("Expected an unused direct session")
        requested = directory / "stop-requested"

        def check():
            if interrupted() or requested.exists():
                raise Stopped()

        outcome = "FAILED"
        try:
            age = time.time() - (directory / "state.json").stat().st_mtime
            set_state(directory, "STARTING")
            check()
            if not 0 <= age <= desktop.PREPARED_SECONDS:
                raise ValueError("Prepared direct session expired")
            config = load_config(directory)
            build = validate(config)
            verify_local_bind(config.bind_ip)
            fingerprint = verify_secrets(directory, config)
            desktop.status("DIRECT_CERT_SHA256", fingerprint)
            check()

            def transport(graphics, frame, inputs):
                run_private_protocol(directory, build, config, graphics, frame, inputs, check)

            desktop.supervise_run(build, Path(config.private_library), config.library_sha256, config.profile,
                                  config.keyboard_layout, config.resolution, direct_transport=transport, check=check)
            outcome = "COMPLETE"
        except Stopped:
            outcome = "STOPPED"
        finally:
            with suppress(OSError):
                desktop.status("DESKTOP_SESSION", "TERMINATING")
            try:
                cleanup(directory)
            except BaseException:
                outcome = "FAILED"
                raise
            finally:
                set_state(directory, outcome)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="action", required=True)
    for action in ("validate", "prepare"):
        mode = modes.add_parser(action, allow_abbrev=False)
        if action == "prepare":
            mode.add_argument("directory", type=Path)
            mode.add_argument("--certificate-name")
            mode.add_argument("--trusted-tls", nargs=3, type=Path, metavar=("CHAIN", "KEY", "CA"))
        mode.add_argument("--build", required=True)
        mode.add_argument("--bind-ip", required=True)
        mode.add_argument("--client-ip", required=True)
        mode.add_argument("--port", required=True, type=int, choices=(PORT,))
        mode.add_argument("--profile", required=True, choices=desktop.PROFILES)
        mode.add_argument("--resolution", required=True, choices=desktop.DESKTOP_RESOLUTIONS)
        mode.add_argument("--keyboard-layout", required=True, choices=desktop.LAYOUTS)
        mode.add_argument("--private-library", required=True)
        mode.add_argument("--library-sha256", required=True)
        mode.add_argument("--credential-domain", required=True)
    for action in ("start", "inspect", "stop"):
        mode = modes.add_parser(action, allow_abbrev=False)
        mode.add_argument("directory", type=Path)
        if action == "start":
            mode.add_argument("--authorize-direct-rdp", required=True, action="store_true")
    return parser.parse_args(argv)


def main():
    args = vars(parse_args())
    if os.getuid() == 0:
        raise ValueError("Use an unprivileged laboratory account")
    os.umask(0o077)
    _, hard = resource.getrlimit(resource.RLIMIT_CORE)
    resource.setrlimit(resource.RLIMIT_CORE, (0, hard))
    action = args.pop("action")
    directory = args.pop("directory", None)
    if directory is not None:
        directory = desktop.owned_directory(directory)
    if action == "validate":
        validate(Configuration(**args))
    elif action == "prepare":
        material = args.pop("trusted_tls")
        prepare(directory, Configuration(**args), material)
    elif action == "inspect":
        inspect(directory)
    elif action == "stop":
        stop(directory)
    else:
        if not sys.stdin.isatty():
            raise ValueError("Start direct RDP from a supervised foreground terminal")
        interrupted = False

        def request_stop(_signum, _frame):
            nonlocal interrupted
            interrupted = True

        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(signum, request_stop)
        start(directory, lambda: interrupted)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        desktop.status("DIRECT_FAILURE", type(error).__name__)
        sys.exit(1)
