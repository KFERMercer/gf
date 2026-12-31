"""Read the Goofish login state from a local browser.

`browser_cookie3` covers the mainstream browsers, so no manual Keychain or DPAPI
decryption is needed. Reading the cookie database from disk also works while the
browser is closed, which fits a CLI.

Two extraction paths run in order:

1. in-process: import `browser_cookie3` and call the loader directly. This is the
   fastest path and covers most cases.
2. subprocess: fork a child process. macOS can scope Keychain access differently for
   the main process and a child, so this path recovers cases the first path misses.
"""

from __future__ import annotations

import functools
import json
import subprocess
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Any

from loguru import logger

from .cookie_types import CookieRecord

# Domains that carry Goofish and Taobao login state. `browser_cookie3` matches
# domain_name as a substring, so `goofish.com` also covers `.goofish.com` and
# `www.goofish.com`. Key cookies such as `unb` and `_m_h5_tk` also sit on other Taobao
# subdomains, so both domains are queried and merged.
GOOFISH_DOMAINS = ("goofish.com", "taobao.com")

# Host allowlist applied before cookies are stored. Both extraction paths use this
# constant so they select the same field set.
ALLOWED_HOSTS = (
    "goofish.com",
    "taobao.com",
    "tmall.com",
    "alibaba.com",
    "alicdn.com",
    "aliyun.com",
    "mmstat.com",
)

# A login state counts as valid only when these keys are present.
REQUIRED_KEYS = ("unb", "_m_h5_tk")


class BrowserCookieError(Exception):
    """A specific failure while reading browser cookies.

    Do not raise it to the end user. `Session.load` and `auth login` catch it and turn
    it into `AuthRequiredError`.
    """


# browser_cookie3 reflection: list the usable browsers


@functools.lru_cache(maxsize=1)
def available_browsers() -> tuple[str, ...]:
    """List loaders that `browser_cookie3` exposes and that accept `domain_name`.

    Reflection keeps this list in sync when `browser_cookie3` adds or removes browsers.
    `load` is filtered out because it already iterates every browser, which overlaps the
    auto mode.
    """
    import inspect

    import browser_cookie3 as bc3

    return tuple(
        sorted(
            name
            for name in dir(bc3)
            if not name.startswith("_")
            and name != "load"
            and callable(getattr(bc3, name))
            and hasattr(getattr(bc3, name), "__code__")
            and "domain_name" in inspect.signature(getattr(bc3, name)).parameters
        )
    )


def _get_loader(browser: str):
    import browser_cookie3 as bc3

    loader = getattr(bc3, browser, None)
    if loader is None or not callable(loader):
        raise BrowserCookieError(
            f"Unknown browser: {browser!r}. Supported: {', '.join(available_browsers())}"
        )
    return loader


# Per-browser extraction: in-process, then subprocess


def _extract_in_process(browser: str) -> list[dict[str, str]] | None:
    """Import `browser_cookie3` and call the loader in this process.

    A `BrowserCookieError` for an unknown browser name re-raises, so the caller can tell
    "unknown browser" apart from "no login state in this browser". Otherwise
    `--browser foobar` would report a misleading "no valid login state".
    """
    loader = _get_loader(browser)

    try:
        jars = [loader(domain_name=domain) for domain in GOOFISH_DOMAINS]
    # A missing browser, a locked cookie database, and a failed decryption land here.
    except Exception as e:
        logger.trace(f"{browser} in-process extraction failed: {e}")
        return None

    return _jars_to_dict(jars)


def _extract_via_subprocess(browser: str) -> list[dict[str, str]] | None:
    """Run `browser_cookie3` in a forked child process.

    macOS can scope Keychain access differently for the main process and a child, so
    this path recovers cases the in-process path misses. `allowed_hosts` goes to the
    child through argv and reuses the same constant as `_jars_to_dict`, so both paths
    select the same fields.
    """
    script = """
import json, sys
try:
    import browser_cookie3 as bc3
except ImportError:
    print(json.dumps({"error": "browser-cookie3-not-installed"})); sys.exit(0)

browser, domains_csv, hosts_csv = sys.argv[1], sys.argv[2], sys.argv[3]
domains = domains_csv.split(",")
hosts = hosts_csv.split(",")
loader = getattr(bc3, browser, None)
if not loader or not callable(loader):
    print(json.dumps({"error": f"unknown-browser:{browser}"})); sys.exit(0)

out = []
for d in domains:
    try:
        for c in loader(domain_name=d):
            host = (c.domain or "").lstrip(".")
            if any(h in host for h in hosts):
                out.append(
                    {
                        "name": c.name,
                        "value": c.value,
                        "domain": c.domain or "",
                        "path": c.path or "/",
                    }
                )
    except Exception as e:
        print(json.dumps({"error": f"extract-fail:{e}"})); sys.exit(0)
print(json.dumps({"cookies": {r["name"]: r["value"] for r in out}, "_v2": out}))
"""
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                browser,
                ",".join(GOOFISH_DOMAINS),
                ",".join(ALLOWED_HOSTS),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        logger.trace(f"{browser} subprocess call failed: {e}")
        return None

    if result.returncode != 0:
        logger.trace(f"{browser} subprocess exited non-zero: {result.stderr.strip()}")
        return None

    try:
        data = json.loads(result.stdout.strip() or "{}")
    except json.JSONDecodeError as e:
        logger.trace(f"{browser} subprocess output is not JSON: {e}")
        return None

    if "error" in data:
        logger.trace(f"{browser} subprocess extraction failed: {data['error']}")
        return None

    v2 = data.get("_v2")
    if v2:
        return v2
    return data.get("cookies") or None


def _jars_to_dict(jars: list[Any]) -> list[CookieRecord]:
    """Merge cookies from several CookieJars, keeping only Alibaba domains.

    Returns `list[CookieRecord]` deduplicated by (name, domain, path).
    """
    seen: set[tuple[str, str, str]] = set()
    out: list[CookieRecord] = []
    for jar in jars:
        for cookie in jar:
            host = (cookie.domain or "").lstrip(".")
            if not any(h in host for h in ALLOWED_HOSTS):
                continue
            key = (cookie.name, cookie.domain or "", cookie.path or "/")
            if key not in seen:
                seen.add(key)
                out.append(
                    {
                        "name": cookie.name,
                        "value": cookie.value,
                        "domain": cookie.domain or "",
                        "path": cookie.path or "/",
                    }
                )
    return out


def _try_browser(browser: str) -> dict[str, str] | None:
    """Try in-process, then subprocess, and return the first path that yields REQUIRED_KEYS.

    This wraps `BrowserCookieError` from `_extract_in_process`. Auto mode only uses
    reflected names, so it cannot happen there, and an explicit browser is validated by
    `extract_goofish_cookies` first. The handler is a fallback: if it runs, treat the
    browser as having no login state.
    """
    try:
        cookies = _extract_in_process(browser)
    except BrowserCookieError:
        cookies = None
    if cookies and _is_valid(cookies):
        return cookies
    cookies = _extract_via_subprocess(browser)
    if cookies and _is_valid(cookies):
        return cookies
    return None


def _is_valid(cookies: list[dict[str, str]] | dict[str, str]) -> bool:
    flat = {r["name"]: r["value"] for r in cookies} if isinstance(cookies, list) else cookies
    return all(k in flat and flat[k] for k in REQUIRED_KEYS)


# Public entry point


def extract_goofish_cookies(
    browser: str = "auto",
    *,
    max_workers: int = 4,
) -> tuple[str, list[CookieRecord]]:
    """Extract the Goofish login state.

    Returns (browser_name, cookies).

    browser:
      - 'auto': probe every installed browser concurrently and use the first valid
        result.
      - a browser name such as chrome, edge, brave, safari, or firefox.

    Raises BrowserCookieError when REQUIRED_KEYS are missing; the caller turns that into
    AuthRequiredError. An unknown browser name raises BrowserCookieError directly
    instead of reporting a misleading "no login state".
    """
    if browser != "auto":
        # Check the name first, so a bad browser name does not read as a missing login.
        _get_loader(browser)
        cookies = _try_browser(browser)
        if cookies:
            return browser, cookies
        raise BrowserCookieError(
            f"No valid Goofish login state in {browser} (unb / _m_h5_tk missing). "
            f"Log in to https://www.goofish.com in {browser} first."
        )

    browsers = available_browsers()
    if not browsers:
        raise BrowserCookieError(
            "browser_cookie3 found no browsers. Check the install: `pip install browser-cookie3`."
        )

    # Probe every browser concurrently and return on the first success. A `with
    # ThreadPoolExecutor(...)` block is not used: leaving it calls shutdown(wait=True),
    # which blocks the return until every browser finishes even after cancellation. The
    # pool is managed by hand with cancel_futures=True so the return is immediate.
    pool = ThreadPoolExecutor(max_workers=min(max_workers, len(browsers)))
    try:
        future_to_browser = {pool.submit(_try_browser, b): b for b in browsers}
        pending = set(future_to_browser)
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                cookies = fut.result()
                if cookies:
                    pool.shutdown(wait=False, cancel_futures=True)
                    return future_to_browser[fut], cookies
    finally:
        # Shut down the pool on every path so a caller never hangs.
        pool.shutdown(wait=False, cancel_futures=True)

    tried = ", ".join(browsers)
    raise BrowserCookieError(
        f"No browser had a Goofish login state (tried: {tried}). "
        f"Log in to https://www.goofish.com in any browser and retry."
    )
