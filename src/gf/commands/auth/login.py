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
        "导入登录态（默认从本机浏览器 auto-detect；支持 Chrome/Edge/Brave/Safari/Firefox 等）"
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
    qr_timeout: int | None = None,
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
                "--qr 不能与 <source> / --raw / --browser 同时使用（QR 走独立的 Playwright 浏览器）"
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
                "--raw 需要配合 cookie 字符串使用，如：gf auth login 'unb=...; _m_h5_tk=...' --raw"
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
            "cookie 缺失关键字段 unb / _m_h5_tk。请先在浏览器里登录 https://www.goofish.com 再试。"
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
            f"浏览器登录态导入失败：{e}\n"
            f"兜底方案：\n"
            f"  1. 确认已在任一浏览器里登录 https://www.goofish.com 后重试\n"
            f"  2. 指定具体浏览器：`gf auth login --browser edge`（支持：{supported}）\n"
            f"  3. 手动导出 JSON：`gf auth login ~/Downloads/cookies.json`\n"
            f"  4. 粘 cookie 字符串：`gf auth login 'unb=...; _m_h5_tk=...' --raw`"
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
    raise AuthRequiredError("cookie JSON 格式不识别（需 list 或 dict）")
