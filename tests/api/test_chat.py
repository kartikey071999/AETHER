"""Chat API: a message is queued as a user objective; the thread shows the agents' work."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from aether.communication.contracts import validate_message
from aether.storage.models import InteractionRecord, MessageRecord, TaskStatus
from aether.storage.repositories import ObjectiveRepository, TaskRepository

TEXT = (
    "Add a word count capability following https://docs.python.org/3/library/stdtypes.html\n"
    "- splits on whitespace\n"
)


async def published(client) -> list[MessageRecord]:
    async with client.app.state.services.database.sessions() as session:
        return list(await session.scalars(select(MessageRecord)))


async def develop(client, correlation_id: UUID) -> UUID:
    """Stand-in for ORCHESTR and MUSE: create the objective, a task and the final answer."""
    sessions = client.app.state.services.database.sessions
    objective = await ObjectiveRepository(sessions).create(
        title="Add a word count capability",
        created_by="MUSE",
        completion_criteria=["splits on whitespace"],
        correlation_id=correlation_id,
        reference_urls=["https://docs.python.org/3/library/stdtypes.html"],
    )
    tasks = TaskRepository(sessions)
    task = await tasks.create(
        objective_id=objective, title="Implement: word count", assigned_agent="FORGE"
    )
    await tasks.transition(task, TaskStatus.READY, actor="ORCHESTR")
    async with sessions() as session, session.begin():
        session.add(
            InteractionRecord(
                channel="console",
                direction="outbound",
                summary="Done: word_count is verified by LEDGER.",
                objective_id=objective,
                occurred_at=datetime.now(UTC),
            )
        )
    return objective


def test_posting_requires_the_admin_token(client) -> None:
    assert client.post("/chat/messages", json={"text": "hi"}).status_code == 401
    assert client.portal.call(published, client) == []


def test_message_becomes_a_queued_user_objective(client, admin_headers) -> None:
    response = client.post("/chat/messages", headers=admin_headers, json={"text": TEXT})
    assert response.status_code == 202
    queued = response.json()
    assert queued["status"] == "queued" and queued["criteria"] == ["splits on whitespace"]
    assert queued["reference_urls"] == ["https://docs.python.org/3/library/stdtypes.html"]
    [record] = client.portal.call(published, client)
    message = client.app.state.services.bus._to_message(record, record.status)
    validate_message(message)
    assert (message.source_agent.value, message.target_agent.value) == ("MUSE", "ORCHESTR")
    assert message.payload["reference_urls"] == queued["reference_urls"]

    thread = client.get(f"/chat/threads/{queued['thread_id']}").json()
    [turn] = thread["turns"]
    assert turn["status"] == "queued" and turn["objective"] is None


def test_thread_view_shows_objective_tasks_timeline_and_answer(client, admin_headers) -> None:
    queued = client.post("/chat/messages", headers=admin_headers, json={"text": TEXT}).json()
    follow_up = client.post(
        "/chat/messages",
        headers=admin_headers,
        json={"text": "Also add a char count", "thread_id": queued["thread_id"]},
    ).json()
    assert follow_up["thread_id"] == queued["thread_id"]
    client.portal.call(develop, client, UUID(queued["correlation_id"]))

    thread = client.get(f"/chat/threads/{queued['thread_id']}").json()
    first, second = thread["turns"]
    assert first["objective"]["reference_urls"] == queued["reference_urls"]
    assert [(t["agent"], t["state"]) for t in first["tasks"]] == [("FORGE", "ready")]
    assert {"objective.created", "task.created"} <= {e["type"] for e in first["timeline"]}
    assert first["answer"]["text"] == "Done: word_count is verified by LEDGER."
    assert second["status"] == "queued"
    listed = client.get("/chat/threads").json()["items"]
    assert [item["thread_id"] for item in listed] == [queued["thread_id"]]


def test_unknown_thread_is_404_and_bad_input_is_not_echoed(client, admin_headers) -> None:
    assert client.get("/chat/threads/00000000-0000-0000-0000-000000000000").status_code == 404
    response = client.post("/chat/messages", headers=admin_headers, json={"text": "   "})
    assert response.status_code == 422
