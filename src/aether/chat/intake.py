"""Turn one chat message into an objective request, deterministically (no model call).

The user may write a short sentence, a detailed spec with bullet criteria, or just paste a
documentation URL. URLs become reference pages (their hosts get a read-only research grant
for that objective only); bullet lines become completion criteria; the rest is the request.
"""

import re
from dataclasses import dataclass, field

from aether.communication.contracts import MAX_REFERENCE_URLS
from aether.security.policy import url_host

MAX_MESSAGE_CHARS = 8000
MAX_CRITERIA = 12
_TITLE_CHARS = 120
_URL = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+(?P<text>.+)$")
_TRAILING = ".,;:!?)]}>"


@dataclass(frozen=True)
class ChatRequest:
    title: str
    description: str
    criteria: list[str] = field(default_factory=list)
    reference_urls: list[str] = field(default_factory=list)

    @property
    def has_user_criteria(self) -> bool:
        return bool(self.criteria)


def extract_urls(text: str) -> list[str]:
    urls: list[str] = []
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(_TRAILING)
        if url_host(url) and url not in urls:
            urls.append(url)
    return urls[:MAX_REFERENCE_URLS]


def _hosts_for_urls(text: str) -> str:
    """Readable text: each URL is shown as its host name (the full URL stays a reference)."""

    def host(match: re.Match[str]) -> str:
        url = match.group(0)
        stripped = url.rstrip(_TRAILING)
        return (url_host(stripped) or "") + url[len(stripped) :]

    return _URL.sub(host, text)


def _shorten(text: str, limit: int = _TITLE_CHARS) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 3].rsplit(" ", 1)[0]
    return f"{cut}..."


def parse_message(text: str) -> ChatRequest:
    text = text.strip()
    if not text:
        raise ValueError("message is empty")
    if len(text) > MAX_MESSAGE_CHARS:
        raise ValueError(f"message is longer than {MAX_MESSAGE_CHARS} characters")
    urls = extract_urls(text)
    criteria: list[str] = []
    prose: list[str] = []
    for line in text.splitlines():
        bullet = _BULLET.match(line)
        if bullet:
            item = " ".join(_hosts_for_urls(bullet.group("text")).split())
            if item and len(criteria) < MAX_CRITERIA:
                criteria.append(item[:500])
        elif line.strip():
            prose.append(line.strip())
    prose_text = " ".join(prose)
    # A message that is only URLs has no request of its own; the fallback title covers it.
    has_words = bool(_URL.sub(" ", prose_text).strip(" " + _TRAILING))
    words = " ".join(_hosts_for_urls(prose_text).split()) if has_words else ""
    sentence = re.split(r"(?<=[.!?])\s", words, maxsplit=1)[0] if words else ""
    if sentence:
        title = _shorten(sentence)
    elif criteria:
        title = _shorten(criteria[0])
    else:
        hosts = ", ".join(dict.fromkeys(url_host(url) or "" for url in urls))
        title = _shorten(f"Build what the documentation at {hosts} describes")
    description = "Capability requested in chat.\n\n" + text
    return ChatRequest(title=title, description=description, criteria=criteria, reference_urls=urls)


_STATUS = re.compile(
    r"\b(status|update|progress|still working|done yet|finished|eta|how(?:'s| is) it going|"
    r"what(?:'s| is) happening|any news)\b",
    re.IGNORECASE,
)
_BUILD = re.compile(
    r"\b(build|create|add|implement|make|write|develop|generate|design|fix|support)\b",
    re.IGNORECASE,
)
# "update"/"finish"/... are also status words, so they only count as build verbs when they open
# the message ("Update the parser ..."), not when they are asked about ("any update?").
_IMPERATIVE = re.compile(
    r"^\s*(?:(?:please|pls|can you|could you)\s+)?(?:"
    r"(?:finish|change|improve|extend|convert|parse|handle|rename|remove|delete|refactor)\b"
    r"|update\b(?!\s*(?:me\b|us\b|on\b|[?.!]*$)))",
    re.IGNORECASE,
)
_STATUS_WORD = re.compile(r"(status|update|progress|eta)[?.!]*", re.IGNORECASE)
_PROGRESS_PHRASE = re.compile(
    r"\b(any (?:update|news|progress)|update (?:me|us)|status|"
    r"what(?:'s| is) the (?:update|progress)|"
    r"is it (?:done|finished|ready)|done yet|still working|how(?:'s| is) it going|"
    r"what(?:'s| is) happening|eta)\b",
    re.IGNORECASE,
)


def is_status_question(text: str) -> bool:
    """A short progress question ("any update?") is answered, never turned into an objective."""
    text = text.strip()
    if len(text) > 240 or extract_urls(text) or any(map(_BULLET.match, text.splitlines())):
        return False
    if _STATUS_WORD.fullmatch(text):
        return True
    if _BUILD.search(text) or _IMPERATIVE.match(text):
        return False
    return bool(_STATUS.search(text)) and (
        text.endswith("?") or bool(_PROGRESS_PHRASE.search(text))
    )
