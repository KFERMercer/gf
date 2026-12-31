"""Explicit CPV selection; recommendations are options, never implicit selections."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from gf.core.errors import GoofishError

# On mtop.idle.pc.idleitem.edit, the server silently truncates titles longer than 30
# characters, counting each Chinese or English character as one. An emoji returns
# FAIL_BIZ_ITEM_EDIT_TITLE_HAS_EMOJI. Reject these locally so a title is never shortened
# without notice.
TITLE_MAX_CHARS = 30
_EMOJI_RE = re.compile("[\U0001f000-\U0001faff\ufe0f]")


def validate_title(title: str) -> None:
    """Reject an empty title, an over-long title, or one containing emoji.

    The platform truncates titles beyond `TITLE_MAX_CHARS` without notice and refuses
    emoji, so both are rejected before submission.
    """
    if not title.strip():
        raise GoofishError("Title must not be empty")
    if len(title) > TITLE_MAX_CHARS:
        raise GoofishError(
            f"Title is at most {TITLE_MAX_CHARS} characters ({len(title)} given); "
            "the platform truncates silently, so it was not submitted"
        )
    if _EMOJI_RE.search(title):
        raise GoofishError("Title must not contain emoji; the platform rejects it")


class AttributeResolutionError(GoofishError):
    """A selection cannot be mapped to unambiguous property/value names and IDs."""


def unwrap_recommendation(source: dict[str, Any]) -> dict[str, Any]:
    """Unwrap the `data` object of a successful recommendation envelope.

    Return `source` unchanged when it does not carry `ok: True` and a dict `data`,
    so the caller can inspect whatever it got.
    """
    if source.get("ok") is True and isinstance(source.get("data"), dict):
        return source["data"]
    return source


def attribute_data(source: dict[str, Any]) -> dict[str, Any]:
    """Unwrap command raw output or an MTOP response without changing the input."""
    source = unwrap_recommendation(source)
    raw = source.get("raw", source)
    data = raw.get("data", raw) if isinstance(raw, dict) else None
    if not isinstance(data, dict):
        raise GoofishError(
            "Attribute data must be a recommendation result or an editDetail JSON object"
        )
    return data


def _label_names(label: dict) -> tuple[str, str]:
    # editDetail encodes names as pid##propertyName:vid##valueName.
    encoded = label.get("properties")
    prefix = f"{label.get('propertyId')}##"
    separator = f":{label.get('valueId')}##"
    if isinstance(encoded, str) and encoded.startswith(prefix):
        names = encoded[len(prefix) :].split(separator, 1)
        if len(names) == 2:
            return names[0], names[1]
    return "", ""


def normalize_properties(source: dict[str, Any]) -> list[dict[str, Any]]:
    """Accept recommendation cards, normalized options, and edit-detail labels."""
    result: dict[str, dict] = {}
    data = attribute_data(source)
    normalized = unwrap_recommendation(source).get("properties")
    # editDetail also has a `properties` string; it is not an options array.
    candidates = list(normalized) if isinstance(normalized, list) else []
    candidates += [
        c.get("cardData") or {} for c in data.get("cardList") or [] if isinstance(c, dict)
    ]
    candidates += list(data.get("itemLabelExtList") or [])
    for prop in candidates:
        if not isinstance(prop, dict):
            continue
        pid = prop.get("property_id", prop.get("propertyId"))
        if pid is None or str(pid) == "-10000":
            continue
        pid = str(pid)
        property_name, _ = _label_names(prop)
        entry = result.setdefault(pid, {"property_id": pid, "property_name": "", "values": []})
        entry["property_name"] = (
            prop.get("property_name")
            or prop.get("propertyName")
            or prop.get("propertyText")
            or property_name
            or entry["property_name"]
        )
        if "required" in prop:
            entry["required"] = prop["required"] in (True, 1, "1", "true")
        values = prop.get("values", prop.get("valuesList", [])) or []
        if not isinstance(values, list):
            raise GoofishError("Attribute candidate values must be an array")
        if "valueId" in prop:
            values = [*values, prop]
        for value in values:
            if not isinstance(value, dict):
                continue
            transport = value.get("transportData") or {}
            if not isinstance(transport, dict):
                raise GoofishError("Attribute candidate transportData must be an object")
            vid = value.get("value_id", value.get("valueId"))
            if vid is None:
                vid = transport.get("valueId")
            if vid is None:
                continue
            _, value_name = _label_names(value)
            option = {
                "value_id": str(vid),
                "value_name": value.get("value_name")
                or value.get("valueName")
                or value.get("text")
                or transport.get("valueName")
                or value_name
                or "",
            }
            if option not in entry["values"]:
                entry["values"].append(option)
    return list(result.values())


def category_identity(
    source: dict, existing: list[dict], live: dict | None = None
) -> tuple[str, str]:
    """Resolve the channel and name, rejecting conflicts with the live DTO and labels."""
    source = unwrap_recommendation(source)
    data = attribute_data(source)
    selected: dict[str, Any] = {}
    for card in data.get("cardList") or []:
        body = card.get("cardData") if isinstance(card, dict) else None
        if isinstance(body, dict) and str(body.get("propertyId")) == "-10000":
            selected = next(
                (
                    v
                    for v in body.get("valuesList") or []
                    if isinstance(v, dict) and str(v.get("isClicked")) == "1"
                ),
                {},
            )
            break

    # A clicked category takes precedence over the model prediction.
    prediction = data.get("categoryPredictResult") or {}
    categories = (
        live or {},
        data.get("itemCatDTO") or {},
        source,
        data,
        selected if selected.get("channelCatId") else prediction,
    )
    channel_id = cat_id = category_name = ""
    for category in categories:
        if not isinstance(category, dict):
            raise GoofishError("Category data must be an object")
        channel = str(category.get("channel_cat_id") or category.get("channelCatId") or "")
        cat = str(category.get("cat_id") or category.get("catId") or "")
        if channel_id and channel and channel != channel_id:
            raise GoofishError(f"Category mismatch: channelCatId {channel_id} vs {channel}")
        if cat_id and cat and cat != cat_id:
            raise GoofishError(f"Category mismatch: catId {cat_id} vs {cat}")
        channel_id = channel_id or channel
        cat_id = cat_id or cat
        category_name = category_name or str(
            category.get("cat_name") or category.get("catName") or ""
        )

    for label in [*existing, *(data.get("itemLabelExtList") or [])]:
        if not isinstance(label, dict):
            raise GoofishError("Attribute label must be an object")
        channel = str(label.get("channelCateId") or "")
        if channel_id and channel and channel != channel_id:
            raise GoofishError(f"Label category mismatch: channelCateId {channel_id} vs {channel}")
        channel_id = channel_id or channel
        if str(label.get("propertyId")) == "-10000":
            category_name = category_name or str(label.get("text") or "")
    return channel_id, category_name


def _label(
    pid: str, property_name: str, vid: str, value_name: str, channel_id: str, *, clicked: str = "1"
) -> dict[str, str]:
    return {
        "valueId": vid,
        "channelCateId": channel_id,
        "isUserClick": clicked,
        "labelType": "common",
        "from": "newPublishChoice",
        "text": value_name,
        "propertyId": pid,
        "properties": f"{pid}##{property_name}:{vid}##{value_name}",
    }


def parse_attrs(attrs: list[str] | None) -> list[tuple[str, str, bool]]:
    """Parse `--attr` selections into key, value, and name-flag tuples.

    A selection uses `属性名=值名` for names or `propertyId:valueId` for numeric IDs.
    The third element is True for a name-based selection.
    """
    result = []
    for selection in attrs or []:
        by_name = "=" in selection
        parts = selection.split("=" if by_name else ":", 1)
        if len(parts) != 2 or not all(p.strip() for p in parts):
            raise GoofishError(
                "Attribute must look like <name>=<value> or propertyId:valueId; "
                "repeat --attr to set more"
            )
        key, value = (p.strip() for p in parts)
        if not by_name and not all(p.isdecimal() for p in (key, value)):
            raise GoofishError("Attribute IDs must be numeric; use <name>=<value> for names")
        result.append((key, value, by_name))
    return result


def build_labels(
    attrs: list[str] | None,
    source: dict | None = None,
    existing: list[dict] | None = None,
    *,
    clear: bool = False,
    include_category: bool = False,
    live_category: dict | None = None,
) -> list[dict]:
    """Build the item label list that `--attr` selections describe.

    Resolve every selection against the recommendation candidates and the existing
    labels, and replace the labels whose property a selection targets. A selection
    that is unknown, ambiguous, or missing a name raises `AttributeResolutionError`.
    With `include_category`, insert the category label when the result lacks one.
    `clear` drops every label except the category one.
    """
    source = source or {}
    existing = existing or []
    selections = parse_attrs(attrs)
    if not selections:
        return [deepcopy(x) for x in existing if not clear or str(x.get("propertyId")) == "-10000"]
    channel_id, category_name = category_identity(source, existing, live_category)
    properties = normalize_properties(source)
    # Existing values remain resolvable even if omitted from recommendation options.
    properties = normalize_properties({"properties": properties, "itemLabelExtList": existing})
    replacements: dict[str, dict] = {}
    for key, value, by_name in selections:
        matches = [p for p in properties if p["property_name" if by_name else "property_id"] == key]
        if len(matches) != 1:
            raise AttributeResolutionError(
                f"Attribute is unknown or ambiguous: {key}; "
                "candidate data with names is required"
            )
        prop = matches[0]
        options = [v for v in prop["values"] if v["value_name" if by_name else "value_id"] == value]
        if len(options) != 1 or not prop["property_name"] or not options[0]["value_name"]:
            raise AttributeResolutionError(
                f"Attribute value is unknown, unnamed, or ambiguous: {key}={value}; "
                "candidate data with names is required"
            )
        if not channel_id:
            raise GoofishError(
                "Attribute is missing channelCatId/channelCateId; pass a category "
                "recommendation or existing labels"
            )
        pid, vid = prop["property_id"], options[0]["value_id"]
        if pid in replacements:
            raise GoofishError(f"The same attribute cannot be selected twice: {pid}")
        template = next((x for x in existing if str(x.get("propertyId")) == pid), {})
        label = deepcopy(template)
        if str(template.get("valueId")) != vid:
            label.pop("labelId", None)
            label.update(
                _label(pid, prop["property_name"], vid, options[0]["value_name"], channel_id)
            )
        replacements[pid] = label
    result = [
        deepcopy(x)
        for x in existing
        if str(x.get("propertyId")) not in replacements
        and (not clear or str(x.get("propertyId")) == "-10000")
    ]
    if (
        include_category
        and category_name
        and not any(str(x.get("propertyId")) == "-10000" for x in result)
    ):
        result.insert(
            0, _label("-10000", "分类", channel_id, category_name, channel_id, clicked="0")
        )
    return result + list(replacements.values())
