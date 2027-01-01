"""Run gf commands against an external browser over CDP."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Annotated

import typer

from gf.core.browser import BROWSER_ENDPOINT_ENV, BROWSER_ENV, browser_mode
from gf.core.errors import GoofishError
from gf.core.external_browser import probe, resolve_endpoint
from gf.core.output import Format, render
from gf.core.qr_login import resolve_qr_timeout

app = typer.Typer(
    help="External browser over CDP: reuse its pages and login state.",
    no_args_is_help=True,
)


def _fail(message: str, code: int = 1) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(code)


def _address(ctx: typer.Context, cdp: str | None) -> str:
    """Reject an invalid browser mode, then resolve the CDP address.

    The address comes from the flag, the group flag, or the environment.
    """
    try:
        browser_mode()
        endpoint = resolve_endpoint(cdp or ctx.obj)
    except GoofishError as exc:
        _fail(str(exc), exc.exit_code)
        raise
    return endpoint


def _env(address: str) -> dict[str, str]:
    """Force the child into external mode and give it the resolved endpoint."""
    return {**os.environ, BROWSER_ENV: "external", BROWSER_ENDPOINT_ENV: address}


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
        str | None,
        typer.Option(
            "--cdp",
            help="CDP address in host:port form; overrides GOOFISH_BROWSER_EXTERNAL_CDP",
        ),
    ] = None,
):
    """Select the CDP address used by every subcommand."""
    ctx.obj = cdp


@app.command()
def status(
    ctx: typer.Context,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
    fmt: Annotated[Format, _format_option()] = Format.JSON,
):
    """Print whether the CDP endpoint is reachable."""
    address = _address(ctx, cdp)
    render(
        probe(address),
        fmt=fmt,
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
    """Run a normal gf command with the external browser."""
    if not ctx.args or ctx.args[0] == "external":
        _fail("Provide a normal business command, for example gf external run auth status.", 2)
    address = _address(ctx, cdp)
    result = _spawn(address, list(ctx.args))
    raise typer.Exit(result.returncode)


@app.command()
def login(
    ctx: typer.Context,
    timeout: Annotated[
        int | None,
        typer.Option(
            min=30,
            max=3600,
            help="QR code timeout in seconds; overrides GOOFISH_QR_TIMEOUT",
        ),
    ] = None,
    cdp: Annotated[
        str | None, typer.Option("--cdp", help="Override the group-level CDP address")
    ] = None,
    fmt: Annotated[Format, _format_option()] = Format.JSON,
):
    """Log in with a QR code in the external browser."""
    address = _address(ctx, cdp)
    wait = resolve_qr_timeout(timeout, default=600)
    typer.echo(
        "Scan the QR code with the Goofish app in the external browser and confirm.", err=True
    )
    result = _spawn(
        address,
        ["auth", "login", "--qr", "--qr-timeout", str(wait), "--format", "json"],
        text=True,
        capture_output=True,
    )
    if result.returncode:
        _fail("External QR login did not finish. Re-run gf external login.", result.returncode)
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
            "Check the login in the external browser.",
            77,
        )
    typer.echo("External login succeeded; the account API confirmed it.", err=True)
    render(
        {"endpoint": resolve_endpoint(address), "valid": True},
        fmt=fmt,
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
    fmt: Annotated[Format, _format_option()] = Format.JSON,
):
    """Keep the current detail page open for manual verification in the external browser."""
    if not item_id.isdigit():
        _fail("Item ID must be a number.", 2)
    address = _address(ctx, cdp)
    typer.echo("Complete platform verification in the external browser.", err=True)
    result = _spawn(address, [item_id, "--timeout", str(timeout)], module="gf.external.interactive")
    if result.returncode:
        raise typer.Exit(result.returncode)
    render(
        {"endpoint": resolve_endpoint(address), "item_id": item_id, "verified": True},
        fmt=fmt,
        columns=["endpoint", "item_id", "verified"],
    )
