"""MTOP signing, device IDs, IM message IDs, and legacy push decoding, all in process.

Behavior matches the web JavaScript. Running in process avoids starting a Node process
per call, since a session list can decode hundreds of push payloads.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import math
import random
import re
import struct
import threading
import time
from typing import Any

_APP_KEY = "34839810"
_ms_lock = threading.Lock()
_last_ms = 0
_NON_BASE64 = re.compile(r"[^A-Za-z0-9+/]")


def generate_sign(t: str, token: str, data: str) -> str:
    """Return the MD5 hex digest of `token&t&appKey&data`."""
    raw = f"{token}&{t}&{_APP_KEY}&{data}"
    return hashlib.md5(raw.encode("utf-8"), usedforsecurity=False).hexdigest()


def generate_device_id(user_id: str) -> str:
    """Return an uppercase UUIDv4-shaped ID with the user ID appended."""
    chars = [random.choice("0123456789ABCDEF") for _ in range(36)]
    for i in (8, 13, 18, 23):
        chars[i] = "-"
    chars[14] = "4"
    chars[19] = random.choice("89AB")
    return f"{''.join(chars)}-{user_id}"


def _unique_ms() -> int:
    """Return a strictly increasing millisecond timestamp for this process.

    Values must not repeat within one millisecond, or responses pair with the wrong
    request.
    """
    global _last_ms
    with _ms_lock:
        _last_ms = max(time.time_ns() // 1_000_000, _last_ms + 1)
        return _last_ms


def generate_mid() -> str:
    """Return an IM mid shaped like `<random digits><stamp> 0`."""
    return f"{random.randrange(1000)}{_unique_ms()} 0"


def generate_uuid() -> str:
    """Return an IM message UUID shaped like `-<stamp>1`."""
    return f"-{_unique_ms()}1"


# token -> struct format. 64-bit integers are handled separately: the web client turns
# them into strings to avoid JS precision loss.
_NUMBERS = {
    0xCA: ">f",
    0xCB: ">d",
    0xCC: ">B",
    0xCD: ">H",
    0xCE: ">I",
    0xD0: ">b",
    0xD1: ">h",
    0xD2: ">i",
}
_INT64 = {0xCF: ">Q", 0xD3: ">q"}
_STRINGS = {0xD9: ">B", 0xDA: ">H", 0xDB: ">I"}
_ARRAYS = {0xDC: ">H", 0xDD: ">I"}
_MAPS = {0xDE: ">H", 0xDF: ">I"}
_CONSTANTS = {0xC0: None, 0xC2: False, 0xC3: True}


class _Reader:
    """MessagePack reader that produces the same Python values as the web JSON result."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, size: int) -> bytes:
        end = self.pos + size
        if end > len(self.data):
            raise ValueError("Push data is truncated")
        chunk = self.data[self.pos : end]
        self.pos = end
        return chunk

    def number(self, fmt: str) -> Any:
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self, size: int) -> str:
        return self.take(size).decode("utf-8", errors="replace")

    def array(self, size: int) -> list[Any]:
        return [self.value() for _ in range(size)]

    def map(self, size: int) -> dict[str, Any]:
        result = {}
        for _ in range(size):
            key = self.value()
            if isinstance(key, (dict, list)):
                raise ValueError("Push data has an invalid key type")
            # JSON object keys must be strings; booleans and null follow the JS spelling.
            result[key if isinstance(key, str) else _js_key(key)] = self.value()
        return result

    def value(self) -> Any:
        token = self.take(1)[0]
        if token < 0x80:
            return token
        if token < 0x90:
            return self.map(token & 0x0F)
        if token < 0xA0:
            return self.array(token & 0x0F)
        if token < 0xC0:
            return self.string(token & 0x1F)
        if token >= 0xE0:
            return token - 256
        if token in _CONSTANTS:
            return _CONSTANTS[token]
        if fmt := _INT64.get(token):
            return str(self.number(fmt))
        if fmt := _NUMBERS.get(token):
            return _js_number(self.number(fmt))
        if fmt := _STRINGS.get(token):
            return self.string(self.number(fmt))
        if fmt := _ARRAYS.get(token):
            return self.array(self.number(fmt))
        if fmt := _MAPS.get(token):
            return self.map(self.number(fmt))
        raise ValueError(f"Unsupported push data type 0x{token:02x}")


def _js_number(value: int | float) -> int | float | None:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value.is_integer():
            return int(value)
    return value


def _js_key(value: int | float | bool | None) -> str:
    if value is None:
        return "null"
    return str(value).lower() if isinstance(value, bool) else str(value)


def decode_push(data: str) -> Any:
    """Decode a legacy push payload: base64(MessagePack). Raise ValueError on invalid data."""
    text = _NON_BASE64.sub("", data)
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error as exc:
        raise ValueError("Push data is not valid base64") from exc
    reader = _Reader(raw)
    value = reader.value()
    if reader.pos != len(raw):
        raise ValueError("Push data has trailing bytes")
    return value
