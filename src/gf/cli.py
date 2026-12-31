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
            default=Format.JSON.value,
            annotation=str,
        )
    ]
    wrapper.__signature__ = sig.replace(parameters=new_params)  # type: ignore[attr-defined]
    # Typer reads __annotations__ first. functools.wraps copies the original
    # annotations, which lack the Argument marker added above.
    wrapper.__annotations__ = {p.name: p.annotation for p in new_params}
    return wrapper


def _wrap_group(cmd: Command):
    """Wrap a command that also has subcommands: run it only without a subcommand."""
    import functools
    import inspect

    run_command = _wrap(cmd)

    @functools.wraps(run_command)
    def callback(ctx: typer.Context, **kwargs):
        if ctx.invoked_subcommand is not None:
            return
        run_command(**kwargs)

    signature = inspect.signature(run_command)
    params = [
        inspect.Parameter(
            "ctx", inspect.Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context
        ),
        *signature.parameters.values(),
    ]
    callback.__signature__ = signature.replace(parameters=params)  # type: ignore[attr-defined]
    callback.__annotations__ = {p.name: p.annotation for p in params}
    return callback


class _CommandNode:
    """One CLI path segment: a leaf command, a group, or both."""

    def __init__(self) -> None:
        self.command: Command | None = None
        self.children: dict[str, _CommandNode] = {}


def _add_command(parent: typer.Typer, name: str, cmd: Command) -> None:
    cls = _ItemUpdateCommand if (cmd.namespace, cmd.name) == ("item", "update") else None
    parent.command(name=name, help=cmd.description, cls=cls)(_wrap(cmd))


def _add_node(parent: typer.Typer, name: str, node: _CommandNode) -> None:
    if node.command is not None and not node.children:
        _add_command(parent, name, node.command)
        return
    nested = typer.Typer(
        name=name,
        help=node.command.description if node.command is not None else None,
        no_args_is_help=node.command is None,
        invoke_without_command=node.command is not None,
        add_completion=False,
    )
    if node.command is not None:
        nested.callback()(_wrap_group(node.command))
    for child_name, child in node.children.items():
        _add_node(nested, child_name, child)
    parent.add_typer(nested, name=name)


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
        root = _CommandNode()
        for cmd in cmds:
            node = root
            for part in cmd.name.split():
                node = node.children.setdefault(part, _CommandNode())
            node.command = cmd
        for name, node in root.children.items():
            _add_node(sub, name, node)
        subs[ns] = sub
        app.add_typer(sub, name=ns)

    return app


@app.command(name="version")
def version_cmd():
    """Print the version number."""
    from gf import __version__

    print(f"gf-cli {__version__}")


@app.command(name="list-commands")
def list_commands(format: str = Format.JSON.value):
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
