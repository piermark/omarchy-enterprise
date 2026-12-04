# SPDX-License-Identifier: MIT
"""Regression checks for the nondeploying engineering entry point."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ENGINEERING = ROOT / "tools/rdp-engineering.sh"

sys.path.insert(0, str(ROOT))
try:
    from oe.rdp_qualification import assess_domain_metadata
finally:
    sys.path.pop(0)


def domain_fixture():
    return {
        "schema": 1,
        "domain_membership": True,
        "short_name": "Fixture-Workstation",
        "fqdn": "Fixture-Workstation.example.test.",
        "directory_fqdn": "fixture-workstation.example.test",
        "endpoint_addresses": ["192.0.2.11", "2001:db8::11"],
        "short_dns": ["192.0.2.11"],
        "fqdn_dns": ["192.0.2.11", "2001:db8::11"],
        "expected_spn_owner": "approved-owner",
        "spn_owners": {"TERMSRV/FIXTURE-WORKSTATION": ["approved-owner"],
                       "TERMSRV/fixture-workstation.example.test": ["approved-owner"]},
        "time_synchronized": True,
        "kdc_discovery": True,
        "sssd_identity_mapping": True,
        "rdp_authorization_policy": True,
    }


class DomainMetadataTests(unittest.TestCase):
    def test_exact_spn_ownership_and_dns_consistency(self):
        report = assess_domain_metadata(domain_fixture())
        self.assertEqual(report["status"], "PASS_OFFLINE")
        self.assertEqual(set(report["checks"].values()), {"PASS_OFFLINE"})

    def test_missing_duplicate_and_conflicting_service_identity(self):
        document = domain_fixture()
        spn = "TERMSRV/fixture-workstation.example.test"
        for owners, state in (([], "MISSING"), (["other-owner"], "CONFLICT"),
                              (["approved-owner", "other-owner"], "DUPLICATE")):
            with self.subTest(state=state):
                document["spn_owners"][spn] = owners
                report = assess_domain_metadata(document)
                self.assertEqual(report["checks"]["fqdn_spn"], "FAIL")
                self.assertEqual(report["spn_findings"]["fqdn_spn"], state)
                self.assertEqual(report["status"], "FAIL")

    def test_hostname_dns_and_attestation_failures_are_independent(self):
        report = assess_domain_metadata(domain_fixture() | {
            "short_name": "fixture-workstation", "directory_fqdn": "another.example.test",
            "fqdn_dns": ["2001:db8::11", "192.0.2.12"], "time_synchronized": False,
            "sssd_identity_mapping": None, "short_dns": [],
        })
        checks = report["checks"]
        self.assertEqual(report["status"], "FAIL")
        for field in ("hostname_consistency", "short_dns", "fqdn_dns", "time_synchronized"):
            self.assertEqual(checks[field], "FAIL")
        self.assertEqual(checks["sssd_identity_mapping"], "OPERATOR_REQUIRED")
        self.assertEqual(checks["kdc_discovery"], "PASS_OFFLINE")

    def test_unknown_evidence_and_unexpected_fields_fail_closed(self):
        self.assertEqual(assess_domain_metadata({"schema": 1})["status"], "OPERATOR_REQUIRED")
        duplicate = domain_fixture()["spn_owners"] | {"termsrv/fixture-workstation": ["approved-owner"]}
        for invalid in ({"schema": True}, {"time_synchronized": 1}, {"password": "synthetic"},
                        {"endpoint_addresses": ["::1"]}, {"fqdn": "fixture..example.test"},
                        {"spn_owners": {"HOST/fixture-workstation": []}}, {"spn_owners": duplicate}):
            with self.subTest(field=next(iter(invalid))), self.assertRaises(ValueError):
                assess_domain_metadata(domain_fixture() | invalid)


class EngineeringTests(unittest.TestCase):
    def run_engineering(self, *args, data=None):
        stdin = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
        return subprocess.run([str(ENGINEERING), *args], cwd=ROOT, **stdin,
                              capture_output=True, timeout=30, text=True)

    def test_domain_workflow_records_redacted_evidence_and_cannot_activate(self):
        with tempfile.TemporaryDirectory() as work:
            args = ["--run-dir", work]
            initial = self.run_engineering("--mode", "reference", "--domain-readiness", *args)
            self.assertEqual(initial.returncode, 1, initial.stderr)
            self.assertIn("domain-regressions PASS_SYNTHETIC", initial.stdout)
            path = Path(work) / "checkpoint.json"
            first = json.loads(path.read_bytes())
            self.assertEqual(first["attempts"][-1]["domain_metadata"]["status"], "OPERATOR_REQUIRED")

            resume = ["--resume", "--domain-metadata-stdin", *args]
            checked = self.run_engineering(*resume, data=json.dumps(domain_fixture()))
            self.assertEqual(checked.returncode, 1, checked.stderr)
            self.assertIn("domain-readiness BLOCKED", checked.stdout)
            original = path.read_text()
            record = json.loads(original)
            self.assertEqual(record["attempts"][:-1], first["attempts"])
            evidence = record["attempts"][-1]
            self.assertEqual(evidence["domain_metadata"]["status"], "PASS_OFFLINE")
            self.assertEqual(evidence["candidate_review"]["status"], "BLOCKED")
            self.assertEqual(evidence["kerberos_service_authentication"], "NOT_TESTED")
            self.assertEqual(evidence["active_directory"], "BLOCKED")
            self.assertEqual(evidence["standalone"], "BLOCKED")
            for private in ("fixture-workstation", "approved-owner", "192.0.2.11", "2001:db8::11"):
                self.assertNotIn(private, original.lower())
            rejected = self.run_engineering("--mode", "supervised", "--supervised-trial", *args)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(path.read_text(), original)

            rejected = self.run_engineering(*resume, data='{"schema":1,"schema":1}')
            self.assertEqual(rejected.returncode, 1)
            self.assertEqual(json.loads(path.read_bytes())["attempts"][-1]["domain_metadata"]["status"], "FAIL")

    def test_preflight_resume_preserves_completed_checkpoint(self):
        with tempfile.TemporaryDirectory() as work:
            args = ["--run-dir", work]
            first = self.run_engineering("--preflight", *args)
            self.assertEqual(first.returncode, 0, first.stderr)
            path = Path(work) / "checkpoint.json"
            original = path.read_bytes()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(original)["attempts"][0]["status"], "PASS_OFFLINE")
            self.assertEqual(self.run_engineering("--resume", *args).returncode, 0)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(json.loads(self.run_engineering("--report", *args).stdout), json.loads(original))

    def test_refuses_linked_checkpoint_and_insecure_result_directory(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            outside = directory / "other.json"
            outside.write_text("{}")
            (directory / "checkpoint.json").symlink_to(outside)
            self.assertNotEqual(self.run_engineering("--preflight", "--run-dir", work).returncode, 0)
            self.assertEqual(outside.read_text(), "{}")
            os.chmod(directory, 0o755)
            self.assertNotEqual(self.run_engineering("--preflight", "--run-dir", work).returncode, 0)

    def test_namespace_rejection_is_a_blocker(self):
        engineering = runpy.run_path(str(ROOT / "tools/rdp-engineering.py"))
        for output in ("bwrap: Failed: Operation not permitted\n", "BUBBLEWRAP_DESCRIPTOR_PROBE=DENIED\n"):
            rejected = subprocess.CompletedProcess(["bash"], 1, output)
            result = engineering["guarded_result"](rejected, "PASS_BUILD")
            self.assertEqual(result["status"], "BLOCKED")
            self.assertEqual(result["exit_code"], 1)
            self.assertTrue(result["sandbox_denied"])

    def test_candidate_preparation_preserves_the_default_pin(self):
        pins = ROOT / "experiments/native-rdp/dependency-pins.json"
        original_pins = pins.read_bytes()
        config = json.loads(original_pins)
        with tempfile.TemporaryDirectory() as work:
            args = ["--run-dir", work]
            started = self.run_engineering("--prepare-candidate", *args)
            self.assertEqual(started.returncode, 0, started.stderr)
            path = Path(work) / "checkpoint.json"
            original = path.read_bytes()
            candidate = json.loads(original)
            self.assertEqual(candidate["workflow"], "candidate")
            self.assertEqual(candidate["dependency_revision"], config["pins"][config["default"]]["revision"])
            self.assertEqual(candidate["attempts"][0]["candidate"]["revision"], candidate["candidate_revision"])
            self.assertNotEqual(self.run_engineering("--mode", "reference", "--build", *args).returncode, 0)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(pins.read_bytes(), original_pins)

    def test_denied_candidate_build_cannot_resume(self):
        with tempfile.TemporaryDirectory() as work:
            args = ["--run-dir", work]
            self.assertEqual(self.run_engineering("--prepare-candidate", *args).returncode, 0)
            path = Path(work) / "checkpoint.json"
            record = json.loads(path.read_bytes())
            record["plan"] = ["candidate-build", "candidate-review"]
            record["plan_mode"] = "reference"
            record["attempts"].append({"stage": "candidate-build", "mode": "reference",
                                       "status": "BLOCKED", "sandbox_denied": True})
            path.write_text(json.dumps(record))
            original = path.read_bytes()
            resumed = self.run_engineering("--resume", *args)
            self.assertNotEqual(resumed.returncode, 0)
            self.assertIn("isolation denial", resumed.stderr)
            self.assertEqual(path.read_bytes(), original)

    def test_candidate_build_requires_upstream_and_application_evidence(self):
        engineering = runpy.run_path(str(ROOT / "tools/rdp-engineering.py"))
        build = engineering["build"]
        revision = engineering["pins"]()["pins"]["candidate"]["revision"]
        output = ("test result: ok. 17 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n"
                  f"IRONRDP_BUILD_REVISION={revision}\nIRONRDP_PROVENANCE_STATUS=PASS\nDESKTOP_BUILD_STATUS=PASS\n")
        with tempfile.TemporaryDirectory() as work, patch.dict(build.__globals__, {
            "command": lambda *args, **kwargs: subprocess.CompletedProcess([], 0, output),
            "integrity": lambda: True,
        }):
            evidence = build(Path(work), candidate=True)
            self.assertEqual(evidence["status"], "FAIL")
            self.assertEqual(evidence["dependency_revision"], revision)
            self.assertNotIn("artifacts", evidence)

    def test_candidate_trial_rechecks_review_and_current_artifacts(self):
        engineering = runpy.run_path(str(ROOT / "tools/rdp-engineering.py"))
        current_build = engineering["current_build"]
        plan = list(engineering["CANDIDATE_PLAN"])
        prepared = engineering["prepare_candidate"]()
        revision = prepared["candidate"]["revision"]
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            build_dir = directory / "candidate-build-test"
            build_dir.mkdir(mode=0o700)
            artifacts = {}
            for name in engineering["BUILD_ARTIFACTS"]:
                path = build_dir / name
                path.write_bytes(b"synthetic build evidence")
                path.chmod(0o500)
                artifacts[name] = engineering["digest"](path)
            inventory = build_dir / "license-closure.tsv"
            inventory.touch(mode=0o600)
            build = {
                "status": "PASS_BUILD", "dependency_revision": revision,
                "artifacts": artifacts, "build_directory": str(build_dir),
                "license_inventory_sha256": engineering["digest"](inventory),
            }
            review = {"status": "PASS_OFFLINE"}
            attempts = [
                evidence | {"stage": stage, "mode": "reference"}
                for stage, evidence in zip(plan, (review, prepared, review, build, review), strict=True)
            ]
            record = {"source_digest": engineering["source_digest"](), "workflow": "candidate",
                      "candidate_revision": revision, "attempts": attempts, "plan": plan, "plan_mode": "reference"}
            with self.assertRaisesRegex(ValueError, "restricted to engineering review"):
                current_build(directory, record)
            args = SimpleNamespace(action="supervised-candidate-trial")
            with patch.dict(
                engineering["trial"].__globals__, command=lambda *a, **k: self.fail("trial ran a command")
            ):
                with self.assertRaisesRegex(ValueError, "security review is blocked"):
                    engineering["trial"](directory, record, args)
            with patch.dict(current_build.__globals__, candidate_review=lambda: review):
                self.assertEqual(current_build(directory, record, candidate_trial=True), build_dir)
                with self.assertRaisesRegex(ValueError, "review must pass after"):
                    current_build(directory, record | {"attempts": attempts[:-1]}, candidate_trial=True)
                with self.assertRaisesRegex(ValueError, "isolation denial"):
                    current_build(directory, record | {"attempts": attempts + [{"sandbox_denied": True}]},
                                  candidate_trial=True)
                with self.assertRaisesRegex(ValueError, "current-source"):
                    current_build(directory, record | {"source_digest": "stale"}, candidate_trial=True)
                inventory.write_text("changed")
                with self.assertRaisesRegex(ValueError, "license inventory differs"):
                    current_build(directory, record, candidate_trial=True)

    def test_production_mode_cannot_prepare_or_activate(self):
        with tempfile.TemporaryDirectory() as work:
            result = self.run_engineering("--full", "--mode", "production", "--run-dir", work)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(Path(work).iterdir()), [])
