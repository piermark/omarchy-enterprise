# SPDX-License-Identifier: MIT
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from oe import hypr_rdp, rdp_acceptance, rdp_tls, remote_desktop


TLS = {"fqdn": "rdp.example.test", "hostname": "lab-rdp", "ip_sans": ["192.0.2.34"]}
POLICY = {"version": 2, "mode": "strict", "backend": "hypr-rdp", "port": 13389,
          "listen": "192.168.10.2", "sources": ["192.168.10.3/32"], "workstation": {"tls": TLS}}


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.policy = self.root / "policy.json"
        self.policy.write_text(json.dumps(POLICY), encoding="utf-8")
        self.directory = self.root / "tls"
        self.directory.mkdir(mode=0o700)
        self.store = rdp_tls.CertificateStore(self.directory, rdp_tls.Identity(**TLS))
        self.argv = ["--policy", str(self.policy), "--tls-directory", str(self.directory),
                     "--reference-source", str(self.root), "--executable", str(self.root / "hypr-rdp")]

    def run_preflight(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(rdp_acceptance.main(self.argv + list(args)), 1)
        return json.loads(output.getvalue())

    def test_prepare_provides_the_real_cert_and_key_options_and_retains_identity(self):
        self.assertEqual(remote_desktop.deployment_plan(POLICY, tls_directory=self.directory)
                         ["workstation"]["tls"]["readiness"]["state"], "MISSING")
        result = self.run_preflight("--prepare-tls")
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["checks"]["tls"]["status"], "PASS_OFFLINE")
        self.assertEqual(result["checks"]["client_trust_prerequisite"]["status"], "BLOCKED")
        self.assertFalse(result["listener_started"])
        plan = remote_desktop.deployment_plan(POLICY, tls_directory=self.directory)
        options = plan["hypr_rdp"]["upstream_options"]
        self.assertEqual(options["cert"], str(self.store.bundle))
        self.assertEqual(options["key"], str(self.store.bundle))
        self.assertEqual(plan["hypr_rdp"]["tls_leaf_sha256"], result["tls"]["leaf_sha256"])
        self.assertEqual(plan["certificate_references"], "CONFIGURED")
        self.assertEqual(plan["status"], "BLOCKED")
        self.assertEqual(plan["workstation"]["tls"]["client_trust"], "UNVERIFIED")
        self.assertEqual(stat.S_IMODE(self.store.bundle.stat().st_mode), 0o600)
        generation = self.store.bundle.stat().st_ino
        self.assertEqual(self.run_preflight("--prepare-tls")["tls"], result["tls"])
        self.assertEqual(self.store.bundle.stat().st_ino, generation)
        san = rdp_tls._openssl("x509", "-in", str(self.store.bundle), "-noout", "-ext", "subjectAltName")
        self.assertIn(b"DNS:lab-rdp, DNS:rdp.example.test, IP Address:192.0.2.34", san)

    def test_explicit_anchor_approval_matches_exact_certificate_and_never_claims_windows_trust(self):
        self.store.prepare()
        leaf = self.root / "leaf.pem"
        leaf.write_bytes(rdp_tls._openssl("x509", "-in", str(self.store.bundle)))
        fingerprint = self.store.deployment_material()["leaf_sha256"]
        options = ("--trust-anchors", str(leaf), "--client-trust-leaf-sha256")
        self.assertEqual(self.run_preflight(*options, "a" * 64)["checks"]["client_trust_prerequisite"]["status"], "BLOCKED")
        good = self.run_preflight(*options, fingerprint)
        self.assertEqual(good["checks"]["client_trust_prerequisite"]["status"], "PASS_OFFLINE")
        self.assertEqual(good["checks"]["windows_peer_trust"]["status"], "OPERATOR_REQUIRED")
        self.assertEqual(good["tls"]["client_trust"], "UNVERIFIED")
        self.assertEqual(good["live_mstsc"], "NOT_TESTED")
        leaf.write_bytes(b"not a certificate\n")
        bad = self.run_preflight(*options, fingerprint)
        self.assertEqual(bad["tls"]["explicit_anchor_check"], "FAIL")
        self.assertEqual(bad["checks"]["client_trust_prerequisite"]["status"], "BLOCKED")

    def test_enterprise_provisioning_needs_renewal_before_use(self):
        policy = POLICY | {"workstation": {"tls": TLS | {"mode": "enterprise-pki"}}}
        self.policy.write_text(json.dumps(policy), encoding="utf-8")
        ca = self.root / "root.pem"
        ca_key = self.root / "root-key.pem"
        cert = self.root / "cert.pem"
        csr = self.root / "cert.csr"
        key = self.root / "key.pem"
        extensions = self.root / "extensions.cnf"
        extensions.write_text("subjectAltName=DNS:lab-rdp,DNS:rdp.example.test,IP:192.0.2.34\n"
                              "basicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n", encoding="ascii")
        rdp_tls._openssl("req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "365",
                         "-subj", "/CN=Test CA", "-keyout", str(ca_key), "-out", str(ca))
        rdp_tls._openssl("req", "-new", "-newkey", "rsa:2048", "-noenc", "-subj", "/CN=lab-rdp",
                         "-keyout", str(key), "-out", str(csr))
        args = ("--prepare-tls", "--certificate", str(cert), "--key", str(key), "--trust-anchors", str(ca))
        for days, state in (("1", "RENEWAL_DUE"), ("65", "READY")):
            rdp_tls._openssl("x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key), "-days", days,
                             "-set_serial", days, "-extfile", str(extensions), "-out", str(cert))
            result = self.run_preflight(*args)
            self.assertEqual(result["tls"]["state"], state)
        self.assertEqual(result["tls"]["explicit_anchor_check"], "PASS_OFFLINE")
        self.assertEqual(result["tls"]["client_trust"], "UNVERIFIED")
        self.assertGreater(datetime.fromisoformat(result["tls"]["expires_at"]),
                           datetime.now(timezone.utc) + timedelta(days=30))
        self.assertEqual(hypr_rdp.deployment_tls(self.store, trust_anchors=ca)["state"], "MISSING")

    def test_source_file_hash_detects_an_unreported_edit(self):
        source = self.root / "tracked"
        source.write_bytes(b"intact\n")
        expected = hashlib.sha1(b"blob 7\0intact\n", usedforsecurity=False).hexdigest().encode("ascii")
        tree = b"100644 blob " + expected + b"\ttracked\0"
        commands = [os.fsencode(self.root) + b"\n", hypr_rdp.UPSTREAM_REVISION.encode(), tree, b"", b""]
        with patch.object(rdp_acceptance, "_git", side_effect=commands):
            rdp_acceptance.verify_source(self.root)
        source.write_bytes(b"edited\n")
        with (patch.object(rdp_acceptance, "_git", side_effect=commands),
              self.assertRaisesRegex(ValueError, "source bytes differ")):
            rdp_acceptance.verify_source(self.root)

    def test_exact_executable_digest_mode_and_identity(self):
        binary = self.root / "hypr-rdp"
        binary.write_bytes(b"fixture")
        binary.chmod(0o700)
        with patch.object(rdp_acceptance, "REFERENCE_SHA256", hashlib.sha256(b"fixture").hexdigest()):
            rdp_acceptance.verify_executable(binary)
            alias = self.root / "alias"
            alias.symlink_to(binary)
            with self.assertRaises(ValueError):
                rdp_acceptance.verify_executable(alias)
            binary.chmod(0o755)
            binary.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                rdp_acceptance.verify_executable(binary)
            binary.chmod(0o777)
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                rdp_acceptance.verify_executable(binary)

    def test_lab_gates_and_secret_redaction(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(rdp_acceptance.main([]), 1)
        self.assertEqual(json.loads(output.getvalue())["missing_arguments"],
                         ["--policy", "--tls-directory", "--reference-source", "--executable"])
        secret = self.root / "synthetic-password"
        secret.write_text("3a" * 32 + "\n", encoding="ascii")
        secret.chmod(0o600)
        args = ("--password-file", str(secret), "--approve-listener", "192.168.10.2", "--client-ip", "192.168.10.3",
                "--confirm-source-isolation", "--confirm-supervision")
        result = self.run_preflight(*args)
        checks = result["checks"]
        for name in ("listener", "port", "synthetic_credentials", "nla_configuration"):
            self.assertEqual(checks[name]["status"], "PASS_OFFLINE")
        for name in ("seat_owner", "credssp_policy", "clipboard", "tls"):
            self.assertEqual(checks[name]["status"], "BLOCKED")
        self.assertNotIn(secret.read_text().strip(), json.dumps(result))
        self.assertNotIn(str(secret), json.dumps(result))
        self.assertNotIn(TLS["fqdn"], json.dumps(result))
        secret.chmod(0o644)
        self.policy.write_text(json.dumps(POLICY | {"port": 3389}), encoding="utf-8")
        checks = self.run_preflight(*args, "--client-ip", "192.168.10.4")["checks"]
        for name in ("listener", "port", "synthetic_credentials", "nla_configuration"):
            self.assertEqual(checks[name]["status"], "BLOCKED")

    def test_dedicated_seat_is_an_explicit_same_owner_check(self):
        runtime = self.root / "runtime"
        hypr = runtime / "hypr" / "lab-instance"
        hypr.mkdir(parents=True, mode=0o700)
        runtime.chmod(0o700)
        lstat = Path.lstat

        def metadata(path):
            if path in (hypr / ".socket.sock", runtime / "wayland-lab"):
                return SimpleNamespace(st_mode=stat.S_IFSOCK | 0o700, st_uid=os.geteuid())
            return lstat(path)

        args = ("--seat-runtime", str(runtime), "--seat-instance", "lab-instance", "--wayland-display", "wayland-lab")
        with patch.object(Path, "lstat", metadata):
            self.assertEqual(self.run_preflight(*args)["checks"]["seat_owner"]["status"], "BLOCKED")
            result = self.run_preflight(*args, "--confirm-dedicated-seat")
            self.assertEqual(result["checks"]["seat_owner"]["status"], "PASS_OFFLINE")
            self.assertEqual(result["checks"]["seat_isolation"]["status"], "OPERATOR_REQUIRED")

    def test_permission_denial_stops_other_preflight_actions(self):
        with (patch.object(rdp_acceptance, "verify_source", side_effect=PermissionError("private path")),
              patch.object(rdp_acceptance, "verify_executable") as executable):
            self.assertEqual(self.run_preflight("--prepare-tls"), {
                "status": "BLOCKED", "listener_started": False,
                "detail": "Permission or isolation denied; stop the preflight",
            })
        executable.assert_not_called()
        self.assertFalse(self.store.bundle.exists())
