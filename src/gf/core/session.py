"""Load cookies, manage the requests session, and extract the token.

Login state resolves in this order:

1. `cookies.json` exists and is valid: use it.
2. It does not exist: import once from a local browser (Chrome, Edge, Brave, Firefox,
   Safari, and others), probing concurrently and taking the first success.
3. The browser yields nothing: raise `AuthRequiredError` with a manual fallback hint.

Set `GOOFISH_NO_CHROME_BOOTSTRAP=1` to disable browser auto-detection, for CI.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import requests
from filelock import FileLock, Timeout
from loguru import logger

from gf.core import paths
from gf.core.cookie_types import CookieRecord
from gf.core.crypto import decrypt_cookies, encrypt_cookies
from gf.core.errors import AuthRequiredError, GoofishError
from gf.core.sign import generate_device_id

DEFAULT_COOKIE_PATH = paths.config_dir() / "cookies.json"


def resolve_cookie_path(cookie_path: Path | str | None = None) -> Path:
    """Resolve the cookie file path: the argument, then `GOOFISH_COOKIES_PATH`, then the default.

    `Session.load()` and the auto-refresh write-back must share this resolution, so a read
    and a write never target different files.
    """
    return Path(
        os.path.expanduser(
            cookie_path or os.environ.get("GOOFISH_COOKIES_PATH") or DEFAULT_COOKIE_PATH
        )
    )


DEVICE_CACHE_PATH = paths.config_dir() / "device.json"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/146.0.0.0 Safari/537.36"
)


def _records_to_flat(records: list[CookieRecord]) -> dict[str, str]:
    """Reduce records to a `{name: value}` dict for the requests cookie jar."""
    return {r["name"]: r["value"] for r in records if r.get("value")}


def _coerce_records(cookies: dict[str, str] | list[CookieRecord]) -> list[CookieRecord]:
    """Normalize a dict or a list to `list[CookieRecord]`.

    A flat dict gets an empty domain and path.
    """
    if isinstance(cookies, list):
        return [
            {
                "name": r["name"],
                "value": r["value"],
                "domain": r.get("domain", ""),
                "path": r.get("path", ""),
            }
            for r in cookies
            if r.get("value")
        ]
    return [{"name": k, "value": v, "domain": "", "path": ""} for k, v in cookies.items() if v]


@dataclass
class Session:
    """Cookie-backed HTTP client for Goofish APIs."""

    http: requests.Session
    unb: str
    tracknick: str
    device_id: str
    cookie_records: list[CookieRecord] = field(default_factory=list)
    cookie_digest: str | None = None

    @classmethod
    def load(cls, cookie_path: Path | str | None = None) -> Session:
        """Build a session from the cookie file at `cookie_path` or the resolved default."""
        path = resolve_cookie_path(cookie_path)

        records, digest = _load_or_bootstrap_cookies_with_digest(path)
        flat = _records_to_flat(records)

        if "unb" not in flat or "_m_h5_tk" not in flat:
            raise AuthRequiredError(
                f"Cookies are missing unb / _m_h5_tk. Check that {path} is complete: "
                f"log in to https://www.goofish.com in a browser, then run `gf auth login`."
            )
        http = requests.Session()
        http.cookies.update(flat)
        return cls(
            http=http,
            unb=flat["unb"],
            tracknick=flat.get("tracknick", ""),
            device_id=_load_or_mint_device_id(flat["unb"]),
            cookie_records=records,
            cookie_digest=digest,
        )

    def apply_cookie_records(
        self, records: list[CookieRecord], *, digest: str | None = None
    ) -> None:
        """Update `http.cookies` and `cookie_records` in memory together.

        Drop every cookie jar entry that shares a name with a record first, so a name
        that exists on several domains does not collide.
        """
        flat = _records_to_flat(records)
        names_to_update = set(flat.keys())
        for cookie in list(self.http.cookies):
            if cookie.name in names_to_update:
                self.http.cookies.clear(domain=cookie.domain, path=cookie.path, name=cookie.name)
        self.http.cookies.update(flat)
        self.cookie_records = list(records)
        if digest is not None:
            self.cookie_digest = digest

    @property
    def h5_token(self) -> str:
        """Return the token prefix of `_m_h5_tk`, or an empty string when it is missing."""
        raw = self.http.cookies.get("_m_h5_tk", "")
        return raw.split("_")[0] if raw else ""


def _load_or_bootstrap_cookies(path: Path) -> list[CookieRecord]:
    """Read the local `cookies.json`, else import once from a local browser and write it."""
    records, _ = _load_or_bootstrap_cookies_with_digest(path)
    return records


def _load_or_bootstrap_cookies_with_digest(path: Path) -> tuple[list[CookieRecord], str | None]:
    """Load or bootstrap cookies, and also return the on-disk digest.

    The digest lets a later write-back compare and swap so it never overwrites a newer
    login.
    """
    if path.exists():
        cookies, digest = _load_cookies_with_digest(path)
        # Encrypt a plaintext file in place, but only while its digest is unchanged.
        digest = _maybe_migrate_to_encrypted(path, cookies, digest)
        return cookies, digest

    # No local file: bootstrap from the browser unless the user disabled it.
    if os.environ.get("GOOFISH_NO_CHROME_BOOTSTRAP") == "1":
        raise AuthRequiredError(
            f"Cookie file does not exist: {path}.\n"
            f"Run `gf auth login` to import it from a local browser, or "
            f"`gf auth login <path>` to set the path by hand."
        )

    try:
        browser, cookies = _bootstrap_from_browser()
    # A failed browser extraction falls back to a friendly error.
    except Exception as e:
        logger.debug(f"Browser auto-import failed: {e}")
        raise AuthRequiredError(
            f"Cookie file does not exist: {path}.\n"
            f"Automatic browser import also failed: {e}\n"
            f"Log in to https://www.goofish.com in Chrome, Edge, Brave, or another browser "
            f"and retry, or export JSON by hand: `gf auth login <path>`."
        ) from e

    # browser_cookie returns records, but a flat dict still has to work.
    records = _coerce_records(cookies)

    # Validate before writing: cookies from the browser must contain REQUIRED_KEYS. A
    # partial cookie file would break every later Session.load.
    flat = _records_to_flat(records)
    if "unb" not in flat or "_m_h5_tk" not in flat:
        raise AuthRequiredError(
            f"Imported cookies from {browser}, but unb / _m_h5_tk are missing. "
            f"Nothing was written to {path}. "
            f"Log in to https://www.goofish.com in {browser} again and retry."
        )

    # Write only while the file still does not exist, so a concurrent explicit login is
    # not overwritten.
    wrote = save_cookies_if_unchanged(path, records, "")
    if wrote:
        logger.info(f"Imported login state from {browser} -> {path}")
        return records, _read_cookie_digest(path)
    # Another process wrote cookies.json meanwhile; prefer the latest on-disk snapshot.
    winner_records, winner_digest = _load_cookies_with_digest(path)
    logger.info(f"A newer login state was written concurrently; using the snapshot at {path}")
    return winner_records, winner_digest


def _bootstrap_from_browser() -> tuple[str, list[CookieRecord]]:
    """Isolated so tests can patch it."""
    from gf.core.browser_cookie import extract_goofish_cookies

    return extract_goofish_cookies(browser="auto")


def write_cookies_json(path: Path, cookies) -> None:
    """`cookies` accepts a `{name: value}` dict or a record list."""
    _replace_cookies(path, cookies)


def save_cookies_if_unchanged(path: Path, cookies, expected_digest: str) -> bool:
    """Write back from the browser only if another login did not replace the snapshot."""
    return _replace_cookies(path, cookies, expected_digest)


def read_cookie_snapshot(path: Path) -> tuple[list[CookieRecord], str]:
    """Read the records and the digest from one read.

    Taking both from the same bytes keeps a login that lands during decoding from being
    lost in the compare-and-swap write-back.
    """
    path = path.resolve()
    try:
        with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
            raw = path.read_bytes()
    except FileNotFoundError as exc:
        raise AuthRequiredError("No login state is saved; run gf auth login --qr") from exc
    except Timeout as exc:
        raise GoofishError("Timed out acquiring the login state read lock; retry later") from exc
    records = _decode_cookie_records(raw, path)
    flat = _records_to_flat(records)
    if not all(flat.get(key) for key in ("unb", "_m_h5_tk")):
        raise AuthRequiredError(
            "Login state is missing required fields; run gf auth login --qr again"
        )
    return records, hashlib.sha256(raw).hexdigest()


def _replace_cookies(path: Path, cookies, expected_digest: str | None = None) -> bool:
    from .local_state import atomic_write_bytes

    records = _coerce_records(cookies) if isinstance(cookies, dict) else cookies
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
            if expected_digest == "":
                # An empty digest requires the target to be absent, protecting first logins.
                if path.exists():
                    return False
            elif expected_digest is not None and (
                not path.exists()
                or hashlib.sha256(path.read_bytes()).hexdigest() != expected_digest
            ):
                return False
            atomic_write_bytes(path, encrypt_cookies(records))
    except Timeout as exc:
        raise OSError(
            "Timed out acquiring the login state write lock; the original file is kept"
        ) from exc
    return True


def _read_cookie_digest(path: Path) -> str | None:
    path = path.resolve()
    try:
        with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
            return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    except (OSError, Timeout):
        return None


def _load_cookies_with_digest(path: Path) -> tuple[list[CookieRecord], str]:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(path) + ".lock", timeout=5, mode=0o600):
            raw = path.read_bytes()
    except Timeout as exc:
        raise GoofishError("Timed out acquiring the login state read lock; retry later") from exc
    return _decode_cookie_records(raw, path), hashlib.sha256(raw).hexdigest()


def _load_or_mint_device_id(unb: str) -> str:
    """Keep device_id stable per `unb`, coordinated by a file lock across cold starts.

    The IM WebSocket accessToken binds to (appKey, deviceId). If every `Session.load` call
    ran the JS and minted a new random device_id, the token would be issued for one id and
    `/reg` would use another, and the server would answer 401
    "device id or appkey is not equal".
    """
    from .local_state import atomic_write

    cache_path = DEVICE_CACHE_PATH
    if cache_path.exists():
        try:
            raw = json.loads(cache_path.read_text())
            if isinstance(raw, dict) and raw.get("unb") == unb and raw.get("device_id"):
                return str(raw["device_id"])
        except (json.JSONDecodeError, OSError):
            pass

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(cache_path) + ".lock", timeout=5, mode=0o600):
            if cache_path.exists():
                try:
                    raw = json.loads(cache_path.read_text())
                    if isinstance(raw, dict) and raw.get("unb") == unb and raw.get("device_id"):
                        return str(raw["device_id"])
                except (json.JSONDecodeError, OSError):
                    pass
            device_id = generate_device_id(unb)
            atomic_write(cache_path, {"unb": unb, "device_id": device_id})
            return device_id
    except Timeout as exc:
        raise GoofishError("Timed out acquiring the device ID cache lock; retry later") from exc


def _load_cookies(path: Path) -> list[CookieRecord]:
    return _decode_cookie_records(path.read_bytes(), path)


def _decode_cookie_records(raw_bytes: bytes, path: Path) -> list[CookieRecord]:
    # Try decryption first; it accepts both the encrypted format and plaintext JSON.
    data: dict | list | None = None
    with contextlib.suppress(Exception):
        data = decrypt_cookies(raw_bytes)
    if data is None:
        try:
            data = json.loads(raw_bytes)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise AuthRequiredError(f"Unrecognized cookie file format: {path}") from e
    return _coerce_records(data)


def _maybe_migrate_to_encrypted(
    path: Path, cookies: list[CookieRecord], expected_digest: str | None = None
) -> str | None:
    """Encrypt the file in place when it holds plaintext JSON."""
    try:
        raw = path.read_bytes()
        json.loads(raw)  # parses, so the file is plaintext
    except (json.JSONDecodeError, UnicodeDecodeError):
        return expected_digest  # already encrypted, nothing to migrate
    try:
        if expected_digest is not None:
            wrote = save_cookies_if_unchanged(path, cookies, expected_digest)
            if not wrote:
                return _read_cookie_digest(path)
        else:
            write_cookies_json(path, cookies)
        logger.info(f"Encrypted plaintext cookies in place -> {path}")
        return _read_cookie_digest(path)
    except OSError as e:
        logger.debug(f"Automatic encryption migration failed (still usable): {e}")
        return expected_digest
