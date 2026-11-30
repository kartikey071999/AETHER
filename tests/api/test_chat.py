"""Chat API: a message is queued as a user objective; the thread shows the agents' work."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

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


def test_build_page_renders_empty_state_composer_and_chat_script(client) -> None:
    from aether.api.dashboard import assets

    response = client.get("/dashboard/chat")
    html = response.text
    assert (
        response.status_code == 200
        and "script-src 'self'" in response.headers["content-security-policy"]
    )
    assert 'id="chat-form"' in html and "Tell AETHER what to build." in html
    assert f"/dashboard/static/chat.js?v={assets.asset('chat.js').version}" in html
    assert 'href="/dashboard/chat" aria-current=page' in html


def test_build_page_shows_the_thread_escaped(client, admin_headers) -> None:
    hostile = "<script>alert('x')</script> make a slugify helper\n- strips <b>tags</b>"
    queued = client.post("/chat/messages", headers=admin_headers, json={"text": hostile}).json()
    client.portal.call(develop, client, UUID(queued["correlation_id"]))
    html = client.get("/dashboard/chat", params={"thread": queued["thread_id"]}).text
    assert "<script>alert" not in html and "&lt;script&gt;alert" in html
    assert "FORGE" in html and "Done: word_count is verified by LEDGER." in html
    assert "docs.python.org" in html  # the reference page chip
    fragment = client.get("/dashboard/chat/log", params={"thread": queued["thread_id"]})
    assert fragment.text.startswith('<div id="chat-log"') and 'data-live="1"' in fragment.text
    assert (
        client.get(
            "/dashboard/chat", params={"thread": "00000000-0000-0000-0000-000000000000"}
        ).status_code
        == 404
    )


def test_answer_code_blocks_render_as_escaped_code() -> None:
    from aether.api.dashboard.chat_render import rich_text

    html = rich_text("Here it is:\n\n```python\ndef f():\n    return '<x>'\n```\nDone.")
    assert '<pre class="code"><code>def f():\n    return &#x27;&lt;x&gt;&#x27;</code></pre>' in html
    assert html.startswith('<p class="prose">Here it is:</p>') and html.endswith("Done.</p>")


def test_serve_generates_a_token_only_when_none_is_configured(tmp_path) -> None:
    from pydantic import SecretStr

    from aether.config import AetherSettings
    from aether.main import build_parser, serve_settings

    base = AetherSettings(_env_file=None, data_dir=tmp_path)
    fresh, generated = serve_settings(base)
    assert generated and len(fresh.api_token.get_secret_value()) >= 24
    configured = base.model_copy(update={"api_token": SecretStr("kept-private-value")})
    same, generated = serve_settings(configured)
    assert not generated and same.api_token.get_secret_value() == "kept-private-value"
    assert build_parser().parse_args(["serve"]).command == "serve"


def test_a_status_question_is_answered_not_built(client, admin_headers) -> None:
    queued = client.post("/chat/messages", headers=admin_headers, json={"text": TEXT}).json()
    client.portal.call(develop, client, UUID(queued["correlation_id"]))
    before = len(client.portal.call(published, client))
    answer = client.post(
        "/chat/messages",
        headers=admin_headers,
        json={
            "text": "r u still working on it, what is the update ?",
            "thread_id": queued["thread_id"],
        },
    ).json()
    assert answer["status"] == "answered" and "Add a word count capability" in answer["answer"]
    assert len(client.portal.call(published, client)) == before  # no new objective
    thread = client.get(f"/chat/threads/{queued['thread_id']}").json()
    assert [turn["role"] for turn in thread["turns"]] == ["user", "user", "aether"]
    html = client.get("/dashboard/chat/log", params={"thread": queued["thread_id"]}).text
    assert "Here is where things stand" in html


def test_status_questions_are_told_apart_from_requests() -> None:
    from aether.chat.intake import is_status_question

    assert is_status_question("any update?") and is_status_question("is it done yet")
    assert not is_status_question("Build a status page")
    assert not is_status_question("Add a progress bar to the uploader")
    assert not is_status_question("what is the status of https://example.org/page")


NO_APPROACH = "research found no adoptable approach"


async def set_status(client, objective_id: UUID, status: str, reason: str = "test") -> None:
    sessions = client.app.state.services.database.sessions
    await ObjectiveRepository(sessions).set_status(
        objective_id, status, actor="ORCHESTR", reason=reason
    )


def chat_objective(client, admin_headers, status: str = "blocked", reason: str = NO_APPROACH):
    queued = client.post("/chat/messages", headers=admin_headers, json={"text": TEXT}).json()
    objective = client.portal.call(develop, client, UUID(queued["correlation_id"]))
    client.portal.call(set_status, client, objective, status, reason)
    return queued["thread_id"], objective


def update_messages(client) -> list:
    bus = client.app.state.services.bus
    records = client.portal.call(published, client)
    messages = [bus._to_message(record, record.status) for record in records]
    return [m for m in messages if m.message_type.value == "objective.update"]


def test_controls_require_the_admin_token(client, admin_headers) -> None:
    _, objective = chat_objective(client, admin_headers)
    for action in ("cancel", "resume"):
        assert client.post(f"/chat/objectives/{objective}/{action}").status_code == 401
    assert update_messages(client) == []


def test_resume_and_cancel_publish_muse_to_orchestr_and_note_the_thread(
    client, admin_headers
) -> None:
    from aether.communication.contracts import validate_message

    thread, objective = chat_objective(client, admin_headers)
    response = client.post(f"/chat/objectives/{objective}/resume", headers=admin_headers)
    assert response.status_code == 202
    assert response.json() == {
        "objective_id": str(objective),
        "action": "resume",
        "status": "queued",
    }
    client.portal.call(set_status, client, objective, "active")
    response = client.post(
        f"/chat/objectives/{objective}/cancel",
        headers=admin_headers,
        json={"reason": "  not needed any more "},
    )
    assert response.status_code == 202 and response.json()["action"] == "cancel"

    by_status = {m.payload["status"]: m for m in update_messages(client)}
    resume, cancel = by_status["active"], by_status["cancelled"]
    for message, status in ((resume, "active"), (cancel, "cancelled")):
        validate_message(message)
        assert (message.source_agent.value, message.target_agent.value) == ("MUSE", "ORCHESTR")
        assert message.payload["objective_id"] == str(objective)
        assert message.payload["status"] == status
    assert cancel.payload["reason"] == "not needed any more"

    turns = client.get(f"/chat/threads/{thread}").json()["turns"]
    notes = [turn["text"] for turn in turns if turn["role"] == "aether"]
    assert notes == ["Resuming this request.", "Cancelling this request."]


def test_invalid_transitions_unknown_and_non_chat_objectives(client, admin_headers) -> None:
    _, active = chat_objective(client, admin_headers, status="active")
    assert (
        client.post(f"/chat/objectives/{active}/resume", headers=admin_headers).status_code == 409
    )
    _, done = chat_objective(client, admin_headers, status="completed")
    for action in ("cancel", "resume"):
        assert (
            client.post(f"/chat/objectives/{done}/{action}", headers=admin_headers).status_code
            == 409
        )
    assert update_messages(client) == []

    unknown = "00000000-0000-0000-0000-000000000000"
    assert (
        client.post(f"/chat/objectives/{unknown}/cancel", headers=admin_headers).status_code == 404
    )

    async def api_objective() -> UUID:
        sessions = client.app.state.services.database.sessions
        return await ObjectiveRepository(sessions).create(
            title="Made through the objectives API", created_by="MUSE", correlation_id=uuid4()
        )

    other = client.portal.call(api_objective)
    response = client.post(f"/chat/objectives/{other}/cancel", headers=admin_headers)
    assert response.status_code == 404 and str(other) not in response.text


def test_reason_is_bounded_and_never_echoed(client, admin_headers) -> None:
    _, objective = chat_objective(client, admin_headers)
    secret = "s3cret-" + "x" * 600
    response = client.post(
        f"/chat/objectives/{objective}/cancel", headers=admin_headers, json={"reason": secret}
    )
    assert response.status_code == 422 and "s3cret" not in response.text
    assert update_messages(client) == []


def test_buttons_appear_only_on_blocked_or_paused_cards_and_are_escaped(
    client, admin_headers
) -> None:
    from aether.api.dashboard.chat_render import RESUME_NOTE

    for status, expected in (("blocked", True), ("paused", True), ("active", False)):
        thread, objective = chat_objective(client, admin_headers, status=status)
        html = client.get("/dashboard/chat/log", params={"thread": thread}).text
        assert (f'data-objective="{objective}"' in html) is expected
        assert ('data-action="resume"' in html) is expected
        assert ('data-action="cancel"' in html) is expected
    # The no-research-source hint follows the blocked reason, not the status alone.
    thread, _ = chat_objective(client, admin_headers, status="blocked", reason=NO_APPROACH)
    html = client.get("/dashboard/chat/log", params={"thread": thread}).text
    assert "send the request again with a documentation link" in html
    assert "fresh 10-minute wait" in html and RESUME_NOTE.split(";")[0] in html
    thread, _ = chat_objective(client, admin_headers, status="blocked", reason="<b>other</b>")
    html = client.get("/dashboard/chat/log", params={"thread": thread}).text
    assert 'data-action="resume"' in html and "documentation link" not in html


def test_controls_markup_escapes_hostile_values() -> None:
    from datetime import UTC, datetime

    from aether.api.dashboard.chat_render import chat_log

    turn = {
        "id": 1,
        "role": "user",
        "text": "x",
        "status": "blocked",
        "created_at": datetime.now(UTC),
        "objective": {
            "id": '"><script>alert(1)</script>',
            "title": "t",
            "status": "blocked",
            "status_reason": "<i>no adoptable approach</i>",
        },
    }
    html = chat_log({"thread_id": "t", "turns": [turn]}, datetime.now(UTC))
    assert "<script>alert" not in html and "&lt;script&gt;" in html
