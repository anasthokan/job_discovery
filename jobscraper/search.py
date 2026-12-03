"""Find cached listings whose title and description contain the search text."""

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
    """Keep listings that contain every search word.

    query words may sit in the title or the description.
    title words must sit in the listing title.
    description words must sit in the listing description.
    When more than one of those is sent, every group must match.
    Title hits sort first, then newer listings.
    """
    query_tokens = tokens(query)
    title_tokens = tokens(title)
    description_tokens = tokens(description)
    if not query_tokens and not title_tokens and not description_tokens:
        return []

    matched: list[dict] = []
    for job in jobs:
        listing_title = plain(job.get("title") or "")
        listing_description = plain(job.get("description") or "")
        if title_tokens and not all(_contains(listing_title, token) for token in title_tokens):
            continue
        if description_tokens and not all(
            _contains(listing_description, token) for token in description_tokens
        ):
            continue
        if query_tokens and not all(
            _contains(listing_title, token) or _contains(listing_description, token)
            for token in query_tokens
        ):
            continue
        sought = (*query_tokens, *title_tokens, *description_tokens)
        title_hits = sum(1 for token in sought if _contains(listing_title, token))
        description_hits = sum(1 for token in sought if _contains(listing_description, token))
        matched.append(
            {
                **job,
                "match": {
                    "in_title": title_hits > 0,
                    "in_description": description_hits > 0,
                },
                "_title_hits": title_hits,
            }
        )
    matched.sort(key=lambda row: (-row["_title_hits"], row.get("daysAgo") or 0, row.get("title") or ""))
    for row in matched:
        row.pop("_title_hits", None)
    return matched
