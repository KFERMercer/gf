"""Refresh Goofish cookies with Playwright when the token or session layer expires.

`_m_h5_tk` is valid for 10 minutes. The server refreshes it through `Set-Cookie`
while a browser actively visits Goofish pages, and a browser idle for a few
minutes loses it. The CLI reads its cookie snapshot from disk with
`browser_cookie3`, so the snapshot is often stale by the time it is used.

Cookies that `browser_cookie3` copied from the system Chrome also look like a
half-dead session once injected into a Playwright tmp profile, because the
fingerprint differs. The home page then shows the passport login box. Its
`快速进入` button performs password-free remembered login, and clicking it makes
the server issue a complete session cookie again, with no user interaction.

Flow:
1. Open the home page. It may show the `#alibaba-login-box` login iframe.
2. Find and click the `快速进入` button inside the iframe.
3. Wait for the modal to disappear, then open `/bought` to trigger a
   strong-auth page that issues the full session.
4. Read Playwright context.cookies() as the new snapshot.

`GOOFISH_AUTO_REFRESH_TOKEN=0` disables this, for CI or for a custom refresh
strategy.

The backend error code is `FAIL_SYS_TOKEN_EXOIRED`. EXOIRED is not a typo for
EXPIRED, and it matches `_AUTH_KEYWORDS` and `_is_recoverable_auth_error`.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from asyncio import AbstractEventLoop
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from loguru import logger

from gf.core.browser import require_browser
from gf.core.cookie_types import CookieRecord
from gf.core.errors import (
    AuthRequiredError,
    BrowserBackendError,
    BrowserDisplayError,
    BrowserNotFoundError,
)
from gf.core.session import (
    Session,
    _load_cookies_with_digest,
    _read_cookie_digest,
    resolve_cookie_path,
    save_cookies_if_unchanged,
)

HOME_URL = "https://www.goofish.com"

# Strong-auth page. Opening it forces the server to issue the full session
# cookie (cookie2, sgcookie, _tb_token_).
AUTH_PROBE_URL = "https://www.goofish.com/bought"

# A refresh counts as successful only when these fields arrive. `_m_h5_tk`
# signs h5 requests and `unb` is the user id, so every request needs both.
# `cookie2` is the real session token: without it the server still reports
# SESSION_EXPIRED, so it must be issued.
_REQUIRED_FRESH_COOKIES = ("_m_h5_tk", "unb", "cookie2")


async def _try_quick_enter(page: Any) -> bool:
    """Click the passport "快速进入" password-free login on the Goofish home page.

    Returns True when no login box appears, which means the session is logged
    in. Returns False when the box appears but the button is missing or the
    click fails, since the browser may have lost the remembered login too. That
    case needs a QR scan, and the caller decides what to do.
    """
    iframe_el = await page.query_selector("#alibaba-login-box")
    if not iframe_el:
        return True
    frame = await iframe_el.content_frame()
    if not frame:
        logger.debug("[refresh] alibaba-login-box iframe content frame is not ready")
        return False
    try:
        # Set a short timeout. The Playwright default of 30s would stall the refresh.
        await frame.wait_for_load_state("domcontentloaded", timeout=5000)

        # Give the Vue or React components inside the iframe time to mount.
        await page.wait_for_timeout(800)
        await frame.get_by_text("快速进入", exact=True).first.click(timeout=5000)
        logger.info("[refresh] clicked the passport password-free login")
        await page.wait_for_selector("#alibaba-login-box", state="hidden", timeout=10000)
        return True
    except Exception as e:
        logger.warning(
            f"[refresh] passport password-free login is unavailable "
            f"(login memory may have expired): {e}"
        )
        return False


async def _refresh_async(inject: list[dict[str, str]]) -> list[dict[str, str]]:
    # Import lazily, so this module loads without Playwright installed.
    from gf.core.browser import goofish_page

    # Pass cookies explicitly so the Playwright context injects the caller's
    # current session state, not what Session.load() would read from disk,
    # which may differ from memory.
    async with goofish_page(cookies=inject, persist_session=False) as page:
        await page.goto(HOME_URL, wait_until="domcontentloaded")

        # Give the login box and the mtop h5 sign time to render.
        await page.wait_for_timeout(1500)

        # A login box without a working "快速进入" means the browser lost the
        # remembered login, and opening /bought would only redirect to the login
        # page. Return an empty list so the caller reports the original
        # AuthRequiredError instead of a false success with only _m_h5_tk.
        if not await _try_quick_enter(page):
            return []

        # Open the strong-auth page so the server issues the full session
        # cookies. cookie2, sgcookie, and _tb_token_ arrive through Set-Cookie.
        try:
            await page.goto(AUTH_PROBE_URL, wait_until="domcontentloaded", timeout=15000)
            await page.wait_for_timeout(1500)
        except Exception as e:
            logger.debug(f"[refresh] goto {AUTH_PROBE_URL} failed (ignored): {e}")

        # Playwright returns records with domains, which the caller consumes as is.
        return [c for c in await page.context.cookies() if c.get("name") and c.get("value")]


def is_enabled() -> bool:
    """Return whether the Playwright cookie refresh is enabled.

    `GOOFISH_AUTO_REFRESH_TOKEN=0` disables it, for CI or a custom refresh strategy.
    """
    return os.environ.get("GOOFISH_AUTO_REFRESH_TOKEN") != "0"


def _run_refresh_async(inject: list[dict[str, str]]) -> list[dict[str, str]]:
    """Run the refresh with asyncio.run.

    When an event loop already runs on this thread, use a worker thread to
    avoid the nested-loop error.
    """
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if isinstance(running, AbstractEventLoop):
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, _refresh_async(inject)).result()
    return asyncio.run(_refresh_async(inject))


def refresh_cookies_via_browser(session: Session, *, persist: bool = True) -> bool:
    """Refresh the Goofish cookies with Playwright once and merge them into the session.

    See the module docstring for the flow. Returns True on success and False on
    failure, in which case the caller reports the original AuthRequiredError.
    """
    from .session import _records_to_flat

    path = resolve_cookie_path() if persist else None
    expected_digest = session.cookie_digest
    if persist and path is not None and expected_digest is None:
        # A hand-built Session reads the disk digest before refreshing. An empty
        # string stands for the first write in the compare-and-swap.
        expected_digest = _read_cookie_digest(path) or ""

    # Prefer session.cookie_records, which carry domains, then fall back to the flat jar.
    inject = session.cookie_records or [
        {"name": name, "value": value, "domain": ""}
        for name, value in session.http.cookies.items()
        if value
    ]

    try:
        # Fail before the page opens, so a host without a browser never reaches Goofish.
        require_browser()
        fresh_records = _run_refresh_async(inject)
    except (BrowserBackendError, BrowserDisplayError, BrowserNotFoundError) as e:
        # Keep exit code 77, and pass on the actionable hint about a missing browser,
        # a missing display, an unreachable CDP endpoint, or an invalid mode.
        raise AuthRequiredError(
            f"Could not refresh the login state through a browser: {e}"
        ) from e
    # Launch failure, missing Chrome, and timeout all land here.
    except Exception as e:
        logger.warning(f"Playwright cookie refresh failed: {e}")
        return False

    flat = _records_to_flat(fresh_records)
    missing = [k for k in _REQUIRED_FRESH_COOKIES if k not in flat]
    if missing:
        logger.warning(
            f"Cookie refresh still lacks required fields {missing} (the password-free login "
            f"may have failed or the session was not issued); skipping the merge "
            f"({len(flat)} cookies kept)"
        )
        return False

    # Merge records: a fresh record replaces an old one with the same (name,
    # domain, path), and other old records stay. The key matches the dedup key
    # in browser_cookie.py. Build merged outside the persist branch, because the
    # persist=False success path writes it back to memory too.
    fresh_keys = {(r["name"], r["domain"], r.get("path", "/")) for r in fresh_records}
    merged: list[CookieRecord] = [
        r
        for r in session.cookie_records
        if (r["name"], r["domain"], r.get("path", "/")) not in fresh_keys
    ]
    merged.extend(fresh_records)
    session.apply_cookie_records(merged)

    if persist and path is not None:
        try:
            wrote = save_cookies_if_unchanged(path, merged, expected_digest)
            if wrote:
                session.cookie_digest = _read_cookie_digest(path)
                logger.info(f"Cookies refreshed and written back to {path}")
            else:
                # Another process wrote a newer login state during the refresh.
                # Do not overwrite it with the old snapshot; load the winner.
                logger.info(
                    f"{path} was updated during the refresh; keeping the newer on-disk snapshot"
                )
                with contextlib.suppress(Exception):
                    winner_records, winner_digest = _load_cookies_with_digest(path)
                    winner_flat = _records_to_flat(winner_records)
                    if winner_flat.get("unb") == session.unb and winner_flat.get("_m_h5_tk"):
                        session.apply_cookie_records(winner_records, digest=winner_digest)
        except OSError as e:
            logger.debug(f"Writing cookies.json failed (the in-memory state still applies): {e}")

    return True
