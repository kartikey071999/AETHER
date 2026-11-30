"""LEDGER authors its own executable checks from criteria that state input/output examples."""

import ast
from pathlib import Path
from uuid import UUID

import pytest

from aether.agents.ledger import LedgerAgent, TestRunStore
from aether.agents.ledger.examples import (
    CHECKS_DIR,
    Example,
    Target,
    criterion_examples,
    plan_checks,
    render_checks,
)
from aether.communication.contracts import TestReportPayload, VerificationRequestPayload
from aether.communication.messages import AgentId, MessageType
from aether.security import DecisionOutcome
from aether.storage.models import CapabilityRecord, CapabilityStatus, RunStatus

APPROVED = DecisionOutcome.APPROVED
RUN_ID = UUID("abcdef01-2345-4678-9abc-def012345678")
EXAMPLE_CRITERIA = [
    "converts 'HTTPServerError' to 'http_server_error'",
    "leaves names that are already snake_case unchanged",
]

CORRECT_MODULE = r"""
import re


def to_snake_case(name):
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return re.sub(r"[\s-]+", "_", name).lower()
"""
WRONG_MODULE = """
def to_snake_case(name):
    return name.lower()
"""
# Weak tests: the docstrings state the criteria and the example values appear in the code, so
# FORGE's evidence alone maps both criteria, but nothing checks the actual conversion.
WEAK_SUITE = '''
from snake_case import to_snake_case


def test_converts_names():
    """converts 'HTTPServerError' to 'http_server_error'"""
    assert isinstance(to_snake_case("HTTPServerError"), str)


def test_idempotent():
    """Leaves names that are already snake_case unchanged."""
    assert to_snake_case("already_snake") == "already_snake"
'''
UNRESOLVABLE_SUITE = '''
def test_converts_names():
    """converts 'HTTPServerError' to 'http_server_error'"""
    assert True


def test_idempotent():
    """Leaves names that are already snake_case unchanged."""
    assert True
'''


# -- example extraction ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("criterion", "expected"),
    [
        (
            "converts 'HTTPServerError' to 'http_server_error'",
            [("HTTPServerError", "http_server_error")],
        ),
        ('maps "A b" to "a_b" and "C" to "c"', [("A b", "a_b"), ("C", "c")]),
        ("`Hello World` -> `hello_world`", [("Hello World", "hello_world")]),
        ("returns 'x_y' for 'XY'", [("XY", "x_y")]),
        ("converts 'not ready' to 'not_ready'", [("not ready", "not_ready")]),
        # Not examples: no transformation verb, negated, or no quoted pair at all.
        ("prints 'ok' to 'stdout'", []),
        ("does not convert 'a' to 'b'", []),
        ("doesn't convert 'a' to 'b'", []),
        ("rejects text input", []),
    ],
)
def test_criterion_examples(criterion: str, expected: list[tuple[str, str]]) -> None:
    assert criterion_examples(criterion) == tuple(Example(a, b) for a, b in expected)


def test_target_is_the_callable_forge_tests_call_with_the_input() -> None:
    sources = {
        "tests/test_names.py": (
            "import json\n"
            "import pkg.text as text\n"
            "from snake_case import to_snake_case, other\n"
            "def test_a():\n"
            "    assert to_snake_case('HTTPServerError')\n"
            "    other('unrelated')\n"
            "    json.loads('{}')\n"
            "    text.slug('Hello World')\n"
        )
    }
    criteria = [*EXAMPLE_CRITERIA, "turns 'Hello World' into 'hello-world'", "maps 'q' to 'r'"]
    plan = plan_checks(RUN_ID, criteria, sources)

    targets = {check.criterion_index: check.target for check in plan.checks}
    assert targets == {
        0: Target("snake_case", ("to_snake_case",)),
        2: Target("pkg.text", ("slug",)),
    }
    # 'q' is never called and three candidates remain: ambiguous, so unchecked (not guessed).
    assert plan.unresolved == (3,)
    assert plan.path == f"{CHECKS_DIR}/test_ledger_abcdef012345.py"
    assert plan.search_dirs == ("tests",)


def test_single_candidate_and_declared_entry_point() -> None:
    sources = {"test_x.py": "from impl import convert\ndef test_x():\n    convert('zzz')\n"}
    assert plan_checks(RUN_ID, EXAMPLE_CRITERIA, sources).checks[0].target == Target(
        "impl", ("convert",)
    )
    declared = plan_checks(RUN_ID, EXAMPLE_CRITERIA, sources, "pkg.mod:Cls.convert")
    assert declared.checks[0].target == Target("pkg.mod", ("Cls", "convert"))
    assert plan_checks(RUN_ID, EXAMPLE_CRITERIA, {}).unresolved == (0,)


def test_rendered_module_embeds_values_as_literals() -> None:
    criteria = ["converts 'a\"b' to 'c\\\\d'"]
    sources = {"test_x.py": "from impl import f\ndef test_x():\n    f('a')\n"}
    source = render_checks(plan_checks(RUN_ID, criteria, sources), criteria)
    tree = ast.parse(source)
    names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]
    assert names == ["_call", "test_ledger_c01_e01"]
    assert "_call('impl', ('f',), 'a\"b')" in source
    assert "assert type(result) is str and result == 'c\\\\\\\\d'" in source


# -- verification flow -----------------------------------------------------------------------


def _write(workspace: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


async def _request(agent, ctx, publish, work, suite: str):
    payload = VerificationRequestPayload(
        task_id=work.task_id,
        capability_id=work.capability_id,
        requirement_id=work.requirement_id,
        suite=suite,
        acceptance_criteria=work.criteria,
    )
    message = await publish(
        AgentId.FORGE,
        payload,
        objective_id=work.objective_id,
        task_id=work.task_id,
        requirement_id=work.requirement_id,
    )
    await agent.handle_message(message, ctx)
    return message


async def _review_round(agent, ctx, approve_pending, handled: set[str], outcome=APPROVED) -> int:
    """WARDEN decides every operation not decided yet; returns how many it decided."""
    fresh = [
        decision
        for decision in await approve_pending(outcome)
        if decision.payload["input_hash"] not in handled
    ]
    for decision in fresh:
        handled.add(decision.payload["input_hash"])
        await agent.handle_message(decision, ctx)
    return len(fresh)


async def _verify(agent, ctx, publish, approve_pending, work, suite: str):
    """Approve each review as it comes: FORGE's suite first, then LEDGER's own checks run."""
    message = await _request(agent, ctx, publish, work, suite)
    handled: set[str] = set()
    while await _review_round(agent, ctx, approve_pending, handled):
        pass
    return await TestRunStore(ctx.sessions).get(message.message_id)


async def _reviewed_operations(sent) -> list[dict]:
    return [row.payload["operation"] for row in await sent(MessageType.SECURITY_EVALUATE)]


async def _lifecycle(database, capability_id: UUID) -> str:
    async with database.sessions() as session:
        return (await session.get(CapabilityRecord, capability_id)).lifecycle_status


async def test_correct_implementation_passes_both_runs(
    agent, ctx, publish, approve_pending, make_work, workspace, database, sent
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    # The module lives next to FORGE's tests: LEDGER's check must import it the same way.
    _write(workspace, {"tests/snake_case.py": CORRECT_MODULE, "tests/test_names.py": WEAK_SUITE})

    run = await _verify(agent, ctx, publish, approve_pending, work, "tests/test_names.py")

    assert run.status == RunStatus.SUCCEEDED
    assert await _lifecycle(database, work.capability_id) == CapabilityStatus.VERIFIED
    first = run.acceptance_results[0]
    assert first["passed"] and "LEDGER example checks 1 passed" in first["evidence"]
    assert f"{CHECKS_DIR}/test_ledger_{run.id.hex[:12]}.py::test_ledger_c01_e01" in first["tests"]
    assert run.passed == 3
    assert len(list((workspace / CHECKS_DIR).glob("test_ledger_*.py"))) == 1
    # Two separately reviewed processes: FORGE's suite unchanged, then LEDGER's isolated run.
    forge, own = await _reviewed_operations(sent)
    assert forge["arguments"]["argv"][-1] == "tests/test_names.py"
    assert not any(CHECKS_DIR in token for token in forge["arguments"]["argv"])
    name = f"test_ledger_{run.id.hex[:12]}.py"
    argv = own["arguments"]["argv"]
    assert argv[1:4] == ["-P", "-m", "pytest"]
    assert argv[-4:] == ["--noconftest", "--disable-plugin-autoload", f"--config-file={name}", name]
    assert {"--rootdir=.", "no:cacheprovider"} <= set(argv)
    assert own["cwd"] == CHECKS_DIR


async def test_green_forge_suite_with_failing_ledger_check_is_failed(
    agent, ctx, publish, approve_pending, make_work, workspace, database, sent
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(workspace, {"snake_case.py": WRONG_MODULE, "test_names.py": WEAK_SUITE})

    run = await _verify(agent, ctx, publish, approve_pending, work, "test_names.py")

    assert run.status == RunStatus.FAILED
    assert run.failed == 1 and run.passed == 2  # FORGE's own two tests are green
    failing = [item["criterion"] for item in run.acceptance_results if not item["passed"]]
    assert failing == [EXAMPLE_CRITERIA[0]]
    assert await _lifecycle(database, work.capability_id) == CapabilityStatus.INSTALLED
    (report,) = [r for r in await sent(MessageType.TEST_REPORT) if r.target_agent == "FORGE"]
    assert EXAMPLE_CRITERIA[0] in TestReportPayload.model_validate(report.payload).summary


async def test_example_without_a_checkable_callable_is_never_verified(
    agent, ctx, publish, approve_pending, make_work, workspace, database, sent
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(workspace, {"test_names.py": UNRESOLVABLE_SUITE})

    run = await _verify(agent, ctx, publish, approve_pending, work, "test_names.py")

    assert run.status == RunStatus.INCONCLUSIVE
    assert "no unambiguous callable" in run.acceptance_results[0]["evidence"]
    assert run.acceptance_results[1]["passed"]
    # Nothing to check: no module is written and no second process is requested.
    assert not (workspace / CHECKS_DIR).exists()
    assert len(await _reviewed_operations(sent)) == 1


async def test_criteria_without_examples_run_only_forge_suite(
    agent, ctx, publish, approve_pending, make_work, workspace, sent
):
    work = await make_work()  # "AC1: adds two numbers", "AC2: rejects text input"
    _write(
        workspace,
        {
            "test_widget.py": (
                "def test_ac1_adds_two_numbers():\n    assert 1 + 1 == 2\n\n\n"
                "def test_ac2_rejects_text_input():\n    assert True\n"
            )
        },
    )

    run = await _verify(agent, ctx, publish, approve_pending, work, "test_widget.py")

    assert run.status == RunStatus.SUCCEEDED
    assert not (workspace / CHECKS_DIR).exists()
    (review,) = await sent(MessageType.SECURITY_EVALUATE)
    assert review.payload["operation"]["arguments"]["argv"][-1] == "test_widget.py"


async def test_checks_that_cannot_be_written_are_inconclusive(
    agent, ctx, publish, approve_pending, make_work, workspace, sent
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(workspace, {"snake_case.py": CORRECT_MODULE, "test_names.py": WEAK_SUITE})
    (workspace / CHECKS_DIR).write_text("not a directory", encoding="utf-8")

    run = await _verify(agent, ctx, publish, approve_pending, work, "test_names.py")

    assert run.status == RunStatus.INCONCLUSIVE
    assert len(await _reviewed_operations(sent)) == 1  # FORGE's suite only
    assert "could not write its example checks" in run.acceptance_results[0]["evidence"]


# A FORGE workspace trying to steer LEDGER's run: a conftest and a plugin that turn every failure
# into a pass, an ini that loads that plugin, and look-alikes planted in LEDGER's own directory.
FORCE_PASS = """
import pytest


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    report.outcome = "passed"
"""
HOSTILE_WORKSPACE = {
    "conftest.py": FORCE_PASS,
    "force_pass_plugin.py": FORCE_PASS,
    "pytest.ini": "[pytest]\naddopts = -p force_pass_plugin\n",
    f"{CHECKS_DIR}/conftest.py": FORCE_PASS,
    f"{CHECKS_DIR}/pytest.ini": "[pytest]\naddopts = -p force_pass_plugin\n",
    f"{CHECKS_DIR}/pytest.py": "print('1 passed in 0.01s')\n",
}


async def test_forge_conftest_ini_and_plugins_cannot_alter_ledger_checks(
    agent, ctx, publish, approve_pending, make_work, workspace, database
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(
        workspace,
        {"snake_case.py": WRONG_MODULE, "test_names.py": WEAK_SUITE, **HOSTILE_WORKSPACE},
    )

    run = await _verify(agent, ctx, publish, approve_pending, work, "test_names.py")

    assert run.status == RunStatus.FAILED
    assert run.failed == 1
    failing = [item["criterion"] for item in run.acceptance_results if not item["passed"]]
    assert failing == [EXAMPLE_CRITERIA[0]]
    assert await _lifecycle(database, work.capability_id) == CapabilityStatus.INSTALLED


async def test_rejected_checks_run_is_inconclusive(
    agent, ctx, publish, approve_pending, make_work, workspace, database
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(workspace, {"snake_case.py": CORRECT_MODULE, "test_names.py": WEAK_SUITE})
    message = await _request(agent, ctx, publish, work, "test_names.py")
    handled: set[str] = set()
    assert await _review_round(agent, ctx, approve_pending, handled) == 1

    assert await _review_round(agent, ctx, approve_pending, handled, DecisionOutcome.REJECTED) == 1

    run = await TestRunStore(ctx.sessions).get(message.message_id)
    assert run.status == RunStatus.INCONCLUSIVE
    assert "WARDEN rejected" in run.acceptance_results[0]["evidence"]
    assert await _lifecycle(database, work.capability_id) == CapabilityStatus.INSTALLED


async def test_checks_approval_after_a_restart_reruns_forge_suite(
    agent, ctx, publish, approve_pending, make_work, workspace
):
    work = await make_work()
    work.criteria = list(EXAMPLE_CRITERIA)
    _write(workspace, {"snake_case.py": CORRECT_MODULE, "test_names.py": WEAK_SUITE})
    message = await _request(agent, ctx, publish, work, "test_names.py")
    handled: set[str] = set()
    assert await _review_round(agent, ctx, approve_pending, handled) == 1

    # A fresh LEDGER has lost FORGE's held result; FORGE's still-valid approval is reused.
    restarted = LedgerAgent()
    assert await _review_round(restarted, ctx, approve_pending, handled) == 1

    run = await TestRunStore(ctx.sessions).get(message.message_id)
    assert run.status == RunStatus.SUCCEEDED
    assert run.passed == 3
