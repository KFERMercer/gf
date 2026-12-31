"""Get the account's default publish location.

Calls mtop.taobao.idle.local.poi.get v1.0.
"""

from typing import Any

from gf.core import Session, Strategy, command
from gf.core.mtop import call


@command(
    namespace="location",
    name="default",
    description="Get the account's default publishing address",
    strategy=Strategy.COOKIE,
    columns=["prov", "city", "area", "poi", "division_id"],
)
def default(longitude: float = 121.4737, latitude: float = 31.2304) -> dict[str, Any]:
    """Get the account's default publish location.

    Calls `mtop.taobao.idle.local.poi.get` with the given coordinates. Returns the
    selected address together with the `all` candidates, or empty fields when no
    address is set.
    """
    session = Session.load()
    raw = call(
        session,
        api="mtop.taobao.idle.local.poi.get",
        data={"longitude": longitude, "latitude": latitude},
        version="1.0",
        spm_cnt="a21ybx.publish.0.0",
    )
    data = raw.get("data", {}) or {}
    addrs = data.get("commonAddresses", []) or []
    selected = data.get("selectedPoi") or (addrs[0] if addrs else None)
    if not selected:
        return {"prov": "", "city": "", "area": "", "poi": "", "division_id": "", "all": []}
    return {
        "prov": selected.get("prov", ""),
        "city": selected.get("city", ""),
        "area": selected.get("area", ""),
        "poi": selected.get("poi", ""),
        "division_id": str(selected.get("divisionId", "")),
        "selected": selected,
        "all": addrs or [selected],
    }
