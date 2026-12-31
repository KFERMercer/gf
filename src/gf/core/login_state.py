"""Probe the stored login state for the auth commands."""

from typing import Any

from gf.core import Session
from gf.core.mtop import call

_LOGIN_USER_API = "mtop.taobao.idlemessage.pc.loginuser.get"
_REDACTED = "**REDACTED**"
_SENSITIVE_FIELDS = ("unb", "tracknick", "nick")


def _redact(result: dict[str, Any], show_sensitive: bool) -> dict[str, Any]:
    if show_sensitive:
        return result
    redacted = dict(result)
    for field in _SENSITIVE_FIELDS:
        if redacted.get(field):
            redacted[field] = _REDACTED
    return redacted


def check_login_state(session: Session, *, show_sensitive: bool = False) -> dict[str, Any]:
    """Probe the login state without triggering automatic refresh."""
    try:
        raw = call(
            session,
            api=_LOGIN_USER_API,
            data={},
            version="1.0",
            spm_cnt="a21ybx.im.0.0",
            _auto_refresh=False,
        )
        user = raw.get("data", {}) or {}
        result = {
            "unb": session.unb,
            "tracknick": session.tracknick,
            "nick": user.get("nick", ""),
            "valid": True,
        }
    except Exception as e:
        result = {
            "unb": session.unb,
            "tracknick": session.tracknick,
            "nick": "",
            "valid": False,
            "error": str(e),
        }
    return _redact(result, show_sensitive)
