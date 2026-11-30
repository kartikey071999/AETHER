"""Hardening of the build chat code viewer: a swapped file and a foreign workspace show nothing."""

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from aether.chat import code
from aether.chat.code import read_reported_files
from aether.storage.models import MessageRecord, TaskStatus
from aether.storage.repositories import ObjectiveRepository, TaskRepository

SECRET = "TOP-SECRET-VALUE"


def test_file_swapped_after_the_check_is_not_read(tmp_path, monkeypatch) -> None:
    task = uuid4()
    workspace = tmp_path / str(task)
    workspace.mkdir()
    (workspace / "slug.py").write_text("VALUE = 1")
    swapped = tmp_path / "swapped.txt"
    swapped.write_text(SECRET)
    real_lstat = os.lstat

    def lstat_then_swap(path):
        result = real_lstat(path)
        if Path(path).name == "slug.py":
            os.replace(swapped, path)
        return result

    monkeypatch.setattr(code.os, "lstat", lstat_then_swap)
    [entry] = read_reported_files(tmp_path, task, ["slug.py"])["files"]

    assert entry["content"] is None and entry["note"] == code._CHANGED
    assert (workspace / "slug.py").read_text() == SECRET


def test_unswapped_file_is_still_read(tmp_path) -> None:
    task = uuid4()
    (tmp_path / str(task)).mkdir()
    (tmp_path / str(task) / "slug.py").write_text("VALUE = 1")

    [entry] = read_reported_files(tmp_path, task, ["slug.py"])["files"]

    assert entry["content"] == "VALUE = 1" and entry["note"] is None


Outputs = Callable[[UUID, UUID], dict | None]


async def _report(client, correlation_id: UUID, outputs: Outputs) -> tuple[UUID, UUID]:
    """Two FORGE tasks; the second reports ``outputs(task, other)`` with its result."""
    sessions = client.app.state.services.database.sessions
    objective = await ObjectiveRepository(sessions).create(
        title="Build a slugify helper", created_by="MUSE", correlation_id=correlation_id
    )
    tasks = TaskRepository(sessions)
    other = await tasks.create(objective_id=objective, title="Other", assigned_agent="FORGE")
    task = await tasks.create(objective_id=objective, title="Implement", assigned_agent="FORGE")
    await tasks.transition(task, TaskStatus.READY, actor="ORCHESTR")
    payload: dict = {"task_id": str(task), "status": "succeeded", "artifacts": ["slug.py"]}
    reported = outputs(task, other)
    if reported is not None:
        payload["outputs"] = reported
    async with sessions() as session, session.begin():
        session.add(
            MessageRecord(
                id=uuid4(),
                source_agent="FORGE",
                target_agent="LEDGER",
                message_type="execution.result",
                objective_id=objective,
                task_id=task,
                correlation_id=uuid4(),
                timestamp=datetime(2026, 1, 1, tzinfo=UTC),
                payload=payload,
            )
        )
    return task, other


def _code_for(client, headers, outputs: Outputs) -> dict | None:
    """The chat's code view when both tasks' workspaces hold a ``slug.py``."""
    queued = client.post("/chat/messages", headers=headers, json={"text": "Build a slug"}).json()
    task, other = client.portal.call(_report, client, UUID(queued["correlation_id"]), outputs)
    root = client.app.state.services.settings.workspace_dir
    for owner, text in ((task, "OWN = 1"), (other, SECRET)):
        (root / str(owner)).mkdir(parents=True, exist_ok=True)
        (root / str(owner) / "slug.py").write_text(text)
    [*_, turn] = client.get(f"/chat/threads/{queued['thread_id']}").json()["turns"]
    return turn["code"]


def test_workspace_of_another_task_is_not_shown(client, admin_headers) -> None:
    assert _code_for(client, admin_headers, lambda task, other: {"workspace": str(other)}) is None


def test_missing_or_malformed_workspace_is_not_shown(client, admin_headers) -> None:
    assert _code_for(client, admin_headers, lambda task, other: None) is None
    assert _code_for(client, admin_headers, lambda task, other: {}) is None
    assert _code_for(client, admin_headers, lambda task, other: {"workspace": "x"}) is None


def test_the_tasks_own_workspace_is_shown(client, admin_headers) -> None:
    shown = _code_for(client, admin_headers, lambda task, other: {"workspace": str(task)})

    assert shown is not None
    assert [f["content"] for f in shown["files"]] == ["OWN = 1"]
