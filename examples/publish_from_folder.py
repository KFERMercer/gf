"""Publish in bulk: one directory is one item.

Layout:
    listings/
      item-001/
        meta.json      -> {"title": "...", "desc": "...", "price": 999}
        1.png
        2.png
      item-002/
        ...

The price in meta.json is in yuan. The script publishes folders in directory
order and waits 65 seconds between items, which covers the token bucket budget
of one write per minute.

Usage:
    python examples/publish_from_folder.py listings/

Import the login state first with `gf auth login <cookies.json>`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


def publish_one(folder: Path) -> None:
    """Publish one item folder through `gf item publish`.

    `meta.json` supplies the title, description, and yuan price. PNG images come
    before JPG images, each group sorted by name.
    """
    meta_path = folder / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"{folder} 缺 meta.json")

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    images = sorted(p for p in folder.glob("*.png")) + sorted(folder.glob("*.jpg"))
    if not images:
        raise FileNotFoundError(f"{folder} 没有图片")

    cmd = [
        "gf",
        "item",
        "publish",
        "--title",
        meta["title"],
        "--desc",
        meta["desc"],
        "--price",
        str(meta["price"]),
        "--images",
        ",".join(str(p) for p in images),
        "--format",
        "json",
    ]
    print(f"[pub] {folder.name} → {meta['title']}")
    out = subprocess.check_output(cmd)
    print(out.decode(), end="")


def main() -> None:
    """Publish every subdirectory of the given root in name order.

    Sleeps 65 seconds between items to stay inside the one write per minute
    token bucket budget.
    """
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    root = Path(sys.argv[1])
    folders = sorted(p for p in root.iterdir() if p.is_dir())
    if not folders:
        print(f"{root} 下没有子目录")
        sys.exit(1)

    for i, folder in enumerate(folders):
        if i > 0:
            time.sleep(65)  # Token bucket budget is one write per minute, plus slack.
        publish_one(folder)


if __name__ == "__main__":
    main()
