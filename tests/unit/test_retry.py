"""Resume policy when the provider crashes: growing delays and a limit on attempts."""

from __future__ import annotations

from dark_factory.orchestrator.retry import RetryPolicy


def test_delay_per_attempt_follows_the_table_and_ends_after_the_last() -> None:
    policy = RetryPolicy((10, 60, 300))
    assert [policy.next_one(n) for n in (0, 1, 2, 3, 4)] == [None, 10, 60, 300, None]
