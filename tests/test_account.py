"""Login state: encrypted storage, concurrent writes, refresh merging, and
classification and recovery of gateway errors.
"""

from __future__ import annotations

import hashlib
import json
import stat

import pytest
from typer.testing import CliRunner

from gf.cli import app
from gf.commands.auth.status import status
from gf.core import browser_cookie, local_state, qr_login, refresh, token
from gf.core import session as session_mod
from gf.core.crypto import decrypt_cookies
from gf.core.errors import (
    AuthRequiredError,
    BrowserDisplayError,
    BrowserNotFoundError,
    GoofishError,
    NotFoundError,
    RiskControlError,
    SignError,
)
from gf.core.mtop import call
from gf.core.session import Session, save_cookies_if_unchanged, write_cookies_json

LOGIN = [
    {"name": "unb", "value": "u1", "domain": ".goofish.com", "path": "/"},
    {"name": "_m_h5_tk", "value": "tk_1", "domain": ".taobao.com", "path": "/"},
    {"name": "cookie2", "value": "c2", "domain": ".goofish.com", "path": "/account"},
]

LOGIN_WITH_TRACKNICK = [
    *LOGIN,
    {"name": "tracknick", "value": "nick", "domain": ".goofish.com", "path": "/"},
]


def on_disk(path):
    return decrypt_cookies(path.read_bytes())


def run(*args, **kwargs):
    return CliRunner().invoke(app, [*args, "--format", "json"], **kwargs)


# ---------- Import and storage ----------


def test_every_login_source_is_stored_encrypted_with_native_attributes(home, tmp_path, monkeypatch):
    path = home / "cookies.json"
    exported = tmp_path / "export.json"
    exported.write_text(json.dumps(LOGIN))
    monkeypatch.setattr(browser_cookie, "extract_goofish_cookies", lambda browser: ("edge", LOGIN))
    monkeypatch.setattr(qr_login, "login_via_qr", lambda **_: LOGIN)
    for args in ([str(exported)], [], ["--qr"]):
        path.unlink(missing_ok=True)
        result = run("auth", "login", *args)
        assert result.exit_code == 0, result.output
        assert on_disk(path) == LOGIN
        assert b"tk_1" not in path.read_bytes()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    result = run("auth", "login", "unb=u2; _m_h5_tk=a=b_1", "--raw")
    assert result.exit_code == 0, result.output
    assert {r["name"]: r["value"] for r in on_disk(path)} == {"unb": "u2", "_m_h5_tk": "a=b_1"}


@pytest.mark.parametrize(
    "args",
    [
        ["--raw"],  # A missing value must not silently fall back to the browser.
        ["--qr", "--browser", "edge"],
        ["tracknick=only", "--raw"],  # Incomplete login state.
    ],
)
def test_unusable_login_input_keeps_the_existing_login(account, home, args):
    before = (home / "cookies.json").read_bytes()
    assert run("auth", "login", *args).exit_code != 0
    assert (home / "cookies.json").read_bytes() == before


def test_first_use_imports_from_browser_but_never_stores_a_partial_login(home, monkeypatch):
    monkeypatch.delenv("GOOFISH_NO_CHROME_BOOTSTRAP")
    found = [LOGIN[0]]
    monkeypatch.setattr(browser_cookie, "extract_goofish_cookies", lambda browser: ("edge", found))
    with pytest.raises(AuthRequiredError):
        Session.load()
    assert not (home / "cookies.json").exists()
    found += LOGIN[1:]
    assert Session.load().cookie_records == LOGIN
    monkeypatch.setattr(browser_cookie, "extract_goofish_cookies", None)
    assert Session.load().h5_token == "tk"


def test_plaintext_login_from_old_versions_is_encrypted_in_place(home):
    home.mkdir(parents=True)
    path = home / "cookies.json"
    path.write_text(json.dumps({"unb": "u1", "_m_h5_tk": "tk_1"}))
    assert Session.load().unb == "u1"
    assert b"tk_1" not in path.read_bytes()
    assert Session.load().unb == "u1"


def test_stale_browser_snapshot_cannot_overwrite_a_newer_login(home):
    path = home / "cookies.json"
    write_cookies_json(path, {"unb": "first"})
    stale = hashlib.sha256(path.read_bytes()).hexdigest()
    write_cookies_json(path, {"unb": "second"})
    assert not save_cookies_if_unchanged(path, {"unb": "first"}, stale)
    assert not save_cookies_if_unchanged(path, {"unb": "first"}, "")
    assert on_disk(path)[0]["value"] == "second"


def test_interrupted_write_keeps_the_previous_login(account, home, monkeypatch):
    path = home / "cookies.json"
    before = path.read_bytes()

    def disk_full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(local_state.os, "replace", disk_full)
    with pytest.raises(OSError):
        write_cookies_json(path, {"unb": "second"})
    assert path.read_bytes() == before
    assert not [
        p for p in home.iterdir() if p.name.startswith("cookies.json.") and p.suffix != ".lock"
    ]


def test_login_from_another_machine_is_not_treated_as_valid(account, home, monkeypatch):
    monkeypatch.setattr("platform.node", lambda: "another-machine")
    with pytest.raises(AuthRequiredError):
        Session.load()


def test_device_id_is_stable_per_account(account, home):
    assert account.device_id.endswith("-u1")
    assert Session.load().device_id == account.device_id
    write_cookies_json(home / "cookies.json", {"unb": "u2", "_m_h5_tk": "tk_1"})
    assert Session.load().device_id.endswith("-u2")


def test_im_token_is_reused_only_for_the_same_account_and_device(account, gateway):
    api = "mtop.taobao.idlemessage.pc.login.token"
    gateway.on(api, {"accessToken": "t1"}, {"accessToken": "t2"})
    assert [token.get_access_token(account) for _ in range(2)] == ["t1", "t1"]
    account.device_id = "another-device"
    assert token.get_access_token(account) == "t2"
    assert len(gateway.sent(api)) == 2


# ---------- Gateway error classification ----------


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ("RGV587_ERROR::SM", RiskControlError),
        ("FAIL_SYS_USER_VALIDATE::x", RiskControlError),
        ((419, {"ret": ["RGV587_ERROR::SM"]}), RiskControlError),
        ("FAIL_SYS_SESSION_EXPIRED::x", AuthRequiredError),
        ("FAIL_SYS_ILLEGAL_ACCESS::x", AuthRequiredError),
        ("FAIL_SYS_ILLEGAL_REQUEST::x", SignError),
        ("FAIL_BIZ_ITEM_NOT_FOUND::x", NotFoundError),
        ("FAIL_BIZ::NOT SUCCESS", GoofishError),
        ((502, {}), GoofishError),
        ((200, {"data": {}}), GoofishError),
        ((200, {"ret": "SUCCESS::不是列表"}), GoofishError),
        ((200, ["not", "an", "object"]), GoofishError),
    ],
)
def test_gateway_failures_keep_their_meaning(account, gateway, reply, error):
    gateway.on("api", reply)
    with pytest.raises(GoofishError) as caught:
        call(account, "api", {})
    assert type(caught.value) is error


def test_status_reports_an_expired_login_instead_of_crashing(account, gateway):
    gateway.on(
        "mtop.taobao.idlemessage.pc.loginuser.get", {"nick": "n"}, "FAIL_SYS_SESSION_EXPIRED::x"
    )
    assert status()["valid"] is True
    assert status()["valid"] is False


def test_status_output_masks_the_account_identity(account, gateway):
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", {"nick": "display"})

    result = run("auth", "status")

    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["valid"] is True
    for field in ("unb", "tracknick", "nick"):
        assert body[field] == "**REDACTED**"


def test_status_keeps_empty_identity_fields_empty(home, gateway):
    write_cookies_json(home / "cookies.json", {"unb": "u1", "_m_h5_tk": "tk_1"})
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", {})

    result = run("auth", "status")

    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["unb"] == "**REDACTED**"
    assert body["tracknick"] == ""
    assert body["nick"] == ""


def test_status_show_sensitive_prints_the_original_identity(account, gateway):
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", {"nick": "display"})

    result = run("auth", "status", "--show-sensitive")

    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert (body["unb"], body["tracknick"], body["nick"]) == ("u1", "nick", "display")


def test_status_is_read_only_when_the_login_expired(account, home, gateway, browser_login):
    visits = []
    browser_login(lambda: visits.append(1) or FRESH)
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", "FAIL_SYS_SESSION_EXPIRED::x")
    before = (home / "cookies.json").read_bytes()

    result = run("auth", "status")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["valid"] is False
    assert visits == []
    assert (home / "cookies.json").read_bytes() == before


def test_status_refresh_output_masks_the_account_identity(home, gateway, monkeypatch):
    write_cookies_json(home / "cookies.json", LOGIN_WITH_TRACKNICK)

    async def visit(_inject):
        return FRESH

    monkeypatch.setattr(refresh, "_refresh_async", visit)
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", {"nick": "display"})

    result = run("auth", "status", "refresh")

    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["valid"] is True
    assert body["refreshed"] is True
    for field in ("unb", "tracknick", "nick"):
        assert body[field] == "**REDACTED**"


def test_status_refresh_show_sensitive_prints_the_original_identity(home, gateway, monkeypatch):
    write_cookies_json(home / "cookies.json", LOGIN_WITH_TRACKNICK)

    async def visit(_inject):
        return FRESH

    monkeypatch.setattr(refresh, "_refresh_async", visit)
    gateway.on("mtop.taobao.idlemessage.pc.loginuser.get", {"nick": "display"})

    result = run("auth", "status", "refresh", "--show-sensitive")

    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert (body["unb"], body["tracknick"], body["nick"]) == ("u1", "nick", "display")


def test_status_refresh_refreshes_the_login_even_when_auto_refresh_is_disabled(
    home, gateway, monkeypatch
):
    write_cookies_json(home / "cookies.json", LOGIN)
    visits = []

    async def visit(_inject):
        visits.append(1)
        return FRESH

    monkeypatch.setattr(refresh, "_refresh_async", visit)
    api = "mtop.taobao.idlemessage.pc.loginuser.get"
    gateway.on(api, {"nick": "n"})

    result = run("auth", "status", "refresh")

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["valid"] is True
    assert visits == [1]
    assert len(gateway.sent(api)) == 1
    assert {(r["name"], r["value"]) for r in on_disk(home / "cookies.json")} == {
        (r["name"], r["value"]) for r in FRESH
    }


def test_failed_status_refresh_keeps_the_existing_login(account, home, monkeypatch):
    async def visit(_inject):
        return []

    monkeypatch.setattr(refresh, "_refresh_async", visit)
    before = (home / "cookies.json").read_bytes()

    result = run("auth", "status", "refresh")

    assert result.exit_code == 77
    assert (home / "cookies.json").read_bytes() == before


def test_status_refresh_fails_before_any_request_when_no_browser(account, gateway, monkeypatch):
    def no_browser():
        raise BrowserNotFoundError("no browser on this host")

    monkeypatch.setattr(refresh, "require_browser", no_browser)

    async def visit(_inject):
        raise AssertionError("refresh must not open a page")

    monkeypatch.setattr(refresh, "_refresh_async", visit)

    result = run("auth", "status", "refresh")

    assert result.exit_code == 77
    assert gateway.calls == []


def test_list_commands_exposes_the_status_refresh_subcommand():
    result = run("list-commands")
    assert result.exit_code == 0, result.output
    commands = {row["command"] for row in json.loads(result.stdout)}
    assert "gf auth status refresh" in commands


# ---------- Automatic refresh ----------


@pytest.fixture
def browser_login(monkeypatch):
    """Enable automatic refresh and choose what the browser returns."""
    monkeypatch.delenv("GOOFISH_AUTO_REFRESH_TOKEN")

    def install(result):
        async def visit(_inject):
            if isinstance(result, Exception):
                raise result
            return result() if callable(result) else result

        monkeypatch.setattr(refresh, "_refresh_async", visit)

    return install


FRESH = [{**r, "value": f"new_{r['value']}" if r["name"] != "unb" else "u1"} for r in LOGIN]


@pytest.mark.parametrize("code", ["FAIL_SYS_SESSION_EXPIRED::x", "FAIL_SYS_TOKEN_EXOIRED::x"])
def test_expired_login_is_refreshed_once_and_the_request_retried(
    home, gateway, browser_login, code
):
    keep = {"name": "keep", "value": "1", "domain": ".goofish.com", "path": "/"}
    write_cookies_json(home / "cookies.json", [*LOGIN, keep])
    gateway.on("api", code, {"done": 1})
    browser_login(FRESH)
    # The gateway fake verifies the signature with the new token, so a leftover
    # or duplicate cookie fails here.
    assert call(Session.load(), "api", {})["data"] == {"done": 1}
    assert {(r["name"], r["value"]) for r in on_disk(home / "cookies.json")} == {
        (r["name"], r["value"]) for r in [*FRESH, keep]
    }


@pytest.mark.parametrize(
    "result",
    [
        [r for r in FRESH if r["name"] != "cookie2"],  # A missing session cookie means no login.
        [],
        RuntimeError("chrome not installed"),
    ],
)
def test_failed_refresh_reports_the_original_error_and_keeps_the_login(
    account, home, gateway, browser_login, result
):
    before = (home / "cookies.json").read_bytes()
    gateway.on("api", "FAIL_SYS_SESSION_EXPIRED::original")
    browser_login(result)
    with pytest.raises(AuthRequiredError, match="original"):
        call(account, "api", {})
    assert len(gateway.calls) == 1
    assert (home / "cookies.json").read_bytes() == before


def test_refresh_without_a_display_explains_how_to_recover(account, gateway, browser_login):
    gateway.on("api", "FAIL_SYS_SESSION_EXPIRED::x")
    browser_login(BrowserDisplayError("请安装 xvfb"))
    with pytest.raises(AuthRequiredError, match="xvfb"):
        call(account, "api", {})


def test_login_replaced_during_refresh_wins(account, home, gateway, browser_login):
    winner = [{**r, "value": "u1" if r["name"] == "unb" else "winner_1"} for r in LOGIN]

    def meanwhile():
        write_cookies_json(home / "cookies.json", winner)
        return FRESH

    gateway.on("api", "FAIL_SYS_SESSION_EXPIRED::x", {})
    browser_login(meanwhile)
    call(account, "api", {})
    assert on_disk(home / "cookies.json") == winner
    assert account.h5_token == "winner"


def test_risk_rejection_is_not_retried_through_a_refresh(account, gateway, browser_login):
    gateway.on("api", "FAIL_SYS_ILLEGAL_ACCESS::x")
    visits = []
    browser_login(lambda: visits.append(1) or FRESH)
    with pytest.raises(AuthRequiredError):
        call(account, "api", {})
    assert not visits and len(gateway.calls) == 1


def test_external_snapshot_requires_a_complete_login(home):
    path = home / "cookies.json"
    with pytest.raises(AuthRequiredError):
        session_mod.read_cookie_snapshot(path)
    write_cookies_json(path, {"unb": "u1"})
    with pytest.raises(AuthRequiredError):
        session_mod.read_cookie_snapshot(path)
    write_cookies_json(path, LOGIN)
    records, digest = session_mod.read_cookie_snapshot(path)
    assert records == LOGIN and digest == hashlib.sha256(path.read_bytes()).hexdigest()
