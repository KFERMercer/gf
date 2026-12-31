"""Watch incoming messages until interrupted and print each decoded message as JSONL.

No auto-reply; the consumer reads the JSONL and decides, then calls message send.
Exit with Ctrl-C.
"""

import asyncio
import json
import sys
from typing import Any

from loguru import logger

from gf.core import Session, Strategy, command
from gf.core.ws import (
    extract_incoming_text,
    extract_meta_event,
    extract_push_messages,
    run_forever,
)


@command(
    namespace="message",
    name="watch",
    description=(
        "Keep a long-lived IM connection and write downstream events to stdout as "
        "JSONL (Ctrl-C to exit)"
    ),
    strategy=Strategy.COOKIE,
    columns=[],
)
def watch() -> dict[str, Any]:
    """Watch incoming IM messages and write each decoded event as JSONL to stdout.

    Skips `/s/para` typing notices, prefers meta events, and runs until Ctrl-C.
    """
    session = Session.load()
    logger.info(f"[watch] unb={session.unb} tracknick={session.tracknick}")

    async def _handler(msg: dict[str, Any], _ws) -> None:

        # /s/para is the peer's typing-state notice; skip it to avoid noise.
        if msg.get("lwp") == "/s/para":
            return

        for decoded in extract_push_messages(msg):
            # Prefer meta events (read and new_msg notices).
            meta = extract_meta_event(decoded)
            if meta is not None:
                sys.stdout.write(json.dumps(meta, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            # Otherwise try the nested message body.
            item = extract_incoming_text(decoded)
            if item is None:
                continue

            # A real message has a non-empty send_message or contentType=1.
            if item.get("send_message") or item.get("content_type") == 1:
                sys.stdout.write(json.dumps(item, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    try:
        asyncio.run(run_forever(session, handler=_handler))
    except KeyboardInterrupt:
        logger.info("[watch] interrupted by user")
    return {"ok": True}
