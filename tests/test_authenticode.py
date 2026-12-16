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


if __name__ == "__main__":
    unittest.main()
