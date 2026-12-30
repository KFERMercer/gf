"""Clear the persisted risk-control circuit breaker state on demand."""

from gf.core import Strategy, command
from gf.core.guard import reset


@command(
    namespace="auth",
    name="reset-guard",
    description="手动解除风控熔断状态",
    strategy=Strategy.PUBLIC,
    columns=["ok"],
)
def reset_guard() -> dict[str, bool]:
    """Clear the persisted risk-control circuit breaker state.

    Drops the shared and the per-account deadlines, so the next write is not held
    back by the cooldown.
    """
    reset()
    return {"ok": True}
