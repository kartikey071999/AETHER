"""A build made from the user's own criteria says so in the final answer (T-089).

With no model available and no conventional approach to adopt, SCOUT records a user-specified
requirement from the objective's explicit completion criteria. FORGE builds it from its template,
LEDGER verifies it, and ORCHESTR's final update to MUSE must name that requirement.
"""

from pathlib import Path

import pytest

from aether.agents.scout import workflow as scout_workflow
from aether.communication.messages import AgentId, MessageType
from aether.models import CompletionRequest, CompletionResponse
from aether.models.budgets import BudgetExceeded
from aether.models.providers import MockProvider
from aether.runtime.resource_monitor import HostResources, ResourceMonitor
from aether.runtime.scenario import (
    CapabilityScenario,
    ScenarioTimeout,
    capability_finished,
    format_trace,
    scenario_settings,
)

PATH_TIMEOUT = 60.0
USER_LABEL = "Built from your own criteria"


@pytest.fixture(autouse=True)
def idle_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ResourceMonitor,
        "snapshot",
        lambda self, disk_path: HostResources(
            cpu_percent=5.0, available_ram_bytes=64 * 1024**3, free_disk_bytes=500 * 1024**3
        ),
    )


class RefusingProvider(MockProvider):
    def __init__(self) -> None:
        super().__init__(name="mock")

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        raise BudgetExceeded("mock: exceeded daily request budget")


async def test_final_answer_names_the_user_specified_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scout_workflow, "conventional_fallback", lambda *args: None)
    scenario = CapabilityScenario(scenario_settings(tmp_path), model_providers=[RefusingProvider()])
    async with scenario:
        objective_id = await scenario.submit_objective(tag="user-criteria")
        try:
            trace = await scenario.run_until(
                objective_id, capability_finished, timeout=PATH_TIMEOUT
            )
        except ScenarioTimeout as error:
            pytest.fail("scenario stalled:\n" + "\n".join(format_trace(error.trace)))
    report = "\n".join(format_trace(trace))

    [requirement] = trace.requirements
    assert requirement.title.startswith(scout_workflow.USER_REQUIREMENT_PREFIX), report
    assert trace.completed, report

    [final] = trace.messages_of(MessageType.COMMUNICATION_REQUEST, target=AgentId.MUSE)
    assert {USER_LABEL: requirement.title} in final.payload["results"], report
