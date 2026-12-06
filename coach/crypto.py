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
