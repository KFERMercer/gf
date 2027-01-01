"""Import Xianyu login state into the system config directory.

Default mode (no arguments) detects cookies from every installed browser, so no
options are needed. Supported browsers: Chrome, Edge, Brave, Chromium, Opera,
OperaGX, Vivaldi, Arc, Firefox, LibreWolf, and Safari (provided by browser_cookie3).

Source modes:

- `auth login` auto-detect (default)
- `auth login --browser edge` pick one browser
- `auth login <path>` import a JSON file
- `auth login <cookie_str> --raw` paste a "k=v; k=v" string
- `auth login --qr` scan a QR code

If every browser fails, the error lists the manual fallback options.
GOOFISH_NO_CHROME_BOOTSTRAP=1 only affects automatic Session.load bootstrap in
other commands, not this command.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from gf.core import Strategy, command
from gf.core.cookie_types import CookieRecord
from gf.core.errors import AuthRequiredError
from gf.core.session import (
    DEFAULT_COOKIE_PATH,
    _coerce_records,
    _records_to_flat,
    write_cookies_json,
)


@command(
    namespace="auth",
    name="login",
    description=(
        "Import login state (auto-detects a local browser by default; supports Chrome, "
        "Edge, Brave, Safari, Firefox, and others)"
    ),
    strategy=Strategy.PUBLIC,
    columns=["source", "path", "unb", "tracknick", "cookies_count"],
    arguments=["source"],
)
def login(
    source: str | None = None,
    *,
    raw: bool = False,
    browser: str = "auto",
    qr: bool = False,
    qr_timeout: Annotated[
        int | None,
        typer.Option(help="QR code timeout in seconds; overrides GOOFISH_QR_TIMEOUT"),
    ] = None,
) -> dict[str, object]:
    """Import login state from a browser, a JSON file, a raw string, or a QR code.

    Writes the imported cookies to `cookies.json` in the config directory and
    rejects imports that lack `unb` or `_m_h5_tk`.
    """
    target = DEFAULT_COOKIE_PATH

    if qr:
        # QR mode opens its own Playwright browser, so other source options are
        # rejected.
        if source is not None or raw or browser != "auto":
            raise ValueError(
                "--qr cannot be combined with <source>, --raw, or --browser; "
                "QR login uses a separate Playwright browser"
            )

        # Keep qr_timeout=None so core.qr_login uses its env and default fallback.
        # An int default here would always override the environment.
        from gf.core.qr_login import login_via_qr

        records = login_via_qr(timeout=qr_timeout, persist=False)
        source_label = "qr"
    elif source is None:
        if raw:
            # --raw requires a cookie string. Fail instead of auto-detecting the
            # browser and silently swallowing --raw.
            raise ValueError(
                "--raw requires a cookie string, for example: "
                "gf auth login 'unb=...; _m_h5_tk=...' --raw"
            )
        records, source_label = _pull_from_browser(browser)
    elif raw:
        records = _coerce_records(_parse_raw(source))
        source_label = "raw"
    else:
        p = Path(source).expanduser()
        records = _parse_json(p.read_text())
        source_label = f"file:{p}"

    flat = _records_to_flat(records)
    if "unb" not in flat or "_m_h5_tk" not in flat:
        raise AuthRequiredError(
            "Cookies are missing the required unb / _m_h5_tk fields. "
            "Log in to https://www.goofish.com in a browser and retry."
        )

    write_cookies_json(target, records)

    return {
        "source": source_label,
        "path": str(target),
        "unb": flat.get("unb", ""),
        "tracknick": flat.get("tracknick", ""),
        "cookies_count": len(flat),
    }


def _pull_from_browser(browser: str) -> tuple[list[CookieRecord], str]:
    from gf.core.browser_cookie import (
        BrowserCookieError,
        available_browsers,
        extract_goofish_cookies,
    )

    try:
        used, cookies = extract_goofish_cookies(browser=browser)
        return cookies, f"browser:{used}"
    except BrowserCookieError as e:
        supported = ", ".join(available_browsers())
        raise AuthRequiredError(
            f"Failed to import login state from the browser: {e}\n"
            f"Fallback:\n"
            f"  1. Log in to https://www.goofish.com in any browser and retry\n"
            f"  2. Pick a browser: `gf auth login --browser edge` (supported: {supported})\n"
            f"  3. Export JSON by hand: `gf auth login ~/Downloads/cookies.json`\n"
            f"  4. Paste a cookie string: `gf auth login 'unb=...; _m_h5_tk=...' --raw`"
        ) from e


def _parse_raw(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def _parse_json(text: str) -> list[CookieRecord]:
    """Parse an import file. A list keeps path and domain fields; a dict is coerced."""
    data = json.loads(text)
    if isinstance(data, list):
        return [
            {
                "name": c["name"],
                "value": c["value"],
                "domain": c.get("domain", ""),
                "path": c.get("path", ""),
            }
            for c in data
            if "name" in c and "value" in c
        ]
    if isinstance(data, dict):
        return _coerce_records(data)
    raise AuthRequiredError("Unrecognized cookie JSON format; expected a list or dict")
