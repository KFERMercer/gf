"""Typer entry point: scan the registry, group commands by namespace, and inject --format."""

from __future__ import annotations

import sys
from collections import defaultdict
from typing import Annotated

import typer
from loguru import logger
from typer.core import TyperCommand

from gf.core import GoofishError, iter_commands
from gf.core.errors import PartialResultError
from gf.core.output import Format, effective_format, render
from gf.core.registry import Command, discover
from gf.remote.cli import app as remote_app

app = typer.Typer(
    name="gf",
    help="Goofish CLI: structured commands for automating Goofish operations.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(remote_app, name="remote")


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


def _format_option() -> typer.Option:
    return typer.Option(
        Format.TABLE.value,
        "--format",
        "-f",
        help="Output format: json/yaml/table/md/csv",
    )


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
        fmt = effective_format(Format(kwargs.pop("format")))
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
            typer.secho(f"[{type(e).__name__}] {e}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=e.exit_code) from e
        except Exception as e:
            typer.secho(f"[Error] {e}", fg=typer.colors.RED, err=True)
            logger.exception(e)
            raise typer.Exit(code=1) from e
        render(result, fmt=fmt, columns=cmd.columns or None)

    new_params = list(sig.parameters.values()) + [
        inspect.Parameter(
            "format",
            kind=inspect.Parameter.KEYWORD_ONLY,
            default=Format.TABLE.value,
            annotation=str,
        )
    ]
    wrapper.__signature__ = sig.replace(parameters=new_params)  # type: ignore[attr-defined]
    # Typer reads __annotations__ first. functools.wraps copies the original
    # annotations, which lack the Argument marker added above.
    wrapper.__annotations__ = {p.name: p.annotation for p in new_params}
    return wrapper


def build_app() -> typer.Typer:
    """Discover commands and build the Typer app, grouped by namespace."""
    discover()
    subs: dict[str, typer.Typer] = defaultdict(lambda: typer.Typer(no_args_is_help=True))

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
            cls = _ItemUpdateCommand if (cmd.namespace, cmd.name) == ("item", "update") else None
            sub.command(name=cmd.name, help=cmd.description, cls=cls)(_wrap(cmd))
        subs[ns] = sub
        app.add_typer(sub, name=ns)

    return app


@app.command(name="version")
def version_cmd():
    """Print the version number."""
    from gf import __version__

    print(f"gf-cli {__version__}")


@app.command(name="list-commands")
def list_commands(format: str = Format.TABLE.value):
    """List every registered command. Meant for debugging."""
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
