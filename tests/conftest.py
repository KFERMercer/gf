"""Shared test boundaries: a temporary home, the Goofish HTTP gateway, the IM
socket, and browser tabs.

Tests enter through a command and leave through a network boundary, so the
implementation in between runs for real. Only these boundaries are fakes.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import threading
from collections import defaultdict
from contextlib import asynccontextmanager
from urllib.parse import urlencode

# Default paths are evaluated at import time, so the home directory must change
# first. Otherwise tests could touch the real login state on this machine.
os.environ["HOME"] = tempfile.mkdtemp(prefix="gf-test-")

import pytest
import requests
from websockets.sync.server import serve

from gf.commands.auth import login as login_command
from gf.core import browser, guard, limiter, sandbox_browser, session, token, ws
from gf.sandbox import runtime

COOKIES = {"unb": "u1", "_m_h5_tk": "tk_1", "cookie2": "c2", "tracknick": "nick"}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Point every local path at the test temporary directory.

    The test never reaches the network or reads a real browser profile.
    """
    for name in [n for n in os.environ if n.startswith("GOOFISH_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GOOFISH_NO_CHROME_BOOTSTRAP", "1")
    monkeypatch.setenv("GOOFISH_AUTO_REFRESH_TOKEN", "0")
    config = tmp_path / ".config" / "gf"
    state = tmp_path / ".local" / "state" / "gf"
    cache = tmp_path / ".cache" / "gf"
    for module, name, path in (
        (session, "DEFAULT_COOKIE_PATH", config / "cookies.json"),
        (login_command, "DEFAULT_COOKIE_PATH", config / "cookies.json"),
        (session, "DEVICE_CACHE_PATH", config / "device.json"),
        (sandbox_browser, "ROOT", config),
        (sandbox_browser, "STATE_PATH", config / "desktop-session.enc"),
        (token, "TOKEN_CACHE", state / "im_token.json"),
        (limiter, "STATE_PATH", state / "limiter.json"),
        (guard, "STATE_PATH", state / "circuit.json"),
        (sandbox_browser, "LOCK_PATH", state / "desktop-browser.lock"),
        (browser, "PROFILES_PARENT", cache / "profiles"),
        (runtime, "PROFILE", cache / "desktop-profile"),
    ):
        monkeypatch.setattr(module, name, path)

    def offline(*_args, **_kwargs):
        raise AssertionError("测试不得访问外网")

    monkeypatch.setattr(requests.Session, "send", offline)
    return config


@pytest.fixture
def state_home(tmp_path):
    """Runtime state directory for the limiter, circuit breaker, and token cache."""
    path = tmp_path / ".local" / "state" / "gf"
    path.mkdir(parents=True)
    return path


@pytest.fixture
def account(home):
    """A logged-in account."""
    session.write_cookies_json(home / "cookies.json", COOKIES)
    return session.Session.load()


class Gateway:
    """A Goofish gateway that answers by API name. The last reply repeats forever.

    A dict reply is success data. A str reply is a business failure code. A
    (status, body) tuple is a raw response. An exception reply simulates a
    dropped connection.
    """

    def __init__(self):
        self.replies = defaultdict(list)
        self.calls: list[tuple[str, object]] = []

    def on(self, api, *replies):
        self.replies[api] = list(replies)

    def sent(self, api):
        return [data for name, data in self.calls if name == api]

    @property
    def apis(self):
        return [name for name, _ in self.calls]

    def post(self, http, url, *, params, data=None, files=None, **_):
        if files:
            api, body = "upload", files["file"][1].read()
        else:
            api, body = params["api"], json.loads(data["data"])
            # This signature formula is independent of the product code. The server
            # checks it, so a wrong segment is rejected.
            h5 = http.cookies.get("_m_h5_tk").split("_")[0]
            expected = hashlib.md5(
                f"{h5}&{params['t']}&34839810&{data['data']}".encode()
            ).hexdigest()
            assert params["sign"] == expected
        self.calls.append((api, body))
        queue = self.replies[api]
        assert queue, f"没有为 {api} 准备应答"
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, dict):
            reply = 200, {"ret": ["SUCCESS::调用成功"], "data": reply}
        elif isinstance(reply, str):
            reply = 200, {"ret": [reply]}
        response = requests.Response()
        response.status_code = reply[0]
        response._content = json.dumps(reply[1]).encode()
        return response


@pytest.fixture
def gateway(monkeypatch):
    fake = Gateway()
    monkeypatch.setattr(
        requests.Session, "post", lambda http, url, **kw: fake.post(http, url, **kw)
    )
    return fake


class ImServer:
    """A real local WebSocket server that completes the handshake in production order.

    `on(lwp, fn)` registers a handler. It returns the frames to send. Returning
    None closes the connection.
    """

    def __init__(self):
        self.frames: list[dict] = []
        self.handlers = {
            "/reg": lambda f: [
                ok(f),
                {"lwp": "/s/vulcan", "headers": {"mid": "ready", "sid": "s"}},
            ],
            # The live server always answers this request with 400, and later
            # traffic is unaffected.
            "/r/SyncStatus/ackDiff": lambda f: [ok(f, code=400)],
        }

    def on(self, lwp, handler):
        self.handlers[lwp] = handler

    def sent(self, lwp):
        return [f for f in self.frames if f.get("lwp") == lwp]

    @property
    def acked(self):
        """Client acknowledgements of downstream pushes."""
        return {f["headers"]["mid"] for f in self.frames if "lwp" not in f}

    def serve(self, connection):
        for raw in connection:
            frame = json.loads(raw)
            self.frames.append(frame)
            replies = self.handlers.get(frame.get("lwp"), lambda _: [])(frame)
            if replies is None:
                return
            # Emit a single TCP write. On the live server a backlog of pushes
            # arrives with the reply, and sending frame by frame hides client
            # backpressure bugs.
            with connection.protocol_mutex:
                for reply in replies:
                    connection.protocol.send_text(json.dumps(reply).encode())
                connection.socket.sendall(b"".join(connection.protocol.data_to_send()))


def ok(frame, body=None, code=200):
    """Build a reply to a request frame."""
    return {"code": code, "headers": {"mid": frame["headers"]["mid"]}, "body": body}


@pytest.fixture
def im(account, monkeypatch):
    fake = ImServer()
    monkeypatch.setenv("GOOFISH_IM_TOKEN", "im-token")
    with serve(fake.serve, "127.0.0.1", 0) as server:
        monkeypatch.setattr(ws, "WS_URL", f"ws://127.0.0.1:{server.socket.getsockname()[1]}")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield fake


class Request:
    """An mtop request, built the way the web client sends it."""

    def __init__(self, api, data, host="h5api.m.goofish.com"):
        self.url = f"https://{host}/h5/{api}/1.0/"
        self.post_data = urlencode({"data": json.dumps(data)})


class Response:
    """An HTTP response that can stand in for an mtop reply."""

    def __init__(self, request, body, status=200):
        self.request, self.body, self.status = request, body, status
        self.url = request.url

    async def text(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body if isinstance(self.body, str) else json.dumps(self.body)

    async def json(self):
        return json.loads(await self.text())


class Tab:
    """A browser tab.

    Navigating to a URL emits the requests and responses listed in `traffic`.
    """

    def __init__(self, *traffic, context=None):
        self.traffic, self.context = traffic, context
        self.listeners: dict[str, list] = {}
        self.viewport_size, self.url, self.frames = None, "about:blank", []

    def on(self, event, handler):
        self.listeners.setdefault(event, []).append(handler)

    def remove_listener(self, event, handler):
        self.listeners[event].remove(handler)

    def emit(self, event, *args):
        for handler in list(self.listeners.get(event, [])):
            handler(*args)

    def respond(self, *responses):
        for response in responses:
            self.emit("request", response.request)
            self.emit("response", response)

    async def goto(self, url, **_):
        self.url = url
        self.respond(*self.traffic)

    async def wait_for_timeout(self, _):
        await asyncio.sleep(0)

    async def set_viewport_size(self, size):
        self.viewport_size = size

    async def close(self):
        self.context.pages.remove(self)


def showing(tab):
    """Return a page context manager that yields `tab`."""

    @asynccontextmanager
    async def opened(**_):
        yield tab

    return opened


@pytest.fixture
def instant(monkeypatch):
    """Drop artificial waits while still yielding control."""
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _seconds, *_: real(0))
