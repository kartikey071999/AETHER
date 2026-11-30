"""WARDEN reviews LEDGER's isolated example-check run and binds its approval to that exact run."""

import sys
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import UUID

import pytest

from aether.agents.base import AgentContext, TaskResultStatus
from aether.agents.ledger import LedgerAgent
from aether.agents.ledger.agent import RUN_PROCESS_TOOL
from aether.agents.ledger.examples import CHECKS_DIR, checks_filename
from aether.agents.ledger.workflow import VerificationSpec
from aether.communication.messages import AgentId, MessageType
from aether.security import (
    BlockReason,
    DecisionOutcome,
    Operation,
    OperationBlocked,
    PermissionService,
)
from aether.storage.models import SecurityDecisionRecord
from aether.tools import AgentTools
from aether.tools.adapters import build_default_registry

RUN_ID = UUID("7b1f3c52-9d84-4e6a-a0b7-5c2e8d9f1a34")
CRITERIA = ("AC1: slugify turns 'Hello World' into 'hello-world'",)


@dataclass
class Review:
    ctx: AgentContext
    operation: Operation
    record: SecurityDecisionRecord
    argv: list[str]
    cwd: str


@pytest.fixture
def ledger_ctx(ctx, permissions, database, recorder) -> AgentContext:
    registry = build_default_registry(permissions, database.sessions, recorder)
    return replace(ctx, tools=AgentTools(AgentId.LEDGER, registry))


@pytest.fixture
async def review(ledger_ctx, agent, workspace, database, decisions, evaluate_message) -> Review:
    task_workspace = workspace / "task"
    (task_workspace / CHECKS_DIR).mkdir(parents=True)
    ledger = LedgerAgent()
    spec = VerificationSpec(
        source_message_id=RUN_ID,
        suite="tests/test_calc.py",
        acceptance_criteria=CRITERIA,
        workspace=str(task_workspace),
    )
    args = ledger._ledger_tool_args(spec)
    assert args is not None

    invocation = await ledger.invoke_tool(RUN_PROCESS_TOOL, args, ledger_ctx)
    assert invocation.result is not None
    assert invocation.result.status is TaskResultStatus.WAITING_FOR_APPROVAL

    [message] = await ledger_ctx.bus.claim(AgentId.WARDEN, consumer="test")
    assert message.message_type is MessageType.SECURITY_EVALUATE
    operation = Operation.model_validate(message.payload["operation"])
    await agent.handle_message(message, ledger_ctx)

    [record] = await decisions(operation.input_hash)
    return Review(ledger_ctx, operation, record, args["argv"], args["cwd"])


def altered(review: Review, *, argv: list[str] | None = None, cwd: str | None = None) -> Operation:
    args = {"argv": argv or review.argv, "cwd": cwd or review.cwd}
    return review.ctx.tools.build_operation(RUN_PROCESS_TOOL, args)


async def test_ledger_example_check_run_is_approved_for_its_exact_argv_and_cwd(
    review, permissions: PermissionService, workspace: Path
):
    operation = review.operation
    assert operation.requested_by is AgentId.LEDGER
    assert operation.arguments["argv"] == review.argv
    assert operation.cwd == review.cwd
    assert Path(operation.cwd) == workspace / "task" / CHECKS_DIR
    assert review.argv[:3] == [sys.executable, "-P", "-m"]
    assert f"--config-file={checks_filename(RUN_ID)}" in review.argv

    record = review.record
    assert record.decision == DecisionOutcome.APPROVED.value
    assert record.input_hash == operation.input_hash
    assert "no_network" in record.scope["restrictions"]
    assert record.scope["decided_by"] == "WARDEN"

    grant = await permissions.authorize(operation)
    assert grant.input_hash == operation.input_hash
    assert "no_network" in grant.restrictions


@pytest.mark.parametrize(
    "drop",
    ["--noconftest", "--disable-plugin-autoload", "-P", "-p", "no:cacheprovider"],
)
async def test_argv_without_an_isolation_flag_is_not_covered(
    review, permissions: PermissionService, drop: str
):
    argv = [token for token in review.argv if token != drop]
    assert argv != review.argv

    with pytest.raises(OperationBlocked) as blocked:
        await permissions.authorize(altered(review, argv=argv))
    assert blocked.value.reason is BlockReason.APPROVAL_MISSING


@pytest.mark.parametrize("target", ["task", "elsewhere", f"task/{CHECKS_DIR}/nested"])
async def test_cwd_outside_ledger_checks_is_not_covered(
    review, permissions: PermissionService, workspace: Path, target: str
):
    cwd = workspace / target
    cwd.mkdir(parents=True, exist_ok=True)

    with pytest.raises(OperationBlocked) as blocked:
        await permissions.authorize(altered(review, cwd=str(cwd)))
    assert blocked.value.reason is BlockReason.APPROVAL_MISSING


async def test_another_module_in_the_same_directory_is_not_covered(
    review, permissions: PermissionService
):
    other = checks_filename(UUID(int=1))
    argv = [token.replace(checks_filename(RUN_ID), other) for token in review.argv]
    assert argv != review.argv

    with pytest.raises(OperationBlocked) as blocked:
        await permissions.authorize(altered(review, argv=argv))
    assert blocked.value.reason is BlockReason.APPROVAL_MISSING
