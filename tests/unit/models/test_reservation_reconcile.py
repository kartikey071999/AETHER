from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from aether.models import BudgetGuard, CompletionRequest, ProviderError, ProviderSettings
from aether.models.budgets import (
    STARTUP_RECONCILE_AGE,
    list_stale_reservations,
    reconcile_on_startup,
)
from aether.storage.models import ProviderUsageRecord

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


def _request() -> CompletionRequest:
    return CompletionRequest(
        messages=[{"role": "user", "content": "Hello"}],
        max_tokens=5,
        model="openai/gpt-oss-20b",
    )


async def _reserve_at(usage, settings, age: timedelta) -> UUID:
    guard = BudgetGuard(usage, settings, clock=lambda: NOW - age)
    return (await guard.reserve("groq", _request())).id


async def _statuses(database) -> dict[UUID, str]:
    async with database.sessions() as session:
        rows = await session.scalars(select(ProviderUsageRecord))
        return {row.id: row.status for row in rows}


async def test_listing_returns_only_unsettled_rows_strictly_older_than_the_bound(usage, database):
    settings = ProviderSettings(_env_file=None, budgets={"groq": {"max_concurrent_requests": 10}})
    stale = await _reserve_at(usage, settings, timedelta(hours=2))
    at_cutoff = await _reserve_at(usage, settings, timedelta(seconds=3600))
    young = await _reserve_at(usage, settings, timedelta(seconds=60))
    settled = await BudgetGuard(usage, settings, clock=lambda: NOW - timedelta(hours=3)).reserve(
        "groq", _request()
    )
    await BudgetGuard(usage, settings).finish(
        settled, _request(), response=None, error=ProviderError("groq"), latency_ms=0, attempt=1
    )
    before = await _statuses(database)

    listed = await list_stale_reservations(
        database.sessions, older_than=timedelta(seconds=3600), now=NOW
    )

    assert [row.id for row in listed] == [stale]
    assert listed[0].provider == "groq" and listed[0].model == "openai/gpt-oss-20b"
    assert await _statuses(database) == before
    assert before[at_cutoff] == before[young] == "reserved"
    assert before[settled.id] == "failed"


async def test_startup_reconciliation_is_off_by_default_and_spares_live_calls(usage, database):
    settings = ProviderSettings(_env_file=None, budgets={"groq": {"max_concurrent_requests": 10}})
    assert STARTUP_RECONCILE_AGE == timedelta(seconds=1200)
    live = await _reserve_at(usage, settings, STARTUP_RECONCILE_AGE - timedelta(seconds=1))
    crashed = await _reserve_at(usage, settings, STARTUP_RECONCILE_AGE + timedelta(seconds=1))

    assert await reconcile_on_startup(database.sessions, enabled=False, now=NOW) is None
    statuses = await _statuses(database)
    assert statuses[live] == statuses[crashed] == "reserved"

    summary = await reconcile_on_startup(database.sessions, enabled=True, now=NOW)
    assert summary is not None and summary.abandoned == 1
    statuses = await _statuses(database)
    assert statuses[live] == "reserved"
    assert statuses[crashed] == "abandoned"
