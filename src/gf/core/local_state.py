"""Persist local guard state.

A stable lock file wraps each read-check-write transaction. Writes go to a temporary
file and replace the target atomically.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

from gf.core.errors import GoofishError


def read_json(path: Path) -> dict[str, Any]:
    """Load a JSON object from `path`, or return an empty dict when the file is missing.

    Raise `GoofishError` when the file is unreadable or holds something other than a
    JSON object. The original file stays in place.
    """
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise GoofishError(
            "Local guard state cannot be read; the original file is kept. "
            "Check the config or restore a backup"
        ) from exc
    if not isinstance(value, dict):
        raise GoofishError(
            "Local guard state has an invalid format; existing state was not cleared"
        )
    return value


def atomic_write(path: Path, value: dict[str, Any]) -> None:
    """Write `value` as JSON through `atomic_write_bytes`."""
    atomic_write_bytes(path, json.dumps(value, allow_nan=False).encode())


def atomic_write_bytes(path: Path, value: bytes) -> None:
    """Write in the same directory and replace atomically so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@contextmanager
def locked_state(path: Path) -> Iterator[dict[str, Any]]:
    """Hold the lock on `path` while the caller reads and mutates the state.

    The body receives the current object. Its changes are written back when the body
    returns and skipped when the body raises. A lock timeout and an `OSError` surface as
    `GoofishError`.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
            value = read_json(path)
            yield value
            atomic_write(path, value)
    except Timeout as exc:
        raise GoofishError(
            "Timed out acquiring the local guard state lock; no write request was sent"
        ) from exc
    except OSError:
        raise GoofishError(
            "Local guard state cannot be persisted; check directory permissions or disk space"
        ) from None
