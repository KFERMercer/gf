"""Refresh an on-sale item's visibility."""

from typing import Any

from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError
from gf.core.mtop import call
from gf.core.write_operation import write_operation

_API = "mtop.taobao.idle.item.polish"
_VERSION = "2.0"


@command(
    namespace="item",
    name="polish",
    description="Polish an on-sale item (uses that day's polish quota)",
    strategy=Strategy.COOKIE,
    columns=["item_id", "changed", "ok", "message"],
    write=True,
    arguments=["item_id"],
)
def polish(item_id: str, *, dry_run: bool = False) -> dict[str, Any]:
    """Refresh an on-sale item's visibility.

    Reads `editDetail` first and refuses an item whose `itemStatus` is not `0`. The
    polish call then runs under the `item.write` budget. `dry_run` sends no request
    and returns the payload it would use.
    """
    if not isinstance(item_id, str) or not item_id.isascii() or not item_id.isdigit():
        raise GoofishError("Item ID must be a non-empty ASCII number")
    payload = {"itemId": item_id}
    if dry_run:
        return {
            "item_id": item_id,
            "dry_run": True,
            "request": {"api": _API, "version": _VERSION, "data": payload},
            "changed": {},
            "ok": None,
            "message": "dry-run: no request sent; a real run checks that the item is on sale",
        }
    session = Session.load()
    detail_raw = call(
        session,
        api="mtop.idle.pc.idleitem.editDetail",
        data=payload,
        version="1.0",
        spm_cnt="a21ybx.item.0.0",
    )
    detail = detail_raw.get("data")
    status = detail.get("itemStatus") if isinstance(detail, dict) else None
    item_status = str(status).strip() if status is not None else ""
    if item_status != "0":
        raise GoofishError(
            f"Item is not on sale (itemStatus={item_status or 'missing'}); "
            "refusing to polish"
        )
    with write_operation(session, "item.write"):
        raw = call(session, api=_API, data=payload, version=_VERSION)
    ret = raw.get("ret") or []
    message = " | ".join(ret) if isinstance(ret, list) else str(ret)
    return {
        "item_id": item_id,
        "changed": {},
        "ok": "SUCCESS" in message,
        "message": message,
    }
