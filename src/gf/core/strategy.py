"""Authentication and invocation strategies for commands."""

from __future__ import annotations

from enum import StrEnum


class Strategy(StrEnum):
    PUBLIC = "public"
    COOKIE = "cookie"
    WEBSOCKET = "ws"
