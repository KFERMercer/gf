"""Read an item page's own response and validate its identity.

The local CLI and sandbox share the page response reader; data extraction does not
depend on the page JavaScript context. When the platform requires verification, the
command raises a clear error and keeps the sandbox page for the user to handle.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

from gf.core import Strategy, command
from gf.core.browser import goofish_page
from gf.core.errors import AuthRequiredError, GoofishError
from gf.core.item_data import normalize_item
from gf.core.item_page import read_item_page


def _normalize_item_id(value: Any) -> str:
    s = str(value or "").strip()
    if not re.fullmatch(r"\d+", s):
        raise GoofishError(f"item_id 必须是数字，收到：{value!r}")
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
        # The sandbox keeps the response reader's exception type; the local CLI
        # keeps its existing exit codes.
        ret = (exc.raw or {}).get("ret")
        if os.environ.get("GOOFISH_DESKTOP_SANDBOX") == "1" or not ret:
            raise
        message = " | ".join(ret)
        code = ret[0].partition("::")[0]
        if "SESSION_EXPIRED" in message:
            raise AuthRequiredError("mtop 返回 session 过期：" + message, raw=exc.raw) from exc
        raise GoofishError(f"mtop 调用失败 [{code}]: {message}", raw=exc.raw) from exc
    result = _view_result(raw, item_id)
    if not result.get("title"):
        raise GoofishError(f"未拿到商品 {item_id} 的标题，接口返回为空")
    return result


@command(
    namespace="item",
    name="view",
    description="浏览器视角查看商品详情（读取页面响应，含图片和卖家字段）",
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
