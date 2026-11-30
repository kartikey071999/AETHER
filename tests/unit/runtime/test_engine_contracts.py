import json
from uuid import uuid4

from runtime_helpers import FakeMonitor, StubAgent, wait_until
from sqlalchemy import select

from aether.communication.messages import AgentId, AgentMessage, MessageType
from aether.runtime.engine import Engine, EngineLimits
from aether.runtime.scheduler import Scheduler, SchedulerPolicy
from aether.storage.models import EventRecord, MessageRecord

SECRET = "sk-super-secret-value"


def build_engine(sessions, agents) -> Engine:
    limits = EngineLimits(
        max_concurrent_tasks=2,
        scheduler_interval_seconds=0.02,
        message_poll_seconds=0.02,
        recovery_interval_seconds=0.05,
        lease_ttl_seconds=30.0,
        lease_renew_seconds=0.05,
        shutdown_timeout_seconds=0.1,
    )
    return Engine(
        sessions,
        agents,
        Scheduler(SchedulerPolicy(max_concurrent_tasks=4), sessions),
        FakeMonitor(),
        limits,
    )


def assign(*, source=AgentId.ORCHESTR, **payload_overrides) -> AgentMessage:
    payload = {
        "task_id": str(uuid4()),
        "objective_id": str(uuid4()),
        "title": "work",
        "assigned_agent": AgentId.FORGE.value,
    }
    payload.update(payload_overrides)
    return AgentMessage(
        source_agent=source,
        target_agent=AgentId.FORGE,
        message_type=MessageType.TASK_ASSIGN,
        payload=payload,
    )


async def settled(sessions) -> bool:
    async with sessions() as session:
        rows = await session.scalars(select(MessageRecord))
        return all(row.status in ("processed", "failed") for row in rows)


async def run_messages(sessions, agent, *messages: AgentMessage):
    engine = build_engine(sessions, [agent])
    for message in messages:
        await engine.bus.publish(message)
    await engine.start()
    try:
        await wait_until(lambda: settled(sessions))
    finally:
        await engine.stop()
    async with sessions() as session:
        statuses = {row.id: row.status for row in await session.scalars(select(MessageRecord))}
        failures = list(
            await session.scalars(
                select(EventRecord).where(EventRecord.event_type == "message.failed")
            )
        )
    return statuses, failures


async def test_route_violation_fails_the_message_and_the_loop_keeps_running(sessions) -> None:
    agent = StubAgent()
    bad = assign(source=AgentId.SCOUT)
    good = assign()

    statuses, failures = await run_messages(sessions, agent, bad, good)

    assert statuses == {bad.message_id: "failed", good.message_id: "processed"}
    assert [m.message_id for m in agent.handled] == [good.message_id]
    assert len(failures) == 1
    error = json.loads(failures[0].payload["error"])
    assert error["error"] == "contract_violation"
    assert error["violation"] == "RouteViolation"
    assert error["source_agent"] == "SCOUT"


async def test_invalid_payload_fails_without_echoing_values(sessions) -> None:
    agent = StubAgent()
    bad = assign(priority=SECRET)
    good = assign()

    statuses, failures = await run_messages(sessions, agent, bad, good)

    assert statuses == {bad.message_id: "failed", good.message_id: "processed"}
    assert [m.message_id for m in agent.handled] == [good.message_id]
    assert len(failures) == 1
    assert SECRET not in json.dumps(failures[0].payload)
    error = json.loads(failures[0].payload["error"])
    assert error["violation"] == "InvalidPayload"
    assert "priority" in error["detail"]
