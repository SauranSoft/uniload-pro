"""Minimal OpenPGP (RFC 4880 / RFC 9580 v4) verification of detached RSA signatures.

Only what is needed to check a project's signed checksum file against a public key that is
built into UniLoad Pro: v4 RSA keys and subkeys, v4 binary-document signatures with SHA-256
or SHA-512. Anything else is rejected. No external GPG installation is required.

The trust anchor is the key block compiled into the program: every primary key and subkey in
it is trusted, so subkey binding signatures are not re-checked. Key rotation by the upstream
project requires a program update, which is the intended behaviour.
"""

from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import dataclass
from typing import Final

_TAG_SIGNATURE: Final[int] = 2
_TAG_PUBLIC_KEY: Final[int] = 6
_TAG_PUBLIC_SUBKEY: Final[int] = 14
_ALGO_RSA: Final[frozenset[int]] = frozenset({1, 3})  # RSA (Encrypt or) Sign, RSA Sign-Only
_SIG_TYPE_BINARY: Final[int] = 0x00
_SUBPACKET_CREATION_TIME: Final[int] = 2
_SUBPACKET_ISSUER: Final[int] = 16
_SUBPACKET_ISSUER_FINGERPRINT: Final[int] = 33
_MIN_RSA_BITS: Final[int] = 2048

# DER DigestInfo prefixes for EMSA-PKCS1-v1_5 (RFC 8017, section 9.2)
_HASHES: Final[dict[int, tuple[str, bytes]]] = {
    8: ("sha256", bytes.fromhex("3031300d060960864801650304020105000420")),
    10: ("sha512", bytes.fromhex("3051300d060960864801650304020305000440")),
}


class OpenPGPError(ValueError):
    """The key or signature is malformed, unsupported, or does not verify."""


@dataclass(frozen=True, slots=True)
class RsaKey:
    """One RSA public key or subkey with its v4 fingerprint."""

    fingerprint: bytes
    n: int
    e: int

    @property
    def key_id(self) -> bytes:
        return self.fingerprint[-8:]


@dataclass(frozen=True, slots=True)
class SignatureInfo:
    """What a verified signature says about itself."""

    signer_fingerprint: str
    created: int
    hash_name: str


def dearmor(data: bytes) -> bytes:
    """Return the binary content of an ASCII-armored block, or data unchanged if binary."""
    text = data.lstrip()
    if not text.startswith(b"-----BEGIN PGP"):
        return data
    try:
        lines = text.decode("ascii").splitlines()
    except UnicodeDecodeError as exc:
        raise OpenPGPError("Broken ASCII armor.") from exc
    body: list[str] = []
    in_body = False
    for line in lines[1:]:
        stripped = line.strip()
        if stripped.startswith("-----END PGP"):
            break
        if not in_body:
            # Armor headers end with an empty line
            if stripped == "" or ":" not in stripped:
                in_body = True
                if stripped:
                    body.append(stripped)
            continue
        if stripped.startswith("="):
            continue  # CRC-24 checksum line; integrity is covered by the signature itself
        body.append(stripped)
    try:
        return base64.b64decode("".join(body), validate=True)
    except ValueError as exc:
        raise OpenPGPError("Broken ASCII armor.") from exc


def _packets(data: bytes) -> list[tuple[int, bytes]]:
    """Split binary OpenPGP data into (tag, body) packets."""
    packets: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(data):
        header = data[pos]
        if not header & 0x80:
            raise OpenPGPError("Invalid packet header.")
        pos += 1
        if header & 0x40:  # New format
            tag = header & 0x3F
            first = _byte(data, pos)
            if first < 192:
                length, pos = first, pos + 1
            elif first < 224:
                length = ((first - 192) << 8) + _byte(data, pos + 1) + 192
                pos += 2
            elif first == 255:
                length = _uint32(data, pos + 1)
                pos += 5
            else:
                raise OpenPGPError("Partial-length packets are not supported.")
        else:  # Old format
            tag = (header >> 2) & 0x0F
            length_type = header & 0x03
            if length_type == 3:
                raise OpenPGPError("Indeterminate-length packets are not supported.")
            size = (1, 2, 4)[length_type]
            if pos + size > len(data):
                raise OpenPGPError("Truncated packet header.")
            length = int.from_bytes(data[pos : pos + size], "big")
            pos += size
        if pos + length > len(data):
            raise OpenPGPError("Truncated packet.")
        packets.append((tag, data[pos : pos + length]))
        pos += length
    return packets


def _byte(data: bytes, pos: int) -> int:
    if pos >= len(data):
        raise OpenPGPError("Truncated data.")
    return data[pos]


def _uint32(data: bytes, pos: int) -> int:
    if pos + 4 > len(data):
        raise OpenPGPError("Truncated data.")
    return int.from_bytes(data[pos : pos + 4], "big")


def _read_mpi(data: bytes, pos: int) -> tuple[int, int]:
    if pos + 2 > len(data):
        raise OpenPGPError("Truncated MPI.")
    bits = struct.unpack(">H", data[pos : pos + 2])[0]
    size = (bits + 7) // 8
    end = pos + 2 + size
    if end > len(data):
        raise OpenPGPError("Truncated MPI.")
    return int.from_bytes(data[pos + 2 : end], "big"), end


def _parse_rsa_key(body: bytes) -> RsaKey | None:
    """Return the RSA key in a v4 public (sub)key packet; None for other key types."""
    if len(body) < 6 or body[0] != 4:
        return None
    if body[5] not in _ALGO_RSA:
        return None
    n, pos = _read_mpi(body, 6)
    e, pos = _read_mpi(body, pos)
    material = body[:pos]
    # SHA-1 is how RFC 4880 defines v4 fingerprints (an identifier, not a security check)
    fingerprint = hashlib.sha1(
        b"\x99" + struct.pack(">H", len(material)) + material, usedforsecurity=False
    ).digest()
    return RsaKey(fingerprint=fingerprint, n=n, e=e)


def load_public_keys(key_block: bytes) -> list[RsaKey]:
    """Return every v4 RSA primary key and subkey in an (armored) key block."""
    keys = [
        key
        for tag, body in _packets(dearmor(key_block))
        if tag in (_TAG_PUBLIC_KEY, _TAG_PUBLIC_SUBKEY)
        if (key := _parse_rsa_key(body)) is not None
    ]
    if not keys:
        raise OpenPGPError("The key block holds no usable RSA key.")
    return keys


def _subpackets(data: bytes) -> list[tuple[int, bytes]]:
    items: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(data):
        first = data[pos]
        if first < 192:
            length, pos = first, pos + 1
        elif first < 255:
            length = ((first - 192) << 8) + _byte(data, pos + 1) + 192
            pos += 2
        else:
            length = _uint32(data, pos + 1)
            pos += 5
        if length < 1 or pos + length > len(data):
            raise OpenPGPError("Broken signature subpacket.")
        items.append((data[pos] & 0x7F, data[pos + 1 : pos + length]))
        pos += length
    return items


def verify_detached(data: bytes, signature: bytes, keys: list[RsaKey]) -> SignatureInfo:
    """Verify a detached v4 RSA signature over data; raise OpenPGPError if it does not hold."""
    sig_packets = [body for tag, body in _packets(dearmor(signature)) if tag == _TAG_SIGNATURE]
    if len(sig_packets) != 1:
        raise OpenPGPError("Expected exactly one signature.")
    body = sig_packets[0]
    if len(body) < 6 or body[0] != 4:
        raise OpenPGPError("Only version 4 signatures are supported.")
    sig_type, pub_algo, hash_algo = body[1], body[2], body[3]
    if sig_type != _SIG_TYPE_BINARY:
        raise OpenPGPError("Not a signature over a binary document.")
    if pub_algo not in _ALGO_RSA:
        raise OpenPGPError("Only RSA signatures are supported.")
    if hash_algo not in _HASHES:
        raise OpenPGPError("Only SHA-256 and SHA-512 signatures are supported.")
    hash_name, digest_info = _HASHES[hash_algo]

    hashed_len = struct.unpack(">H", body[4:6])[0]
    hashed_end = 6 + hashed_len
    if hashed_end + 2 > len(body):
        raise OpenPGPError("Truncated signature.")
    hashed = _subpackets(body[6:hashed_end])
    unhashed_len = struct.unpack(">H", body[hashed_end : hashed_end + 2])[0]
    unhashed_end = hashed_end + 2 + unhashed_len
    unhashed = _subpackets(body[hashed_end + 2 : unhashed_end])
    left16 = body[unhashed_end : unhashed_end + 2]
    signature_value, _ = _read_mpi(body, unhashed_end + 2)

    created = next(
        (
            struct.unpack(">I", value)[0]
            for kind, value in hashed
            if kind == _SUBPACKET_CREATION_TIME and len(value) == 4
        ),
        None,
    )
    if created is None:
        raise OpenPGPError("The signature has no creation time.")

    # Hashed part: document, then the signature's own hashed fields, then the v4 trailer
    hashed_section = body[:hashed_end]
    hasher = hashlib.new(hash_name)
    hasher.update(data)
    hasher.update(hashed_section)
    hasher.update(b"\x04\xff" + struct.pack(">I", len(hashed_section)))
    digest = hasher.digest()
    if digest[:2] != left16:
        raise OpenPGPError("The signature does not match the data.")

    issuer_fps = {v[1:] for t, v in hashed + unhashed if t == _SUBPACKET_ISSUER_FINGERPRINT and v}
    issuer_ids = {v for t, v in hashed + unhashed if t == _SUBPACKET_ISSUER and len(v) == 8}
    candidates = [
        key
        for key in keys
        if key.fingerprint in issuer_fps or key.key_id in issuer_ids
    ] or keys

    for key in candidates:
        if key.n.bit_length() < _MIN_RSA_BITS:
            continue
        size = (key.n.bit_length() + 7) // 8
        if signature_value >= key.n:
            continue
        expected = digest_info + digest
        padding = size - len(expected) - 3
        if padding < 8:
            continue
        encoded = b"\x00\x01" + b"\xff" * padding + b"\x00" + expected
        recovered = pow(signature_value, key.e, key.n).to_bytes(size, "big")
        if recovered == encoded:
            return SignatureInfo(
                signer_fingerprint=key.fingerprint.hex().upper(),
                created=created,
                hash_name=hash_name,
            )
    raise OpenPGPError("The signature was not made by the trusted key.")
