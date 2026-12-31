"""Check the stored login state, and refresh it on demand.

`status` only reads the login state. `status refresh` runs the browser refresh
flow and writes the refreshed cookies back.
"""

from typing import Annotated, Any

import typer

from gf.core import Session, Strategy, command
from gf.core.errors import AuthRequiredError
from gf.core.mtop import call
from gf.core.refresh import refresh_cookies_via_browser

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


def _check(session: Session, *, show_sensitive: bool = False) -> dict[str, Any]:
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


@command(
    namespace="auth",
    name="status",
    description=(
        "Check whether the login state is valid and return masked unb / tracknick / nick "
        "(read-only)"
    ),
    strategy=Strategy.COOKIE,
    columns=["unb", "tracknick", "nick", "valid"],
)
def status(
    *,
    show_sensitive: Annotated[
        bool,
        typer.Option(
            "--show-sensitive",
            help="Show the original unb, tracknick, and nick values",
        ),
    ] = False,
) -> dict[str, Any]:
    """Check whether the stored login state is valid.

    Calls `mtop.taobao.idlemessage.pc.loginuser.get` and reports the result instead
    of raising: a failed call returns `valid=False` with the error text. Account
    identity fields are redacted unless `show_sensitive` is set.
    """
    return _check(Session.load(), show_sensitive=show_sensitive)


@command(
    namespace="auth",
    name="status refresh",
    description=(
        "Refresh the stored login state through the browser and report whether it is valid"
    ),
    strategy=Strategy.COOKIE,
    columns=["refreshed", "unb", "tracknick", "nick", "valid"],
)
def refresh(
    *,
    show_sensitive: Annotated[
        bool,
        typer.Option(
            "--show-sensitive",
            help="Show the original unb, tracknick, and nick values",
        ),
    ] = False,
) -> dict[str, Any]:
    """Refresh the stored cookies through the browser, then report the login state.

    Unlike automatic refresh during other commands, this explicit refresh ignores
    `GOOFISH_AUTO_REFRESH_TOKEN=0`. A failed refresh, including a host without a usable
    browser, raises `AuthRequiredError` and keeps the existing login state. Account
    identity fields are redacted unless `show_sensitive` is set.
    """
    session = Session.load()
    if not refresh_cookies_via_browser(session):
        raise AuthRequiredError(
            "Failed to refresh the login state. Open https://www.goofish.com in a browser "
            "and run `gf auth login` if the password-free login is unavailable."
        )
    result = _check(session, show_sensitive=show_sensitive)
    result["refreshed"] = True
    return result
