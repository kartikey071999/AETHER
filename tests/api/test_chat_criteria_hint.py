"""The request card nudges the user to add '- ' criteria when a chat request has none."""

from datetime import UTC, datetime
from typing import Any

from aether.api.dashboard.chat_render import CRITERIA_HINT, chat_log

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def log(text: str, status: str = "queued", criteria: list[str] | None = None) -> str:
    turn: dict[str, Any] = {"role": "user", "text": text, "status": status}
    if criteria is not None:
        turn["objective"] = {"id": "o1", "title": "t", "completion_criteria": criteria}
    return chat_log({"thread_id": "t1", "turns": [turn]}, NOW)


def test_hint_shows_when_the_request_has_no_criteria() -> None:
    assert "criteria-hint" in log("Add a slugify helper")
    assert "criteria-hint" in log("Add a slugify helper", criteria=[])


def test_hint_stays_after_orchestr_fills_default_criteria() -> None:
    html = log("Add a slugify helper", criteria=["It works as described."])
    assert "criteria-hint" in html
    assert "Default check (you did not list any)" in html
    assert 'aria-label="Acceptance criteria"' not in html and "It works as described." in html


def test_hint_is_absent_with_criteria_or_for_answered_questions() -> None:
    assert "criteria-hint" not in log("Add a slugify helper\n- lowercases input")
    assert "criteria-hint" not in log("Add a slugify helper\n1. lowercases input")
    assert "criteria-hint" not in log("any update?", status="answered")


def test_the_users_own_criteria_keep_the_acceptance_label() -> None:
    html = log("Add a helper\n- lowercases <b>input</b>", criteria=["lowercases <b>input</b>"])
    assert 'aria-label="Acceptance criteria"' in html and "Default check" not in html
    assert "criteria-hint" not in html and "lowercases &lt;b&gt;input&lt;/b&gt;" in html


def test_hint_text_is_escaped_and_user_text_never_reaches_it() -> None:
    html = log("<script>alert(1)</script> build a thing")
    assert "<script>alert" not in html and "&lt;script&gt;alert" in html
    assert "Tip: add a few &#x27;- &#x27; lines" in html and CRITERIA_HINT not in html
