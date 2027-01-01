"""Typer entry point: scan the registry, group commands by namespace, and inject --format."""

from __future__ import annotations

import sys
from collections import defaultdict
from typing import Annotated

import typer
from loguru import logger
from typer.core import TyperCommand

from gf.core import GoofishError, iter_commands
from gf.core.browser import browser_mode
from gf.core.errors import PartialResultError, format_error
from gf.core.output import Format, render
from gf.core.registry import Command, discover
from gf.external.cli import app as external_app

app = typer.Typer(
    name="gf",
    help="Goofish CLI: structured commands for automating Goofish operations.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(external_app, name="external")


def _exit_with_error(exc: GoofishError) -> None:
    typer.secho(f"[{type(exc).__name__}] {format_error(exc)}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=exc.exit_code) from exc


def _require_valid_browser_mode() -> None:
    """Reject an unknown GOOFISH_BROWSER before a command runs."""
    try:
        browser_mode()
    except GoofishError as exc:
        _exit_with_error(exc)


class _ItemUpdateCommand(TyperCommand):
    """Expand the paths that follow --images into repeated Typer options."""

    def parse_args(self, ctx, args):
        expanded = []
        in_images = False
        for arg in args:
            if arg == "--images":
                in_images = True
                expanded.append(arg)
            elif arg.startswith("-"):
                in_images = False
                expanded.append(arg)
            elif in_images:
                if expanded[-1] != "--images":
                    expanded.append("--images")
                expanded.append(arg)
            else:
                expanded.append(arg)
        return super().parse_args(ctx, expanded)


def _wrap(cmd: Command):
    """Wrap a registry function as a Typer callback with --format, rendering, and error handling."""
    # Reuse the command signature and add --format to it.
    import functools
    import inspect

    # Resolve postponed annotations so Typer can honor Annotated metadata such
    # as the optional positional source used by `auth login`.
    sig = inspect.signature(cmd.func, eval_str=True)
    params = []
    for param in sig.parameters.values():
        if param.name in cmd.arguments:
            param = param.replace(annotation=Annotated[param.annotation, typer.Argument()])
        params.append(param)
    sig = sig.replace(parameters=params)

    @functools.wraps(cmd.func)
    def wrapper(**kwargs):
        fmt = Format(kwargs.pop("format"))
        _require_valid_browser_mode()
        try:
            result = cmd.func(**kwargs)
        except PartialResultError as e:
            render(e.data, fmt=fmt, columns=cmd.columns or None)
            typer.secho(
                f"[{e.error.get('error_type', 'PartialResultError')}] {e}",
                fg=typer.colors.RED,
                err=True,
            )
            raise typer.Exit(code=e.exit_code) from e
        except GoofishError as e:
            _exit_with_error(e)
        except Exception as e:
            typer.secho(f"[Error] {e}", fg=typer.colors.RED, err=True)
            logger.exception(e)
            raise typer.Exit(code=1) from e
        render(result, fmt=fmt, columns=cmd.columns or None)

    new_params = list(sig.parameters.values()) + [
        inspect.Parameter(
            "format",
            kind=inspect.Parameter.KEYWORD_ONLY,
            default=Format.JSON.value,
            annotation=str,
        )
    ]
    wrapper.__signature__ = sig.replace(parameters=new_params)  # type: ignore[attr-defined]
    # Typer reads __annotations__ first. functools.wraps copies the original
    # annotations, which lack the Argument marker added above.
    wrapper.__annotations__ = {p.name: p.annotation for p in new_params}
    return wrapper


def _add_command(parent: typer.Typer, cmd: Command) -> None:
    cls = _ItemUpdateCommand if (cmd.namespace, cmd.name) == ("item", "update") else None
    parent.command(name=cmd.name, help=cmd.description, cls=cls)(_wrap(cmd))


def build_app() -> typer.Typer:
    """Discover commands and build the Typer app, grouped by namespace."""
    discover()

    by_ns: dict[str, list[Command]] = defaultdict(list)
    for cmd in iter_commands():
        by_ns[cmd.namespace].append(cmd)

    for ns, cmds in by_ns.items():
        sub = typer.Typer(
            name=ns,
            help=f"{ns} subcommands ({len(cmds)} total)",
            no_args_is_help=True,
            add_completion=False,
        )
        for cmd in cmds:
            _add_command(sub, cmd)
        app.add_typer(sub, name=ns)

    return app


@app.command(name="version")
def version_cmd():
    """Print the version number."""
    _require_valid_browser_mode()
    from gf import __version__

    print(f"gfsk {__version__}")


@app.command(name="list-commands")
def list_commands(format: str = Format.JSON.value):
    """List every registered command. Meant for debugging."""
    _require_valid_browser_mode()
    discover()
    rows = [
        {
            "command": f"gf {c.namespace} {c.name}",
            "description": c.description,
            "strategy": c.strategy.value,
            "write": c.write,
        }
        for c in iter_commands()
    ]
    render(rows, fmt=Format(format), columns=["command", "description", "strategy", "write"])


# Build at import time because the Typer script entry point needs a top-level app.
build_app()


if __name__ == "__main__":
    sys.exit(app())
