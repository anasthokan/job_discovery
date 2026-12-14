"""Which job sources a scrape is allowed to read.

Each platform has a row in job_discovery_sources. status "active" means the
scraper fetches that source. status "inactive" means it is skipped. A missing
row is treated as active so a new source still runs until it is switched off.
"""

from __future__ import annotations

import logging
import re
import threading
import time

log = logging.getLogger("jobscraper.sources")

SOURCES_TABLE = "job_discovery_sources"
_TTL_SECONDS = 2.0

CREATE_SOURCES_SQL = f"""
CREATE TABLE IF NOT EXISTS {SOURCES_TABLE} (
  id VARCHAR(64) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'active',
  last_sync_at DATETIME(6) NULL,
  updated_at DATETIME(6) NOT NULL,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# id is the stable key. platform matches the name the spider and filters use.
CATALOG = (
    {"id": "remoteok", "name": "RemoteOK", "platform": "RemoteOK"},
    {"id": "remotive", "name": "Remotive", "platform": "Remotive"},
    {"id": "jobicy", "name": "Jobicy", "platform": "Jobicy"},
    {"id": "muse", "name": "The Muse", "platform": "The Muse"},
    {"id": "arbeitnow", "name": "Arbeitnow", "platform": "Arbeitnow"},
    {"id": "himalayas", "name": "Himalayas", "platform": "Himalayas"},
    {"id": "wwr", "name": "We Work Remotely", "platform": "We Work Remotely"},
    {"id": "remoteco", "name": "Remote.co", "platform": "Remote.co"},
    {"id": "workingnomads", "name": "Working Nomads", "platform": "Working Nomads"},
    {"id": "greenhouse", "name": "Greenhouse", "platform": "Greenhouse"},
    {"id": "lever", "name": "Lever", "platform": "Lever"},
    {"id": "ashby", "name": "Ashby", "platform": "Ashby"},
    {"id": "smartrecruiters", "name": "SmartRecruiters", "platform": "SmartRecruiters"},
    {"id": "workable", "name": "Workable", "platform": "Workable"},
    {"id": "workday", "name": "Workday", "platform": "Workday"},
    {"id": "bamboohr", "name": "BambooHR", "platform": "BambooHR"},
    {"id": "recruitee", "name": "Recruitee", "platform": "Recruitee"},
    {"id": "breezy", "name": "Breezy HR", "platform": "Breezy HR"},
    {"id": "personio", "name": "Personio", "platform": "Personio"},
    {"id": "pinpoint", "name": "Pinpoint", "platform": "Pinpoint"},
    {"id": "teamtailor", "name": "Teamtailor", "platform": "Teamtailor"},
    {"id": "linkedin", "name": "LinkedIn", "platform": "LinkedIn"},
    {"id": "indeed", "name": "Indeed", "platform": "Indeed"},
    {"id": "glassdoor", "name": "Glassdoor", "platform": "Glassdoor"},
    {"id": "ziprecruiter", "name": "ZipRecruiter", "platform": "ZipRecruiter"},
    {"id": "google", "name": "Google Jobs", "platform": "Google Jobs"},
    {"id": "adzuna", "name": "Adzuna", "platform": "Adzuna"},
    {"id": "jooble", "name": "Jooble", "platform": "Jooble"},
    {"id": "careerjet", "name": "Careerjet", "platform": "Careerjet"},
    {"id": "dice", "name": "Dice", "platform": "Dice"},
    {"id": "yc", "name": "Y Combinator", "platform": "Y Combinator"},
    {"id": "hackernews", "name": "Hacker News", "platform": "Hacker News"},
    {"id": "usajobs", "name": "USAJobs", "platform": "USAJobs"},
    {"id": "dover", "name": "Dover", "platform": "Dover"},
    {"id": "jobdatapool", "name": "JobDataPool", "platform": "JobDataPool"},
    {"id": "opentrain", "name": "OpenTrain", "platform": "OpenTrain"},
    {"id": "techmap", "name": "Techmap", "platform": "Techmap"},
    {"id": "jazzhr", "name": "JazzHR", "platform": "JazzHR"},
    {"id": "homerun", "name": "Homerun", "platform": "Homerun"},
    {"id": "rippling", "name": "Rippling", "platform": "Rippling"},
    {"id": "gem", "name": "Gem", "platform": "Gem"},
    {"id": "join", "name": "Join.com", "platform": "Join.com"},
    {"id": "fourdayweek", "name": "4 Day Week", "platform": "4 Day Week"},
    {"id": "startupjobs", "name": "Startup Jobs", "platform": "Startup Jobs"},
    {"id": "dailyremote", "name": "DailyRemote", "platform": "DailyRemote"},
    {"id": "manatal", "name": "Manatal", "platform": "Manatal"},
    {"id": "hirehive", "name": "HireHive", "platform": "HireHive"},
    {"id": "jobvite", "name": "Jobvite", "platform": "Jobvite"},
    {"id": "paylocity", "name": "Paylocity", "platform": "Paylocity"},
    {"id": "zoho", "name": "Zoho Recruit", "platform": "Zoho Recruit"},
)

BY_ID = {row["id"]: row for row in CATALOG}
PLATFORM_TO_ID = {row["platform"]: row["id"] for row in CATALOG}

# Native listings on ezyjobs, ahead of the scraped boards. The dashboard Job
# boards menu shows this first, then the boards below, then every other source.
EZYJOBS_BOARD = {
    "id": "ezyjobs",
    "name": "ezyjobs Platform",
    "platform": "ezyjobs Platform",
}
FEATURED_BOARD_IDS = (
    "ezyjobs",
    "linkedin",
    "indeed",
    "glassdoor",
    "ziprecruiter",
    "greenhouse",
)

_LOCK = threading.Lock()
_CACHE: dict[str, str] = {}
_LOADED_AT = 0.0


def is_platform_active(platform: str) -> bool:
    """True when this platform should be scraped. Unknown names stay on."""
    source_id = PLATFORM_TO_ID.get(platform or "")
    if not source_id:
        return True
    return _status(source_id) == "active"


def list_job_boards(query: str = "") -> list[dict]:
    """Every board in the scrape catalog.

    ezyjobs Platform is first, then the boards the dashboard already shows,
    then the rest of the catalog. ``query`` matches id, name, or platform.
    The Explore Jobs menu uses ``saved_job_boards`` so only platforms that
    have a saved job are shown.
    """
    return _filter_boards(_job_board_rows(), query)


def saved_job_boards(platforms: list[str], query: str = "") -> list[dict]:
    """Boards whose platform name is stored on at least one job."""
    catalog = _job_board_rows()
    by_platform = {row["platform"].lower(): row for row in catalog}
    by_id = {row["id"]: row for row in catalog}
    found: list[dict] = []
    seen: set[str] = set()
    for raw in platforms or []:
        text = str(raw or "").strip()
        if not text or text.lower() in {"unknown", "seed", "all"}:
            continue
        row = by_platform.get(text.lower()) or by_id.get(text.lower())
        if row is None:
            slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or text.lower()
            row = {"id": slug, "name": text, "platform": text}
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        found.append(dict(row))
    featured = {source_id: index for index, source_id in enumerate(FEATURED_BOARD_IDS)}
    found.sort(
        key=lambda row: (0, featured[row["id"]]) if row["id"] in featured else (1, row["name"].lower())
    )
    return _filter_boards(found, query)


def _filter_boards(boards: list[dict], query: str) -> list[dict]:
    text = (query or "").strip().lower()
    if not text:
        return boards
    compact = re.sub(r"[^a-z0-9]+", "", text)
    matched = []
    for row in boards:
        names = (row["id"], row["name"].lower(), row["platform"].lower())
        if any(text in name for name in names):
            matched.append(row)
            continue
        if compact and any(compact in re.sub(r"[^a-z0-9]+", "", name) for name in names):
            matched.append(row)
    return matched


def platform_filter_values(value: str) -> list[str] | None:
    """Platform names a jobs query should keep.

    None means every board (``All`` or blank). A comma-separated value matches
    any of those boards. Ids and display names both work, so ``greenhouse`` and
    ``Greenhouse`` select the same board.
    """
    text = (value or "").strip()
    if not text or text.lower() == "all":
        return None
    chosen: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,|]", text):
        piece = part.strip()
        if not piece or piece.lower() == "all":
            continue
        name = _platform_name(piece)
        if name not in seen:
            seen.add(name)
            chosen.append(name)
    return chosen or None


def _platform_name(piece: str) -> str:
    lowered = piece.strip().lower()
    if lowered in {"ezyjobs", "ezyjobs platform"}:
        return EZYJOBS_BOARD["platform"]
    spec = resolve_source(piece)
    if spec:
        return spec["platform"]
    return piece.strip()


def _job_board_rows() -> list[dict]:
    by_id = {
        EZYJOBS_BOARD["id"]: dict(EZYJOBS_BOARD),
        **{
            row["id"]: {"id": row["id"], "name": row["name"], "platform": row["platform"]}
            for row in CATALOG
        },
    }
    ordered = []
    seen: set[str] = set()
    for source_id in FEATURED_BOARD_IDS:
        row = by_id.get(source_id)
        if row is None:
            continue
        ordered.append(row)
        seen.add(source_id)
    for row in CATALOG:
        if row["id"] not in seen:
            ordered.append(by_id[row["id"]])
    return ordered


def list_sources() -> list[dict]:
    stored = _rows()
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "platform": row["platform"],
            "status": stored.get(row["id"], "active"),
        }
        for row in CATALOG
    ]


def resolve_source(value: str) -> dict | None:
    """Match a source id, display name, or platform. 'Greenhouse' and 'greenhouse' both work."""
    text = (value or "").strip().lower()
    if not text:
        return None
    if text in BY_ID:
        return BY_ID[text]
    compact = re.sub(r"[^a-z0-9]+", "", text)
    for row in CATALOG:
        names = (row["id"], row["name"].lower(), row["platform"].lower())
        if text in names:
            return row
        if compact and compact in {re.sub(r"[^a-z0-9]+", "", name) for name in names}:
            return row
    return None


def set_source_status(source_id: str, status: str) -> dict | None:
    spec = resolve_source(source_id)
    if not spec:
        return None
    cleaned = str(status or "").strip().lower()
    if cleaned not in {"active", "inactive"}:
        raise ValueError("status must be active or inactive")
    _write_status(spec["id"], cleaned)
    log.info("Job source %s is now %s", spec["id"], cleaned)
    for row in list_sources():
        if row["id"] == spec["id"]:
            return row
    return None


def ensure_sources(cur) -> None:
    """Create the table and insert any catalog source that is not stored yet."""
    cur.execute(CREATE_SOURCES_SQL)
    cur.executemany(
        f"INSERT IGNORE INTO {SOURCES_TABLE} (id, status, updated_at) "
        "VALUES (%s, 'active', UTC_TIMESTAMP(6))",
        [(row["id"],) for row in CATALOG],
    )


def _status(source_id: str) -> str:
    status = str(_rows().get(source_id) or "active").strip().lower()
    return status if status in {"active", "inactive"} else "active"


def _rows() -> dict[str, str]:
    global _LOADED_AT
    now = time.monotonic()
    with _LOCK:
        if _LOADED_AT and now - _LOADED_AT < _TTL_SECONDS:
            return dict(_CACHE)
        try:
            loaded = _read_store()
        except Exception:
            log.exception("Could not read job source status")
            if _LOADED_AT:
                return dict(_CACHE)
            return {}
        _CACHE.clear()
        _CACHE.update(loaded)
        _LOADED_AT = now
        return dict(_CACHE)


def _remember(source_id: str, status: str) -> None:
    global _LOADED_AT
    with _LOCK:
        _CACHE[source_id] = status
        _LOADED_AT = time.monotonic()


def _read_store() -> dict[str, str]:
    from jobscraper.db import get_conn, mysql_configured

    if not mysql_configured():
        return {}
    conn = get_conn()
    if conn is None:
        return {}
    with conn.cursor() as cur:
        ensure_sources(cur)
        cur.execute(f"SELECT id, status FROM {SOURCES_TABLE}")
        found = {}
        for row in cur.fetchall() or []:
            source_id = str(row.get("id") or "")
            if source_id in BY_ID:
                found[source_id] = str(row.get("status") or "active")
        return found


def _write_status(source_id: str, status: str) -> None:
    from jobscraper.db import close_conn, get_conn, mysql_configured

    if not mysql_configured():
        raise RuntimeError("MySQL is not configured")
    conn = get_conn()
    if conn is None:
        raise RuntimeError("MySQL is not connected")
    try:
        with conn.cursor() as cur:
            ensure_sources(cur)
            cur.execute(
                f"INSERT INTO {SOURCES_TABLE} (id, status, updated_at) "
                "VALUES (%s, %s, UTC_TIMESTAMP(6)) "
                "ON DUPLICATE KEY UPDATE status = VALUES(status), updated_at = UTC_TIMESTAMP(6)",
                (source_id, status),
            )
    except Exception:
        close_conn()
        raise
    _remember(source_id, status)
