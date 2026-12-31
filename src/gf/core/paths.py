"""Resolve per-user directories through platformdirs.

Linux uses the XDG base directories, macOS uses `~/Library`, and Windows uses
`%LOCALAPPDATA%`. `appauthor=False` avoids an extra vendor directory level on Windows.
"""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_cache_dir, user_config_dir, user_state_dir

APP = "gf"


def config_dir() -> Path:
    """Config directory: cookies, the device id, and the external session snapshot."""
    return Path(user_config_dir(APP, appauthor=False))


def state_dir() -> Path:
    """State directory: rate limits, the circuit breaker, the token cache, and lock files."""
    return Path(user_state_dir(APP, appauthor=False))


def cache_dir() -> Path:
    """Cache directory: rebuildable browser profiles."""
    return Path(user_cache_dir(APP, appauthor=False))
