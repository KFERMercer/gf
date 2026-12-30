"""Render command output as json, yaml, table, md, or csv.

Table format degrades to json when stdout is not a TTY.
"""

from __future__ import annotations

import csv
import io
import json
import sys
from enum import StrEnum
from typing import Any

import yaml
from rich.console import Console
from rich.table import Table
from rich.text import Text


class Format(StrEnum):
    """Output formats accepted by `--format`."""

    JSON = "json"
    YAML = "yaml"
    TABLE = "table"
    MD = "md"
    CSV = "csv"


# Preferred wrapper keys for common multi-row payloads.
_WELL_KNOWN_WRAPPER_KEYS = (
    "items",
    "sessions",
    "messages",
    "records",
    "results",
    "rows",
    "data",
    "list",
)


def _is_dict_list(val: Any) -> bool:
    """Return whether val is a list of dicts, including the empty list."""
    return isinstance(val, list) and (not val or all(isinstance(x, dict) for x in val))


def _extract_dict_rows(
    data: dict[str, Any], columns: list[str] | None = None
) -> list[dict[str, Any]] | None:
    """Extract rows from a dict, or return None when the dict is a single entity."""
    col_set = set(columns or [])

    candidates: dict[str, list[dict[str, Any]]] = {}
    for k, v in data.items():
        if _is_dict_list(v):
            candidates[k] = v

    if not candidates:
        return None

    # With columns, score candidates by how many columns they match, compared with the root dict.
    if col_set:
        data_match = len(set(data.keys()) & col_set)
        best_key: str | None = None
        best_score = data_match

        for k, cand in candidates.items():
            if cand:
                cand_keys = set(cand[0].keys())
                score = len(cand_keys & col_set)
            else:
                score = 1 if k in _WELL_KNOWN_WRAPPER_KEYS else 0

            if score > best_score:
                best_score = score
                best_key = k

        if best_key is not None:
            return candidates[best_key]

        if data_match > 0:
            return None

    # Without columns, or on a tie, prefer the well-known wrapper keys.
    for key in _WELL_KNOWN_WRAPPER_KEYS:
        if key in candidates:
            return candidates[key]

    # A single list[dict] field is treated as the row source.
    if len(candidates) == 1:
        return next(iter(candidates.values()))

    return None


def _as_rows(data: Any, columns: list[str] | None = None) -> tuple[list[str], list[dict[str, Any]]]:
    if isinstance(data, dict):
        wrapped = _extract_dict_rows(data, columns=columns)
        if wrapped is not None:
            data = wrapped
        else:
            return list(data.keys()), [data]

    if isinstance(data, list) and data and isinstance(data[0], dict):
        cols: list[str] = []
        for item in data:
            for k in item:
                if k not in cols:
                    cols.append(k)
        return cols, data
    return columns or [], []


def _markdown_cell(value: Any) -> str:
    """Escape markdown table delimiters and keep newlines inside the cell on one line."""
    text = str(value).replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def effective_format(fmt: Format) -> Format:
    """Return `fmt`, or json when table output has no terminal to render to."""
    return Format.JSON if fmt is Format.TABLE and not sys.stdout.isatty() else fmt


def render(data: Any, fmt: Format = Format.JSON, columns: list[str] | None = None) -> None:
    """Print `data` in the effective format to stdout.

    A dry-run payload and non-row data fall back to json. `columns` overrides the columns
    derived from the data.
    """
    fmt = effective_format(fmt)
    if (
        fmt is Format.TABLE
        and isinstance(data, dict)
        and data.get("dry_run") is True
        and ("itemLabelExtList" in data or "would_overwrite" in data)
    ):
        fmt = Format.JSON

    if fmt is Format.JSON:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return

    if fmt is Format.YAML:
        print(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))
        return

    cols, rows = _as_rows(data, columns=columns)
    if columns:
        cols = columns
    if not rows:
        # Scalar or empty data falls back to JSON.
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return

    if fmt is Format.TABLE:
        console = Console()
        table = Table(show_header=True, header_style="bold cyan")
        for c in cols:
            table.add_column(Text(str(c)))
        for row in rows:
            table.add_row(*[Text(str(row.get(c, ""))) for c in cols])
        console.print(table)
        return

    if fmt is Format.MD:
        print("| " + " | ".join(_markdown_cell(c) for c in cols) + " |")
        print("| " + " | ".join("---" for _ in cols) + " |")
        for row in rows:
            print("| " + " | ".join(_markdown_cell(row.get(c, "")) for c in cols) + " |")
        return

    if fmt is Format.CSV:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in cols})
        sys.stdout.write(buf.getvalue())
        return
