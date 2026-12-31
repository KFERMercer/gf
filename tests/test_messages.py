"""Messages: send confirmation, history paging, chat lists, and push decoding,
all over a real local WebSocket server.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time

import pytest
from websockets.exceptions import ConnectionClosed

from gf.commands.message import list_chats as list_chats_module
from gf.commands.message.history import history
from gf.commands.message.list_chats import list_chats
from gf.commands.message.send import send
from gf.commands.message.watch import watch
from gf.core import message_history, ws
from gf.core.errors import GoofishError
from gf.core.sign import decode_push, generate_mid, generate_sign, generate_uuid

from .conftest import ok

SEND = "/r/MessageSend/sendByReceiverScope"
CREATE = "/r/SingleChatConversation/create"
NEWEST = "/r/Conversation/listNewest"
PAGE = "/r/MessageManager/listUserMessages"
SESSIONS = "mtop.taobao.idlemessage.pc.session.sync"


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    """Cut waits down to milliseconds when the server stays silent. The happy path is unchanged."""
    monkeypatch.setitem(ws.recv_ack.__kwdefaults__, "timeout", 0.1)
    monkeypatch.setitem(ws.wait_ready.__kwdefaults__, "timeout", 0.1)
    monkeypatch.setattr(message_history, "_REJECT_BACKOFF", 0)
    monkeypatch.setattr(list_chats_module, "_SETTLE_SECS", 0.05)


def b64(value):
    return base64.b64encode(
        value if isinstance(value, bytes) else json.dumps(value).encode()
    ).decode()


def push(*items):
    return {
        "lwp": "/s/sync",
        "headers": {"mid": "push", "sid": "s"},
        "body": {"syncPushPackage": {"data": [{"data": item} for item in items]}},
    }


def message(mid, at, content, sender="u2", nick="买家", kind=1):
    """One record from a message page. The body is base64-wrapped JSON."""
    return {
        "message": {
            "messageId": mid,
            "createAt": at,
            "sender": {"uid": f"{sender}@goofish"},
            "receivers": ["u1@goofish"],
            "content": {"custom": {"data": b64(content)}},
            "extension": {"sessionType": kind, "senderUserId": sender, "reminderTitle": nick},
        }
    }


def words(value):
    return {"contentType": 1, "text": {"text": value}}


def page(*models, cursor=None):
    return {
        "userMessageModels": list(models),
        "hasMore": int(cursor is not None),
        "nextCursor": cursor,
    }


# ---------- Send ----------


def test_message_is_sent_after_ready_and_confirmed_by_its_own_reply(im):
    im.on(
        SEND,
        lambda f: [
            {"code": 200, "headers": {"mid": "someone-else"}, "body": {"messageId": "wrong"}},
            ok(f, {"messageId": "m1"}),
        ],
    )
    result = send("c1", "u2", "你好")
    assert (result["ok"], result["message_id"]) == (True, "m1")
    [frame] = im.sent(SEND)
    content, receivers = frame["body"]
    assert (content["cid"], receivers["actualReceivers"]) == (
        "c1@goofish",
        ["u2@goofish", "u1@goofish"],
    )
    assert json.loads(base64.b64decode(content["content"]["custom"]["data"])) == words("你好")
    # The live server rejects requests sent before the ready notification.
    ready = next(i for i, f in enumerate(im.frames) if f["headers"]["mid"] == "ready")
    assert ready < im.frames.index(frame)
    assert im.sent("/reg")[0]["headers"]["token"] == "im-token"


@pytest.mark.parametrize(
    "reply",
    [
        lambda f: [ok(f, code=400)],
        lambda f: [],
        lambda f: None,
    ],
    ids=["rejected", "silent", "disconnected"],
)
def test_unconfirmed_send_is_never_reported_as_success(im, reply):
    im.on(SEND, reply)
    with pytest.raises((GoofishError, ConnectionClosed)):
        send("c1", "u2", "你好")
    assert len(im.sent(SEND)) == 1  # Never resend automatically, or the peer gets it twice.


@pytest.mark.parametrize(
    ("lwp", "reply"),
    [
        ("/reg", lambda f: [ok(f, code=401), {"lwp": "/s/vulcan", "headers": {"mid": "ready"}}]),
        ("/reg", lambda f: [ok(f)]),
        (CREATE, lambda f: [ok(f, code=500)]),
        (CREATE, lambda f: [ok(f, {})]),
        (CREATE, lambda f: []),
    ],
    ids=["login-rejected", "never-ready", "create-rejected", "create-without-id", "create-silent"],
)
def test_nothing_is_sent_when_the_chat_is_not_established(im, lwp, reply):
    im.on(lwp, reply)
    with pytest.raises(GoofishError, match="nothing sent|registration failed"):
        send("0", "u2", "你好", item_id="123")
    assert not im.sent(SEND)
    assert bool(im.sent(CREATE)) == (lwp == CREATE)


def test_first_message_goes_to_the_newly_created_chat(im):
    im.on(CREATE, lambda f: [ok(f, {"singleChatConversation": {"cid": "new@goofish"}})])
    im.on(SEND, lambda f: [ok(f, {"messageId": "m1"})])
    assert (
        send(
            "0",
            "u2",
            kind="image",
            image_url="https://x/a.jpg",
            image_width=1,
            image_height=2,
            item_id="123",
        )["cid"]
        == "new"
    )
    assert im.sent(CREATE)[0]["body"][0]["extension"] == {"itemId": "123"}
    content = im.sent(SEND)[0]["body"][0]
    assert content["cid"] == "new@goofish"
    assert (
        json.loads(base64.b64decode(content["content"]["custom"]["data"]))["image"]["pics"][0][
            "height"
        ]
        == 2
    )


# ---------- History ----------


def test_history_walks_every_page_and_reads_each_kind_of_message(im):
    card = {"contentType": 26, "dxCard": {"item": {"main": {"exContent": {"title": "我已付款"}}}}}
    picture = {
        "contentType": 2,
        "image": {"pics": [{"url": "https://x/a.jpg"}, {"url": "https://x/b.jpg"}]},
    }
    tip = {"contentType": 14, "tip": {"tip": '你已发货 <a href="https://x">去看看</a>'}}
    pages = {
        9007199254740991: page(
            message("m3", 1776780018537, card), message("m4", 1776780018538, picture), cursor=7
        ),
        7: page(
            message("m1", 1, words("在吗")),
            message("m2", 2, tip),
            message("m3", 1776780018537, card),
        ),
    }
    im.on(PAGE, lambda f: [ok(f, pages[f["body"][2]])])
    rows = history("c1")
    assert [(r["message_id"], r["msg_kind"], r["summary"]) for r in rows] == [
        ("m1", "text", "在吗"),
        ("m2", "tip", "你已发货 去看看"),
        ("m3", "trade_card", "我已付款"),
        ("m4", "image", "[图片×2]"),
    ]
    assert rows[2]["created_at_iso"] == "2026-04-21T22:00:18+08:00"
    assert (rows[0]["send_user_id"], rows[0]["receiver_user_ids"]) == ("u2", ["u1"])
    assert [r["message_id"] for r in history("c1", limit=2)] == ["m3", "m4"]


@pytest.mark.parametrize(
    "reply",
    [
        lambda f: [ok(f, code=400)],
        lambda f: [ok(f, {})],
        # The cursor does not move.
        lambda f: [ok(f, page(message("m", 1, words("x")), cursor=f["body"][2]))],
        lambda f: [ok(f, page(cursor=5))],
        lambda f: None,
    ],
    ids=["rejected", "malformed", "stuck-cursor", "empty-page", "disconnected"],
)
def test_incomplete_history_is_an_error_not_a_short_list(im, reply):
    im.on(PAGE, reply)
    with pytest.raises(GoofishError):
        history("c1", timeout=2)


def test_command_returns_at_once_when_pushes_arrive_with_the_last_reply(im):
    """The client pauses reading once 16 frames are buffered.

    On close it then misses the server reply, so the command used to wait out
    the full timeout.
    """
    im.on(PAGE, lambda f: [ok(f, page(message("m1", 1, words("在吗")))), *[push()] * 20])
    started = time.monotonic()
    assert len(history("c1")) == 1
    assert time.monotonic() - started < 2


# ---------- Chat list ----------


def conversation(cid, **extra):
    """A recent conversation from the phone client."""
    return {
        "singleChatUserConversation": {
            "cid": f"{cid}@goofish",
            "redPoint": 2,
            "modifyTime": 5,
            "lastMessage": {
                "message": {
                    "messageId": f"m-{cid}",
                    "extension": {
                        "sessionType": "1",
                        "senderUserId": "u2",
                        "reminderUrl": "fleamarket://message_chat?itemId=77&peerUserId=u2",
                    },
                }
            },
            **extra,
        }
    }


def test_chat_list_merges_every_source_and_identifies_the_other_person(im, gateway):
    activation = {
        "sessionId": "web",
        "operation": {
            "sessionInfo": {
                "sessionType": 1,
                "extensions": {
                    "itemId": "88",
                    "ownerUserId": "u1@goofish",
                    "extUserId": "u3@goofish",
                },
            }
        },
    }
    unread = {"1": "unread@goofish", "2": 1, "3": "m9", "4": "9"}
    gateway.on(
        SESSIONS,
        {
            "sessions": [
                {
                    "session": {
                        "sessionId": "web",
                        "sessionType": 1,
                        "ownerInfo": {"userId": "u1"},
                        "userInfo": {"userId": "u1", "nick": "我"},
                    }
                },
                {
                    "session": {"sessionId": "official", "sessionType": 3},
                    "message": {"summary": {"summary": "通知", "ts": 1}},
                },
            ]
        },
    )
    im.on(
        "/reg",
        lambda f: [
            ok(f),
            push(b64(activation), json.dumps(unread)),
            {"headers": {"mid": "odd"}, "body": [1]},
            {"lwp": "/s/vulcan", "headers": {"mid": "ready"}, "body": {}},
        ],
    )
    im.on(
        NEWEST,
        lambda f: [ok(f, [conversation("phone"), {"singleChatUserConversation": {"cid": ""}}])],
    )
    latest = {
        "web": message("m1", 30, words("还在吗"), sender="u3", nick="老王"),
        "phone": message("m2", 20, words("可以少点吗"), nick="小李"),
        "unread": message("m9", 10, words("好的"), nick="小李"),
    }
    im.on(PAGE, lambda f: [ok(f, page(latest[f["body"][0].split("@")[0]]))])

    result = list_chats()

    assert [
        (r["session_id"], r["peer_user_id"], r["peer_nick"], r["last_msg"])
        for r in result["sessions"]
    ] == [
        ("web", "u3", "老王", "还在吗"),
        ("phone", "u2", "小李", "可以少点吗"),
        ("unread", "u2", "小李", "好的"),
        ("official", "", "", "通知"),
    ]
    assert [r["item_id"] for r in result["sessions"]] == ["88", "77", "", ""]
    assert result["sessions"][1]["unread"] == 2
    assert (result["from_baseline"], result["from_watch"], result["metadata_complete"]) == (
        2,
        2,
        True,
    )
    assert list_chats(exclude_system=True)["excluded_system_count"] == 1
    pages = len(im.sent(PAGE))
    fast = list_chats(fast=True)
    assert (fast["total"], fast["metadata_complete"], len(im.sent(PAGE))) == (4, False, pages)


def test_chat_list_survives_losing_the_live_connection(im, gateway):
    gateway.on(
        SESSIONS,
        {
            "sessions": [
                {
                    "session": {
                        "sessionId": "c1",
                        "sessionType": 1,
                        "userInfo": {"userId": "u2", "nick": "小李"},
                    },
                    "message": {"summary": {"summary": "在吗", "ts": 5}},
                }
            ]
        },
    )
    im.on("/reg", lambda f: None)
    result = list_chats()
    assert [(r["session_id"], r["last_msg"], r["metadata_status"]) for r in result["sessions"]] == [
        ("c1", "在吗", "stale")
    ]
    assert result["metadata_complete"] is False
    assert {e["stage"] for e in result["metadata_errors"]} >= {"recent_message"}


# ---------- Concurrent reading of chat summaries ----------


CIDS = [f"c{i}" for i in range(12)]


def recent(account, cids=CIDS):
    """Return the results and the elapsed time.

    The total timeout is generous, so a slow shutdown shows up directly.
    """
    started = time.monotonic()
    histories, errors = asyncio.run(message_history.recent_messages(account, cids, timeout=8))
    return histories, errors, time.monotonic() - started


def reply_with_own_id(frame):
    return ok(frame, page(message(f"m-{frame['body'][0].split('@')[0]}", 1, words("x"))))


def test_out_of_order_replies_reach_the_right_chat(im, account):
    waiting = []

    def shuffle(frame):
        """Answer in reverse order once the in-flight limit is reached."""
        waiting.append(frame)
        if len(waiting) < 3:
            return []
        batch, waiting[:] = waiting[::-1], []
        return [
            ok(f, code=500) if f["body"][0] == "c3@goofish" else reply_with_own_id(f) for f in batch
        ]

    im.on(PAGE, shuffle)
    histories, errors, _ = recent(account)
    assert {cid: rows[0]["message_id"] for cid, rows in histories.items()} == {
        c: f"m-{c}" for c in CIDS if c != "c3"
    }
    assert list(errors) == ["c3"]


def test_reading_chats_ends_at_once_even_while_pushes_keep_arriving(im, account):
    """The client must stop reading as soon as the last reply arrives.

    Pushes that arrive together with the final reply used to keep it busy until
    the total timeout.
    """
    im.on(PAGE, lambda f: [reply_with_own_id(f), *[push()] * 100])
    histories, errors, elapsed = recent(account)
    assert (len(histories), errors) == (len(CIDS), {})
    assert elapsed < 4


def test_disconnect_fails_fast_and_keeps_finished_chats(im, account):
    def drop_the_last_batch(frame):
        """Drop the connection with the last three requests in flight and unanswered.

        No later send can discover the disconnect for them.
        """
        count = len(im.sent(PAGE))
        return [reply_with_own_id(frame)] if count <= 9 else [] if count < 12 else None

    im.on(PAGE, drop_the_last_batch)
    histories, errors, elapsed = recent(account)
    assert (len(histories), len(errors)) == (9, 3)
    assert set(histories) | set(errors) == set(CIDS)
    assert elapsed < 2


async def test_reading_the_chat_list_can_be_cancelled_as_a_push_arrives(im, account, monkeypatch):
    """Cancelling the chat list read must take effect when a push arrives.

    A cancellation that races with an incoming push used to be swallowed, so the
    read waited out the whole duration.
    """
    received = asyncio.Event()
    recv = ws.ClientConnection.recv

    async def recv_then_signal(connection):
        frame = await recv(connection)
        received.set()
        return frame

    monkeypatch.setattr(ws.ClientConnection, "recv", recv_then_signal)
    task = asyncio.create_task(ws.collect_session_cids(account, duration=5))
    await received.wait()  # The frame is out, but the receive loop is not awake yet.
    task.cancel()
    await asyncio.wait({task}, timeout=1)
    assert task.cancelled()


@pytest.mark.parametrize(
    ("rejections", "requests", "failed"), [(1, 5, set()), (99, 4, {"c1", "c2"})]
)
def test_rate_limited_chats_are_retried_once_then_left_alone(
    im, account, rejections, requests, failed
):
    left = {"c1@goofish": rejections, "c2@goofish": rejections}

    def limited(frame):
        cid = frame["body"][0]
        if left.get(cid, 0) > 0:
            left[cid] -= 1
            return [ok(frame, code=400)]
        return [reply_with_own_id(frame)]

    im.on(PAGE, limited)
    histories, errors, _ = recent(account, ["c0", "c1", "c2"])
    assert (set(errors), len(im.sent(PAGE))) == (failed, requests)
    assert "c0" in histories


# ---------- Pushes and protocol encoding ----------


def test_watch_prints_each_event_once_in_any_encoding(im, capsys, monkeypatch):
    text = {
        "sessionId": "c1",
        "operation": {
            "content": {**words("可以砍价吗"), "reminder": {"reminderTitle": "小李"}},
            "senderInfo": {"senderUserId": "u2"},
        },
    }
    wrapped = {
        "sessionId": "c1",
        "operation": {
            "content": {"contentType": 101, "custom": {"data": b64(words("hi"))}},
            "senderInfo": {"senderUserId": "u2"},
        },
    }
    # MessagePack for {"1": {"2": "c2@goofish", "10": {"reminderContent": "旧"}}}
    legacy = (
        bytes.fromhex("81a13182a132aa")
        + b"c2@goofish"
        + bytes.fromhex("a2313081af")
        + b"reminderContent"
        + bytes.fromhex("a3")
        + "旧".encode()
    )
    read = {"1": ["m1"], "2": 2, "3": "c1@goofish", "4": 1, "5": "9"}
    im.on(
        "/reg",
        lambda f: [
            push(b64(text), json.dumps(wrapped), b64(legacy), json.dumps(read), "!broken"),
            {**push(b64(text)), "lwp": "/s/para"},
        ],
    )
    im.on("/r/SyncStatus/ackDiff", lambda f: None)

    async def stop(_seconds):
        raise KeyboardInterrupt

    real_sleep = asyncio.sleep
    monkeypatch.setattr(ws.asyncio, "sleep", lambda s: stop(s) if s in (1.0, 3) else real_sleep(s))
    watch()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(e["event"], e["cid"], e.get("send_message")) for e in events] == [
        ("message", "c1", "可以砍价吗"),
        ("message", "c1", "hi"),
        ("message", "c2", "旧"),
        ("read", "c1", None),
    ]
    assert (events[0]["send_user_id"], events[0]["send_user_name"]) == ("u2", "小李")


def test_signature_matches_the_web_client():
    assert (
        generate_sign("1700000000000", "abcdef123456", '{"title":"你好😀"}')
        == "3c7a3faa79333fc72210be29f99c62d1"
    )


def test_message_ids_stay_unique_within_one_millisecond():
    """A collision pairs a reply with the wrong request."""
    mids = [generate_mid() for _ in range(2000)]
    assert len({m[:-2][-13:] for m in mids}) == len(mids)
    assert all(re.fullmatch(r"\d{14,16} 0", m) for m in mids)
    assert len({generate_uuid() for _ in range(2000)}) == 2000


@pytest.mark.parametrize(
    ("packed", "expected"),
    [
        # Expected values come from the web client JS. 64-bit integers become
        # strings, and whole-number floats become integers.
        (
            "84a131cf0000019ba0000000a132ce00000005a133ffa134cb3ff0000000000000",
            {"1": "1767915913216", "2": 5, "3": -1, "4": 1},
        ),
        ("8201c3029201c0", {"1": True, "2": [1, None]}),
        ("82a16bcb7ff8000000000000a16ed3ffffffffffffffff", {"k": None, "n": "-1"}),
        ("82a16bda0006e4bda0e5a5bda173d9026869", {"k": "你好", "s": "hi"}),
        ("dc00020102", [1, 2]),
    ],
)
def test_legacy_pushes_decode_like_the_web_client(packed, expected):
    assert json.dumps(decode_push(b64(bytes.fromhex(packed)))) == json.dumps(expected)


@pytest.mark.parametrize("packed", ["", "81a16b", "da00ff61", "0102", "c1", "818001"])
def test_corrupt_pushes_are_rejected(packed):
    with pytest.raises(ValueError):
        decode_push(b64(bytes.fromhex(packed)))
