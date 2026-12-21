# SPDX-License-Identifier: MIT
"""Authenticode check on a small PE file signed here with a throwaway certificate authority."""
import hashlib
import os
import struct
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

from oe import authenticode


def der(tag, body):
    n = len(body)
    if n < 0x80:
        length = bytes([n])
    else:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        length = bytes([0x80 | len(raw)]) + raw
    return bytes([tag]) + length + body


def oid(text):
    parts = [int(p) for p in text.split(".")]
    out = bytes([40 * parts[0] + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.insert(0, 0x80 | (part & 0x7F))
            part >>= 7
        out += bytes(chunk)
    return der(0x06, out)


def seq(*items):
    return der(0x30, b"".join(items))


def integer(value):
    return der(0x02, value.to_bytes((value.bit_length() + 8) // 8, "big"))


SHA256 = seq(oid("2.16.840.1.101.3.4.2.1"), der(0x05, b""))


def certificate(name, key, issuer=None, issuer_key=None, *, ca=False, days=365):
    now = datetime.now(timezone.utc)
    builder = (x509.CertificateBuilder()
               .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
               .issuer_name(issuer.subject if issuer else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=days)))
    if ca:
        builder = builder.add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
    return builder.sign(issuer_key or key, hashes.SHA256())


def pe_file():
    """A minimal PE32+ file: MZ header, PE signature, file header, optional header with 16 directories, a body."""
    data = bytearray(b"MZ" + b"\0" * 0x3A + struct.pack("<I", 0x40))
    data += b"PE\0\0" + b"\0" * 20
    optional = bytearray(112 + 16 * 8)
    struct.pack_into("<H", optional, 0, 0x20B)
    struct.pack_into("<I", optional, 108, 16)
    data += optional + b"program body " * 50
    while len(data) % 8:
        data += b"\0"
    return data


def sign(data, leaf, leaf_key, chain):
    """Appends an Authenticode signature (SHA-256) to a PE file built by pe_file()."""
    data = bytearray(data)
    layout = (0x40 + 24 + 64, 0x40 + 24 + 112 + 32, len(data), 0)  # the table will start at the end
    digest = authenticode._pe_hash(bytes(data), layout, "sha256")
    spc_data = seq(oid("1.3.6.1.4.1.311.2.1.15"), seq())
    indirect = seq(spc_data, seq(SHA256, der(0x04, digest)))
    content_hash = hashlib.sha256(indirect[2 if indirect[1] < 0x80 else 2 + (indirect[1] & 0x7F):]).digest()
    attributes = (seq(oid("1.2.840.113549.1.9.3"), der(0x31, oid(authenticode.SPC_INDIRECT_DATA)))
                  + seq(oid(authenticode.MESSAGE_DIGEST), der(0x31, der(0x04, content_hash))))
    signature = leaf_key.sign(der(0x31, attributes), padding.PKCS1v15(), hashes.SHA256())
    issuer_and_serial = seq(leaf.issuer.public_bytes(), integer(leaf.serial_number))
    signer_info = seq(integer(1), issuer_and_serial, SHA256, der(0xA0, attributes),
                      seq(oid("1.2.840.113549.1.1.1"), der(0x05, b"")), der(0x04, signature))
    certs = b"".join(c.public_bytes(serialization.Encoding.DER) for c in [leaf, *chain])
    signed_data = seq(integer(1), der(0x31, SHA256), seq(oid(authenticode.SPC_INDIRECT_DATA), der(0xA0, indirect)),
                      der(0xA0, certs), der(0x31, signer_info))
    blob = seq(oid(authenticode.SIGNED_DATA), der(0xA0, signed_data))
    entry = struct.pack("<IHH", 8 + len(blob), 0x200, 2) + blob
    entry += b"\0" * (-len(entry) % 8)  # the table is padded to 8 bytes
    struct.pack_into("<II", data, layout[1], len(data), len(entry))
    return bytes(data + entry)


class AuthenticodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.root = certificate("Example Root CA", cls.root_key, ca=True, days=3650)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.ca = certificate("Example Code Signing CA", ca_key, cls.root, cls.root_key, ca=True)
        cls.leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.leaf = certificate("Example Software", cls.leaf_key, cls.ca, ca_key)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.roots = self.dir / "roots.pem"
        self.roots.write_bytes(self.root.public_bytes(serialization.Encoding.PEM))
        self.empty = self.dir / "none.pem"
        self.empty.write_text("")
        self.extra = self.dir / "extra"
        self.extra.mkdir()

    def write(self, data, name="tool.exe"):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def check(self, path, roots=None):
        return authenticode.check(path, roots_path=roots or self.roots, extra_roots=self.extra)

    def test_a_signed_program_chaining_up_to_a_known_root_is_valid(self):
        result = self.check(self.write(sign(pe_file(), self.leaf, self.leaf_key, [self.ca])))
        self.assertEqual(result["status"], "valid", result["reason"])
        self.assertEqual((result["signer"], result["issuer"], result["root"]),
                         ("Example Software", "Example Code Signing CA", "Example Root CA"))

    def test_a_program_changed_after_signing_is_invalid(self):
        data = bytearray(sign(pe_file(), self.leaf, self.leaf_key, [self.ca]))
        data[0x200] ^= 1
        result = self.check(self.write(bytes(data)))
        self.assertEqual(result["status"], "invalid")
        self.assertIn("changed after it was signed", result["reason"])

    def test_an_unknown_root_is_untrusted_until_the_administrator_adds_it(self):
        path = self.write(sign(pe_file(), self.leaf, self.leaf_key, [self.ca]))
        self.assertEqual(self.check(path, self.empty)["status"], "untrusted")
        (self.extra / "example.cer").write_bytes(self.root.public_bytes(serialization.Encoding.DER))
        self.assertEqual(self.check(path, self.empty)["status"], "valid")

    def test_a_signature_by_another_key_is_invalid(self):
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        result = self.check(self.write(sign(pe_file(), self.leaf, other, [self.ca])))
        self.assertEqual(result["status"], "invalid")

    def test_unsigned_and_other_files(self):
        self.assertEqual(self.check(self.write(pe_file()))["status"], "unsigned")
        self.assertEqual(self.check(self.write(b"not a program"))["status"], "invalid")
        self.assertEqual(self.check(self.write(b"x", "setup.msi"))["status"], "not-checked")
        script = self.check(self.write(b"Write-Output 1", "fix.ps1"))
        self.assertEqual(script["status"], "not-checked")
        self.assertIn("PowerShell", script["reason"])

    def test_sha256(self):
        path = self.write(b"abc")
        self.assertEqual(authenticode.sha256(path), hashlib.sha256(b"abc").hexdigest())


class AuthenticodeHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.root = certificate("Example Root CA", cls.root_key, ca=True, days=3650)
        cls.ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.ca = certificate("Example Code Signing CA", cls.ca_key, cls.root, cls.root_key, ca=True)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.roots = self.dir / "roots.pem"
        self.roots.write_bytes(self.root.public_bytes(serialization.Encoding.PEM))
        self.extra = self.dir / "extra"
        self.extra.mkdir()

    def write(self, data, name="tool.exe"):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def _make_cert(self, name, key, issuer, issuer_key, *, ca=None, key_usage=None, eku=None,
                   not_before=None, not_after=None):
        now = datetime.now(timezone.utc)
        builder = (x509.CertificateBuilder()
                   .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
                   .issuer_name(issuer.subject)
                   .public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(not_before or (now - timedelta(days=1)))
                   .not_valid_after(not_after or (now + timedelta(days=365))))
        if ca is not None:
            builder = builder.add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        if key_usage is not None:
            builder = builder.add_extension(key_usage, critical=True)
        if eku is not None:
            builder = builder.add_extension(x509.ExtendedKeyUsage(eku), critical=False)
        return builder.sign(issuer_key, hashes.SHA256())

    def _sign_custom(self, data, leaf, leaf_key, chain, *, hash_alg="sha256", unsigned_attrs=None):
        data = bytearray(data)
        layout = (0x40 + 24 + 64, 0x40 + 24 + 112 + 32, len(data), 0)
        digest = authenticode._pe_hash(bytes(data), layout, hash_alg)
        alg_oid = "1.3.14.3.2.26" if hash_alg == "sha1" else "2.16.840.1.101.3.4.2.1"
        alg_seq = seq(oid(alg_oid), der(0x05, b""))
        hash_cls = hashes.SHA1 if hash_alg == "sha1" else hashes.SHA256
        spc_data = seq(oid("1.3.6.1.4.1.311.2.1.15"), seq())
        indirect = seq(spc_data, seq(alg_seq, der(0x04, digest)))
        content_bytes = indirect[2 if indirect[1] < 0x80 else 2 + (indirect[1] & 0x7F):]
        content_hash = hashlib.new(hash_alg, content_bytes).digest()
        attributes = (seq(oid("1.2.840.113549.1.9.3"), der(0x31, oid(authenticode.SPC_INDIRECT_DATA)))
                      + seq(oid(authenticode.MESSAGE_DIGEST), der(0x31, der(0x04, content_hash))))
        signature = leaf_key.sign(der(0x31, attributes), padding.PKCS1v15(), hash_cls())
        issuer_and_serial = seq(leaf.issuer.public_bytes(), integer(leaf.serial_number))
        parts = [integer(1), issuer_and_serial, alg_seq, der(0xA0, attributes),
                 seq(oid("1.2.840.113549.1.1.1"), der(0x05, b"")), der(0x04, signature)]
        if unsigned_attrs is not None:
            raw_u = unsigned_attrs(signature) if callable(unsigned_attrs) else unsigned_attrs
            parts.append(der(0xA1, raw_u))
        signer_info = seq(*parts)
        certs = b"".join(c.public_bytes(serialization.Encoding.DER) for c in [leaf, *chain])
        signed_data = seq(integer(1), der(0x31, alg_seq),
                          seq(oid(authenticode.SPC_INDIRECT_DATA), der(0xA0, indirect)),
                          der(0xA0, certs), der(0x31, signer_info))
        blob = seq(oid(authenticode.SIGNED_DATA), der(0xA0, signed_data))
        entry = struct.pack("<IHH", 8 + len(blob), 0x200, 2) + blob
        entry += b"\0" * (-len(entry) % 8)
        struct.pack_into("<II", data, layout[1], len(data), len(entry))
        return bytes(data + entry)

    def _rfc3161_attr(self, sig_bytes, gen_time, tsa_cert, tsa_key, tsa_chain, *, imprint_bytes=None):
        imprint = hashlib.sha256(sig_bytes if imprint_bytes is None else imprint_bytes).digest()
        tst_info = seq(
            integer(1),
            oid("1.2.3.4"),
            seq(SHA256, der(0x04, imprint)),
            integer(42),
            der(0x18, gen_time.strftime("%Y%m%d%H%M%SZ").encode("ascii")),
        )
        tst_hash = hashlib.sha256(tst_info).digest()
        attrs = (seq(oid("1.2.840.113549.1.9.3"), der(0x31, oid(authenticode.TST_INFO)))
                 + seq(oid(authenticode.MESSAGE_DIGEST), der(0x31, der(0x04, tst_hash))))
        tsa_sig = tsa_key.sign(der(0x31, attrs), padding.PKCS1v15(), hashes.SHA256())
        sid = seq(tsa_cert.issuer.public_bytes(), integer(tsa_cert.serial_number))
        si = seq(integer(1), sid, SHA256, der(0xA0, attrs),
                 seq(oid("1.2.840.113549.1.1.1"), der(0x05, b"")), der(0x04, tsa_sig))
        certs = b"".join(c.public_bytes(serialization.Encoding.DER) for c in [tsa_cert, *tsa_chain])
        sd = seq(integer(1), der(0x31, SHA256),
                 seq(oid(authenticode.TST_INFO), der(0xA0, der(0x04, tst_info))),
                 der(0xA0, certs), der(0x31, si))
        token = seq(oid(authenticode.SIGNED_DATA), der(0xA0, sd))
        return seq(oid(authenticode.RFC3161_TIMESTAMP), der(0x31, token))

    def test_leaf_cert_cannot_act_as_ca_basic_constraints_bypass(self):
        # C1: A TLS leaf cert (ca=False) must never be accepted as an issuer for a forged child cert
        tls_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        tls_leaf = self._make_cert("attacker.example", tls_key, self.root, self.root_key, ca=False,
                                   eku=[x509.oid.ExtendedKeyUsageOID.SERVER_AUTH])
        forged_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        forged = self._make_cert("Microsoft Corporation", forged_key, tls_leaf, tls_key,
                                 eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        path = self.write(self._sign_custom(pe_file(), forged, forged_key, [tls_leaf]))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertNotEqual(result["status"], "valid")
        self.assertEqual(result["status"], "untrusted")

    def test_tls_leaf_eku_rejected_for_code_signing(self):
        # C1: A signer cert with SERVER_AUTH EKU only (no CODE_SIGNING) is rejected
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = self._make_cert("web.example", leaf_key, self.ca, self.ca_key,
                               eku=[x509.oid.ExtendedKeyUsageOID.SERVER_AUTH])
        path = self.write(self._sign_custom(pe_file(), leaf, leaf_key, [self.ca]))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "invalid")

    def test_expired_intermediate_ca_not_valid(self):
        # C1: An expired intermediate CA must not produce a valid chain
        now = datetime.now(timezone.utc)
        exp_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        exp_ca = self._make_cert("Expired CA", exp_key, self.root, self.root_key, ca=True,
                                 not_before=now - timedelta(days=400), not_after=now - timedelta(days=10))
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = self._make_cert("App", leaf_key, exp_ca, exp_key,
                               eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        path = self.write(self._sign_custom(pe_file(), leaf, leaf_key, [exp_ca]))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "untrusted")

    def test_intermediate_without_key_cert_sign_rejected(self):
        # C1: Intermediate with KeyUsage(key_cert_sign=False) must not be trusted
        bad_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        ku = x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                           data_encipherment=False, key_agreement=False, key_cert_sign=False,
                           crl_sign=False, encipher_only=False, decipher_only=False)
        bad_ca = self._make_cert("NoCertSign CA", bad_key, self.root, self.root_key, ca=True, key_usage=ku)
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = self._make_cert("App", leaf_key, bad_ca, bad_key,
                               eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        path = self.write(self._sign_custom(pe_file(), leaf, leaf_key, [bad_ca]))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "untrusted")

    def test_forged_unverified_timestamp_cannot_backdate_expired_cert(self):
        # H2: Forged RFC 3161 timestamp signed by an untrusted key must be ignored
        now = datetime.now(timezone.utc)
        old_time = now - timedelta(days=100)
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        expired_leaf = self._make_cert("Old App", leaf_key, self.ca, self.ca_key,
                                       not_before=now - timedelta(days=200), not_after=now - timedelta(days=10),
                                       eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        rogue_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        rogue_tsa = certificate("Rogue TSA", rogue_key, ca=False)
        path = self.write(self._sign_custom(
            pe_file(), expired_leaf, leaf_key, [self.ca],
            unsigned_attrs=lambda sig: self._rfc3161_attr(sig, old_time, rogue_tsa, rogue_key, [])))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "invalid")
        self.assertIsNone(result["signed_at"])

    def test_verified_rfc3161_timestamp_validates_expired_cert(self):
        # H2: A valid RFC 3161 timestamp from a trusted TSA with TIME_STAMPING EKU validates an expired cert
        now = datetime.now(timezone.utc)
        signed_time = (now - timedelta(hours=12)).replace(microsecond=0)
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        long_ca = self._make_cert("Long CA", ca_key, self.root, self.root_key, ca=True,
                                  not_before=now - timedelta(days=1), not_after=now + timedelta(days=400))
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        expired_leaf = self._make_cert("Signed App", leaf_key, long_ca, ca_key,
                                       not_before=now - timedelta(days=1), not_after=now - timedelta(hours=1),
                                       eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        tsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        tsa_cert = self._make_cert("Trusted TSA", tsa_key, long_ca, ca_key,
                                   not_before=now - timedelta(days=1), not_after=now + timedelta(days=200),
                                   eku=[x509.oid.ExtendedKeyUsageOID.TIME_STAMPING])
        path = self.write(self._sign_custom(
            pe_file(), expired_leaf, leaf_key, [long_ca],
            unsigned_attrs=lambda sig: self._rfc3161_attr(sig, signed_time, tsa_cert, tsa_key, [long_ca])))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "valid", result["reason"])
        self.assertEqual(result["signed_at"], signed_time)

    def test_overlapping_pe_certificate_table_rejected(self):
        # M6: address < security + 8 must be rejected as invalid
        data = bytearray(pe_file())
        security = 0x40 + 24 + 112 + 32
        struct.pack_into("<II", data, security, 0x20, 32)  # overlaps PE headers
        path = self.write(bytes(data))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "invalid")

    def test_sha1_signature_not_reported_valid(self):
        # M6: SHA-1 signatures must not be reported as "valid"
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = self._make_cert("Legacy App", leaf_key, self.ca, self.ca_key,
                               eku=[x509.oid.ExtendedKeyUsageOID.CODE_SIGNING])
        path = self.write(self._sign_custom(pe_file(), leaf, leaf_key, [self.ca], hash_alg="sha1"))
        result = authenticode.check(path, roots_path=self.roots, extra_roots=self.extra)
        self.assertEqual(result["status"], "untrusted")
        self.assertIn("SHA-1", result["reason"])

if __name__ == "__main__":
    unittest.main()
