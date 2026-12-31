"""Check the stored login state."""

from typing import Annotated, Any

import typer

from gf.core import Session, Strategy, command
from gf.core.login_state import check_login_state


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
    return check_login_state(Session.load(), show_sensitive=show_sensitive)
