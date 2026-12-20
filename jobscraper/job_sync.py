"""Copy jobs from the RDP scrape database into this app's jobs table.

Source credentials come from environment / `.env`:
  SOURCE_MYSQL_HOST, SOURCE_MYSQL_PORT, SOURCE_MYSQL_USER,
  SOURCE_MYSQL_PASSWORD, SOURCE_MYSQL_DATABASE
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from jobscraper.db import (
    _parse_skills,
    enrich_jobs_everify,
    enrich_jobs_h1b,
    init_db,
    mysql_configured,
    upsert_jobs,
)

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")

log = logging.getLogger("jobscraper.job_sync")

_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_BATCH = 200

_SOURCE_COLUMNS = (
    "id, source_id, public_id, title, company, skills, state, location, platform, "
    "days_ago, url, description, raw_description, posted_at, job_type, work_model, "
    "experience_level, years_experience, clearance_required, us_citizen_required, "
    "salary_min, salary_max, is_active"
)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def source_mysql_config() -> dict | None:
    host = _env("SOURCE_MYSQL_HOST")
    user = _env("SOURCE_MYSQL_USER")
    database = _env("SOURCE_MYSQL_DATABASE")
    if not host or not user or not database:
        return None
    if not _DB_NAME_RE.fullmatch(database):
        log.error("SOURCE_MYSQL_DATABASE must be letters, numbers, underscore only")
        return None
    try:
        port = int(_env("SOURCE_MYSQL_PORT", "3306") or "3306")
    except ValueError:
        port = 3306
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": os.getenv("SOURCE_MYSQL_PASSWORD") or "",
        "database": database,
        "charset": "utf8mb4",
        "autocommit": True,
        "connect_timeout": int(_env("SOURCE_MYSQL_CONNECT_TIMEOUT", "15") or "15"),
        "read_timeout": int(_env("SOURCE_MYSQL_READ_TIMEOUT", "60") or "60"),
        "write_timeout": int(_env("SOURCE_MYSQL_WRITE_TIMEOUT", "60") or "60"),
    }


def source_mysql_configured() -> bool:
    return source_mysql_config() is not None


def _connect_source():
    import pymysql

    cfg = source_mysql_config()
    if not cfg:
        raise RuntimeError(
            "Source MySQL is not configured. Set SOURCE_MYSQL_HOST, "
            "SOURCE_MYSQL_USER, and SOURCE_MYSQL_DATABASE in .env."
        )
    return pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        charset=cfg["charset"],
        autocommit=cfg["autocommit"],
        connect_timeout=cfg["connect_timeout"],
        read_timeout=cfg["read_timeout"],
        write_timeout=cfg["write_timeout"],
        cursorclass=pymysql.cursors.DictCursor,
    )


def _posted_value(value) -> str | None:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    text = str(value or "").strip()
    return text or None


def job_from_source_row(row: dict) -> dict | None:
    """Map one ezyjob_job_scrap.jobs row into the upsert payload."""
    if not isinstance(row, dict):
        return None
    source_id = str(row.get("source_id") or row.get("public_id") or row.get("url") or "").strip()
    title = str(row.get("title") or "").strip()
    company = str(row.get("company") or "").strip()
    url = str(row.get("url") or "").strip()
    if not source_id or not title or not company or not url:
        return None
    try:
        days_ago = int(row.get("days_ago") or 0)
    except (TypeError, ValueError):
        days_ago = 0
    return {
        "id": source_id,
        "title": title,
        "company": company,
        "skills": _parse_skills(row.get("skills")),
        "state": str(row.get("state") or "").strip(),
        "location": str(row.get("location") or "").strip(),
        "platform": str(row.get("platform") or "").strip() or "Unknown",
        "daysAgo": max(days_ago, 0),
        "url": url,
        "description": str(row.get("description") or "").strip(),
        "raw_description": row.get("raw_description") or "",
        "posted_at": _posted_value(row.get("posted_at")),
        "job_type": str(row.get("job_type") or "").strip(),
        "work_model": str(row.get("work_model") or "").strip(),
        "experience_level": str(row.get("experience_level") or "").strip(),
        "years_experience": row.get("years_experience"),
        "clearance_required": str(row.get("clearance_required") or "").strip(),
        "us_citizen_required": str(row.get("us_citizen_required") or "").strip(),
        "salaryMin": row.get("salary_min"),
        "salaryMax": row.get("salary_max"),
    }


def _source_max_id(cur) -> int:
    cur.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM jobs")
    row = cur.fetchone() or {}
    try:
        return int(row.get("max_id") or 0)
    except (TypeError, ValueError):
        return 0


def iter_source_job_batches(*, batch_size: int = _BATCH):
    """Yield mapped source jobs in id order."""
    last_id = 0
    size = max(int(batch_size or _BATCH), 1)
    conn = _connect_source()
    try:
        with conn.cursor() as cur:
            max_id = _source_max_id(cur)
            log.info("Job sync reading source jobs through id=%s", max_id)
            while True:
                cur.execute(
                    f"SELECT {_SOURCE_COLUMNS} FROM jobs "
                    "WHERE is_active = 1 AND id > %s AND id <= %s "
                    "ORDER BY id LIMIT %s",
                    (last_id, max_id, size),
                )
                rows = cur.fetchall() or []
                if not rows:
                    break
                jobs = []
                for row in rows:
                    last_id = int(row.get("id") or last_id)
                    mapped = job_from_source_row(row)
                    if mapped:
                        jobs.append(mapped)
                yield jobs
                if len(rows) < size:
                    break
    finally:
        conn.close()


def fetch_source_jobs(*, batch_size: int = _BATCH) -> list[dict]:
    """Read active jobs from the source scrape database."""
    jobs: list[dict] = []
    for batch in iter_source_job_batches(batch_size=batch_size):
        jobs.extend(batch)
    return jobs


def sync_jobs_from_source() -> dict:
    """Upsert source jobs into this app's MySQL jobs table."""
    if not source_mysql_configured():
        raise RuntimeError(
            "Source MySQL is not configured. Set SOURCE_MYSQL_HOST, "
            "SOURCE_MYSQL_USER, and SOURCE_MYSQL_DATABASE in .env."
        )
    if not mysql_configured():
        raise RuntimeError("Local MySQL is not configured. Set MYSQL_* in .env.")
    init_db()
    fetched = 0
    saved = 0
    for batch in iter_source_job_batches():
        fetched += len(batch)
        if batch:
            saved += upsert_jobs(batch)
        log.info("Job sync progress fetched=%s saved=%s", fetched, saved)
    everify = {}
    h1b = {}
    try:
        everify = enrich_jobs_everify(only_unknown=True) or {}
    except Exception:
        log.exception("E-Verify enrich after job sync failed")
    try:
        h1b = enrich_jobs_h1b() or {}
    except Exception:
        log.exception("H-1B enrich after job sync failed")
    result = {
        "ok": True,
        "fetched": fetched,
        "saved": saved,
        "everify": everify,
        "h1b": h1b,
    }
    log.info("Synced %s source jobs into local jobs table (saved=%s)", fetched, saved)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync_jobs_from_source())
