# SPDX-License-Identifier: MIT
"""Authenticode signature of a Windows program (.exe), checked on Omarchy before it runs.

What is checked, as Windows does: the hash of the program (Authenticode hash: the file without its checksum, its
certificate table entry and the table) equals the hash inside the signature; the signed attributes hold the hash
of that content; the signer's certificate signed them and is permitted for code signing; the certificates chain
up to a root certificate authority of this PC (/etc/ssl/certs plus the administrator's EXTRA_ROOTS) with valid
BasicConstraints (CA=True), KeyUsage, ExtendedKeyUsage and validity windows at every hop; the signer's certificate
was valid when the program was signed (time of a cryptographically verified RFC 3161 timestamp when there is one,
else now). SHA-1 signatures are never reported as "valid". Revocation is not checked (no network access here).

Only the first signature of the file is read. .msi files keep their signature in an OLE stream: not checked.
Only reads: nothing here runs or changes the file.
"""
from __future__ import annotations

import hashlib
import struct
from datetime import datetime, timezone

CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
# Code-signing roots the administrator trusts in addition (PEM or DER files): Mozilla's list behind CA_BUNDLE
# leaves out roots meant only for code signing (e.g. GlobalSign Code Signing Root R45), which Windows trusts.
EXTRA_ROOTS = "/etc/omarchy-enterprise/code-signing-roots"
MAX_SIZE = 4 * 1024 ** 3
MAX_SIGNATURE_SIZE = 64 * 1024 ** 2
CHUNK_SIZE = 1 << 20

HASHES = {"1.3.14.3.2.26": "sha1", "2.16.840.1.101.3.4.2.1": "sha256", "2.16.840.1.101.3.4.2.2": "sha384",
          "2.16.840.1.101.3.4.2.3": "sha512"}
SIGNED_DATA = "1.2.840.113549.1.7.2"
SPC_INDIRECT_DATA = "1.3.6.1.4.1.311.2.1.4"
TST_INFO = "1.2.840.113549.1.9.16.1.4"
MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
SIGNING_TIME = "1.2.840.113549.1.9.5"
COUNTER_SIGNATURE = "1.2.840.113549.1.9.6"
RFC3161_TIMESTAMP = "1.3.6.1.4.1.311.3.3.1"
ANY_EXTENDED_KEY_USAGE = "2.5.29.37.0"


class Invalid(Exception):
    """The file carries a signature that does not hold."""


# ------------------------------------------------------------------ minimal DER reader

def _tlv(data, pos, end=None):
    """(tag, value start, value end) of the DER element at pos."""
    end = len(data) if end is None else end
    if pos + 2 > end:
        raise Invalid("truncated signature")
    tag, first = data[pos], data[pos + 1]
    pos += 2
    if first < 0x80:
        length = first
    else:
        count = first & 0x7F
        if count == 0 or count > 4 or pos + count > end:
            raise Invalid("malformed signature")
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    if pos + length > end:
        raise Invalid("truncated signature")
    return tag, pos, pos + length


def _children(data, start, end):
    out, pos = [], start
    while pos < end:
        tag, vs, ve = _tlv(data, pos, end)
        out.append((tag, pos, vs, ve))
        pos = ve
    return out


def _oid(value):
    parts, n = [], 0
    for byte in value:
        n = (n << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(n)
            n = 0
    if not parts:
        raise Invalid("malformed signature")
    first = min(parts[0] // 40, 2)
    return ".".join(map(str, [first, parts[0] - 40 * first] + parts[1:]))


def _expect(data, item, tag):
    if item[0] != tag:
        raise Invalid("malformed signature")
    return item


# ------------------------------------------------------------------ the PE file

def _pe_layout(data, file_size=None):
    """(checksum offset, security directory entry offset, certificate table offset, size) of a PE file."""
    total = len(data) if file_size is None else file_size
    if data[:2] != b"MZ" or len(data) < 0x40:
        raise ValueError("not a Windows program")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if pe + 26 > len(data) or data[pe:pe + 4] != b"PE\0\0":
        raise ValueError("not a Windows program")
    optional = pe + 24
    magic = struct.unpack_from("<H", data, optional)[0]
    if magic not in (0x10B, 0x20B):
        raise ValueError("not a Windows program")
    directories = optional + (96 if magic == 0x10B else 112)
    if directories > len(data):
        raise ValueError("not a Windows program")
    count = struct.unpack_from("<I", data, directories - 4)[0]
    checksum = optional + 64
    security = directories + 4 * 8
    if checksum + 4 > security:
        raise ValueError("not a Windows program")
    if count < 5 or security + 8 > len(data):
        return checksum, security, 0, 0
    address, size = struct.unpack_from("<II", data, security)
    if address:
        if address < security + 8 or address + size > total or size < 8:
            raise Invalid("the certificate table is outside the file")
        if size > MAX_SIGNATURE_SIZE:
            raise Invalid("the certificate table is too large")
    return checksum, security, address, size


def _pe_hash(data, layout, name):
    checksum, security, address, size = layout
    digest = hashlib.new(name)
    digest.update(data[:checksum])
    digest.update(data[checksum + 4:security])
    digest.update(data[security + 8:address])
    digest.update(data[address + size:])
    return digest.digest()


def _update_range(digest, stream, start, end):
    if end <= start:
        return
    stream.seek(start)
    remaining = end - start
    while remaining > 0:
        block = stream.read(min(CHUNK_SIZE, remaining))
        if not block:
            raise Invalid("truncated program file")
        digest.update(block)
        remaining -= len(block)


def _pe_hash_stream(stream, layout, file_size, name):
    checksum, security, address, size = layout
    digest = hashlib.new(name)
    _update_range(digest, stream, 0, checksum)
    _update_range(digest, stream, checksum + 4, security)
    _update_range(digest, stream, security + 8, address)
    _update_range(digest, stream, address + size, file_size)
    return digest.digest()


# ------------------------------------------------------------------ checking

def _name(certificate):
    from cryptography.x509.oid import NameOID
    for oid in (NameOID.COMMON_NAME, NameOID.ORGANIZATION_NAME):
        found = certificate.subject.get_attributes_for_oid(oid)
        if found:
            return str(found[0].value)
    return certificate.subject.rfc4514_string()


def _verify_signature(certificate, signature, data, hash_name):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
    algorithm = {"sha1": hashes.SHA1, "sha256": hashes.SHA256, "sha384": hashes.SHA384, "sha512": hashes.SHA512}[hash_name]()
    key = certificate.public_key()
    if isinstance(key, rsa.RSAPublicKey):
        key.verify(signature, data, padding.PKCS1v15(), algorithm)
    elif isinstance(key, ec.EllipticCurvePublicKey):
        key.verify(signature, data, ec.ECDSA(algorithm))
    else:
        raise Invalid("unsupported signing key")


def _roots(path=CA_BUNDLE, extra=EXTRA_ROOTS):
    import warnings
    from pathlib import Path

    from cryptography import x509
    roots = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # a few roots of the list carry a non-positive serial number
        try:
            with open(path, "rb") as stream:
                roots += x509.load_pem_x509_certificates(stream.read())
        except (OSError, ValueError):
            pass
        try:
            files = sorted(Path(extra).iterdir()) if extra else []
        except OSError:
            files = []
        for file in files:
            if file.suffix.lower() not in (".pem", ".crt", ".cer") or not file.is_file():
                continue
            try:
                content = file.read_bytes()
                roots += (x509.load_pem_x509_certificates(content) if b"-----BEGIN" in content
                          else [x509.load_der_x509_certificate(content)])
            except (OSError, ValueError):
                continue
    return roots


def _issued_by(certificate, issuer):
    try:
        certificate.verify_directly_issued_by(issuer)
        return True
    except Exception:  # noqa: BLE001 - wrong issuer, bad signature or unsupported key: not issued by it
        return False


def _extension(certificate, oid):
    from cryptography import x509
    try:
        return certificate.extensions.get_extension_for_oid(oid).value
    except x509.ExtensionNotFound:
        return None
    except ValueError:
        return False


def _eku_allows(certificate, required_oid, *, require_present=False):
    from cryptography.x509.oid import ExtensionOID
    eku = _extension(certificate, ExtensionOID.EXTENDED_KEY_USAGE)
    if eku is False:
        return False
    if eku is None:
        return not require_present
    allowed = {o.dotted_string for o in eku}
    return required_oid in allowed or ANY_EXTENDED_KEY_USAGE in allowed


def _is_valid_signer(certificate, required_eku, *, require_eku=False):
    from cryptography.x509.oid import ExtensionOID
    ku = _extension(certificate, ExtensionOID.KEY_USAGE)
    if ku is False or (ku is not None and not ku.digital_signature):
        return False
    return _eku_allows(certificate, required_eku, require_present=require_eku)


def _is_valid_ca(certificate, moment, intermediates_below, required_eku):
    from cryptography.x509.oid import ExtensionOID
    if not (certificate.not_valid_before_utc <= moment <= certificate.not_valid_after_utc):
        return False
    bc = _extension(certificate, ExtensionOID.BASIC_CONSTRAINTS)
    if not bc or not bc.ca:
        return False
    if bc.path_length is not None and intermediates_below > bc.path_length:
        return False
    ku = _extension(certificate, ExtensionOID.KEY_USAGE)
    if ku is False or (ku is not None and not ku.key_cert_sign):
        return False
    return _eku_allows(certificate, required_eku, require_present=False)


def _chain(signer, certificates, roots, moment, required_eku):
    """The root this PC knows that the signer's certificate chains up to through valid CAs, or None."""
    current = signer
    visited = {signer.serial_number}
    for depth in range(10):
        root = next((r for r in roots if r.subject == current.issuer
                     and _is_valid_ca(r, moment, depth, required_eku) and _issued_by(current, r)), None)
        if root is not None:
            return root
        issuer = next((c for c in certificates if c is not current and c.serial_number not in visited
                       and c.subject == current.issuer
                       and _is_valid_ca(c, moment, depth, required_eku) and _issued_by(current, c)), None)
        if issuer is None or issuer.subject == current.subject:
            return None
        visited.add(issuer.serial_number)
        current = issuer
    return None


def _time(value_tag, value):
    text = value.decode("ascii", "replace")
    try:
        if value_tag == 0x17:  # UTCTime
            return datetime.strptime(text, "%y%m%d%H%M%SZ").replace(tzinfo=timezone.utc)
        return datetime.strptime(text.split(".")[0].rstrip("Z") + "Z", "%Y%m%d%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _attributes(data, start, end):
    """{oid: [(tag, value start, value end), …]} of a SET OF Attribute."""
    out = {}
    for attribute in _children(data, start, end):
        _expect(data, attribute, 0x30)
        parts = _children(data, attribute[2], attribute[3])
        if len(parts) != 2:
            raise Invalid("malformed signature")
        key = _oid(data[parts[0][2]:parts[0][3]])
        out[key] = [(t, vs, ve) for t, _p, vs, ve in _children(data, parts[1][2], parts[1][3])]
    return out


def _verify_cms_signer(data, signed, content_bytes):
    """Verifies the first SignerInfo of a CMS SignedData over content_bytes.
    Returns (signer_cert, certificates, signer_hash, signature_bytes, unsigned_attrs_or_None)."""
    from cryptography import x509
    if not signed["certificates"]:
        raise Invalid("the signature has no certificates")
    certificates = []
    for _tag, pos, _vs, ve in _children(data, signed["certificates"][2], signed["certificates"][3]):
        try:
            certificates.append(x509.load_der_x509_certificate(data[pos:ve]))
        except ValueError:
            continue
    if not signed["signers"]:
        raise Invalid("the signature has no signer")
    signer_info = _children(data, signed["signers"][0][2], signed["signers"][0][3])
    sid = _children(data, *_expect(data, signer_info[1], 0x30)[2:4])
    serial = int.from_bytes(data[sid[1][2]:sid[1][3]], "big", signed=True)
    issuer_der = data[sid[0][1]:sid[0][3]]
    signer = next((c for c in certificates if c.serial_number == serial
                   and c.issuer.public_bytes() == issuer_der), None)
    if signer is None:
        raise Invalid("the signer's certificate is missing")
    attrs = next((s for s in signer_info if s[0] == 0xA0), None)
    if attrs is None:
        raise Invalid("the signature has no signed attributes")
    digest_algorithm = _children(data, *_expect(data, signer_info[2], 0x30)[2:4])[0]
    signer_hash = HASHES.get(_oid(data[digest_algorithm[2]:digest_algorithm[3]]))
    if not signer_hash:
        raise Invalid("unsupported hash algorithm")
    values = _attributes(data, attrs[2], attrs[3])
    digests = values.get(MESSAGE_DIGEST) or []
    content_hash = hashlib.new(signer_hash, content_bytes).digest()
    if not digests or data[digests[0][1]:digests[0][2]] != content_hash:
        raise Invalid("the signed attributes do not match the signature's content")
    signature = next((s for s in signer_info[signer_info.index(attrs) + 1:] if s[0] == 0x04), None)
    if signature is None:
        raise Invalid("the signature value is missing")
    sig_bytes = data[signature[2]:signature[3]]
    signed_attributes = b"\x31" + data[attrs[1] + 1:attrs[3]]
    try:
        _verify_signature(signer, sig_bytes, signed_attributes, signer_hash)
    except Invalid:
        raise
    except Exception:  # noqa: BLE001 - cryptography raises InvalidSignature and others
        raise Invalid("the signer's signature does not hold") from None
    unsigned = next((s for s in signer_info if s[0] == 0xA1), None)
    return signer, certificates, signer_hash, sig_bytes, unsigned


def _signing_time(data, unsigned, encrypted_digest, roots):
    """Verified signing time from an RFC 3161 timestamp bound to encrypted_digest and chained to roots, or None.
    Unverified timestamps (including legacy unsigned countersignatures) are ignored."""
    from cryptography.x509.oid import ExtendedKeyUsageOID
    tsa_eku = ExtendedKeyUsageOID.TIME_STAMPING.dotted_string
    for _tag, vs, ve in unsigned.get(RFC3161_TIMESTAMP, []):
        try:
            signed = _signed_data(data, vs, ve)
            if signed["type"] != TST_INFO:
                continue
            content = data[signed["content"][0]:signed["content"][1]]
            tag, tst_vs, tst_ve = _tlv(content, 0)
            if tag != 0x04:  # OCTET STRING wrapping TSTInfo
                continue
            tst_bytes = content[tst_vs:tst_ve]
            tst_seq = _children(tst_bytes, 0, len(tst_bytes))
            if not tst_seq or tst_seq[0][0] != 0x30:
                continue
            fields = _children(tst_bytes, tst_seq[0][2], tst_seq[0][3])
            if len(fields) < 5:
                continue
            # TSTInfo: version(0), policy(1), messageImprint(2), serialNumber(3), genTime(4)
            imprint = _children(tst_bytes, *_expect(tst_bytes, fields[2], 0x30)[2:4])
            if len(imprint) != 2 or imprint[1][0] != 0x04:
                continue
            imprint_alg = _children(tst_bytes, *_expect(tst_bytes, imprint[0], 0x30)[2:4])
            imprint_hash = HASHES.get(_oid(tst_bytes[imprint_alg[0][2]:imprint_alg[0][3]]))
            if not imprint_hash or imprint_hash == "sha1":
                continue
            expected_imprint = hashlib.new(imprint_hash, encrypted_digest).digest()
            if tst_bytes[imprint[1][2]:imprint[1][3]] != expected_imprint:
                continue
            if fields[4][0] != 0x18:
                continue
            gen_time = _time(0x18, tst_bytes[fields[4][2]:fields[4][3]])
            if gen_time is None:
                continue
            tsa_cert, tsa_certs, tsa_hash, _sig, _u = _verify_cms_signer(data, signed, tst_bytes)
            if tsa_hash == "sha1":
                continue
            if not (tsa_cert.not_valid_before_utc <= gen_time <= tsa_cert.not_valid_after_utc):
                continue
            if not _is_valid_signer(tsa_cert, tsa_eku, require_eku=True):
                continue
            if _chain(tsa_cert, tsa_certs, roots, gen_time, tsa_eku) is None:
                continue
            return gen_time
        except (Invalid, IndexError, ValueError):
            continue
    return None


def _signed_data(data, start, end):
    """The parts of a CMS SignedData ContentInfo between start and end."""
    content_info = _children(data, start, end)
    if content_info and content_info[0][0] == 0x30 and len(content_info) == 1:
        content_info = _children(data, content_info[0][2], content_info[0][3])
    if len(content_info) != 2 or _oid(data[content_info[0][2]:content_info[0][3]]) != SIGNED_DATA:
        raise Invalid("not a signature")
    signed = _children(data, *_expect(data, _children(data, content_info[1][2], content_info[1][3])[0], 0x30)[2:4])
    if len(signed) < 4:
        raise Invalid("malformed signature")
    encap = _children(data, *_expect(data, signed[2], 0x30)[2:4])
    content_type = _oid(data[encap[0][2]:encap[0][3]])
    if len(encap) < 2 or encap[1][0] != 0xA0:
        raise Invalid("the signature has no content")
    inner = _children(data, encap[1][2], encap[1][3])[0]
    certificates = next((c for c in signed[3:] if c[0] == 0xA0), None)
    signer_infos = _expect(data, signed[-1], 0x31)
    return {"type": content_type, "content": (inner[1], inner[3]), "content_value": (inner[2], inner[3]),
            "certificates": certificates, "signers": _children(data, signer_infos[2], signer_infos[3])}


def check(path, *, roots_path=CA_BUNDLE, extra_roots=EXTRA_ROOTS, now=None):
    """{"status", "signer", "issuer", "root", "signed_at", "reason"} for a program file. status: "valid" (intact
    and issued under a root of this PC), "untrusted" (intact, root unknown here or weak hash), "invalid" (changed
    after signing, or a broken signature), "unsigned", "not-checked" (not an .exe)."""
    from pathlib import Path
    from cryptography.x509.oid import ExtendedKeyUsageOID
    path = Path(path)
    result = {"status": "not-checked", "signer": "", "issuer": "", "root": "", "signed_at": None, "reason": ""}
    if path.suffix.lower() == ".ps1":
        result["reason"] = "Windows checks the signature of PowerShell scripts (execution policy)"
        return result
    if path.suffix.lower() != ".exe":
        result["reason"] = "the signature of this kind of file is not checked"
        return result
    file_size = path.stat().st_size
    if file_size > MAX_SIZE:
        result["reason"] = "the file is too large to check"
        return result
    roots = _roots(roots_path, extra_roots)
    code_eku = ExtendedKeyUsageOID.CODE_SIGNING.dotted_string
    with open(path, "rb") as stream:
        header = stream.read(min(file_size, 65536))
        try:
            layout = _pe_layout(header, file_size=file_size)
        except (ValueError, Invalid) as error:
            return dict(result, status="invalid", reason=str(error))
        _checksum, _security, address, size = layout
        if not address:
            return dict(result, status="unsigned", reason="the program carries no signature")
        try:
            stream.seek(address)
            cert_table = stream.read(size)
            if len(cert_table) != size:
                raise Invalid("truncated signature")
            length, _revision, kind = struct.unpack_from("<IHH", cert_table, 0)
            if kind != 2 or length > size or length < 8:  # WIN_CERT_TYPE_PKCS_SIGNED_DATA
                raise Invalid("unsupported signature type")
            _tag, _vs, end = _tlv(cert_table, 8, length)  # the table is padded to 8 bytes after it
            signed = _signed_data(cert_table, 8, end)
            if signed["type"] != SPC_INDIRECT_DATA:
                raise Invalid("not an Authenticode signature")
            # SpcIndirectDataContent: SEQUENCE { data, DigestInfo SEQUENCE { AlgorithmIdentifier, OCTET STRING } }
            indirect = _children(cert_table, *signed["content_value"])
            digest_info = _children(cert_table, *_expect(cert_table, indirect[1], 0x30)[2:4])
            algorithm = _children(cert_table, *_expect(cert_table, digest_info[0], 0x30)[2:4])
            hash_name = HASHES.get(_oid(cert_table[algorithm[0][2]:algorithm[0][3]]))
            if not hash_name:
                raise Invalid("unsupported hash algorithm")
            if cert_table[digest_info[1][2]:digest_info[1][3]] != _pe_hash_stream(stream, layout, file_size, hash_name):
                raise Invalid("the program was changed after it was signed (its hash differs)")
            # Authenticode hashes the content of SpcIndirectDataContent without its own tag and length
            content_bytes = cert_table[signed["content_value"][0]:signed["content_value"][1]]
            signer, certificates, signer_hash, sig_bytes, unsigned = _verify_cms_signer(
                cert_table, signed, content_bytes)
            signed_at = (_signing_time(cert_table, _attributes(cert_table, unsigned[2], unsigned[3]),
                                       sig_bytes, roots)
                         if unsigned else None)
        except (Invalid, IndexError, struct.error, OSError) as error:
            return dict(result, status="invalid",
                        reason=str(error) if isinstance(error, Invalid) else "malformed signature")
    result.update(signer=_name(signer), issuer=_name_of_issuer(signer), signed_at=signed_at)
    if not _is_valid_signer(signer, code_eku, require_eku=False):
        return dict(result, status="invalid", reason="the signer's certificate is not valid for code signing")
    moment = signed_at or now or datetime.now(timezone.utc)
    if not signer.not_valid_before_utc <= moment <= signer.not_valid_after_utc:
        return dict(result, status="invalid", reason="the signer's certificate was not valid when the program was signed"
                    if signed_at else "the signer's certificate has expired and the signature has no timestamp")
    if hash_name == "sha1" or signer_hash == "sha1":
        return dict(result, status="untrusted",
                    reason="the signature uses SHA-1, which is no longer considered secure")
    root = _chain(signer, certificates, roots, moment, code_eku)
    if root is None:
        return dict(result, status="untrusted",
                    reason="the signature is intact, but its certificate does not chain up to a root authority of this PC")
    result.update(status="valid", root=_name(root))
    return result


def _name_of_issuer(certificate):
    from cryptography.x509.oid import NameOID
    found = certificate.issuer.get_attributes_for_oid(NameOID.COMMON_NAME)
    return str(found[0].value) if found else certificate.issuer.rfc4514_string()


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()
