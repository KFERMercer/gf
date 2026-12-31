"""Search Xianyu items in a browser.

Open https://www.goofish.com/search?q=... and let the page render itself.
auto_scroll triggers lazy loading, then DOM selectors extract the cards in the page
context. Observe the actual search response and its control fields; the DOM covers
pagination and anomaly detection. Search is not signed directly, and page
recommendations are not treated as query hits.

Pagination: the search page is not infinite scroll. On narrow queries, scrolling to
the bottom stops increasing the card count. Paging uses the DOM
`search-pagination-container` (pages 1 to 50 for broad queries). Clicking the right
arrow re-renders the SPA and leaves the URL unchanged; the server ignores a
`?page=N` URL parameter. Cross-page collection clicks the next arrow, accumulates
items by item_id, and stops when the --pages limit is reached, the right arrow is
disabled, or a page adds no new item (defensive). A failure mid-way still returns
partial data with a non-success status.

Fields: item_id, rank, title, price, original_price, condition, brand, location,
badge, url, extra.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Annotated, Any
from urllib.parse import parse_qs, urlsplit

import typer

from gf.core import Strategy, command
from gf.core.browser import auto_scroll, goofish_page
from gf.core.errors import AuthRequiredError, GoofishError, PartialResultError
from gf.core.search_data import normalize_search

# limit is the total cap across pages after deduplication. The site shows 30 cards
# per page, and 50 pages far exceed this value. 200 is the runtime cap (about 4s per
# page, so 200 items is about 7 pages or 40s).
MAX_LIMIT = 200
DEFAULT_LIMIT = 20
MAX_PAGES = 50  # Matches the site's pagination control (pages 1 to 50).

# A page with 0 cards and no empty/blocked marker is a suspected transient login
# wall (the same cookie injection sometimes succeeds and sometimes fails). This is
# the total attempt count, including the first. Back off briefly before retrying.
AUTH_WALL_ATTEMPTS = 2

# Fallback wait after clicking the next arrow; the main wait is the "first card id
# changed" event. This only covers a stuck render.
PAGE_STABLE_MS = 2000


def _should_retry(payload: dict[str, Any]) -> bool:
    """Retry only when zero cards and requiresAuth is set (transient login wall).

    Other zero-card shapes (unknown page structure and so on) do not retry; they
    reach `_raise_for_failed_page` and raise by semantics.
    """
    return not payload.get("items") and bool(payload.get("requiresAuth"))


def _normalize_limit(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return min(MAX_LIMIT, max(1, n))


def _normalize_pages(value: Any) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 1
    return min(MAX_PAGES, max(1, n))


def _item_id_from_url(url: str) -> str:
    m = re.search(r"[?&]id=(\d+)", url or "")
    return m.group(1) if m else ""


def _build_search_url(query: str) -> str:
    from urllib.parse import quote

    return f"https://www.goofish.com/search?q={quote(query)}"


# JS that runs in the page context.
_EXTRACT_JS = r"""
(limit) => (async () => {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const waitFor = async (predicate, timeoutMs = 8000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      if (predicate()) return true;
      await wait(150);
    }
    return false;
  };

  const clean = (v) => (v || '').replace(/\s+/g, ' ').trim();
  const sel = {
    card: 'a[href*="/item?id="]',
    title: '[class*="row1-wrap-title"], [class*="main-title"]',
    attrs: '[class*="row2-wrap-cpv"] span[class*="cpv--"]',
    priceWrap: '[class*="price-wrap"]',
    priceNum: '[class*="number"]',
    priceDec: '[class*="decimal"]',
    priceDesc: '[class*="price-desc"] [style*="line-through"]',
    sellerWrap: '[class*="row4-wrap-seller"]',
    sellerText: '[class*="seller-text"]',
    badge: '[class*="credit-container"] [title], [class*="credit-container"] span',
  };

  await waitFor(() => {
    const bodyText = document.body?.innerText || '';
    return Boolean(
      document.querySelector(sel.card)
      || /请先登录|登录后|验证码|安全验证|异常访问/.test(bodyText)
      || /暂无相关宝贝|未找到相关宝贝|没有找到/.test(bodyText)
    );
  });

  const bodyText = document.body?.innerText || '';
  const requiresAuth = /请先登录|登录后/.test(bodyText);
  const blocked = /验证码|安全验证|异常访问/.test(bodyText);
  const empty = /暂无相关宝贝|未找到相关宝贝|没有找到/.test(bodyText);

  const items = Array.from(document.querySelectorAll(sel.card))
    .slice(0, limit)
    .map((card) => {
      const href = card.href || card.getAttribute('href') || '';
      const title = clean(card.querySelector(sel.title)?.textContent || '');
      const attrs = Array.from(card.querySelectorAll(sel.attrs))
        .map((n) => clean(n.textContent || ''))
        .filter(Boolean);
      const priceWrap = card.querySelector(sel.priceWrap);
      const priceNumber = clean(priceWrap?.querySelector(sel.priceNum)?.textContent || '');
      const priceDecimal = clean(priceWrap?.querySelector(sel.priceDec)?.textContent || '');
      const location = clean(
        card.querySelector(sel.sellerWrap)?.querySelector(sel.sellerText)?.textContent || ''
      );
      const originalPriceNode = card.querySelector(sel.priceDesc);
      const badgeNode = card.querySelector(sel.badge);
      const originalPriceText = clean(originalPriceNode?.textContent);
      const originalPrice = /^([¥￥]\s*)?\d+(\.\d{1,2})?$/.test(originalPriceText)
        ? originalPriceText
        : null;

      return {
        title,
        url: href,
        price: clean('¥' + priceNumber + priceDecimal).replace(/^¥\s*$/, ''),
        original_price: originalPrice,
        condition: null,
        brand: null,
        attributes: attrs,
        extra: attrs.slice(2).join(' | '),
        location: null,
        seller_text: location,
        source: 'dom_unclassified',
        badge: clean(badgeNode?.getAttribute('title') || badgeNode?.textContent || ''),
      };
    })
    .filter((it) => it.title && it.url);

  return { requiresAuth, blocked, empty, items, bodyPreview: bodyText.slice(0, 500) };
})()
"""

# Pager state: whether the right arrow is enabled and the largest page number in
# the pager (pages 1 to 50; "..." is not a numeric box).
_PAGINATION_JS = r"""
() => {
  const boxes = [...document.querySelectorAll('[class*="page-box"]')]
    .map((e) => (e.textContent || '').trim())
    .filter((t) => /^\d+$/.test(t))
    .map(Number);
  const arrows = [...document.querySelectorAll('[class*="pagination-arrow-container"]')];
  const right = arrows.length ? arrows[arrows.length - 1] : null;
  return {
    hasNext: Boolean(right) && !right.hasAttribute('disabled'),
    totalPages: boxes.length ? Math.max(...boxes) : null,
  };
}
"""

# Paging is an SPA re-render; the URL stays the same. After clicking the right
# arrow, wait for the first card id to change, up to 8s. A timeout returns false
# (the last page probably failed to re-render or the content did not change); the
# caller deduplicates and handles it.
_WAIT_PAGE_CHANGE_JS = r"""
(prevFirstId) => new Promise((resolve) => {
  const start = Date.now();
  const tick = () => {
    const first = document.querySelector('a[href*="/item?id="]');
    const id = first ? ((first.href || '').match(/id=(\d+)/) || [])[1] : null;
    if (id && id !== prevFirstId) return resolve(true);
    if (Date.now() - start > 8000) return resolve(false);
    setTimeout(tick, 200);
  };
  tick();
})
"""


class _SearchPage:
    """Bind each response to the real keyword, pageNumber, and request generation.

    Late results from old pages are rejected.
    """

    def __init__(self, page: Any):
        self.page = page
        self.payload: dict | None = None
        self.generation = 0
        self.query = ""
        self.number = 1
        self.requests: dict[Any, int] = {}
        self.tasks: set[asyncio.Task] = set()
        self.ready = asyncio.Event()
        page.on("request", self._request)
        page.on("response", self._schedule)

    def begin(self, query: str, number: int) -> None:
        self.generation += 1
        self.query, self.number = query, number
        self.payload = None
        self.requests.clear()
        self.ready.clear()

    def _request(self, request: Any) -> None:
        if urlsplit(request.url).path != "/h5/mtop.taobao.idlemtopsearch.pc.search/1.0/":
            return
        try:
            fields = parse_qs(request.post_data or "")
            if "data" not in fields:
                fields = parse_qs(urlsplit(request.url).query)
            data = json.loads(fields.get("data", ["{}"])[0])
            if data.get("keyword") == self.query and int(data.get("pageNumber", 0)) == self.number:
                self.requests[request] = self.generation
        except (ValueError, TypeError, AttributeError):
            return

    def _schedule(self, response: Any) -> None:
        generation = self.requests.pop(response.request, None)
        if generation is not None:
            task = asyncio.create_task(self._capture(response, generation))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _capture(self, response: Any, generation: int) -> None:
        try:
            raw = await response.json()
            if not isinstance(raw, dict):
                raise ValueError("invalid_search_response")
            values = raw.get("ret") or []
            ret = " | ".join(values) if isinstance(values, list) else str(values)
            if ret and "SUCCESS" not in ret:
                auth = any(t in ret for t in ("SESSION_EXPIRED", "TOKEN_EXOIRED", "TOKEN_EMPTY"))
                blocked = any(t in ret for t in ("RGV587", "USER_VALIDATE", "ILLEGAL_ACCESS"))
                payload = {
                    "items": [],
                    "requiresAuth": auth,
                    "blocked": blocked,
                    "response_error": "authentication_required"
                    if auth
                    else "blocked"
                    if blocked
                    else "search_response_rejected",
                }
            elif not isinstance(raw.get("data"), dict) or "resultList" not in raw["data"]:
                payload = {"items": [], "schema_unknown": True}
            else:
                payload = normalize_search(raw)
        except Exception:
            payload = {"items": [], "schema_unknown": True}
        if generation == self.generation:
            self.payload = payload
            self.ready.set()

    async def extract(self) -> dict[str, Any]:
        try:
            await asyncio.wait_for(self.ready.wait(), timeout=8)
        except TimeoutError:
            return {
                "items": [],
                "schema_unknown": True,
                "response_error": "search_response_timeout",
            }
        dom = await self.page.evaluate(_EXTRACT_JS, MAX_LIMIT)
        if not isinstance(dom, dict) or self.payload is None:
            return {"items": [], "schema_unknown": True}
        return {
            **dom,
            **self.payload,
            "recommendations_present": bool(self.payload.get("empty") and dom.get("items")),
        }

    def __getattr__(self, name: str):
        return getattr(self.page, name)


async def _extract_page(page: Any) -> dict[str, Any]:
    if isinstance(page, _SearchPage):
        return await page.extract()
    return await page.evaluate(_EXTRACT_JS, MAX_LIMIT)


def _first_card_id(items: list[dict[str, Any]]) -> str:
    """Return the first card id on the current page, used as the paging change baseline."""
    for it in items:
        item_id = _item_id_from_url(it.get("url", ""))
        if item_id:
            return item_id
    return ""


def _raise_for_failed_page(payload: dict[str, Any]) -> None:
    """Raise for first-page failure (0 cards).

    Mid-pagination failures keep partial data and are reported by the caller.
    """
    items = payload.get("items") or []
    if payload.get("schema_unknown"):
        raise GoofishError(
            "No confirmed search response structure was observed; recommendation "
            "cards cannot be treated as search hits"
        )
    if (
        payload.get("response_error")
        and not payload.get("requiresAuth")
        and not payload.get("blocked")
    ):
        raise GoofishError("Search service rejected the request")

    # The requiresAuth regex also matches text in the page footer. Treat auth as
    # failed only when there are no cards and the auth keyword matched.
    if not items and payload.get("requiresAuth"):
        raise AuthRequiredError(
            "The www.goofish.com search results page requires login; cookies may be invalid"
        )
    if not items and payload.get("blocked"):
        raise GoofishError(
            "Search page returned a CAPTCHA or security check (risk control); "
            "retry later or use another account"
        )
    if not items and not payload.get("empty"):
        preview = (payload.get("bodyPreview") or "")[:200]
        raise GoofishError(
            f"No cards were parsed from the search page; the DOM may have changed. "
            f"Page text preview: {preview!r}"
        )


async def _walk_pages(
    page: Any,
    items: list[dict[str, Any]],
    seen: set[str],
    fetched_pages: int,
    pages: int,
    limit: int,
    failures: list[dict] | None = None,
) -> tuple[int, int | None, str]:
    """Drive pagination: click the right arrow, wait for re-render, and collect new items.

    Returns (fetched_pages, total_pages, stopped_reason). A Playwright error during
    pagination (for example, the SPA re-render destroying the execution context)
    keeps collected data and records the failure. The caller receives the partial
    result and stopped_reason explains the stop.

    anchor_id is always the first card of the unfiltered next payload. fresh is the
    deduplicated list; if the next page's first card duplicates the previous page, it
    is filtered out. Using fresh's first card as the anchor drifts from the DOM and
    makes the page-change wait report success early, which stops pagination
    prematurely.
    """

    def failure(kind: str, phase: str, exception_type: str = "") -> None:
        if failures is not None:
            failures.append(
                {
                    "error_type": kind,
                    "phase": phase,
                    "target_page": fetched_pages + 1,
                    "exception_type": exception_type,
                }
            )

    anchor_id = _first_card_id(items) or ""
    total_pages: int | None = None
    stopped_reason = "pages_reached"

    while fetched_pages < pages and len(items) < limit:
        try:
            pag = await page.evaluate(_PAGINATION_JS)
        except Exception as exc:
            failure("browser_error", "pagination", type(exc).__name__)
            return fetched_pages, total_pages, "error"

        # A changed shape (None or non-dict) is a graceful stop, not an AttributeError.
        if not isinstance(pag, dict):
            failure("schema_changed", "pagination")
            return fetched_pages, total_pages, "error"

        if total_pages is None and pag.get("totalPages") is not None:
            total_pages = pag["totalPages"]
        if not pag.get("hasNext"):
            return fetched_pages, total_pages, "last_page"

        try:
            arrow = page.locator('[class*="pagination-arrow-container"]').nth(1)
            if isinstance(page, _SearchPage):
                page.begin(page.query, fetched_pages + 1)
            await arrow.click(timeout=5000)

            # Wait for the first card id to differ from the previous DOM first card.
            # changed=False means the wait timed out (re-render probably failed), so
            # inspect the extracted result before classifying.
            changed = await page.evaluate(_WAIT_PAGE_CHANGE_JS, anchor_id)
            await page.wait_for_timeout(PAGE_STABLE_MS)
            nxt = await _extract_page(page)
        except Exception as exc:
            failure("browser_error", "page_transition", type(exc).__name__)
            return fetched_pages, total_pages, "error"
        if not isinstance(nxt, dict):
            failure("schema_changed", "extract")
            return fetched_pages, total_pages, "error"
        if (
            nxt.get("requiresAuth")
            or nxt.get("blocked")
            or nxt.get("schema_unknown")
            or nxt.get("response_error")
        ):
            failure(
                "authentication_required"
                if nxt.get("requiresAuth")
                else "blocked"
                if nxt.get("blocked")
                else nxt.get("response_error") or "schema_changed",
                "extract",
            )
            return (
                fetched_pages,
                total_pages,
                "blocked"
                if nxt.get("blocked")
                else "auth_required"
                if nxt.get("requiresAuth")
                else "error",
            )

        # The anchor is the first card of the unfiltered payload (the DOM's actual
        # first card on this page). fresh is deduplicated: if this page's first card
        # duplicates the previous page, it is filtered out. Using fresh's first card
        # makes the next wait baseline drift from the DOM.
        nxt_items = nxt.get("items") or []
        anchor_id = _first_card_id(nxt_items) or anchor_id

        # item_id is the stable output key (callers use it to deduplicate or fetch
        # detail). Cards without a numeric id (such as ?id=abc) would be appended on
        # every page because seen only records non-empty ids; skip them.
        nxt_items = [it for it in nxt_items if _item_id_from_url(it.get("url", ""))]
        fresh = [it for it in nxt_items if _item_id_from_url(it.get("url", "")) not in seen]
        if not fresh:
            if not nxt_items and nxt.get("blocked"):
                return fetched_pages, total_pages, "blocked"
            if not changed:
                failure("page_stale", "page_transition")
            return fetched_pages, total_pages, "no_new" if changed else "stale"

        for it in fresh:
            item_id = _item_id_from_url(it.get("url", ""))
            if item_id:
                seen.add(item_id)
            items.append(it)
        fetched_pages += 1

    if len(items) >= limit:
        return fetched_pages, total_pages, "limit"
    return fetched_pages, total_pages, stopped_reason


async def _run(query: str, limit: int, pages: int) -> dict[str, Any]:
    url = _build_search_url(query)

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    fetched_pages = 0
    total_pages: int | None = None
    failures: list[dict] = []
    result_kind = "unknown"
    reported_match_count = None
    recommendations_present = False

    async with goofish_page() as raw_page:
        page = _SearchPage(raw_page)

        # Page 1 (retry a transient login wall by navigating the whole page again).
        payload: dict[str, Any] | None = None
        for attempt in range(1, AUTH_WALL_ATTEMPTS + 1):
            page.begin(query, 1)
            await page.goto(url, wait_until="domcontentloaded")
            await page.wait_for_timeout(2000)
            await auto_scroll(page, times=2)
            raw = await _extract_page(page)
            if not isinstance(raw, dict):
                raise GoofishError("Search page returned an unexpected structure")
            payload = raw
            if not _should_retry(raw):
                break
            if attempt < AUTH_WALL_ATTEMPTS:
                await asyncio.sleep(1.5)

        assert payload is not None
        _raise_for_failed_page(payload)
        result_kind = payload.get("result_kind", "unknown")
        reported_match_count = payload.get("reported_match_count")
        recommendations_present = payload.get("recommendations_present", False)

        # item_id is the stable output key; skip cards without a numeric id. seen
        # only records non-empty ids, so a bad card would repeat across pages.
        for it in payload.get("items") or []:
            item_id = _item_id_from_url(it.get("url", ""))
            if not item_id:
                continue
            if item_id in seen:
                continue
            seen.add(item_id)
            items.append(it)
        fetched_pages = 1

        # Pagination state machine (see _walk_pages): click, wait, collect new items.
        fetched_pages, total_pages, stopped_reason = await _walk_pages(
            page, items, seen, fetched_pages, pages, limit, failures
        )

        # Read the final state once when the loop exits early at the limit or last page.
        if total_pages is None:
            try:
                pag = await page.evaluate(_PAGINATION_JS)
                total_pages = pag.get("totalPages")
            except Exception:
                # A final read failure does not affect partial results.
                total_pages = None

    items = items[:limit]
    result = {
        "items": [
            {"rank": i + 1, "item_id": _item_id_from_url(it.get("url", "")), **it}
            for i, it in enumerate(items)
        ],
        "total": len(items),
        "pages_fetched": fetched_pages,
        "pages_total": total_pages,
        "stopped_reason": stopped_reason,
        "query": query,
        "result_kind": result_kind,
        "reported_match_count": reported_match_count,
        "recommendations_present": recommendations_present,
        "complete": not failures,
        "errors": failures,
    }
    if failures:
        error = failures[0]
        code = (
            77
            if error["error_type"] == "authentication_required"
            else 76
            if error["error_type"] == "blocked"
            else 1
        )
        raise PartialResultError(
            "Search did not finish; partial results are kept", result, error, exit_code=code
        )
    return result


@command(
    namespace="search",
    name="items",
    description=(
        "Search Goofish items in the browser. --limit sets the maximum total items, "
        "and --pages sets the maximum pages. Price and sort filters are not supported."
    ),
    strategy=Strategy.COOKIE,
    columns=["rank", "item_id", "title", "price", "condition", "brand", "location", "badge", "url"],
)
def search(
    query: str,
    limit: Annotated[
        int,
        typer.Option(help="Maximum unique items returned across all pages (1-200, default 20)"),
    ] = DEFAULT_LIMIT,
    pages: Annotated[
        int,
        typer.Option(
            help="Maximum pages to fetch (1-50, default 1). Pagination stops at the "
            "platform's last page or when --limit is reached."
        ),
    ] = 1,
) -> dict[str, Any]:
    """Search Xianyu items in the browser and collect cards across pages.

    `limit` is the maximum number of unique items returned across all pages.
    `pages` is the maximum number of pages to fetch. The CLI clamps `limit` to
    1-200 and `pages` to 1-50. A failure mid-pagination returns partial data
    through `PartialResultError`.
    """
    q = str(query).strip()
    result = asyncio.run(_run(q, _normalize_limit(limit), _normalize_pages(pages)))
    result["query"] = q
    return result
