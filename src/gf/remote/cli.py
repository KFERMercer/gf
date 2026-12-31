"""Run gf commands against a remote CDP browser."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Annotated

import typer

from gf.core.errors import GoofishError
from gf.core.output import Format, effective_format, render
from gf.core.remote_browser import DEFAULT_ENDPOINT, probe, resolve_endpoint

app = typer.Typer(
    help="Remote CDP browser: reuse the pages and login state of a running browser.",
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


def _format_option() -> typer.Option:
    return typer.Option(
        "--format",
        "-f",
        help="Output format: json/yaml/table/md/csv",
    )


@app.callback()
def main(
    ctx: typer.Context,
    cdp: Annotated[
        str,
        typer.Option(
            "--cdp", help="Remote CDP address in host:port form (default 127.0.0.1:9222)"
        ),
    ] = DEFAULT_ENDPOINT,
):
    """Select the CDP address used by every remote subcommand."""
    ctx.obj = cdp


@app.command()
def status(
    ctx: typer.Context,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
    fmt: Annotated[Format, _format_option()] = Format.TABLE,
):
    """Print whether the remote CDP endpoint is reachable."""
    address = _address(ctx, cdp)
    render(
        probe(address),
        fmt=effective_format(fmt),
        columns=["endpoint", "ready", "browser"],
    )


@app.command(
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
        "help_option_names": [],
    }
)
def run(
    ctx: typer.Context,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
):
    """Run a normal gf command with the remote browser."""
    if not ctx.args or ctx.args[0] == "remote":
        _fail("Provide a normal business command, for example gf remote run auth status.", 2)
    address = _address(ctx, cdp)
    result = _spawn(address, list(ctx.args))
    raise typer.Exit(result.returncode)


@app.command()
def login(
    ctx: typer.Context,
    timeout: Annotated[
        int, typer.Option(min=30, max=3600, help="QR code timeout in seconds")
    ] = 600,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
    fmt: Annotated[Format, _format_option()] = Format.TABLE,
):
    """Log in with a QR code in the remote browser."""
    address = _address(ctx, cdp)
    typer.echo("Scan the QR code with the Goofish app in the remote browser and confirm.", err=True)
    result = _spawn(
        address,
        ["auth", "login", "--qr", "--qr-timeout", str(timeout), "--format", "json"],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        _fail("Remote QR login did not finish. Re-run gf remote login.", result.returncode)
    checked = _spawn(
        address, ["auth", "status", "--format", "json"], text=True, capture_output=True
    )
    try:
        valid = checked.returncode == 0 and json.loads(checked.stdout).get("valid") is True
    except (ValueError, AttributeError):
        valid = False
    if not valid:
        _fail(
            "QR login data was saved, but the account API has not confirmed it. "
            "Check the login in the remote browser.",
            77,
        )
    typer.echo("Remote login succeeded; the account API confirmed it.", err=True)
    render(
        {"endpoint": resolve_endpoint(address), "valid": True},
        fmt=effective_format(fmt),
        columns=["endpoint", "valid"],
    )


@app.command()
def browse(
    ctx: typer.Context,
    item_id: Annotated[
        str, typer.Option("--item-id", help="Item ID that needs manual verification")
    ],
    timeout: Annotated[int, typer.Option(min=30, max=3600)] = 900,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
    fmt: Annotated[Format, _format_option()] = Format.TABLE,
):
    """Keep the current detail page open for manual verification in the remote browser."""
    if not item_id.isdigit():
        _fail("Item ID must be a number.", 2)
    address = _address(ctx, cdp)
    typer.echo("Complete platform verification in the remote browser.", err=True)
    result = _spawn(address, [item_id, "--timeout", str(timeout)], module="gf.remote.interactive")
    if result.returncode:
        raise typer.Exit(result.returncode)
    render(
        {"endpoint": resolve_endpoint(address), "item_id": item_id, "verified": True},
        fmt=effective_format(fmt),
        columns=["endpoint", "item_id", "verified"],
    )
