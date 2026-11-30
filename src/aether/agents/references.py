"""Research scope for objectives that carry pages the user pointed at."""

import json
from collections.abc import Iterable

from aether.tools.web.extract import normalize_url


def reference_scope(urls: Iterable[str]) -> str | None:
    """A JSON source list for SCOUT/ROGUE (fragments dropped, unusable URLs skipped)."""
    pages = list(dict.fromkeys(url for url in map(normalize_url, urls) if url))
    if not pages:
        return None
    sources = [
        {"kind": "web", "location": url, "purpose": "Reference page the user provided"}
        for url in pages
    ]
    return json.dumps({"sources": sources})
