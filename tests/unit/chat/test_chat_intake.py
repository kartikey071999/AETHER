"""A chat message becomes an objective request deterministically."""

import pytest

from aether.agents.orchestr.planner import ObjectiveKind, classify_objective
from aether.chat.intake import MAX_MESSAGE_CHARS, extract_urls, is_status_question, parse_message


def test_has_user_criteria_reflects_bullet_lines() -> None:
    assert not parse_message("Add a slugify helper").has_user_criteria
    assert parse_message("Add a slugify helper\n- lowercases input").has_user_criteria


def test_short_request_becomes_a_capability_objective() -> None:
    request = parse_message("Add a slugify helper that turns titles into URL slugs.")
    assert request.title == "Add a slugify helper that turns titles into URL slugs."
    assert request.criteria == [] and request.reference_urls == []
    assert classify_objective(request.title, request.description) is ObjectiveKind.CAPABILITY


def test_bullets_become_criteria_and_urls_become_references() -> None:
    request = parse_message(
        "Build a word counter like the docs at https://docs.python.org/3/library/stdtypes.html.\n"
        "- counts words split on whitespace\n"
        "* returns 0 for an empty string\n"
        "1. see https://example.org/spec for edge cases\n"
    )
    assert request.title == "Build a word counter like the docs at docs.python.org."
    assert request.criteria == [
        "counts words split on whitespace",
        "returns 0 for an empty string",
        "see example.org for edge cases",
    ]
    assert request.reference_urls == [
        "https://docs.python.org/3/library/stdtypes.html",
        "https://example.org/spec",
    ]


def test_a_bare_url_still_makes_a_request() -> None:
    request = parse_message("https://fastapi.tiangolo.com/tutorial/first-steps/")
    assert request.title == "Build what the documentation at fastapi.tiangolo.com describes"
    assert request.reference_urls == ["https://fastapi.tiangolo.com/tutorial/first-steps/"]


def test_urls_are_deduplicated_capped_and_stripped_of_punctuation() -> None:
    text = (
        " ".join(f"(https://h{i}.example.org/p)," for i in range(14)) + " https://h0.example.org/p"
    )
    urls = extract_urls(text)
    assert len(urls) == 10 and urls[0] == "https://h0.example.org/p"


@pytest.mark.parametrize("text", ["", "   ", "x" * (MAX_MESSAGE_CHARS + 1)])
def test_empty_or_oversized_messages_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        parse_message(text)


@pytest.mark.parametrize(
    "text",
    [
        "any update?",
        "what is the status",
        "is it done yet",
        "r u still working on it, what is the update ?",
        "how is it going?",
        "Update on the objective?",
        "Can you update me?",
        "Update me on progress?",
        "Please update me when it is done",
        "update",
        "progress",
        "status",
        "eta",
        "ETA?",
    ],
)
def test_progress_questions_are_status_questions(text: str) -> None:
    assert is_status_question(text)


@pytest.mark.parametrize(
    "text",
    [
        "Update the parser to accept tabs",
        "Finish the CSV exporter",
        "please update the parser, any update on tabs?",
        "Can you update the parser?",
        "Improve the progress bar",
        "Add tests\n- reports status",
        "any update?\n- also do this",
        "Build a status page",
        "How do I add tests?",
        "The update is slow",
        "Rename the status column to state",
        "Remove the ETA field",
        "Delete the progress table",
        "Refactor the status handler",
        "Add a status endpoint",
        "Fix the update button",
        "Create a progress page",
        "Write the ETA calculator",
        "Make the status badge bigger",
        "Implement update notifications",
    ],
)
def test_requests_are_not_status_questions(text: str) -> None:
    assert not is_status_question(text)
