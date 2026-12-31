"""Read item detail via mtop.taobao.idle.pc.detail v1.0 (read-only)."""

import asyncio
from typing import Any

from gf.core import Session, Strategy, command
from gf.core.browser import browser_mode
from gf.core.item_data import normalize_item
from gf.core.item_page import fetch_item_page
from gf.core.mtop import call


@command(
    namespace="item",
    name="get",
    description="Query Goofish item details (read-only)",
    strategy=Strategy.COOKIE,
    columns=["item_id", "title", "price", "seller_nick", "status"],
)
def get(item_id: str, compact: bool = False) -> dict[str, Any]:
    """Read one item's detail and normalize it.

    Uses the item page response in remote browser mode and
    `mtop.taobao.idle.pc.detail` v1.0 otherwise. `compact` drops the `raw` key.
    """
    if browser_mode() == "remote":
        if not str(item_id).isdigit():
            from gf.core.errors import GoofishError

            raise GoofishError("Item ID must be a number")
        raw = asyncio.run(fetch_item_page(str(item_id)))
        return normalize_item(raw, str(item_id), compact=compact)
    session = Session.load()
    raw = call(
        session,
        api="mtop.taobao.idle.pc.detail",
        data={"itemId": str(item_id)},
        version="1.0",
        spm_cnt="a21ybx.item.0.0",
    )
    return normalize_item(raw, str(item_id), compact=compact)
