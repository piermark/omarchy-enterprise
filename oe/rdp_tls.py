# SPDX-License-Identifier: MIT
"""Offline RDP certificate lifecycle using OpenSSL and an atomic PEM bundle."""

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import stat
import subprocess
import tempfile


OPENSSL = "/usr/bin/openssl"
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
MAX_PEM_BYTES = 256 * 1024
MODES = ("automatic", "enterprise-pki")
CERTIFICATE_CHAIN = re.compile(rb"(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+"
                               rb"-----END CERTIFICATE-----)+\s*")


@dataclass(frozen=True)
class Identity:
    fqdn: str
    hostname: str | None = None
    ip_sans: tuple[str, ...] = ()

    def __post_init__(self):
        if not isinstance(self.fqdn, str) or not 1 <= len(self.fqdn) <= 253:
            raise ValueError("Expected a configured DNS FQDN")
        fqdn = self.fqdn.lower()
        labels = fqdn.split(".")
        if len(labels) < 2 or not all(LABEL.fullmatch(label) for label in labels) or labels[-1].isdigit():
            raise ValueError("Expected a configured DNS FQDN")
        host = labels[0] if self.hostname is None else self.hostname
        if not isinstance(host, str) or not LABEL.fullmatch(host.lower()) or host.isdigit():
            raise ValueError("Expected a configured short DNS hostname")
        if type(self.ip_sans) not in (tuple, list) or len(self.ip_sans) > 16:
            raise ValueError("Expected a bounded list of approved IP SANs")
        addresses = []
        for value in self.ip_sans:
            if not isinstance(value, str) or "%" in value:
                raise ValueError("Expected approved literal IP SANs")
            address = ipaddress.ip_address(value)
            if address.is_unspecified or address.is_multicast:
                raise ValueError("Expected a unicast IP SAN")
            addresses.append(str(address))
        if len(set(addresses)) != len(addresses):
            raise ValueError("Duplicate approved IP SAN")
        object.__setattr__(self, "fqdn", fqdn)
        object.__setattr__(self, "hostname", host.lower())
        object.__setattr__(self, "ip_sans", tuple(addresses))

    @property
    def sans(self):
        return {("DNS", name) for name in (self.hostname, self.fqdn)} | {
            ("IP Address", address) for address in self.ip_sans}


@dataclass(frozen=True)
class Readiness:
    state: str
    action: str
    material_ready: bool = False
    expires_at: str | None = None
    client_trust: str = "UNVERIFIED"


class MaterialError(ValueError):
    """Fixed diagnostic text, without OpenSSL output or private paths."""


def _openssl(*args):
    try:
        proc = subprocess.run([OPENSSL, *args], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=15, env={"PATH": "/usr/bin", "LC_ALL": "C"})
        if proc.returncode == 0:
            return proc.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    raise MaterialError("OpenSSL operation failed")


def _read_pem(path, *, private):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        mode = stat.S_IMODE(info.st_mode)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_uid not in (0, os.geteuid()) or mode & 0o7022
                or (private and mode not in (0o400, 0o600))
                or not 0 < info.st_size <= MAX_PEM_BYTES):
            raise MaterialError("Unsafe TLS material")
        payload = stream.read(MAX_PEM_BYTES + 1)
        if len(payload) > MAX_PEM_BYTES:
            raise MaterialError("TLS material exceeds size limit")
        return payload


class CertificateStore:
    """A single trusted directory, one atomic certificate/key snapshot per mode."""

    def __init__(self, directory, identity: Identity, *, mode="automatic", renew_days=30):
        if type(identity) is not Identity or mode not in MODES or type(renew_days) is not int or not 1 <= renew_days < 90:
            raise ValueError("Invalid TLS lifecycle configuration")
        self.directory = Path(directory)
        self.identity = identity
        self.mode = mode
        self.renew_days = renew_days
        self.bundle = self.directory / f"{mode}.pem"

    @contextmanager
    def _locked(self, *, write=False):
        if not self.directory.is_absolute() or self.directory.resolve(strict=True) != self.directory:
            raise MaterialError("Expected a canonical private TLS directory")
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise MaterialError("Expected an owned 0700 TLS directory")
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            yield fd
        finally:
            os.close(fd)

    def plan(self, *, now=None):
        """Read only. Expiry is evaluated independently of client trust."""
        with self._locked():
            return self._plan(now or datetime.now(timezone.utc))

    def deployment_material(self, *, trust_anchors=None):
        """Describe one checked generation and optionally verify against explicit anchors."""
        with self._locked():
            readiness = self._plan(datetime.now(timezone.utc))
            result = asdict(readiness)
            if readiness.state != "READY":
                return result
            bundle = str(self.bundle)
            result["leaf_sha256"] = hashlib.sha256(_openssl("x509", "-in", bundle, "-outform", "DER")).hexdigest()
            result["explicit_anchor_check"] = "NOT_TESTED"
            if trust_anchors is not None:
                try:
                    if not CERTIFICATE_CHAIN.fullmatch(_read_pem(trust_anchors, private=False)):
                        raise MaterialError("Expected certificate-only trust anchors")
                    _openssl("verify", "-no-CAfile", "-no-CApath", "-no-CAstore", "-purpose", "sslserver",
                             "-verify_hostname", self.identity.fqdn, "-trusted", str(trust_anchors),
                             "-untrusted", bundle, bundle)
                except (OSError, ValueError):
                    result["explicit_anchor_check"] = "FAIL"
                else:
                    result["explicit_anchor_check"] = "PASS_OFFLINE"
            return result

    def _plan(self, now):
        action = "generate" if self.mode == "automatic" else "provision"
        try:
            _read_pem(self.bundle, private=True)
        except FileNotFoundError:
            return Readiness("MISSING", action)
        except (OSError, MaterialError):
            return Readiness("UNSAFE", "repair-permissions")
        try:
            return self._inspect(self.bundle, action, now)[0]
        except (MaterialError, UnicodeError, ValueError, OSError):
            return Readiness("INVALID", action)

    def _inspect(self, bundle, action, now):
        metadata = _openssl("x509", "-in", str(bundle), "-noout", "-startdate", "-enddate",
                            "-dateopt", "iso_8601", "-ext", "subjectAltName,basicConstraints",
                            "-purpose").decode("ascii").splitlines()
        properties = dict(line.split("=", 1) for line in metadata if line.startswith(("notBefore=", "notAfter=")))
        issued, expires = (datetime.strptime(properties.get(key, ""), "%Y-%m-%d %H:%M:%SZ")
                           .replace(tzinfo=timezone.utc) for key in ("notBefore", "notAfter"))
        san_index = next((index for index, line in enumerate(metadata)
                          if line.startswith("X509v3 Subject Alternative Name:")), -1)
        if san_index < 0 or san_index + 1 >= len(metadata):
            raise MaterialError("TLS leaf subject alternative names are required")
        sans = []
        for entry in metadata[san_index + 1].strip().split(", "):
            kind, _, value = entry.partition(":")
            if kind == "IP Address":
                value = str(ipaddress.ip_address(value))
            sans.append((kind, value.lower()))
        if (set(sans) != self.identity.sans or len(sans) != len(self.identity.sans)
                or "SSL server : Yes" not in metadata or any("CA:TRUE" in line for line in metadata)):
            raise MaterialError("TLS leaf identity or usage does not match policy")
        if self.mode == "automatic":
            _openssl("verify", "-check_ss_sig", "-no_check_time", "-purpose", "sslserver",
                     "-no-CAfile", "-no-CApath", "-no-CAstore", "-trusted", str(bundle), str(bundle))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(bundle), password=lambda: b"")
        expiry = expires.isoformat()
        if now < issued:
            return Readiness("NOT_YET_VALID", action, expires_at=expiry), context
        if now >= expires:
            return Readiness("EXPIRED", action, expires_at=expiry), context
        if now + timedelta(days=self.renew_days) >= expires:
            return Readiness("RENEWAL_DUE", action, True, expiry), context
        return Readiness("READY", "none", True, expiry), context

    def prepare(self, *, certificate=None, key=None):
        """Generate or provision off to the side and publish only a verified pair."""
        if (self.mode == "automatic" and (certificate is not None or key is not None)
                or self.mode == "enterprise-pki" and (certificate is None or key is None)):
            raise ValueError("External TLS provisioning requires both certificate chain and key")
        now = datetime.now(timezone.utc)
        with self._locked(write=True) as fd:
            current = self._plan(now)
            if current.state == "UNSAFE":
                raise MaterialError("Unsafe existing TLS bundle")
            if self.mode == "automatic" and current.state == "READY":
                return current
            with tempfile.TemporaryDirectory(prefix=".rdp-tls-", dir=self.directory) as work:
                work = Path(work)
                if self.mode == "automatic":
                    certificate, key = work / "cert.pem", work / "key.pem"
                    san = ",".join(f"{'IP' if kind == 'IP Address' else kind}:{value}"
                                   for kind, value in sorted(self.identity.sans))
                    _openssl("req", "-x509", "-newkey", "rsa:3072", "-noenc", "-sha256",
                             "-days", "90", "-subj", f"/CN={self.identity.hostname}",
                             "-addext", f"subjectAltName={san}", "-addext", "basicConstraints=critical,CA:FALSE",
                             "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
                             "-addext", "extendedKeyUsage=serverAuth",
                             "-keyout", str(key), "-out", str(certificate))
                staged = work / "bundle.pem"
                try:
                    certificate_pem = _read_pem(certificate, private=False)
                    key_pem = _read_pem(key, private=True)
                    if (not CERTIFICATE_CHAIN.fullmatch(certificate_pem)
                            or not re.fullmatch(rb"\s*-----BEGIN ((?:RSA |EC )?PRIVATE KEY)-----\s+"
                                                rb"[A-Za-z0-9+/=\s]+-----END \1-----\s*", key_pem)
                            or len(certificate_pem) + len(key_pem) + 2 > MAX_PEM_BYTES):
                        raise MaterialError("Expected a PEM certificate chain and unencrypted private key")
                    with os.fdopen(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                        file.write(certificate_pem.rstrip() + b"\n" + key_pem.rstrip() + b"\n")
                        file.flush()
                        os.fsync(file.fileno())
                    action = "generate" if self.mode == "automatic" else "provision"
                    status, _ = self._inspect(staged, action, datetime.now(timezone.utc))
                    if not status.material_ready:
                        raise MaterialError("Staged TLS material is outside its validity window")
                except (OSError, UnicodeError, ValueError):
                    raise MaterialError("Staged TLS material failed validation") from None
                os.replace(staged, self.bundle)
                os.fsync(fd)
                return status

    def server_context(self):
        """Load a verified generation for future handshakes. Existing contexts survive renewal."""
        with self._locked():
            try:
                _read_pem(self.bundle, private=True)
                status, context = self._inspect(self.bundle, "none", datetime.now(timezone.utc))
                if status.material_ready:
                    return context
            except (OSError, UnicodeError, ValueError):
                pass
            raise MaterialError("TLS material is unavailable")


def main():
    parser = argparse.ArgumentParser(description="Review or prepare RDP TLS material offline")
    parser.add_argument("operation", choices=("plan", "prepare"))
    parser.add_argument("--directory", type=Path, required=True)
    identity = parser.add_mutually_exclusive_group(required=True)
    identity.add_argument("--policy", type=Path)
    identity.add_argument("--fqdn")
    parser.add_argument("--hostname")
    parser.add_argument("--ip-san", action="append")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--renew-days", type=int)
    parser.add_argument("--certificate", type=Path)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--trust-anchors", type=Path)
    args = parser.parse_args()
    try:
        if args.policy is not None:
            if any(value is not None for value in (args.hostname, args.ip_san, args.mode, args.renew_days)):
                raise ValueError("Use the TLS identity specified by the selected policy")
            from . import policy, rdp_workstation_policy, remote_desktop
            reviewed = remote_desktop.validate(policy.load_file(args.policy.absolute()))
            settings = reviewed.get("enterprise", reviewed.get("workstation"))
            if settings is None:
                raise ValueError("Expected an Enterprise RDP policy")
            store = rdp_workstation_policy.certificate_store(settings, args.directory)
        else:
            store = CertificateStore(args.directory, Identity(args.fqdn, args.hostname, args.ip_san or ()),
                                     mode=args.mode or "automatic",
                                     renew_days=30 if args.renew_days is None else args.renew_days)
        if args.trust_anchors is not None:
            if args.operation != "plan":
                raise ValueError("Trust anchor verification is a read-only operation")
            material = store.deployment_material(trust_anchors=args.trust_anchors)
            print(json.dumps(material, sort_keys=True))
            return 0 if material.get("explicit_anchor_check") == "PASS_OFFLINE" else 1
        result = (store.prepare(certificate=args.certificate, key=args.key)
                  if args.operation == "prepare" else store.plan())
    except (OSError, ValueError):
        print(json.dumps({"state": "BLOCKED", "client_trust": "UNVERIFIED"}))
        return 1
    print(json.dumps(asdict(result), sort_keys=True))
    return 0 if args.operation == "plan" or result.material_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
