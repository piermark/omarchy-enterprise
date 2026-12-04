# SPDX-License-Identifier: MIT
from datetime import datetime, timedelta, timezone
from pathlib import Path
import ssl
import stat
import tempfile
import unittest
from unittest.mock import patch

from oe import rdp_tls


class CertificateLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp)
        self.identity = rdp_tls.Identity("seat.example.test", "workstation", ("192.0.2.9", "2001:db8::9"))
        self.store = rdp_tls.CertificateStore(self.root, self.identity)

    def test_create_permissions_identity_and_renewal_plan(self):
        self.assertEqual(self.store.plan(), rdp_tls.Readiness("MISSING", "generate"))
        result = self.store.prepare()
        self.assertEqual((result.state, result.client_trust), ("READY", "UNVERIFIED"))
        self.assertEqual(stat.S_IMODE(self.store.bundle.stat().st_mode), 0o600)
        previous = self.store.bundle.stat().st_ino
        self.assertEqual(self.store.prepare(), result)
        self.assertEqual(self.store.bundle.stat().st_ino, previous)
        expiry = datetime.fromisoformat(result.expires_at)
        due = self.store.plan(now=expiry - timedelta(days=30))
        self.assertEqual((due.state, due.action, due.material_ready), ("RENEWAL_DUE", "generate", True))
        self.assertEqual(self.store.plan(now=expiry).state, "EXPIRED")
        self.assertEqual(self.store.plan(now=expiry - timedelta(days=91)).state, "NOT_YET_VALID")
        self.assertEqual(rdp_tls.CertificateStore(self.root, rdp_tls.Identity("other.example.test")).plan().state,
                         "INVALID")

    def test_atomic_renewal_and_write_failure_leave_previous_bundle(self):
        self.store.prepare()
        before = self.store.bundle.read_bytes()
        prior_context = self.store.server_context()
        previous_leaf = rdp_tls._openssl("x509", "-in", str(self.store.bundle)).decode("ascii")
        due = rdp_tls.Readiness("RENEWAL_DUE", "generate", True)
        with patch.object(self.store, "_plan", return_value=due):
            with patch.object(rdp_tls.os, "replace", side_effect=OSError("interrupted publication")):
                with self.assertRaises(OSError):
                    self.store.prepare()
            self.assertEqual(self.store.bundle.read_bytes(), before)
            self.assertEqual(list(self.root.iterdir()), [self.store.bundle])
            self.assertTrue(self.store.prepare().material_ready)
        self.assertNotEqual(self.store.bundle.read_bytes(), before)
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.load_verify_locations(cadata=previous_leaf)
        self.exchange(prior_context, client, "seat.example.test")
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.exchange(self.store.server_context(), client, "seat.example.test")

    def test_provisioned_ca_chain_and_wrong_key_preserves_active_material(self):
        ca, ca_key, cert, key = [self.root / name for name in ("ca.pem", "ca-key.pem", "leaf.pem", "leaf-key.pem")]
        rdp_tls._openssl("req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "90",
                         "-subj", "/CN=fixture-ca", "-addext", "basicConstraints=critical,CA:TRUE",
                         "-keyout", str(ca_key), "-out", str(ca))
        extensions = self.root / "leaf.ext"
        extensions.write_text(
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
            "subjectAltName=DNS:workstation,DNS:seat.example.test,IP:192.0.2.9,IP:2001:db8::9\n", encoding="ascii")
        csr = self.root / "leaf.csr"
        rdp_tls._openssl("req", "-new", "-newkey", "rsa:2048", "-noenc", "-subj", "/CN=workstation",
                         "-keyout", str(key), "-out", str(csr))
        rdp_tls._openssl("x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
                         "-set_serial", "1", "-days", "90", "-extfile", str(extensions), "-out", str(cert))
        external = rdp_tls.CertificateStore(self.root, self.identity, mode="enterprise-pki")
        self.assertEqual(external.plan().action, "provision")
        result = external.prepare(certificate=cert, key=key)
        self.assertEqual(result.client_trust, "UNVERIFIED")
        before = external.bundle.read_bytes()
        with self.assertRaises(rdp_tls.MaterialError):
            external.prepare(certificate=cert, key=ca_key)
        self.assertEqual(external.bundle.read_bytes(), before)
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.load_verify_locations(cafile=str(ca))
        self.assertGreaterEqual(external.server_context().minimum_version, ssl.TLSVersion.TLSv1_2)
        for name in ("workstation", "seat.example.test", "192.0.2.9", "2001:db8::9"):
            self.exchange(external.server_context(), client, name)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.exchange(external.server_context(), client, "wrong.example.test")

    def test_generated_certificate_requires_explicit_client_trust(self):
        self.store.prepare()
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.exchange(self.store.server_context(), client, "seat.example.test")
        leaf = rdp_tls._openssl("x509", "-in", str(self.store.bundle)).decode("ascii")
        client.load_verify_locations(cadata=leaf)
        self.exchange(self.store.server_context(), client, "seat.example.test")

    @staticmethod
    def exchange(server_ctx, client_ctx, name):
        client_rx, client_tx, server_rx, server_tx = (ssl.MemoryBIO() for _ in range(4))
        client = client_ctx.wrap_bio(client_rx, client_tx, server_hostname=name)
        server = server_ctx.wrap_bio(server_rx, server_tx, server_side=True)
        for _ in range(12):
            completed = 0
            for peer, tx, other_rx in ((client, client_tx, server_rx), (server, server_tx, client_rx)):
                try:
                    peer.do_handshake()
                    completed += 1
                except ssl.SSLWantReadError:
                    pass
                if tx.pending:
                    other_rx.write(tx.read())
            if completed == 2:
                return
        raise AssertionError("TLS memory handshake did not finish")

    def test_unsafe_permissions_symlinks_and_key_material_are_rejected(self):
        self.store.prepare()
        self.store.bundle.chmod(0o644)
        self.assertEqual(self.store.plan().state, "UNSAFE")
        with self.assertRaises(rdp_tls.MaterialError):
            self.store.server_context()
        target = self.root / "original.pem"
        self.store.bundle.rename(target)
        self.store.bundle.symlink_to(target)
        self.assertEqual(self.store.plan().state, "UNSAFE")
        with self.assertRaises(rdp_tls.MaterialError):
            self.store.prepare()
        self.assertTrue(self.store.bundle.is_symlink())
        self.root.chmod(0o750)
        with self.assertRaises(rdp_tls.MaterialError):
            self.store.plan()

    def test_identity_validation(self):
        for name in ("foo", "a..test", "*.test", "192.0.2.1", "test.example.test\nIP:192.0.2.1"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                rdp_tls.Identity(name)
        for addresses in (("::",), ("224.0.0.1",), ("fe80::1%test",), ("::1", "0:0:0::1")):
            with self.subTest(addresses=addresses), self.assertRaises(ValueError):
                rdp_tls.Identity("seat.example.test", ip_sans=addresses)
        self.assertEqual(rdp_tls.Identity("SEAT.example.TEST").hostname, "seat")

    def test_external_extra_sans_must_be_explicitly_approved(self):
        self.store.prepare()
        leaf = self.root / "leaf.pem"
        key = self.root / "key.pem"
        leaf.write_bytes(rdp_tls._openssl("x509", "-in", str(self.store.bundle)))
        key.write_bytes(self.store.bundle.read_bytes().split(b"-----END CERTIFICATE-----\n", 1)[1])
        key.chmod(0o600)
        external = rdp_tls.CertificateStore(self.root, rdp_tls.Identity("seat.example.test", "workstation"),
                                            mode="enterprise-pki")
        with self.assertRaises(rdp_tls.MaterialError):
            external.prepare(certificate=leaf, key=key)
        self.assertFalse(external.bundle.exists())
