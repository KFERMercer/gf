"""Run Goofish pages in a managed Chrome context or an external browser over CDP.

Managed mode launches a local Chrome that gf owns. External mode connects to an
external browser and keeps the same page and the session that survived manual
verification. The notes below describe the managed mode.

`GOOFISH_BROWSER` selects the mode (`managed` by default). The external CDP address comes
from `GOOFISH_BROWSER_EXTERNAL_CDP`.

1. Prefer the system Chrome (`channel="chrome"`). The Chromium bundled with Playwright
   exposes a bare UA and CDP fingerprint, which risk control targets. A system Chrome
   with real cookies behaves like the browser a normal user runs every day. A server
   without a system Chrome can override the default:
   - `GOOFISH_CHROME_PATH=/path/to/chrome` uses that executable and wins over the
     channel.
   - `GOOFISH_CHROME_CHANNEL=chromium` uses the full Chromium bundled with Playwright.
     Headless runs use new headless rather than the bare headless shell. An empty value
     leaves the choice to Playwright. Other channels such as `msedge` or `chrome-beta`
     also work.
2. Give each call its own profile under `~/.cache/gf/profiles/chrome-<tmp>/`. Chrome
   allows one process per `user_data_dir` (`SingletonLock`), so a fixed path makes
   concurrent manual calls fail with ProfileInUse. A temporary profile per call costs a
   few hundred milliseconds on first launch and supports concurrency. Login state does
   not come from the profile: each call injects cookies with `add_cookies` from
   `Session.load()`. Cookie lookup reuses the three-step fallback of `Session.load()`:
   `cookies.json`, then `browser_cookie3` against the local Chrome, then
   `AuthRequiredError`.
3. Default to headful. Goofish flags a headless Chrome fingerprint with a "use a normal
   browser" page even on `channel=chrome`, so the window is required. CI and other hosts
   without a desktop can set `GOOFISH_HEADLESS=1`, at the cost of risk-control
   exposure.

Synchronous callers drive the async context here with `asyncio.run(...)`, the same
pattern as the `--watch-secs` path of list_chats.
"""

from __future__ import annotations

import os
import select
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

from loguru import logger

from gf.core import paths
from gf.core.cookie_types import CookieRecord
from gf.core.errors import BrowserBackendError, BrowserDisplayError, BrowserNotFoundError
from gf.core.session import Session

PROFILES_PARENT = paths.cache_dir() / "profiles"

BROWSER_ENV = "GOOFISH_BROWSER"
BROWSER_ENDPOINT_ENV = "GOOFISH_BROWSER_EXTERNAL_CDP"

# Taobao signing cookies cross .taobao.com; other cookies default to .goofish.com.
# The mapping only covers legacy flat dicts that carry no domain. Records with a domain
# keep it.
_TAOBAO_COOKIE_NAMES = {"_m_h5_tk", "_m_h5_tk_enc", "x5sec", "sgcookie", "cookie2", "_tb_token_"}


_DISPLAY_HELP = (
    "Linux has no display. Install xvfb, start the command with xvfb-run, or set "
    "GOOFISH_HEADLESS=1 (headless mode may trigger platform risk control)."
)


_DEFAULT_CHANNEL = "chrome"

_BROWSER_ALIASES = {
    "managed": "managed",
    "playwright": "managed",
    "local": "managed",
    "chrome": "managed",
}


def browser_mode() -> str:
    """Return `managed` or `external` according to `GOOFISH_BROWSER`."""
    raw = os.environ.get(BROWSER_ENV, "").strip().lower()
    if not raw:
        return "managed"
    if raw in _BROWSER_ALIASES:
        return _BROWSER_ALIASES[raw]
    if raw == "external":
        return "external"
    raise BrowserBackendError(
        f"{BROWSER_ENV} must be managed or external, got {raw!r}",
        hint="managed lets gf start the browser; external connects to the CDP address in "
        f"{BROWSER_ENDPOINT_ENV}.",
    )


_BROWSER_HELP = (
    "Optional: install Google Chrome; or set GOOFISH_CHROME_PATH=<browser executable>; "
    "or set GOOFISH_CHROME_CHANNEL=chromium to use the Chromium bundled with Playwright "
    "(run `playwright install chromium` first; its fingerprint is easier for risk "
    "control to flag); or set GOOFISH_BROWSER=external and "
    "GOOFISH_BROWSER_EXTERNAL_CDP=<host:port> to connect to an external browser."
)


def browser_launch_options() -> dict[str, Any]:
    """Pick channel or executable_path for launch, since the two are mutually exclusive.

    - A non-empty `GOOFISH_CHROME_PATH` returns `{"executable_path": ...}` and ignores
      the channel.
    - Otherwise `GOOFISH_CHROME_CHANNEL` (default `chrome`) is passed through as the
      channel. `chromium` means the Chromium bundled with Playwright, and an empty value
      passes no channel.
    """
    path = os.environ.get("GOOFISH_CHROME_PATH", "").strip()
    if path:
        resolved = Path(path).expanduser()
        if not resolved.is_file():
            raise BrowserNotFoundError(
                f"GOOFISH_CHROME_PATH points to a browser that does not exist: {resolved}",
                hint=_BROWSER_HELP,
            )
        if "GOOFISH_CHROME_CHANNEL" in os.environ:
            logger.warning(
                "Both GOOFISH_CHROME_PATH and GOOFISH_CHROME_CHANNEL are set; "
                "GOOFISH_CHROME_PATH wins"
            )
        return {"executable_path": str(resolved)}
    channel = os.environ.get("GOOFISH_CHROME_CHANNEL", _DEFAULT_CHANNEL).strip()
    return {"channel": channel} if channel else {}


_BUNDLED_MISSING_HELP = (
    "The Chromium bundled with Playwright is not downloaded. Run "
    "`playwright install chromium`, or set GOOFISH_CHROME_PATH=<browser executable>."
)


def _browser_missing_hint(exc: Exception) -> str | None:
    """Return a fix hint when the browser is missing, else None.

    Only the two Playwright "browser is missing" errors count. A generic match on
    "playwright install" would also catch the missing system libraries error on Linux,
    whose hint is `playwright install-deps`, and that error must pass through.
    """
    msg = str(exc)
    # The bundled Chromium is missing, or it does not match the installed Playwright.
    if "Executable doesn't exist" in msg:
        return _BUNDLED_MISSING_HELP
    # The distribution for this channel is not installed.
    if "is not found at" in msg:
        return _BROWSER_HELP
    return None


def _display_executable(headless: bool) -> str | None:
    if (
        headless
        or sys.platform != "linux"
        or os.environ.get("DISPLAY")
        or os.environ.get("WAYLAND_DISPLAY")
    ):
        return None
    executable = shutil.which("Xvfb")
    if not executable:
        raise BrowserDisplayError(_DISPLAY_HELP)
    return executable


_EXTERNAL_HELP = (
    "Start the external browser, or point GOOFISH_BROWSER_EXTERNAL_CDP at its CDP address."
)


def require_browser(headless: bool | None = None) -> None:
    """Raise when no browser can serve a page.

    Call it before opening a page, so a host without a usable browser fails before
    a request reaches Goofish. Managed mode validates the executable and the
    display. External mode requires the CDP endpoint to answer.
    """
    if browser_mode() == "external":
        from .external_browser import probe, resolve_endpoint

        endpoint = resolve_endpoint()
        if not probe(endpoint)["ready"]:
            raise BrowserNotFoundError(
                f"External browser does not answer at {endpoint}", hint=_EXTERNAL_HELP
            )
        return

    if headless is None:
        headless = os.environ.get("GOOFISH_HEADLESS") == "1"
    # Repeat the two checks the launch performs, so a refusal comes with an
    # actionable message before anything opens.
    browser_launch_options()
    _display_executable(headless)


@contextmanager
def browser_display(headless: bool):
    """Xvfb allocates a free display via -displayfd; never mutate process-global env."""
    executable = _display_executable(headless)
    if executable is None:
        yield None
        return
    read_fd: int | None = None
    write_fd: int | None = None
    process = None
    try:
        try:
            read_fd, write_fd = os.pipe()
            process = subprocess.Popen(
                [
                    executable,
                    "-displayfd",
                    str(write_fd),
                    "-screen",
                    "0",
                    "1280x960x24",
                    "-nolisten",
                    "tcp",
                ],
                pass_fds=(write_fd,),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            os.close(write_fd)
            write_fd = None
            ready, _, _ = select.select([read_fd], [], [], 5)
            number = os.read(read_fd, 64).strip() if ready else b""
            if not number.isdigit() or process.poll() is not None:
                raise BrowserDisplayError(_DISPLAY_HELP)
        except OSError as exc:
            raise BrowserDisplayError(_DISPLAY_HELP) from exc
        yield {**os.environ, "DISPLAY": ":" + number.decode("ascii")}
    finally:
        if read_fd is not None:
            os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _legacy_domain(name: str) -> str:
    """Infer the owning domain from the cookie name. Only legacy records use it."""
    return ".taobao.com" if name in _TAOBAO_COOKIE_NAMES else ".goofish.com"


def _cookies_to_playwright(cookies) -> list[dict[str, Any]]:
    """Convert a flat dict or a records list into the list that add_cookies expects.

    Records with a domain inject that one domain. Legacy records with domain='' go
    through `_legacy_domain`, which routes each name to a single domain. The path from
    the record is injected instead of a hardcoded '/'.
    """
    from .session import _coerce_records

    records = _coerce_records(cookies)
    now = int(__import__("time").time())
    expires = now + 7 * 24 * 3600
    out: list[dict[str, Any]] = []
    for r in records:
        if not r.get("value"):
            continue
        domain = r["domain"] or _legacy_domain(r["name"])
        out.append(
            {
                "name": r["name"],
                "value": r["value"],
                "domain": domain,
                "path": r.get("path") or "/",
                "expires": expires,
                "httpOnly": False,
                "secure": True,
                "sameSite": "None",
            }
        )
    return out


def _load_cookies_from_session() -> list[CookieRecord]:
    """Return `session.cookie_records`, which already carry a domain.

    Fall back to flattening the cookie jar into records with domain='' when the session
    was built by hand.
    """
    session = Session.load()
    if session.cookie_records:
        return session.cookie_records
    return [
        {"name": name, "value": value, "domain": ""}
        for name, value in session.http.cookies.items()
        if value
    ]


@asynccontextmanager
async def goofish_page(
    *,
    headless: bool | None = None,
    viewport: tuple[int, int] = (1440, 900),
    cookies: dict | list | None = None,
    persist_session: bool = True,
) -> AsyncIterator[Any]:
    """Yield a `Page`: a managed local Chrome, or an external browser over CDP.

    Managed mode uses the system Chrome on its own profile. External mode connects to an
    external browser and uses its page serially.

    `cookies` is optional. Pass a flat dict or a records list with domains to use it
    directly. Without it, the three-step fallback of `Session.load()` runs. Callers that
    refresh `_m_h5_tk` must pass the cookie records of the in-memory session, not the
    on-disk snapshot, which may be stale.

    Usage::

        async with goofish_page() as page:
            await page.goto("https://www.goofish.com/search?q=foo")
            ...
    """
    if browser_mode() == "external":
        from .external_browser import external_page

        async with external_page(cookies=cookies, persist_session=persist_session) as page:
            yield page
        return

    if headless is None:
        headless = os.environ.get("GOOFISH_HEADLESS") == "1"

    async with local_context(headless=headless, viewport=viewport, cookies=cookies) as context:
        yield context.pages[0] if context.pages else await context.new_page()


@asynccontextmanager
async def local_context(
    *,
    headless: bool,
    viewport: tuple[int, int],
    cookies: dict | list | None,
) -> AsyncIterator[Any]:
    """Launch local Chrome on a temporary profile, inject login state, and delete it on exit."""
    from playwright.async_api import async_playwright

    with browser_display(headless) as display_env:
        profiles_parent = PROFILES_PARENT
        if cookies is None:
            cookies = _load_cookies_from_session()
        pw_cookies = _cookies_to_playwright(cookies)

        profiles_parent.mkdir(parents=True, exist_ok=True)

        # Resolve cookies before creating the profile, so a failure leaves no directory
        # behind. Each call gets its own directory to avoid SingletonLock.
        profile_dir = Path(tempfile.mkdtemp(prefix="chrome-", dir=str(profiles_parent)))
        try:
            launch_options = browser_launch_options()
            async with async_playwright() as pw:
                try:
                    context = await pw.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        **launch_options,
                        headless=headless,
                        **({"env": display_env} if display_env is not None else {}),
                        viewport={"width": viewport[0], "height": viewport[1]},
                        locale="zh-CN",
                        timezone_id="Asia/Shanghai",
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-default-browser-check",
                            "--no-first-run",
                        ],
                    )
                except Exception as exc:
                    hint = _browser_missing_hint(exc)
                    if hint is None:
                        raise
                    first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                    raise BrowserNotFoundError(
                        f"No usable browser found ({first_line}). {hint}",
                        hint=hint,
                    ) from exc
                try:
                    try:
                        await context.add_cookies(pw_cookies)
                    except Exception as e:
                        logger.warning(f"Injecting cookies failed: {e}")
                    # Hide the webdriver flag; a CDP probe checks it beyond cookies.
                    await context.add_init_script(
                        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                    )
                    yield context
                finally:
                    await context.close()
        finally:
            # Remove the temporary profile; ignore errors from a killed process.
            shutil.rmtree(profile_dir, ignore_errors=True)


async def auto_scroll(page: Any, times: int = 2, pause_ms: int = 800) -> None:
    """Scroll to the bottom `times` times to trigger lazy loading, then return to the top."""
    for _ in range(times):
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(pause_ms)
    await page.evaluate("window.scrollTo(0, 0)")
