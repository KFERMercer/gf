"""Read an item page's own response and validate its identity.

The managed and external paths share the page response reader; data extraction does not
depend on the page JavaScript context. When the platform requires verification, the
command raises a clear error and keeps the page open for the user to handle.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from gf.core import Strategy, command
from gf.core.browser import browser_mode, goofish_page
from gf.core.errors import AuthRequiredError, GoofishError
from gf.core.item_data import normalize_item
from gf.core.item_page import read_item_page


def _normalize_item_id(value: Any) -> str:
    s = str(value or "").strip()
    if not re.fullmatch(r"\d+", s):
        raise GoofishError(f"item_id must be a number, got {value!r}")
    return s


def _view_result(raw: dict[str, Any], item_id: str) -> dict[str, Any]:
    base = normalize_item(raw, item_id)
    data = raw["data"]
    item, seller = data["itemDO"], data.get("sellerDO") or {}

    def clean(value):
        return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()

    images = [
        image["url"]
        for image in item.get("imageInfos") or []
        if isinstance(image, dict) and image.get("url")
    ]
    result = {key: value for key, value in base.items() if key not in {"raw", "seller_nick"}}
    result.update(
        title=clean(base["title"]),
        description=clean(base["description"]),
        price="¥" + clean(base["price"]) if base["price"] is not None else None,
        original_price=clean(base["original_price"]),
        seller_name=clean(base["seller_nick"]),
        seller_id=clean(base["seller_id"]),
        status=clean(base["status"]),
        location=clean(base["location"]),
        condition=clean(base["condition"]),
        brand=clean(base["brand"]),
        category=clean(base["category"]),
        want_count=clean(item.get("wantCnt")),
        collect_count=clean(item.get("collectCnt")),
        browse_count=clean(item.get("browseCnt")),
        seller_score=clean(seller.get("xianyuSummary")),
        reply_ratio_24h=clean(seller.get("replyRatio24h")),
        reply_interval=clean(seller.get("replyInterval")),
        seller_url="https://www.goofish.com/personal?userId=" + clean(base["seller_id"])
        if base["seller_id"] is not None
        else "",
        image_count=str(len(images)),
        image_urls=images,
    )
    return result


async def _run(item_id: str) -> dict[str, Any]:
    try:
        async with goofish_page() as page:
            raw = await read_item_page(page, item_id)
    except GoofishError as exc:
        # External mode keeps the response reader's exception type; managed mode
        # keeps its existing exit codes.
        ret = (exc.raw or {}).get("ret")
        if browser_mode() == "external" or not ret:
            raise
        message = " | ".join(ret)
        code = ret[0].partition("::")[0]
        if "SESSION_EXPIRED" in message:
            raise AuthRequiredError(
                "mtop returned an expired session: " + message, raw=exc.raw
            ) from exc
        raise GoofishError(f"mtop call failed [{code}]: {message}", raw=exc.raw) from exc
    result = _view_result(raw, item_id)
    if not result.get("title"):
        raise GoofishError(f"Item {item_id} has no title; the API returned an empty one")
    return result


@command(
    namespace="item",
    name="view",
    description=(
        "View item details as the browser sees them (reads the page response, "
        "including images and seller fields)"
    ),
    strategy=Strategy.COOKIE,
    columns=[
        "item_id",
        "title",
        "price",
        "condition",
        "brand",
        "location",
        "seller_name",
        "want_count",
        "browse_count",
    ],
)
def view(item_id: str) -> dict[str, Any]:
    """View an item through the browser page response.

    Returns normalized item fields plus seller and counter fields, and adds
    `_image_urls_json` so table rendering can summarize the image list.
    """
    normalized = _normalize_item_id(item_id)

    # Table rendering depends on a dict. image_urls stays a list in JSON and is
    # summarized by length in table.
    result = asyncio.run(_run(normalized))
    result["_image_urls_json"] = json.dumps(result.get("image_urls", []), ensure_ascii=False)
    return result
