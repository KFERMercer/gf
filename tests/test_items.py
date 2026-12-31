"""Items: publish, update, polish, delete, list, and the write guards that
protect the account.
"""

from __future__ import annotations

import json
from io import BytesIO

import pytest
import requests
from PIL import Image
from typer.testing import CliRunner

from gf.cli import app
from gf.commands.auth.reset_guard import reset_guard
from gf.commands.category.recommend import recommend
from gf.commands.item.delete import delete
from gf.commands.item.list import list_items
from gf.commands.item.polish import polish
from gf.commands.item.publish import publish
from gf.commands.item.update import update
from gf.commands.media.upload import upload
from gf.core import session as session_mod
from gf.core.errors import (
    GoofishError,
    PartialResultError,
    RateLimitedError,
    RiskControlError,
)

RECOMMEND = "mtop.taobao.idle.kgraph.property.recommend"
ADDRESS = "mtop.taobao.idle.local.poi.get"
PUBLISH = "mtop.idle.pc.idleitem.publish"
DETAIL_API = "mtop.idle.pc.idleitem.editDetail"
EDIT = "mtop.idle.pc.idleitem.edit"
LEAD_EDIT = "mtop.idle.idleitem.edit"
POLISH = "mtop.taobao.idle.item.polish"
DELETE = "com.taobao.idle.item.delete"
LEAD_REJECTED = "FAIL_BIZ_LEAD_ITEM_NOT_SUPPORT_CURRENT_EDIT_PATH::线索宝贝类目，禁止当前链路编辑"


def uploaded(name="a"):
    return 200, {
        "success": True,
        "object": {"url": f"https://img.alicdn.com/{name}.jpg", "pix": "12x8"},
    }


def categories(*candidates, predict=None, properties=()):
    """Build a category recommendation response in the shape of the real one.

    Each candidate is (name, channel category, Taobao category, selected).
    """
    values = [
        {
            "catName": n,
            "catId": "1",
            "channelCatId": c,
            "tbCatId": t,
            "isClicked": str(int(on)),
            "score": 0.9,
        }
        for n, c, t, on in candidates
    ]
    return {
        "categoryPredictResult": predict or {},
        "cardList": [
            {"cardData": {"propertyId": "-10000", "propertyName": "分类", "valuesList": values}},
            *properties,
        ],
    }


BRAND = {
    "cardData": {
        "propertyId": 1,
        "propertyName": "品牌",
        "valuesList": [{"valueId": 2, "valueName": "雅浚"}, {"valueId": 3, "valueName": "其他"}],
    }
}


def label(pid, prop, vid, value, **extra):
    return {
        "propertyId": pid,
        "valueId": vid,
        "channelCateId": "20",
        "text": value,
        "properties": f"{pid}##{prop}:{vid}##{value}",
        **extra,
    }


CATEGORY = label("-10000", "分类", "20", "散热器")
OTHER_BRAND = label("1", "品牌", "3", "其他", labelId="42")
CONDITION = label("9", "成色", "8", "全新")


def detail(**overrides):
    """The full item payload that the edit page returns."""
    return {
        "itemId": "123",
        "itemStatus": "0",
        "quantity": "1",
        "itemTextDTO": {"title": "旧标题", "desc": "正文", "titleDescSeparate": "true"},
        "itemPriceDTO": {"priceInCent": "8000", "origPriceInCent": "0"},
        "itemPostFeeDTO": {"templateId": "0"},
        "itemAddrDTO": {"prov": "北京"},
        "itemCatDTO": {"catId": "1", "channelCatId": "20"},
        "imageInfoDOList": [{"url": "https://img.alicdn.com/old.jpg", "major": True}],
        "itemLabelExtList": [OTHER_BRAND, CONDITION, CATEGORY],
        **overrides,
    }


@pytest.fixture
def photos(tmp_path):
    paths = []
    for name in ("a.jpg", "b.png"):
        Image.new("RGB", (12, 8), "red").save(tmp_path / name)
        paths.append(str(tmp_path / name))
    return paths


@pytest.fixture
def shop(account, gateway):
    """A platform where everything succeeds."""
    gateway.on("upload", uploaded("a"), uploaded("b"))
    gateway.on(RECOMMEND, categories(("键盘", "20", "300", True)))
    gateway.on(
        ADDRESS,
        {
            "commonAddresses": [
                {"divisionId": 110105, "prov": "北京", "longitude": "116.4", "latitude": "39.9"}
            ]
        },
    )
    gateway.on(PUBLISH, {"itemId": "123"})
    gateway.on(DETAIL_API, detail())
    for api in (EDIT, LEAD_EDIT, POLISH, DELETE):
        gateway.on(api, {})
    return gateway


# ---------- Publish ----------


@pytest.mark.parametrize(
    ("price", "cents"), [(1999, "199900"), (0.29, "29"), (19.99, "1999"), (80.01, "8001")]
)
def test_publish_submits_exactly_what_the_seller_entered(shop, photos, price, cents):
    result = publish(
        "标题", "第一句。第二句。", photos, price=price, original_price=price, delivery="包邮"
    )
    assert (result["item_id"], result["requires_readback"]) == ("123", True)
    [item] = shop.sent(PUBLISH)
    # With False, the platform splits the description at full stops and drops
    # the title.
    assert item["itemTextDTO"] == {
        "title": "标题",
        "desc": "第一句。第二句。",
        "titleDescSeparate": True,
    }
    assert item["itemPriceDTO"] == {"priceInCent": cents, "origPriceInCent": cents}
    assert item["itemPostFeeDTO"]["canFreeShipping"] is True
    assert [(i["url"][-5:], i["major"]) for i in item["imageInfoDOList"]] == [
        ("a.jpg", True),
        ("b.jpg", False),
    ]
    assert item["itemCatDTO"] == {
        "catId": "1",
        "catName": "键盘",
        "channelCatId": "20",
        "tbCatId": "300",
    }
    assert (item["itemAddrDTO"]["divisionId"], item["itemAddrDTO"]["gps"]) == (110105, "116.4,39.9")


def test_publish_uses_the_category_and_address_the_seller_confirmed(shop, photos):
    category = {
        "ok": True,
        "data": {"cat_id": "7", "cat_name": "镜头", "channel_cat_id": "70", "tb_cat_id": ""},
    }
    places = [{"divisionId": 1, "prov": "北京"}, {"divisionId": 2, "prov": "杭州"}]
    publish(
        "标题",
        "描述",
        photos,
        price=1,
        category_json=json.dumps(category),
        location_json=json.dumps({"division_id": 2, "all": places}),
    )
    [item] = shop.sent(PUBLISH)
    assert (item["itemCatDTO"]["catName"], item["itemAddrDTO"]["prov"]) == ("镜头", "杭州")
    assert set(shop.apis) == {"upload", PUBLISH}


def test_flat_postage_is_charged_to_the_buyer_in_cents(shop, photos):
    publish("标题", "描述", photos, price=1, delivery="一口价", post_price=8.05)
    fee = shop.sent(PUBLISH)[0]["itemPostFeeDTO"]
    assert (fee["postPriceInCent"], fee["canFreeShipping"]) == ("805", False)


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        # A dropped connection may already have published the item, so no retry.
        (requests.ConnectionError("reset"), "submission_unknown"),
        ({}, "submission_unknown"),
        ("FAIL_BIZ::参数错误", "submission_rejected"),
    ],
)
def test_failed_publish_says_whether_the_item_may_already_exist(shop, photos, reply, status):
    shop.on(PUBLISH, reply)
    with pytest.raises(PartialResultError) as caught:
        publish("标题", "描述", photos, price=1)
    assert caught.value.data["status"] == status
    assert caught.value.data["requires_readback"] is (status == "submission_unknown")
    assert len(caught.value.data["images"]) == 2  # Uploaded images can be reused.


def test_failure_before_submit_is_reported_as_not_submitted(shop, photos):
    shop.on(ADDRESS, "FAIL_BIZ::x")
    with pytest.raises(PartialResultError) as caught:
        publish("标题", "描述", photos, price=1)
    assert caught.value.data["status"] == "not_submitted"
    assert not shop.sent(PUBLISH)


RECEIPT = json.dumps([{"url": "https://img.alicdn.com/a.jpg", "width": 1, "height": 1}])


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "字" * 31},
        {"title": "围巾😀"},
        {"title": " "},
        {"desc": ""},
        {"price": 1.999},
        {"price": -1},
        {"price": float("nan")},
        {"images_json": "[]"},
        {"images_json": "{"},
        {"images_json": '[{"url": "https://evil.example/a.jpg", "width": 1, "height": 1}]'},
        {"category_json": '{"cat_id": "1"}'},
        {"attr": ["品牌"]},
    ],
)
def test_invalid_publish_input_is_rejected_before_any_request(account, gateway, bad):
    with pytest.raises(GoofishError):
        publish(**{"title": "标题", "desc": "描述", "price": 1, "images_json": RECEIPT, **bad})
    assert not gateway.calls


# ---------- Category ----------


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        # A virtual category has no Taobao category, and the prediction omits it too.
        (
            categories(("电子资料", "21", None, True), ("其他", "22", None, False)),
            ("电子资料", "21", "", 0.9),
        ),
        # A candidate selected by the user wins over the model prediction.
        (
            categories(
                ("键盘", "20", "300", False),
                ("键鼠套装", "23", "301", True),
                predict={
                    "catId": "1",
                    "catName": "键盘",
                    "channelCatId": "20",
                    "tbCatId": "300",
                    "confidence": 0.5,
                },
            ),
            ("键鼠套装", "23", "301", 0.5),
        ),
        (
            categories(
                predict={"catId": "1", "catName": "键盘", "channelCatId": "20", "tbCatId": "300"}
            ),
            ("键盘", "20", "300", None),
        ),
    ],
)
def test_category_follows_the_selected_candidate(shop, response, expected):
    shop.on(RECOMMEND, response)
    out = recommend("标题")
    assert (out["cat_name"], out["channel_cat_id"], out["tb_cat_id"], out["confidence"]) == expected


def test_virtual_category_publishes_with_an_empty_taobao_category(shop, photos):
    shop.on(RECOMMEND, categories(("电子资料", "21", None, True)))
    publish("标题", "描述", photos, price=1)
    assert shop.sent(PUBLISH)[0]["itemCatDTO"]["tbCatId"] == ""


def test_publishing_stops_when_no_category_is_identified(shop, photos):
    shop.on(RECOMMEND, categories(("其他服务", None, None, True)))
    with pytest.raises(GoofishError, match="selected category"):
        publish("标题", "描述", photos, price=1)
    assert not shop.sent(PUBLISH)


# ---------- Update ----------


@pytest.mark.parametrize(
    ("change", "field", "expected"),
    [
        ({"price": 80.01}, "itemPriceDTO", {"priceInCent": "8001", "origPriceInCent": "0"}),
        ({"clear_attrs": True}, "itemLabelExtList", [CATEGORY]),
    ],
)
def test_update_changes_only_the_requested_field(shop, change, field, expected):
    assert update("123", **change)["ok"] is True
    [sent] = shop.sent(EDIT)
    assert sent[field] == expected
    assert {k: sent[k] for k in detail() if k != field} == {
        k: v for k, v in detail().items() if k != field
    }
    # The PC edit page adds this scene field on submit.
    assert sent["publishScene"] == "pcMainPublish"


def test_update_reports_every_old_and_new_value(shop, photos):
    result = update("123", title="新标题", desc="新正文", price=59, images=photos[:1])
    assert result["changed"] == {
        "title": {"old": "旧标题", "new": "新标题"},
        "desc": {"old": "正文", "new": "新正文"},
        "price": {"old": 80, "new": 59},
        "images": {
            "old": ["https://img.alicdn.com/old.jpg"],
            "new": ["https://img.alicdn.com/a.jpg"],
        },
    }


def element(*children):
    return {"type": "Element", "children": list(children)}


def text(value):
    return {"type": "Text", "text": value}


PICTURE = {"type": "Image", "properties": {"url": "https://img.alicdn.com/i.png"}}


def test_new_title_keeps_the_body_when_the_title_is_embedded(shop):
    """Some items repeat the title on the first line of the description.

    Changing the title must leave the body, its blank lines, and its images
    alone.
    """
    rich = {
        "version": "1.0",
        "children": [element(text("旧标题")), element(PICTURE, text("第一行"))],
    }
    shop.on(
        DETAIL_API,
        detail(
            itemTextDTO={
                "title": "旧标题",
                "desc": "旧标题\n\n第一行\n\n",
                "titleDescSeparate": "false",
                "richTextDesc": json.dumps(rich),
            }
        ),
    )
    update("123", title="新标题")
    sent = shop.sent(EDIT)[0]["itemTextDTO"]
    assert (sent["title"], sent["desc"]) == ("新标题", "新标题\n\n第一行\n\n")
    assert json.loads(sent["richTextDesc"]) == {
        **rich,
        "children": [element(text("新标题")), rich["children"][1]],
    }


def test_new_title_leaves_a_separate_description_alone(shop):
    shop.on(
        DETAIL_API,
        detail(
            itemTextDTO={
                "title": "旧标题",
                "desc": "旧标题也出现在正文",
                "titleDescSeparate": "true",
            }
        ),
    )
    update("123", title="新标题")
    assert shop.sent(EDIT)[0]["itemTextDTO"]["desc"] == "旧标题也出现在正文"


def test_new_description_replaces_every_line(shop, tmp_path):
    (tmp_path / "desc.txt").write_text("一\n二")
    shop.on(
        DETAIL_API,
        detail(
            itemTextDTO={
                "title": "旧标题",
                "desc": "旧标题\n旧",
                "titleDescSeparate": "false",
                "richTextDesc": json.dumps({"children": [element(PICTURE)]}),
            }
        ),
    )
    update("123", desc_file=str(tmp_path / "desc.txt"))
    sent = shop.sent(EDIT)[0]["itemTextDTO"]
    assert sent["desc"] == "旧标题\n一\n二"
    assert [e["children"][0]["text"] for e in json.loads(sent["richTextDesc"])["children"]] == [
        "旧标题",
        "一",
        "二",
    ]


@pytest.mark.parametrize("count", [1, 2])
def test_new_images_keep_their_order_and_the_first_is_the_cover(shop, photos, count):
    result = CliRunner().invoke(
        app, ["item", "update", "123", "--images", *photos[:count], "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    images = shop.sent(EDIT)[0]["imageInfoDOList"]
    assert [(i["url"][-5:], i["major"]) for i in images] == [("a.jpg", True), ("b.jpg", False)][
        :count
    ]


@pytest.mark.parametrize("status", ["1", "-2", None])
def test_items_not_on_sale_are_never_written(shop, photos, status):
    """Editing a delisted item relists it, and polishing spends the daily quota."""
    shop.on(DETAIL_API, detail(itemStatus=status))
    for write in (lambda: update("123", price=1, images=photos), lambda: polish("123")):
        with pytest.raises(GoofishError, match="not on sale"):
            write()
    assert set(shop.apis) == {DETAIL_API}
    shop.on(DETAIL_API, detail())
    polish("123")  # A rejected attempt does not spend the write budget.


def test_service_items_fall_back_to_the_general_edit_api(shop):
    shop.on(EDIT, LEAD_REJECTED)
    assert update("123", price=59)["ok"] is True
    assert shop.sent(LEAD_EDIT) == shop.sent(EDIT)


def test_other_edit_failures_do_not_trigger_the_fallback(shop):
    shop.on(EDIT, "FAIL_BIZ::x")
    with pytest.raises(GoofishError):
        update("123", price=59)
    assert not shop.sent(LEAD_EDIT)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"title": " "},
        {"price": 0},
        {"price": 59.999},
        {"title": "字" * 31},
        {"desc": "字" * 1501},
        {"desc": "a", "desc_file": __file__},
        {"images": ["missing.png"]},
        {"images": ["x"] * 10},
    ],
)
def test_invalid_update_input_is_rejected_before_any_request(account, gateway, bad):
    with pytest.raises(GoofishError):
        update("123", **bad)
    assert not gateway.calls


# ---------- Attributes ----------


OPTIONS = json.dumps(
    {
        "ok": True,
        "data": {"raw": {"data": categories(("散热器", "20", "300", True), properties=[BRAND])}},
    }
)


@pytest.mark.parametrize("choice", ["品牌=雅浚", "1:2"])
def test_changing_one_attribute_keeps_the_others(shop, choice):
    update("123", attr=[choice], attributes_json=OPTIONS)
    labels = shop.sent(EDIT)[0]["itemLabelExtList"]
    assert labels[:2] == [CONDITION, CATEGORY]
    assert (labels[2]["properties"], "labelId" in labels[2]) == ("1##品牌:2##雅浚", False)


def test_clearing_attributes_can_keep_a_current_one_by_name(shop):
    update("123", clear_attrs=True, attr=["成色=全新"])
    assert shop.sent(EDIT)[0]["itemLabelExtList"] == [CATEGORY, CONDITION]


@pytest.mark.parametrize(
    ("attr", "source"),
    [
        (["品牌=未知"], OPTIONS),
        (["9:999"], OPTIONS),
        (["1:2", "1:3"], OPTIONS),
        (["品牌=雅浚"], ""),
        # Ambiguous attribute with a duplicate name.
        (
            ["品牌=雅浚"],
            json.dumps(
                categories(
                    ("散热器", "20", "", True),
                    properties=[BRAND, {"cardData": {**BRAND["cardData"], "propertyId": 5}}],
                )
            ),
        ),
        # The recommendation belongs to another category.
        (["1:2"], json.dumps(categories(("键盘", "99", "", True), properties=[BRAND]))),
        (None, json.dumps({"channel_cat_id": "99"})),
        (None, json.dumps({"channel_cat_id": "20", "cat_id": "9"})),
    ],
)
def test_unclear_attribute_choices_never_reach_the_platform(shop, photos, attr, source):
    with pytest.raises(GoofishError):
        update("123", images=photos, attr=attr, attributes_json=source)
    assert set(shop.apis) == {DETAIL_API}


def test_published_attributes_include_the_category(shop, photos):
    shop.on(RECOMMEND, categories(("散热器", "20", "300", True), properties=[BRAND]))
    publish("标题", "描述", photos, price=1, attr=["品牌=雅浚"])
    assert [x["properties"] for x in shop.sent(PUBLISH)[0]["itemLabelExtList"]] == [
        "-10000##分类:20##散热器",
        "1##品牌:2##雅浚",
    ]


@pytest.mark.parametrize("item_id", ["", "abc", "１２３"])
def test_polish_rejects_malformed_item_ids(account, gateway, item_id):
    with pytest.raises(GoofishError):
        polish(item_id)
    assert not gateway.calls


# ---------- Dry runs and guards ----------


def test_dry_runs_never_touch_the_account(gateway, photos):
    category = json.dumps({"cat_id": "1", "cat_name": "散热器", "channel_cat_id": "20"})
    assert (
        publish("标题", "描述", photos, price=1, category_json=category, dry_run=True)["ok"] is None
    )
    preview = update(
        "123",
        title="新标题",
        desc="新正文",
        price=59,
        images=photos,
        attr=["1:2"],
        attributes_json=OPTIONS,
        dry_run=True,
    )
    [chosen] = preview["would_overwrite"].pop("itemLabelExtList")
    assert chosen["properties"] == "1##品牌:2##雅浚"
    assert preview["would_overwrite"] == {
        "itemTextDTO": {"title": "新标题", "desc": "新正文"},
        "itemPriceDTO": {"priceInCent": "5900"},
        "imageInfoDOList": [{"source": path} for path in photos],
    }
    assert preview["ok"] is None
    assert polish("123", dry_run=True)["ok"] is None
    assert not gateway.calls


WRITES = {
    "publish": lambda: publish("标题", "描述", images_json=RECEIPT, price=1),
    "update": lambda: update("123", price=1),
    "polish": lambda: polish("123"),
    "delete": lambda: delete("123"),
}


@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES)
def test_every_write_shares_one_budget(shop, photos, write):
    write()
    before = len(shop.calls)
    with pytest.raises(RateLimitedError):
        delete("123")
    with pytest.raises(RateLimitedError):
        update("123", images=photos)
    assert shop.apis[before:] == [DETAIL_API]  # No image upload while rate limited.


def test_budget_follows_the_configured_rate(shop, monkeypatch):
    monkeypatch.setenv("GOOFISH_WRITE_RPM", "2")
    delete("123")
    delete("123")
    with pytest.raises(RateLimitedError) as caught:
        delete("123")
    assert 0 < caught.value.retry_after <= 60


def test_risk_control_stops_all_writes_until_reset(shop, monkeypatch, home):
    monkeypatch.setenv("GOOFISH_WRITE_RPM", "9")
    shop.on(DELETE, "RGV587_ERROR::SM", {})
    with pytest.raises(RiskControlError):
        delete("123")
    before = len(shop.calls)
    with pytest.raises(RiskControlError, match="circuit breaker"):
        delete("123")
    assert len(shop.calls) == before
    # The circuit breaker is per account.
    session_mod.write_cookies_json(home / "cookies.json", {"unb": "u2", "_m_h5_tk": "tk_1"})
    delete("123")
    session_mod.write_cookies_json(home / "cookies.json", {"unb": "u1", "_m_h5_tk": "tk_1"})
    reset_guard()
    delete("123")


@pytest.mark.parametrize("state", ["{broken", '{"item.write": "x"}', "[]"])
def test_corrupt_guard_state_blocks_writes_instead_of_resetting(shop, state_home, state):
    (state_home / "limiter.json").write_text(state)
    with pytest.raises(GoofishError):
        delete("123")
    assert not shop.calls
    assert (state_home / "limiter.json").read_text() == state


# ---------- Images and list ----------


def test_sideways_photos_are_uploaded_upright(shop, tmp_path):
    path = tmp_path / "phone.jpg"
    for orientation in range(1, 9):
        image = Image.new("RGB", (12, 8), "red")
        exif = image.getexif()
        exif[274] = orientation
        image.save(path, exif=exif)
        upload(str(path))
        sent = shop.sent("upload")[-1]
        with Image.open(BytesIO(sent)) as result:
            assert result.size == ((8, 12) if orientation >= 5 else (12, 8))
            assert result.getexif().get(274, 1) == 1
        if orientation == 1:
            assert sent == path.read_bytes()


@pytest.mark.parametrize(
    "reply",
    [
        (200, {"success": False}),
        (500, {}),
        (200, {"success": True, "object": {"url": "https://img.alicdn.com/a.jpg"}}),
        (200, {"success": True, "object": {"url": "https://evil.example/a.jpg", "pix": "1x1"}}),
    ],
)
def test_upload_succeeds_only_with_a_complete_receipt(shop, photos, reply):
    shop.on("upload", reply)
    with pytest.raises(GoofishError):
        upload(photos[0])


def test_item_list_walks_pages_without_duplicates(shop):
    def card(i, **extra):
        return {
            "cardData": {
                "id": i,
                "title": f"商品{i}",
                "itemStatus": 0,
                "priceInfo": {"preText": "¥", "price": "9.5"},
                **extra,
            }
        }

    tags = {
        "itemLabelDataVO": {
            "labelData": {
                "r": {
                    "tagList": [
                        {"data": {"type": "text", "content": "2人想要"}},
                        {"data": {"type": "img", "content": "freeShippingIcon"}},
                    ]
                }
            }
        }
    }
    shop.on(
        "mtop.idle.web.xyh.item.list",
        {"topItem": card(1), "cardList": [card(1), card(2, **tags)], "nextPage": True},
        {"cardList": [card(2), card(3, itemStatus=1)], "nextPage": True},
        {"cardList": [card(3)], "nextPage": True},
    )  # Stop even when nextPage stays true.
    items = list_items()["items"]
    assert [(i["rank"], i["item_id"], i["status"]) for i in items] == [
        (1, "1", "在售"),
        (2, "2", "在售"),
        (3, "3", "已下架"),
    ]
    assert (items[1]["price"], items[1]["tags"]) == ("¥9.5", ["2人想要"])
    assert len(shop.calls) == 3
    assert list_items(limit=1)["total"] == 1
