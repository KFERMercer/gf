"""Read the detail response the page itself issues and verify the request and item identity."""

from __future__ import annotations

import asyncio
import json
import math
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import Error as PlaywrightError

from .errors import AuthRequiredError, GoofishError, RiskControlError
from .item_data import normalize_item
from .mtop import _classify_error

DETAIL_PATH = "/h5/mtop.taobao.idle.pc.detail/1.0/"
_TOKEN_REFRESH_CODES = {"FAIL_SYS_TOKEN_EMPTY", "FAIL_SYS_TOKEN_EXOIRED", "FAIL_SYS_TOKEN_EXPIRED"}


def _matches_request(request, item_id: str) -> bool:
    url = urlsplit(request.url)
    if url.hostname not in {"h5api.m.goofish.com", "h5api.m.taobao.com"} or url.path != DETAIL_PATH:
        return False
    try:
        fields = parse_qs(request.post_data or "")
        if "data" not in fields:
            fields = parse_qs(url.query)
        return str(json.loads(fields["data"][0]).get("itemId")) == item_id
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _decode_response(text: str, item_id: str) -> dict:
    if not text.lstrip().startswith("{"):
        match = re.fullmatch(r"\s*[\w.$]+\s*\((.*)\)\s*;?\s*", text, re.S)
        if not match:
            raise GoofishError("Detail response is not recognizable JSON or JSONP")
        text = match[1]
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise GoofishError("Detail response cannot be parsed") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("ret"), list) or not raw["ret"]:
        raise GoofishError("Detail response has no explicit business status")
    if not all(isinstance(value, str) for value in raw["ret"]):
        raise GoofishError("Detail response has an invalid business status format")
    try:
        _classify_error(raw, "mtop.taobao.idle.pc.detail")
    except RiskControlError as exc:
        raise RiskControlError(
            "Goofish item details require manual verification; complete it in the "
            "browser and retry. The command does not bypass verification or resend the request.",
            raw=raw,
        ) from exc
    if any(value.partition("::")[0] != "SUCCESS" for value in raw["ret"]):
        raise GoofishError("Detail response is not an explicit success")
    data = raw.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("itemDO"), dict):
        raise GoofishError("Detail response is missing item data")
    if data.get("sellerDO") is not None and not isinstance(data["sellerDO"], dict):
        raise GoofishError("Detail response has an invalid seller data format")
    for field in ("itemLabelExtList", "imageInfos"):
        if data["itemDO"].get(field) is not None and not isinstance(data["itemDO"][field], list):
            raise GoofishError(f"Detail response has an invalid {field} format")
    normalize_item(raw, item_id)
    return raw


class ItemResponse:
    """Consume only matching requests observed by this instance.

    Ignore recommendation calls, verification endpoints, and late stale responses.
    """

    def __init__(self, page, item_id: str):
        """Observe the page and queue the detail response for `item_id`.

        The listeners stay installed until `close`.
        """
        self.page = page
        self.item_id = item_id
        self.results: asyncio.Queue[dict | GoofishError] = asyncio.Queue()
        self.last_error: GoofishError | None = None
        self.requests: set[Any] = set()
        self.tasks: set[asyncio.Task] = set()
        self.request_handler = self._request
        self.response_handler = self._schedule
        self.failure_handler = self._failed
        self.close_handler = lambda: self.results.put_nowait(
            GoofishError("Item detail page was closed")
        )
        page.on("request", self.request_handler)
        page.on("response", self.response_handler)
        page.on("requestfailed", self.failure_handler)
        page.on("close", self.close_handler)

    def _request(self, request) -> None:
        if _matches_request(request, self.item_id):
            self.requests.add(request)

    def _failed(self, request) -> None:
        self.requests.discard(request)

    def _schedule(self, response) -> None:
        if response.request not in self.requests:
            return
        self.requests.discard(response.request)
        task = asyncio.create_task(self._capture(response))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _capture(self, response) -> None:
        if response.status != 200:
            self.results.put_nowait(GoofishError(f"Detail service returned HTTP {response.status}"))
            return
        # Navigation can cancel the response body read. Wait only for a later natural
        # response; never send a replacement request.
        try:
            text = await response.text()
        except PlaywrightError:
            self.last_error = GoofishError(
                "Detail response read was interrupted; no later success response arrived"
            )
            return
        try:
            result: dict | GoofishError = _decode_response(text, self.item_id)
        except GoofishError as exc:
            ret = (exc.raw or {}).get("ret", [])
            if ret and all(value.partition("::")[0] in _TOKEN_REFRESH_CODES for value in ret):
                # The SDK refreshes the token and retries on its own; this intermediate
                # state does not mean the user session has expired.
                self.last_error = AuthRequiredError(
                    "Page token refresh did not complete", raw=exc.raw
                )
                return
            result = exc
        self.results.put_nowait(result)

    async def wait(self, timeout: float = 20, *, allow_verification: bool = False) -> dict:
        """Wait for the target item's detail response and return the raw body.

        Raise the last capture error once the deadline passes. With
        `allow_verification`, risk-control errors are skipped so the user can finish
        verifying in the page; the error surfaces at the deadline instead.
        """
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            try:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                result = await asyncio.wait_for(self.results.get(), remaining)
            except TimeoutError as exc:
                if self.last_error is not None:
                    raise self.last_error from exc
                raise GoofishError(
                    "Timed out waiting for a successful detail response for the target item. "
                    "Check the network and whether the page needs login or manual verification."
                ) from exc
            if isinstance(result, GoofishError):
                if allow_verification and isinstance(result, RiskControlError):
                    self.last_error = result
                    continue
                raise result
            return result

    async def close(self) -> None:
        """Remove the page listeners and cancel pending capture tasks."""
        self.page.remove_listener("request", self.request_handler)
        self.page.remove_listener("response", self.response_handler)
        self.page.remove_listener("requestfailed", self.failure_handler)
        self.page.remove_listener("close", self.close_handler)
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.requests.clear()


async def read_item_page(page, item_id: str, *, timeout: float = 20) -> dict:
    """Navigate and capture under one shared deadline.

    Replacing the page context does not interrupt response observation.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise GoofishError("Detail read timeout must be a finite positive number")
    observer = ItemResponse(page, item_id)
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        await page.goto(
            f"https://www.goofish.com/item?id={item_id}",
            wait_until="commit",
            timeout=timeout * 1000,
        )
        return await observer.wait(deadline - asyncio.get_running_loop().time())
    except PlaywrightError as exc:
        raise GoofishError(
            "Item detail page failed to load or timed out; check the network and browser state"
        ) from exc
    finally:
        await observer.close()


async def fetch_item_page(item_id: str) -> dict:
    """Open the item detail page in a fresh browser page and read it.

    `goofish_page` supplies the login state, and the page closes after one read.
    """
    from .browser import goofish_page

    async with goofish_page() as page:
        return await read_item_page(page, item_id)
