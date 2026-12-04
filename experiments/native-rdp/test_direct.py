# SPDX-License-Identifier: MIT
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from dataclasses import replace
import hashlib
import io
import os
from pathlib import Path
import runpy
import ssl
import subprocess
import tempfile
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

import direct


class DirectConfigurationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.directory = root / "session"
        self.directory.mkdir(mode=0o700)
        self.build = root / "build"
        self.build.mkdir(mode=0o700)
        for name in direct.desktop.BINARIES:
            (self.build / name).touch(mode=0o500)
        library = root / "aquamarine.so"
        library.write_bytes(b"\x7fELF synthetic test data")
        library.chmod(0o400)
        self.config = direct.Configuration(str(self.build), "192.0.2.2", "192.0.2.3", direct.PORT,
                                           "terminal", "1280x720", "us", str(library),
                                           hashlib.sha256(library.read_bytes()).hexdigest(), "WIN-LAB")
        self.addCleanup(os.umask, os.umask(0o077))
        output = io.StringIO()
        stderr = redirect_stderr(output)
        stderr.__enter__()
        self.addCleanup(stderr.__exit__, None, None, None)
        self.output = output

    def assert_secrets_removed(self):
        for name in direct.desktop.SECRET_FILES:
            self.assertFalse((self.directory / name).exists())

    def test_validate_rejects_bad_endpoints_and_settings_without_network(self):
        changes = [
            *({"bind_ip": value} for value in ("0.0.0.0", "127.0.0.1", "localhost", "::", "::ffff:192.0.2.2",
                                              "192.0.2.2/24", "224.1.1.1", "169.254.1.2", "255.255.255.255")),
            {"client_ip": "0.0.0.0"}, {"client_ip": self.config.bind_ip}, {"port": 3389}, {"port": 13389.0},
            {"profile": "physical"}, {"resolution": "1920x1080"}, {"keyboard_layout": "auto"},
            {"library_sha256": "0" * 64}, {"private_library": "relative.so"}, {"build": "relative"},
            {"credential_domain": ""}, {"credential_domain": "LAB.EXAMPLE"},
            {"credential_domain": "D\\other"}, {"credential_domain": "0123456789ABCDEF"},
        ]
        with patch.object(direct.socket, "socket") as network:
            for change in changes:
                with self.subTest(change=change), self.assertRaises((ValueError, RuntimeError)):
                    direct.validate(replace(self.config, **change))
            self.assertEqual(direct.validate(self.config), self.build)
            network.assert_not_called()

    def test_activation_requires_explicit_flag_and_foreground_terminal(self):
        with self.assertRaises(SystemExit):
            direct.parse_args(["start", str(self.directory)])
        args = ["direct.py", "start", str(self.directory), "--authorize-direct-rdp"]
        with patch.object(direct.sys, "argv", args), patch.object(direct.sys.stdin, "isatty", return_value=False), \
                patch.object(direct.resource, "setrlimit"), patch.object(direct, "start") as launch:
            with self.assertRaisesRegex(ValueError, "foreground"):
                direct.main()
        launch.assert_not_called()

    def test_local_bind_must_be_an_assigned_address_on_an_up_interface(self):
        up = b'[{"flags":["UP"],"addr_info":[{"local":"192.0.2.2","scope":"global"}]}]'
        down = up.replace(b'"UP"', b'"BROADCAST"')
        with patch.object(direct, "command", side_effect=[up, up, down]):
            direct.verify_local_bind(self.config.bind_ip)
            for address in (self.config.client_ip, self.config.bind_ip):
                with self.assertRaisesRegex(ValueError, "assigned"):
                    direct.verify_local_bind(address)

    def test_prepare_offline_tls_and_stop_remove_secrets_without_logging_token(self):
        with patch.object(direct.socket, "socket") as network:
            direct.prepare(self.directory, self.config)
            self.assertEqual(direct.get_state(self.directory), "PREPARED")
            self.assertEqual(direct.load_config(self.directory), self.config)
            fingerprint = direct.verify_secrets(self.directory, self.config)
            self.assertEqual(len(fingerprint), 64)
            self.assertIn(f"DIRECT_CERT_SHA256={fingerprint}", self.output.getvalue())
            direct.inspect(self.directory)
            self.assertIn("DIRECT_PREPARATION=CURRENT", self.output.getvalue())
            token = (self.directory / "token").read_text()
            self.assertEqual(len(token), 48)
            with self.assertRaises(subprocess.CalledProcessError):
                direct.verify_secrets(self.directory, replace(self.config, bind_ip=self.config.client_ip))
            direct.stop(self.directory)
            network.assert_not_called()
        self.assertNotIn(token, self.output.getvalue())
        self.assertEqual(direct.get_state(self.directory), "STOPPED")
        self.assert_secrets_removed()
        with self.assertRaises(ValueError):
            direct.start(self.directory, lambda: False)

    def test_certificate_identity_with_tls_handshake_over_memory_bios(self):
        direct.prepare(self.directory, self.config)
        cert = self.directory / "server.pem"
        client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_context.load_verify_locations(cafile=str(cert))
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(cert, self.directory / "server.key.pem")

        def handshake(context, address):
            client_in, client_out, server_in, server_out = (ssl.MemoryBIO() for _ in range(4))
            client = context.wrap_bio(client_in, client_out, server_hostname=address)
            server = server_context.wrap_bio(server_in, server_out, server_side=True)
            for _ in range(8):
                completed = 0
                for endpoint, outgoing, peer in ((client, client_out, server_in), (server, server_out, client_in)):
                    try:
                        endpoint.do_handshake()
                    except ssl.SSLWantReadError:
                        pass
                    else:
                        completed += 1
                    peer.write(outgoing.read())
                if completed == 2:
                    return client, server, client_out, server_in
            self.fail("Synthetic TLS handshake did not finish")

        client, server, client_out, server_in = handshake(client_context, self.config.bind_ip)
        self.assertIn(client.version(), {"TLSv1.2", "TLSv1.3"})
        self.assertEqual(hashlib.sha256(client.getpeercert(binary_form=True)).hexdigest(),
                         direct.verify_secrets(self.directory, self.config))
        client.write(b"synthetic TLS payload")
        ciphertext = client_out.read()
        self.assertNotIn(b"synthetic TLS payload", ciphertext)
        server_in.write(ciphertext)
        self.assertEqual(server.read(), b"synthetic TLS payload")
        for context, address in ((client_context, self.config.client_ip),
                                 (ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), self.config.bind_ip)):
            with self.subTest(address=address), self.assertRaises(ssl.SSLCertVerificationError):
                handshake(context, address)
        client_context.maximum_version = ssl.TLSVersion.TLSv1_2
        client, _, _, _ = handshake(client_context, self.config.bind_ip)
        self.assertEqual(client.version(), "TLSv1.2")

    def test_verify_rejects_certificate_bundle_and_unrelated_key(self):
        direct.prepare(self.directory, self.config)
        cert = self.directory / "server.pem"
        leaf = cert.read_bytes()
        cert.write_bytes(leaf + leaf)
        with self.assertRaisesRegex(ValueError, "one laboratory TLS certificate"):
            direct.verify_secrets(self.directory, self.config)
        cert.write_bytes(leaf)
        direct.command("/usr/bin/openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                       "rsa_keygen_bits:2048", "-out", str(self.directory / "server.key.pem"))
        with self.assertRaises(ssl.SSLError):
            direct.verify_secrets(self.directory, self.config)

    def test_trusted_certificate_uses_explicit_ca_and_san(self):
        fixture = self.directory.parent
        root, root_key = fixture / "ca.pem", fixture / "ca.key"
        other, other_key = fixture / "other.pem", fixture / "other.key"
        for name, cert, key in (("Synthetic CA", root, root_key), ("Different CA", other, other_key)):
            direct.command("/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                           "-subj", f"/CN={name}", "-addext", "basicConstraints=critical,CA:TRUE",
                           "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", str(key),
                           "-out", str(cert))
        leaf, key, csr = fixture / "leaf.pem", fixture / "leaf.key", fixture / "leaf.csr"
        direct.command("/usr/bin/openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
                       "-subj", "/CN=cn-only.example.test", "-keyout", str(key), "-out", str(csr))
        extensions = fixture / "extensions"
        extensions.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                              "extendedKeyUsage=serverAuth\n"
                              "subjectAltName=DNS:rdp.example.test,IP:192.0.2.2\n")
        direct.command("/usr/bin/openssl", "x509", "-req", "-in", str(csr), "-CA", str(root), "-CAkey",
                       str(root_key), "-set_serial", "1", "-days", "1", "-extfile", str(extensions),
                       "-out", str(leaf))
        trusted = replace(self.config, certificate_name="rdp.example.test")
        for invalid, trust in ((replace(trusted, certificate_name="other.example.test"), root),
                               (replace(trusted, certificate_name="cn-only.example.test"), root),
                               (trusted, other), (trusted, leaf)):
            with self.subTest(name=invalid.certificate_name, ca=trust.name):
                with self.assertRaises((ValueError, ssl.SSLCertVerificationError)):
                    direct.prepare(self.directory, invalid, (leaf, key, trust))
                self.assertEqual(list(self.directory.iterdir()), [])
        with patch.object(direct.socket, "socket") as network:
            expected = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.read_text())).hexdigest()
            self.assertEqual(direct.certificate_readiness(self.directory, trusted.bind_ip, trusted.certificate_name,
                                                         (leaf, key, root)), expected)
            self.assertEqual(list(self.directory.iterdir()), [])
            direct.prepare(self.directory, trusted, (leaf, key, root))
            self.assertEqual(direct.verify_secrets(self.directory, trusted), expected)
            self.assertEqual(direct.verify_secrets(self.directory, replace(trusted, certificate_name="192.0.2.2")),
                             expected)
            direct.stop(self.directory)
            network.assert_not_called()
        self.assert_secrets_removed()
        self.assertFalse((self.directory / "ca.pem").exists())

        run = fixture / "engineering"
        run.mkdir(mode=0o700)
        engineering = Path(__file__).resolve().parents[2] / "tools/rdp-engineering.sh"
        readiness = subprocess.run(
            [str(engineering), "--certificate-readiness", "--run-dir", str(run),
             "--bind-ip", trusted.bind_ip, "--certificate-name", trusted.certificate_name,
             "--trusted-tls", str(leaf), str(key), str(root)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(readiness.returncode, 0, readiness.stderr)
        checkpoint = (run / "checkpoint.json").read_text()
        self.assertIn(expected, checkpoint)
        self.assertNotIn(str(key), checkpoint)
        self.assertNotIn(trusted.certificate_name, checkpoint)
        self.assertEqual([path.name for path in run.iterdir()], ["checkpoint.json"])

        extensions.write_text(extensions.read_text().replace("extendedKeyUsage=serverAuth\n", ""))
        incomplete = fixture / "incomplete.pem"
        direct.command("/usr/bin/openssl", "x509", "-req", "-in", str(csr), "-CA", str(root), "-CAkey",
                       str(root_key), "-set_serial", "2", "-days", "1", "-extfile", str(extensions),
                       "-out", str(incomplete))
        with self.assertRaisesRegex(ValueError, "serverAuth"):
            direct.certificate_readiness(self.directory, trusted.bind_ip, trusted.certificate_name,
                                         (incomplete, key, root))
        wildcard = fixture / "wildcard.pem"
        extensions.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                              "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:*.example.test\n")
        direct.command("/usr/bin/openssl", "x509", "-req", "-in", str(csr), "-CA", str(root), "-CAkey",
                       str(root_key), "-set_serial", "3", "-days", "1", "-extfile", str(extensions),
                       "-out", str(wildcard))
        with self.assertRaisesRegex(ValueError, "exact endpoint"):
            direct.certificate_readiness(self.directory, trusted.bind_ip, trusted.certificate_name,
                                         (wildcard, key, root))
        self.assertFalse(any(path.name.startswith("tls-") for path in self.directory.iterdir()))

    def test_prepare_failure_removes_partially_generated_secrets(self):
        def partial(directory, _config):
            (directory / "server.key.pem").touch(mode=0o600)
            raise OSError("fixture failure")

        with patch.object(direct, "make_secrets", side_effect=partial):
            with self.assertRaises(OSError):
                direct.prepare(self.directory, self.config)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_start_revalidates_ownership_and_cleans_up_on_failure(self):
        direct.prepare(self.directory, self.config)
        (self.build / "server").chmod(0o700)
        status = direct.desktop.status

        def closed_diagnostic(key, value):
            if (key, value) == ("DESKTOP_SESSION", "TERMINATING"):
                raise BrokenPipeError("fixture")
            status(key, value)

        with patch.object(direct.socket, "socket") as network, \
                patch.object(direct.desktop, "status", side_effect=closed_diagnostic):
            with self.assertRaises(ValueError):
                direct.start(self.directory, lambda: False)
        network.assert_not_called()
        self.assertEqual(direct.get_state(self.directory), "FAILED")
        self.assert_secrets_removed()

    def test_graphics_stages_compiler_input_in_worker_cwd_and_cleans_up_on_failure(self):
        direct.prepare(self.directory, self.config)
        headless = direct.desktop.graphics_context()
        source = direct.desktop.SOURCE.parents[1] / "tools/render-node-qualification.c"
        reaped = []

        @contextmanager
        def launch_graphics(command, **_):
            bind = command.index("--bind")
            scratch, mount = Path(command[bind + 1]), command[bind + 2]
            self.assertEqual(mount, "/lab")
            self.assertEqual(command[command.index("--chdir") + 1], mount)
            self.assertEqual(command[-2:], ["/lab/desktop.py", "--graphics-worker"])
            config = scratch / "foot.ini"
            self.assertEqual(config.read_text(), direct.desktop.FOOT_CONFIG)
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            self.assertIn("/lab/cache/fontconfig", (scratch / "fonts.conf").read_text())
            worker = runpy.run_path(str(scratch / "headless-qualification.py"))
            failure = worker["QualificationError"]

            def run(args, **kwargs):
                self.assertNotIn("cwd", kwargs)
                if args[0] == "/usr/bin/pkg-config":
                    return subprocess.CompletedProcess(args, 0, stdout=b"")
                self.assertEqual(args[0], "/usr/bin/cc")
                self.assertEqual(args[args.index("-o") + 1:], ["render-node", "render-node.c"])
                compiler_input = scratch / args[-1]
                self.assertTrue(compiler_input.is_file(), "Missing render-node.c in the graphics worker cwd")
                self.assertEqual(compiler_input.read_bytes(), source.read_bytes())
                self.assertEqual(compiler_input.stat().st_mode & 0o777, 0o600)
                # Model a compiler that fails after creating a partial output.
                (scratch / "render-node").touch()
                raise failure("fixture compiler failure")

            qualify = worker["qualify_render_node"]
            with patch.dict(qualify.__globals__, run_command=run), redirect_stdout(io.StringIO()) as evidence:
                with self.assertRaisesRegex(failure, "fixture compiler failure"):
                    qualify(128)
            self.assertIn('"stage": "render_node_build", "status": "BLOCKED"', evidence.getvalue())
            try:
                yield Mock(poll=lambda: 1)
            finally:
                self.assertTrue((scratch / "render-node").is_file())
                reaped.append(scratch)

        # Stage the real worker and source. Replace the sandbox launch and sockets for an offline test.
        channels = [MagicMock() for _ in range(4)]
        for fd, channel in enumerate(channels, 3):
            channel.__enter__.return_value = channel
            channel.fileno.return_value = fd
        headless.update(resolve_gpu_discovery=Mock(return_value=128), network_filter=lambda: nullcontext(99),
                        owned_process=launch_graphics)
        with patch.object(direct, "verify_local_bind"), \
                patch.dict(direct.desktop.stage_graphics.__globals__, graphics_context=lambda: headless), \
                patch.object(direct.socket, "socketpair", side_effect=[channels[:2], channels[2:]]), \
                patch.object(direct, "run_private_protocol") as transport:
            with self.assertRaisesRegex(RuntimeError, "stopped before readiness"):
                direct.start(self.directory, lambda: False)
        transport.assert_not_called()
        self.assertEqual(len(reaped), 1)
        self.assertFalse(reaped[0].exists())
        self.assertEqual(direct.get_state(self.directory), "FAILED")
        self.assert_secrets_removed()

    def test_expired_preparation_fails_and_is_consumed(self):
        direct.prepare(self.directory, self.config)
        then = time.time() - direct.desktop.PREPARED_SECONDS - 1
        os.utime(self.directory / "state.json", (then, then))
        with patch.object(direct, "verify_local_bind") as bind:
            with self.assertRaisesRegex(ValueError, "expired"):
                direct.start(self.directory, lambda: False)
        bind.assert_not_called()
        self.assertEqual(direct.get_state(self.directory), "FAILED")
        self.assert_secrets_removed()

    def test_start_lifecycle_and_exclusive_claim(self):
        direct.prepare(self.directory, self.config)

        def supervise(*_args, **kwargs):
            with self.assertRaises(ValueError):
                direct.start(self.directory, lambda: False)
            kwargs["check"]()
            self.assertEqual(direct.get_state(self.directory), "STARTING")
            self.assertTrue((self.directory / "token").exists())
            kwargs["direct_transport"]("graphics", "frames", "input")

        with patch.object(direct, "verify_local_bind"), \
                patch.object(direct.desktop, "supervise_run", side_effect=supervise), \
                patch.object(direct, "run_private_protocol") as transport:
            direct.start(self.directory, lambda: False)
        self.assertEqual(transport.call_args.args[3:6], ("graphics", "frames", "input"))
        self.assertEqual(direct.get_state(self.directory), "COMPLETE")
        self.assert_secrets_removed()

    def test_stop_request_during_start_consumes_preparation(self):
        direct.prepare(self.directory, self.config)
        with patch.object(direct, "verify_local_bind") as bind:
            direct.start(self.directory, lambda: True)
        bind.assert_not_called()
        self.assertEqual(direct.get_state(self.directory), "STOPPED")
        self.assert_secrets_removed()

    def test_inspect_interrupted_state_and_recover_secrets_under_lock(self):
        direct.prepare(self.directory, self.config)
        direct.set_state(self.directory, "ATTACHED")
        direct.inspect(self.directory)
        self.assertIn("DIRECT_STATE=INTERRUPTED", self.output.getvalue())
        direct.stop(self.directory)
        self.assertEqual(direct.get_state(self.directory), "STOPPED")
        self.assert_secrets_removed()


class DirectIngressTests(unittest.TestCase):
    CONFIG = direct.Configuration("/build", "192.0.2.2", "192.0.2.3", direct.PORT, "terminal",
                                  "1280x720", "us", "/library", "0" * 64, "WIN-LAB")

    def test_ingress_delivers_only_one_approved_source_and_exact_destination(self):
        listener, wrong_source, wrong_dest, approved, upstream = (MagicMock() for _ in range(5))
        listener.__enter__.return_value = listener
        approved.__enter__.return_value = approved
        wrong_dest.getsockname.return_value = ("192.0.2.4", direct.PORT)
        approved.getsockname.return_value = self.CONFIG.endpoint
        approved.fileno.return_value = 19
        listener.accept.side_effect = [(wrong_source, ("192.0.2.9", 52800)),
                                       (wrong_dest, (self.CONFIG.client_ip, 52801)),
                                       (approved, (self.CONFIG.client_ip, 52802))]

        def relay(channel, read_fd, write_fd, deadline, check, *, name):
            self.assertIs(channel, upstream)
            self.assertEqual(name, "direct")
            self.assertEqual((read_fd, write_fd), (19, 19))
            self.assertGreater(deadline, time.monotonic())
            listener.__exit__.assert_called_once()
            check()

        with patch.object(direct.socket, "socket", return_value=listener) as create, \
                patch.object(direct.desktop, "relay", side_effect=relay) as transport, \
                patch.object(direct.desktop, "status") as status, patch.object(direct, "set_state"), \
                patch.object(direct.desktop, "timed_status") as timed:
            direct.ingress(Path("/session"), self.CONFIG, upstream, Mock())
        create.assert_called_once_with(direct.socket.AF_INET, direct.socket.SOCK_STREAM)
        listener.bind.assert_called_once_with(self.CONFIG.endpoint)
        listener.listen.assert_called_once_with(1)
        approved.setsockopt.assert_called_once_with(direct.socket.IPPROTO_TCP, direct.socket.TCP_NODELAY, 1)
        self.assertEqual(listener.accept.call_count, 3)
        wrong_source.close.assert_called_once()
        wrong_dest.close.assert_called_once()
        approved.__exit__.assert_called_once()
        self.assertEqual([x.args for x in status.call_args_list], [
            ("DIRECT_LISTENER", "OPEN"), ("DIRECT_ADMISSION", "SOURCE_REFUSED"),
            ("DIRECT_LISTENER", "CLOSED"), ("DIRECT_ADMISSION", "SOURCE_APPROVED"),
        ])
        transport.assert_called_once()
        self.assertEqual(timed.call_args.args[:2], ("DIRECT_TRANSPORT_EXIT", "DRAINED"))
        self.assertEqual(transport.call_args.args[3], timed.call_args.args[2] + direct.SESSION_SECONDS)

    def test_attached_transport_reports_bounded_failure_and_closes(self):
        for error, category in ((TimeoutError, "TIMEOUT"), (OSError, "FAILED"), (direct.Stopped, "STOPPED")):
            with self.subTest(category=category):
                listener, client = MagicMock(), MagicMock()
                with patch.object(direct.socket, "socket", return_value=listener), \
                        patch.object(direct, "accept_approved", return_value=client), \
                        patch.object(direct, "set_state"), patch.object(direct.desktop, "status"), \
                        patch.object(direct.desktop, "relay", side_effect=error("fixture detail")), \
                        patch.object(direct.desktop, "timed_status") as timed:
                    with self.assertRaises(error):
                        direct.ingress(Path("/session"), self.CONFIG, Mock(), Mock())
                self.assertEqual(timed.call_args.args[:2], ("DIRECT_TRANSPORT_EXIT", category))
                listener.__exit__.assert_called_once()
                client.__exit__.assert_called_once()

    def test_accept_deadline_and_stop_close_listener_and_pending_client(self):
        listener, accepted = MagicMock(), MagicMock()
        listener.__enter__.return_value = listener
        with patch.object(direct.desktop, "status"):
            with self.assertRaises(TimeoutError):
                direct.accept_approved(listener, self.CONFIG, time.monotonic() - 1, Mock())
        listener.accept.assert_not_called()
        accepted.getsockname.return_value = self.CONFIG.endpoint
        listener.accept.return_value = (accepted, (self.CONFIG.client_ip, 12345))
        check = Mock(side_effect=[None, None, direct.Stopped()])
        with patch.object(direct.socket, "socket", return_value=listener), \
                patch.object(direct.desktop, "status"), patch.object(direct.desktop, "relay") as relay, \
                patch.object(direct, "set_state"):
            with self.assertRaises(direct.Stopped):
                direct.ingress(Path("/session"), self.CONFIG, Mock(), check)
        accepted.close.assert_called_once()
        listener.__exit__.assert_called_once()
        relay.assert_not_called()

    def test_bind_failure_never_admits_or_relays(self):
        listener = MagicMock()
        listener.__enter__.return_value = listener
        listener.bind.side_effect = OSError("fixture bind failure")
        with patch.object(direct.socket, "socket", return_value=listener), \
                patch.object(direct.desktop, "status") as status, patch.object(direct.desktop, "relay") as relay:
            with self.assertRaises(OSError):
                direct.ingress(Path("/session"), self.CONFIG, Mock(), Mock())
        listener.listen.assert_not_called()
        listener.accept.assert_not_called()
        listener.__exit__.assert_called_once()
        status.assert_called_once_with("DIRECT_LISTENER", "CLOSED")
        relay.assert_not_called()

    def test_duplex_relay_drains_server_output_after_client_half_close(self):
        upstream = Mock()
        upstream.send.return_value = 3
        upstream.recv.side_effect = [b"\x00\xffz", b""]
        fd = 19
        ready = [([fd], [], []), ([], [upstream], []), ([fd, upstream], [], []),
                 ([], [fd], []), ([], [fd], []), ([upstream], [], [])]
        with patch.object(direct.desktop.select, "select", side_effect=ready), \
                patch.object(direct.desktop.os, "set_blocking"), \
                patch.object(direct.desktop.os, "read", side_effect=[b"abc", b""]), \
                patch.object(direct.desktop.os, "write", side_effect=[1, 2]) as output:
            direct.desktop.relay(upstream, fd, fd, time.monotonic() + 1, Mock())
        upstream.send.assert_called_once_with(b"abc")
        upstream.shutdown.assert_called_once_with(direct.socket.SHUT_WR)
        self.assertEqual([entry.args for entry in output.call_args_list], [(fd, b"\x00\xffz"), (fd, b"\xffz")])

    def test_private_protocol_has_no_host_socket_and_gates_ingress_on_readiness(self):
        build, secrets_dir = Path("/build"), Path("/session")
        frame, inputs, upstream, child, graphics, protocol = (MagicMock() for _ in range(6))
        frame.fileno.return_value, inputs.fileno.return_value = 9, 10
        graphics.poll.return_value = protocol.poll.return_value = None
        graphics.returncode = protocol.returncode = 0

        @contextmanager
        def owned_process(args, *, pass_fds, stdin, stdout, cleanup_stage, cleanup_stream):
            self.assertIn("--unshare-net", args)
            self.assertIn("--clearenv", args)
            self.assertIn("--protocol-direct-worker", args)
            setting = args.index("OE_LAB_CREDENTIAL_DOMAIN")
            self.assertEqual(args[setting-1:setting+2], ["--setenv", "OE_LAB_CREDENTIAL_DOMAIN", "WIN-LAB"])
            self.assertIn(str(build / "server"), args)
            self.assertIn(str(secrets_dir / "token"), args)
            self.assertEqual(pass_fds, (9, 10))
            self.assertIs(stdin, child)
            self.assertIs(stdout, child)
            self.assertEqual(cleanup_stage, "desktop_protocol_exit")
            self.assertIs(cleanup_stream, direct.sys.stderr)
            yield protocol

        with patch.object(direct.socket, "socketpair", return_value=(upstream, child)), \
                patch.object(direct.desktop, "graphics_context", return_value={"owned_process": owned_process}), \
                patch.object(direct.desktop, "wait_ready", side_effect=[TimeoutError(), None]) as ready, \
                patch.object(direct, "ingress") as ingress, patch.object(direct.desktop, "status") as evidence, \
                patch.object(direct.desktop, "timed_status"):
            with self.assertRaises(TimeoutError):
                direct.run_private_protocol(secrets_dir, build, self.CONFIG, graphics, frame, inputs, Mock())
            ingress.assert_not_called()
            self.assertEqual([call.args for call in evidence.call_args_list], [
                ("DESKTOP_STAGE", "PROTOCOL_STARTUP"), ("DIRECT_WORKERS", "REAPED"),
            ])
            evidence.reset_mock()
            direct.run_private_protocol(secrets_dir, build, self.CONFIG, graphics, frame, inputs, Mock())
            ingress.assert_called_once()
            self.assertEqual([call.args for call in evidence.call_args_list], [
                ("DESKTOP_STAGE", "PROTOCOL_STARTUP"), ("DIRECT_PROTOCOL", "CONFIGURED_FOR_TLS_AND_CREDSSP"),
                ("DIRECT_WORKERS", "REAPED"),
            ])
        self.assertEqual(ready.call_args.args[:2], (protocol, (upstream,)))
        self.assertEqual(upstream.close.call_count, 2)
        self.assertEqual(protocol.wait.call_count, 2)
        self.assertEqual(graphics.wait.call_count, 2)

    def test_incomplete_connection_drains_then_reaps_all_workers(self):
        frame, inputs, upstream, child, graphics, protocol = (MagicMock() for _ in range(6))
        graphics.poll.return_value = protocol.poll.return_value = None
        graphics.returncode = protocol.returncode = None
        events = []
        upstream.close.side_effect = lambda: events.append("upstream closed")
        protocol.wait.side_effect = lambda **_: events.append("protocol waited")
        graphics.wait.side_effect = lambda **_: events.append("graphics waited")

        @contextmanager
        def owned_process(*_args, **_kwargs):
            yield protocol
            events.append("protocol reaped")

        def simulated_ingress(_directory, _config, _upstream, check, *, admission_check):
            admission_check()
            protocol.poll.return_value = protocol.returncode = 1
            check()
            events.append("last protocol output drained")
            graphics.returncode = 0

        with patch.object(direct.socket, "socketpair", return_value=(upstream, child)), \
                patch.object(direct.desktop, "graphics_context", return_value={"owned_process": owned_process}), \
                patch.object(direct.desktop, "wait_ready"), patch.object(direct, "ingress", simulated_ingress), \
                redirect_stderr(io.StringIO()) as evidence:
            with self.assertRaisesRegex(RuntimeError, "complete disconnect"):
                direct.run_private_protocol(Path("/session"), Path("/build"), self.CONFIG,
                                            graphics, frame, inputs, Mock())
        self.assertEqual(events, ["last protocol output drained", "upstream closed", "protocol waited",
                                  "protocol reaped", "graphics waited"])
        self.assertIn("DIRECT_WORKERS=REAPED", evidence.getvalue())
        self.assertIn("DIRECT_SESSION_RESULT=INCOMPLETE", evidence.getvalue())


if __name__ == "__main__":
    unittest.main()
