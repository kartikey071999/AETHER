"""SCOUT/ROGUE structured model calls go through the shared ``llm.structured`` skill."""

import asyncio
import json
import logging
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select

from aether.agents.rogue import RogueAgent
from aether.agents.rogue.schemas import CritiqueDraft
from aether.agents.scout import ScoutAgent
from aether.agents.scout.schemas import ResearchWork
from aether.communication.contracts import ResearchBudget, ResearchRequestPayload
from aether.communication.messages import AgentId
from aether.models.base import ProviderError
from aether.models.contracts import ModelTier
from aether.models.facade import AgentModels, ModelUnavailable
from aether.skills import AgentSkills, SkillRegistry, builtin_skills
from aether.skills.builtin import Structured
from aether.storage.models import EventRecord

REPLY = json.dumps({"ranked_indices": [1, 0], "rationale": "Local processing is feasible"})


def work(objective_id, *, budget=2):
    return ResearchWork(
        request=ResearchRequestPayload(
            objective_id=objective_id,
            question="Investigate local voice presence",
            budget=ResearchBudget(max_sources=budget, max_llm_requests=budget),
            task_id=uuid4(),
        ),
        correlation_id=uuid4(),
        origin_message_id=uuid4(),
    )


def with_skills(ctx, agent_id, models):
    return replace(
        ctx, models=models, skills=AgentSkills(agent_id, SkillRegistry(builtin_skills()))
    )


async def skill_events(ctx):
    async with ctx.sessions() as session:
        return list(
            await session.scalars(
                select(EventRecord).where(EventRecord.event_type == "skill.completed")
            )
        )


def fallback_reasons(caplog):
    return [
        record.reason
        for record in caplog.records
        if record.getMessage() == "research.model_fallback"
    ]


@pytest.mark.parametrize("agent", [ScoutAgent(), RogueAgent()], ids=["scout", "rogue"])
async def test_complete_json_runs_through_the_structured_skill(
    context, objective_id, models, agent
):
    facade, provider = models(agent.agent_id, [REPLY])
    ctx = with_skills(context, agent.agent_id, facade)
    research = work(objective_id)

    draft = await agent.complete_json(CritiqueDraft, "Rank them", "data", research, ctx)

    assert draft == CritiqueDraft(ranked_indices=[1, 0], rationale="Local processing is feasible")
    events = await skill_events(ctx)
    assert [(e.payload["skill"], e.payload["status"], e.actor) for e in events] == [
        ("llm.structured", "succeeded", agent.agent_id.value)
    ]
    assert events[0].task_id == research.request.task_id
    assert events[0].correlation_id == research.correlation_id
    (sent,) = provider.requests
    assert sent.tier is ModelTier.LIGHT
    assert sent.response_format == "json_schema"
    assert sent.json_schema == CritiqueDraft.model_json_schema()
    assert (sent.max_tokens, sent.max_tokens_cap) == (2048, 8192)
    assert [(m.role, m.content) for m in sent.messages] == [
        ("system", "Rank them"),
        ("user", "data"),
    ]
    assert (sent.agent, sent.task_id, sent.objective_id) == (
        agent.agent_id,
        research.request.task_id,
        objective_id,
    )


async def test_budget_gate_runs_before_the_skill(context, objective_id, models):
    facade, provider = models(AgentId.SCOUT, [REPLY, REPLY])
    ctx = with_skills(context, AgentId.SCOUT, facade)
    research = work(objective_id, budget=1)
    agent = ScoutAgent()

    assert await agent.complete_json(CritiqueDraft, "i", "d", research, ctx) is not None
    assert await agent.complete_json(CritiqueDraft, "i", "d", research, ctx) is None
    assert len(provider.requests) == 1
    assert len(await skill_events(ctx)) == 1


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (ModelUnavailable(["over_budget"]), "ModelUnavailable"),
        (ProviderError("mock", code="unavailable"), "ProviderError"),
        (TimeoutError(), "TimeoutError"),
        ("not json", "ValidationError"),
        ("[1, 2]", "ValidationError"),
        (json.dumps({"ranked_indices": []}), "ValidationError"),
    ],
)
@pytest.mark.parametrize("skills", [True, False], ids=["skills", "no-skills"])
async def test_each_model_failure_yields_none_with_the_same_reason(
    context, objective_id, models, caplog, outcome, reason, skills
):
    facade, _ = models(AgentId.SCOUT, [outcome])
    ctx = with_skills(context, AgentId.SCOUT, facade) if skills else replace(context, models=facade)
    caplog.set_level(logging.INFO, logger=ctx.logger.name)

    assert (
        await ScoutAgent().complete_json(CritiqueDraft, "i", "d", work(objective_id), ctx) is None
    )
    assert fallback_reasons(caplog) == [reason]
    if skills:
        (event,) = await skill_events(ctx)
        assert event.payload["skill"] == "llm.structured"


async def test_unconfigured_models_fall_back_without_spending_budget(context, objective_id, caplog):
    ctx = replace(context, skills=AgentSkills(AgentId.SCOUT, SkillRegistry(builtin_skills())))
    caplog.set_level(logging.INFO, logger=ctx.logger.name)

    assert (
        await ScoutAgent().complete_json(CritiqueDraft, "i", "d", work(objective_id), ctx) is None
    )
    assert fallback_reasons(caplog) == ["not_configured"]
    assert await skill_events(ctx) == []


async def test_skill_timeout_yields_none(context, objective_id, caplog, monkeypatch):
    async def slow(request):
        await asyncio.sleep(1)

    monkeypatch.setattr(Structured, "timeout_seconds", 0.01)
    ctx = with_skills(context, AgentId.SCOUT, AgentModels(AgentId.SCOUT, slow))
    caplog.set_level(logging.INFO, logger=ctx.logger.name)

    assert (
        await ScoutAgent().complete_json(CritiqueDraft, "i", "d", work(objective_id), ctx) is None
    )
    assert fallback_reasons(caplog) == ["TimeoutError"]
    (event,) = await skill_events(ctx)
    assert event.payload["status"] == "failed"


class RecordingSkills(AgentSkills):
    __slots__ = ("inputs",)

    def __init__(self, agent_id):
        super().__init__(agent_id, SkillRegistry(builtin_skills()))
        self.inputs = []

    async def run(self, name, inputs, ctx):
        self.inputs.append((name, dict(inputs)))
        return await super().run(name, inputs, ctx)


async def test_research_calls_allow_the_provider_timeout_ceiling(context, objective_id, models):
    # Provider retries/fall-through may exceed the skill's 120 s default; SCOUT allows 600 s.
    facade, _ = models(AgentId.SCOUT, [REPLY])
    skills = RecordingSkills(AgentId.SCOUT)
    ctx = replace(context, models=facade, skills=skills)

    assert await ScoutAgent().complete_json(CritiqueDraft, "i", "d", work(objective_id), ctx)
    assert [(name, inputs["timeout_seconds"]) for name, inputs in skills.inputs] == [
        ("llm.structured", 600.0)
    ]
