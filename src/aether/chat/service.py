"""Chat threads: each user turn becomes an objective the agents develop end to end.

Posting a message persists the turn and publishes ``objective.create`` from MUSE (the user's
channel) to ORCHESTR, exactly like ``POST /objectives``. The thread view joins each turn with
its objective, the agents' tasks, a readable activity timeline and MUSE's final answer.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aether.chat.intake import parse_message
from aether.communication.bus import MessageBus
from aether.communication.contracts import ObjectiveCreatePayload, build_message
from aether.communication.messages import AgentId
from aether.storage.models import (
    ChatMessageRecord,
    EventRecord,
    InteractionDirection,
    InteractionRecord,
    ObjectiveRecord,
    TaskRecord,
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


class ChatService:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        bus: MessageBus,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.sessions = sessions
        self.bus = bus
        self.clock = clock

    async def post(self, text: str, thread_id: UUID | None = None) -> dict[str, Any]:
        request = parse_message(text)
        thread_id = thread_id or uuid4()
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
        view["objective"] = {
            "id": objective.id,
            "title": objective.title,
            "status": objective.status,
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
        return view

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
