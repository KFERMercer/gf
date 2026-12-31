"""Shared mtop call template for headers, params, and signing.

The `t` parameter carries real milliseconds, `int(time.time() * 1000)`.
`int(time.time()) * 1000` would leave the last three digits at zero.

Risk-control keywords raise RiskControlError. Token expiry raises
AuthRequiredError.
"""

from __future__ import annotations

import json
import time
from typing import Any

from loguru import logger

from gf.core.errors import (
    AuthRequiredError,
    GoofishError,
    NotFoundError,
    RiskControlError,
    SignError,
)
from gf.core.session import USER_AGENT, Session
from gf.core.sign import generate_sign

APP_KEY = "34839810"
MTOP_HOST = "https://h5api.m.goofish.com"

_RISK_KEYWORDS = (
    "RGV587_ERROR",
    "FAIL_SYS_USER_VALIDATE",
    "哎哟喂",
    "/punish",
)
_AUTH_KEYWORDS = (
    "FAIL_SYS_SESSION_EXPIRED",
    "FAIL_SYS_TOKEN_EXOIRED",
    "FAIL_SYS_TOKEN_EMPTY",
    "令牌过期",
    "FAIL_SYS_ILLEGAL_ACCESS",
)


def default_headers() -> dict[str, str]:
    """Return browser-like headers for the mtop H5 gateway."""
    return {
        "accept": "application/json",
        "accept-language": "en,zh-CN;q=0.9,zh;q=0.8,zh-TW;q=0.7,ja;q=0.6",
        "cache-control": "no-cache",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "pragma": "no-cache",
        "priority": "u=1, i",
        "referer": "https://www.goofish.com/",
        "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
        "user-agent": USER_AGENT,
    }


def call(
    session: Session,
    api: str,
    data: dict[str, Any] | list[Any] | str,
    *,
    version: str = "1.0",
    spm_cnt: str = "a21ybx.home.0.0",
    extra_params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    _auto_refresh: bool = True,
) -> dict[str, Any]:
    """Call an mtop API. Return the raw JSON, or raise a GoofishError subclass.

    With `_auto_refresh=True`, a token-layer (`FAIL_SYS_TOKEN_EXOIRED`) or
    session-layer (`FAIL_SYS_SESSION_EXPIRED`) expiry triggers a Playwright visit
    to the Goofish home page, a click on the passport "快速进入" password-free
    login, and then one retry with the refreshed cookies. The recursive call
    sets the flag to False so the retry cannot loop.
    """
    url = f"{MTOP_HOST}/h5/{api}/{version}/"
    t_ms = str(int(time.time() * 1000))
    data_val = data if isinstance(data, str) else json.dumps(data, separators=(",", ":"))

    token = session.h5_token
    if not token:
        raise AuthRequiredError("_m_h5_tk is missing; log in again and export cookies")
    sign = generate_sign(t_ms, token, data_val)

    params = {
        "jsv": "2.7.2",
        "appKey": APP_KEY,
        "t": t_ms,
        "sign": sign,
        "v": version,
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": api,
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": spm_cnt,
    }
    if extra_params:
        params.update(extra_params)

    resp = session.http.post(
        url,
        params=params,
        headers=headers or default_headers(),
        data={"data": data_val},
        timeout=30,
    )
    try:
        raw = resp.json()
    except ValueError:
        raw = None

    # A non-200 gateway reply that still carries ret (risk control, token
    # expiry) is classified by business code, so exit codes and auto-refresh
    # still apply.
    has_ret = isinstance(raw, dict) and isinstance(raw.get("ret"), list) and bool(raw["ret"])
    if resp.status_code != 200 and not has_ret:
        raise GoofishError(f"[{api}] gateway returned HTTP {resp.status_code}")
    if not isinstance(raw, dict):
        raise GoofishError(f"[{api}] response is not a valid JSON object")
    try:
        _classify_error(raw, api)
        if resp.status_code != 200:
            raise GoofishError(f"[{api}] gateway returned HTTP {resp.status_code}", raw=raw)
    except AuthRequiredError as e:
        # Both the token layer (expired _m_h5_tk) and the session layer (invalid
        # cookie2/sgcookie) recover through a Playwright visit to the Goofish
        # home page and a click on the passport "快速进入" password-free login.
        # refresh_cookies_via_browser handles both. ILLEGAL_ACCESS is risk
        # control, which a cookie refresh cannot fix.
        if not (_auto_refresh and _is_recoverable_auth_error(e)):
            raise
        from gf.core.refresh import is_enabled, refresh_cookies_via_browser

        if not is_enabled():
            raise
        logger.info(f"[{api}] login state expired; refreshing cookies via password-free login")
        if not refresh_cookies_via_browser(session):
            raise
        # Retry once after a successful refresh, with recursive refresh disabled
        return call(
            session,
            api,
            data,
            version=version,
            spm_cnt=spm_cnt,
            extra_params=extra_params,
            headers=headers,
            _auto_refresh=False,
        )
    return raw


def _is_recoverable_auth_error(e: AuthRequiredError) -> bool:
    """Auth failure codes that a Playwright refresh can recover.

    - TOKEN_EXOIRED, TOKEN_EMPTY, and "令牌过期" fail at the h5_tk layer, which
      opening the home page refreshes.
    - SESSION_EXPIRED fails at the session layer. The "快速进入" password-free
      login recovers it.
    - ILLEGAL_ACCESS is risk control. A refresh cannot fix it, so it is not
      listed here.
    """
    msg = str(e)
    return any(
        kw in msg
        for kw in (
            "FAIL_SYS_TOKEN_EXOIRED",
            "FAIL_SYS_TOKEN_EMPTY",
            "FAIL_SYS_SESSION_EXPIRED",
            "令牌过期",
        )
    )


def _classify_error(raw: dict[str, Any], api: str) -> None:
    """Raise the error that matches the ret field. Only explicit SUCCESS passes."""
    if not isinstance(raw, dict):
        raise GoofishError(f"[{api}] invalid response format (not a JSON object)")
    ret = raw.get("ret")
    if not isinstance(ret, list) or not ret or not all(isinstance(v, str) and v for v in ret):
        raise GoofishError(
            f"[{api}] response has no explicit business status (ret={ret!r})", raw=raw
        )
    if all(v.partition("::")[0] == "SUCCESS" for v in ret):
        return
    ret_str = " | ".join(ret)

    for kw in _RISK_KEYWORDS:
        if kw in ret_str:
            raise RiskControlError(
                f"[{api}] risk control triggered: {ret_str}",
                raw=raw,
            )
    for kw in _AUTH_KEYWORDS:
        if kw in ret_str:
            raise AuthRequiredError(f"[{api}] login state expired: {ret_str}", raw=raw)
    if "ILLEGAL_REQUEST" in ret_str or "sign" in ret_str.lower():
        raise SignError(f"[{api}] signature error: {ret_str}", raw=raw)
    if "NOT_FOUND" in ret_str or "不存在" in ret_str:
        raise NotFoundError(f"[{api}] not found: {ret_str}", raw=raw)
    raise GoofishError(f"[{api}] call failed: {ret_str}", raw=raw)
