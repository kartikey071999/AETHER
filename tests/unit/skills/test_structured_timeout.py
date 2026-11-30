"""``llm.structured``: per-call timeout option (default 120 s, at most the provider ceiling)."""

import asyncio
from pathlib import Path

import pytest
from sqlite_schema import schema_database

from aether.agents.base import AgentContext
from aether.communication.bus import MessageBus
from aether.communication.messages import AgentId
from aether.models.facade import AgentModels
from aether.skills import SkillContext, SkillError, SkillRegistry, builtin_skills, execute_skill

INPUTS = {"instructions": "i", "data": "d", "json_schema": {"type": "object"}}


@pytest.fixture
async def database(tmp_path: Path):
    database = schema_database(tmp_path / "structured.db")
    yield database
    await database.close()


def context(database, complete):
    agent_ctx = AgentContext(
        sessions=database.sessions,
        bus=MessageBus(database.sessions),
        models=AgentModels(AgentId.SCOUT, complete),
    )
    return SkillContext(agent_id=AgentId.SCOUT, agent_ctx=agent_ctx)


async def slow(request):
    await asyncio.sleep(5)


async def test_per_call_timeout_falls_back_with_timeout_reason(database):
    result, _ = await execute_skill(
        SkillRegistry(builtin_skills()).get("llm.structured"),
        {**INPUTS, "timeout_seconds": 0.01},
        context(database, slow),
    )
    assert (result.value, result.reason) == (None, "TimeoutError")


@pytest.mark.parametrize("seconds", [0, 600.5])
async def test_timeout_must_be_positive_and_within_the_provider_ceiling(database, seconds):
    with pytest.raises(SkillError, match="invalid input"):
        await execute_skill(
            SkillRegistry(builtin_skills()).get("llm.structured"),
            {**INPUTS, "timeout_seconds": seconds},
            context(database, slow),
        )
