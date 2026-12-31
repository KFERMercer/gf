"""Goofish IM WebSocket runtime.

Speaks LWP, the DingTalk long-polling WebSocket protocol, as JSON rather than
Protobuf, at wss://wss-goofish.dingtalk.com/.

Responsibilities:
- Connect and send `/reg` with accessToken auth
- Send the `/!` heartbeat every 15 seconds
- Acknowledge inbound frames with code=200, echoing mid, sid, app-key, ua, dt
- Send upstream business frames: send_msg, list_user_messages, create_chat
- Decode push payloads, falling back to msgpack when JSON fails
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any
from urllib.parse import parse_qs, urlsplit

import websockets
from loguru import logger
from websockets.asyncio.client import ClientConnection

from gf.core.errors import GoofishError
from gf.core.session import Session
from gf.core.sign import decode_push, generate_mid, generate_uuid
from gf.core.token import IM_APP_KEY, get_access_token

WS_URL = "wss://wss-goofish.dingtalk.com/"
UA_WEB = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
)
UA_IM = (
    UA_WEB
    + " DingTalk(2.1.5) OS(Windows/10) Browser(Chrome/133.0.0.0) "
    + "DingWeb/2.1.5 IMPaaS DingWeb/2.1.5"
)


def _cookie_header(session: Session) -> str:
    return "; ".join(f"{k}={v}" for k, v in session.http.cookies.get_dict().items())


def _handshake_headers(session: Session) -> dict[str, str]:
    return {
        "Cookie": _cookie_header(session),
        "Host": "wss-goofish.dingtalk.com",
        "Connection": "Upgrade",
        "Pragma": "no-cache",
        "Cache-Control": "no-cache",
        "User-Agent": UA_WEB,
        "Origin": "https://www.goofish.com",
        "Accept-Encoding": "gzip, deflate, br, zstd",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }


@asynccontextmanager
async def connect(session: Session) -> AsyncIterator[ClientConnection]:
    """Open a WebSocket connection without /reg. The caller registers and runs the heartbeat."""
    async with websockets.connect(
        WS_URL,
        additional_headers=_handshake_headers(session),
        ping_interval=None,  # LWP runs its own /! heartbeat, so disable the WS ping
        max_size=4 * 1024 * 1024,
        # A shallow queue stops reading after 16 frames, and closing then misses
        # the server close reply, so keep a deep queue.
        max_queue=65536,
    ) as ws:
        yield ws


async def register(ws: ClientConnection, session: Session, token: str) -> dict[str, str]:
    """Send `/reg` and `/r/SyncStatus/ackDiff`, returning both mids for reply checks.

    Returns as soon as the frames are written. The caller's receive loop consumes
    the replies, and `wait_ready()` validates them against the returned mids.
    Validating here would consume the `/s/vulcan` frame that
    `list_user_messages()` waits for.

    Only send paths that call `wait_ready()` check the handshake.
    `list_user_messages()` and `run_forever()` ignore the return value.
    """
    reg_mid = generate_mid()
    reg = {
        "lwp": "/reg",
        "headers": {
            "cache-header": "app-key token ua wv",
            "app-key": IM_APP_KEY,
            "token": token,
            "ua": UA_IM,
            "dt": "j",
            "wv": "im:3,au:3,sy:6",
            "sync": "0,0;0;0;",
            "did": session.device_id,
            "mid": reg_mid,
        },
    }
    await ws.send(json.dumps(reg))
    current_ms = int(time.time() * 1000)
    ack_diff_mid = generate_mid()
    ack_diff = {
        "lwp": "/r/SyncStatus/ackDiff",
        "headers": {"mid": ack_diff_mid},
        "body": [
            {
                "pipeline": "sync",
                "tooLong2Tag": "PNM,1",
                "channel": "sync",
                "topic": "sync",
                "highPts": 0,
                "pts": current_ms * 1000,
                "seq": 0,
                "timestamp": current_ms,
            }
        ],
    }
    await ws.send(json.dumps(ack_diff))
    return {"reg": reg_mid, "ack_diff": ack_diff_mid}


async def heartbeat_loop(ws: ClientConnection, interval: float = 15.0) -> None:
    """Send an empty LWP `/!` heartbeat every 15 seconds by default."""
    while True:
        try:
            await ws.send(json.dumps({"lwp": "/!", "headers": {"mid": generate_mid()}}))
        except Exception as e:
            logger.debug(f"heartbeat send failed: {e}")
            return
        await asyncio.sleep(interval)


def build_ack(msg: dict[str, Any]) -> dict[str, Any]:
    """Build a code=200 ack for an inbound frame, echoing the key headers."""
    h = msg.get("headers") or {}
    ack: dict[str, Any] = {
        "code": 200,
        "headers": {
            "mid": h.get("mid") or generate_mid(),
            "sid": h.get("sid", ""),
        },
    }
    for k in ("app-key", "ua", "dt"):
        if k in h:
            ack["headers"][k] = h[k]
    return ack


async def _recv_json(ws: ClientConnection, *, timeout: float) -> dict[str, Any] | None:
    """Receive one frame and parse it as a dict. Return None on timeout or bad JSON."""
    try:
        # On Python 3.11, wait_for can swallow a cancellation that arrives with
        # an inbound frame, so the receive loop never stops
        # (python/cpython#86296, fixed in 3.12). asyncio.timeout is unaffected.
        async with asyncio.timeout(timeout):
            raw = await ws.recv()
    except TimeoutError:
        return None
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def wait_ready(
    ws: ClientConnection,
    *,
    mids: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> bool:
    """Wait for the server to push `/s/vulcan`, acknowledging inbound frames.

    Returns True when ready. The server rejects `/r/` requests sent before
    `/s/vulcan` with `code 400`. `/reg` returns 200 on its own, so a successful
    registration does not mean the connection can send requests yet.

    With the mids from `register()`, this also checks the handshake replies:

    * A non-200 `/reg` raises. Sending after a failed registration is pointless.
    * A non-200 ackDiff only logs a warning. It returns 400 regardless of the
      `pts` value, and `collect_session_cids()` works with the same 400 while
      sync pushes keep arriving, so it is not fatal.
    """
    reg_mid = (mids or {}).get("reg")
    ack_diff_mid = (mids or {}).get("ack_diff")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return False
        frame = await _recv_json(ws, timeout=min(3.0, remaining))
        if frame is None:
            continue

        frame_mid = (frame.get("headers") or {}).get("mid")
        if reg_mid and frame_mid == reg_mid and frame.get("code") != 200:
            raise GoofishError(
                f"IM registration failed: /reg returned code={frame.get('code')}; "
                "nothing sent"
            )
        if ack_diff_mid and frame_mid == ack_diff_mid and frame.get("code") != 200:
            logger.debug("ackDiff rejected with code={} (non-fatal)", frame.get("code"))

        with suppress(Exception):
            await ws.send(json.dumps(build_ack(frame)))
        if frame.get("lwp") == "/s/vulcan":
            return True


async def recv_ack(
    ws: ClientConnection, mid: str, *, timeout: float = 10.0
) -> dict[str, Any] | None:
    """Read the frame whose mid matches `mid`, acknowledging other frames. None on timeout."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        frame = await _recv_json(ws, timeout=min(3.0, remaining))
        if frame is None:
            continue
        if (frame.get("headers") or {}).get("mid") == mid:
            return frame
        with suppress(Exception):
            await ws.send(json.dumps(build_ack(frame)))


async def send_text(ws: ClientConnection, *, myid: str, cid: str, toid: str, text: str) -> str:
    """Send one text message. Return the mid used to track the reply."""
    return await _send_custom(
        ws,
        myid=myid,
        cid=cid,
        toid=toid,
        ctype=1,
        payload={
            "contentType": 1,
            "text": {"text": text},
        },
    )


async def send_image(
    ws: ClientConnection,
    *,
    myid: str,
    cid: str,
    toid: str,
    url: str,
    width: int,
    height: int,
) -> str:
    """Send one image message. Return the mid used to track the reply."""
    return await _send_custom(
        ws,
        myid=myid,
        cid=cid,
        toid=toid,
        ctype=2,
        payload={
            "contentType": 2,
            "image": {"pics": [{"type": 0, "url": url, "width": width, "height": height}]},
        },
    )


async def _send_custom(
    ws: ClientConnection,
    *,
    myid: str,
    cid: str,
    toid: str,
    ctype: int,
    payload: dict[str, Any],
) -> str:
    mid = generate_mid()
    data_b64 = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")
    msg = {
        "lwp": "/r/MessageSend/sendByReceiverScope",
        "headers": {"mid": mid},
        "body": [
            {
                "uuid": generate_uuid(),
                "cid": f"{cid}@goofish",
                "conversationType": 1,
                "content": {
                    "contentType": 101,
                    "custom": {"type": ctype, "data": data_b64},
                },
                "redPointPolicy": 0,
                "extension": {"extJson": "{}"},
                "ctx": {"appVersion": "1.0", "platform": "web"},
                "mtags": {},
                "msgReadStatusSetting": 1,
            },
            {
                "actualReceivers": [f"{toid}@goofish", f"{myid}@goofish"],
            },
        ],
    }
    await ws.send(json.dumps(msg))
    return mid


async def create_chat(ws: ClientConnection, *, myid: str, toid: str, item_id: str) -> str:
    """Create or reuse a single chat conversation. Return the mid for reply matching."""
    mid = generate_mid()
    msg = {
        "lwp": "/r/SingleChatConversation/create",
        "headers": {"mid": mid},
        "body": [
            {
                "pairFirst": f"{toid}@goofish",
                "pairSecond": f"{myid}@goofish",
                "bizType": "1",
                "extension": {"itemId": item_id},
                "ctx": {"appVersion": "1.0", "platform": "web"},
            }
        ],
    }
    await ws.send(json.dumps(msg))
    return mid


def cid_from_create_ack(ack: dict[str, Any] | None) -> str:
    """Extract the real conversation cid from a `/r/SingleChatConversation/create` reply.

    On success the server returns the conversation at
    body.singleChatConversation.cid, in the form `<masked-cid>@goofish`.
    Sending with `cid=0` fails with code 500, so a new conversation must
    resolve this cid before it can send messages.
    """
    if not isinstance(ack, dict) or ack.get("code") != 200:
        return ""
    body = ack.get("body") or {}
    if not isinstance(body, dict):
        return ""
    conv = body.get("singleChatConversation") or {}
    candidates = [
        conv.get("cid") if isinstance(conv, dict) else None,
        body.get("cid"),
        body.get("sessionId"),
        body.get("conversationId"),
    ]
    for msgs in (body.get("messages"), body.get("messageList")):
        if isinstance(msgs, list):
            for item in msgs:
                if isinstance(item, dict):
                    candidates.append(item.get("cid"))
    if isinstance(body.get("lastMessage"), dict):
        candidates.append(body["lastMessage"].get("cid"))
    for raw in candidates:
        if not raw:
            continue
        return str(raw).split("@")[0]
    return ""


def normalize_session_type(value: Any) -> int:
    """Coerce the value to an int, or return 0 when it is missing or malformed.

    `list_chats` treats 0 and 1 as normal conversations and drops the rest as system
    chats, so an unknown type returns 0 and stays visible.
    """
    try:
        return int(value or 0)
    except (ValueError, TypeError, OverflowError):
        return 0  # Unknown types must survive the optional system filter.


def parse_newest_conversation(item: Any) -> dict[str, Any] | None:
    """Parse one `singleChatUserConversation` entry from `/r/Conversation/listNewest`."""
    if not isinstance(item, dict):
        return None
    sc = item.get("singleChatUserConversation")
    if not isinstance(sc, dict):
        return None
    last_wrapper = sc.get("lastMessage") or {}
    lm = last_wrapper.get("message") if isinstance(last_wrapper, dict) else None
    lm = lm if isinstance(lm, dict) else {}
    ext = lm.get("extension") if isinstance(lm.get("extension"), dict) else {}
    raw_cid = sc.get("cid") or lm.get("cid") or ""
    cid = str(raw_cid).split("@")[0].strip()
    if not cid:
        return None

    item_id = ""
    participants: list[str] = []
    reminder_url = ext.get("reminderUrl")
    if isinstance(reminder_url, str) and reminder_url:
        query = parse_qs(urlsplit(reminder_url).query)
        if query.get("itemId"):
            item_id = str(query["itemId"][0]).strip()
        if query.get("peerUserId"):
            participants.append(str(query["peerUserId"][0]).removesuffix("@goofish").strip())

    sender_uid = ext.get("senderUserId")
    if sender_uid:
        participants.append(str(sender_uid).removesuffix("@goofish").strip())
    sender_obj = lm.get("sender")
    if isinstance(sender_obj, dict) and sender_obj.get("uid"):
        participants.append(str(sender_obj["uid"]).removesuffix("@goofish").strip())

    raw_stype = ext.get("sessionType")
    try:
        session_type = int(raw_stype) if raw_stype is not None and raw_stype != "" else 1
    except (ValueError, TypeError):
        session_type = 1

    ts = sc.get("modifyTime") or lm.get("createAt") or ""
    red_point = sc.get("redPoint")
    unread = red_point if isinstance(red_point, int) and not isinstance(red_point, bool) else None
    return {
        "cid": cid,
        "session_type": session_type,
        "item_id": item_id,
        "last_msg_id": str(lm.get("messageId") or ""),
        "last_msg_ts": str(ts) if ts else "",
        "unread": unread,
        "participant_user_ids": list(dict.fromkeys(p for p in participants if p)),
    }


async def collect_session_cids(
    session: Session,
    duration: float = 5.0,
    *,
    newest_limit: int = 0,
    settle_secs: float | None = None,
) -> list[dict[str, Any]]:
    """Register on a WS connection and collect every session cid seen over `duration` seconds.

    Three sources share one connection:
    - `operation.sessionInfo` in `/s/vulcan` (historical conversation activation)
    - `new_msg` from `extract_meta_event` (newest unread notification)
    - With `newest_limit > 0`, one bounded `/r/Conversation/listNewest`
      (`[0, newest_limit]`) after `/s/vulcan` is ready, to pick up recent
      mobile chats

    With `settle_secs`, the call ends early once listNewest has answered and no
    frame has arrived for that long. Backlogged pushes arrive in one burst after
    the connection is ready, so waiting the full `duration` is unnecessary.

    Returns cid, type, item, last message metadata, and participant hints. The
    caller confirms identity against the current account and the recent message
    page. itemSellerId and squadName do not identify the peer.
    """
    token = await asyncio.to_thread(get_access_token, session)
    acc: dict[str, dict[str, Any]] = {}
    newest_mid: str | None = None

    # Buffer raw push frames and decode them after receiving ends, so a large
    # backlog does not eat the receive window.
    push_frames: list[dict[str, Any]] = []

    async with connect(session) as ws:
        reg_mid = generate_mid()
        reg = {
            "lwp": "/reg",
            "headers": {
                "cache-header": "app-key token ua wv",
                "app-key": IM_APP_KEY,
                "token": token,
                "ua": UA_IM,
                "dt": "j",
                "wv": "im:3,au:3,sy:6",
                "sync": "0,0;0;0;",
                "did": session.device_id,
                "mid": reg_mid,
            },
        }
        await ws.send(json.dumps(reg))
        ack_diff = {
            "lwp": "/r/SyncStatus/ackDiff",
            "headers": {"mid": generate_mid()},
            "body": [
                {
                    "pipeline": "sync",
                    "tooLong2Tag": "PNM,1",
                    "channel": "sync",
                    "topic": "sync",
                    "highPts": 0,
                    "pts": 0,
                    "seq": 0,
                    "timestamp": int(time.time() * 1000),
                }
            ],
        }
        await ws.send(json.dumps(ack_diff))

        hb = asyncio.create_task(heartbeat_loop(ws))
        deadline = time.time() + duration
        newest_done = False
        try:
            while time.time() < deadline:
                wait = max(0.1, deadline - time.time())
                if newest_done and settle_secs is not None:
                    wait = min(wait, settle_secs)
                try:
                    # See _recv_json for why wait_for is unsafe here.
                    async with asyncio.timeout(wait):
                        raw = await ws.recv()
                except TimeoutError:
                    break
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                frame_mid = (msg.get("headers") or {}).get("mid")
                if frame_mid == reg_mid and msg.get("code") != 200:
                    raise GoofishError(f"IM discovery registration failed: code={msg.get('code')}")
                with suppress(Exception):
                    await ws.send(json.dumps(build_ack(msg)))

                if newest_mid and frame_mid == newest_mid:
                    newest_done = True
                    if msg.get("code") == 200 and isinstance(msg.get("body"), list):
                        for raw_conv in msg["body"]:
                            parsed = parse_newest_conversation(raw_conv)
                            if not parsed:
                                continue
                            entry = acc.setdefault(parsed["cid"], {"cid": parsed["cid"]})
                            if not entry.get("session_type"):
                                entry["session_type"] = parsed["session_type"]
                            if parsed["item_id"] and not entry.get("item_id"):
                                entry["item_id"] = parsed["item_id"]
                            if parsed["last_msg_id"] and not entry.get("last_msg_id"):
                                entry["last_msg_id"] = parsed["last_msg_id"]
                            if parsed["last_msg_ts"] and not entry.get("last_msg_ts"):
                                entry["last_msg_ts"] = parsed["last_msg_ts"]
                            if parsed["unread"] is not None and entry.get("unread") is None:
                                entry["unread"] = parsed["unread"]
                            merged_p = list(
                                dict.fromkeys(
                                    (entry.get("participant_user_ids") or [])
                                    + parsed["participant_user_ids"]
                                )
                            )
                            entry["participant_user_ids"] = merged_p
                    else:
                        logger.debug(
                            "listNewest returned no usable list (code={}); using passive push",
                            msg.get("code"),
                        )
                    continue

                if newest_limit > 0 and newest_mid is None and msg.get("lwp") == "/s/vulcan":
                    newest_mid = generate_mid()
                    with suppress(Exception):
                        await ws.send(
                            json.dumps(
                                {
                                    "lwp": "/r/Conversation/listNewest",
                                    "headers": {"mid": newest_mid},
                                    "body": [0, newest_limit],
                                }
                            )
                        )

                body = msg.get("body")
                if isinstance(body, dict) and isinstance(body.get("syncPushPackage"), dict):
                    push_frames.append(msg)
        finally:
            hb.cancel()
            with suppress(asyncio.CancelledError):
                await hb

    for msg in push_frames:
        for decoded in extract_push_messages(msg):
            if not isinstance(decoded, dict):
                continue

            # a) Activation event:
            #    {sessionId, chatType, operation: {sessionInfo: {extensions}}}
            cid = str(decoded.get("sessionId") or "")
            op = decoded.get("operation") or {}
            sess_info = op.get("sessionInfo") if isinstance(op, dict) else None
            if cid and isinstance(sess_info, dict):
                ext = sess_info.get("extensions") or {}
                entry = acc.setdefault(cid, {"cid": cid})
                entry["session_type"] = (
                    normalize_session_type(sess_info.get("sessionType"))
                    or normalize_session_type(decoded.get("chatType"))
                    or entry.get("session_type", 0)
                )
                entry["item_id"] = str(
                    ext.get("itemId") or sess_info.get("itemId") or entry.get("item_id", "")
                )
                for field, key in (("owner_user_id", "ownerUserId"), ("ext_user_id", "extUserId")):
                    value = ext.get(key) or sess_info.get(key)
                    if value:
                        entry[field] = str(value).removesuffix("@goofish")
                entry["participant_user_ids"] = list(
                    dict.fromkeys(
                        (entry.get("participant_user_ids") or [])
                        + [entry[k] for k in ("owner_user_id", "ext_user_id") if entry.get(k)]
                    )
                )
                continue

            # b) new_msg: {"1":"cid@goofish","2":1,"3":msgId,"4":ts}
            meta = extract_meta_event(decoded)
            if meta and meta.get("event") == "new_msg":
                cid2 = meta["cid"]
                entry = acc.setdefault(cid2, {"cid": cid2})
                entry["last_msg_id"] = meta.get("msg_id", "")
                entry["last_msg_ts"] = meta.get("ts", "")

    out: list[dict[str, Any]] = []
    for cid, e in acc.items():
        out.append(
            {
                "cid": cid,
                "session_type": normalize_session_type(e.get("session_type")),
                "item_id": e.get("item_id", "") or "",
                "last_msg_id": e.get("last_msg_id", ""),
                "last_msg_ts": e.get("last_msg_ts", ""),
                "unread": e.get("unread"),
                "participant_user_ids": e.get("participant_user_ids", []),
                "owner_user_id": e.get("owner_user_id", ""),
                "ext_user_id": e.get("ext_user_id", ""),
                "role": "unknown",  # ownerUserId does not establish seller identity.
            }
        )
    return out


async def list_user_messages(
    session: Session,
    cid: str,
    limit_per_page: int = 20,
    limit: int = 0,
    timeout: float = 30.0,
) -> list[dict[str, Any]]:
    """Read history and keep message ids and real timestamps. A limit of 0 pages to the end."""
    from gf.core.message_history import read_history

    return await read_history(session, cid, limit_per_page, limit, timeout)


def _decode_one(raw: str) -> dict[str, Any] | None:
    """Try plain JSON, then base64(JSON), then base64(MessagePack)."""
    if not isinstance(raw, str):
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(base64.b64decode(raw))
    except Exception:
        pass
    try:
        return decode_push(raw)
    except Exception as e:
        logger.debug(f"decode push failed: {e}")
        return None


def extract_push_messages(msg: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse a /s/vulcan push package. A frame carries many pushes; 32 is common.

    Tries plain JSON, base64(JSON), then base64(MessagePack), and keeps each
    payload that decodes.
    """
    try:
        data_list = msg["body"]["syncPushPackage"]["data"]
    except (KeyError, TypeError):
        return []
    if not isinstance(data_list, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data_list:
        if not isinstance(item, dict):
            continue
        decoded = _decode_one(item.get("data", ""))
        if decoded is not None:
            out.append(decoded)
    return out


def extract_push_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Return the first payload of the push package, or None when it is empty.

    Deprecated. Prefer `extract_push_messages`, which keeps every payload in the frame.
    """
    batch = extract_push_messages(msg)
    return batch[0] if batch else None


def extract_incoming_text(decoded: dict[str, Any]) -> dict[str, Any] | None:
    """Extract one message event from a decoded push payload.

    Two formats are in use:
    - Current web client (base64(JSON)): top-level operation.content.contentType
      and sessionId
    - Legacy protocol (MessagePack): message["1"]["10"] carries the reminder*,
      sender*, and cid fields
    """
    # Current format
    op = decoded.get("operation") if isinstance(decoded, dict) else None
    if isinstance(op, dict):
        content = op.get("content") or {}
        content_type = content.get("contentType")
        sess = op.get("sessionInfo") or {}
        sender = op.get("senderInfo") or {}
        reminder = content.get("reminder") or {}
        cid = str(decoded.get("sessionId") or sess.get("sessionId") or "")

        # contentType: 1 text, 2 image, 8 conversation activation, 101 custom
        text = ""
        if content_type == 1:
            text = (content.get("text") or {}).get("text", "") or reminder.get(
                "reminderContent", ""
            )
        elif content_type == 101:
            # custom wrapper: data is base64(payload)
            custom = content.get("custom") or {}
            data_b64 = custom.get("data", "")
            if data_b64:
                try:
                    payload = json.loads(base64.b64decode(data_b64))
                    text = (payload.get("text") or {}).get("text", "")
                except Exception:
                    text = ""
            text = text or reminder.get("reminderContent", "")
        else:
            text = reminder.get("reminderContent", "")

        return {
            "event": "message",
            "cid": cid,
            "content_type": content_type,
            "send_user_id": str(sender.get("senderUserId", "") or reminder.get("senderUserId", "")),
            "send_user_name": reminder.get("reminderTitle", ""),
            "send_message": text,
        }

    # Legacy format (MessagePack, nested payload)
    one = decoded.get("1") if isinstance(decoded, dict) else None
    if isinstance(one, dict):
        node = one.get("10")
        if isinstance(node, dict):
            cid_full = one.get("2", "")
            cid = cid_full.split("@")[0] if isinstance(cid_full, str) else ""
            return {
                "event": "message",
                "cid": cid,
                "send_user_id": node.get("senderUserId", ""),
                "send_user_name": node.get("reminderTitle", ""),
                "send_message": node.get("reminderContent", ""),
            }

    return None


def extract_meta_event(decoded: dict[str, Any]) -> dict[str, Any] | None:
    """Recognize meta events in the flat /s/sync structure: new_msg and read receipts.

    new_msg notice (no body):
        {"1":"cid@goofish","2":1,"3":"msgId","4":"ts"}
    read receipt:
        {"1":[msgIds],"2":2,"3":"cid@goofish","4":1,"5":"ts"}

    Returns None when neither matches. The caller then tries
    extract_incoming_text.
    """
    if not isinstance(decoded, dict):
        return None
    one, two, three = decoded.get("1"), decoded.get("2"), decoded.get("3")

    # read receipt
    if isinstance(one, list) and two == 2 and isinstance(three, str) and three.endswith("@goofish"):
        return {
            "event": "read",
            "cid": three.split("@")[0],
            "msg_ids": [str(x) for x in one],
            "status": decoded.get("4"),
            "ts": str(decoded.get("5", "")),
        }

    # new_msg lightweight notice (cid in "1", msgId in "3")
    if isinstance(one, str) and one.endswith("@goofish") and two == 1 and isinstance(three, str):
        return {
            "event": "new_msg",
            "cid": one.split("@")[0],
            "msg_id": three,
            "ts": str(decoded.get("4", "")),
        }

    return None


MessageHandler = Callable[[dict[str, Any], ClientConnection], Awaitable[None]]


async def run_forever(
    session: Session,
    handler: MessageHandler | None = None,
    *,
    refresh_every: float = 600.0,
) -> None:
    """Keep the IM connection open, acknowledging each inbound frame and passing it on.

    handler(msg, ws) gets the raw json.loads frame, and the business code calls
    extract_push_messages itself. Every `refresh_every` seconds the loop calls
    mtop.taobao.idlemessage.pc.loginuser.get to keep the login alive.

    The server closes the connection roughly every 10 to 30 minutes. The outer
    reconnect loop catches ConnectionClosed, retries with exponential backoff,
    and registers again.
    """
    from gf.core.token import refresh_login

    async def _keepalive() -> None:
        while True:
            await asyncio.sleep(refresh_every)
            try:
                refresh_login(session)
                logger.debug("login refreshed")
            except Exception as e:
                logger.warning(f"login refresh failed: {e}")

    async def _one_session() -> None:
        token = await asyncio.to_thread(get_access_token, session)
        async with connect(session) as ws:
            await register(ws, session, token)
            hb = asyncio.create_task(heartbeat_loop(ws))
            try:
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    with suppress(Exception):
                        await ws.send(json.dumps(build_ack(msg)))
                    if handler is not None:
                        try:
                            await handler(msg, ws)
                        except Exception as e:
                            logger.exception(f"handler error: {e}")
            finally:
                hb.cancel()

    ka = asyncio.create_task(_keepalive())
    backoff = 1.0
    try:
        while True:
            try:
                logger.info("WS connecting")
                await _one_session()
                logger.info("WS exited normally; reconnecting in 3s")
                backoff = 1.0
                await asyncio.sleep(3)
            except websockets.exceptions.ConnectionClosed as e:
                logger.warning(f"WS disconnected: {e}; reconnecting in {backoff:.1f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.exception(f"WS session error: {e}; reconnecting in {backoff:.1f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
    finally:
        ka.cancel()
