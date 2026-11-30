"""Read-only plain-text status: what AETHER is doing right now, straight from the database.

It needs no runtime and no LLM, has no write path, and exposes only titles, states, times and the
first line of user-facing answers: never task content, errors, costs or prices.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aether.observability.redaction import redact_string
from aether.storage.models import (
    AuthorizationRequestRecord,
    AuthorizationStatus,
    InteractionDirection,
    InteractionRecord,
    ObjectiveRecord,
    TaskRecord,
    TaskStatus,
)

OBJECTIVE_LIMIT = 20
ANSWER_LIMIT = 5
WAITING_LIMIT = 10
_LINE_CHARS = 160
_SHOWN_OBJECTIVES = ("active", "blocked")
_STEP_WORDS = {
    TaskStatus.COMPLETED: "done",
    TaskStatus.RUNNING: "working now",
    TaskStatus.RETRYING: "retrying",
    TaskStatus.READY: "about to start",
    TaskStatus.SCHEDULED: "about to start",
    TaskStatus.PENDING: "waiting",
    TaskStatus.WAITING_FOR_APPROVAL: "waiting for WARDEN",
    TaskStatus.WAITING_FOR_VERIFICATION: "waiting for LEDGER",
    TaskStatus.BLOCKED: "blocked",
    TaskStatus.PAUSED: "paused",
    TaskStatus.FAILED: "failed",
    TaskStatus.CANCELLED: "cancelled",
}
_FINISHED = (TaskStatus.COMPLETED.value, TaskStatus.FAILED.value, TaskStatus.CANCELLED.value)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _clean(text: str | None, limit: int = _LINE_CHARS) -> str:
    """The first non-empty line, redacted and shortened."""
    for line in (text or "").splitlines():
        if line.strip():
            line = redact_string(line.strip())
            return line if len(line) <= limit else line[: limit - 1] + "…"
    return ""


def _first_content_line(text: str | None) -> str:
    """Like ``_clean`` but skips markdown headings and drops a leading list dash.

    MUSE messages start with ``## What happened``; the first real line is the item below it.
    """
    lines = (text or "").splitlines()
    # Skip any fact-free opening line MUSE adds before the first section.
    start = next((i for i, line in enumerate(lines) if line.strip() == "## What happened"), 0)
    for line in lines[start:]:
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            stripped = stripped[2:].strip()
        if stripped:
            return _clean(stripped)
    return ""


def _title(text: str | None) -> str:
    return _clean(text, 100) or "(untitled)"


def ago(moment: datetime, now: datetime) -> str:
    seconds = max(0, int((now - _aware(moment)).total_seconds()))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return "just now"


def _step_state(task: TaskRecord) -> str:
    try:
        return _STEP_WORDS[TaskStatus(task.state)]
    except (KeyError, ValueError):
        return str(task.state)


def _agent_steps(tasks: list[TaskRecord]) -> list[dict[str, Any]]:
    """Each agent's most recent step, in the order the agents first appeared."""
    latest: dict[str, TaskRecord] = {}
    for task in sorted(tasks, key=lambda item: (_aware(item.created_at), str(item.id))):
        agent = str(task.assigned_agent or "ORCHESTR")
        latest.pop(agent, None)
        latest[agent] = task
    return [
        {"agent": agent, "state": task.state, "label": _step_state(task)}
        for agent, task in sorted(latest.items(), key=lambda pair: _aware(pair[1].created_at))
    ]


async def _objectives(session: AsyncSession, limit: int) -> list[dict[str, Any]]:
    rows = (
        await session.scalars(
            select(ObjectiveRecord)
            .where(ObjectiveRecord.status.in_(_SHOWN_OBJECTIVES))
            .order_by(ObjectiveRecord.updated_at.desc(), ObjectiveRecord.id)
            .limit(limit)
        )
    ).all()
    shown = []
    for objective in rows:
        tasks = list(
            await session.scalars(select(TaskRecord).where(TaskRecord.objective_id == objective.id))
        )
        shown.append(
            {
                "id": str(objective.id),
                "title": _title(objective.title),
                "status": objective.status,
                "changed_at": _aware(objective.updated_at),
                "agents": _agent_steps(tasks),
            }
        )
    return shown


async def _answers(session: AsyncSession, limit: int) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(InteractionRecord, ObjectiveRecord.title)
            .outerjoin(ObjectiveRecord, ObjectiveRecord.id == InteractionRecord.objective_id)
            .where(InteractionRecord.direction == InteractionDirection.OUTBOUND.value)
            .order_by(InteractionRecord.occurred_at.desc(), InteractionRecord.id)
            .limit(limit)
        )
    ).all()
    return [
        {
            "title": _title(title) if title else "(no objective)",
            "first_line": _first_content_line(interaction.summary),
            "at": _aware(interaction.occurred_at),
        }
        for interaction, title in rows
    ]


async def _waiting(session: AsyncSession, now: datetime, limit: int) -> dict[str, Any]:
    # An approval wait, or any task WARDEN itself still has to work on.
    warden_tasks = (
        await session.execute(
            select(TaskRecord, ObjectiveRecord.title)
            .join(ObjectiveRecord, ObjectiveRecord.id == TaskRecord.objective_id)
            .where(
                TaskRecord.state.not_in(_FINISHED),
                (TaskRecord.state == TaskStatus.WAITING_FOR_APPROVAL.value)
                | (TaskRecord.assigned_agent == "WARDEN"),
            )
            .order_by(TaskRecord.updated_at.desc(), TaskRecord.id)
        )
    ).all()
    requests = (
        await session.execute(
            select(AuthorizationRequestRecord, ObjectiveRecord.title)
            .outerjoin(
                ObjectiveRecord, ObjectiveRecord.id == AuthorizationRequestRecord.objective_id
            )
            .where(AuthorizationRequestRecord.status == AuthorizationStatus.PENDING.value)
            .order_by(AuthorizationRequestRecord.requested_at.desc())
        )
    ).all()
    user = [
        {
            "question": _clean(request.question),
            "objective": _title(title) if title else None,
            "since": _aware(request.requested_at),
        }
        for request, title in requests
        if request.expires_at is None or _aware(request.expires_at) > now
    ]
    return {
        "warden": {
            "count": len(warden_tasks),
            "items": [
                {"task": _title(task.title), "objective": _title(title), "state": task.state}
                for task, title in warden_tasks[:limit]
            ],
        },
        "user": {"count": len(user), "items": user[:limit]},
    }


async def status_report(
    sessions: async_sessionmaker[AsyncSession], *, now: datetime | None = None
) -> dict[str, Any]:
    """Everything ``aether status`` shows, as plain data (datetimes are timezone-aware)."""
    moment = now or datetime.now(UTC)
    async with sessions() as session:
        return {
            "generated_at": moment,
            "objectives": await _objectives(session, OBJECTIVE_LIMIT),
            "answers": await _answers(session, ANSWER_LIMIT),
            "waiting": await _waiting(session, moment, WAITING_LIMIT),
        }


def report_json(report: dict[str, Any]) -> dict[str, Any]:
    """``report`` with datetimes as ISO-8601 strings, ready for ``json.dumps``."""

    def convert(value: Any) -> Any:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, dict):
            return {key: convert(item) for key, item in value.items()}
        if isinstance(value, list):
            return [convert(item) for item in value]
        return value

    return convert(report)


def format_status_lines(report: dict[str, Any]) -> list[str]:
    """Plain-text rendering of ``status_report`` for terminals."""
    now = report["generated_at"]
    lines = ["Objectives"]
    if not report["objectives"]:
        lines.append("  Nothing active or blocked right now.")
    for objective in report["objectives"]:
        lines.append(
            f"  [{objective['status']}] {objective['title']} "
            f"(changed {ago(objective['changed_at'], now)})"
        )
        steps = ", ".join(f"{step['agent']} {step['label']}" for step in objective["agents"])
        lines.append(f"    {steps or 'no steps planned yet'}")
    lines.append("")
    lines.append("Latest answers")
    if not report["answers"]:
        lines.append("  None yet.")
    for answer in report["answers"]:
        lines.append(f"  {answer['title']} ({ago(answer['at'], now)}): {answer['first_line']}")
    lines.append("")
    waiting = report["waiting"]
    lines.append("Waiting")
    warden, user = waiting["warden"], waiting["user"]
    lines.append(
        f"  WARDEN: {warden['count']} item(s)"
        if warden["count"]
        else "  Nothing waiting for WARDEN."
    )
    for item in warden["items"]:
        lines.append(f"    {item['task']} ({item['objective']}): {item['state']}")
    lines.append(
        f"  You: {user['count']} question(s) need your answer"
        if user["count"]
        else "  Nothing waiting for you."
    )
    for item in user["items"]:
        about = f" [{item['objective']}]" if item["objective"] else ""
        lines.append(f"    {item['question']}{about} (asked {ago(item['since'], now)})")
    return lines


__all__ = ["ago", "format_status_lines", "report_json", "status_report"]
