#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Nondeploying RDP engineering and supervised laboratory trials."""

import argparse
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "experiments/native-rdp"
PYTHON = "/usr/bin/python3"
BUILD_ARTIFACTS = ("server", "capture", "input")
SUCCESS = {"PASS_OFFLINE", "PASS_BUILD", "PASS_SYNTHETIC", "PASS_LIVE"}
STAGES = ("preflight", "build", "test", "qualify", "benchmark")
CANDIDATE_PLAN = ("preflight", "candidate-prepare", "test", "candidate-build", "candidate-review")
DOMAIN_PLAN = ("preflight", "domain-regressions", "domain-readiness")
CANDIDATE_TESTS = ("credssp_authorization_uses_selected_protocol",
                   "credssp_failed_logon_is_reported_as_logon_failure",
                   "credssp_authenticates_ntlm_wrapped_in_spnego",
                   "credssp_failed_spnego_logon_is_reported_as_logon_failure")
UNITTEST = """
import json
import unittest

class CountedResult(unittest.TextTestResult):
    passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1

runner = unittest.TextTestRunner(resultclass=CountedResult)
result = unittest.main(module=None, testRunner=runner, exit=False).result
counts = {name: len(getattr(result, name)) for name in
          ('skipped', 'failures', 'errors', 'expectedFailures', 'unexpectedSuccesses')}
print('OE_TEST_SUMMARY=' + json.dumps({'reported': result.testsRun, 'passed': result.passed,
                                     'counts': counts}))
raise SystemExit(not result.wasSuccessful())
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_digest():
    paths = (ROOT / "SOURCE-SHA256SUMS", NATIVE / "SOURCE-SHA256SUMS",
             ROOT / "tools/rdp-engineering.sh", Path(__file__).resolve())
    return hashlib.sha256("".join(map(digest, paths)).encode("ascii")).hexdigest()


def owned(path, *, directory=False, mode=0o600):
    state = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (path.resolve() != path or state.st_uid != os.getuid() or not kind(state.st_mode)
            or stat.S_IMODE(state.st_mode) != mode or (not directory and state.st_nlink != 1)):
        raise ValueError("Expected an owned, private path")
    return path


def private_directory(path):
    if (not path.is_absolute() or path.is_relative_to(ROOT) or ROOT.is_relative_to(path)):
        raise ValueError("Use an absolute private output directory outside the checkout")
    return owned(path, directory=True, mode=0o700)


@contextmanager
def locked(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def save(directory, fd, record):
    path = directory / "checkpoint.json"
    if path.exists() or path.is_symlink():
        owned(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=directory, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(record, file, indent=2, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            file.close()
            owned(temporary)
            os.replace(temporary, path)
            os.fsync(fd)
        finally:
            temporary.unlink(missing_ok=True)


def command(args, *, cwd=ROOT, timeout=600):
    with subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True,
                          env=os.environ | {"LC_ALL": "C", "RUSTUP_AUTO_INSTALL": "0"}) as proc:
        try:
            output, _ = proc.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
            raise
    return subprocess.CompletedProcess(args, proc.returncode, output)


def result(status, *, code=None, detail=None, **extra):
    return {"status": status, "exit_code": code, "detail": detail, **extra}


def checked(args, *, success="PASS_OFFLINE", detail=None, **kwargs):
    proc = command(args, **kwargs)
    return result(success if proc.returncode == 0 else "FAIL", code=proc.returncode, detail=detail)


def toolchain():
    return {name: command([name, "--version"], timeout=8).stdout.strip() if shutil.which(name) else None
            for name in ("rustc", "cargo", "cc", "bash", PYTHON)}


def integrity():
    for directory in (ROOT, NATIVE):
        if command(["sha256sum", "--check", "--quiet", "SOURCE-SHA256SUMS"], cwd=directory).returncode:
            return False
    return True


def preflight():
    required = ("bash", "git", "sha256sum", PYTHON)
    missing = [name for name in required if not shutil.which(name)]
    if missing:
        return result("BLOCKED", detail="Required existing tools unavailable", blocked_prerequisites=missing)
    if not integrity():
        return result("FAIL", detail="Source manifest verification failed")
    return result("PASS_OFFLINE", code=0, detail="Both source manifests verified", tools=toolchain())


def tests(args, *, cwd=ROOT, success="PASS_OFFLINE"):
    proc = command([PYTHON, "-B", "-c", UNITTEST, *args], cwd=cwd)
    sample = re.search(r"^OE_TEST_SUMMARY=(\{[^\n]+\})$", proc.stdout, re.M)
    if sample is None:
        return result("FAIL", code=proc.returncode, detail="No unittest summary was produced")
    counts = json.loads(sample[1])
    if not counts["reported"]:
        return result("FAIL", code=proc.returncode, detail="Unexpected test selection", reported=0)
    failures = re.findall(r"^(?:FAIL|ERROR): (test_[A-Za-z0-9_]+)", proc.stdout, re.M)
    return result(success if proc.returncode == 0 else "FAIL", code=proc.returncode, **counts,
                  failed_tests=sorted(set(failures)),
                  blocked_prerequisites=["Review skipped cases on the reference host"] if counts["counts"]["skipped"] else [])


def static_checks():
    files = command(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"]).stdout.split("\0")
    checks = {"python": 0, "bash": 0}
    try:
        for name in sorted(set(files)):
            if not name or Path(name).parts[0] in {"reference-import", "docs"}:
                continue
            path = ROOT / name
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix == ".py":
                compile(path.read_bytes(), name, "exec")
                checks["python"] += 1
            elif path.suffix == ".sh":
                if command(["bash", "-n", str(path)]).returncode:
                    return result("FAIL", detail=f"Shell syntax failed in {name}")
                checks["bash"] += 1
    except SyntaxError as error:
        return result("FAIL", detail=f"Python syntax failed at {error.filename}:{error.lineno}")
    diff = checked(["git", "diff", "--check"], detail="Tracked diff whitespace")
    return diff | {"counts": checks}


def native_checks(directory):
    required = ("cc", "pkg-config", "wayland-scanner", "rustc", "timeout")
    missing = [name for name in required if not shutil.which(name)]
    for expression in ("freerdp3 = 3.32.2", "winpr3 = 3.32.2", "openssl", "wayland-client",
                       "wayland-protocols", "xkbcommon", "gbm", "egl >= 1.5", "glesv2", "libdrm"):
        if shutil.which("pkg-config") and command(["pkg-config", "--exists", expression]).returncode:
            missing.append(expression)
    if missing:
        return result("BLOCKED", blocked_prerequisites=missing)
    if not command(["rustc", "--version"]).stdout.startswith("rustc 1.94.1 "):
        return result("BLOCKED", blocked_prerequisites=["Select the existing Rust 1.94.1 toolchain"])

    def flags(*packages):
        return shlex.split(command(["pkg-config", "--cflags", "--libs", *packages]).stdout)

    with tempfile.TemporaryDirectory(prefix="native-", dir=directory) as work:
        work = Path(work)
        cc = ["cc", "-O2", "-Wall", "-Wextra", "-Werror"]
        commands = [
            ("capture", ["bash", str(NATIVE / "build-capture.sh"), str(work)]),
            ("input and input self-test", ["bash", str(NATIVE / "build-input.sh"), str(work)]),
            ("capture self-test build", [*cc, "-std=gnu11", "-I.", str(NATIVE / "test_capture.c"),
                                         "ext-image-capture-source.c", "ext-image-copy-capture.c",
                                         "ext-foreign-toplevel-list.c", "-o", "test-capture",
                                         *flags("wayland-client", "openssl")]),
            ("capture self-test", ["./test-capture"]),
        ]
        for name in ("client", "test_client"):
            commands.append((name, [*cc, "-std=gnu11", "-Wno-deprecated-declarations", str(NATIVE / f"{name}.c"),
                                   "-o", name, *flags("freerdp3", "winpr3", "openssl")]))
        commands.extend([
            ("client self-test", ["./test_client"]),
            ("render-node fixture", [*cc, "-std=c11", str(ROOT / "tools/render-node-qualification.c"),
                                     "-o", "render-node", *flags("gbm", "egl", "glesv2", "libdrm")]),
            ("standalone Rust frame tests build", ["rustc", "--edition=2024", "--test",
                                                   str(NATIVE / "oe_lab_frame/mod.rs"), "-o", "frame-tests"]),
        ])
        evidence = {}
        for label, args in commands:
            evidence[label] = checked(args, cwd=work, timeout=45)
        frame = command(["./frame-tests"], cwd=work) if evidence[commands[-1][0]]["status"] in SUCCESS else None
        match = re.search(r"(\d+) passed; (\d+) failed", frame.stdout) if frame else None
        evidence["standalone Rust frame tests"] = (
            result("PASS_OFFLINE", code=0, passed=int(match[1]))
            if frame and frame.returncode == 0 and match and int(match[1]) else result("FAIL"))
    return result("PASS_OFFLINE" if all(item["status"] in SUCCESS for item in evidence.values()) else "FAIL",
                  checks=evidence)


def export_check(directory):
    with tempfile.TemporaryDirectory(prefix="export-", dir=directory) as work:
        exported = Path(work) / "omarchy-enterprise"
        proc = command([PYTHON, "-B", "tools/export-phase15.py", work])
        if proc.returncode:
            return result("FAIL", code=proc.returncode, detail="Reviewed source export failed")
        allowlist = set((ROOT / "packaging/phase15-source.txt").read_text().splitlines())
        actual = {str(path.relative_to(exported)) for path in exported.rglob("*") if path.is_file()}
        if (actual != allowlist | {"SOURCE-SHA256SUMS"}
                or digest(exported / "SOURCE-SHA256SUMS") != digest(ROOT / "SOURCE-SHA256SUMS")
                or command(["sha256sum", "--check", "--quiet", "SOURCE-SHA256SUMS"], cwd=exported).returncode):
            return result("FAIL", detail="Export contents differ from the allowlist or source hashes")
        return result("PASS_OFFLINE", code=0, files=len(actual))


def run_tests(directory):
    checks = {
        "general_python": tests(["discover", "-s", "tests"]),
        "native_python": tests(["discover"], cwd=NATIVE),
        "static": static_checks(), "native": native_checks(directory), "export": export_check(directory),
    }
    outcomes = {check["status"] for check in checks.values()}
    status = "FAIL" if "FAIL" in outcomes else "BLOCKED" if "BLOCKED" in outcomes else "PASS_OFFLINE"
    return result(status, checks=checks)


def guarded_result(proc, success):
    if proc.returncode == 0:
        return result(success, code=0)
    if ("BUBBLEWRAP_DESCRIPTOR_PROBE=DENIED" in proc.stdout
            or any(line.startswith("bwrap:") and any(marker in line for marker in
                   ("Operation not permitted", "Permission denied", "No permissions to create"))
                   for line in proc.stdout.splitlines())):
        return result("BLOCKED", code=proc.returncode, detail="Official isolation prerequisite denied",
                      sandbox_denied=True,
                      blocked_prerequisites=["Approved reference host with required namespaces and descriptor handoff"])
    if any(marker in proc.stdout for marker in ("Required existing tool is unavailable",
                                                 "Select a pre-existing Rust and Cargo",
                                                 "Could not resolve host", "failed to get successful HTTP response")):
        return result("BLOCKED", code=proc.returncode, detail="Official build prerequisite unavailable",
                      blocked_prerequisites=["Existing pinned toolchain and approved dependency source access"])
    return result("FAIL", code=proc.returncode, detail="Official command failed. Inspect its foreground diagnostics on the reference host.")


def pins():
    return json.loads((NATIVE / "dependency-pins.json").read_text(encoding="ascii"))


def prepare_candidate():
    config = pins()
    return result("PASS_OFFLINE", code=0, detail="Prepared the explicit candidate configuration",
                  repository=config["repository"], baseline=config["pins"]["baseline"],
                  candidate=config["pins"]["candidate"],
                  provenance_blobs={name: config[name] for name in
                                    ("license_mit_blob", "license_apache_blob", "toolchain_blob")})


def rust_results(output):
    return [int(passed) for passed in re.findall(
        r"^test result: ok\. (\d+) passed; 0 failed; 0 ignored;", output, re.M)]


def build(directory, *, candidate=False):
    build_dir = Path(tempfile.mkdtemp(prefix="candidate-build-" if candidate else "build-", dir=directory))
    config = pins()
    revision = config["pins"]["candidate" if candidate else config["default"]]["revision"]
    action = "--build-candidate" if candidate else "--build-desktop"
    proc = command(["bash", str(NATIVE / "run.sh"), action, str(build_dir)], timeout=1800)
    evidence = guarded_result(proc, "PASS_BUILD")
    evidence.update(build_directory=str(build_dir), dependency_revision=revision)
    if candidate:
        steps = re.findall(r"^CANDIDATE_CHECK=(LICENSE_INVENTORY|UPSTREAM_ACCEPTOR|SYNTHETIC_TRANSPORT)$",
                           proc.stdout, re.M)
        if steps:
            evidence["last_candidate_check"] = steps[-1]
    if evidence["status"] != "PASS_BUILD":
        return evidence
    counts = rust_results(proc.stdout)
    markers = set(proc.stdout.splitlines())
    required = {f"IRONRDP_BUILD_REVISION={revision}", "IRONRDP_PROVENANCE_STATUS=PASS",
                "DESKTOP_BUILD_STATUS=PASS"}
    if not required <= markers or not counts or not counts[0] or not integrity():
        return evidence | result("FAIL", code=1, detail="Official build evidence is incomplete")
    if candidate:
        transport = {"RDP_CASE_WRONG_PIN=PASS", "RDP_CASE_WRONG_IDENTITY=PASS", "RDP_CASE_POSITIVE=PASS",
                     "RDP_PROCESSES_SOCKETS_ARTIFACTS_CLEANUP=PASS", "RDP_NAMESPACE_TEARDOWN=PASS"}
        upstream = sorted({case for case in CANDIDATE_TESTS if re.search(
            rf"^test server::acceptor::{case}(?:::.*?)? \.\.\. ok$", proc.stdout, re.M)})
        if len(counts) != 2 or not counts[1] or set(upstream) != set(CANDIDATE_TESTS) or not transport <= markers:
            return evidence | result("FAIL", code=1, detail="Candidate upstream or transport evidence is incomplete")
        evidence.update(upstream_acceptor_passed=counts[1], upstream_credential_cases=upstream,
                        synthetic_transport=sorted(transport),
                        license_inventory_sha256=digest(owned(build_dir / "license-closure.tsv")))
    evidence["artifacts"] = {name: digest(owned(build_dir / name, mode=0o500)) for name in BUILD_ARTIFACTS}
    evidence["integrated_rust_passed"] = counts[0]
    return evidence


def candidate_review():
    return result("BLOCKED", detail="Linux CredSSP peer version 5 or later is not enforced",
                  blocked_prerequisites=[
                      "Reconcile the reviewed Cargo declarations with exact native and bundled notices",
                      "Require a supported Linux CredSSP peer version floor of 5",
                      "Qualify Linux CredSSP confidentiality, TLS binding rejection and required SPNEGO MIC enforcement",
                      "Verify direct-mode NLA and delegated credential authorization end to end",
                  ])


def candidate_trial_review(record):
    if any(item.get("sandbox_denied") for item in record["attempts"]):
        raise ValueError("This candidate run stopped on an isolation denial. See --report.")
    if candidate_review()["status"] != "PASS_OFFLINE":
        raise ValueError("Candidate pretrial security review is blocked for the pinned Linux provider. See Phase 20.")
    if record.get("plan") != list(CANDIDATE_PLAN) or record.get("plan_mode") != "reference":
        raise ValueError("A completed guarded candidate plan is required")
    attempts = {item["stage"]: (index, item) for index, item in enumerate(record["attempts"])
                if item["mode"] == "reference"}
    index = -1
    for stage in CANDIDATE_PLAN:
        attempt = attempts.get(stage)
        expected = "PASS_BUILD" if stage == "candidate-build" else "PASS_OFFLINE"
        if attempt is None or attempt[0] <= index or attempt[1]["status"] != expected:
            raise ValueError("Candidate review must pass after the guarded build for this run")
        index = attempt[0]
    prepared = attempts["candidate-prepare"][1]
    evidence = attempts["candidate-build"][1]
    expected = prepare_candidate()
    if (any(prepared.get(key) != expected[key] for key in ("repository", "baseline", "candidate", "provenance_blobs"))
            or record.get("candidate_revision") != expected["candidate"]["revision"]
            or evidence.get("dependency_revision") != record["candidate_revision"]):
        raise ValueError("Candidate provenance differs from the current pins")
    return evidence


def current_build(directory, record, *, candidate_trial=False):
    is_candidate = record.get("workflow", "baseline") == "candidate"
    if is_candidate and not candidate_trial:
        raise ValueError("Candidate qualification artifacts are restricted to engineering review")
    if candidate_trial and not is_candidate:
        raise ValueError("A separate candidate qualification run is required")
    if candidate_trial:
        evidence = candidate_trial_review(record)
    else:
        evidence = next((item for item in reversed(record["attempts"]) if item["stage"] == "build"), {})
    if evidence.get("status") != "PASS_BUILD" or record["source_digest"] != source_digest() or not integrity():
        raise ValueError("A successful current-source guarded reference build is required")
    build_dir = private_directory(Path(evidence["build_directory"]))
    if build_dir.parent != directory or evidence["artifacts"] != {
            name: digest(owned(build_dir / name, mode=0o500)) for name in BUILD_ARTIFACTS}:
        raise ValueError("Build artifact ownership or hashes differ from the checkpoint")
    if candidate_trial and digest(owned(build_dir / "license-closure.tsv")) != evidence.get("license_inventory_sha256"):
        raise ValueError("Candidate license inventory differs from the checkpoint")
    return build_dir


def certificate_readiness(directory, args):
    if not all((args.bind_ip, args.certificate_name, args.trusted_tls)):
        return result("BLOCKED", detail="Specify the bind IP, endpoint name, chain, key and explicit CA bundle")
    direct = runpy.run_path(str(NATIVE / "direct.py"))
    try:
        fingerprint = direct["certificate_readiness"](directory, args.bind_ip, args.certificate_name,
                                                      tuple(map(Path, args.trusted_tls)))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return result("BLOCKED", detail=f"Local certificate verification failed ({type(error).__name__})")
    return result("PASS_OFFLINE", code=0, detail="Local SAN, explicit trust, key and server properties verified",
                  leaf_sha256=fingerprint)


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate domain metadata field")
    return fields


def domain_readiness(args):
    # The shell runs Python in isolated mode. Import only from the verified checkout.
    sys.path.insert(0, str(ROOT))
    try:
        from oe.rdp_qualification import assess_domain_metadata
    finally:
        sys.path.pop(0)
    try:
        document = {"schema": 1}
        if args.domain_metadata_stdin:
            data = sys.stdin.buffer.read(16385)
            if len(data) > 16384:
                raise ValueError("Domain metadata exceeds the input limit")
            document = json.loads(data, object_pairs_hook=unique_fields)
        metadata = assess_domain_metadata(document)
    except (ValueError, RecursionError, OSError):
        metadata = result("FAIL", detail="Invalid version 1 domain metadata")
    config = pins()
    return result("FAIL" if metadata["status"] == "FAIL" else "BLOCKED",
                  detail="No qualified production backend for mandatory Linux NLA",
                  domain_metadata=metadata, kerberos_service_authentication="NOT_TESTED",
                  active_directory="BLOCKED", standalone="BLOCKED",
                  lab_dependency=config["pins"][config["default"]]["revision"],
                  provider_review={
                      "ironrdp_candidate": result("BLOCKED", revision=config["pins"]["candidate"]["revision"],
                                                  detail="Managed Hybrid requires preloaded user credentials"),
                      "freerdp_server": result("BLOCKED", detail="Peer version floor and authenticated principal handoff unqualified"),
                  }, candidate_review=candidate_review())


def domain_regressions():
    checks = {
        "metadata": tests(["test_engineering.DomainMetadataTests"], cwd=NATIVE, success="PASS_SYNTHETIC"),
        "session_ownership": tests(["discover", "-s", "tests", "-p", "test_remote_broker_model.py"],
                                   success="PASS_SYNTHETIC"),
    }
    passed = all(check["status"] == "PASS_SYNTHETIC" and check["reported"] == check["passed"]
                 for check in checks.values())
    return result("PASS_SYNTHETIC" if passed else "FAIL", checks=checks)


def qualify(directory, record):
    current_build(directory, record)
    proc = command(["bash", str(NATIVE / "run.sh"), "--experimental-rdp"], timeout=1800)
    return guarded_result(proc, "PASS_SYNTHETIC")


def benchmark(directory, record, args):
    current_build(directory, record)
    if not args.private_library or not args.library_sha256:
        raise ValueError("Specify the approved private library path and digest")
    report_dir = directory / f"benchmark-{len(record['attempts'])}"
    proc = command([PYTHON, "-IB", str(NATIVE / "benchmark.py"),
                    "--private-library", args.private_library, "--library-sha256", args.library_sha256,
                    "--report-dir", str(report_dir)], timeout=1800)
    evidence = guarded_result(proc, "PASS_LIVE")
    report_path = report_dir / "summary.json"
    if report_path.exists():
        private_directory(report_dir)
        evidence["artifacts"] = {name: digest(owned(report_dir / name))
                                 for name in ("summary.json", "summary.csv")}
    return evidence


def trial(directory, record, args):
    candidate_trial = args.action == "supervised-candidate-trial"
    build_dir = current_build(directory, record, candidate_trial=candidate_trial)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("The supervised trial requires a foreground terminal")
    if any(getattr(args, name) is None for name in ("bind_ip", "client_ip", "credential_domain", "certificate_name",
                                                    "trusted_tls", "private_library", "library_sha256")):
        raise ValueError("Specify the source, endpoint, credential domain, trusted TLS bundle and private graphics library")
    port = command(["/usr/bin/ss", "-H", "-ltn", "sport = :13389"], timeout=4)
    if port.returncode or port.stdout.strip():
        return result("BLOCKED", code=1, detail="A clear laboratory TCP port 13389 could not be established")
    session = tempfile.mkdtemp(prefix="session-", dir=directory)
    direct = [PYTHON, "-IB", str(NATIVE / "direct.py")]
    prepare = [*direct, "prepare", session, "--build", str(build_dir), "--port", "13389"]
    for name in ("bind_ip", "client_ip", "credential_domain", "certificate_name", "private_library",
                 "library_sha256", "profile", "resolution", "keyboard_layout"):
        prepare.extend(("--" + name.replace("_", "-"), getattr(args, name)))
    prepare.extend(("--trusted-tls", *args.trusted_tls))
    try:
        proc = subprocess.run(prepare, timeout=30)
        if proc.returncode:
            return result("BLOCKED", code=proc.returncode, detail="Fresh session or trusted certificate preparation failed")
        print(f"Prepared private session {session}. Read the one-time token locally only after accepting the trust gate.",
              file=sys.stderr)
        print(f"Use mstsc with {args.certificate_name}:13389 and {args.credential_domain}\\oe-lab. "
              "Require existing peer verification before credentials. Follow the Phase 19 runbook.",
              file=sys.stderr)
        if input("Type START to authorize the one-shot listener, or press Enter to cancel: ") != "START":
            return result("OPERATOR_REQUIRED", detail="Listener authorization was not supplied")
        current_build(directory, record, candidate_trial=candidate_trial)
        proc = subprocess.Popen([*direct, "start", session, "--authorize-direct-rdp"])
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            with suppress(ProcessLookupError):
                proc.send_signal(signal.SIGINT)
            code = proc.wait(timeout=30)
        return result("OPERATOR_REQUIRED" if code == 0 else "FAIL", code=code,
                      detail="Record each Windows acceptance gate in the operator worksheet")
    finally:
        private_session = Path(session)
        if (private_session / "state.json").exists():
            subprocess.run([*direct, "stop", session], stdin=subprocess.DEVNULL, timeout=20, check=True)
        else:
            for name in ("token", "server.pem", "server.key.pem", "ca.pem", "config.json"):
                (private_session / name).unlink(missing_ok=True)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_mutually_exclusive_group()
    for action in (*STAGES, "report", "status", "resume", "full", "supervised-trial", "supervised-candidate-trial",
                   "prepare-candidate", "qualify-candidate", "certificate-readiness", "domain-readiness"):
        actions.add_argument(f"--{action}", dest="action", action="store_const", const=action)
    parser.add_argument("--mode", choices=("development", "reference", "supervised", "production"),
                        default="development")
    parser.add_argument("--run-dir", type=Path, help="Reuse an owned mode-0700 result directory outside the checkout")
    for option in ("private-library", "library-sha256", "bind-ip", "client-ip", "credential-domain",
                   "certificate-name"):
        parser.add_argument(f"--{option}")
    parser.add_argument("--trusted-tls", nargs=3, metavar=("CHAIN", "KEY", "CA"))
    parser.add_argument("--domain-metadata-stdin", action="store_true", help="Read private domain metadata JSON from stdin")
    parser.add_argument("--profile", default="terminal")
    parser.add_argument("--resolution", default="1280x720")
    parser.add_argument("--keyboard-layout", default="us")
    return parser.parse_args()


def advance(directory, fd, record, args, stages):
    for stage in stages:
        start = time.monotonic()
        try:
            if stage == "preflight":
                evidence = preflight()
            elif not integrity():
                evidence = result("FAIL", detail="Source manifest verification failed")
            elif stage == "test":
                evidence = run_tests(directory)
                if (record.get("workflow") == "candidate" and evidence["status"] == "PASS_OFFLINE"
                        and any(check.get("counts", {}).get("skipped") for check in evidence["checks"].values())):
                    evidence |= result("BLOCKED", detail="Candidate qualification requires all regression cases")
            elif stage == "candidate-prepare":
                evidence = prepare_candidate()
            elif stage == "candidate-build":
                evidence = build(directory, candidate=True)
            elif stage == "candidate-review":
                evidence = candidate_review()
            elif stage == "certificate-readiness":
                evidence = certificate_readiness(directory, args)
            elif stage == "domain-regressions":
                evidence = domain_regressions()
            elif stage == "domain-readiness":
                evidence = domain_readiness(args)
            elif args.mode == "reference" and stage == "build":
                evidence = build(directory)
            elif args.mode == "reference" and stage == "qualify":
                evidence = qualify(directory, record)
            elif args.mode == "reference" and stage == "benchmark":
                evidence = benchmark(directory, record, args)
            elif stage == "qualify":
                evidence = tests(["test_qualify", "test_direct"], cwd=NATIVE,
                                 success="PASS_SYNTHETIC")
            elif stage == "benchmark":
                evidence = tests(["test_benchmark"], cwd=NATIVE,
                                 success="PASS_SYNTHETIC")
            else:
                evidence = result("BLOCKED", detail="The guarded build requires reference-host mode",
                                  required_operator_actions=["Run --mode reference --build on the approved host"])
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            evidence = result("BLOCKED" if stage in {"qualify", "benchmark"} and args.mode == "reference" else "FAIL",
                              detail=f"{stage} prerequisite or execution failed ({type(error).__name__})")
        record["attempts"].append(evidence | {"stage": stage, "mode": args.mode,
                                             "elapsed_seconds": round(time.monotonic() - start, 3)})
        save(directory, fd, record)
        print(f"{stage} {evidence['status']}", flush=True)
        if (evidence.get("sandbox_denied")
                or (args.mode == "reference" and evidence["status"] not in SUCCESS)):
            return 1
    by_stage = {item["stage"]: item["status"] for item in record["attempts"]}
    return int(any(by_stage[stage] not in SUCCESS for stage in stages))


def main():
    args = arguments()
    action = args.action or "preflight"
    supervised = action in {"supervised-trial", "supervised-candidate-trial"}
    if os.getuid() == 0 or os.geteuid() == 0:
        raise ValueError("Use an unprivileged engineering account")
    if args.mode == "production" or (args.mode == "supervised") != supervised:
        raise ValueError("Use supervised mode with an explicit supervised trial action. Production deployment is blocked.")
    if action == "qualify-candidate" and args.mode != "reference":
        raise ValueError("Use reference mode for candidate qualification")
    candidate_action = action in {"prepare-candidate", "qualify-candidate"}
    workflow = "candidate" if candidate_action else "domain" if action == "domain-readiness" else "baseline"
    if args.domain_metadata_stdin and action not in {"domain-readiness", "resume"}:
        raise ValueError("Domain metadata is only accepted by the domain readiness plan")
    os.umask(0o077)
    directory = args.run_dir
    if directory is None:
        if action in {"report", "status", "resume"} or supervised:
            raise ValueError("Specify the existing result directory with --run-dir")
        directory = Path(tempfile.mkdtemp(prefix="oe-rdp-engineering-", dir="/tmp"))
    directory = private_directory(directory)
    with locked(directory) as fd:
        path = directory / "checkpoint.json"
        if path.exists() or path.is_symlink():
            record = json.loads(owned(path).read_text(encoding="ascii"))
            if record["schema"] != 1 or record["run_id"] != directory.name:
                raise ValueError("Unexpected checkpoint schema or run identifier")
        else:
            if any(directory.iterdir()) or action in {"report", "status", "resume"} or supervised:
                raise ValueError("Use a fresh empty directory for a new run")
            config = pins()
            record = {"schema": 1, "run_id": directory.name, "created_utc": datetime.now(timezone.utc).isoformat(),
                      "source_digest": source_digest(), "workflow": workflow,
                      "dependency_revision": config["pins"][config["default"]]["revision"], "attempts": [],
                      "plan": [], "plan_mode": args.mode, "toolchain": toolchain()}
            if candidate_action:
                record["candidate_revision"] = config["pins"]["candidate"]["revision"]
        if action in {"report", "status"}:
            if action == "report":
                print(json.dumps(record, indent=2))
            else:
                print(f"{record['run_id']} {record['source_digest']}")
                print(f"workflow {record.get('workflow', 'baseline')}")
                print(f"dependency {record['dependency_revision']}")
                if "candidate_revision" in record:
                    print(f"candidate {record['candidate_revision']}")
                if record["source_digest"] != source_digest():
                    print("source STALE")
                stages = dict.fromkeys(record["plan"], "NOT_TESTED")
                stages.update((item["stage"], item["status"]) for item in record["attempts"])
                for stage, status in stages.items():
                    print(f"{stage} {status}")
            return 0
        if record["source_digest"] != source_digest():
            raise ValueError("Source changed since this run. Start a new run.")
        recorded_workflow = record.get("workflow", "baseline")
        if args.domain_metadata_stdin and recorded_workflow != "domain":
            raise ValueError("Domain metadata is only accepted by the domain readiness plan")
        if (recorded_workflow == "domain" or workflow == "domain") and recorded_workflow != workflow and action != "resume":
            raise ValueError("Use a separate run directory for domain readiness")
        is_candidate = recorded_workflow == "candidate"
        if candidate_action != is_candidate and action not in {"resume", "certificate-readiness"} and not supervised:
            raise ValueError("Use separate run directories for baseline and candidate qualification")
        if supervised:
            started = time.monotonic()
            try:
                evidence = trial(directory, record, args)
            except BaseException as error:
                evidence = result("OPERATOR_REQUIRED" if isinstance(error, (KeyboardInterrupt, EOFError)) else "BLOCKED",
                                  detail=f"Trial stopped ({type(error).__name__})")
                raise
            finally:
                record["attempts"].append(evidence | {"stage": action, "mode": args.mode,
                                                     "elapsed_seconds": round(time.monotonic() - started, 3)})
                save(directory, fd, record)
            return evidence["exit_code"] or 0
        if action == "resume":
            if not integrity():
                raise ValueError("Source manifest verification failed. Restore the reviewed files before resuming.")
            args.mode = record["plan_mode"]
            by_stage = {item["stage"]: item["status"] for item in record["attempts"]
                        if item["mode"] == args.mode}
            stages = [item for item in record["plan"] if by_stage.get(item) not in SUCCESS]
        elif action == "qualify-candidate":
            stages = list(CANDIDATE_PLAN)
            if record["plan"] == stages:
                raise ValueError("Use --resume for an interrupted candidate plan and --report for its evidence")
        elif action == "domain-readiness":
            stages = list(DOMAIN_PLAN)
        elif action == "prepare-candidate":
            stages = ["candidate-prepare"]
        elif action == "full":
            stages = ["preflight", "test"] + (["build"] if args.mode == "reference" else ["qualify", "benchmark"])
        else:
            stages = [action]
        denied = {item["stage"] for item in record["attempts"] if item.get("sandbox_denied")}
        if denied.intersection(stages):
            raise ValueError("This operation previously stopped on an isolation denial. See --report.")
        if (action not in {"resume", "certificate-readiness"}
                and (action != "prepare-candidate" or not record["plan"])):
            record["plan"], record["plan_mode"] = stages, args.mode
        save(directory, fd, record)
        print(f"Run directory {directory}", flush=True)
        return advance(directory, fd, record, args, stages)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        detail = f": {error}" if isinstance(error, ValueError) else ""
        print(f"Engineering command stopped ({type(error).__name__}){detail}", file=sys.stderr)
        raise SystemExit(2)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(130)
