"""Shared guard for every real write.

Check the circuit breaker first, then reserve one write budget for the account and
bucket.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from gf.core.guard import watch
from gf.core.limiter import acquire
from gf.core.session import Session


@contextmanager
def write_operation(session: Session, bucket: str) -> Iterator[None]:
    """Run the block under the circuit breaker and one reserved write budget.

    The breaker raises `RiskControlError` while the account is cooling down, and the
    limiter raises `RateLimitedError` when the budget for `bucket` is spent.
    """
    with watch(account=session.unb), acquire(bucket, account=session.unb):
        yield
