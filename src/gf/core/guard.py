"""Atomically persist per-account circuit break state.

Legacy shared break state expires on its own. A manual reset changes only local state.
"""

from __future__ import annotations

import hashlib
import math
import os
import time
from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock

from gf.core import paths
from gf.core.errors import GoofishError, RiskControlError
from gf.core.local_state import atomic_write, locked_state

STATE_PATH = paths.state_dir() / "circuit.json"
DEFAULT_BREAK_MINUTES = 10


def _path() -> Path:
    return Path(os.environ.get("GOOFISH_GUARD_PATH", str(STATE_PATH))).expanduser()


def _break_seconds() -> int:
    try:
        return max(
            60, int(os.environ.get("GOOFISH_CIRCUIT_BREAK_MINUTES", DEFAULT_BREAK_MINUTES)) * 60
        )
    except ValueError:
        return DEFAULT_BREAK_MINUTES * 60


def _key(account: str) -> str:
    return hashlib.sha256(account.encode()).hexdigest()


def _validate(state: dict) -> None:
    values = state.get("accounts", {})
    if not isinstance(values, dict) or any(not isinstance(key, str) for key in values):
        raise GoofishError("Circuit breaker state has an invalid format; the state was not cleared")
    for value in [state.get("until", 0), *values.values()]:
        if (
            isinstance(value, bool)
            or not isinstance(value, (float, int))
            or not math.isfinite(value)
        ):
            raise GoofishError(
                "Circuit breaker timestamp has an invalid format; no write request was sent"
            )


def check(*, account: str = "") -> None:
    """Raise `RiskControlError` while a break for the account is still active.

    Compare the shared `until` field with the deadline stored for `account` and use
    the later one. The error message carries the remaining seconds.
    """
    with locked_state(_path()) as state:
        _validate(state)
        until = max(state.get("until", 0), state.get("accounts", {}).get(_key(account), 0))
        if until and time.time() < until:
            remain = max(1, int(until - time.time()))
            raise RiskControlError(
                f"Risk-control circuit breaker active; {remain}s left. Wait for the "
                "cooldown, or check the account and run auth reset-guard."
            )


def trip(reason: str = "", *, account: str = "") -> None:
    """Persist a break that lasts `GOOFISH_CIRCUIT_BREAK_MINUTES`.

    Store the deadline under the hashed `account` when one is given, and in the shared
    `until` field otherwise. An invalid existing state raises `GoofishError` before any
    break is written.
    """
    with locked_state(_path()) as state:
        _validate(state)
        until = time.time() + _break_seconds()
        if account:
            state.setdefault("accounts", {})[_key(account)] = until
        else:
            state["until"] = until


def reset() -> None:
    """Clear the local circuit break state.

    Write an empty object under the state lock, dropping the shared and the
    per-account deadlines.
    """
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
        atomic_write(path, {})


@contextmanager
def watch(*, account: str = ""):
    """Check the breaker, then trip it when the body reports risk control.

    Re-raise the `RiskControlError` unchanged. When persisting the break fails, append
    a hint that tells the operator to stop writing and inspect the guard directory.
    """
    check(account=account)
    try:
        yield
    except RiskControlError as exc:
        try:
            trip(account=account)
        except GoofishError:
            exc.args = (
                str(exc)
                + "; the local circuit breaker could not be persisted. "
                "Stop writing and check the guard directory",
            )
        raise
