"""The output and error contract, checked through the public rendering entry point."""

from __future__ import annotations

import json

import pytest

from gf.core import output
from gf.core.output import Format, render


@pytest.fixture
def printed(capsys, monkeypatch):
    # Under pytest, stdout is not a terminal, so the default downgrades tables
    # to JSON.
    monkeypatch.setattr(output, "effective_format", lambda fmt: fmt)

    def run(data, fmt, columns=None):
        render(data, fmt, columns)
        return capsys.readouterr().out

    return run


@pytest.mark.parametrize("text", ["[nikon] 50mm", "尼康[/b]镜头", "快门 :key: 正常"])
def test_table_prints_seller_text_literally(printed, text):
    assert printed([{text: text}], Format.TABLE).count(text) == 2


def test_markdown_cells_survive_pipes_and_line_breaks(printed):
    assert printed(
        [{"款式|颜色": "镜头 | 近新\r\n可试机\r带盒\n无票"}, {"款式|颜色": r"A\|B"}], Format.MD
    ).splitlines() == [
        r"| 款式\|颜色 |",
        "| --- |",
        r"| 镜头 \| 近新<br>可试机<br>带盒<br>无票 |",
        r"| A\\\|B |",
    ]


@pytest.mark.parametrize(
    ("data", "columns", "rows"),
    [
        ({"items": [{"id": "a"}, {"id": "b"}], "total": 2}, ["id"], ["a", "b"]),
        ({"orders": [{"id": "a"}], "id_count": 1}, ["id"], ["a"]),
        ({"sessions": [{"id": "a"}], "has_more": False}, None, ["a"]),
        ([{"id": "a"}, {"id": "b"}], None, ["a", "b"]),
        ({"id": "a", "all": [{"id": "x"}, {"id": "y"}]}, ["id"], ["a"]),
    ],
)
def test_lists_print_one_row_per_record(printed, data, columns, rows):
    assert printed(data, Format.CSV, columns).split() == ["id", *rows]


def test_dry_run_preview_is_never_cut_down_to_a_table(printed):
    preview = {"dry_run": True, "would_overwrite": {"title": "新标题"}}
    assert json.loads(printed(preview, Format.TABLE, ["item_id"])) == preview


def test_piped_output_is_json(capsys):
    render({"items": [], "total": 0}, Format.TABLE, ["id"])
    assert json.loads(capsys.readouterr().out) == {"items": [], "total": 0}
