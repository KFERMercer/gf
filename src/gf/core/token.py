"""Fetch and refresh the IM accessToken from mtop.taobao.idlemessage.pc.login.token.

The token authenticates the WebSocket connection during the /reg handshake. It differs
from the HTTP _m_h5_tk token and serves only the IM long connection.

The token is cached in im_token.json under the state directory. Its TTL comes from
GOOFISH_TOKEN_TTL and defaults to 30 minutes. Risk control treats this API as sensitive;
frequent calls trigger RGV587.
"""

import json
import os
import time
from typing import Any

from filelock import FileLock, Timeout

from gf.core import paths
from gf.core.errors import AuthRequiredError, GoofishError
from gf.core.local_state import atomic_write
from gf.core.mtop import call
from gf.core.session import Session

IM_APP_KEY = "444e9908a51d1cb236a27862abc769c9"
TOKEN_CACHE = paths.state_dir() / "im_token.json"
DEFAULT_TTL = 30 * 60  # 30 minutes, well below the real token expiry of about 2 hours.


# The lock holder may spend 30 seconds on the token request, a browser login refresh,
# and a retry. Waiters should reuse its result instead of timing out early and each
# calling the risk-sensitive token API again.
_LOCK_WAIT_SECONDS = 120


def _ttl() -> int:
    try:
        return max(60, int(os.environ.get("GOOFISH_TOKEN_TTL", DEFAULT_TTL)))
    except ValueError:
        return DEFAULT_TTL


def _load_cache(unb: str, device_id: str = "") -> str | None:
    if not TOKEN_CACHE.exists():
        return None
    try:
        raw = json.loads(TOKEN_CACHE.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(raw, dict) or raw.get("unb") != unb:
        return None
    if device_id and raw.get("device_id") != device_id:
        return None
    if time.time() - float(raw.get("t", 0)) > _ttl():
        return None
    return raw.get("token") or None


def _save_cache(unb: str, device_id: str, token: str) -> None:
    atomic_write(
        TOKEN_CACHE,
        {"unb": unb, "device_id": device_id, "token": token, "t": time.time()},
    )


def get_access_token(session: Session, *, force_refresh: bool = False) -> str:
    """Return the WebSocket accessToken for the session.

    Match the cache by unb and device_id and hold a file lock so concurrent callers do
    not issue duplicate tokens. Resolution order: GOOFISH_IM_TOKEN, the file cache, then
    the mtop API. The environment override exists because the token API is sensitive to
    risk control; a token held by the web page after a slider check can be copied
    straight into the CLI.
    """
    env_token = os.environ.get("GOOFISH_IM_TOKEN", "").strip()
    if env_token:
        return env_token
    if not force_refresh:
        cached = _load_cache(session.unb, session.device_id)
        if cached:
            return cached
    TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(TOKEN_CACHE) + ".lock", timeout=_LOCK_WAIT_SECONDS, mode=0o600):
            if not force_refresh:
                cached = _load_cache(session.unb, session.device_id)
                if cached:
                    return cached
            data = {"appKey": IM_APP_KEY, "deviceId": session.device_id}
            raw = call(
                session,
                api="mtop.taobao.idlemessage.pc.login.token",
                data=data,
                version="1.0",
                spm_cnt="a21ybx.im.0.0",
            )
            token = (raw.get("data") or {}).get("accessToken", "")
            if not token:
                raise AuthRequiredError(f"Failed to get accessToken: {raw.get('ret')}")
            _save_cache(session.unb, session.device_id, token)
            return token
    except Timeout as exc:
        raise GoofishError("Timed out acquiring the IM token cache lock; retry later") from exc


def refresh_login(session: Session) -> dict[str, Any]:
    """Refresh the login state with a lightweight ping.

    Long-lived connections call this every 10 minutes to avoid dropping offline.
    """
    return call(
        session,
        api="mtop.taobao.idlemessage.pc.loginuser.get",
        data={},
        version="1.0",
        spm_cnt="a21ybx.im.0.0",
    )
