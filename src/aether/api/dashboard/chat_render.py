"""The chat page: talk to AETHER, watch the agents build it. Every value goes through ``esc``.

The conversation log is also served alone (``/dashboard/chat/log``) so ``chat.js`` can swap
in fresh server-rendered markup while the agents work, without touching the composer.
"""

import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from aether.api.dashboard.render import badge, css_token, empty, esc, human_bytes, when
from aether.chat.intake import parse_message

TERMINAL = frozenset({"completed", "cancelled", "failed"})
AGENT_ORDER = ("ORCHESTR", "SCOUT", "ROGUE", "WARDEN", "FORGE", "LEDGER", "MUSE")
AGENT_ROLES = {
    "ORCHESTR": "plans",
    "SCOUT": "researches",
    "ROGUE": "challenges",
    "WARDEN": "reviews security",
    "FORGE": "builds",
    "LEDGER": "verifies",
    "MUSE": "reports",
}
_VERBS = {
    "objective.created": "accepted the request",
    "objective.status_changed": "changed the objective status",
    "task.created": "planned a step",
    "task.state_changed": "moved a step",
    "task.started": "started",
    "task.completed": "finished a step",
    "task.failed": "hit a failure",
    "task.waiting_for_approval": "is waiting for approval",
    "task.waiting_for_verification": "handed over for verification",
    "research.finding_submitted": "submitted findings",
    "research.finding_consolidated": "consolidated findings",
    "requirement.proposed": "proposed a requirement",
    "requirement.approved": "approved a requirement",
    "security.decision_recorded": "recorded a security decision",
    "security.operation_authorized": "was allowed",
    "security.operation_blocked": "was blocked",
    "security.user_grant_recorded": "trusted your link",
    "skill.completed": "ran a skill",
    "workflow.run_started": "started a workflow",
    "workflow.run_finished": "finished a workflow",
    "workflow.step_finished": "finished a workflow step",
    "capability.registered": "registered the capability",
    "capability.status_changed": "updated the capability",
    "test.run_created": "started the tests",
    "test.run_finished": "finished the tests",
    "test.results_added": "recorded test results",
    "execution.started": "ran a command",
    "execution.finished": "command finished",
}
_FENCE = re.compile(r"```[a-zA-Z0-9_+-]*\n(.*?)```", re.DOTALL)


def verb(event_type: str) -> str:
    return _VERBS.get(event_type, event_type.replace(".", " ").replace("_", " "))


def host_of(url: str) -> str:
    return urlsplit(url).hostname or url


def rich_text(value: str) -> str:
    """Paragraphs and fenced code blocks; everything is escaped, nothing is interpreted."""
    parts: list[str] = []
    position = 0
    for match in _FENCE.finditer(value):
        parts.append(_paragraphs(value[position : match.start()]))
        parts.append(f'<pre class="code"><code>{esc(match.group(1).rstrip())}</code></pre>')
        position = match.end()
    parts.append(_paragraphs(value[position:]))
    return "".join(parts)


def _paragraphs(value: str) -> str:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", value) if block.strip()]
    return "".join(f'<p class="prose">{esc(block)}</p>' for block in blocks)


def _pipeline(tasks: list[dict[str, Any]]) -> str:
    by_agent: dict[str, list[dict[str, Any]]] = {}
    for task in tasks:
        by_agent.setdefault(str(task.get("agent") or "ORCHESTR"), []).append(task)
    cells = []
    for agent in AGENT_ORDER:
        mine = by_agent.get(agent)
        if not mine:
            continue
        latest = mine[-1]
        state = str(latest.get("state") or "pending")
        titles = "; ".join(str(task.get("title") or "") for task in mine)
        cells.append(
            f'<li class="stage s-{css_token(state)}" title="{esc(titles)}">'
            f'<span class="stage-agent">{esc(agent)}</span>'
            f'<span class="stage-role">{esc(AGENT_ROLES.get(agent, ""))}</span>'
            f"{badge(state)}</li>"
        )
    if not cells:
        return '<p class="muted small">ORCHESTR is planning the work&hellip;</p>'
    return f'<ol class="pipeline" aria-label="Agents working on this request">{"".join(cells)}</ol>'


def _timeline(items: list[dict[str, Any]], now: datetime, key: Any = "") -> str:
    if not items:
        return ""
    rows = "".join(
        f'<li><span class="t-when">{when(item.get("at"), now)}</span>'
        f'<span class="t-actor a-{css_token(item.get("actor"))}">{esc(item.get("actor"))}</span>'
        f'<span class="t-what">{esc(verb(str(item.get("type") or "")))}</span>'
        f'<span class="t-detail">{esc(item.get("detail") or "")}</span></li>'
        for item in items
    )
    open_attr = "" if len(items) > 12 else " open"
    return (
        f'<details class="activity" data-key="activity-{esc(key)}"{open_attr}>'
        f'<summary>Agent activity <span class="count">{len(items)}</span></summary>'
        f'<ol class="timeline">{rows}</ol></details>'
    )


def verdict_line(verdict: dict[str, Any] | None) -> str:
    """LEDGER's independent verdict in one plain sentence."""
    if not verdict or not verdict.get("verdict"):
        return "LEDGER has not verified this yet"
    parts = [
        f"{int(verdict.get('passed') or 0)} passed",
        f"{int(verdict.get('failed') or 0)} failed",
    ]
    if verdict.get("errors"):
        parts.append(f"{int(verdict['errors'])} errors")
    return f"LEDGER: {verdict['verdict']} ({', '.join(parts)})"


def _code_file(item: dict[str, Any]) -> str:
    size = item.get("size")
    meta = f" &middot; {esc(human_bytes(size))}" if size is not None else ""
    head = f'<div class="code-name"><span class="code-path">{esc(item.get("path"))}</span>{meta}'
    if item.get("truncated"):
        head += ' <span class="code-flag">truncated</span>'
    head += "</div>"
    if item.get("note"):
        return f'<figure class="code-file">{head}<p class="muted small">{esc(item["note"])}</p></figure>'
    content = str(item.get("content") or "")
    body = (
        f'<pre class="code"><code>{esc(content)}</code></pre>'
        if content
        else '<p class="muted small">The file is empty.</p>'
    )
    return f'<figure class="code-file">{head}{body}</figure>'


def _code(turn: dict[str, Any]) -> str:
    """The files FORGE wrote, read-only, collapsed until opened; LEDGER's verdict stays visible."""
    code = turn.get("code")
    files = (code or {}).get("files") or []
    if not files:
        return ""
    key = (turn.get("objective") or {}).get("id")
    omitted = int(code.get("omitted") or 0)
    more = (
        f'<p class="muted small">{omitted} more file(s) were written and are not shown.</p>'
        if omitted
        else ""
    )
    return (
        f'<details class="code-files" data-key="code-{esc(key)}"><summary>Code FORGE wrote '
        f'<span class="count">{len(files) + omitted}</span>'
        f'<span class="code-verdict">{esc(verdict_line(code.get("verdict")))}</span></summary>'
        f"{''.join(_code_file(item) for item in files)}{more}</details>"
    )


CRITERIA_HINT = (
    "Tip: add a few '- ' lines saying what it must do; they become the acceptance checks."
)


def _lacks_criteria(text: Any) -> bool:
    try:
        return not parse_message(str(text or "")).has_user_criteria
    except ValueError:
        return False


def _request(turn: dict[str, Any], now: datetime) -> str:
    objective = turn.get("objective") or {}
    references = objective.get("reference_urls") or []
    criteria = objective.get("completion_criteria") or []
    chips = "".join(
        f'<li class="chip" title="{esc(url)}">{esc(host_of(str(url)))}</li>' for url in references
    )
    refs = f'<ul class="chips" aria-label="Pages to research">{chips}</ul>' if chips else ""
    # ORCHESTR fills defaults into the objective, so only the user's own text says what they listed.
    defaulted = bool(criteria) and _lacks_criteria(turn.get("text"))
    label = (
        '<p class="muted small criteria-label">Default check (you did not list any)</p>'
        if defaulted
        else ""
    )
    crit = (
        label
        + f'<ul class="criteria" aria-label="{"Default check" if defaulted else "Acceptance criteria"}">'
        + "".join(f"<li>{esc(item)}</li>" for item in criteria)
        + "</ul>"
        if criteria
        else ""
    )
    hint = (
        f'<p class="muted small criteria-hint">{esc(CRITERIA_HINT)}</p>'
        if turn.get("status") != "answered" and _lacks_criteria(turn.get("text"))
        else ""
    )
    return (
        f'<article class="turn turn-user"><div class="bubble">{esc(turn.get("text"))}</div>'
        f'<div class="turn-meta">You &middot; {when(turn.get("created_at"), now)}</div>'
        f"{refs}{crit}{hint}</article>"
    )


NO_APPROACH = "no adoptable approach"
RESUME_NOTE = (
    "Resume starts a fresh 10-minute wait for an approved requirement; it does not add a "
    "source. If nothing is approved by then, it blocks again, and you are alerted again only "
    "when the last alert was over an hour ago (otherwise it keeps waiting quietly)."
)


def _controls(objective: dict[str, Any]) -> str:
    """Resume/Cancel for a stopped request; ``chat.js`` wires the buttons (JS-only)."""
    if objective.get("status") not in ("blocked", "paused"):
        return ""
    ident = esc(objective.get("id"))
    hint = ""
    if NO_APPROACH in str(objective.get("status_reason") or ""):
        hint = (
            '<p class="muted small">Tip: send the request again with a documentation link '
            f"so research has a source. {esc(RESUME_NOTE)}</p>"
        )
    return (
        '<div class="obj-controls js-only">'
        f'<button type="button" class="obj-action" data-action="resume" data-objective="{ident}">'
        "Resume</button>"
        f'<button type="button" class="obj-action deny" data-action="cancel" '
        f'data-objective="{ident}">Cancel</button>'
        f"{hint}</div>"
    )


def _work(turn: dict[str, Any], now: datetime) -> str:
    status = str(turn.get("status") or "queued")
    objective = turn.get("objective")
    controls = ""
    if objective is None:
        body = '<p class="muted small">Queued for ORCHESTR&hellip;</p>'
        title = "Queued"
        link = ""
    else:
        body = _pipeline(turn.get("tasks") or []) + _timeline(
            turn.get("timeline") or [], now, objective.get("id")
        )
        title = str(objective.get("title") or "")
        link = (
            f'<a class="small" href="/dashboard/objectives/{esc(objective.get("id"))}">'
            "Open objective</a>"
        )
        controls = _controls(objective)
    answer = turn.get("answer")
    answer_html = (
        f'<div class="answer"><div class="answer-head">MUSE &middot; '
        f"{when(answer.get('at'), now)}</div>{rich_text(str(answer.get('text') or ''))}</div>"
        if answer
        else ""
    )
    return (
        f'<article class="turn turn-aether s-{css_token(status)}">'
        f'<div class="work-head"><span class="work-title">{esc(title)}</span>{badge(status)}'
        f"{link}</div>{body}{answer_html}{_code(turn)}{controls}</article>"
    )


def _reply(turn: dict[str, Any], now: datetime) -> str:
    return (
        '<article class="turn turn-aether s-answered"><div class="answer">'
        f'<div class="answer-head">AETHER &middot; {when(turn.get("created_at"), now)}</div>'
        f"{rich_text(str(turn.get('text') or ''))}</div></article>"
    )


def chat_log(thread: dict[str, Any] | None, now: datetime) -> str:
    if not thread or not thread.get("turns"):
        return (
            '<div id="chat-log" class="chat-log" data-live="0">'
            + empty(
                "Tell AETHER what to build.",
                "Describe a feature, add '- ' bullet lines as acceptance criteria, or just paste "
                "a documentation URL to learn from. The agents research, review, build and "
                "verify it, and you can watch each step here.",
            )
            + "</div>"
        )
    turns = thread["turns"]
    live = any(
        turn.get("role") == "user" and str(turn.get("status") or "queued") not in TERMINAL
        for turn in turns
    )
    parts = []
    for turn in turns:
        if turn.get("role") == "aether":
            parts.append(_reply(turn, now))
        elif turn.get("status") == "answered":
            parts.append(_request(turn, now))
        else:
            parts.append(_request(turn, now))
            parts.append(_work(turn, now))
    return (
        f'<div id="chat-log" class="chat-log" data-live="{1 if live else 0}"'
        f' data-thread="{esc(thread.get("thread_id"))}">{"".join(parts)}</div>'
    )


def _threads(threads: list[dict[str, Any]], current: str | None, now: datetime) -> str:
    items = "".join(
        f'<li><a href="/dashboard/chat?thread={esc(item["thread_id"])}"'
        f"{' aria-current=page' if str(item['thread_id']) == current else ''}>"
        f'<span class="thread-text">{esc(item.get("last_message"))}</span>'
        f'<span class="thread-when">{when(item.get("updated_at"), now)}</span></a></li>'
        for item in threads
    )
    empty_threads = '<li class="muted small">No conversations yet.</li>'
    return (
        '<nav class="chat-threads" aria-label="Conversations">'
        '<a class="new-chat" href="/dashboard/chat">New conversation</a>'
        f"<ul>{items or empty_threads}</ul></nav>"
    )


COMPOSER = (
    '<form id="chat-form" class="composer js-only" autocomplete="off">'
    '<label class="visually-hidden" for="chat-text">Message</label>'
    '<textarea id="chat-text" rows="3" maxlength="8000" required placeholder="'
    "Build a slugify helper that turns titles into URL slugs&#10;"
    "- lowercases and strips punctuation&#10;"
    '- or paste a docs URL to learn from"></textarea>'
    '<div class="composer-row">'
    '<label id="chat-token-field" class="token-field" hidden>API token '
    '<input id="chat-token" type="password" autocomplete="off" spellcheck="false"></label>'
    '<span id="chat-status" class="muted small" role="status"></span>'
    '<span class="hint small">Ctrl+Enter to send</span>'
    '<button type="submit" id="chat-send" class="primary">Send</button></div></form>'
    '<noscript><p class="muted">Sending a message needs JavaScript (the API token travels'
    " only as a request header).</p></noscript>"
)


def chat_page(threads: list[dict[str, Any]], thread: dict[str, Any] | None, now: datetime) -> str:
    current = str(thread["thread_id"]) if thread else None
    return (
        '<div class="page-head"><h1>Build with AETHER</h1><p class="page-sub">'
        "Describe what you need; ORCHESTR plans it, SCOUT and ROGUE research it, WARDEN "
        "reviews it, FORGE builds it, LEDGER verifies it and MUSE reports back.</p></div>"
        f'<div class="chat">{_threads(threads, current, now)}'
        f'<section class="chat-main">{chat_log(thread, now)}{COMPOSER}</section></div>'
    )
