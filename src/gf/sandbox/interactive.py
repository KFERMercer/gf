"""Hand platform verification to the user and watch the sandbox page for a real success response."""

from __future__ import annotations

import argparse
import asyncio
import sys
from urllib.parse import parse_qs, urlsplit

from gf.core.browser import goofish_page
from gf.core.errors import GoofishError
from gf.core.item_page import ItemResponse


async def verify_item(item_id: str, timeout: int) -> None:
    """Wait in the sandbox browser until the platform accepts the target item.

    Open the item page when the page does not already show it, print the prompt that asks
    the user to finish the platform verification, and watch for a successful detail
    response. Never solve the challenge or retry by itself.
    """
    async with goofish_page() as page:
        observer = ItemResponse(page, item_id)
        try:
            current = urlsplit(page.url)
            if (
                current.hostname != "www.goofish.com"
                or current.path != "/item"
                or parse_qs(current.query).get("id") != [item_id]
            ):
                await page.goto(
                    f"https://www.goofish.com/item?id={item_id}", wait_until="domcontentloaded"
                )
            print(
                "请在沙箱内完成平台验证；若页面已显示商品，可手动刷新一次。不会自动解题或重试。",
                flush=True,
            )
            await observer.wait(timeout, allow_verification=True)
            print("已收到目标商品的成功详情响应，验证状态保留在当前沙箱浏览器。", flush=True)
        finally:
            await observer.close()


def main() -> None:
    """Run `verify_item` for the item ID and timeout given on the command line."""
    parser = argparse.ArgumentParser()
    parser.add_argument("item_id")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    if not args.item_id.isdigit() or not 30 <= args.timeout <= 3600:
        parser.error("商品 ID 或超时无效")
    try:
        asyncio.run(verify_item(args.item_id, args.timeout))
    except GoofishError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(exc.exit_code) from exc


if __name__ == "__main__":
    main()
