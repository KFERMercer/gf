"""Delist an item via com.taobao.idle.item.delete v1.1 (a write operation)."""

from gf.core import Session, Strategy, command
from gf.core.mtop import call
from gf.core.write_operation import write_operation


@command(
    namespace="item",
    name="delete",
    description=(
        "Take down or delete an item (write operation, guarded by rate limits and "
        "risk control)"
    ),
    strategy=Strategy.COOKIE,
    columns=["item_id", "ok", "message"],
    write=True,
)
def delete(item_id: str) -> dict[str, object]:
    """Delist an item through `com.taobao.idle.item.delete` v1.1.

    Runs under the `item.write` budget. `ok` is true only when a `ret` line contains
    `SUCCESS`.
    """
    session = Session.load()
    with write_operation(session, "item.write"):
        raw = call(
            session,
            api="com.taobao.idle.item.delete",
            data={"itemId": str(item_id)},
            version="1.1",
            spm_cnt="a21ybx.item.0.0",
        )
    ret = raw.get("ret") or []
    return {
        "item_id": str(item_id),
        "ok": any("SUCCESS" in r for r in ret),
        "message": " | ".join(ret),
    }
