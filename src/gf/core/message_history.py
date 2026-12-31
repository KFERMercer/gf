"""Read message pages over a connection that is already ready.

Keeps identity, message ids, and activity times in the parsed output.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from typing import Any

from websockets.exceptions import ConnectionClosed, InvalidHandshake

from gf.core.errors import GoofishError
from gf.core.session import Session
from gf.core.sign import generate_mid
from gf.core.token import get_access_token
from gf.core.ws import (
    _recv_json,
    build_ack,
    connect,
    heartbeat_loop,
    recv_ack,
    register,
    wait_ready,
)

# In-flight page requests per connection. The server rejects more than a few
# concurrent requests with code 400; three is the safe ceiling.
_RECENT_CONCURRENCY = 3
_PAGE_TIMEOUT = 10.0
_REJECT_BACKOFF = 1.0
_SHANGHAI_TZ = timezone(timedelta(hours=8))

# System notices (contentType 14) may embed <a> link tags in the text.
_TAG_RE = re.compile(r"<[^>]*>")


def format_timestamp_iso(ts_ms: int | None) -> str | None:
    """Convert a millisecond timestamp to a readable ISO-8601 string in UTC+8."""
    if ts_ms is None:
        return None
    try:
        return datetime.fromtimestamp(ts_ms / 1000, tz=_SHANGHAI_TZ).isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return None


def summarize_message(payload: Any) -> tuple[str, str, list[str]]:
    """Extract the message kind, a readable summary, and image URLs.

    The kind is one of text, image, trade_card, tip, or other. Both history and
    list-chats use this.
    """
    if not isinstance(payload, dict):
        return "other", str(payload or ""), []
    text_obj = payload.get("text")
    if isinstance(text_obj, dict) and text_obj.get("text"):
        return "text", str(text_obj["text"]), []
    ctype = payload.get("contentType")
    if ctype == 2 or isinstance(payload.get("image"), dict):
        img = payload.get("image") or {}
        pics = img.get("pics") if isinstance(img, dict) else None
        urls = [str(p["url"]) for p in (pics or []) if isinstance(p, dict) and p.get("url")]
        label = "[图片]" if len(urls) <= 1 else f"[图片×{len(urls)}]"
        return "image", label, urls
    dx_card = payload.get("dxCard")
    if isinstance(dx_card, dict):
        item = dx_card.get("item") if isinstance(dx_card.get("item"), dict) else {}
        main = item.get("main") if isinstance(item.get("main"), dict) else {}
        ex = main.get("exContent") if isinstance(main.get("exContent"), dict) else {}
        title = str(ex.get("title") or "").strip()
        if title:
            return "trade_card", title, []
    tip = payload.get("tip")
    tip_text = _TAG_RE.sub("", str(tip.get("tip") or "")).strip() if isinstance(tip, dict) else ""
    if tip_text:
        return "tip", tip_text, []
    summary = str(payload.get("summary") or "").strip()
    if summary:
        return "other", summary, []
    return "other", "[非文本消息]", []


def normalize_id(value: Any) -> str:
    """Both LWP and HTTP use the bare id without the @goofish suffix."""
    return str(value or "").removesuffix("@goofish").strip()


def timestamp(value: Any) -> int | None:
    """Return `value` as a positive integer timestamp, else None.

    Booleans, non-numeric values, and numbers at or below zero do not count.
    """
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if result > 0 else None


def parse_message(model: dict[str, Any], cid: str) -> dict[str, Any]:
    """Parse one `userMessageModels` entry into a flat message record.

    `cid` is the fallback when the message carries no id. A custom body that fails to
    decode still yields a record, with `parse_error` set. `image_urls` appears only
    when the message carries images.
    """
    if not isinstance(model, dict) or not isinstance(model.get("message"), dict):
        raise GoofishError("Message record is missing the message object")
    message = model.get("message") or {}
    extension = message.get("extension") or {}
    content = message.get("content") or {}
    if not isinstance(extension, dict) or not isinstance(content, dict):
        raise GoofishError("Message extension or body has an invalid format")
    payload = content
    parse_error = ""
    custom = content.get("custom") or {}
    if not isinstance(custom, dict):
        raise GoofishError("Message custom body has an invalid format")
    if custom.get("data"):
        try:
            payload = json.loads(base64.b64decode(custom["data"]))
        except (ValueError, TypeError, UnicodeDecodeError):
            payload = {
                "contentType": content.get("contentType"),
                "summary": custom.get("summary", ""),
            }
            parse_error = "Message body cannot be decoded"
    sender = message.get("sender") or {}
    receivers = message.get("receivers") or []
    if not isinstance(sender, dict) or not isinstance(receivers, list):
        raise GoofishError("Message participants have an invalid format")
    created_at = timestamp(message.get("createAt"))
    msg_kind, summary, image_urls = summarize_message(payload)
    result: dict[str, Any] = {
        "cid": normalize_id(message.get("cid")) or cid,
        "message_id": str(message.get("messageId") or ""),
        "created_at": created_at,
        "created_at_iso": format_timestamp_iso(created_at),
        "session_type": timestamp(extension.get("sessionType")),
        "send_user_id": normalize_id(extension.get("senderUserId") or sender.get("uid")),
        "send_user_name": extension.get("reminderTitle", ""),
        "receiver_user_ids": [
            normalize_id(r.get("uid") if isinstance(r, dict) else r) for r in receivers
        ],
        "msg_kind": msg_kind,
        "summary": summary,
        "message": payload,
    }
    if image_urls:
        result["image_urls"] = image_urls
    if parse_error:
        result["parse_error"] = parse_error
    return result


@asynccontextmanager
async def history_connection(session: Session) -> AsyncIterator[Any]:
    """Yield a registered IM connection with a running heartbeat.

    The access token is read in a worker thread, and the heartbeat stops on exit.
    """
    token = await asyncio.to_thread(get_access_token, session)
    async with connect(session) as ws:
        mids = await register(ws, session, token)
        heartbeat = asyncio.create_task(heartbeat_loop(ws))
        try:
            if not await wait_ready(ws, mids=mids):
                raise GoofishError("IM message read connection is not ready")
            yield ws
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat


async def _send_page_request(ws: Any, mid: str, cid: str, cursor: Any, page_size: int) -> None:
    await ws.send(
        json.dumps(
            {
                "lwp": "/r/MessageManager/listUserMessages",
                "headers": {"mid": mid},
                "body": [f"{cid}@goofish", False, cursor, page_size, False],
            }
        )
    )


def _page_body(ack: dict[str, Any] | None) -> dict[str, Any]:
    if ack is None:
        raise GoofishError("Timed out reading the message page")
    if ack.get("code") != 200:
        raise GoofishError(f"Message page read was rejected: code={ack.get('code')}")
    body = ack.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("userMessageModels"), list):
        raise GoofishError("Message page response is missing userMessageModels")
    return body


async def read_page(ws: Any, cid: str, cursor: Any, page_size: int) -> dict[str, Any]:
    """Request one page of a conversation and return the validated body."""
    mid = generate_mid()
    await _send_page_request(ws, mid, cid, cursor, page_size)
    return _page_body(await recv_ack(ws, mid, timeout=_PAGE_TIMEOUT))


async def _dispatch_acks(ws: Any, waiting: dict[str, asyncio.Future[dict[str, Any]]]) -> None:
    """Dispatch each inbound frame to the request that waits on its mid.

    This is the connection's only receiver, so it runs until the connection drops. A
    frame without a waiter is acked right away.
    """
    while True:
        frame = await _recv_json(ws, timeout=3.0)
        if frame is None:
            continue
        future = waiting.pop(str((frame.get("headers") or {}).get("mid")), None)
        if future is None:
            with suppress(Exception):
                await ws.send(json.dumps(build_ack(frame)))
        elif not future.done():
            future.set_result(frame)


async def read_history(
    session: Session, cid: str, page_size: int = 20, limit: int = 0, timeout: float = 30.0
) -> list[dict[str, Any]]:
    """Read a conversation's messages in pages and return them in ascending time order.

    Paging stops at `limit` or when the server reports no more pages, and a cursor that
    does not advance is an error. Messages are keyed by server id, so one without an id
    is kept once per occurrence.
    """
    cid = normalize_id(cid)
    if not cid or "@" in cid:
        raise GoofishError("cid must be a valid conversation ID")
    if not 1 <= page_size <= 100 or limit < 0 or timeout <= 0 or not math.isfinite(timeout):
        raise GoofishError(
            "limit-per-page must be 1 to 100, limit must not be negative, "
            "and timeout must be greater than 0"
        )
    messages: dict[str | tuple[str, int], dict[str, Any]] = {}
    cursor: Any = 9007199254740991
    cursors: set[str] = set()
    try:
        async with asyncio.timeout(timeout), history_connection(session) as ws:
            while True:
                if str(cursor) in cursors:
                    raise GoofishError("Message pagination cursor did not advance")
                cursors.add(str(cursor))
                count = min(page_size, limit - len(messages)) if limit else page_size
                body = await read_page(ws, cid, cursor, count)
                for model in body["userMessageModels"]:
                    item = parse_message(model, cid)

                    # Keep every occurrence when the server id is missing. Equal
                    # text and time do not make one message.
                    key = item["message_id"] or ("missing_id", len(messages))
                    messages[key] = item
                if (limit and len(messages) >= limit) or body.get("hasMore") not in (1, "1", True):
                    break
                cursor = body.get("nextCursor")
                if cursor is None or not body["userMessageModels"]:
                    raise GoofishError(
                        "Message pagination claims another page but has no usable "
                        "cursor or messages"
                    )
    except TimeoutError as exc:
        raise GoofishError(
            "Timed out reading conversation history; raise --timeout or use --limit"
        ) from exc
    except (ConnectionClosed, OSError, InvalidHandshake) as exc:
        raise GoofishError(
            f"IM message connection failed or dropped: {type(exc).__name__}"
        ) from None
    ordered = sorted(messages.values(), key=lambda m: m["created_at"] or 0)
    return ordered[-limit:] if limit else ordered


async def recent_messages(
    session: Session, cids: list[str], timeout: float = 30.0
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """Fetch the newest page of each conversation over one connection.

    Concurrency is bounded. Summaries read before a failure survive, and the
    conversations that did not finish are reported.
    """
    histories: dict[str, list[dict[str, Any]]] = {}
    errors: dict[str, str] = {}
    pending = list(dict.fromkeys(normalize_id(cid) for cid in cids))
    if not pending:
        return histories, errors
    try:
        async with asyncio.timeout(timeout), history_connection(session) as ws:
            waiting: dict[str, asyncio.Future[dict[str, Any]]] = {}
            slots = asyncio.Semaphore(_RECENT_CONCURRENCY)
            rejected: list[str] = []

            async def read(cid: str) -> None:
                async with slots:
                    mid = generate_mid()
                    future = waiting[mid] = asyncio.get_running_loop().create_future()
                    try:
                        await _send_page_request(ws, mid, cid, 9007199254740991, 20)
                        try:
                            ack = await asyncio.wait_for(future, _PAGE_TIMEOUT)
                        except TimeoutError:
                            ack = None
                        if ack is not None and ack.get("code") == 400:
                            rejected.append(cid)
                        body = _page_body(ack)
                        histories[cid] = [parse_message(m, cid) for m in body["userMessageModels"]]
                    except GoofishError as exc:
                        errors[cid] = str(exc)
                    finally:
                        waiting.pop(mid, None)

            # The receiver ends only when the connection drops. If it or any
            # request raises, fail at once instead of letting the rest wait out
            # their timeouts.
            receiver = asyncio.create_task(_dispatch_acks(ws, waiting))

            async def read_all() -> None:
                await asyncio.gather(*readers)
                if not rejected:
                    return

                # Suspected rate limiting: back off, retry one at a time once,
                # and stop on the next rejection, keeping the other failures.
                retry = rejected.copy()
                rejected.clear()
                await asyncio.sleep(_REJECT_BACKOFF)
                for cid in retry:
                    await read(cid)
                    if rejected:
                        return
                    if cid in histories:
                        errors.pop(cid, None)

            readers = [asyncio.create_task(read(cid)) for cid in pending]
            finished = asyncio.create_task(read_all())
            try:
                await asyncio.wait({receiver, finished}, return_when=asyncio.FIRST_COMPLETED)
                await (finished if finished.done() else receiver)
            finally:
                for task in (receiver, finished, *readers):
                    task.cancel()
                await asyncio.gather(receiver, finished, *readers, return_exceptions=True)
    except (TimeoutError, ConnectionClosed, OSError, InvalidHandshake, GoofishError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, GoofishError)
            else "Timed out reading conversation summaries or the connection dropped"
        )
        errors.update(
            {cid: reason for cid in pending if cid not in histories and cid not in errors}
        )
    return histories, errors
