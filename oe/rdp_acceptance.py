# SPDX-License-Identifier: MIT
"""Offline preflight for a supervised Microsoft Remote Desktop lab trial."""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from . import hypr_rdp, policy, rdp_workstation_policy, remote_desktop


REFERENCE_SHA256 = "2ecee3b4596666e4dd1e3dca793587d2f24ce2d51b90c9d4d907e716ddc9fd66"
LAB_USER = "oe-lab"
SEAT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}")
PROVIDER_BLOCKERS = (
    ("credssp_policy", "A supported Linux NLA provider must enforce CredSSP peer version 5 or later"),
    ("clipboard", "hypr-rdp v0.1.9 always registers text/image clipboard, which has no lab qualification"),
)


def _git(source, *args):
    result = subprocess.run(
        ["/usr/bin/git", "-c", "core.fsmonitor=false", "-C", str(source), *args],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=True,
        env={"PATH": "/usr/bin", "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1",
             "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
    )
    return result.stdout


def verify_source(source):
    """Check the pinned tree against the checkout even for assume-unchanged paths."""
    info = source.lstat()
    if (source.resolve(strict=True) != source or not stat.S_ISDIR(info.st_mode)
            or info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022):
        raise ValueError("Expected a canonical owned reference checkout")
    if _git(source, "rev-parse", "--show-toplevel").rstrip(b"\n") != os.fsencode(source):
        raise ValueError("Expected the reference checkout root")
    if _git(source, "rev-parse", "--verify", "HEAD").strip().decode("ascii") != hypr_rdp.UPSTREAM_REVISION:
        raise ValueError("Reference HEAD differs from the reviewed revision")
    tree = _git(source, "ls-tree", "--full-tree", "-rz", hypr_rdp.UPSTREAM_REVISION)
    if (not tree or _git(source, "ls-files", "--others", "--exclude-standard", "-z")
            or _git(source, "diff-index", "--cached", "--name-only", "--no-ext-diff", hypr_rdp.UPSTREAM_REVISION, "--")):
        raise ValueError("Expected a clean reference source tree")
    for row in tree.rstrip(b"\0").split(b"\0"):
        header, name = row.split(b"\t", 1)
        mode, kind, expected = header.split()
        path = source / os.fsdecode(name)
        if path.resolve(strict=True) != path:
            raise ValueError("Expected canonical reference source paths")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
            info = os.fstat(stream.fileno())
            actual_mode = b"100755" if info.st_mode & stat.S_IXUSR else b"100644"
            if (kind != b"blob" or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o7022
                    or mode != actual_mode or info.st_size > 16 * 1024**2):
                raise ValueError("Reference source file metadata differs from the reviewed tree")
            digest = hashlib.sha1(f"blob {info.st_size}\0".encode("ascii"), usedforsecurity=False)
            for block in iter(lambda: stream.read(1024**2), b""):
                digest.update(block)
            if digest.hexdigest().encode("ascii") != expected:
                raise ValueError("Reference source bytes differ from the reviewed tree")


def verify_executable(path):
    if path.name != hypr_rdp.BACKEND or path.resolve(strict=True) != path:
        raise ValueError("Expected the named hypr-rdp executable")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o7022 or not info.st_mode & stat.S_IXUSR
                or info.st_uid not in (0, os.geteuid()) or not 0 < info.st_size <= 256 * 1024**2):
            raise ValueError("Unsafe hypr-rdp executable")
        if hashlib.file_digest(stream, "sha256").hexdigest() != REFERENCE_SHA256:
            raise ValueError("hypr-rdp executable SHA-256 differs from the reference build")


def verify_synthetic_password(path):
    policy.safe_directory(path.parent)
    parent = path.parent.lstat()
    if parent.st_uid != os.geteuid() or stat.S_IMODE(parent.st_mode) != 0o700:
        raise ValueError("Keep the synthetic password in an owned 0700 trial directory")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                or not re.fullmatch(rb"[0-9a-f]{64}\n?", stream.read(66))):
            raise ValueError("Expected a private synthetic password file")


def verify_seat(runtime, instance, display):
    """Require explicitly selected owned sockets without connecting to either."""
    uid = os.geteuid()
    if (uid == 0 or not SEAT_NAME.fullmatch(instance) or instance.isdecimal()
            or not re.fullmatch(r"wayland-[A-Za-z0-9][A-Za-z0-9._-]{0,63}", display)):
        raise ValueError("Expected an explicit non-root laboratory seat")
    hypr_socket = runtime / "hypr" / instance / ".socket.sock"
    policy.safe_directory(hypr_socket.parent)
    info = runtime.lstat()
    if info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Expected an owned 0700 laboratory runtime directory")
    for path in (hypr_socket, runtime / display):
        info = path.lstat()
        if info.st_uid != uid or not stat.S_ISSOCK(info.st_mode):
            raise ValueError("Expected owned Hyprland and Wayland sockets")


def verify_listener(values, args):
    listen = ipaddress.ip_address(values["listen"])
    if (listen.is_loopback or args.approve_listener != listen or args.client_ip is None
            or args.client_ip == listen or not args.confirm_source_isolation
            or len(values["sources"]) != 1
            or ipaddress.ip_network(values["sources"][0]) != ipaddress.ip_network(str(args.client_ip))):
        raise ValueError("Require the approved private bind IP and one Windows source with existing isolation")


def review(args):
    checks = {}

    def record(name, status, detail):
        checks[name] = {"status": status, "detail": detail}

    def check(name, operation, success, failure):
        try:
            operation()
        except PermissionError:
            raise
        except ValueError as exc:
            record(name, "BLOCKED", str(exc))
        except (OSError, subprocess.SubprocessError):
            record(name, "BLOCKED", failure)
        else:
            record(name, "PASS_OFFLINE", success)

    try:
        document = policy.load_file(args.policy)
        values = remote_desktop.validate(document)
        if (values["backend"] != hypr_rdp.BACKEND or values.get("mode") != "strict"
                or not values.get("workstation", {}).get("tls") or values["max_connections"] != 1):
            raise ValueError("Expected a strict version 2 hypr-rdp workstation policy with TLS identity")
    except PermissionError:
        raise
    except (OSError, ValueError):
        values = None
        record("policy", "BLOCKED", "Supply a valid version 2 strict hypr-rdp workstation policy with TLS identity")
    else:
        record("policy", "PASS_OFFLINE", "Strict workstation policy requires TLS, NLA and one interactive owner")
        record("redirection_configuration", "PASS_OFFLINE", "Audio, clipboard files and device redirection are off in the plan")

    check("source", lambda: verify_source(args.reference_source), "Pinned clean source tree verified",
          "Supply a clean hypr-rdp v0.1.9 checkout at the pinned revision")
    check("executable", lambda: verify_executable(args.executable), "Exact reference executable SHA-256 verified",
          "Supply the named executable with the pinned SHA-256 and safe executable permissions")

    material = {}
    if values is not None:
        lab_port = values["port"] == hypr_rdp.LAB_PORT
        record("port", "PASS_OFFLINE" if lab_port else "BLOCKED", "The laboratory plan requires TCP 13389")
        check("listener", lambda: verify_listener(values, args), "Bind IP and single-source approval match policy",
              "Require the approved private bind IP and one approved Windows source with existing isolation")
        store = rdp_workstation_policy.certificate_store(values["workstation"], args.tls_directory)
        try:
            supplied = args.certificate is not None or args.key is not None
            if args.prepare_tls and (store.mode == "automatic" or supplied):
                if not lab_port:
                    raise ValueError("TLS preparation requires the laboratory port")
                for path in (args.certificate, args.key):
                    if path is not None:
                        policy.safe_directory(path.parent)
                store.prepare(certificate=args.certificate, key=args.key)
            if args.trust_anchors is not None:
                policy.safe_directory(args.trust_anchors.parent)
            material = hypr_rdp.deployment_tls(store, trust_anchors=args.trust_anchors)
        except PermissionError:
            raise
        except (OSError, ValueError):
            record("tls", "BLOCKED", "Check the owned 0700 TLS directory and the mode-specific certificate/key inputs")
        else:
            state = material["state"]
            if "upstream_options" in material:
                record("tls", "PASS_OFFLINE", "Verified SANs, key pair, expiry and explicit hypr-rdp cert/key mapping")
            else:
                record("tls", "BLOCKED", f"TLS material is {state}; action {material['action']}")

    if material.get("explicit_anchor_check") == "FAIL":
        record("client_trust_prerequisite", "BLOCKED", "Explicit trust anchors failed offline chain or name verification")
    elif (material.get("explicit_anchor_check") == "PASS_OFFLINE"
          and args.client_trust_leaf_sha256 == material["leaf_sha256"]):
        record("client_trust_prerequisite", "PASS_OFFLINE", "Explicit anchors verified and operator approval matches this leaf")
    else:
        record("client_trust_prerequisite", "BLOCKED",
               "Supply explicit trust anchors and approve the exact leaf under the Windows client's existing trust policy")
    record("windows_peer_trust", "OPERATOR_REQUIRED", "Confirm name, chain and peer identity on Windows before delegation")

    if args.confirm_dedicated_seat and all((args.seat_runtime, args.seat_instance, args.wayland_display)):
        check("seat_owner", lambda: verify_seat(args.seat_runtime, args.seat_instance, args.wayland_display),
              "Selected laboratory sockets belong to the same non-root account",
              "Verify ownership of the explicitly selected independent laboratory seat sockets")
    else:
        record("seat_owner", "BLOCKED", "Confirm a dedicated isolated seat and supply its runtime, instance and display")
    record("seat_isolation", "OPERATOR_REQUIRED", "Independently verify the seat and preserve the physical desktop")

    if args.password_file is None:
        record("synthetic_credentials", "BLOCKED", "Supply a fresh private synthetic password file for oe-lab")
    else:
        check("synthetic_credentials", lambda: verify_synthetic_password(args.password_file),
              "Private synthetic password file verified for oe-lab", "Require an owned 0400/0600 file with 64 lowercase hex characters")
    if checks["synthetic_credentials"]["status"] == "PASS_OFFLINE" and values is not None:
        record("nla_configuration", "PASS_OFFLINE", "Use configured credentials and HYBRID/HYBRID_EX with TLS")
    else:
        record("nla_configuration", "BLOCKED", "Require strict TLS/NLA policy and the configured synthetic credential file")

    if (args.confirm_supervision and os.access("/usr/bin/timeout", os.X_OK)
            and not {"SSLKEYLOGFILE", "RUST_LOG"}.intersection(os.environ)):
        record("cleanup_plan", "PASS_OFFLINE", "Two supervisors, 120s foreground lifetime, TERM and 10s kill grace approved")
    else:
        record("cleanup_plan", "BLOCKED", "Confirm both supervisors, GNU timeout and unset SSLKEYLOGFILE and RUST_LOG")
    record("cleanup_verification", "OPERATOR_REQUIRED", "Confirm port and process exit and removal of trial-owned resources")
    for name, detail in PROVIDER_BLOCKERS:
        record(name, "BLOCKED", detail)
    return {
        "status": "BLOCKED", "production_readiness": "BLOCKED", "live_mstsc": "NOT_TESTED",
        "listener_started": False, "laboratory_port": hypr_rdp.LAB_PORT, "checks": checks,
        "reference": {"revision": hypr_rdp.UPSTREAM_REVISION, "executable_sha256": REFERENCE_SHA256},
        "tls": {key: material[key] for key in ("state", "expires_at", "leaf_sha256", "explicit_anchor_check")
                if key in material} | {"client_trust": "UNVERIFIED"},
        "supervision": {"auth_mode": "configured", "username": LAB_USER, "audio_mode": "off",
                        "file_transfer_mode": "off", "lifetime_seconds": 120, "kill_grace_seconds": 10,
                        "cleanup": ["stop admissions and exit the foreground trial", "verify listener and process exited",
                                    "verify isolated lab resources were reaped", "remove the per-trial synthetic secret"]},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    paths = ("policy", "tls-directory", "reference-source", "executable")
    for name in paths:
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--prepare-tls", action="store_true", help="prepare TLS offline before reviewing it")
    for name in ("certificate", "key", "trust-anchors", "seat-runtime", "password-file"):
        parser.add_argument(f"--{name}", type=Path)
    for name in ("approve-listener", "client-ip"):
        parser.add_argument(f"--{name}", type=ipaddress.ip_address)
    for name in ("client-trust-leaf-sha256", "seat-instance", "wayland-display"):
        parser.add_argument(f"--{name}")
    for name in ("confirm-source-isolation", "confirm-dedicated-seat", "confirm-supervision"):
        parser.add_argument(f"--{name}", action="store_true")
    args = parser.parse_args(argv)
    missing = [f"--{name}" for name in paths if getattr(args, name.replace("-", "_")) is None]
    blocked = {"status": "BLOCKED", "listener_started": False}
    if missing:
        result = blocked | {"missing_arguments": missing}
    elif (args.certificate is not None or args.key is not None) and not args.prepare_tls:
        result = blocked | {"detail": "--certificate and --key require --prepare-tls"}
    else:
        try:
            result = review(args)
        except PermissionError:
            result = blocked | {"detail": "Permission or isolation denied; stop the preflight"}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
