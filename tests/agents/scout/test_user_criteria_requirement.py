"""T-082: a user's request with explicit criteria is not dead-ended when research adopts nothing."""

from dataclasses import replace
from uuid import UUID, uuid5

import pytest
from sqlalchemy import select

from aether.agents.ledger import LedgerAgent
from aether.agents.rogue import RogueAgent
from aether.agents.scout import ScoutAgent
from aether.agents.scout.schemas import ResearchLimits
from aether.agents.scout.workflow import (
    USER_REQUIREMENT_PREFIX,
    explicit_user_criteria,
    user_requirement_id,
)
from aether.agents.work_queue import AgentWorkQueue, WorkQueueService
from aether.communication.contracts import (
    ResearchConsolidatedPayload,
    ResearchFindingPayload,
    build_message,
)
from aether.communication.messages import AgentId, AgentMessage, MessageType
from aether.storage.models import (
    CapabilityRecord,
    FindingStatus,
    MessageRecord,
    ObjectiveRecord,
    RequirementRecord,
    ResearchFindingRecord,
    TaskRecord,
)
from aether.storage.repositories import (
    ObjectiveRepository,
    ResearchFindingRepository,
    TaskRepository,
)
from aether.storage.repositories.research import EvidenceInput

CRITERIA = ["AC1: counts words in a text", "AC2: handles empty input"]


async def records(context, model):
    async with context.sessions() as session:
        return list(await session.scalars(select(model)))


async def messages_of(context, message_type: MessageType) -> list[MessageRecord]:
    async with context.sessions() as session:
        return list(
            await session.scalars(
                select(MessageRecord).where(MessageRecord.message_type == message_type.value)
            )
        )


async def user_objective(context, **overrides):
    values = {
        "title": "Word counter",
        "description": "Count the words of a text file",
        "created_by": AgentId.MUSE.value,
        "completion_criteria": CRITERIA,
    }
    values.update(overrides)
    return await ObjectiveRepository(context.sessions).create(**values)


async def finding_message(
    context, objective_id, *, agent=AgentId.SCOUT, confidence=0.2, evidence=False, task_id=None
) -> AgentMessage:
    finding_id = await ResearchFindingRepository(context.sessions).submit(
        agent=agent.value,
        objective_id=objective_id,
        task_id=task_id,
        question="How to count words?",
        findings="No usable sources were available",
        confidence=confidence,
        classification="untested" if not evidence else "hypothesis",
        candidate_approaches=[{"name": "Existing local integration"}],
        recommendation="Existing local integration",
        evidence=[
            EvidenceInput(source_uri="file:source", summary="Evidence", content_hash="e" * 64)
        ]
        if evidence
        else [],
    )
    return build_message(
        agent,
        AgentId.SCOUT,
        ResearchFindingPayload(
            finding_id=finding_id,
            objective_id=objective_id,
            question="How to count words?",
            summary="No usable sources were available",
            confidence=confidence,
            classification="untested" if not evidence else "hypothesis",
            submitted_by=agent,
            task_id=task_id,
        ),
    )


NO_FOLLOW_UP = ResearchLimits(max_follow_ups=0)


async def handled(context, message: AgentMessage) -> None:
    await context.bus.mark_processing(message.message_id, consumer="test")
    await context.bus.mark_processed(message.message_id, consumer="test")


async def test_unadopted_research_creates_one_user_specified_requirement(context):
    objective_id = await user_objective(context)
    message = await finding_message(context, objective_id)
    await ScoutAgent(NO_FOLLOW_UP).handle_message(message, context)

    [requirement] = await records(context, RequirementRecord)
    assert requirement.id == user_requirement_id(objective_id)
    assert requirement.title == f"{USER_REQUIREMENT_PREFIX}Word counter"
    assert requirement.acceptance_criteria == CRITERIA
    assert requirement.created_by == "SCOUT"
    assert requirement.requirement_type == "capability"
    assert requirement.security_review_required is True
    assert requirement.source_finding_id is None
    assert "USER-SPECIFIED" in requirement.description
    assert str(message.payload["finding_id"]) in requirement.description
    assert "Confidence: low" in requirement.description and "Limits:" in requirement.description

    # The finding itself is not adopted, and no candidate is promoted for it.
    [finding] = await records(context, ResearchFindingRecord)
    assert finding.status == FindingStatus.NEEDS_EVIDENCE
    assert all(
        item.lifecycle_status == "discovered" for item in await records(context, CapabilityRecord)
    )

    [submitted] = await messages_of(context, MessageType.REQUIREMENT_SUBMIT)
    assert submitted.target_agent == "LEDGER"
    assert submitted.payload["requirement_id"] == str(requirement.id)
    evaluated = await messages_of(context, MessageType.REQUIREMENT_EVALUATED)
    assert {item.target_agent for item in evaluated} == {"LEDGER", "ORCHESTR"}
    for item in evaluated:
        assert item.payload["outcome"] == "approved"
        assert item.payload["acceptance_criteria"] == CRITERIA
        assert item.payload["security_review_required"] is True
    for item in await messages_of(context, MessageType.RESEARCH_CONSOLIDATED):
        consolidated = ResearchConsolidatedPayload.model_validate(item.payload)
        assert consolidated.requirement_ids == [requirement.id]
        assert consolidated.decisions[0].decision.value == "needs_evidence"
        assert "user-specified requirement" in consolidated.summary


async def test_ledger_approves_the_user_specified_requirement(context):
    objective_id = await user_objective(context)
    await ScoutAgent(NO_FOLLOW_UP).handle_message(
        await finding_message(context, objective_id), context
    )
    ledger = LedgerAgent()
    claimed = await context.bus.claim(AgentId.LEDGER, 50, consumer="test")
    for message_type in (MessageType.REQUIREMENT_SUBMIT, MessageType.REQUIREMENT_EVALUATED):
        for message in claimed:
            if message.message_type is message_type:
                await ledger.handle_message(message, context)
    [requirement] = await records(context, RequirementRecord)
    assert requirement.status == "approved"


def bound(context, agent: AgentId):
    """The context as the runtime wires it: the work queue is bound to the handling agent."""
    return replace(context, work=AgentWorkQueue(agent, WorkQueueService(context.sessions)))


async def test_requirement_waits_for_the_rogue_follow_up_to_end_research(context):
    scout, rogue_ctx = bound(context, AgentId.SCOUT), bound(context, AgentId.ROGUE)
    objective_id = await user_objective(context)
    await ScoutAgent().handle_message(await finding_message(context, objective_id), scout)
    assert await records(context, RequirementRecord) == []
    claimed = await context.bus.claim(AgentId.ROGUE, consumer="test")
    [follow_up] = [item for item in claimed if item.message_type is MessageType.RESEARCH_REQUEST]
    for item in claimed:
        if item is not follow_up:
            await handled(context, item)

    # ROGUE admits the follow-up as a task; research is still running until it reports, even
    # though SCOUT cannot list ROGUE's queue.
    await RogueAgent().handle_message(follow_up, rogue_ctx)
    await handled(context, follow_up)
    [rogue_task] = await records(context, TaskRecord)
    await ScoutAgent(NO_FOLLOW_UP).handle_message(
        await finding_message(context, objective_id), scout
    )
    assert await records(context, RequirementRecord) == []

    rogue = await finding_message(context, objective_id, agent=AgentId.ROGUE, task_id=rogue_task.id)
    await ScoutAgent().handle_message(rogue, scout)
    [requirement] = await records(context, RequirementRecord)
    for finding in await records(context, ResearchFindingRecord):
        assert str(finding.id) in requirement.description


async def test_live_parallel_research_is_not_pre_empted_by_the_user_requirement(context):
    # ORCHESTR plans SCOUT and ROGUE research in parallel: an early unadoptable finding must
    # not create the user-specified requirement while the other investigation still runs.
    objective_id = await user_objective(context)
    running = await TaskRepository(context.sessions).create(
        objective_id=objective_id, title="Research conventional approaches", assigned_agent="SCOUT"
    )
    agent = ScoutAgent(NO_FOLLOW_UP)
    await agent.handle_message(
        await finding_message(context, objective_id, agent=AgentId.ROGUE), context
    )
    assert await records(context, RequirementRecord) == []

    adoptable = await finding_message(
        context, objective_id, confidence=0.8, evidence=True, task_id=running
    )
    await agent.handle_message(adoptable, context)
    [requirement] = await records(context, RequirementRecord)
    assert str(requirement.source_finding_id) == adoptable.payload["finding_id"]


async def test_user_requirement_waits_for_unconsolidated_findings(context):
    objective_id = await user_objective(context)
    first = await finding_message(context, objective_id)
    second = await finding_message(context, objective_id, agent=AgentId.ROGUE)
    agent = ScoutAgent(NO_FOLLOW_UP)
    await agent.handle_message(first, context)
    assert await records(context, RequirementRecord) == []
    await agent.handle_message(second, context)
    assert len(await records(context, RequirementRecord)) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param(
            {"created_by": "SCOUT", "generated_by_agent": True}, id="agent-generated objective"
        ),
        pytest.param({"created_by": "ORCHESTR"}, id="objective not created by the user"),
        pytest.param(
            {"created_by": "MUSE", "generated_by_agent": True}, id="generated via the user channel"
        ),
        pytest.param({"completion_criteria": []}, id="no criteria"),
        pytest.param(
            {
                "completion_criteria": [
                    "The change is implemented and verified against its acceptance criteria"
                ]
            },
            id="only default criteria",
        ),
    ],
)
async def test_no_user_requirement_without_a_user_request_and_explicit_criteria(context, overrides):
    objective_id = await user_objective(context, **overrides)
    await ScoutAgent(NO_FOLLOW_UP).handle_message(
        await finding_message(context, objective_id), context
    )
    assert await records(context, RequirementRecord) == []
    assert await messages_of(context, MessageType.REQUIREMENT_EVALUATED) == []


DEFAULT_LIKE = ["The change is implemented and verified against its acceptance criteria"]


async def test_criteria_the_user_wrote_count_even_when_they_match_a_default(context):
    # The intake flag, not the text, says who wrote them; the default-text rule is a fallback.
    objective_id = await user_objective(
        context, completion_criteria=DEFAULT_LIKE, criteria_from_user=True
    )
    await ScoutAgent(NO_FOLLOW_UP).handle_message(
        await finding_message(context, objective_id), context
    )
    [requirement] = await records(context, RequirementRecord)
    assert requirement.acceptance_criteria == DEFAULT_LIKE


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"created_by": "ORCHESTR"}, id="not created by the user"),
        pytest.param({"generated_by_agent": True}, id="agent-generated"),
        pytest.param({"completion_criteria": []}, id="no criteria"),
    ],
)
def test_user_criteria_flag_does_not_override_the_other_conditions(overrides):
    values = {
        "created_by": AgentId.MUSE.value,
        "generated_by_agent": False,
        "completion_criteria": CRITERIA,
        "criteria_from_user": True,
    }
    values.update(overrides)
    assert explicit_user_criteria(ObjectiveRecord(**values)) == []


async def test_no_user_requirement_for_an_inactive_objective(context):
    objective_id = await user_objective(context)
    await ObjectiveRepository(context.sessions).set_status(objective_id, "paused", actor="ORCHESTR")
    await ScoutAgent(NO_FOLLOW_UP).handle_message(
        await finding_message(context, objective_id), context
    )
    assert await records(context, RequirementRecord) == []


async def test_redelivery_and_later_rounds_keep_one_user_requirement(context):
    objective_id = await user_objective(context)
    message = await finding_message(context, objective_id)
    agent = ScoutAgent(NO_FOLLOW_UP)
    await agent.handle_message(message, context)
    await agent.handle_message(message, context)
    before = len(await records(context, MessageRecord))
    await agent.handle_message(message, context)
    assert len(await records(context, MessageRecord)) == before

    # A later unadopted round and a later adoptable round do not fork the work.
    await agent.handle_message(await finding_message(context, objective_id), context)
    adoptable = await finding_message(context, objective_id, confidence=0.8, evidence=True)
    await agent.handle_message(adoptable, context)
    [requirement] = await records(context, RequirementRecord)
    assert requirement.id == user_requirement_id(objective_id)
    assert len(await messages_of(context, MessageType.REQUIREMENT_SUBMIT)) == 1
    async with context.sessions() as session:
        later = await session.get(ResearchFindingRecord, UUID(adoptable.payload["finding_id"]))
        consolidated = await session.get(MessageRecord, uuid5(later.id, "consolidated:ORCHESTR"))
    assert later.status == FindingStatus.REJECTED
    assert str(requirement.id) in later.rationale
    assert consolidated.payload["requirement_ids"] == []


async def test_adopted_finding_still_wins_over_the_user_fallback(context):
    objective_id = await user_objective(context)
    adoptable = await finding_message(context, objective_id, confidence=0.8, evidence=True)
    await ScoutAgent(NO_FOLLOW_UP).handle_message(adoptable, context)
    [requirement] = await records(context, RequirementRecord)
    assert requirement.id != user_requirement_id(objective_id)
    assert str(requirement.source_finding_id) == adoptable.payload["finding_id"]
