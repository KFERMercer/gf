"""Drive the user's external browser one task at a time over CDP.

The external browser runs outside gf. Attaching keeps the same page and the session
that survived manual verification.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from filelock import FileLock, Timeout
from loguru import logger
from playwright.async_api import async_playwright

from . import paths
from .browser_cookie import ALLOWED_HOSTS
from .crypto import decrypt_cookies, encrypt_cookies
from .errors import AuthRequiredError, BrowserBackendError, GoofishError
from .local_state import atomic_write_bytes
from .session import (
    _coerce_records,
    _records_to_flat,
    read_cookie_snapshot,
    resolve_cookie_path,
    save_cookies_if_unchanged,
)

ROOT = paths.config_dir()
STATE_PATH = ROOT / "external-session.enc"
LOCK_PATH = paths.state_dir() / "external-browser.lock"

DEFAULT_ENDPOINT = "127.0.0.1:9222"


def resolve_endpoint(raw: str | None = None) -> str:
    """Return the normalized CDP endpoint from the argument or `GOOFISH_BROWSER`."""
    value = (raw or "").strip()
    if not value:
        mode = os.environ.get("GOOFISH_BROWSER", "").strip()
        if mode.lower().startswith("external:"):
            value = mode.split(":", 1)[1].strip()
    if not value:
        value = DEFAULT_ENDPOINT
    endpoint = value if "://" in value else "http://" + value
    parsed = urlsplit(endpoint)
    try:
        port = parsed.port
    except ValueError as exc:
        raise BrowserBackendError(
            f"Invalid CDP address: {value!r}; expected host:port"
        ) from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or port is None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise BrowserBackendError(
            f"Invalid CDP address: {value!r}; expected host:port",
            hint="For example, GOOFISH_BROWSER=external:127.0.0.1:9222.",
        )
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    return f"{parsed.scheme}://{host}:{port}"


def _allowed(cookie: dict) -> bool:
    host = cookie.get("domain", "").lstrip(".")
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def _missing_cookies(saved: list[dict], current: list[dict]) -> list[dict]:
    # Chrome's own persisted cookies win; an old snapshot must not roll back a new token.
    keys = {(c["name"], c["domain"], c["path"]) for c in current}
    return [c for c in saved if _allowed(c) and (c["name"], c["domain"], c["path"]) not in keys]


def _read_state() -> dict | None:
    if not STATE_PATH.exists():
        return None
    try:
        state = decrypt_cookies(STATE_PATH.read_bytes())
        if not isinstance(state, dict) or not isinstance(state.get("cookies"), list):
            raise ValueError("invalid session state")
        for cookie in state["cookies"]:
            if not isinstance(cookie, dict) or not all(
                isinstance(cookie.get(k), str) for k in ("name", "value", "domain", "path")
            ):
                raise ValueError("invalid cookie record")
        return state
    except (OSError, ValueError, TypeError) as exc:
        raise GoofishError(
            "External session snapshot cannot be read; the original file is kept. "
            "Check it before continuing"
        ) from exc


def _generation(endpoint: str | None = None) -> str:
    endpoint = resolve_endpoint(endpoint)
    try:
        value = _version(endpoint)["webSocketDebuggerUrl"]
        return hashlib.sha256(value.encode()).hexdigest()
    except (OSError, ValueError, KeyError) as exc:
        raise GoofishError(
            f"External browser is not reachable; check the CDP address {endpoint}. "
            "gf does not start a local browser"
        ) from exc


def _version(endpoint: str | None = None) -> dict:
    endpoint = resolve_endpoint(endpoint)
    opener = build_opener(ProxyHandler({}))
    with opener.open(endpoint + "/json/version", timeout=3) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError("invalid CDP version response")
    return data


def probe(endpoint: str | None = None) -> dict:
    """Return the endpoint and whether its CDP version endpoint answers."""
    url = resolve_endpoint(endpoint)
    try:
        version = _version(url)
    except (OSError, ValueError):
        return {"endpoint": url, "ready": False, "browser": None}
    browser = version.get("Browser")
    return {
        "endpoint": url,
        "ready": True,
        "browser": browser if isinstance(browser, str) else None,
    }


@asynccontextmanager
async def external_page(*, endpoint: str | None = None, cookies=None, persist_session: bool = True):
    """Yield the external browser page for one task, then save the session back.

    The lock allows one task at a time to use the browser. The saved session only comes
    back when it still matches the browser generation that wrote it, which keeps an old
    snapshot from rolling back a new token.
    """
    from .browser import _cookies_to_playwright

    requested_endpoint = endpoint
    endpoint = resolve_endpoint(requested_endpoint)
    source = resolve_cookie_path()
    if cookies is None:
        records, original_digest = read_cookie_snapshot(source)
    else:
        # External records have no on-disk origin; they must not overwrite the CLI file.
        records, original_digest = _coerce_records(cookies), None
    expected_user = _records_to_flat(records).get("unb")
    ROOT.mkdir(parents=True, exist_ok=True)
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(LOCK_PATH, timeout=0, mode=0o600)
    try:
        lock.acquire()
    except Timeout as exc:
        raise GoofishError(
            "The external browser is handling another task or waiting for manual "
            "verification; finish it and retry"
        ) from exc
    try:
        generation = _generation() if requested_endpoint is None else _generation(endpoint)
        state = _read_state()
        async with async_playwright() as playwright:
            try:
                browser = await playwright.chromium.connect_over_cdp(endpoint)
            except Exception as exc:
                raise GoofishError(
                    "Cannot connect to the external browser; no fallback to a local browser"
                ) from exc
            context = browser.contexts[0]
            current_cookies = await context.cookies()
            current = _records_to_flat(current_cookies)
            if expected_user and current.get("unb") not in (None, expected_user):
                raise AuthRequiredError(
                    "The external browser account differs from the CLI login state; "
                    "log in again in the external browser"
                )
            if state and state.get("generation") != generation:
                saved = _records_to_flat(state["cookies"])
                if expected_user and saved.get("unb") == expected_user:
                    await context.add_cookies(_missing_cookies(state["cookies"], current_cookies))
            elif state is None and records and not current.get("unb"):
                await context.add_cookies(_cookies_to_playwright(records))
            page = context.pages[0] if context.pages else await context.new_page()
            await page.bring_to_front()
            failed = False
            try:
                yield page
            except BaseException:
                failed = True
                raise
            finally:
                try:
                    native = [c for c in await context.cookies() if _allowed(c)]
                    flat = _records_to_flat(native)
                    if (
                        persist_session
                        and original_digest
                        and expected_user == flat.get("unb")
                        and all(flat.get(k) for k in ("unb", "_m_h5_tk", "cookie2"))
                    ):
                        save_cookies_if_unchanged(source, _coerce_records(native), original_digest)
                    atomic_write_bytes(
                        STATE_PATH, encrypt_cookies({"generation": generation, "cookies": native})
                    )
                except Exception as exc:
                    if failed:
                        logger.warning(
                            "Failed to save the external session; the original login state "
                            "was kept. Check the external browser"
                        )
                    else:
                        raise GoofishError(
                            "Failed to save the external session; keep the external browser page "
                            "open and check the state directory"
                        ) from exc

            # Disconnect only this Playwright connection. The browser, pages, and
            # sessionStorage keep running.
    finally:
        lock.release()
