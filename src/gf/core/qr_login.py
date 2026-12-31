"""QR-code login, the fallback when the browser has no remembered login.

`refresh` clicks the one-tap entry by itself when mtop returns SESSION_EXPIRED. QR login
covers the case where the one-tap memory is gone, such as a new machine, a long break, or
cleared cookies. It needs the user's phone, so it only runs when `auth login --qr` asks
for it. Keeping it out of the automatic path preserves the contract of `refresh`: a
silent refresh that never waits for the user. Both paths exist, and the choice between
them follows whether the browser still recognizes the user.

On the passport page
(`passport.goofish.com/mini_login.htm?...&styleType=vertical`), the vertical layout puts
the QR area and the password area side by side, and `.qrcode-login` is in the DOM on the
first paint, so no tab switch is needed.

Flow:

1. Managed mode opens a clean temporary profile with `goofish_page(cookies={})`. External
   mode reuses the resident page and waits for a new cookie or a platform account
   response, so an old cookie never counts as a fresh login.
2. `goto` the `/login` page to load the passport iframe. The home page does not open a
   login dialog by itself.
3. Poll `page.frames` by URL for the passport frame and wait for `.qrcode-login` to
   render, which means the QR is ready.
4. Poll `context.cookies()`. Once `_m_h5_tk`, `unb`, and `cookie2` are all present, the
   scan and the phone confirmation are done, and the snapshot is returned.
5. On timeout (120s by default, tunable with `GOOFISH_QR_TIMEOUT`), return an empty list
   and let the caller raise `AuthRequiredError`.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from loguru import logger

from gf.core.cookie_types import CookieRecord
from gf.core.errors import BrowserDisplayError, BrowserNotFoundError
from gf.core.session import resolve_cookie_path, write_cookies_json

HOME_URL = "https://www.goofish.com/login"

# Passport issues the full session cookie after the scan and the phone confirmation. All
# three mark a real login: `_m_h5_tk` signs h5 requests, `unb` is the user id, and
# `cookie2` is the session token.
_REQUIRED_LOGIN_COOKIES = ("_m_h5_tk", "unb", "cookie2")

_DEFAULT_QR_TIMEOUT = 120


async def _find_passport_frame(page: Any, timeout_ms: int = 60000) -> Any:
    """Poll `page.frames` by URL until the passport iframe appears.

    `element_handle.content_frame()` is not used: an iframe loads `about:blank` first and
    then navigates to the passport domain, and the handle goes stale across that document
    switch with "Unable to adopt element handle from a different document". Polling
    `page.frames` by URL avoids the problem.

    The 60s budget covers a slow passport mount: the page fires domcontentloaded after
    about 16s, the iframe element appears after about 24s, and its src reaches the
    passport domain after about 39s. A 20s default would give up before the iframe is
    ready.
    """
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        for frame in page.frames:
            if "passport" in (frame.url or ""):
                return frame
        await asyncio.sleep(0.5)
    return None


async def _wait_for_qr(page: Any, timeout_ms: int = 15000) -> bool:
    """Wait until the QR area inside the passport iframe renders, which means it is scannable.

    The QR container is `.qrcode-login`, which holds a `.qrcode-img` image. Passport
    renders the QR as an `<img>`, not a canvas, so `.qrcode-login canvas` never matches.
    """
    frame = await _find_passport_frame(page)
    if not frame:
        logger.warning(
            "[qr] passport iframe not found (the login page structure may have changed again)"
        )
        return False
    try:
        await frame.wait_for_selector(".qrcode-login", timeout=timeout_ms)
        return True
    except Exception as e:
        logger.warning(f"[qr] QR code area did not render: {e}")
        return False


def _has_all_login_cookies(cookies_list: list[dict[str, Any]]) -> bool:
    names = {c.get("name") for c in cookies_list if c.get("value")}
    return all(k in names for k in _REQUIRED_LOGIN_COOKIES)


async def _login_via_qr_async(timeout: int) -> list[CookieRecord]:
    # Imported lazily so this module imports without Playwright installed.
    from gf.core.browser import browser_mode, goofish_page

    # Managed mode opens the QR page with empty cookies. External mode keeps the resident
    # session, where the platform may offer a one-tap entry.
    external = browser_mode() == "external"
    async with goofish_page(cookies={}, persist_session=False) as page:
        initial = {c["name"]: c["value"] for c in await page.context.cookies()} if external else {}
        authenticated = asyncio.Event()
        tasks = set()

        async def observe(response):
            from urllib.parse import urlsplit

            if urlsplit(response.url).path != "/h5/mtop.taobao.idlemessage.pc.loginuser.get/1.0/":
                return
            try:
                raw = await response.json()
                if any(
                    str(value).partition("::")[0] == "SUCCESS" for value in raw.get("ret") or []
                ):
                    authenticated.set()
            except Exception:
                pass

        def schedule(response):
            task = asyncio.create_task(observe(response))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

        if external:
            page.on("response", schedule)
        try:
            await page.goto(HOME_URL, wait_until="domcontentloaded")
            if not external:
                await page.wait_for_timeout(1500)
                if not await _wait_for_qr(page):
                    return []

            logger.info(
                f"[qr] scan the QR code with the Goofish app to log in ({timeout}s timeout)"
            )

            # The timeout covers only the scan stage. The passport iframe takes about 40s
            # to mount, so counting page load in the deadline would eat most of it.
            deadline = time.monotonic() + timeout
            # Scan, phone confirmation, and the session cookie usually take under 5s.
            while time.monotonic() < deadline:
                cookies_list = await page.context.cookies()
                flat = {c["name"]: c["value"] for c in cookies_list}
                confirmed = (
                    not external
                    or authenticated.is_set()
                    or flat.get("cookie2") != initial.get("cookie2")
                )
                if _has_all_login_cookies(cookies_list) and confirmed:
                    logger.info("[qr] login confirmed; session cookies issued")
                    return [
                        {
                            "name": c["name"],
                            "value": c["value"],
                            "domain": c.get("domain", ""),
                            "path": c.get("path", "/"),
                        }
                        for c in cookies_list
                        if c.get("name") and c.get("value")
                    ]
                await asyncio.sleep(1.0)
        finally:
            if external:
                page.remove_listener("response", schedule)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        logger.warning(f"[qr] login did not complete within {timeout}s")
        return []


def _resolve_timeout(timeout: int | None) -> int:
    """Resolve the QR login timeout in seconds.

    Prefer the argument, then `GOOFISH_QR_TIMEOUT`, then the default. A non-integer value
    falls back instead of failing the CLI.
    """
    if timeout is not None:
        return timeout
    raw = os.environ.get("GOOFISH_QR_TIMEOUT")
    if not raw:
        return _DEFAULT_QR_TIMEOUT
    try:
        return int(raw)
    except ValueError:
        logger.warning(
            f"GOOFISH_QR_TIMEOUT={raw!r} is not an integer; "
            f"using the default {_DEFAULT_QR_TIMEOUT}s"
        )
        return _DEFAULT_QR_TIMEOUT


def login_via_qr(*, timeout: int | None = None, persist: bool = True) -> list[CookieRecord]:
    """Block while Playwright waits for the QR scan.

    Returns the `CookieRecord` list with domain and path, and writes it back when
    `persist` is true. An empty list means a timeout or another Playwright failure.
    A missing browser or a missing display is an environment problem the user can fix, so
    it raises instead of being swallowed as "cookie missing".
    """
    timeout = _resolve_timeout(timeout)
    try:
        records = asyncio.run(_login_via_qr_async(timeout))
    except (BrowserDisplayError, BrowserNotFoundError):
        raise
    # A browser that fails to start and similar failures all land here.
    except Exception as e:
        logger.warning(f"QR login failed: {e}")
        return []

    if not records:
        return []

    if persist:
        path = resolve_cookie_path()
        try:
            write_cookies_json(path, records)
            logger.info(f"Cookies written back to {path}")
        except OSError as e:
            logger.warning(f"Writing cookies.json failed (the in-memory state still applies): {e}")

    return records
