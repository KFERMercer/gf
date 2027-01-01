"""The external browser: connect to the given CDP endpoint, never fall back to a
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
from gf.core import browser, external_browser, qr_login
from gf.core.browser import goofish_page
from gf.core.errors import AuthRequiredError, BrowserBackendError, GoofishError
from gf.core.session import Session, write_cookies_json
from gf.external import cli as external_cli
from gf.external import interactive as external_interactive

from .conftest import Request, Response, Tab, showing

runner = CliRunner()


def login(user, *extra):
    names = ("unb", "_m_h5_tk", "cookie2", *extra)
    return [
        {"name": n, "value": f"{user}-{n}", "domain": ".goofish.com", "path": "/"} for n in names
    ]


@pytest.fixture
def desktop(home, monkeypatch):
    """The external browser holds account a, and the CLI saved account a."""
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

    monkeypatch.setattr(external_browser, "async_playwright", playwright)
    monkeypatch.setattr(external_browser, "ROOT", home)
    monkeypatch.setattr(external_browser, "STATE_PATH", home / "external-session.enc")
    monkeypatch.setattr(external_browser, "LOCK_PATH", home / "external-browser.lock")
    monkeypatch.setattr(external_browser, "_generation", lambda *_: "first-boot")
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    return jar


@pytest.mark.parametrize("cookies", [None, login("a")])
async def test_login_saved_by_another_process_survives_the_browser_exit(desktop, home, cookies):
    async with external_browser.external_page(cookies=cookies):
        write_cookies_json(home / "cookies.json", login("b"))
    assert Session.load().unb == "b-unb"


async def test_tokens_refreshed_by_the_browser_are_saved(desktop):
    async with external_browser.external_page():
        desktop[1]["value"] = "rotated"
    assert Session.load().http.cookies.get("_m_h5_tk") == "rotated"


async def test_restart_restores_lost_cookies_without_rolling_back_newer_ones(desktop, monkeypatch):
    desktop += login("a", "session-only")[-1:]
    async with external_browser.external_page():
        pass
    desktop.pop()
    desktop[1]["value"] = "newer"
    monkeypatch.setattr(external_browser, "_generation", lambda *_: "second-boot")
    async with external_browser.external_page():
        assert [(c["name"], c["value"]) for c in desktop] == [
            ("unb", "a-unb"),
            ("_m_h5_tk", "newer"),
            ("cookie2", "a-cookie2"),
            ("session-only", "a-session-only"),
        ]


async def test_external_refuses_mismatched_accounts_and_concurrent_use(desktop):
    async with external_browser.external_page():
        with pytest.raises(GoofishError, match="another task"):
            async with external_browser.external_page():
                pass
    desktop[:] = login("b")
    with pytest.raises(AuthRequiredError, match="account"):
        async with external_browser.external_page():
            pass


async def test_external_mode_requires_a_cdp_address_without_local_fallback(monkeypatch):
    def local(*_, **__):
        raise AssertionError("外部模式不得回退到本机浏览器")

    monkeypatch.setattr(browser, "local_context", local)
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    monkeypatch.setenv("GOOFISH_BROWSER_EXTERNAL_CDP", "127.0.0.1")
    with pytest.raises(BrowserBackendError, match="Invalid"):
        async with goofish_page(cookies={}):
            pass


def test_browser_mode_defaults_to_managed_and_rejects_unknown_modes(monkeypatch):
    assert browser.browser_mode() == "managed"
    for alias in ("managed", "playwright", "local", "chrome"):
        monkeypatch.setenv("GOOFISH_BROWSER", alias)
        assert browser.browser_mode() == "managed"
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    assert browser.browser_mode() == "external"
    monkeypatch.setenv("GOOFISH_BROWSER", "docker")
    with pytest.raises(BrowserBackendError, match="managed or external"):
        browser.browser_mode()


def test_external_endpoint_accepts_host_port_and_the_cdp_variable(monkeypatch):
    assert external_browser.resolve_endpoint() == "http://127.0.0.1:9222"
    assert external_browser.resolve_endpoint("127.0.0.1:9222") == "http://127.0.0.1:9222"
    assert external_browser.resolve_endpoint("https://[::1]:9222/") == "https://[::1]:9222"
    monkeypatch.setenv("GOOFISH_BROWSER_EXTERNAL_CDP", "10.0.0.3:9222")
    assert external_browser.resolve_endpoint() == "http://10.0.0.3:9222"
    with pytest.raises(BrowserBackendError, match="Invalid"):
        external_browser.resolve_endpoint("127.0.0.1")


@pytest.mark.parametrize("value", ["external:127.0.0.1:9222", "docker", "127.0.0.1:9222"])
def test_an_invalid_browser_mode_fails_before_the_command_runs(monkeypatch, value):
    """Every command checks the mode, including ones that never open a browser."""
    monkeypatch.setenv("GOOFISH_BROWSER", value)
    for args in (["external", "status"], ["search", "items", "键盘"], ["version"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert f"GOOFISH_BROWSER must be managed or external, got {value!r}" in result.output


def test_an_invalid_browser_mode_prints_the_hint(monkeypatch):
    """The message states the rule; the hint says where the external address comes from."""
    monkeypatch.setenv("GOOFISH_BROWSER", "docker")
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 1
    assert "GOOFISH_BROWSER_EXTERNAL_CDP" in result.output


def test_an_invalid_cdp_address_prints_the_hint(monkeypatch):
    """The message states the expected format; the hint shows a value that fits it."""
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    monkeypatch.setenv("GOOFISH_BROWSER_EXTERNAL_CDP", "127.0.0.1")
    result = runner.invoke(app, ["external", "status"])
    assert result.exit_code == 1
    assert "GOOFISH_BROWSER_EXTERNAL_CDP" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["--help"],
        ["external", "--help"],
        ["external", "status", "--help"],
        ["search", "items", "--help"],
    ],
)
def test_help_never_checks_the_browser_mode(monkeypatch, args):
    """A broken environment must not block reading the help."""
    monkeypatch.setenv("GOOFISH_BROWSER", "docker")
    assert runner.invoke(app, args).exit_code == 0


@pytest.mark.parametrize("value", ["managed", "external", "playwright", "local", "chrome"])
def test_every_documented_browser_mode_passes_validation(monkeypatch, value):
    monkeypatch.setenv("GOOFISH_BROWSER", value)
    assert runner.invoke(app, ["version"]).exit_code == 0


@pytest.mark.parametrize("signal", ["新会话", "平台确认"])
async def test_external_login_waits_for_proof_of_a_new_login(monkeypatch, instant, signal):
    """The external browser already holds old cookies.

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
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    monkeypatch.setattr(browser, "goofish_page", showing(page))
    records = await qr_login._login_via_qr_async(5)
    assert {r["name"] for r in records} == {"unb", "_m_h5_tk", "cookie2"}
    assert len(polls) >= 4


def test_item_details_come_from_the_external_page(monkeypatch):
    request = Request("mtop.taobao.idle.pc.detail", {"itemId": "123"})
    body = {"ret": ["SUCCESS::"], "data": {"itemDO": {"itemId": "123", "title": "键盘"}}}
    monkeypatch.setenv("GOOFISH_BROWSER", "external")
    monkeypatch.setattr(browser, "goofish_page", showing(Tab(Response(request, body))))
    assert get("123", compact=True)["title"] == "键盘"


def test_external_run_uses_the_default_endpoint_and_keeps_exit_code(monkeypatch):
    seen = {}

    def fake(argv, **kwargs):
        seen["argv"] = argv
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=23)

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    query = "机械键盘; $(do-not-execute)"
    result = runner.invoke(app, ["external", "run", "search", "items", query])
    assert result.exit_code == 23
    assert seen["env"]["GOOFISH_BROWSER"] == "external"
    assert seen["env"]["GOOFISH_BROWSER_EXTERNAL_CDP"] == "http://127.0.0.1:9222"
    assert seen["argv"][-3:] == ["search", "items", query]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["external", "--cdp", "10.0.0.2:9333", "run", "auth", "status"], "10.0.0.2:9333"),
        (["external", "run", "--cdp", "10.0.0.2:9333", "auth", "status"], "10.0.0.2:9333"),
    ],
)
def test_external_run_accepts_cdp_before_or_after_the_subcommand(monkeypatch, args, expected):
    seen = {}

    def fake(argv, **kwargs):
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert seen["env"]["GOOFISH_BROWSER"] == "external"
    assert seen["env"]["GOOFISH_BROWSER_EXTERNAL_CDP"] == f"http://{expected}"


def test_external_run_uses_the_cdp_variable_without_a_flag(monkeypatch):
    seen = {}

    def fake(argv, **kwargs):
        seen["env"] = kwargs["env"]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    monkeypatch.setenv("GOOFISH_BROWSER", "managed")
    monkeypatch.setenv("GOOFISH_BROWSER_EXTERNAL_CDP", "10.0.0.5:9444")
    result = runner.invoke(app, ["external", "run", "auth", "status"])
    assert result.exit_code == 0
    assert seen["env"]["GOOFISH_BROWSER"] == "external"
    assert seen["env"]["GOOFISH_BROWSER_EXTERNAL_CDP"] == "http://10.0.0.5:9444"


def test_external_run_requires_a_business_command():
    result = runner.invoke(app, ["external", "run"])
    assert result.exit_code == 2


def test_external_run_passes_inner_options_through(monkeypatch):
    seen = {}

    def fake(argv, **kwargs):
        seen["argv"] = argv
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    args = ["search", "items", "键盘", "--limit", "3", "--format", "json"]
    result = runner.invoke(app, ["external", "run", *args])
    assert result.exit_code == 0
    assert seen["argv"][-len(args) :] == args


@pytest.mark.parametrize(
    ("version", "ready", "browser"),
    [
        ({"Browser": "Chrome/146"}, True, "Chrome/146"),
        (OSError("down"), False, None),
    ],
)
def test_external_status_reports_readiness(monkeypatch, version, ready, browser):
    def fake(endpoint=None):
        if isinstance(version, Exception):
            raise version
        return version

    monkeypatch.setattr(external_browser, "_version", fake)
    result = runner.invoke(app, ["external", "status", "--cdp", "10.0.0.2:9333"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "endpoint": "http://10.0.0.2:9333",
        "ready": ready,
        "browser": browser,
    }


def test_external_status_honors_format(monkeypatch):
    monkeypatch.setattr(
        external_browser, "_version", lambda endpoint=None: {"Browser": "Chrome/146"}
    )
    result = runner.invoke(app, ["external", "status", "--format", "yaml"])
    assert result.exit_code == 0
    assert yaml.safe_load(result.stdout) == {
        "endpoint": "http://127.0.0.1:9222",
        "ready": True,
        "browser": "Chrome/146",
    }


def test_external_status_reads_the_cdp_variable(monkeypatch):
    monkeypatch.setattr(
        external_browser, "_version", lambda endpoint=None: {"Browser": "Chrome/146"}
    )
    monkeypatch.setenv("GOOFISH_BROWSER_EXTERNAL_CDP", "10.0.0.6:9444")
    result = runner.invoke(app, ["external", "status"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["endpoint"] == "http://10.0.0.6:9444"


def test_external_status_keeps_an_explicit_table_when_stdout_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr(
        external_browser, "_version", lambda endpoint=None: {"Browser": "Chrome/146"}
    )
    result = runner.invoke(app, ["external", "status", "--format", "table"])
    assert result.exit_code == 0
    assert "127.0.0.1:9222" in result.stdout
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.stdout)


@pytest.mark.parametrize(("valid", "code"), [(True, 0), (False, 77)])
def test_external_login_is_confirmed_by_the_platform_and_never_printed(monkeypatch, valid, code):
    replies = [
        (0, '{"unb": "private-account"}'),
        (0, json.dumps({"valid": valid, "nick": "private-nick"})),
    ]

    def fake(argv, **kwargs):
        returncode, stdout = replies.pop(0)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    result = runner.invoke(app, ["external", "login"])
    assert result.exit_code == code
    assert "private" not in result.output


def test_external_login_reports_the_result_in_the_requested_format(monkeypatch):
    replies = [
        (0, '{"unb": "private-account"}'),
        (0, json.dumps({"valid": True, "nick": "private-nick"})),
    ]

    def fake(argv, **kwargs):
        returncode, stdout = replies.pop(0)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    result = runner.invoke(app, ["external", "login", "--format", "json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"endpoint": "http://127.0.0.1:9222", "valid": True}


@pytest.mark.parametrize(
    ("args", "env", "expected"),
    [
        ([], None, "600"),
        ([], "300", "300"),
        (["--timeout", "900"], "300", "900"),
    ],
)
def test_external_login_resolves_the_qr_timeout(monkeypatch, args, env, expected):
    replies = [(0, '{"unb": "u1"}'), (0, '{"valid": true}')]
    calls = []

    def fake(argv, **kwargs):
        calls.append(argv)
        returncode, stdout = replies.pop(0)
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(external_cli.subprocess, "run", fake)
    if env:
        monkeypatch.setenv("GOOFISH_QR_TIMEOUT", env)
    else:
        monkeypatch.delenv("GOOFISH_QR_TIMEOUT", raising=False)
    result = runner.invoke(app, ["external", "login", *args])
    assert result.exit_code == 0
    assert calls[0][calls[0].index("--qr-timeout") + 1] == expected


def test_external_browse_reports_verification_in_the_requested_format(monkeypatch):
    monkeypatch.setattr(
        external_cli.subprocess, "run", lambda argv, **kwargs: SimpleNamespace(returncode=0)
    )
    result = runner.invoke(
        app, ["external", "browse", "--item-id", "123", "--format", "json"]
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "endpoint": "http://127.0.0.1:9222",
        "item_id": "123",
        "verified": True,
    }


async def test_external_browse_keeps_the_page_the_user_is_on(monkeypatch):
    request = Request("mtop.taobao.idle.pc.detail", {"itemId": "123"})
    page = Tab()
    page.url = "https://www.goofish.com/item?id=123"
    monkeypatch.setattr(external_interactive, "goofish_page", showing(page))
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
    await external_interactive.verify_item("123", 1)
    assert page.url == "https://www.goofish.com/item?id=123"
