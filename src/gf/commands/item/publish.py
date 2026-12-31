"""Publish a new item.

The flow uploads images, recommends a category, resolves the default location,
then calls mtop.idle.pc.idleitem.publish v1.0 (a write operation).
"""

import json
import time
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

import typer

from gf.commands.category.recommend import recommend
from gf.commands.location.default import default as get_default_location
from gf.commands.media.upload import upload, validate_image_path, validate_image_receipt
from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError, PartialResultError
from gf.core.guard import watch
from gf.core.item_attributes import (
    build_labels,
    parse_attrs,
    unwrap_recommendation,
    validate_title,
)
from gf.core.mtop import call
from gf.core.write_operation import write_operation


@command(
    namespace="item",
    name="publish",
    description=(
        "Publish an item (auto-detects the category and uses the default address); "
        "price is in yuan"
    ),
    strategy=Strategy.COOKIE,
    columns=["item_id", "title", "price", "cat_name", "ok"],
    write=True,
    arguments=["images", "price"],
)
def publish(
    title: str,
    desc: str,
    images: list[str] | None = None,
    *,
    price: float,
    original_price: float | None = None,
    delivery: Literal["包邮", "按距离计费", "一口价", "无需邮寄"] = "无需邮寄",
    post_price: float = 0,
    can_self_pickup: bool = True,
    images_json: str = "[]",
    category_json: str = "",
    location_json: str = "",
    attr: Annotated[
        list[str] | None,
        typer.Option(
            help="Repeat --attr <name>=<value> or propertyId:valueId; "
            "names come from category-json"
        ),
    ] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Publish a new item with images, category, and default location.

    Rejects bad input before uploading anything, then uploads images, recommends a
    category when none is passed, resolves the default location, and submits under
    the `item.write` budget. A failure returns partial progress with a submission
    status; an unknown result asks for a read-back before retrying. `dry_run`
    sends no request.
    """
    # Reject deterministic input errors before any upload or publish submission.
    if not title.strip() or not desc.strip():
        raise GoofishError("Title and description must not be empty")
    validate_title(title)
    parse_attrs(attr)
    _money(price)
    _money(post_price)
    if original_price is not None:
        _money(original_price)
    try:
        prepared = json.loads(images_json)
        cat = json.loads(category_json) if category_json else None
        loc = json.loads(location_json) if location_json else None
    except ValueError:
        raise GoofishError("Invalid JSON for images, category, or address") from None
    if not isinstance(prepared, list):
        raise GoofishError("images-json must be an array of uploaded image receipts")
    infos = [validate_image_receipt(value) for value in prepared]
    paths = [validate_image_path(path) for path in images or []]
    if not 1 <= len(infos) + len(paths) <= 9:
        raise GoofishError("Publish requires 1 to 9 images, as local files or upload receipts")
    if isinstance(cat, dict):
        cat = unwrap_recommendation(cat)
    if cat is not None:
        _category(cat)
    if loc is not None:
        _address(loc)
    labels = build_labels(attr, cat, include_category=True) if cat is not None else None
    if dry_run:
        if labels is None:
            labels = build_labels(attr, include_category=True)
        return {
            "dry_run": True,
            "itemLabelExtList": labels,
            "images": infos,
            "image_paths": [str(p) for p in paths],
            "category": cat,
            "ok": None,
        }
    session = Session.load()
    stage = "upload"
    attempted = False
    try:
        with watch(account=session.unb):
            for path in paths:
                infos.append(upload(str(path)))
            stage = "category"
            cat = cat if cat is not None else recommend(title, json.dumps(infos))
            labels = build_labels(attr, cat, include_category=True)
            stage = "location"
            loc = loc if loc is not None else get_default_location()
            _category(cat)
            _address(loc)
            data = _build_publish_data(
                title=title,
                desc=desc,
                image_infos=infos,
                price=price,
                original_price=original_price,
                delivery=delivery,
                post_price=post_price,
                can_self_pickup=can_self_pickup,
                cat_info=cat,
                location=loc,
                labels=labels,
            )
            stage = "submit"
            with write_operation(session, "item.write"):
                attempted = True
                raw = call(
                    session,
                    api="mtop.idle.pc.idleitem.publish",
                    data=data,
                    version="1.0",
                    spm_cnt="a21ybx.publish.0.0",
                )
            result = raw.get("data") if isinstance(raw, dict) else None
            item_id = result.get("itemId") if isinstance(result, dict) else None
            if item_id is None or not str(item_id).strip():
                raise ValueError("missing_item_id")
    except (GoofishError, OSError, ValueError, TypeError, AttributeError) as exc:
        unknown = attempted and not isinstance(exc, GoofishError)
        status = (
            "submission_unknown"
            if unknown
            else "submission_rejected"
            if attempted
            else "not_submitted"
        )
        message = (
            "Publish result is unknown; check your item list and do not retry automatically"
            if unknown
            else str(exc)
            if isinstance(exc, GoofishError)
            else "Publish preparation failed on a response structure or "
            "connection error; the item was not submitted"
        )
        progress = {
            "images": infos,
            "category": {k: v for k, v in (cat or {}).items() if k != "raw"},
            "location": loc,
            "status": status,
            "failed_stage": stage,
            "requires_readback": unknown,
        }
        error = {"error_type": type(exc).__name__, "phase": stage, "submission_status": status}
        if hasattr(exc, "retry_after"):
            error["retry_after"] = exc.retry_after
        raise PartialResultError(
            message, progress, error, exit_code=getattr(exc, "exit_code", 1)
        ) from exc
    return {
        "item_id": str(item_id),
        "title": title,
        "price": price,
        "cat_name": cat["cat_name"],
        "ok": True,
        "status": "accepted",
        "requires_readback": True,
        "images": infos,
    }


def _money(value: float) -> str:
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise GoofishError("Amount must be a number") from None
    try:
        valid = amount.is_finite() and amount >= 0 and amount == amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        valid = False
    if not valid:
        raise GoofishError("Amount must be non-negative with at most two decimal places")
    return str(int(amount * 100))


def _category(value: Any) -> None:

    # tb_cat_id may be empty: virtual and service categories have no Taobao
    # category mapping.
    if not isinstance(value, dict) or any(
        not value.get(k) for k in ("cat_id", "cat_name", "channel_cat_id")
    ):
        raise GoofishError("Confirmed category must include cat_id/cat_name/channel_cat_id")


def _address(value: Any) -> dict:
    if not isinstance(value, dict):
        raise GoofishError("Publishing address must be a location default DTO")
    selected = value.get("selected")
    if selected is None:
        addresses = value.get("all") or []
        selected = next(
            (
                x
                for x in addresses
                if isinstance(x, dict)
                and str(x.get("divisionId", "")) == str(value.get("division_id", ""))
            ),
            None,
        )
    if not isinstance(selected, dict) or not selected.get("divisionId"):
        raise GoofishError("No publishing address was confirmed; pass location-json")
    return selected


def _build_publish_data(
    *,
    title: str,
    desc: str,
    image_infos: list[dict[str, Any]],
    price: float,
    original_price: float | None,
    delivery: str,
    post_price: float,
    can_self_pickup: bool,
    cat_info: dict[str, Any],
    location: dict[str, Any],
    labels: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    image_do_list = [
        {
            "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
            "isQrCode": False,
            "url": img["url"],
            "heightSize": img["height"],
            "widthSize": img["width"],
            "major": index == 0,
            "type": 0,
            "status": "done",
        }
        for index, img in enumerate(image_infos)
    ]

    post_fee: dict[str, Any] = {
        "canFreeShipping": False,
        "supportFreight": False,
        "onlyTakeSelf": False,
    }
    if delivery == "包邮":
        post_fee["canFreeShipping"] = True
        post_fee["supportFreight"] = True
    elif delivery == "按距离计费":
        post_fee["supportFreight"] = True
        post_fee["templateId"] = "-100"
    elif delivery == "一口价":
        post_fee["supportFreight"] = True
        post_fee["postPriceInCent"] = _money(post_price)
        post_fee["templateId"] = "0"
    elif delivery == "无需邮寄":
        post_fee["templateId"] = "0"

    price_dto: dict[str, str] = {}
    default_price = price <= 0
    if not default_price:
        price_dto["priceInCent"] = _money(price)
    if original_price and original_price > 0:
        price_dto["origPriceInCent"] = _money(original_price)

    first = _address(location)
    item_addr = {
        "area": first.get("area", ""),
        "city": first.get("city", ""),
        "divisionId": first.get("divisionId", ""),
        "gps": f"{first.get('longitude', '')},{first.get('latitude', '')}",
        "poiId": first.get("poiId", ""),
        "poiName": first.get("poi", ""),
        "prov": first.get("prov", ""),
    }

    return {
        "freebies": False,
        "itemTypeStr": "b",
        "quantity": "1",
        "simpleItem": "true",
        "imageInfoDOList": image_do_list,
        "itemTextDTO": {"desc": desc, "title": title, "titleDescSeparate": True},
        "itemLabelExtList": labels or [],
        "itemPriceDTO": price_dto,
        "userRightsProtocols": [{"enable": False, "serviceCode": "SKILL_PLAY_NO_MIND"}],
        "itemPostFeeDTO": post_fee,
        "itemAddrDTO": item_addr,
        "defaultPrice": default_price,
        "itemCatDTO": {
            "catId": cat_info["cat_id"],
            "catName": cat_info["cat_name"],
            "channelCatId": cat_info["channel_cat_id"],
            "tbCatId": cat_info.get("tb_cat_id") or "",
        },
        "onlyTakeSelf": can_self_pickup,
        "uniqueCode": cat_info.get("unique_code") or str(time.time_ns() // 1000),
        "sourceId": "pcMainPublish",
        "bizcode": "pcMainPublish",
        "publishScene": "pcMainPublish",
    }
