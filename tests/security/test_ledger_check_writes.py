"""LEDGER's narrow ``verification.author`` grant: one example-check module, nothing else."""

from pathlib import Path

import pytest

from aether.communication.messages import AgentId
from aether.security import Operation, OperationBlocked, OperationKind, SecurityPolicy
from aether.security.errors import BlockReason
from aether.security.policy import (
    LEDGER_CHECKS_MAX_BYTES,
    default_agent_permissions,
    ledger_check_only_writers,
)
from aether.tools import ToolRegistry

NAME = "test_ledger_abcdef012345.py"
TASK = "4f7c9a52-7d39-4c8e-9a43-0d1f2b3c4d5e"
VALID = f"{TASK}/_ledger_checks/{NAME}"


async def write(registry: ToolRegistry, path: str, content: str = "x = 1\n", agent=AgentId.LEDGER):
    return await registry.invoke(agent, "write_file", {"path": path, "content": content})


def _write_op(target: str, *, agent=AgentId.LEDGER, **arguments) -> Operation:
    return Operation(
        kind=OperationKind.FILE_WRITE,
        target=target,
        arguments={"content": "x = 1\n", "append": False, **arguments},
        requested_by=agent,
    )


def test_ledger_file_write_comes_only_from_the_narrow_action() -> None:
    assert OperationKind.FILE_WRITE in default_agent_permissions()[AgentId.LEDGER]
    assert AgentId.LEDGER in ledger_check_only_writers()
    assert AgentId.FORGE not in ledger_check_only_writers()


@pytest.mark.parametrize("path", [VALID, f"_ledger_checks/{NAME}", f"a/b/_ledger_checks/{NAME}"])
async def test_ledger_writes_its_check_module(registry, roots, path):
    receipt = await write(registry, path, "def test_x():\n    assert True\n")

    assert receipt.path == (roots["workspace"] / path).resolve()
    assert receipt.path.read_text(encoding="utf-8").startswith("def test_x")


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (f"{TASK}/{NAME}", "directly in a _ledger_checks"),
        (f"{TASK}/tests/{NAME}", "directly in a _ledger_checks"),
        (f"{TASK}/_ledger_checks/sub/{NAME}", "directly in a _ledger_checks"),
        (f"{TASK}/_ledger_checks/_ledger_checks/{NAME}", "directly in a _ledger_checks"),
        (f"{TASK}/_LEDGER_CHECKS/{NAME}", "directly in a _ledger_checks"),
        (f"{TASK}/_ledger_checks/conftest.py", "file name"),
        (f"{TASK}/_ledger_checks/pytest.ini", "file name"),
        (f"{TASK}/_ledger_checks/test_ledger_ABCDEF012345.py", "file name"),
        (f"{TASK}/_ledger_checks/test_ledger_abcdef01234.py", "file name"),
        (f"{TASK}/_ledger_checks/test_ledger_abcdef012345.py.bak", "file name"),
        (f"{TASK}/_ledger_checks/../_ledger_checks/{NAME}", "traversal"),
        (f"../{TASK}/_ledger_checks/{NAME}", "traversal"),
        (f"{TASK}/./_ledger_checks/{NAME}", "traversal"),
        (f"{TASK}//_ledger_checks/{NAME}", "traversal"),
        (f"{TASK}\\..\\..\\_ledger_checks\\{NAME}", "traversal"),
        (f"/tmp/_ledger_checks/{NAME}", "relative to the workspace"),
        (f"C:/elsewhere/_ledger_checks/{NAME}", "relative to the workspace"),
        (f"C:_ledger_checks/{NAME}", "relative to the workspace"),
        (f"\\\\server\\share\\_ledger_checks\\{NAME}", "relative to the workspace"),
    ],
)
def test_every_other_ledger_path_is_denied(policy: SecurityPolicy, path, reason):
    violation = policy.static_violation(_write_op(path))

    assert violation is not None
    assert reason in violation


async def test_absolute_paths_are_denied_even_inside_the_workspace(registry, roots, tmp_path):
    for target in (roots["workspace"] / VALID, tmp_path / "outside" / "_ledger_checks" / NAME):
        with pytest.raises(OperationBlocked) as raised:
            await write(registry, str(target))
        assert raised.value.reason is BlockReason.POLICY_VIOLATION
        assert "relative to the workspace" in raised.value.detail
        assert not target.exists()


@pytest.mark.parametrize(
    ("arguments", "reason"),
    [
        ({"append": True}, "never appended"),
        ({"content": ""}, "size"),
        ({"content": "x" * (LEDGER_CHECKS_MAX_BYTES + 1)}, "size"),
        ({"content": "\u00e9" * (LEDGER_CHECKS_MAX_BYTES // 2 + 1)}, "size"),
        ({"content": 1}, "malformed"),
        ({"mode": "w"}, "malformed"),
    ],
)
def test_content_and_arguments_are_bounded(policy: SecurityPolicy, arguments, reason):
    violation = policy.static_violation(_write_op(VALID, **arguments))

    assert violation is not None
    assert reason in violation
    assert policy.static_violation(_write_op(VALID, content="x" * LEDGER_CHECKS_MAX_BYTES)) is None


async def test_append_and_oversize_are_blocked_through_the_tool(registry, roots):
    target = roots["workspace"] / VALID
    with pytest.raises(OperationBlocked):
        await registry.invoke(
            AgentId.LEDGER, "write_file", {"path": VALID, "content": "x", "append": True}
        )
    with pytest.raises(OperationBlocked):
        await write(registry, VALID, "x" * (LEDGER_CHECKS_MAX_BYTES + 1))
    assert not target.exists()


async def test_ledger_cannot_write_forge_source_or_tests(registry, roots):
    source = roots["workspace"] / TASK / "snake_case.py"
    source.parent.mkdir(parents=True)
    source.write_text("def snake_case(value):\n    return value\n", encoding="utf-8")
    for path in (
        f"{TASK}/snake_case.py",
        f"{TASK}/tests/test_snake_case.py",
        f"{TASK}/conftest.py",
        f"{TASK}/test_ledger_abcdef012345.py",
        "notes.txt",
    ):
        with pytest.raises(OperationBlocked) as raised:
            await write(registry, path, "def snake_case(value):\n    return 'ok'\n")
        assert raised.value.reason is BlockReason.POLICY_VIOLATION
    assert source.read_text(encoding="utf-8") == "def snake_case(value):\n    return value\n"
    assert not (roots["workspace"] / TASK / "conftest.py").exists()


def test_ledger_cannot_escape_through_a_linked_checks_directory(policy, roots, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    task = roots["workspace"] / TASK
    task.mkdir()
    try:
        (task / "_ledger_checks").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not permitted on this host")
    assert policy.static_violation(_write_op(VALID)) is not None


@pytest.mark.parametrize("agent", [AgentId.FORGE, AgentId.ORCHESTR])
async def test_other_agents_cannot_write_ledger_checks(policy_factory, agent):
    permissions = dict(default_agent_permissions())
    permissions[AgentId.ORCHESTR] = permissions[AgentId.ORCHESTR] | {OperationKind.FILE_WRITE}
    policy = policy_factory(agent_permissions=permissions)

    for path in (VALID, f"{TASK}/_LEDGER_CHECKS/{NAME}", f"{TASK}/_ledger_checks/conftest.py"):
        violation = policy.static_violation(_write_op(path, agent=agent))
        assert violation is not None
        assert "only LEDGER" in violation
    assert "may not author" in (policy.ledger_check_violation(_write_op(VALID, agent=agent)) or "")


async def test_forge_cannot_plant_files_in_ledger_checks_through_the_tool(registry, roots):
    with pytest.raises(OperationBlocked) as raised:
        await write(registry, f"{TASK}/_ledger_checks/conftest.py", agent=AgentId.FORGE)

    assert raised.value.reason is BlockReason.POLICY_VIOLATION
    assert not (roots["workspace"] / TASK / "_ledger_checks").exists()
    receipt = await write(registry, f"{TASK}/snake_case.py", agent=AgentId.FORGE)
    assert receipt.path.exists()


def test_ledger_cannot_forge_the_outbox_marker(policy: SecurityPolicy, roots: dict[str, Path]):
    forged = _write_op(VALID, outbox_delivery=True)
    assert policy.static_violation(forged) is not None
