"""Refresh the stored login state through the browser."""

from typing import Annotated, Any

import typer

from gf.core import Session, Strategy, command
from gf.core.errors import AuthRequiredError
from gf.core.login_state import check_login_state
from gf.core.refresh import refresh_cookies_via_browser


@command(
    namespace="auth",
    name="refresh",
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
    result = check_login_state(session, show_sensitive=show_sensitive)
    result["refreshed"] = True
    return result
