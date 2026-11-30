"""Chat threads: each user turn becomes an objective the agents develop end to end.

Posting a message persists the turn and publishes ``objective.create`` from MUSE (the user's
channel) to ORCHESTR, exactly like ``POST /objectives``. The thread view joins each turn with
its objective, the agents' tasks, a readable activity timeline and MUSE's final answer.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aether.chat.code import read_reported_files, workspace_id
from aether.chat.intake import is_status_question, parse_message
from aether.communication.bus import MessageBus
from aether.communication.contracts import (
    ObjectiveCreatePayload,
    ObjectiveState,
    ObjectiveUpdatePayload,
    build_message,
)
from aether.communication.messages import AgentId, MessageType
from aether.storage.models import (
    ChatMessageRecord,
    EventRecord,
    InteractionDirection,
    InteractionRecord,
    MessageRecord,
    ObjectiveRecord,
    RunStatus,
    TaskRecord,
    TestRunRecord,
)

TIMELINE_LIMIT = 80
CHAT_PRIORITY = 70
# Event families worth showing to the user; message plumbing and spool noise are left out.
_TIMELINE_PREFIXES = (
    "objective.",
    "task.",
    "research.",
    "requirement.",
    "security.",
    "workflow.",
    "skill.",
    "capability.",
    "test.",
    "execution.",
    "verification.",
    "implementation.",
)
_HIDDEN = frozenset({"task.control_requested", "task.control_resolved"})
# action -> (status asked of ORCHESTR, statuses it is allowed from, thread note, default reason)
OBJECTIVE_ACTIONS = {
    "cancel": (
        ObjectiveState.CANCELLED,
        frozenset({"active", "blocked", "paused"}),
        "Cancelling this request.",
        "Cancelled by the user from the Build chat",
    ),
    "resume": (
        ObjectiveState.ACTIVE,
        frozenset({"blocked", "paused"}),
        "Resuming this request.",
        "Resumed by the user from the Build chat",
    ),
}


class ChatService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        bus: MessageBus,
        *,
        workspace_dir: Path | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.sessions = sessions
        self.bus = bus
        self.workspace_dir = workspace_dir
        self.clock = clock

    async def post(self, text: str, thread_id: UUID | None = None) -> dict[str, Any]:
        thread_id = thread_id or uuid4()
        if is_status_question(text):
            return await self._answer_status(text, thread_id)
        request = parse_message(text)
        payload = ObjectiveCreatePayload(
            title=request.title,
            description=request.description,
            priority=CHAT_PRIORITY,
            completion_criteria=request.criteria,
            reference_urls=request.reference_urls,
            rationale="Requested by the user in chat",
        )
        message = build_message(AgentId.MUSE, AgentId.ORCHESTR, payload)
        async with self.sessions() as session, session.begin():
            turn = ChatMessageRecord(
                thread_id=thread_id,
                role="user",
                text=text.strip(),
                correlation_id=message.correlation_id,
                created_at=self.clock(),
            )
            session.add(turn)
            await session.flush()
            turn_id = turn.id
        await self.bus.publish(message)
        return {
            "thread_id": thread_id,
            "message_id": turn_id,
            "correlation_id": message.correlation_id,
            "title": request.title,
            "criteria": request.criteria,
            "reference_urls": request.reference_urls,
            "status": "queued",
        }

    async def _answer_status(self, text: str, thread_id: UUID) -> dict[str, Any]:
        """Answer "any update?" from the thread's own objectives instead of building something."""
        async with self.sessions() as session, session.begin():
            earlier = list(
                await session.scalars(
                    select(ChatMessageRecord)
                    .where(
                        ChatMessageRecord.thread_id == thread_id,
                        ChatMessageRecord.correlation_id.is_not(None),
                    )
                    .order_by(ChatMessageRecord.created_at)
                )
            )
            lines = []
            for turn in earlier[-5:]:
                objective = await self._objective_for(session, turn.correlation_id)  # type: ignore[arg-type]
                if objective is None:
                    lines.append(f"- {turn.text[:80]}: queued for ORCHESTR")
                    continue
                tasks = list(
                    await session.scalars(
                        select(TaskRecord).where(TaskRecord.objective_id == objective.id)
                    )
                )
                lines.append(f"- {objective.title[:100]}: {objective.status}. {progress(tasks)}")
            reply = (
                "Here is where things stand:\n" + "\n".join(lines)
                if lines
                else "Nothing is being built in this conversation yet. Tell me what to build."
            )
            now = self.clock()
            question = ChatMessageRecord(
                thread_id=thread_id, role="user", text=text.strip(), created_at=now
            )
            answer = ChatMessageRecord(
                thread_id=thread_id,
                role="aether",
                text=reply,
                # Strictly after the question so the thread always reads in order.
                created_at=now + timedelta(microseconds=1),
            )
            session.add_all([question, answer])
            await session.flush()
            turn_id = question.id
        return {
            "thread_id": thread_id,
            "message_id": turn_id,
            "status": "answered",
            "answer": reply,
        }

    async def control(
        self, objective_id: UUID, action: str, reason: str | None = None
    ) -> dict[str, Any]:
        """Cancel or resume a chat-created objective by asking ORCHESTR, like any status change.

        ``LookupError`` when no chat turn created the objective; ``ValueError`` when its
        current status does not allow the action.
        """
        wanted, allowed, notice, default_reason = OBJECTIVE_ACTIONS[action]
        async with self.sessions() as session:
            objective = await session.get(ObjectiveRecord, objective_id)
            if objective is None:
                raise LookupError("unknown objective")
            created = await session.scalar(
                select(EventRecord.correlation_id)
                .where(
                    EventRecord.event_type == "objective.created",
                    EventRecord.objective_id == objective_id,
                )
                .limit(1)
            )
            origin = (
                await session.scalar(
                    select(ChatMessageRecord)
                    .where(ChatMessageRecord.correlation_id == created)
                    .limit(1)
                )
                if created is not None
                else None
            )
            if origin is None:
                raise LookupError("not a chat objective")
            if objective.status not in allowed:
                raise ValueError(f"cannot {action} an objective that is {objective.status}")
            thread_id = origin.thread_id
        payload = ObjectiveUpdatePayload(
            objective_id=objective_id, status=wanted, reason=reason or default_reason
        )
        message = build_message(
            AgentId.MUSE,
            AgentId.ORCHESTR,
            payload,
            objective_id=objective_id,
            correlation_id=created,
        )
        await self.bus.publish(message)
        async with self.sessions() as session, session.begin():
            session.add(
                ChatMessageRecord(
                    thread_id=thread_id, role="aether", text=notice, created_at=self.clock()
                )
            )
        return {"objective_id": objective_id, "action": action, "status": "queued"}

    async def threads(self, limit: int = 30) -> list[dict[str, Any]]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(ChatMessageRecord)
                .where(ChatMessageRecord.role == "user")
                .order_by(ChatMessageRecord.created_at.desc())
                .limit(limit * 5)
            )
            latest: dict[UUID, ChatMessageRecord] = {}
            for row in rows:
                latest.setdefault(row.thread_id, row)
        return [
            {"thread_id": thread, "last_message": row.text[:160], "updated_at": row.created_at}
            for thread, row in list(latest.items())[:limit]
        ]

    async def thread(self, thread_id: UUID) -> dict[str, Any]:
        async with self.sessions() as session:
            turns = list(
                await session.scalars(
                    select(ChatMessageRecord)
                    .where(ChatMessageRecord.thread_id == thread_id)
                    .order_by(ChatMessageRecord.created_at, ChatMessageRecord.id)
                )
            )
            if not turns:
                raise LookupError("unknown chat thread")
            return {
                "thread_id": thread_id,
                "turns": [await self._turn(session, turn) for turn in turns],
            }

    async def _turn(self, session: AsyncSession, turn: ChatMessageRecord) -> dict[str, Any]:
        view: dict[str, Any] = {
            "id": turn.id,
            "role": turn.role,
            "text": turn.text,
            "created_at": turn.created_at,
            "objective": None,
        }
        if turn.role != "user" or turn.correlation_id is None:
            # A reply, or a question AETHER answered straight away: nothing is being built.
            view["status"] = "answered"
            return view
        objective = await self._objective_for(session, turn.correlation_id)
        if objective is None:
            view["status"] = "queued"
            return view
        tasks = list(
            await session.scalars(
                select(TaskRecord)
                .where(TaskRecord.objective_id == objective.id)
                .order_by(TaskRecord.created_at, TaskRecord.id)
            )
        )
        events = list(
            await session.scalars(
                select(EventRecord)
                .where(EventRecord.objective_id == objective.id)
                .order_by(EventRecord.created_at.desc(), EventRecord.id)
                .limit(TIMELINE_LIMIT * 3)
            )
        )
        answer = await session.scalar(
            select(InteractionRecord)
            .where(
                InteractionRecord.objective_id == objective.id,
                InteractionRecord.direction == InteractionDirection.OUTBOUND.value,
            )
            .order_by(InteractionRecord.occurred_at.desc())
            .limit(1)
        )
        view["status"] = objective.status
        status_reason = None
        if objective.status in ("blocked", "paused"):
            changed = await session.scalar(
                select(EventRecord)
                .where(
                    EventRecord.objective_id == objective.id,
                    EventRecord.event_type == "objective.status_changed",
                )
                .order_by(EventRecord.created_at.desc(), EventRecord.id.desc())
                .limit(1)
            )
            reason = (changed.payload or {}).get("reason") if changed is not None else None
            status_reason = str(reason)[:300] if reason else None
        view["objective"] = {
            "id": objective.id,
            "title": objective.title,
            "status": objective.status,
            "status_reason": status_reason,
            "completion_criteria": list(objective.completion_criteria or []),
            "reference_urls": list(objective.reference_urls or []),
            "created_at": objective.created_at,
        }
        view["tasks"] = [
            {
                "id": task.id,
                "title": task.title,
                "agent": task.assigned_agent,
                "state": task.state,
                "updated_at": task.updated_at,
            }
            for task in tasks
        ]
        shown = [event for event in events if _visible(event.event_type)][:TIMELINE_LIMIT]
        view["timeline"] = [timeline_entry(event) for event in reversed(shown)]
        view["answer"] = (
            {"text": answer.summary, "at": answer.occurred_at} if answer is not None else None
        )
        view["code"] = await self._code(session, tasks)
        return view

    async def _code(self, session: AsyncSession, tasks: list[TaskRecord]) -> dict[str, Any] | None:
        """The files FORGE's latest successful attempt reported, with LEDGER's verdict."""
        if self.workspace_dir is None:
            return None
        forge = {task.id for task in tasks if task.assigned_agent == "FORGE"}
        if not forge:
            return None
        results = await session.scalars(
            select(MessageRecord)
            .where(
                MessageRecord.message_type == MessageType.EXECUTION_RESULT.value,
                MessageRecord.source_agent == AgentId.FORGE.value,
                MessageRecord.task_id.in_(forge),
            )
            .order_by(MessageRecord.timestamp.desc(), MessageRecord.id)
        )
        latest = next(
            (
                row
                for row in results
                if (row.payload or {}).get("status") == RunStatus.SUCCEEDED.value
            ),
            None,
        )
        if latest is None or latest.task_id is None:
            return None
        payload = latest.payload or {}
        outputs = payload.get("outputs")
        # Only the task's own workspace is ever read; a different reported id shows nothing.
        workspace = workspace_id(outputs.get("workspace") if isinstance(outputs, dict) else None)
        reported = payload.get("artifacts")
        if workspace != latest.task_id or not isinstance(reported, list):
            return None
        shown = await asyncio.to_thread(
            read_reported_files, self.workspace_dir, latest.task_id, reported
        )
        run = await session.scalar(
            select(TestRunRecord)
            .where(TestRunRecord.task_id == latest.task_id)
            .order_by(TestRunRecord.started_at.desc())
            .limit(1)
        )
        shown["verdict"] = (
            {
                "verdict": run.verdict,
                "status": run.status,
                "passed": run.passed,
                "failed": run.failed,
                "errors": run.errors,
            }
            if run is not None
            else None
        )
        return shown if shown["files"] else None

    @staticmethod
    async def _objective_for(session: AsyncSession, correlation_id: UUID) -> ObjectiveRecord | None:
        objective_id = await session.scalar(
            select(EventRecord.objective_id)
            .where(
                EventRecord.event_type == "objective.created",
                EventRecord.correlation_id == correlation_id,
            )
            .limit(1)
        )
        return await session.get(ObjectiveRecord, objective_id) if objective_id else None


_STATE_WORDS = {
    "completed": "done",
    "running": "working now",
    "ready": "about to start",
    "scheduled": "about to start",
    "pending": "waiting for earlier steps",
    "waiting_for_approval": "waiting for WARDEN's approval",
    "waiting_for_verification": "waiting for LEDGER",
    "blocked": "blocked",
    "failed": "failed",
    "cancelled": "cancelled",
}


def progress(tasks: list[TaskRecord]) -> str:
    """One sentence per agent: the state of its most recent step."""
    latest: dict[str, TaskRecord] = {}
    for task in sorted(tasks, key=lambda item: item.created_at):
        latest[str(task.assigned_agent or "ORCHESTR")] = task
    if not latest:
        return "ORCHESTR is planning the work."
    done = sum(1 for task in tasks if task.state == "completed")
    parts = [
        f"{agent} {_STATE_WORDS.get(task.state, task.state)}" for agent, task in latest.items()
    ]
    return f"{done} of {len(tasks)} steps done; " + ", ".join(parts) + "."


def _visible(event_type: str) -> bool:
    return event_type.startswith(_TIMELINE_PREFIXES) and event_type not in _HIDDEN


_SUMMARY_KEYS = (
    "summary",
    "title",
    "reason",
    "detail",
    "workflow",
    "skill",
    "to_status",
    "status",
    "outcome",
    "host",
    "operation",
)


def timeline_entry(event: EventRecord) -> dict[str, Any]:
    """A compact, display-ready line; the payload is reduced to one short detail."""
    payload = event.payload or {}
    detail = ""
    for key in _SUMMARY_KEYS:
        value = payload.get(key)
        if isinstance(value, str | int | float) and str(value).strip():
            detail = str(value)
            break
    return {
        "at": event.created_at,
        "actor": event.actor,
        "type": event.event_type,
        "detail": " ".join(detail.split())[:240],
        "task_id": event.task_id,
    }
