"""Normalize item business DTOs.

Tracking fields and the default-price flag are not item data.
"""

from __future__ import annotations

from typing import Any

from gf.core.errors import GoofishError


def _opt_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _opt_str(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text if text != "" else None


def _extract_skus(raw_skus: Any) -> list[dict[str, Any]] | None:
    if raw_skus is None:
        return None
    if not isinstance(raw_skus, list):
        return None
    skus: list[dict[str, Any]] = []
    for entry in raw_skus:
        if not isinstance(entry, dict):
            continue
        props = entry.get("propertyList") or []
        labels = [
            str(p.get("valueText") or p.get("actualValueText")).strip()
            for p in props
            if isinstance(p, dict) and (p.get("valueText") or p.get("actualValueText"))
        ]
        cent = _opt_int(entry.get("priceInCent"))
        if cent is None:
            cent = _opt_int(entry.get("price"))
        price_yuan: str | None = None
        if cent is not None:
            price_yuan = f"{cent / 100:.2f}".rstrip("0").rstrip(".")
        skus.append(
            {
                "label": " / ".join(labels) if labels else None,
                "price": price_yuan,
                "quantity": _opt_int(entry.get("quantity")),
            }
        )
    return skus


def normalize_item(
    raw: dict[str, Any], requested_id: str, *, compact: bool = False
) -> dict[str, Any]:
    """Map a detail response onto the item output contract.

    Raise `GoofishError` when `itemDO.itemId` is missing or differs from
    `requested_id`. `compact` drops the `raw` key.
    """
    data = raw.get("data") or {}
    item = data.get("itemDO") or {}
    seller = data.get("sellerDO") or {}
    if not isinstance(item, dict) or not item.get("itemId"):
        raise GoofishError("Item response is missing itemDO/itemId; details cannot be confirmed")
    item_id = str(item["itemId"])
    if item_id != str(requested_id):
        raise GoofishError("Item response identity does not match the request")
    labels = item.get("itemLabelExtList") or []
    properties = {
        str(label.get("propertyText")): label.get("text")
        for label in labels
        if isinstance(label, dict) and label.get("propertyText")
    }
    amount = item.get("soldPrice")
    if isinstance(amount, bool):
        amount = None

    zhima = seller.get("zhimaLevelInfo") if isinstance(seller, dict) else None
    seller_credit = _opt_str(zhima.get("levelName")) if isinstance(zhima, dict) else None
    images = item.get("imageInfos")
    pic_count = len(images) if isinstance(images, list) else None

    result: dict[str, Any] = {
        "item_id": item_id,
        "title": item.get("title"),
        "description": item.get("desc"),
        "price": str(amount) if amount is not None and amount != "" else None,
        "price_kind": "negotiable" if item.get("defaultPrice") is True else "fixed",
        "original_price": item.get("originalPrice"),
        "freight": _opt_str(item.get("transportFee")),
        "status": item.get("itemStatusStr"),
        "status_code": item.get("itemStatus"),
        "condition": properties.get("成色"),
        "brand": properties.get("品牌"),
        "category": properties.get("分类"),
        "want_count": _opt_int(item.get("wantCnt")),
        "browse_count": _opt_int(item.get("browseCnt")),
        "pic_count": pic_count,
        "published_at": _opt_str(item.get("GMT_CREATE_DATE_KEY")),
        "sku_list": _extract_skus(item.get("skuList")),
        "seller_nick": seller.get("nick") or seller.get("uniqueName"),
        "seller_id": str(seller["sellerId"]) if seller.get("sellerId") is not None else None,
        "seller_item_count": _opt_int(seller.get("itemCount")),
        "seller_reg_days": _opt_int(seller.get("userRegDay")),
        "seller_credit": seller_credit,
        "seller_summary": _opt_str(seller.get("xianyuSummary")),
        "location": seller.get("publishCity") or seller.get("city"),
    }
    if not compact:
        result["raw"] = raw
    return result
