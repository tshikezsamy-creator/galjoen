"""Hashing and signatures.

Addresses are the 32-byte Ed25519 public key, written as 64 hex characters.
A transfer is signed over a canonical JSON body, so two nodes agree on the
exact bytes even if a message's key order differs on the wire.
"""

from __future__ import annotations

import hashlib
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(payload: dict) -> bytes:
    """Stable bytes for signing and for transaction ids."""

    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()


def new_keypair() -> tuple[str, str]:
    private = Ed25519PrivateKey.generate()
    secret = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return secret.hex(), public.hex()


def keypair_from_private(secret: bytes) -> tuple[str, str]:
    private = Ed25519PrivateKey.from_private_bytes(secret)
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return secret.hex(), public.hex()


def public_from_private(private_hex: str) -> str:
    secret = bytes.fromhex(private_hex)
    _private, public = keypair_from_private(secret)
    return public


def sign(private_hex: str, message: bytes) -> str:
    private = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_hex))
    return private.sign(message).hex()


def verify(public_hex: str, signature_hex: str, message: bytes) -> bool:
    try:
        public = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex))
        public.verify(bytes.fromhex(signature_hex), message)
        return True
    except (InvalidSignature, ValueError):
        return False


def is_address(value: str) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        bytes.fromhex(value)
    except ValueError:
        return False
    return True
