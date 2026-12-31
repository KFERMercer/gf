"""The remote browser: connect to the given CDP endpoint, never fall back to a
local browser, and keep login state intact and isolated.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import yaml
from typer.testing import CliRunner

from gf.cli import app
from gf.commands.item.get import get
from gf.core import browser, qr_login, remote_browser
from gf.core.browser import goofish_page
from gf.core.errors import AuthRequiredError, BrowserBackendError, GoofishError
from gf.core.session import Session, write_cookies_json
from gf.remote import cli as remote_cli
from gf.remote import interactive as remote_interactive

from .conftest import Request, Response, Tab, showing

runner = CliRunner()


def login(user, *extra):
    names = ("unb", "_m_h5_tk", "cookie2", *extra)
    return [
        {"name": n, "value": f"{user}-{n}", "domain": ".goofish.com", "path": "/"} for n in names
    ]


@pytest.fixture
def desktop(home, monkeypatch):
    """The remote browser holds account a, and the CLI saved account a."""
    write_cookies_json(home / "cookies.json", login("a"))
    jar = login("a")

    async def cookies():
        return list(jar)

    async def add_cookies(new):
        jar.extend(new)

    async def bring_to_front():
        pass

    context = SimpleNamespace(
        cookies=cookies,
        add_cookies=add_cookies,
        pages=[SimpleNamespace(bring_to_front=bring_to_front)],
    )

    async def connect(endpoint):
        assert endpoint == "http://127.0.0.1:9222"
        return SimpleNamespace(contexts=[context])

    @asynccontextmanager
    async def playwright():
        yield SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))

    monkeypatch.setattr(remote_browser, "async_playwright", playwright)
    monkeypatch.setattr(remote_browser, "ROOT", home)
    monkeypatch.setattr(remote_browser, "STATE_PATH", home / "remote-session.enc")
    monkeypatch.setattr(remote_browser, "LOCK_PATH", home / "remote-browser.lock")
    monkeypatch.setattr(remote_browser, "_generation", lambda *_: "first-boot")
    monkeypatch.setenv("GOOFISH_BROWSER", "remote")
    return jar


@pytest.mark.parametrize("cookies", [None, login("a")])
async def test_login_saved_by_another_process_survives_the_browser_exit(desktop, home, cookies):
    async with remote_browser.remote_page(cookies=cookies):
        write_cookies_json(home / "cookies.json", login("b"))
    assert Session.load().unb == "b-unb"


async def test_tokens_refreshed_by_the_browser_are_saved(desktop):
    async with remote_browser.remote_page():
        desktop[1]["value"] = "rotated"
    assert Session.load().http.cookies.get("_m_h5_tk") == "rotated"


async def test_restart_restores_lost_cookies_without_rolling_back_newer_ones(desktop, monkeypatch):
    desktop += login("a", "session-only")[-1:]
    async with remote_browser.remote_page():
        pass
    desktop.pop()
    desktop[1]["value"] = "newer"
    monkeypatch.setattr(remote_browser, "_generation", lambda *_: "second-boot")
    async with remote_browser.remote_page():
        assert [(c["name"], c["value"]) for c in desktop] == [
            ("unb", "a-unb"),
            ("_m_h5_tk", "newer"),
            ("cookie2", "a-cookie2"),
            ("session-only", "a-session-only"),
        ]


async def test_remote_refuses_mismatched_accounts_and_concurrent_use(desktop):
    async with remote_browser.remote_page():
        with pytest.raises(GoofishError, match="another task"):
            async with remote_browser.remote_page():
                pass
    desktop[:] = login("b")
    with pytest.raises(AuthRequiredError, match="account"):
        async with remote_browser.remote_page():
            pass


async def test_remote_mode_requires_a_cdp_address_without_local_fallback(monkeypatch):
    def local(*_, **__):
        raise AssertionError("远程模式不得回退到本机浏览器")

    monkeypatch.setattr(browser, "local_context", local)
    monkeypatch.setenv("GOOFISH_BROWSER", "remote:127.0.0.1")
    with pytest.raises(BrowserBackendError, match="Invalid"):
        async with goofish_page(cookies={}):
            pass


def test_browser_mode_defaults_to_managed_and_rejects_sandbox(monkeypatch):
    assert browser.browser_mode() == "managed"
    for alias in ("managed", "playwright", "local", "chrome"):
        monkeypatch.setenv("GOOFISH_BROWSER", alias)
        assert browser.browser_mode() == "managed"
    monkeypatch.setenv("GOOFISH_BROWSER", "remote")
    assert browser.browser_mode() == "remote"
    monkeypatch.setenv("GOOFISH_BROWSER", "sandbox")
    with pytest.raises(BrowserBackendError, match="managed"):
        browser.browser_mode()


def test_remote_endpoint_accepts_host_port_and_mode_shorthand(monkeypatch):
    assert remote_browser.resolve_endpoint() == "http://127.0.0.1:9222"
    assert remote_browser.resolve_endpoint("127.0.0.1:9222") == "http://127.0.0.1:9222"
    assert remote_browser.resolve_endpoint("https://[::1]:9222/") == "https://[::1]:9222"
    monkeypatch.setenv("GOOFISH_BROWSER", "remote:10.0.0.3:9222")
    assert remote_browser.resolve_endpoint() == "http://10.0.0.3:9222"
    with pytest.raises(BrowserBackendError, match="Invalid"):
        remote_browser.resolve_endpoint("127.0.0.1")


def test_sandbox_command_is_gone():
    result = runner.invoke(app, ["sandbox", "status"])
    assert result.exit_code != 0


@pytest.mark.parametrize("signal", ["新会话", "平台确认"])
async def test_remote_login_waits_for_proof_of_a_new_login(monkeypatch, instant, signal):
    """The remote browser already holds old cookies.

    A complete cookie set does not prove that this QR login succeeded.
    """
    jar, polls = login("a"), []

    async def cookies():
        polls.append(1)
        if len(polls) == 4 and signal == "新会话":
            jar[2]["value"] = "new"
        if len(polls) == 4 and signal == "平台确认":
            page.respond(
                Response(
                    Request("mtop.taobao.idlemessage.pc.loginuser.get", {}), {"ret": ["SUCCESS::"]}
                )
            )
        return [dict(cookie) for cookie in jar]

    page = Tab(context=SimpleNamespace(cookies=cookies))
    monkeypatch.setenv("GOOFISH_BROWSER", "remote")
    monkeypatch.setattr(browser, "goofish_page", showing(page))
    records = await qr_login._login_via_qr_async(5)
    assert {r["name"] for r in records} == {"unb", "_m_h5_tk", "cookie2"}
    assert len(polls) >= 4


def test_item_details_come_from_the_remote_page(monkeypatch):
    request = Request("mtop.taobao.idle.pc.detail", {"itemId": "123"})
    body = {"ret": ["SUCCESS::"], "data": {"itemDO": {"itemId": "123", "title": "键盘"}}}
    monkeypatch.setenv("GOOFISH_BROWSER", "remote")
    monkeypatch.setattr(browser, "goofish_page", showing(Tab(Response(request, body))))
    assert get("123", compact=True)["title"] == "键盘"


def test_remote_run_uses_default_cdp_and_keeps_exit_code(monkeypatch):
    seen = {}

    def fake(argv, **kwargs):
        seen["argv"] = argv
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=23)

    monkeypatch.setattr(remote_cli.subprocess, "run", fake)
    query = "机械键盘; $(do-not-execute)"
    result = runner.invoke(app, ["remote", "run", "search", "items", query])
    assert result.exit_code == 23
    assert seen["env"]["GOOFISH_BROWSER"] == "remote:127.0.0.1:9222"
    assert seen["argv"][-3:] == ["search", "items", query]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["remote", "--cdp", "10.0.0.2:9333", "run", "auth", "status"], "10.0.0.2:9333"),
        (["remote", "run", "--cdp", "10.0.0.2:9333", "auth", "status"], "10.0.0.2:9333"),
    ],
)
def test_remote_run_accepts_cdp_before_or_after_the_subcommand(monkeypatch, args, expected):
    seen = {}

    def fake(argv, **kwargs):
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(remote_cli.subprocess, "run", fake)
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert seen["env"]["GOOFISH_BROWSER"] == f"remote:{expected}"


def test_remote_run_requires_a_business_command():
    result = runner.invoke(app, ["remote", "run"])
    assert result.exit_code == 2


def test_remote_run_passes_inner_options_through(monkeypatch):
    seen = {}

    def fake(argv, **kwargs):
        seen["argv"] = argv
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(remote_cli.subprocess, "run", fake)
    args = ["search", "items", "键盘", "--limit", "3", "--format", "json"]
    result = runner.invoke(app, ["remote", "run", *args])
    assert result.exit_code == 0
    assert seen["argv"][-len(args) :] == args


@pytest.mark.parametrize(
    ("version", "ready", "browser"),
    [
        ({"Browser": "Chrome/146"}, True, "Chrome/146"),
        (OSError("down"), False, None),
    ],
)
def test_remote_status_reports_readiness(monkeypatch, version, ready, browser):
    def fake(endpoint=None):
        if isinstance(version, Exception):
            raise version
        return version

    monkeypatch.setattr(remote_browser, "_version", fake)
    result = runner.invoke(app, ["remote", "status", "--cdp", "10.0.0.2:9333"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "endpoint": "http://10.0.0.2:9333",
        "ready": ready,
        "browser": browser,
    }


def test_remote_status_honors_format(monkeypatch):
    monkeypatch.setattr(remote_browser, "_version", lambda endpoint=None: {"Browser": "Chrome/146"})
    result = runner.invoke(app, ["remote", "status", "--format", "yaml"])
    assert result.exit_code == 0
    assert yaml.safe_load(result.stdout) == {
        "endpoint": "http://127.0.0.1:9222",
        "ready": True,
        "browser": "Chrome/146",
    }


def test_remote_status_keeps_an_explicit_table_when_stdout_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr(remote_browser, "_version", lambda endpoint=None: {"Browser": "Chrome/146"})
    result = runner.invoke(app, ["remote", "status", "--format", "table"])
    assert result.exit_code == 0
    assert "127.0.0.1:9222" in result.stdout
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.stdout)


@pytest.mark.parametrize(("valid", "code"), [(True, 0), (False, 77)])
def test_remote_login_is_confirmed_by_the_platform_and_never_printed(monkeypatch, valid, code):
    replies = [
        (0, '{"unb": "private-account"}'),
        (0, json.dumps({"valid": valid, "nick": "private-nick"})),
    ]

    def fake(argv, **kwargs):
        returncode, stdout = replies.pop(0)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(remote_cli.subprocess, "run", fake)
    result = runner.invoke(app, ["remote", "login"])
    assert result.exit_code == code
    assert "private" not in result.output


def test_remote_login_reports_the_result_in_the_requested_format(monkeypatch):
    replies = [
        (0, '{"unb": "private-account"}'),
        (0, json.dumps({"valid": True, "nick": "private-nick"})),
    ]

    def fake(argv, **kwargs):
        returncode, stdout = replies.pop(0)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(remote_cli.subprocess, "run", fake)
    result = runner.invoke(app, ["remote", "login", "--format", "json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"endpoint": "http://127.0.0.1:9222", "valid": True}


def test_remote_browse_reports_verification_in_the_requested_format(monkeypatch):
    monkeypatch.setattr(
        remote_cli.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(returncode=0)
    )
    result = runner.invoke(
        app, ["remote", "browse", "--item-id", "123", "--format", "json"]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "endpoint": "http://127.0.0.1:9222",
        "item_id": "123",
        "verified": True,
    }


async def test_remote_browse_keeps_the_page_the_user_is_on(monkeypatch):
    request = Request("mtop.taobao.idle.pc.detail", {"itemId": "123"})
    page = Tab()
    page.url = "https://www.goofish.com/item?id=123"
    monkeypatch.setattr(remote_interactive, "goofish_page", showing(page))
    monkeypatch.setattr(
        "builtins.print",
        lambda *_, **__: (
            page.respond(
                Response(request, {"ret": ["SUCCESS::"], "data": {"itemDO": {"itemId": "123"}}})
            )
            if page.listeners["response"]
            else None
        ),
    )
    await remote_interactive.verify_item("123", 1)
    assert page.url == "https://www.goofish.com/item?id=123"
