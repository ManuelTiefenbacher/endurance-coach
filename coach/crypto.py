"""Password-based AES-256-GCM encryption, compatible with the browser's WebCrypto.

Envelope format (JSON):
    {"v": 1, "kdf": "PBKDF2-SHA256", "iter": 600000, "salt": b64, "iv": b64, "ct": b64}
`ct` is ciphertext || 16-byte GCM tag, which is exactly what WebCrypto expects.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 600_000


def _derive_key(password: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def encrypt_json(obj: Any, password: str, iterations: int = ITERATIONS) -> dict[str, Any]:
    if not password:
        raise ValueError("Encryption password must not be empty")
    salt, iv = os.urandom(16), os.urandom(12)
    key = _derive_key(password, salt, iterations)
    plaintext = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, plaintext, None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"v": 1, "kdf": "PBKDF2-SHA256", "iter": iterations, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)}


def decrypt_json(envelope: dict[str, Any], password: str) -> Any:
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ct = base64.b64decode(envelope["ct"])
    key = _derive_key(password, salt, int(envelope.get("iter", ITERATIONS)))
    return json.loads(AESGCM(key).decrypt(iv, ct, None).decode("utf-8"))


def load_encrypted(path: Path, password: str, default: Any = None) -> Any:
    if not path.exists():
        return default
    return decrypt_json(json.loads(path.read_text(encoding="utf-8")), password)


def save_encrypted(path: Path, obj: Any, password: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(encrypt_json(obj, password)), encoding="utf-8")


# ---------------------------------------------------------------- sealed (public-key) envelopes
# The dashboard seals passwords and API keys for one workflow run with the public half of
# SESSION_PRIVATE_KEY (a repository secret), so the plain values never appear in workflow inputs.
# Format: {"v": 1, "alg": "RSA-OAEP-256+A256GCM", "key": b64 RSA-wrapped AES key, "iv": b64, "ct": b64}


def _private_key(pem: str):
    from cryptography.hazmat.primitives import serialization

    return serialization.load_pem_private_key(pem.encode("ascii"), password=None)


def public_key_b64(private_pem: str) -> str:
    """SubjectPublicKeyInfo (DER, base64) - what WebCrypto imports as "spki"."""
    from cryptography.hazmat.primitives import serialization

    der = _private_key(private_pem).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(der).decode("ascii")


def _oaep():
    from cryptography.hazmat.primitives.asymmetric import padding

    return padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def seal_json(obj: Any, public_b64: str) -> dict[str, Any]:
    """Python counterpart of the dashboard's seal() - used by tests."""
    from cryptography.hazmat.primitives import serialization

    pub = serialization.load_der_public_key(base64.b64decode(public_b64))
    key, iv = AESGCM.generate_key(bit_length=256), os.urandom(12)
    ct = AESGCM(key).encrypt(iv, json.dumps(obj).encode("utf-8"), None)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return {"v": 1, "alg": "RSA-OAEP-256+A256GCM", "key": b64(pub.encrypt(key, _oaep())), "iv": b64(iv), "ct": b64(ct)}


def open_sealed(envelope: dict[str, Any], private_pem: str) -> Any:
    key = _private_key(private_pem).decrypt(base64.b64decode(envelope["key"]), _oaep())
    plain = AESGCM(key).decrypt(base64.b64decode(envelope["iv"]), base64.b64decode(envelope["ct"]), None)
    return json.loads(plain.decode("utf-8"))


def new_private_key_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")
