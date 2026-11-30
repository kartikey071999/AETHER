"""A user's request with explicit criteria is built even when research adopts nothing (T-082).

Every research finding is "needs evidence", so SCOUT adopts no approach. The request the user
typed in chat (with ``- `` criteria) must still become exactly one user-specified requirement
that WARDEN reviews, FORGE builds and LEDGER verifies, and the objective must complete.
"""

import json
from pathlib import Path
from uuid import UUID

import pytest
from reliability_support import QuietMonitor
from sqlalchemy import select

from aether.agents.scout.workflow import USER_REQUIREMENT_PREFIX, user_requirement_id
from aether.chat.service import ChatService
from aether.communication.messages import AgentId, MessageType
from aether.models.contracts import CompletionRequest
from aether.runtime.scenario import (
    ACCEPTANCE_CRITERIA,
    CapabilityScenario,
    ScenarioTimeout,
    ScenarioTrace,
    ScriptedCapabilityProvider,
    capability_finished,
    format_trace,
    scenario_settings,
    wait_for,
)
from aether.storage.models import EventRecord

QUIET = QuietMonitor()

pytestmark = pytest.mark.slow

PATH_TIMEOUT = 90.0

REQUEST = "Add a text_statistics capability that returns word, line and character counts as JSON."


class NeedsEvidenceProvider(ScriptedCapabilityProvider):
    """Research drafts cite no evidence, so SCOUT can only ask for more of it."""

    def reply(self, request: CompletionRequest) -> str:
        reply = super().reply(request)
        schema = request.json_schema or {}
        if isinstance(schema, dict) and schema.get("title") == "FindingDraft":
            draft = json.loads(reply)
            draft.update(evidence_indices=[], confidence=0.4)
            return json.dumps(draft)
        return reply


def _report(trace: ScenarioTrace) -> str:
    return "\n".join(format_trace(trace))


async def test_user_criteria_are_built_when_every_finding_needs_evidence(tmp_path: Path) -> None:
    scenario = CapabilityScenario(
        scenario_settings(tmp_path),
        model_providers=[NeedsEvidenceProvider()],
        resource_monitor=QUIET,
    )
    async with scenario:
        runtime = scenario.runtime
        assert runtime is not None
        chat = ChatService(runtime.database.sessions, runtime.engine.bus)
        text = REQUEST + "\n" + "\n".join(f"- {criterion}" for criterion in ACCEPTANCE_CRITERIA)
        posted = await chat.post(text)
        assert posted["criteria"] == list(ACCEPTANCE_CRITERIA)

        async def created() -> UUID | None:
            async with runtime.database.sessions() as session:
                return await session.scalar(
                    select(EventRecord.objective_id).where(
                        EventRecord.event_type == "objective.created",
                        EventRecord.correlation_id == posted["correlation_id"],
                    )
                )

        objective_id = await wait_for(created, timeout=30.0)
        try:
            trace = await scenario.run_until(
                objective_id, capability_finished, timeout=PATH_TIMEOUT
            )
        except ScenarioTimeout as error:
            pytest.fail(f"scenario did not finish:\n{_report(error.trace)}")
        thread = await chat.thread(posted["thread_id"])
    report = _report(trace)

    # Research adopted nothing: every finding asked for evidence.
    assert trace.findings, report
    assert {finding.status for finding in trace.findings} == {"needs_evidence"}, report

    # SCOUT still created exactly one requirement, from the user's own criteria.
    [requirement] = trace.requirements
    assert requirement.id == user_requirement_id(trace.objective.id), report
    assert requirement.created_by == AgentId.SCOUT.value
    assert requirement.title.startswith(USER_REQUIREMENT_PREFIX), report
    assert requirement.acceptance_criteria == list(ACCEPTANCE_CRITERIA), report
    assert requirement.status == "satisfied", report

    # WARDEN reviewed, FORGE built and LEDGER verified that requirement.
    assert any(
        decision.decision == "approved" and decision.task_id is not None
        for decision in trace.security_decisions
    ), report
    forge_runs = [run for run in trace.execution_runs if run.agent == AgentId.FORGE.value]
    assert forge_runs and all(run.status == "succeeded" for run in forge_runs), report
    forge_tasks = [task for task in trace.tasks_for(AgentId.FORGE) if task.requirement_id]
    assert forge_tasks and {task.requirement_id for task in forge_tasks} == {requirement.id}
    assert trace.verdicts == ["verified"], report

    # The objective completed and MUSE answered the user.
    assert trace.completed, report
    assert trace.decisions("objective_completed"), report
    assert trace.messages_of(MessageType.COMMUNICATION_REQUEST, target=AgentId.MUSE), report
    [turn] = [item for item in thread["turns"] if item["role"] == "user"]
    assert turn["status"] == "completed", report
    assert turn["answer"] is not None, report
    assert all(criterion in turn["answer"]["text"] for criterion in ACCEPTANCE_CRITERIA), report
