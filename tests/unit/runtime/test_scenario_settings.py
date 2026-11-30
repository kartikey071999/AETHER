"""Scenario databases wait out SQLite lock contention; caller-supplied URLs are left alone."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from aether.runtime.scenario import scenario_settings


async def _busy_timeout_ms(url: str) -> int:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("PRAGMA busy_timeout"))
            return int(result.scalar_one())
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_scenario_sqlite_database_has_a_sixty_second_busy_timeout(tmp_path: Path) -> None:
    settings = scenario_settings(tmp_path)

    assert await _busy_timeout_ms(settings.database_url.get_secret_value()) == 60000


def test_caller_supplied_database_url_is_not_modified(tmp_path: Path) -> None:
    url = f"sqlite+aiosqlite:///{(tmp_path / 'custom.db').as_posix()}"

    settings = scenario_settings(tmp_path, database_url=url)

    assert settings.database_url.get_secret_value() == url
