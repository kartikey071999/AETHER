"""Build chat: the code FORGE reported writing is shown read-only, confined to its workspace."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from aether.chat.code import MAX_FILE_BYTES, MAX_FILES
from aether.storage.models import MessageRecord, TaskStatus, TestRunRecord
from aether.storage.repositories import ObjectiveRepository, TaskRepository

TEXT = "Build a slugify helper\n- lowercases input\n"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
SECRET = "TOP-SECRET-VALUE"


async def _populate(client, correlation_id, agent, results, verdict) -> UUID:
    sessions = client.app.state.services.database.sessions
    objective = await ObjectiveRepository(sessions).create(
        title="Build a slugify helper", created_by="MUSE", correlation_id=correlation_id
    )
    tasks = TaskRepository(sessions)
    task = await tasks.create(objective_id=objective, title="Implement", assigned_agent=agent)
    await tasks.transition(task, TaskStatus.READY, actor="ORCHESTR")
    async with sessions() as session, session.begin():
        for index, (status, artifacts) in enumerate(results):
            session.add(
                MessageRecord(
                    id=uuid4(),
                    source_agent="FORGE",
                    target_agent="LEDGER",
                    message_type="execution.result",
                    objective_id=objective,
                    task_id=task,
                    correlation_id=uuid4(),
                    timestamp=NOW + timedelta(minutes=index),
                    payload={
                        "task_id": str(task),
                        "status": status,
                        "artifacts": artifacts,
                        "outputs": {"workspace": str(task)},
                    },
                )
            )
        if verdict is not None:
            name, passed, failed = verdict
            session.add(
                TestRunRecord(
                    task_id=task,
                    suite="test_slug.py",
                    status="succeeded",
                    passed=passed,
                    failed=failed,
                    verdict=name,
                )
            )
    return task


def build(
    client,
    headers,
    *,
    agent: str = "FORGE",
    results: list[tuple[str, list[object]]] | None = None,
    verdict: tuple[str, int, int] | None = ("verified", 3, 0),
) -> tuple[str, UUID]:
    """A chat turn with an objective, one task, FORGE results (oldest first) and LEDGER's run."""
    queued = client.post("/chat/messages", headers=headers, json={"text": TEXT}).json()
    task = client.portal.call(
        _populate, client, UUID(queued["correlation_id"]), agent, results or [], verdict
    )
    return queued["thread_id"], task


@pytest.fixture
def root(client) -> Path:
    path = client.app.state.services.settings.workspace_dir
    path.mkdir(parents=True, exist_ok=True)
    return path


def write(root: Path, task: UUID, name: str, data: str | bytes) -> Path:
    path = root / str(task) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def code_of(client, thread_id: str) -> dict | None:
    [*_, turn] = client.get(f"/chat/threads/{thread_id}").json()["turns"]
    return turn["code"]


def log_of(client, thread_id: str) -> str:
    return client.get("/dashboard/chat/log", params={"thread": thread_id}).text


def reported(client, headers, root, artifacts, files=None) -> str:
    """A FORGE turn that reported ``artifacts`` after writing ``files``; returns the thread id."""
    thread, task = build(client, headers, results=[("succeeded", artifacts)])
    for name, data in (files or {}).items():
        write(root, task, name, data)
    return thread


def test_reported_files_are_shown_escaped_collapsed_with_ledgers_verdict(
    client, admin_headers, root
) -> None:
    hostile = "def slug():\n    return '<script>alert(1)</script>'\n"
    other = "# <img src=x onerror=alert(1)>"
    thread = reported(
        client,
        admin_headers,
        root,
        ["slug.py", "a&b'.md"],
        {"slug.py": hostile, "a&b'.md": other},
    )
    code = code_of(client, thread)
    assert [(f["path"], f["size"]) for f in code["files"]] == [
        ("slug.py", len(hostile)),
        ("a&b'.md", len(other)),
    ]
    assert code["verdict"]["verdict"] == "verified" and code["omitted"] == 0

    html = log_of(client, thread)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<script>alert" not in html
    assert "<img src=x" not in html and "a&amp;b&#x27;.md" in html
    assert html.count('<pre class="code">') == 2
    assert '<details class="code-files" data-key="code-' in html and 'code-files" open' not in html
    assert "LEDGER: verified (3 passed, 0 failed)" in html


def test_only_the_latest_successful_attempt_is_shown_and_unreported_files_are_not(
    client, admin_headers, root
) -> None:
    thread, task = build(
        client,
        admin_headers,
        results=[
            ("succeeded", ["old.py"]),
            ("succeeded", ["new.py"]),
            ("failed", ["broken.py"]),
        ],
        verdict=("failed", 1, 2),
    )
    for name in ("old.py", "new.py", "broken.py", "unreported.py"):
        write(root, task, name, f"# {name}\n")
    assert [f["path"] for f in code_of(client, thread)["files"]] == ["new.py"]
    html = log_of(client, thread)
    assert "# new.py" in html and "unreported" not in html and "broken" not in html
    assert "LEDGER: failed (1 passed, 2 failed)" in html


def test_absolute_path_inside_the_task_workspace_is_accepted(client, admin_headers, root) -> None:
    thread, task = build(client, admin_headers)
    path = write(root, task, "src/slug.py", "VALUE = 1\n")

    async def report():
        sessions = client.app.state.services.database.sessions
        async with sessions() as session, session.begin():
            session.add(
                MessageRecord(
                    id=uuid4(),
                    source_agent="FORGE",
                    target_agent="LEDGER",
                    message_type="execution.result",
                    task_id=task,
                    correlation_id=uuid4(),
                    timestamp=NOW,
                    payload={
                        "status": "succeeded",
                        "artifacts": [str(path.resolve())],
                        "outputs": {"workspace": str(task)},
                    },
                )
            )

    client.portal.call(report)
    files = code_of(client, thread)["files"]
    assert [(f["path"], f["content"]) for f in files] == [("src/slug.py", "VALUE = 1\n")]


def test_paths_outside_the_workspace_are_refused(client, admin_headers, root, tmp_path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text(SECRET)
    (root / "secret-too.txt").write_text(SECRET)
    sibling = root / str(uuid4())
    sibling.mkdir()
    (sibling / "other.py").write_text(SECRET)
    artifacts = [
        "../secret-too.txt",
        "secret-too.txt",
        str(secret),
        str(sibling / "other.py"),
        f"../{sibling.name}/other.py",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "bad\x00name.py",
        "ok.py",
    ]
    thread = reported(client, admin_headers, root, artifacts)
    thread_task = client.get(f"/chat/threads/{thread}").json()["turns"][-1]["tasks"][0]["id"]
    write(root, UUID(thread_task), "ok.py", "print('fine')\n")

    code = code_of(client, thread)
    shown = {f["path"]: f for f in code["files"]}
    assert shown["ok.py"]["content"] == "print('fine')\n"
    refused = [f for f in code["files"] if f["path"] != "ok.py"]
    assert len(refused) == len(artifacts) - 1
    assert all(f["content"] is None and f["note"] for f in refused)
    html = log_of(client, thread)
    assert SECRET not in html and SECRET not in str(code)
    assert html.count('<pre class="code">') == 1


def test_symlinks_and_non_regular_files_are_refused(client, admin_headers, root, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(SECRET)
    thread, task = build(
        client,
        admin_headers,
        results=[("succeeded", ["link.txt", "linked-dir/secret.txt", "folder", "real.py"])],
    )
    base = root / str(task)
    write(root, task, "real.py", "ok = True\n")
    (base / "folder").mkdir()
    try:
        (base / "link.txt").symlink_to(outside / "secret.txt")
        (base / "linked-dir").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need extra privileges on this platform")
    code = code_of(client, thread)
    by_path = {f["path"]: f for f in code["files"]}
    assert by_path["real.py"]["content"] == "ok = True\n"
    for name in ("link.txt", "secret.txt", "folder"):
        assert by_path[name]["content"] is None and by_path[name]["note"]
    assert SECRET not in str(code)


def test_hard_links_to_files_outside_the_workspace_are_refused(
    client, admin_headers, root, tmp_path
) -> None:
    outside = tmp_path / "outside.env"
    outside.write_text(SECRET)
    thread, task = build(client, admin_headers, results=[("succeeded", ["linked.env", "real.py"])])
    write(root, task, "real.py", "ok = True\n")
    try:
        os.link(outside, root / str(task) / "linked.env")
    except OSError:
        pytest.skip("this filesystem refuses hard links")
    code = code_of(client, thread)
    by_path = {f["path"]: f for f in code["files"]}
    assert by_path["real.py"]["content"] == "ok = True\n"
    assert (
        by_path["linked.env"]["content"] is None and "linked file" in by_path["linked.env"]["note"]
    )
    assert SECRET not in str(code) and SECRET not in log_of(client, thread)


def test_workspace_that_links_out_of_the_root_is_refused(
    client, admin_headers, root, tmp_path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "a.py").write_text(SECRET)
    thread, task = build(client, admin_headers, results=[("succeeded", ["a.py"])])
    try:
        os.symlink(elsewhere, root / str(task), target_is_directory=True)
    except OSError:
        pytest.skip("symlinks need extra privileges on this platform")
    assert SECRET not in str(code_of(client, thread))


def test_file_count_and_size_caps_and_binary_files(client, admin_headers, root) -> None:
    names = [f"f{index:02}.py" for index in range(MAX_FILES + 2)]
    files: dict[str, str | bytes] = {name: f"# {name}\n" for name in names}
    files["f00.py"] = "x" * (MAX_FILE_BYTES + 500)
    files["f01.py"] = b"\x89PNG\x00\x01binary"
    files["f02.py"] = b"caf\xe9 not utf-8"
    thread = reported(client, admin_headers, root, names, files)
    code = code_of(client, thread)
    assert len(code["files"]) == MAX_FILES and code["omitted"] == 2
    big, binary, latin = code["files"][:3]
    assert big["truncated"] and len(big["content"]) == MAX_FILE_BYTES
    assert big["size"] == MAX_FILE_BYTES + 500
    assert binary["content"] is None and "binary" in binary["note"]
    assert latin["content"] is None and "binary" in latin["note"]
    assert code["files"][3]["content"] == "# f03.py\n"
    html = log_of(client, thread)
    assert "truncated" in html and "2 more file(s)" in html
    assert f'<span class="count">{MAX_FILES + 2}</span>' in html


def test_multibyte_text_cut_at_the_cap_is_still_text(client, admin_headers, root) -> None:
    text = "é" * MAX_FILE_BYTES  # twice the cap in bytes, so it is cut inside the text
    thread = reported(client, admin_headers, root, ["wide.py"], {"wide.py": text})
    [shown] = code_of(client, thread)["files"]
    assert shown["truncated"] and shown["content"] == "é" * (MAX_FILE_BYTES // 2)


def test_no_code_for_unfinished_failed_or_non_forge_objectives(client, admin_headers, root) -> None:
    threads = []
    for agent, results in (
        ("FORGE", []),
        ("FORGE", [("failed", ["a.py"])]),
        ("LEDGER", [("succeeded", ["a.py"])]),
    ):
        thread, task = build(client, admin_headers, agent=agent, results=results)
        write(root, task, "a.py", "print(1)\n")
        threads.append(thread)
    for thread in threads:
        assert code_of(client, thread) is None
        html = log_of(client, thread)
        assert "Code FORGE wrote" not in html and "print(1)" not in html


def test_missing_files_are_noted_and_an_empty_report_shows_nothing(
    client, admin_headers, root
) -> None:
    thread = reported(client, admin_headers, root, ["gone.py"])
    [shown] = code_of(client, thread)["files"]
    assert shown["content"] is None and "no longer" in shown["note"]
    assert code_of(client, reported(client, admin_headers, root, [])) is None
