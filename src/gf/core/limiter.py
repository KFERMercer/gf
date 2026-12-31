"""Rate limit per account and business bucket.

The read, check, and write steps run under one lock. Failed write attempts do not
refund their budget.
"""

from __future__ import annotations

import hashlib
import math
import os
import time
from contextlib import contextmanager
from pathlib import Path

from gf.core import paths
from gf.core.errors import GoofishError, RateLimitedError
from gf.core.local_state import locked_state

STATE_PATH = paths.state_dir() / "limiter.json"
DEFAULT_WRITE_RPM = 1
DEFAULT_MEDIA_RPM = 9


def _rpm(bucket: str = "") -> int:
    variable = "GOOFISH_MEDIA_WRITE_RPM" if bucket == "media.write" else "GOOFISH_WRITE_RPM"
    default = DEFAULT_MEDIA_RPM if bucket == "media.write" else DEFAULT_WRITE_RPM
    try:
        return max(1, int(os.environ.get(variable, default)))
    except ValueError:
        return default


def check(bucket: str, *, account: str = "") -> None:
    """Raise `RateLimitedError` when the bucket has no budget left, else record one hit.

    The window is 60 seconds and the limit comes from `_rpm(bucket)`. With an `account`,
    the hits under the per-account key and under the bare bucket name are counted
    together. The error carries `retry_after`.
    """
    window = 60.0
    rpm = _rpm(bucket)
    path = Path(os.environ.get("GOOFISH_LIMITER_PATH", str(STATE_PATH))).expanduser()
    key = f"account/{hashlib.sha256(account.encode()).hexdigest()}/{bucket}" if account else bucket
    with locked_state(path) as state:
        now = time.time()
        for name, values in state.items():
            if (
                not isinstance(name, str)
                or not isinstance(values, list)
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, (float, int))
                    or not math.isfinite(value)
                    or value < 0
                    for value in values
                )
            ):
                raise GoofishError(
                    "Rate limit state has an invalid format; the budget was not cleared "
                    "and no write request was sent"
                )
        hits = [t for t in state.get(key, []) if now - t < window]
        # Legacy state has no account field, so recent shared budget must still expire on its
        # own; an upgrade must not reset it.
        legacy = [t for t in state.get(bucket, []) if now - t < window] if account else []
        active = sorted(hits + legacy)
        if len(active) >= rpm:
            wait = max(0, window - (now - active[0]))
            error = RateLimitedError(
                f"Rate limited: bucket={bucket} allows {rpm} per {window:.0f}s; wait {wait:.1f}s"
            )
            error.retry_after = wait
            raise error
        state[key] = hits + [now]


@contextmanager
def acquire(bucket: str, *, account: str = ""):
    """Reserve one write for the bucket, then yield to the caller.

    `check` consumes the budget before the body runs, so a failed attempt does not
    refund it.
    """
    check(bucket, account=account)
    yield
