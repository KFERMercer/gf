"""Encrypt cookie files with Fernet (AES-128-CBC, HMAC-SHA256) and a PBKDF2 machine key.

The key derives from the hostname and the username, so no password is needed. The same
machine derives the same key every time, and another machine derives a different one, so
a cookie file does not move between machines.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import platform
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

_SALT = b"gf-cli-cookie-enc-v1"
_ITERATIONS = 480_000


@lru_cache(maxsize=1)
def _derive_key(identity: str) -> bytes:
    """One identity always derives the same key, so a command that touches the login state
    several times derives it once."""
    dk = hashlib.pbkdf2_hmac("sha256", identity.encode(), _SALT, _ITERATIONS)
    return base64.urlsafe_b64encode(dk)


def _machine_key() -> bytes:
    return _derive_key(f"{platform.node()}:{getpass.getuser()}:gf-cli")


def encrypt_cookies(data: dict | list) -> bytes:
    payload = json.dumps(data, ensure_ascii=False).encode()
    return Fernet(_machine_key()).encrypt(payload)


def decrypt_cookies(raw: bytes) -> dict | list:
    try:
        plain = Fernet(_machine_key()).decrypt(raw)
    except InvalidToken as e:
        raise ValueError("cookie 解密失败（可能在其他机器上加密的）") from e
    return json.loads(plain)
