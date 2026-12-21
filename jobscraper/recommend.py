"""Rank scraped job listings against a candidate skill list, or a job title and description."""

from __future__ import annotations

import re

from jobscraper.jd_to_cv import SKILL_RELATED, STOPWORDS
from jobscraper.resume_parser import SKILL_CANONICAL, SKILL_PATTERN

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


def normalize_skills(raw: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in raw or []:
        skill = str(value or "").strip(" ,;|/").strip()
        if not skill:
            continue
        skill = SKILL_CANONICAL.get(skill.lower(), skill)
        key = skill.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(skill)
    return out


def parse_skill_query(raw: str) -> list[str]:
    parts = [part.strip() for part in (raw or "").replace(";", ",").split(",")]
    return normalize_skills(parts)


def recommend_jobs(jobs: list[dict], skills: list[str], *, limit: int = DEFAULT_LIMIT) -> list[dict]:
    wanted = normalize_skills(skills)
    if not wanted:
        return []
    capped = _clamp_limit(limit)
    ranked = []
    for job in jobs:
        match = score_job(job, wanted)
        if match["score"] <= 0:
            continue
        ranked.append({**job, "match": match})
    ranked.sort(key=lambda row: (-row["match"]["score"], row.get("daysAgo") or 0, row.get("title") or ""))
    return ranked[:capped]


def score_job(job: dict, skills: list[str]) -> dict:
    wanted = normalize_skills(skills)
    job_skills = normalize_skills(job.get("skills") or [])
    blob = " ".join(
        [
            str(job.get("title") or ""),
            str(job.get("company") or ""),
            str(job.get("location") or ""),
            str(job.get("state") or ""),
            " ".join(job_skills),
        ]
    ).lower()
    title = str(job.get("title") or "").lower()
    job_keys = {item.lower() for item in job_skills}

    matched: list[str] = []
    missing: list[str] = []
    points = 0
    max_points = max(len(wanted) * 2, 1)
    for skill in wanted:
        key = skill.lower()
        related = SKILL_RELATED.get(key, set())
        in_listed = key in job_keys or any(item in job_keys for item in related)
        in_title = key in title or any(item in title for item in related)
        in_blob = key in blob or any(item in blob for item in related)
        if in_listed or in_title or in_blob:
            matched.append(skill)
            points += 2 if in_listed or in_title else 1
        else:
            missing.append(skill)
    score = int(round(100 * points / max_points))
    return {
        "score": min(100, score),
        "matched_skills": matched,
        "missing_skills": missing,
    }


def _clamp_limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(1, min(value, MAX_LIMIT))


_TAG_RE = re.compile(r"<[^>]+>")
_PHRASES = (
    ("front-end", "frontend"),
    ("front end", "frontend"),
    ("back-end", "backend"),
    ("back end", "backend"),
    ("full-stack", "fullstack"),
    ("full stack", "fullstack"),
)
_GENERIC_TITLE = {
    "developer", "developers", "engineer", "engineers", "engineering",
    "manager", "managers", "management", "specialist", "specialists",
    "analyst", "analysts", "associate", "senior", "junior", "lead",
    "staff", "principal", "intern", "internship", "sr", "jr", "level", "mid",
}
_SHORT_TITLE = {"ui", "qa", "ml", "ai", "hr", "pm", "sre", "ios"}
_TITLE_SKIP = STOPWORDS | {
    "build", "building", "looking", "working", "ability", "skills", "skill",
    "knowledge", "responsible", "responsibilities", "requirements",
    "qualifications", "preferred", "opportunity", "company", "position",
    "candidate", "candidates", "based", "develop", "developed", "development",
    "applications", "application", "systems", "system", "solutions", "support",
    "customer", "business", "people", "time", "help",
    "make", "making", "best", "like", "seeking", "hiring", "join",
}
_CONTENT_SKIP = _TITLE_SKIP | _GENERIC_TITLE


def _plain(text: str) -> str:
    return _TAG_RE.sub(" ", str(text or ""))


def _role_text(text: str) -> str:
    cleaned = _plain(text).lower()
    for source, target in _PHRASES:
        cleaned = cleaned.replace(source, target)
    cleaned = cleaned.replace("-", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _loose(text: str) -> str:
    cleaned = _plain(text).lower()
    cleaned = cleaned.replace("-", " ").replace(".", " ").replace("/", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _contains_term(blob: str, term: str) -> bool:
    term = re.sub(r"\s+", " ", (term or "").strip())
    if not term:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", blob) is not None


def skills_from_text(*parts: str) -> list[str]:
    blob = "\n".join(part for part in parts if part)
    found = [SKILL_CANONICAL[match.lower()] for match in SKILL_PATTERN.findall(blob)]
    return normalize_skills(found)


def recommend_lookup_tokens(job_titles: str = "", summary: str = "") -> tuple[list[str], list[str]]:
    """Title and skill needles used to load a recommend pool without reading every job."""
    titles = [part.strip() for part in re.split(r"[,;/|]+", job_titles or "") if part.strip()][:3]
    title_tokens: list[str] = []
    seen: set[str] = set()
    for title in titles:
        distinctive, generic = _title_tokens(title)
        for token in distinctive or generic:
            if token not in seen:
                seen.add(token)
                title_tokens.append(token)
    skill_tokens: list[str] = []
    for skill in skills_from_text(job_titles, summary):
        key = re.sub(r"[^a-z0-9]", "", skill.lower())
        if len(key) >= 2 and key not in seen:
            seen.add(key)
            skill_tokens.append(key)
    if not title_tokens:
        for word in _content_words(summary, set(skill_tokens)):
            if word not in seen:
                seen.add(word)
                skill_tokens.append(word)
            if len(skill_tokens) >= 8:
                break
    return title_tokens, skill_tokens


def _title_tokens(title: str) -> tuple[list[str], list[str]]:
    distinctive: list[str] = []
    generic: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[a-z0-9]{2,}", _role_text(title)):
        if token in seen or token in _TITLE_SKIP:
            continue
        if len(token) < 3 and token not in _SHORT_TITLE:
            continue
        seen.add(token)
        if token in _GENERIC_TITLE:
            generic.append(token)
        else:
            distinctive.append(token)
    return distinctive, generic


def _skill_keys(skills: list[str]) -> set[str]:
    keys: set[str] = set()
    for skill in skills:
        keys.update(re.findall(r"[a-z0-9]{3,}", _role_text(skill)))
    return keys


def _content_words(description: str, skill_keys: set[str]) -> list[str]:
    words: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[a-z0-9]{4,}", _role_text(description)):
        if token in seen or token in _CONTENT_SKIP or token in skill_keys:
            continue
        seen.add(token)
        words.append(token)
        if len(words) >= 24:
            break
    return words


def _title_points(listing_title: str, distinctive: list[str], generic: list[str]) -> tuple[int, bool]:
    if distinctive:
        hits = sum(1 for token in distinctive if _contains_term(listing_title, token))
        if not hits:
            return 0, False
        return round(60 * hits / len(distinctive)), True
    if generic and all(_contains_term(listing_title, token) for token in generic):
        return 60, True
    return 0, False


def _has_skill(text: str, name: str) -> bool:
    return _contains_term(text, _loose(name))


def _skill_overlap(job: dict, skills: list[str]) -> tuple[int, int, list[str], list[str]]:
    wanted = normalize_skills(skills)
    job_skills = normalize_skills(job.get("skills") or [])
    job_keys = {item.lower() for item in job_skills}
    title = _loose(job.get("title") or "")
    description = _loose(job.get("description") or "")
    matched: list[str] = []
    missing: list[str] = []
    points = 0
    for skill in wanted:
        key = skill.lower()
        names = [key, *SKILL_RELATED.get(key, set())]
        in_listed = any(name in job_keys for name in names)
        in_title = any(_has_skill(title, name) for name in names)
        in_description = any(_has_skill(description, name) for name in names)
        if in_listed or in_title or in_description:
            matched.append(skill)
            points += 2 if in_listed or in_title else 1
        else:
            missing.append(skill)
    return points, max(len(wanted) * 2, 1), matched, missing


def _word_overlap(listing_title: str, listing_description: str, words: list[str]) -> tuple[int, int]:
    points = 0
    hits = 0
    for word in words:
        if _contains_term(listing_title, word):
            points += 2
            hits += 1
        elif _contains_term(listing_description, word):
            points += 1
            hits += 1
    return points, hits


def recommend_by_text(
    jobs: list[dict],
    *,
    job_title: str = "",
    description: str = "",
    limit: int | None = DEFAULT_LIMIT,
) -> tuple[list[dict], list[str]]:
    """Rank listings by a job title and description sent from the frontend.

    limit=None keeps every related listing. A number still caps the returned rows.
    """
    title = (job_title or "").strip()
    body = (description or "").strip()
    if not title and not body:
        return [], []
    distinctive, generic = _title_tokens(title) if title else ([], [])
    skills = skills_from_text(title, body)
    words = _content_words(body, _skill_keys(skills)) if body else []
    if not distinctive and not generic and not skills and not words:
        return [], skills

    has_title = bool(distinctive or generic)
    has_body = bool(skills or words)
    ranked: list[dict] = []
    for job in jobs:
        listing_title = _role_text(job.get("title") or "")
        listing_description = _role_text(job.get("description") or "")
        title_points, title_hit = _title_points(listing_title, distinctive, generic) if has_title else (0, False)
        matched: list[str] = []
        missing: list[str] = []
        description_points = 0
        skill_hits = 0
        word_hits = 0
        if has_body:
            if skills and words:
                skill_budget, word_budget = 30, 10
            elif skills:
                skill_budget, word_budget = 40, 0
            else:
                skill_budget, word_budget = 0, 40
            if skills:
                points, max_points, matched, missing = _skill_overlap(job, skills)
                skill_hits = len(matched)
                description_points += round(skill_budget * points / max_points)
            if words:
                word_points, word_hits = _word_overlap(listing_title, listing_description, words)
                description_points += round(word_budget * word_points / (len(words) * 2))
        if has_title and has_body:
            score = title_points + description_points
        elif has_title:
            score = round(title_points * 100 / 60) if title_points else 0
        else:
            score = round(description_points * 100 / 40) if description_points else 0
        if score <= 0 or not (title_hit or skill_hits or (not skills and word_hits >= 2)):
            continue
        ranked.append(
            {
                **job,
                "match": {
                    "score": min(100, score),
                    "matched_skills": matched,
                    "missing_skills": missing,
                    "title_match": title_hit,
                },
            }
        )
    ranked.sort(key=lambda row: (-row["match"]["score"], row.get("daysAgo") or 0, row.get("title") or ""))
    if limit is None:
        return ranked, skills
    return ranked[: _clamp_limit(limit)], skills


def recommend_saved_profile(
    jobs: list[dict],
    *,
    job_titles: str = "",
    summary: str = "",
) -> tuple[list[dict], list[str]]:
    """Rank listings from the titles and executive summary saved on the user."""
    titles = [part.strip() for part in re.split(r"[,;/|]+", job_titles or "") if part.strip()][:3]
    body = (summary or "").strip()
    if not titles and not body:
        return [], []
    if not titles:
        return recommend_by_text(jobs, description=body, limit=None)
    best: dict[str, dict] = {}
    skills: list[str] = []
    seen: set[str] = set()
    for title in titles:
        ranked, found = recommend_by_text(jobs, job_title=title, description=body, limit=None)
        for skill in found:
            key = skill.lower()
            if key not in seen:
                seen.add(key)
                skills.append(skill)
        for job in ranked:
            identity = str(job.get("id") or job.get("job_id") or job.get("url") or job.get("title"))
            current = best.get(identity)
            if current is None or job["match"]["score"] > current["match"]["score"]:
                best[identity] = job
    merged = list(best.values())
    merged.sort(key=lambda row: (-row["match"]["score"], row.get("daysAgo") or 0, row.get("title") or ""))
    return merged, skills
