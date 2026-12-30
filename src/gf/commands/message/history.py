"""Fetch the history of one conversation.

Uses the WebSocket LWP `/r/MessageManager/listUserMessages` because there is no
HTTP equivalent. The command connects, registers, pages until hasMore=0, and
disconnects.
"""

import asyncio
from typing import Any

from gf.core import Session, Strategy, command
from gf.core.ws import list_user_messages


@command(
    namespace="message",
    name="history",
    description="拉取指定 cid 会话的历史消息（翻页到底）",
    strategy=Strategy.COOKIE,
    columns=["created_at", "message_id", "send_user_id", "send_user_name", "message"],
)
def history(
    cid: str, limit_per_page: int = 20, limit: int = 0, timeout: float = 30.0
) -> list[dict[str, Any]]:
    session = Session.load()
    return asyncio.run(
        list_user_messages(
            session,
            cid,
            limit_per_page=limit_per_page,
            limit=limit,
            timeout=timeout,
        )
    )
