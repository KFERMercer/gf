"""Edit an on-sale item (price, title, description, or images; only passed fields change).

Flow: editDetail reads the full edit page, the command writes back only changed
fields, then calls edit. editDetail is read-only; edit is a write operation.

The PC edit path rejects lead items (service categories) with
LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH. The command falls back to
mtop.idle.idleitem.edit v1.0 (generic edit path without the pc segment).

The command does not rebuild the full item. editDetail returns the current editable
data. Sending it back with only the passed fields overwritten keeps every other
field at the server's current value, so changing one field cannot break the title,
images, category, or address.

Field limits: title is at most 30 characters and must not contain emoji; description
is at most 1500 characters (too long fails instead of being truncated); images are 1
to 9 png, jpg, or webp files, uploaded first and written to imageInfoDOList in order
(first image has major=true).

--dry-run sends no request (no detail fetch, no upload) and only shows the fields
that would be overwritten.
"""

import json
import time
from pathlib import Path
from typing import Annotated, Any

import typer

from gf.commands.item.publish import _money
from gf.commands.media.upload import upload as media_upload
from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError
from gf.core.item_attributes import (
    AttributeResolutionError,
    attribute_data,
    build_labels,
    category_identity,
    parse_attrs,
    unwrap_recommendation,
    validate_title,
)
from gf.core.mtop import call
from gf.core.write_operation import write_operation

# Scene fields required by edit; editDetail omits them, so fill them as the PC page
# does.
_SCENE_FIELDS = {
    "sourceId": "pcMainPublish",
    "bizcode": "pcMainPublish",
    "publishScene": "pcMainPublish",
}

_DESC_MAX_LEN = 1500
_IMAGES_MIN = 1
_IMAGES_MAX = 9
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

# Standard items use the PC edit path.
_EDIT_API = "mtop.idle.pc.idleitem.edit"

# Lead items (service categories) get LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH on the
# PC path; the generic path is accepted for them.
_LEAD_EDIT_API = "mtop.idle.idleitem.edit"


@command(
    namespace="item",
    name="update",
    description=(
        "Edit an on-sale item (price, title, description, images; loads edit details "
        "first, then writes only changed fields)"
    ),
    strategy=Strategy.COOKIE,
    columns=["item_id", "changed", "ok", "message"],
    write=True,
    arguments=["item_id"],
)
def update(
    item_id: str,
    *,
    price: float | None = None,
    title: str | None = None,
    desc: str | None = None,
    desc_file: str | None = None,
    images: Annotated[
        list[str] | None,
        typer.Option(help="1 to 9 images: --images a.png b.jpg; repeating --images also works"),
    ] = None,
    dry_run: bool = False,
    attr: Annotated[
        list[str] | None,
        typer.Option(
            help="Repeat --attr <name>=<value> or propertyId:valueId; merged by property ID"
        ),
    ] = None,
    clear_attrs: Annotated[
        bool,
        typer.Option(
            help="Drop existing attributes before applying --attr, but keep the category label"
        )
    ] = False,
    attributes_json: Annotated[
        str,
        typer.Option(
            help="JSON printed by gf category recommend; "
            "used to resolve new attribute values"
        )
    ] = "",
) -> dict[str, Any]:
    """Edit an on-sale item's price, title, description, images, or attributes.

    Fetches `editDetail` and writes back only the passed fields. Lead items fall
    back to the generic edit path when the PC path rejects them. `dry_run` sends
    no request and lists the fields it would overwrite.
    """
    parse_attrs(attr)
    try:
        attribute_source = json.loads(attributes_json) if attributes_json else {}
    except ValueError:
        raise GoofishError(
            "attributes-json must be a category recommendation or editDetail JSON object"
        ) from None
    if not isinstance(attribute_source, dict):
        raise GoofishError("attributes-json must be a JSON object")
    attribute_source = unwrap_recommendation(attribute_source)
    desc_text = _resolve_desc(desc, desc_file)
    image_paths = _validate_images(images or [])
    if (
        price is None
        and title is None
        and desc_text is None
        and image_paths is None
        and not attr
        and not clear_attrs
    ):
        raise GoofishError(
            "Provide at least one of --price, --title, --desc/--desc-file, --images, "
            "--attr, or --clear-attrs"
        )
    if title is not None:
        validate_title(title)
    if desc_text is not None and len(desc_text) > _DESC_MAX_LEN:
        raise GoofishError(
            f"Description is at most {_DESC_MAX_LEN} characters "
            f"({len(desc_text)} given); it is never truncated silently"
        )
    if price is not None and price <= 0:
        raise GoofishError("Price must be greater than 0 (in yuan, at most two decimal places)")

    cents = _money(price) if price is not None else None
    if dry_run:
        # dry-run sends no request (no editDetail fetch, no image upload).
        # would_overwrite shows only the fields that would change and their new
        # values; the full payload is decided at run time from editDetail.
        would: dict[str, Any] = {}
        if title is not None or desc_text is not None:
            text_overwrite: dict[str, Any] = {}
            if title is not None:
                text_overwrite["title"] = title
            if desc_text is not None:
                text_overwrite["desc"] = desc_text
            would["itemTextDTO"] = text_overwrite
        if cents is not None:
            would["itemPriceDTO"] = {"priceInCent": cents}
        if image_paths is not None:
            would["imageInfoDOList"] = [{"source": str(p)} for p in image_paths]
        snapshot = attribute_data(attribute_source)
        if attr or clear_attrs:
            would["itemLabelExtList"] = _update_labels(
                attr,
                attribute_source,
                snapshot.get("itemLabelExtList"),
                clear=clear_attrs,
                hint=not attributes_json,
            )
        return {
            "labels_merge_by_property_id": not clear_attrs,
            "labels_complete": "itemLabelExtList" in snapshot,
            "item_id": str(item_id),
            "dry_run": True,
            "would_overwrite": would,
            "changed": {},
            "ok": None,
            "message": "dry-run: no request sent; old values come from editDetail in a real run",
        }
    session = Session.load()
    detail_raw = call(
        session,
        api="mtop.idle.pc.idleitem.editDetail",
        data={"itemId": str(item_id)},
        version="1.0",
        spm_cnt="a21ybx.item.0.0",
    )
    detail = detail_raw.get("data") if isinstance(detail_raw, dict) else None
    if not isinstance(detail, dict) or not detail:
        raise GoofishError("editDetail returned nothing; cannot build an edit payload")

    # edit has publish semantics, so sending editDetail back verbatim cannot keep the
    # listing state: editing a delisted item flips itemStatus 1->0 and quantity 0->1,
    # making it on sale again. itemStatus="0" means on sale; "1" means delisted.
    item_status = str(detail.get("itemStatus") or "").strip()
    if item_status != "0":
        raise GoofishError(
            f"Item {item_id} is not on sale (itemStatus={item_status or 'missing'}). "
            "Editing would relist an off-shelf item; list it again first or edit it in the app."
        )
    labels = None

    # Check explicit recommendations even for clear-only or unrelated field updates.
    if attributes_json and not attr:
        category_identity(
            attribute_source, detail.get("itemLabelExtList") or [], detail.get("itemCatDTO")
        )
    if attr or clear_attrs:
        labels = _update_labels(
            attr,
            attribute_source or detail,
            detail.get("itemLabelExtList"),
            clear=clear_attrs,
            hint=not attributes_json,
            live_category=detail.get("itemCatDTO"),
        )
    with write_operation(session, "item.write"):
        # Upload images after the limiter check so rejected requests do not upload
        # files.
        receipts = [media_upload(str(p)) for p in image_paths] if image_paths is not None else None
        payload = _build_edit_payload(
            detail,
            item_id=str(item_id),
            price_cents=cents,
            title=title,
            desc=desc_text,
            image_receipts=receipts,
            labels=labels,
        )
        try:
            raw = call(
                session,
                api=_EDIT_API,
                data=payload,
                version="1.0",
                spm_cnt="a21ybx.publish.0.0",
            )
        except GoofishError as exc:
            # call() raises on non-SUCCESS ret. Only the lead-item rejection falls
            # back; other errors (risk control, parameters, network) propagate.
            if "LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH" not in str(exc):
                raise
            raw = {"ret": [str(exc)]}
        ret = raw.get("ret") or []
        joined = " | ".join(ret)
        if "LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH" in joined:
            # Lead items cannot use the PC path, but the platform accepts the generic
            # edit path without the pc segment. Regular items never reach this fallback.
            try:
                raw = call(
                    session,
                    api=_LEAD_EDIT_API,
                    data=payload,
                    version="1.0",
                    spm_cnt="a21ybx.publish.0.0",
                )
            except GoofishError as exc:
                if "LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH" not in str(exc):
                    raise
                raise GoofishError(
                    "This is a lead item (service category). The platform rejected both the "
                    "PC and the general edit paths. Edit it in the Goofish app, or take it "
                    "down and publish again. Original error: " + str(exc)
                ) from exc
            ret = raw.get("ret") or []
            joined = " | ".join(ret)
            if "LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH" in joined:
                raise GoofishError(
                    "This is a lead item (service category). The platform rejected both the "
                    "PC and the general edit paths. Edit it in the Goofish app, or take it "
                    "down and publish again. Original error: " + joined
                )
    old_text = detail.get("itemTextDTO") or {}
    old_images = detail.get("imageInfoDOList") or []
    changed: dict[str, Any] = {}
    if title is not None:
        changed["title"] = {"old": old_text.get("title"), "new": title}
    if desc_text is not None or (
        title is not None
        and str((detail.get("itemTextDTO") or {}).get("titleDescSeparate") or "").strip().lower()
        == "false"
    ):
        # Compare old and new in the platform's final format; embedded title items
        # include the title prefix in desc.
        changed["desc"] = {
            "old": old_text.get("desc"),
            "new": payload["itemTextDTO"]["desc"],
        }
    if cents is not None:
        old_cents = str((detail.get("itemPriceDTO") or {}).get("priceInCent", ""))
        changed["price"] = {
            "old": int(old_cents) / 100 if old_cents.isdigit() else old_cents,
            "new": price,
        }
    if labels is not None:
        changed["labels"] = {"old": detail.get("itemLabelExtList", []), "new": labels}
    if receipts is not None:
        changed["images"] = {
            "old": [img.get("url") for img in old_images],
            "new": [r["url"] for r in receipts],
        }
    return {
        "item_id": str(item_id),
        "changed": changed,
        "ok": any("SUCCESS" in r for r in ret),
        "message": joined,
    }


def _resolve_desc(desc: str | None, desc_file: str | None) -> str | None:
    if desc is not None and desc_file is not None:
        raise GoofishError("Use only one of --desc and --desc-file")
    if desc_file is not None:
        path = Path(desc_file).expanduser()
        if not path.is_file():
            raise GoofishError(f"Description file does not exist: {desc_file}")
        return path.read_text(encoding="utf-8")
    return desc


def _validate_images(paths: list[str]) -> list[Path] | None:
    if not paths:
        return None
    if len(paths) < _IMAGES_MIN or len(paths) > _IMAGES_MAX:
        raise GoofishError(f"Image count must be between {_IMAGES_MIN} and {_IMAGES_MAX}")
    resolved: list[Path] = []
    for raw in paths:
        source = Path(raw).expanduser()
        if not source.is_file() or source.stat().st_size == 0:
            raise GoofishError(f"Image file does not exist or is empty: {raw}")
        if source.suffix.lower() not in _IMAGE_EXTS:
            raise GoofishError(f"Unsupported image format: {raw} (png/jpg/webp only)")
        resolved.append(source)
    return resolved


def _sync_item_text(
    text_dto: dict[str, Any], *, title: str | None, desc: str | None
) -> dict[str, Any]:
    """Update derived text fields when title or desc changes.

    editDetail's itemTextDTO.titleDescSeparate decides whether the title is embedded
    ("false" in practice). Do not guess with desc.startswith(title), because a
    separate-title item whose description starts with the title would lose its
    prefix. When embedded, desc = title + exactly one newline + body. Split off only
    that newline; do not lstrip or rstrip, so blank lines and trailing newlines are
    preserved byte for byte. wlDescription = title + desc. richTextDesc keeps the
    body structure when only the title changes; when desc changes, rebuild it from
    plain text lines.
    """
    old_title = str(text_dto.get("title") or "")
    old_desc = str(text_dto.get("desc") or "")
    embedded = str(text_dto.get("titleDescSeparate") or "").strip().lower() == "false"
    if embedded and old_title and old_desc.startswith(old_title):
        after = old_desc[len(old_title) :]
        body = after[1:] if after.startswith("\n") else after
    else:
        embedded = False
        body = old_desc
    new_title = title if title is not None else old_title
    new_body = desc if desc is not None else body
    out = dict(text_dto)
    out["title"] = new_title
    out["desc"] = f"{new_title}\n{new_body}" if embedded else new_body
    out["wlDescription"] = new_title + out["desc"]
    out["richTextDesc"] = _rewrite_rich_text(
        out.get("richTextDesc"),
        embedded=embedded,
        new_title=new_title,
        new_body=new_body,
        body_changed=desc is not None,
    )
    return out


def _rewrite_rich_text(
    raw_rtd: Any, *, embedded: bool, new_title: str, new_body: str, body_changed: bool
) -> Any:
    """Keep the body when only the title changes.

    When desc changes, rebuild the plain text elements line by line.
    """
    if not body_changed and not embedded:
        return raw_rtd
    if isinstance(raw_rtd, str) and raw_rtd.strip():
        try:
            rtd = json.loads(raw_rtd)
        except (ValueError, TypeError):
            rtd = None
    else:
        rtd = raw_rtd if isinstance(raw_rtd, dict) else None
    if not isinstance(rtd, dict):
        return raw_rtd

    # Deep copy; top-level keys such as version and properties stay intact.
    out = json.loads(json.dumps(rtd))
    children = out.get("children")
    if not body_changed:
        if not isinstance(children, list) or not children:
            return raw_rtd
        if isinstance(children[0], dict) and children[0].get("type") == "Element":
            _set_element_text(children[0], new_title)
    else:
        lines = ([new_title] if embedded else []) + new_body.split("\n")
        out["children"] = [
            {
                "type": "Element",
                "children": [{"type": "Text", "text": line, "properties": {}}],
                "properties": {},
            }
            for line in lines
        ]
    if isinstance(raw_rtd, str):
        return json.dumps(out, ensure_ascii=False)
    return out


def _set_element_text(element: dict[str, Any], text: str) -> None:
    for child in element.get("children") or []:
        if isinstance(child, dict) and child.get("type") == "Text":
            child["text"] = text
            return


def _build_edit_payload(
    detail: dict[str, Any],
    *,
    item_id: str,
    price_cents: str | None = None,
    title: str | None = None,
    desc: str | None = None,
    image_receipts: list[dict[str, Any]] | None = None,
    labels: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the edit request from a full editDetail response.

    Every field keeps its original value except the passed fields.
    """
    data = json.loads(json.dumps(detail))
    data["itemId"] = str(item_id)
    if labels is not None:
        data["itemLabelExtList"] = labels
    if title is not None or desc is not None:
        data["itemTextDTO"] = _sync_item_text(
            data.get("itemTextDTO") or {},
            title=title,
            desc=desc,
        )
    if price_cents is not None:
        price_dto = dict(data.get("itemPriceDTO") or {})
        price_dto["priceInCent"] = str(price_cents)
        data["itemPriceDTO"] = price_dto
    if image_receipts is not None:
        data["imageInfoDOList"] = [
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
            for index, img in enumerate(image_receipts)
        ]
    data.setdefault("simpleItem", "true")
    data.setdefault("uniqueCode", str(time.time_ns() // 1000))
    data.update(_SCENE_FIELDS)
    return data


def _update_labels(
    attrs: list[str] | None,
    source: dict,
    existing: list[dict] | None,
    *,
    clear: bool,
    hint: bool,
    live_category: dict | None = None,
) -> list[dict]:
    try:
        return build_labels(attrs, source, existing, clear=clear, live_category=live_category)
    except AttributeResolutionError as exc:
        if not hint:
            raise
        raise GoofishError(
            f"{exc}. Pass the output of gf category recommend through --attributes-json"
        ) from exc
