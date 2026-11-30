"""``aether status``: a read-only plain-text summary over a seeded SQLite database."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlite_schema import schema_database, sqlite_url

from aether import main as cli
from aether.agents.muse.schemas import CommunicationPreferences, HandoffOptions
from aether.agents.muse.workflow import render_message
from aether.communication.contracts import CommunicationRequestPayload
from aether.status_view import _first_content_line, ago, format_status_lines, status_report
from aether.storage.models import (
    AuthorizationRequestRecord,
    InteractionRecord,
    ObjectiveRecord,
    TaskRecord,
)

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


def minutes(count: int) -> datetime:
    return NOW - timedelta(minutes=count)


async def seed(sessions) -> None:
    async with sessions() as session, session.begin():
        build = ObjectiveRecord(title="Build the thing", status="active", updated_at=minutes(5))
        stuck = ObjectiveRecord(title="Stuck thing", status="blocked", updated_at=minutes(180))
        old = ObjectiveRecord(title="Old thing", status="completed", updated_at=minutes(1))
        session.add_all([build, stuck, old])
        await session.flush()
        for offset, (agent, state, title) in enumerate(
            (
                ("SCOUT", "completed", "research"),
                ("FORGE", "completed", "first draft"),
                ("FORGE", "running", "second draft"),
                ("LEDGER", "pending", "verify"),
            )
        ):
            session.add(
                TaskRecord(
                    objective_id=build.id,
                    title=title,
                    description="SECRET-DESCRIPTION",
                    last_error="SECRET-ERROR",
                    assigned_agent=agent,
                    state=state,
                    created_at=minutes(60 - offset),
                )
            )
        session.add(
            TaskRecord(
                objective_id=stuck.id,
                title="install tool",
                assigned_agent="FORGE",
                state="waiting_for_approval",
            )
        )
        session.add(
            TaskRecord(
                objective_id=old.id, title="finished", assigned_agent="WARDEN", state="completed"
            )
        )
        for index in range(7):
            session.add(
                InteractionRecord(
                    channel="chat",
                    direction="outbound",
                    summary=f"\n  Answer {index} first line\nsecond line",
                    objective_id=old.id if index == 6 else None,
                    occurred_at=minutes(100 - index),
                )
            )
        session.add(
            InteractionRecord(
                channel="chat", direction="inbound", summary="a user message", occurred_at=NOW
            )
        )
        session.add(
            AuthorizationRequestRecord(
                objective_id=stuck.id,
                question="Allow access to example.org?",
                status="pending",
                requested_at=minutes(120),
            )
        )
        session.add(
            AuthorizationRequestRecord(
                question="Expired question",
                status="pending",
                expires_at=datetime(2020, 1, 1, tzinfo=UTC),
            )
        )
        session.add(AuthorizationRequestRecord(question="Answered question", status="approved"))


@pytest.fixture
def seeded_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "status.db"
    database = schema_database(path)
    asyncio.run(seed(database.sessions))
    asyncio.run(database.close())
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AETHER_DATABASE_URL", sqlite_url(path))
    monkeypatch.setenv("AETHER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AETHER_LOG_DIR", str(tmp_path / "logs"))
    return path


async def test_report_lists_active_and_blocked_objectives_with_agent_steps(tmp_path) -> None:
    database = schema_database(tmp_path / "report.db")
    try:
        await seed(database.sessions)
        report = await status_report(database.sessions, now=NOW)
    finally:
        await database.close()

    assert [(o["title"], o["status"]) for o in report["objectives"]] == [
        ("Build the thing", "active"),
        ("Stuck thing", "blocked"),
    ]
    steps = {step["agent"]: step["label"] for step in report["objectives"][0]["agents"]}
    assert steps == {"SCOUT": "done", "FORGE": "working now", "LEDGER": "waiting"}
    assert [step["agent"] for step in report["objectives"][0]["agents"]] == [
        "SCOUT",
        "FORGE",
        "LEDGER",
    ]
    assert "SECRET" not in str(report)


async def test_report_answers_are_the_five_latest_first_lines(tmp_path) -> None:
    database = schema_database(tmp_path / "answers.db")
    try:
        await seed(database.sessions)
        report = await status_report(database.sessions, now=NOW)
    finally:
        await database.close()

    assert [a["first_line"] for a in report["answers"]] == [
        f"Answer {index} first line" for index in (6, 5, 4, 3, 2)
    ]
    assert "a user message" not in str(report["answers"])
    assert [a["title"] for a in report["answers"]] == ["Old thing"] + ["(no objective)"] * 4


async def test_report_waiting_covers_warden_and_open_user_questions(tmp_path) -> None:
    database = schema_database(tmp_path / "waiting.db")
    try:
        await seed(database.sessions)
        report = await status_report(database.sessions, now=NOW)
    finally:
        await database.close()

    warden = report["waiting"]["warden"]
    assert warden["count"] == 1 and warden["items"][0]["task"] == "install tool"
    user = report["waiting"]["user"]
    assert user["count"] == 1
    assert user["items"][0]["question"] == "Allow access to example.org?"
    assert user["items"][0]["objective"] == "Stuck thing"


async def test_empty_database_reports_nothing_pending(tmp_path) -> None:
    database = schema_database(tmp_path / "empty.db")
    try:
        report = await status_report(database.sessions, now=NOW)
    finally:
        await database.close()

    text = "\n".join(format_status_lines(report))
    assert "Nothing active or blocked right now." in text
    assert "None yet." in text
    assert "Nothing waiting for WARDEN." in text and "Nothing waiting for you." in text


@pytest.mark.parametrize(
    ("preferences", "expected"),
    [
        (CommunicationPreferences(), "Evaluated build B-12."),
        (CommunicationPreferences(formality="formal"), "Evaluated build B-12."),
    ],
)
def test_answer_first_line_skips_muse_headings(preferences, expected) -> None:
    request = CommunicationRequestPayload(
        what_happened="Evaluated build B-12.", verified=["12 tests passed."]
    )
    rendered = render_message(request, preferences, HandoffOptions())
    assert rendered.count("## What happened")
    assert _first_content_line(rendered) == expected


def test_first_content_line_skips_headings_and_list_dashes() -> None:
    assert _first_content_line("## What happened\n- Built it.\n- More") == "Built it."
    assert _first_content_line("# Title\n\n## Next\n") == ""
    assert _first_content_line("  plain first\nsecond") == "plain first"


def test_ago_uses_the_coarsest_unit() -> None:
    assert ago(NOW - timedelta(seconds=20), NOW) == "just now"
    assert ago(minutes(5), NOW) == "5m ago"
    assert ago(minutes(180), NOW) == "3h ago"
    assert ago(NOW - timedelta(days=2), NOW) == "2d ago"
    assert ago(NOW.replace(tzinfo=None), NOW) == "just now"


def test_cli_status_prints_a_plain_summary(seeded_database, capsys) -> None:
    cli.main(["status"])
    out = capsys.readouterr().out

    assert "[active] Build the thing" in out
    assert "SCOUT done, FORGE working now, LEDGER waiting" in out
    assert "[blocked] Stuck thing" in out
    assert "Answer 6 first line" in out and "second line" not in out
    assert "WARDEN: 1 item(s)" in out
    assert "Allow access to example.org?" in out
    assert "Old thing" not in out.split("Latest answers")[0]
    assert "SECRET" not in out


def test_cli_status_json_matches_the_report(seeded_database, capsys) -> None:
    cli.main(["status", "--json"])
    data = json.loads(capsys.readouterr().out)

    assert set(data) == {"generated_at", "objectives", "answers", "waiting"}
    assert [o["title"] for o in data["objectives"]] == ["Build the thing", "Stuck thing"]
    assert len(data["answers"]) == 5
    assert data["waiting"]["user"]["count"] == 1
    assert "SECRET" not in json.dumps(data)


def test_cli_status_failure_reports_without_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AETHER_DATABASE_URL", sqlite_url(tmp_path / "missing" / "none.db"))
    with pytest.raises(SystemExit) as exited:
        cli.main(["status"])
    assert exited.value.code == 1
    assert "Reading the status failed" in capsys.readouterr().err
