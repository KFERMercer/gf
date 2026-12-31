"""Check whether the stored login state is valid.

Calls mtop.taobao.idlemessage.pc.loginuser.get.
"""

from typing import Any

from gf.core import Session, Strategy, command
from gf.core.mtop import call


@command(
    namespace="auth",
    name="status",
    description="Check whether the login state is valid and return unb / tracknick / nickname",
    strategy=Strategy.COOKIE,
    columns=["unb", "tracknick", "nick", "valid"],
)
def status() -> dict[str, Any]:
    """Check whether the stored login state is valid.

    Calls `mtop.taobao.idlemessage.pc.loginuser.get` and reports the result instead
    of raising: a failed call returns `valid=False` with the error text.
    """
    session = Session.load()
    try:
        raw = call(
            session,
            api="mtop.taobao.idlemessage.pc.loginuser.get",
            data={},
            version="1.0",
            spm_cnt="a21ybx.im.0.0",
        )
        user = raw.get("data", {}) or {}
        return {
            "unb": session.unb,
            "tracknick": session.tracknick,
            "nick": user.get("nick", ""),
            "valid": True,
        }
    except Exception as e:
        return {
            "unb": session.unb,
            "tracknick": session.tracknick,
            "nick": "",
            "valid": False,
            "error": str(e),
        }
