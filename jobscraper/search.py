"""Find cached listings whose title contains the search text."""

from __future__ import annotations

import re

_TAG_RE = re.compile(r"<[^>]+>")
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_PHRASES = (
    ("front end", "frontend"),
    ("back end", "backend"),
    ("full stack", "fullstack"),
)
_STOP = {
    "a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "with",
    "at", "by", "from", "as", "is", "are", "be", "this", "that", "it",
}


def plain(text: str) -> str:
    cleaned = _TAG_RE.sub(" ", str(text or "")).lower()
    cleaned = cleaned.replace("-", " ").replace(".", " ").replace("/", " ")
    for source, target in _PHRASES:
        cleaned = cleaned.replace(source, target)
    return re.sub(r"\s+", " ", cleaned).strip()


def tokens(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for token in _TOKEN_RE.findall(plain(text)):
        if token in _STOP or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def _contains(blob: str, token: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", blob) is not None


def search_jobs(
    jobs: list[dict],
    *,
    query: str = "",
    title: str = "",
    description: str = "",
) -> list[dict]:
    """Keep listings whose title contains every search word.

    query and title are both matched against the job title.
    description is ignored. Newer listings come first.
    """
    del description
    sought = tokens(f"{query} {title}")
    if not sought:
        return []

    matched: list[dict] = []
    for job in jobs:
        listing_title = plain(job.get("title") or "")
        if not all(_contains(listing_title, token) for token in sought):
            continue
        matched.append(
            {
                **job,
                "match": {
                    "in_title": True,
                    "in_description": False,
                },
            }
        )
    matched.sort(key=lambda row: (row.get("daysAgo") or 0, row.get("title") or ""))
    return matched
