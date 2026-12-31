"""Run gf commands against a remote CDP browser."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Annotated

import typer

from gf.core.errors import GoofishError
from gf.core.remote_browser import DEFAULT_ENDPOINT, probe, resolve_endpoint

app = typer.Typer(
    help="远程 CDP 浏览器：指定地址后复用已有浏览器的页面和登录态。",
    no_args_is_help=True,
)


def _fail(message: str, code: int = 1) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(code)


def _address(ctx: typer.Context, cdp: str | None) -> str:
    value = (cdp or ctx.obj or DEFAULT_ENDPOINT).strip() or DEFAULT_ENDPOINT
    try:
        resolve_endpoint(value)
    except GoofishError as exc:
        _fail(str(exc), exc.exit_code)
    return value


def _env(address: str) -> dict[str, str]:
    return {**os.environ, "GOOFISH_BROWSER": f"remote:{address}"}


def _spawn(address: str, args: list[str], *, module: str = "gf.cli", **kwargs):
    command = [sys.executable, "-m", module, *args]
    return subprocess.run(command, env=_env(address), check=False, **kwargs)


@app.callback()
def main(
    ctx: typer.Context,
    cdp: Annotated[
        str, typer.Option("--cdp", help="远程 CDP 地址，格式 主机:端口，默认 127.0.0.1:9222")
    ] = DEFAULT_ENDPOINT,
):
    """Select the CDP address used by every remote subcommand."""
    ctx.obj = cdp


@app.command()
def status(
    ctx: typer.Context,
    cdp: Annotated[str | None, typer.Option("--cdp", help="覆盖组级 CDP 地址")] = None,
):
    """Print whether the remote CDP endpoint is reachable."""
    address = _address(ctx, cdp)
    typer.echo(json.dumps(probe(address), ensure_ascii=False))


@app.command(
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "help_option_names": [],
    }
)
def run(
    ctx: typer.Context,
    cdp: Annotated[str | None, typer.Option("--cdp", help="覆盖组级 CDP 地址")] = None,
):
    """Run a normal gf command with the remote browser."""
    if not ctx.args or ctx.args[0] == "remote":
        _fail("请提供普通业务命令，例如 gf remote run auth status。", 2)
    address = _address(ctx, cdp)
    result = _spawn(address, list(ctx.args))
    raise typer.Exit(result.returncode)


@app.command()
def login(
    ctx: typer.Context,
    timeout: Annotated[int, typer.Option(min=30, max=3600, help="扫码超时秒数")] = 600,
    cdp: Annotated[str | None, typer.Option("--cdp", help="覆盖组级 CDP 地址")] = None,
):
    """Log in with a QR code in the remote browser."""
    address = _address(ctx, cdp)
    typer.echo("请在远程浏览器里用闲鱼 App 扫码并确认。", err=True)
    result = _spawn(
        address,
        ["auth", "login", "--qr", "--qr-timeout", str(timeout), "--format", "json"],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        _fail("远程扫码登录未完成；可重新执行 gf remote login。", result.returncode)
    checked = _spawn(
        address, ["auth", "status", "--format", "json"], text=True, capture_output=True
    )
    try:
        valid = checked.returncode == 0 and json.loads(checked.stdout).get("valid") is True
    except (ValueError, AttributeError):
        valid = False
    if not valid:
        _fail("扫码数据已保存，但账号接口尚未确认有效；请在远程浏览器里检查登录。", 77)
    typer.echo("远程登录成功，账号接口已确认有效。")


@app.command()
def browse(
    ctx: typer.Context,
    item_id: Annotated[str, typer.Option("--item-id", help="需要人工验证的商品 ID")],
    timeout: Annotated[int, typer.Option(min=30, max=3600)] = 900,
    cdp: Annotated[str | None, typer.Option("--cdp", help="覆盖组级 CDP 地址")] = None,
):
    """Keep the current detail page open for manual verification in the remote browser."""
    if not item_id.isdigit():
        _fail("商品 ID 必须为数字。", 2)
    address = _address(ctx, cdp)
    typer.echo("请在远程浏览器里完成平台验证。", err=True)
    result = _spawn(address, [item_id, "--timeout", str(timeout)], module="gf.remote.interactive")
    raise typer.Exit(result.returncode)
