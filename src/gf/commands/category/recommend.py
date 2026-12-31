"""Recommend an item category from the title and images before publishing.

Calls mtop.taobao.idle.kgraph.property.recommend v2.0.
"""

import json
import math
import time
from typing import Any

from gf.commands.media.upload import validate_image_receipt
from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError
from gf.core.item_attributes import normalize_properties
from gf.core.mtop import call


def _finite(value: Any) -> float | None:
    if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _clicked_candidate(data: dict) -> dict:
    """Return the clicked candidate from the classification card (propertyId -10000).

    The web publish page treats it as authoritative; categoryPredictResult is only
    a fallback. Virtual categories such as digital goods have no category fields in
    categoryPredictResult, so the selected identity exists only in the candidate.
    """
    for card in data.get("cardList") or []:
        body = card.get("cardData") or {}
        if str(body.get("propertyId")) == "-10000":
            values = body.get("valuesList") or []
            return next((v for v in values if str(v.get("isClicked")) == "1"), {})
    return {}


@command(
    namespace="category",
    name="recommend",
    description="Identify an item category from the title and images, and return catId/catName",
    strategy=Strategy.COOKIE,
    columns=["cat_id", "cat_name", "channel_cat_id", "tb_cat_id", "confidence"],
)
def recommend(
    title: str,
    images_json: str = "[]",
) -> dict[str, Any]:
    """Parse `images_json` into image receipts for the recommendation request.

    Expects a JSON array of receipts such as
    `[{"url":"...","width":1024,"height":1024}]`, with at most 9 entries.
    """
    if not title.strip():
        raise GoofishError("Category recommendation requires a title")
    try:
        images = json.loads(images_json) if images_json else []
    except ValueError:
        raise GoofishError("images-json must be a valid JSON array of image receipts") from None
    if not isinstance(images, list) or len(images) > 9:
        raise GoofishError("images-json must be an array of at most 9 image receipts")
    images = [validate_image_receipt(value) for value in images]
    session = Session.load()
    unique_code = str(time.time_ns() // 1000)
    image_infos: list[dict[str, Any]] = []
    for img in images:
        image_infos.append(
            {
                "extraInfo": {"isH": "false", "isT": "false", "raw": "false"},
                "isQrCode": False,
                "url": img["url"],
                "heightSize": img["height"],
                "widthSize": img["width"],
                "major": True,
                "type": 0,
                "status": "done",
            }
        )

    raw = call(
        session,
        api="mtop.taobao.idle.kgraph.property.recommend",
        data={
            "title": title,
            "lockCpv": False,
            "multiSKU": False,
            "publishScene": "mainPublish",
            "scene": "newPublishChoice",
            "description": title,
            "imageInfos": image_infos,
            "uniqueCode": unique_code,
        },
        version="2.0",
        spm_cnt="a21ybx.publish.0.0",
    )
    data = raw.get("data", {}) or {}
    predict = data.get("categoryPredictResult", {}) or {}
    clicked = _clicked_candidate(data)
    selected = {
        key: clicked.get(key) or predict.get(key)
        for key in ("catId", "catName", "channelCatId", "tbCatId")
    }

    # tbCatId may be empty: virtual and service categories have no Taobao category
    # mapping.
    if not selected["catId"] or not selected["catName"] or not selected["channelCatId"]:
        raise GoofishError(
            "Category recommendation response is missing the selected category identity; "
            "cannot publish automatically",
            raw=raw,
        )
    explicit = _finite(predict.get("confidence"))
    clicked_score = _finite(clicked.get("score"))
    if explicit is not None:
        score, source = explicit, "categoryPredictResult.confidence"
    elif clicked_score is not None:
        score, source = clicked_score, "classification_card.score"
    else:
        score, source = None, None
    return {
        "cat_id": str(selected["catId"]),
        "cat_name": selected["catName"],
        "channel_cat_id": str(selected["channelCatId"]),
        "tb_cat_id": str(selected["tbCatId"] or ""),
        "confidence": score,
        "confidence_source": source,
        "confidence_kind": "model_score_not_calibrated_probability",
        "unique_code": unique_code,
        "raw": raw,
        "properties": normalize_properties(data),
    }
