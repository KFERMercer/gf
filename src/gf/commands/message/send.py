"""Send one message to a conversation (text or image).

This is a write operation guarded by rate limit and circuit breaker. Pass --item-id
to create a one-to-one chat when the cid is unknown.

Before sending, wait for `/s/vulcan` (see `wait_ready`) and validate the handshake
and send acknowledgement.

`ok` means the server accepted the send request (send ack `code=200`). It does not
mean the message is stored or delivered to the peer; only `message history` or the
peer can confirm that. Any non-200 ack is an error, never a false success.
"""

import asyncio
from typing import Annotated, Any, Literal

import typer

from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError
from gf.core.token import get_access_token
from gf.core.write_operation import write_operation
from gf.core.ws import (
    cid_from_create_ack,
    connect,
    create_chat,
    heartbeat_loop,
    recv_ack,
    register,
    send_image,
    send_text,
    wait_ready,
)


@command(
    namespace="message",
    name="send",
    description=(
        "Send a text or image message to a conversation; text needs --text, image "
        "needs --image-url and dimensions"
    ),
    strategy=Strategy.COOKIE,
    columns=["cid", "toid", "kind", "ok", "mid", "message_id"],
    write=True,
)
def send(
    cid: Annotated[
        str,
        typer.Argument(
            help="Conversation cid; pass 0 when it is unknown, then --item-id creates the "
            "chat and its cid is used. A cid of 0 without --item-id is rejected before "
            "sending."
        ),
    ],
    toid: str,
    text: str = "",
    *,
    kind: Literal["text", "image"] = "text",
    image_url: str = "",
    image_width: int = 0,
    image_height: int = 0,
    item_id: Annotated[
        str,
        typer.Option(
            help="Item ID for a one-to-one chat with --toid; creates the conversation and "
            "overrides cid"
        ),
    ] = "",
) -> dict[str, Any]:
    """Send one text or image message to a conversation over IM.

    Creates the chat first when `item_id` is passed. `ok` means the send ack code
    was 200, not that the peer received the message.
    """
    session = Session.load()
    with write_operation(session, "message.write"):
        return asyncio.run(
            _send(
                session,
                cid=cid,
                toid=toid,
                text=text,
                kind=kind,
                image_url=image_url,
                image_width=image_width,
                image_height=image_height,
                item_id=item_id,
            )
        )


async def _send(
    session: Session,
    *,
    cid: str,
    toid: str,
    text: str,
    kind: str,
    image_url: str,
    image_width: int,
    image_height: int,
    item_id: str,
) -> dict[str, Any]:
    token = await asyncio.to_thread(get_access_token, session)
    async with connect(session) as ws:
        handshake_mids = await register(ws, session, token)
        hb = asyncio.create_task(heartbeat_loop(ws))
        try:
            # `/r/` requests must wait for `/s/vulcan`; otherwise the server returns
            # code 400. wait_ready also checks the handshake reply.
            if not await wait_ready(ws, mids=handshake_mids):
                raise GoofishError(
                    "IM connection is not ready (timed out waiting for /s/vulcan); "
                    "nothing sent"
                )

            if item_id:
                create_mid = await create_chat(ws, myid=session.unb, toid=toid, item_id=item_id)
                create_ack = await recv_ack(ws, create_mid)
                create_code = (create_ack or {}).get("code")
                if create_code != 200:
                    detail = (
                        "no response (timeout)"
                        if create_ack is None
                        else f"code={create_code}"
                    )
                    raise GoofishError(f"Failed to create the conversation: {detail}; nothing sent")
                created_cid = cid_from_create_ack(create_ack)
                if not created_cid:
                    raise GoofishError(
                        "Failed to create the conversation: the response has no cid; "
                        "nothing sent"
                    )
                cid = created_cid
            elif cid in ("", "0"):
                raise GoofishError(
                    "Unknown conversation cid; pass --item-id to create a direct chat first"
                )

            if kind == "text":
                if not text:
                    raise ValueError("kind=text requires --text")
                mid = await send_text(ws, myid=session.unb, cid=cid, toid=toid, text=text)
            elif kind == "image":
                if not (image_url and image_width and image_height):
                    raise ValueError(
                        "kind=image requires --image-url, --image-width, and --image-height"
                    )
                mid = await send_image(
                    ws,
                    myid=session.unb,
                    cid=cid,
                    toid=toid,
                    url=image_url,
                    width=image_width,
                    height=image_height,
                )
            else:
                raise ValueError(f"Unsupported kind: {kind}")
            ack = await recv_ack(ws, mid)
        finally:
            hb.cancel()

    ack_code = (ack or {}).get("code")
    if ack_code != 200:
        detail = "no response (timeout)" if ack is None else f"ack_code={ack_code}"
        raise GoofishError(f"The server did not accept the message: {detail}")

    body = (ack or {}).get("body") or {}
    return {
        "cid": cid,
        "toid": toid,
        "kind": kind,
        "ok": True,
        "mid": mid,
        "message_id": str(body.get("messageId", "")),
    }
