"""MySQL persistence for scraped job listings.

Credentials come from environment / `.env`:
  MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DATABASE
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from jobscraper.sources import platform_filter_values

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")

log = logging.getLogger("jobscraper.db")

_LOCK = threading.Lock()
# One MySQL connection per thread. A single shared connection is closed by one
# request while another request is still reading, which crashes uvicorn and
# IIS then returns 502.
_local = threading.local()
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")
_EVERIFY_INDEX: dict | None = None
_H1B_INDEX: dict | None = None
_H1B_LOAD_LOCK = threading.Lock()
_H1B_LOAD_STARTED = False

# Scraped listings go into the shared ezyjob database, table `jobs`.
JOBS_TABLE = "jobs"
RUNS_TABLE = "job_discovery_scrape_runs"
EVERIFY_TABLE = "job_discovery_everify_employers"
H1B_TABLE = "job_discovery_h1b_sponsors"
ELLIS_TABLE = "job_discovery_ellis_sponsors"
CANDIDATES_TABLE = "job_discovery_candidates"

CREATE_JOBS_SQL = f"""
CREATE TABLE IF NOT EXISTS {JOBS_TABLE} (
  id BIGINT NOT NULL AUTO_INCREMENT,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  public_id CHAR(32) NOT NULL,
  title VARCHAR(512) NOT NULL,
  location VARCHAR(512) NOT NULL,
  description LONGTEXT NOT NULL,
  posted_at DATETIME(6) NULL,
  is_active TINYINT(1) NOT NULL,
  company_ref_id BIGINT NULL,
  platform VARCHAR(120) NOT NULL,
  days_ago INT UNSIGNED NULL,
  company VARCHAR(255) NULL,
  e_verified VARCHAR(64) NOT NULL,
  e_verify_name VARCHAR(255) NOT NULL,
  first_seen_at DATETIME(6) NULL,
  last_seen_at DATETIME(6) NULL,
  skills JSON NOT NULL,
  source_id VARCHAR(255) NULL,
  state VARCHAR(255) NOT NULL,
  url VARCHAR(1000) NOT NULL,
  raw_description LONGTEXT NOT NULL,
  job_type VARCHAR(32) NOT NULL DEFAULT 'fulltime',
  work_model VARCHAR(16) NOT NULL DEFAULT 'unknown',
  experience_level VARCHAR(32) NOT NULL DEFAULT 'unknown',
  years_experience SMALLINT NULL,
  h1b_sponsorship VARCHAR(16) NOT NULL DEFAULT 'unknown',
  clearance_required VARCHAR(16) NOT NULL DEFAULT 'unknown',
  us_citizen_required VARCHAR(16) NOT NULL DEFAULT 'no',
  listing_inferred TINYINT(1) NOT NULL DEFAULT 0,
  salary_min INT NULL,
  salary_max INT NULL,
  salary_parsed TINYINT(1) NOT NULL DEFAULT 0,
  currency VARCHAR(8) NOT NULL DEFAULT 'USD',
  PRIMARY KEY (id),
  UNIQUE KEY uk_jobs_public_id (public_id),
  UNIQUE KEY uk_jobs_source_id (source_id),
  KEY idx_jobs_posted_at (posted_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_EVERIFY_SQL = f"""
CREATE TABLE IF NOT EXISTS {EVERIFY_TABLE} (
  name_key VARCHAR(255) NOT NULL,
  employer VARCHAR(512) NOT NULL,
  dba VARCHAR(512) NULL,
  account_status VARCHAR(64) NULL,
  everify_plus VARCHAR(32) NULL,
  date_enrolled VARCHAR(64) NULL,
  hiring_sites VARCHAR(512) NULL,
  PRIMARY KEY (name_key),
  KEY idx_jd_everify_status (account_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_H1B_SQL = f"""
CREATE TABLE IF NOT EXISTS {H1B_TABLE} (
  name_key VARCHAR(255) NOT NULL,
  employer VARCHAR(512) NOT NULL,
  approvals INT UNSIGNED NOT NULL,
  denials INT UNSIGNED NOT NULL,
  first_fiscal_year SMALLINT NOT NULL,
  last_fiscal_year SMALLINT NOT NULL,
  PRIMARY KEY (name_key),
  KEY idx_jd_h1b_last_year (last_fiscal_year)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_ELLIS_SQL = f"""
CREATE TABLE IF NOT EXISTS {ELLIS_TABLE} (
  name_key VARCHAR(255) NOT NULL,
  employer VARCHAR(512) NOT NULL,
  slug VARCHAR(255) NOT NULL DEFAULT '',
  h1b_filings INT UNSIGNED NOT NULL,
  perm_filings INT UNSIGNED NOT NULL DEFAULT 0,
  first_fiscal_year SMALLINT NOT NULL DEFAULT 0,
  last_fiscal_year SMALLINT NOT NULL DEFAULT 0,
  ellis_url VARCHAR(512) NOT NULL DEFAULT '',
  updated_at DATETIME(6) NOT NULL,
  PRIMARY KEY (name_key),
  KEY idx_jd_ellis_employer (employer)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_CANDIDATES_SQL = f"""
CREATE TABLE IF NOT EXISTS {CANDIDATES_TABLE} (
  candidate_id VARCHAR(64) NOT NULL,
  profile JSON NOT NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  PRIMARY KEY (candidate_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_COMPANIES_SQL = """
CREATE TABLE IF NOT EXISTS companies (
  id BIGINT NOT NULL AUTO_INCREMENT,
  public_id CHAR(32) NOT NULL,
  name VARCHAR(255) NOT NULL,
  normalized_name VARCHAR(255) NOT NULL,
  website VARCHAR(512) NOT NULL DEFAULT '',
  h1b_sponsor TINYINT(1) NULL,
  sponsorship_notes VARCHAR(255) NOT NULL DEFAULT '',
  logo_url VARCHAR(1000) NOT NULL DEFAULT '',
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_companies_public_id (public_id),
  UNIQUE KEY uk_companies_normalized_name (normalized_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

CREATE_RUNS_SQL = f"""
CREATE TABLE IF NOT EXISTS {RUNS_TABLE} (
  id BIGINT NOT NULL AUTO_INCREMENT,
  started_at DATETIME NOT NULL,
  finished_at DATETIME NULL,
  job_count INT NOT NULL DEFAULT 0,
  keywords VARCHAR(512) NULL,
  state VARCHAR(128) NULL,
  platform VARCHAR(128) NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'running',
  error TEXT NULL,
  PRIMARY KEY (id),
  KEY idx_jd_scrape_runs_started (started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""

# ezyjob.jobs.id is a bigint autoincrement. The scraper id is stored in source_id.
UPSERT_SQL = f"""
INSERT INTO {JOBS_TABLE} (
  public_id, source_id, title, company, company_ref_id, skills, state, location,
  platform, days_ago, url, description, raw_description, posted_at, is_active, e_verified, e_verify_name,
  job_type, work_model, experience_level, years_experience, h1b_sponsorship, clearance_required,
  us_citizen_required, listing_inferred, salary_min, salary_max, salary_parsed, currency,
  first_seen_at, last_seen_at, created_at, updated_at
) VALUES (
  %s, %s, %s, %s, %s, %s, %s, %s,
  %s, %s, %s, %s, %s, %s, 1, 'unknown', '',
  %s, %s, %s, %s, %s, %s,
  %s, 1, %s, %s, 1, %s, UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6)
) AS new
ON DUPLICATE KEY UPDATE
  title = new.title,
  e_verified = IF({JOBS_TABLE}.company <=> new.company, {JOBS_TABLE}.e_verified, 'unknown'),
  e_verify_name = IF({JOBS_TABLE}.company <=> new.company, {JOBS_TABLE}.e_verify_name, ''),
  company = new.company,
  company_ref_id = COALESCE(new.company_ref_id, {JOBS_TABLE}.company_ref_id),
  skills = new.skills,
  state = new.state,
  location = new.location,
  platform = new.platform,
  days_ago = new.days_ago,
  url = new.url,
  description = IF(
    CHAR_LENGTH(new.description) > CHAR_LENGTH({JOBS_TABLE}.description),
    new.description,
    {JOBS_TABLE}.description
  ),
  raw_description = IF(
    JSON_VALID(new.raw_description)
      AND JSON_VALID({JOBS_TABLE}.raw_description)
      AND CHAR_LENGTH({JOBS_TABLE}.raw_description) > 2
      AND CHAR_LENGTH(new.raw_description) > 2,
    JSON_MERGE_PATCH({JOBS_TABLE}.raw_description, new.raw_description),
    IF(
      CHAR_LENGTH(new.raw_description) > 2,
      new.raw_description,
      IF(CHAR_LENGTH({JOBS_TABLE}.raw_description) > 2, {JOBS_TABLE}.raw_description, '{{}}')
    )
  ),
  posted_at = new.posted_at,
  job_type = new.job_type,
  work_model = new.work_model,
  experience_level = new.experience_level,
  years_experience = new.years_experience,
  h1b_sponsorship = IF(
    new.h1b_sponsorship = 'no',
    'no',
    IF(
      new.h1b_sponsorship = 'yes' OR {JOBS_TABLE}.h1b_sponsorship = 'yes',
      'yes',
      new.h1b_sponsorship
    )
  ),
  clearance_required = new.clearance_required,
  us_citizen_required = new.us_citizen_required,
  salary_min = COALESCE(new.salary_min, {JOBS_TABLE}.salary_min),
  salary_max = COALESCE(new.salary_max, {JOBS_TABLE}.salary_max),
  salary_parsed = 1,
  currency = new.currency,
  listing_inferred = 1,
  is_active = 1,
  last_seen_at = UTC_TIMESTAMP(6),
  updated_at = UTC_TIMESTAMP(6)
"""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def mysql_config() -> dict | None:
    host = _env("MYSQL_HOST")
    user = _env("MYSQL_USER")
    database = _env("MYSQL_DATABASE")
    if not host or not user or not database:
        return None
    if not _DB_NAME_RE.fullmatch(database):
        log.error("MYSQL_DATABASE must be letters, numbers, underscore only")
        return None
    try:
        port = int(_env("MYSQL_PORT", "3306") or "3306")
    except ValueError:
        port = 3306
    return {
        "host": host,
        "port": port,
        "user": user,
        "password": os.getenv("MYSQL_PASSWORD") or "",
        "database": database,
        "charset": "utf8mb4",
        "autocommit": True,
        "connect_timeout": int(_env("MYSQL_CONNECT_TIMEOUT", "5") or "5"),
        "read_timeout": int(_env("MYSQL_READ_TIMEOUT", "20") or "20"),
        "write_timeout": int(_env("MYSQL_WRITE_TIMEOUT", "60") or "60"),
    }


def mysql_configured() -> bool:
    return mysql_config() is not None


def _connect(cfg: dict, *, with_database: bool = True):
    import pymysql

    kwargs = {
        "host": cfg["host"],
        "port": cfg["port"],
        "user": cfg["user"],
        "password": cfg["password"],
        "charset": cfg["charset"],
        "autocommit": cfg["autocommit"],
        "connect_timeout": cfg["connect_timeout"],
        "read_timeout": cfg["read_timeout"],
        "write_timeout": cfg["write_timeout"],
        "cursorclass": pymysql.cursors.DictCursor,
    }
    if with_database:
        kwargs["database"] = cfg["database"]
    return pymysql.connect(**kwargs)


def _ensure_database(cfg: dict) -> None:
    conn = _connect(cfg, with_database=False)
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{cfg['database']}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        conn.close()


def _tune_session(conn) -> None:
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION wait_timeout=300")
            cur.execute("SET SESSION interactive_timeout=300")
            cur.execute("SET SESSION max_execution_time=20000")
            cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci")
    except Exception:
        pass


def get_conn():
    cfg = mysql_config()
    if not cfg:
        return None
    conn = getattr(_local, "conn", None)
    if conn is not None and getattr(conn, "open", False):
        try:
            conn.ping(reconnect=False)
            return conn
        except Exception:
            close_conn()
    conn = _connect(cfg)
    _tune_session(conn)
    _local.conn = conn
    return conn


def close_conn() -> None:
    conn = getattr(_local, "conn", None)
    _local.conn = None
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass


def _ensure_job_columns(cur) -> None:
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'e_verified'")
    if not cur.fetchone():
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} "
            "ADD COLUMN e_verified VARCHAR(16) NOT NULL DEFAULT 'unknown'"
        )
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'e_verify_name'")
    if not cur.fetchone():
        cur.execute(f"ALTER TABLE {JOBS_TABLE} ADD COLUMN e_verify_name VARCHAR(512) NULL")
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'job_type'")
    if not cur.fetchone():
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} "
            "ADD COLUMN job_type VARCHAR(32) NOT NULL DEFAULT 'fulltime'"
        )
    for name, ddl in (
        ("work_model", "VARCHAR(16) NOT NULL DEFAULT 'unknown'"),
        ("experience_level", "VARCHAR(32) NOT NULL DEFAULT 'unknown'"),
        ("years_experience", "SMALLINT NULL"),
        ("h1b_sponsorship", "VARCHAR(16) NOT NULL DEFAULT 'unknown'"),
        ("clearance_required", "VARCHAR(16) NOT NULL DEFAULT 'unknown'"),
        ("listing_inferred", "TINYINT(1) NOT NULL DEFAULT 0"),
    ):
        cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE '{name}'")
        if not cur.fetchone():
            cur.execute(f"ALTER TABLE {JOBS_TABLE} ADD COLUMN {name} {ddl}")
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'description'")
    description_column = cur.fetchone()
    description_type = ""
    if description_column:
        for key, value in description_column.items():
            if str(key).lower() == "type":
                description_type = str(value or "").lower()
                break
    if not description_column:
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} "
            "ADD COLUMN description LONGTEXT NOT NULL DEFAULT ('')"
        )
    elif not description_type.startswith("longtext"):
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} MODIFY COLUMN description LONGTEXT NOT NULL"
        )
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'raw_description'")
    raw_column = cur.fetchone()
    if not raw_column:
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} "
            "ADD COLUMN raw_description LONGTEXT NOT NULL DEFAULT ('')"
        )
    elif str(raw_column.get("Null") or "").upper() == "YES":
        cur.execute(
            f"UPDATE {JOBS_TABLE} SET raw_description = '' WHERE raw_description IS NULL"
        )
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} MODIFY COLUMN raw_description LONGTEXT NOT NULL"
        )
    cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE 'us_citizen_required'")
    if not cur.fetchone():
        cur.execute(
            f"ALTER TABLE {JOBS_TABLE} "
            "ADD COLUMN us_citizen_required VARCHAR(16) NOT NULL DEFAULT 'no'"
        )
        cur.execute(f"UPDATE {JOBS_TABLE} SET listing_inferred = 0")
    for name, ddl in (
        ("salary_min", "INT NULL"),
        ("salary_max", "INT NULL"),
        ("salary_parsed", "TINYINT(1) NOT NULL DEFAULT 0"),
    ):
        cur.execute(f"SHOW COLUMNS FROM {JOBS_TABLE} LIKE '{name}'")
        if not cur.fetchone():
            cur.execute(f"ALTER TABLE {JOBS_TABLE} ADD COLUMN {name} {ddl}")
    _ensure_currency_column(cur, JOBS_TABLE, create=True)
    _ensure_currency_column(cur, "companies", create=False)
    _ensure_required_defaults(cur, JOBS_TABLE, _JOBS_INSERT_COLUMNS)
    _ensure_required_defaults(cur, "companies", _COMPANIES_INSERT_COLUMNS)
    try:
        cur.execute(f"ALTER TABLE {JOBS_TABLE} ADD KEY idx_jd_jobs_everify (e_verified)")
    except Exception:
        pass


def init_db() -> bool:
    cfg = mysql_config()
    if not cfg:
        log.info("MySQL not configured; jobs stay in data/jobs.json")
        return False
    try:
        _ensure_database(cfg)
        conn = get_conn()
        if conn is None:
            return False
        with conn.cursor() as cur:
            cur.execute(CREATE_JOBS_SQL)
            cur.execute(CREATE_COMPANIES_SQL)
            cur.execute(CREATE_RUNS_SQL)
            cur.execute(CREATE_EVERIFY_SQL)
            cur.execute(CREATE_H1B_SQL)
            cur.execute(CREATE_ELLIS_SQL)
            cur.execute(CREATE_CANDIDATES_SQL)
            _ensure_job_columns(cur)
            from jobscraper.sources import ensure_sources

            ensure_sources(cur)
        log.info("MySQL ready (%s/%s)", cfg["host"], cfg["database"])
        start_salary_backfill()
        return True
    except Exception:
        close_conn()
        log.exception("MySQL init failed")
        return False


def backfill_listing_fields() -> int:
    """Fill work model, experience, H1B, clearance, and US citizen on rows saved before those columns existed."""
    if not mysql_configured():
        return 0
    from jobscraper.job_fields import infer_listing_fields

    conn = get_conn()
    if conn is None:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT id, title, company, location, state, description, job_type "
                f"FROM {JOBS_TABLE} WHERE listing_inferred = 0"
            )
            rows = cur.fetchall() or []
            if not rows:
                return 0
            payload = []
            for row in rows:
                fields = infer_listing_fields(
                    title=row.get("title") or "",
                    location=row.get("location") or "",
                    state=row.get("state") or "",
                    description=row.get("description") or "",
                    job_type=row.get("job_type") or "",
                )
                payload.append(
                    (
                        fields["work_model"],
                        str(fields["experience_level"] or "unknown")[:32],
                        fields["years_experience"],
                        _resolved_h1b(row.get("company"), fields["h1b_sponsorship"]),
                        fields["clearance_required"],
                        fields["us_citizen_required"],
                        fields["job_type"],
                        row["id"],
                    )
                )
            cur.executemany(
                f"UPDATE {JOBS_TABLE} SET work_model=%s, experience_level=%s, "
                f"years_experience=%s, h1b_sponsorship=%s, clearance_required=%s, "
                f"us_citizen_required=%s, job_type=%s, listing_inferred=1 WHERE id=%s",
                payload,
            )
        log.info("Backfilled listing fields on %s jobs", len(payload))
        return len(payload)
    except Exception:
        close_conn()
        log.exception("Listing field backfill failed")
        return 0


_SALARY_BACKFILL_STARTED = False


def backfill_salaries() -> int:
    """Fill salary_min and salary_max from listings saved before those columns were parsed."""
    if not mysql_configured():
        return 0
    from jobscraper.salary import salary_bounds

    cfg = mysql_config()
    if not cfg:
        return 0
    tuned = dict(cfg)
    tuned["read_timeout"] = 120
    tuned["write_timeout"] = 120
    conn = None
    updated = 0
    examined = 0
    last_id = 0
    try:
        conn = _connect(tuned)
        _tune_session(conn)
        with conn.cursor() as cur:
            try:
                cur.execute("SET SESSION max_execution_time=120000")
            except Exception:
                pass
        while True:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, title, LEFT(description, 12000) AS description, raw_description "
                    f"FROM {JOBS_TABLE} WHERE id > %s AND salary_parsed = 0 ORDER BY id LIMIT 20",
                    (last_id,),
                )
                rows = list(cur.fetchall() or [])
            if not rows:
                break
            payload = []
            for row in rows:
                last_id = int(row["id"])
                examined += 1
                low, high = salary_bounds(
                    {
                        "title": row.get("title") or "",
                        "description": row.get("description") or "",
                        "raw_description": row.get("raw_description") or "",
                    }
                )
                if low is not None or high is not None:
                    updated += 1
                payload.append((low, high, last_id))
            with conn.cursor() as cur:
                cur.executemany(
                    f"UPDATE {JOBS_TABLE} SET salary_min=%s, salary_max=%s, salary_parsed=1 "
                    f"WHERE id=%s AND salary_parsed=0",
                    payload,
                )
        log.info("Backfilled salary on %s of %s jobs", updated, examined)
        return updated
    except Exception:
        log.exception("Salary backfill failed")
        return updated
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def start_salary_backfill() -> None:
    """Read salary off jobs already stored. One pass per process, off the request path."""
    global _SALARY_BACKFILL_STARTED
    if _SALARY_BACKFILL_STARTED or not mysql_configured():
        return
    _SALARY_BACKFILL_STARTED = True
    threading.Thread(
        target=backfill_salaries,
        name="salary-backfill",
        daemon=True,
    ).start()


def clear_copied_api_raw_descriptions() -> int:
    """Remove raw_description values that were copied from our own jobs API fields.

    The real value is the source payload captured while scraping. Those copies
    are marked by api_id, which source boards do not send.
    """
    if not mysql_configured():
        return 0
    conn = get_conn()
    if conn is None:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {JOBS_TABLE} SET raw_description = '' "
                f"WHERE raw_description <> '' "
                f"AND CAST(raw_description AS CHAR) LIKE %s",
                ('%"api_id"%',),
            )
            cleared = int(cur.rowcount or 0)
        if cleared:
            log.info("Cleared copied API fields from raw_description on %s jobs", cleared)
        return cleared
    except Exception:
        close_conn()
        log.exception("raw_description cleanup failed")
        return 0


_STARTUP_MAINTENANCE_STARTED = False


def _is_placeholder_url(url: str) -> bool:
    """jobs.example.com and other example.com links are demo rows, not postings."""
    host = urlparse(str(url or "").strip()).netloc.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host == "example.com" or host.endswith(".example.com")


def _is_placeholder_source(source_id: str) -> bool:
    text = str(source_id or "").strip().lower()
    return text.startswith("seed-") or text == "seed"


def _is_placeholder_platform(platform: str) -> bool:
    return str(platform or "").strip().lower() == "seed"


def delete_placeholder_jobs() -> int:
    """Remove Seed / example.com demo rows so they never show in the jobs UI."""
    if not mysql_configured():
        return 0
    conn = get_conn()
    if conn is None:
        return 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {JOBS_TABLE} "
                f"WHERE platform = %s OR source_id LIKE %s "
                f"OR url LIKE %s OR url LIKE %s",
                ("Seed", "seed-%", "%://jobs.example.com/%", "%://example.com/%"),
            )
            removed = int(cur.rowcount or 0)
        if removed:
            log.info("Removed %s Seed/placeholder job rows", removed)
        return removed
    except Exception:
        close_conn()
        log.exception("placeholder job cleanup failed")
        return 0


def _startup_maintenance() -> None:
    """Backfill and cleanup after uvicorn is already listening on port 9001."""
    global _EVERIFY_INDEX
    try:
        ensure_jobs_posted_index()
        delete_placeholder_jobs()
        backfill_listing_fields()
        _EVERIFY_INDEX = None
        from jobscraper.everify import load_rows_from_csv

        if everify_count() <= 0:
            rows = load_rows_from_csv()
            if rows:
                replace_everify_employers(rows)
        enrich_jobs_everify(only_unknown=True)
        clear_copied_api_raw_descriptions()
    except Exception:
        log.exception("Startup maintenance failed")
    start_dice_description_backfill()


def start_startup_maintenance() -> None:
    global _STARTUP_MAINTENANCE_STARTED
    if _STARTUP_MAINTENANCE_STARTED or not mysql_configured():
        return
    _STARTUP_MAINTENANCE_STARTED = True
    threading.Thread(
        target=_startup_maintenance,
        name="startup-maintenance",
        daemon=True,
    ).start()


_DICE_BACKFILL_LOCK = threading.Lock()
_DICE_BACKFILL_RUNNING = False


def start_dice_description_backfill() -> None:
    """Fill title-only descriptions from each board's own posting page."""
    global _DICE_BACKFILL_RUNNING
    if not mysql_configured():
        return
    with _DICE_BACKFILL_LOCK:
        if _DICE_BACKFILL_RUNNING:
            return
        _DICE_BACKFILL_RUNNING = True
    threading.Thread(
        target=_run_description_backfill,
        name="posting-descriptions",
        daemon=True,
    ).start()


def _run_description_backfill() -> None:
    global _DICE_BACKFILL_RUNNING
    try:
        _fill_short_dice_descriptions()
    finally:
        with _DICE_BACKFILL_LOCK:
            _DICE_BACKFILL_RUNNING = False


_SHORT_DESCRIPTION_PLATFORMS = (
    "BambooHR",
    "Dice",
    "LinkedIn",
    "Rippling",
    "SmartRecruiters",
    "Workday",
    "Y Combinator",
)


def _fill_short_dice_descriptions() -> None:
    import time
    import urllib.error

    from jobscraper.agent_reach import fetch_posting_paragraph

    conn = get_conn()
    if conn is None:
        return
    filled = 0
    for platform in _SHORT_DESCRIPTION_PLATFORMS:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, url, title, platform FROM {JOBS_TABLE} "
                    f"WHERE platform = %s AND CHAR_LENGTH(description) < 120 AND TRIM(url) <> ''",
                    (platform,),
                )
                rows = list(cur.fetchall() or [])
        except Exception:
            close_conn()
            log.exception("Could not list short job descriptions")
            return
        if not rows:
            continue
        pause = 0.6 if platform == "Workday" else 0.25
        log.info("Filling %s short %s descriptions from posting pages", len(rows), platform)
        failures = 0
        rate_limits = 0
        for row in rows:
            time.sleep(pause)
            url = str(row.get("url") or "").strip()
            if not url:
                continue
            try:
                text = fetch_posting_paragraph(platform, url)
            except urllib.error.HTTPError as exc:
                if exc.code == 429:
                    rate_limits += 1
                    time.sleep(3)
                    if rate_limits >= 8:
                        log.warning("Stopped %s description fill after rate limits", platform)
                        break
                    continue
                if exc.code not in {404, 410}:
                    failures += 1
                if failures >= 20:
                    log.warning("Stopped %s description fill after repeated request failures", platform)
                    break
                continue
            except Exception:
                failures += 1
                if failures >= 20:
                    log.warning("Stopped %s description fill after repeated request failures", platform)
                    break
                continue
            failures = 0
            if not text:
                continue
            payload = json.dumps({"jobDescription": text}, ensure_ascii=False)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        f"UPDATE {JOBS_TABLE} SET description = %s, "
                        f"raw_description = IF("
                        f"JSON_VALID(raw_description) AND CHAR_LENGTH(raw_description) > 2 "
                        f"AND CAST(raw_description AS CHAR) NOT LIKE %s, "
                        f"JSON_MERGE_PATCH(raw_description, %s), "
                        f"IF(CHAR_LENGTH(raw_description) > 2 AND CAST(raw_description AS CHAR) NOT LIKE %s, "
                        f"raw_description, %s)) "
                        f"WHERE id = %s AND CHAR_LENGTH(description) < CHAR_LENGTH(%s)",
                        (text, '%"api_id"%', payload, '%"api_id"%', payload, row["id"], text),
                    )
                filled += 1
            except Exception:
                close_conn()
                conn = get_conn()
                if conn is None:
                    log.info("Filled %s descriptions from posting pages", filled)
                    return
                log.exception("Job description update failed")
    log.info("Filled %s descriptions from posting pages", filled)


def _as_skills_json(value) -> str:
    if not value:
        items = []
    elif isinstance(value, list):
        items = [str(v).strip() for v in value if str(v).strip()]
    else:
        items = [part.strip() for part in str(value).split(",") if part.strip()]
    return json.dumps(items, ensure_ascii=False)


def _clip(value, limit: int, default: str = "") -> str:
    text = str(value or "").strip()
    return (text or default)[:limit]


def _public_id(value: str) -> str:
    return hashlib.md5(value.encode("utf-8")).hexdigest()


def _company_key(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())[:255]


def _posted_mysql(value) -> str | None:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    text = str(value or "").strip()
    if not text or text.lower() in {"none", "nat", "nan"}:
        return None
    if text.isdigit():
        try:
            stamp = int(text)
            if stamp > 10_000_000_000:
                stamp //= 1000
            return datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return None
    cleaned = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            return text[:10] + " 00:00:00"
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _listing_fields(job: dict, description: str) -> dict:
    from jobscraper.job_fields import infer_listing_fields

    fields = infer_listing_fields(
        title=str(job.get("title") or ""),
        location=str(job.get("location") or ""),
        state=str(job.get("state") or ""),
        description=description,
        job_type=job.get("job_type") or "",
    )
    level = str(fields["experience_level"] or "unknown")
    return {
        "job_type": fields["job_type"],
        "work_model": str(fields["work_model"] or "unknown")[:16],
        "experience_level": level[:32],
        "years_experience": fields["years_experience"],
        "h1b_sponsorship": _resolved_h1b(
            job.get("company"), fields["h1b_sponsorship"]
        )[:16],
        "clearance_required": str(fields["clearance_required"] or "unknown")[:16],
        "us_citizen_required": str(fields["us_citizen_required"] or "no")[:16],
    }


def _json_ready(value):
    """Turn API payloads into values json.dumps can store."""
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", "ignore")
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if hasattr(value, "item"):
        try:
            return _json_ready(value.item())
        except Exception:
            pass
    return str(value)


_API_JOB_KEYS = {
    "id",
    "title",
    "company",
    "skills",
    "state",
    "location",
    "platform",
    "daysAgo",
    "url",
    "description",
    "job_type",
    "work_model",
    "experience_level",
    "years_experience",
    "h1b_sponsorship",
    "clearance_required",
    "us_citizen_required",
    "posted_at",
    "e_verified",
    "e_verify_name",
    "api_id",
    "job_id",
    "search_text",
    "raw",
    "raw_description",
}


def _is_copied_api_job(value: dict) -> bool:
    """True when this object is our jobs API row, not a scraped source payload."""
    if "api_id" in value:
        return True
    copied = {"e_verified", "e_verify_name", "daysAgo", "us_citizen_required"}
    return copied.issubset(value) and set(value).issubset(_API_JOB_KEYS)


def _is_empty_source_value(value) -> bool:
    if value is None or value == [] or value == {}:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, float) and value != value:
        return True
    return False


def source_extras(value) -> dict:
    """Scraped fields that are not already stored in our job columns."""
    if isinstance(value, str):
        text = value.strip()
        if not text or text in {"{}", "[]", "null"}:
            return {}
        if text[:1] in "{[":
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return {"text": text[:500000]}
            return source_extras(parsed)
        return {"text": text[:500000]}
    if isinstance(value, list):
        items = [item for item in (_json_ready(item) for item in value) if not _is_empty_source_value(item)]
        return {"items": items} if items else {}
    if not isinstance(value, dict):
        if _is_empty_source_value(value):
            return {}
        ready = _json_ready(value)
        return {} if _is_empty_source_value(ready) else {"value": ready}
    if _is_copied_api_job(value):
        return {}
    extra = {}
    for key, item in _json_ready(value).items():
        if str(key) in _API_JOB_KEYS:
            continue
        if _is_empty_source_value(item):
            continue
        extra[str(key)] = item
    return extra


def source_extras_json(value) -> str:
    """JSON object of scraped fields outside our columns. Empty object when there are none."""
    try:
        return json.dumps(source_extras(value), ensure_ascii=False)[:500000]
    except (TypeError, ValueError):
        return "{}"


def _raw_description_json(job: dict) -> str:
    """Scrape fields that are not already our job columns."""
    raw = job.get("raw")
    if raw is None or raw == "":
        raw = job.get("raw_description")
    return source_extras_json(raw)


def _salary_amount(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number


def _years_value(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _row_from_item(job: dict) -> dict | None:
    source_id = _clip(job.get("id"), 255)
    title = _clip(job.get("title"), 512)
    company = _clip(job.get("company"), 255)
    if not source_id or not title or not company:
        return None
    url = _clip(job.get("url"), 1000)
    platform = _clip(job.get("platform"), 120, "Unknown")
    if (
        _is_placeholder_url(url)
        or _is_placeholder_source(source_id)
        or _is_placeholder_platform(platform)
    ):
        return None
    skills = _as_skills_json(job.get("skills"))
    description = str(job.get("description") or job.get("search_text") or "").strip()
    try:
        days_ago = int(job.get("daysAgo") or 0)
    except (TypeError, ValueError):
        days_ago = 0
    return {
        "public_id": _public_id(source_id),
        "source_id": source_id,
        "title": title,
        "company": company,
        "company_key": _company_key(company),
        "skills": skills,
        "state": _clip(job.get("state"), 255),
        "location": _clip(job.get("location"), 512, "United States"),
        "platform": platform,
        "days_ago": max(days_ago, 0),
        "url": url,
        "description": description,
        "raw_description": _raw_description_json(job),
        "posted_at": _posted_mysql(job.get("posted_at")),
        **_listing_fields(job, description),
        **_salary_fields(job),
    }


def _salary_fields(job: dict) -> dict:
    from jobscraper.salary import salary_bounds

    salary_min, salary_max = salary_bounds(job)
    return {
        "salary_min": salary_min,
        "salary_max": salary_max,
        "currency": _currency_code(job),
    }


def _currency_code(job: dict) -> str:
    """ISO currency for the shared jobs.currency column. US listings default to USD."""
    for key in ("currency", "salaryCurrency", "currency_code", "currencyCode"):
        compact = re.sub(r"[\s.]", "", str(job.get(key) or "")).upper()
        if compact in {"$", "US$"}:
            return "USD"
        if re.fullmatch(r"[A-Z]{3}", compact):
            return compact
    return "USD"


def _ensure_currency_column(cur, table: str, *, create: bool) -> None:
    """Make currency insertable. The shared table can require it with no default."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        return
    cur.execute(f"SHOW COLUMNS FROM {table} LIKE 'currency'")
    column = cur.fetchone()
    if not column:
        if create:
            cur.execute(
                f"ALTER TABLE {table} ADD COLUMN currency VARCHAR(8) NOT NULL DEFAULT 'USD'"
            )
        return
    if str(column.get("Null") or "").upper() == "YES" or column.get("Default") is not None:
        return
    col_type = str(column.get("Type") or "varchar(8)")
    default_sql = _column_default_sql("currency", col_type)
    if default_sql is None or not _safe_column_type(col_type):
        return
    cur.execute(
        f"ALTER TABLE {table} MODIFY COLUMN currency {col_type} NOT NULL DEFAULT {default_sql}"
    )


_JOBS_INSERT_COLUMNS = {
    "public_id",
    "source_id",
    "title",
    "company",
    "company_ref_id",
    "skills",
    "state",
    "location",
    "platform",
    "days_ago",
    "url",
    "description",
    "raw_description",
    "posted_at",
    "is_active",
    "e_verified",
    "e_verify_name",
    "job_type",
    "work_model",
    "experience_level",
    "years_experience",
    "h1b_sponsorship",
    "clearance_required",
    "us_citizen_required",
    "listing_inferred",
    "salary_min",
    "salary_max",
    "salary_parsed",
    "currency",
    "first_seen_at",
    "last_seen_at",
    "created_at",
    "updated_at",
}

_COMPANIES_INSERT_COLUMNS = {
    "public_id",
    "name",
    "normalized_name",
    "website",
    "h1b_sponsor",
    "sponsorship_notes",
    "logo_url",
    "created_at",
    "updated_at",
}


def _safe_column_type(col_type: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9(),' ]+", col_type or "") is not None


def _column_default_sql(name: str, col_type: str) -> str | None:
    """A literal MySQL can store when an INSERT omits a NOT NULL column."""
    kind = (col_type or "").lower()
    if name == "currency" and kind.startswith(("char", "varchar", "enum", "set", "text")):
        if kind.startswith(("enum", "set")):
            options = re.findall(r"'([^']*)'", col_type)
            if "USD" in options:
                return "'USD'"
            if options:
                return "'" + options[0].replace("'", "''") + "'"
        return "'USD'"
    if kind.startswith(("enum", "set")):
        options = re.findall(r"'([^']*)'", col_type)
        if not options:
            return None
        return "'" + options[0].replace("'", "''") + "'"
    if kind.startswith(("char", "varchar", "binary", "varbinary")):
        return "''"
    if kind.startswith(("tinytext", "text", "mediumtext", "longtext", "tinyblob", "blob", "mediumblob", "longblob")):
        return "('')"
    if kind.startswith("json"):
        return "(JSON_OBJECT())"
    if kind.startswith(("tinyint", "smallint", "mediumint", "int", "bigint", "decimal", "numeric", "float", "double", "bit", "year", "bool")):
        return "0"
    if kind.startswith("datetime") or kind.startswith("timestamp"):
        return "'1970-01-01 00:00:00'"
    if kind.startswith("date"):
        return "'1970-01-01'"
    if kind.startswith("time"):
        return "'00:00:00'"
    return None


def _ensure_required_defaults(cur, table: str, written: set[str]) -> list[str]:
    """Give every omitted NOT NULL column a default so one shared table cannot fail the save."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", table):
        return []
    cur.execute(f"SHOW COLUMNS FROM {table}")
    repaired = []
    for column in cur.fetchall() or []:
        name = str(column.get("Field") or "")
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            continue
        if name in written or name == "id":
            continue
        if str(column.get("Null") or "").upper() == "YES" or column.get("Default") is not None:
            continue
        extra = str(column.get("Extra") or "").lower()
        if "auto_increment" in extra or "generated" in extra:
            continue
        col_type = str(column.get("Type") or "")
        default_sql = _column_default_sql(name, col_type)
        if default_sql is None or not _safe_column_type(col_type):
            log.warning("Required column %s.%s has no default this scraper can set (%s)", table, name, col_type)
            continue
        cur.execute(
            f"ALTER TABLE {table} MODIFY COLUMN `{name}` {col_type} NOT NULL DEFAULT {default_sql}"
        )
        repaired.append(name)
        log.info("Set default on %s.%s so job saves can omit it", table, name)
    return repaired


def _company_ids(cur, names: dict[str, str]) -> dict[str, int]:
    """Map normalized company name -> companies.id, inserting a row when missing."""
    found: dict[str, int] = {}
    for key, name in names.items():
        if not key or key in found:
            continue
        cur.execute(
            "SELECT id FROM companies WHERE normalized_name = %s OR LOWER(name) = %s LIMIT 1",
            (key, key),
        )
        row = cur.fetchone()
        if row:
            found[key] = int(row["id"])
            _mark_company_h1b(cur, int(row["id"]), name)
            continue
        sponsor = _company_h1b_note(name)
        cur.execute(
            """
            INSERT INTO companies (
              public_id, name, normalized_name, website, h1b_sponsor,
              sponsorship_notes, logo_url, created_at, updated_at
            ) VALUES (%s, %s, %s, '', %s, %s, '', UTC_TIMESTAMP(6), UTC_TIMESTAMP(6))
            ON DUPLICATE KEY UPDATE updated_at = companies.updated_at
            """,
            (_public_id("company:" + key), name, key, 1 if sponsor else 0, sponsor or ""),
        )
        cur.execute(
            "SELECT id FROM companies WHERE public_id = %s OR normalized_name = %s LIMIT 1",
            (_public_id("company:" + key), key),
        )
        row = cur.fetchone()
        if row:
            found[key] = int(row["id"])
            _mark_company_h1b(cur, int(row["id"]), name)
    return found


def upsert_jobs(jobs: list[dict]) -> int:
    if not jobs or not mysql_configured():
        return 0
    rows = [row for row in (_row_from_item(job) for job in jobs) if row]
    if not rows:
        return 0
    unique = {}
    for row in rows:
        unique[row["source_id"]] = row
    by_url = {}
    for row in unique.values():
        by_url[row["url"] or f"id:{row['source_id']}"] = row
    rows = list(by_url.values())
    conn = get_conn()
    if conn is None:
        return 0
    try:
        with _LOCK:
            with conn.cursor() as cur:
                _ensure_currency_column(cur, JOBS_TABLE, create=True)
                _ensure_currency_column(cur, "companies", create=False)
                _ensure_required_defaults(cur, JOBS_TABLE, _JOBS_INSERT_COLUMNS)
                _ensure_required_defaults(cur, "companies", _COMPANIES_INSERT_COLUMNS)
                company_ids = _company_ids(
                    cur,
                    {row["company_key"]: row["company"] for row in rows if row["company_key"]},
                )
                try:
                    cur.execute("SET SESSION max_execution_time=0")
                except Exception:
                    pass
                for start in range(0, len(rows), 200):
                    chunk = rows[start : start + 200]
                    payload = [
                        (
                            row["public_id"],
                            row["source_id"],
                            row["title"],
                            row["company"],
                            company_ids.get(row["company_key"]),
                            row["skills"],
                            row["state"],
                            row["location"],
                            row["platform"],
                            row["days_ago"],
                            row["url"],
                            row["description"],
                            row["raw_description"] or "",
                            row["posted_at"],
                            row["job_type"] if row["job_type"] in {"fulltime", "parttime", "contract", "internship"} else "fulltime",
                            row["work_model"],
                            row["experience_level"],
                            row["years_experience"],
                            row["h1b_sponsorship"],
                            row["clearance_required"],
                            row["us_citizen_required"],
                            row["salary_min"],
                            row["salary_max"],
                            row["currency"],
                        )
                        for row in chunk
                    ]
                    cur.executemany(UPSERT_SQL, payload)
                try:
                    cur.execute("SET SESSION max_execution_time=20000")
                except Exception:
                    pass
        return len(rows)
    except Exception:
        close_conn()
        log.exception("MySQL upsert failed")
        raise


def _parse_skills(value) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [part.strip() for part in value.split(",") if part.strip()]
        if isinstance(parsed, list):
            return [str(v).strip() for v in parsed if str(v).strip()]
    return []


def _days_ago_from_iso(value: str | None, fallback: int = 0) -> int:
    if not value:
        return fallback
    cleaned = str(value).strip().replace("Z", "+00:00")
    try:
        posted = datetime.fromisoformat(cleaned)
    except ValueError:
        return fallback
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    return max(0, int((datetime.now(timezone.utc) - posted).total_seconds() // 86400))


def _as_e_verified(value) -> str:
    """Stored flag as true, false, or unknown."""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value or "").strip().lower()
    if text in {"true", "yes", "1"}:
        return "true"
    if text in {"false", "no", "0"}:
        return "false"
    return "unknown"


def _parse_raw_description(value):
    """Always an object of scrape fields that are not our columns."""
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "ignore")
    return source_extras(value)


def _job_payload(row: dict, *, include_raw: bool) -> dict:
    posted = row.get("posted_at")
    if isinstance(posted, datetime):
        posted = posted.strftime("%Y-%m-%d %H:%M:%S")
    days = _days_ago_from_iso(posted, int(row.get("days_ago") or 0))
    payload = {
        "id": row.get("id"),
        "title": row.get("title"),
        "company": row.get("company"),
        "skills": _parse_skills(row.get("skills")),
        "state": row.get("state") or "",
        "location": row.get("location") or "",
        "platform": row.get("platform") or "",
        "daysAgo": days,
        "url": row.get("url") or "",
        "description": row.get("description") or "",
        "job_type": row.get("job_type") or "fulltime",
        "work_model": row.get("work_model") or "unknown",
        "experience_level": row.get("experience_level") or "unknown",
        "years_experience": _years_value(row.get("years_experience")),
        "h1b_sponsorship": row.get("h1b_sponsorship") or "unknown",
        "clearance_required": row.get("clearance_required") or "unknown",
        "us_citizen_required": "yes" if row.get("us_citizen_required") == "yes" else "no",
        "salaryMin": _salary_amount(row.get("salary_min")),
        "salaryMax": _salary_amount(row.get("salary_max")),
        "posted_at": posted,
        "e_verified": _as_e_verified(row.get("e_verified")),
        "e_verify_name": row.get("e_verify_name"),
    }
    if row.get("api_id") is not None:
        payload["job_id"] = int(row["api_id"])
    if include_raw:
        payload["raw_description"] = _parse_raw_description(row.get("raw_description"))
    return payload


def _job_from_row(row: dict) -> dict:
    return _job_payload(row, include_raw=True)


def attach_descriptions(jobs: list[dict]) -> None:
    """Replace any shortened description with the full text stored in MySQL."""
    ids = []
    seen = set()
    for job in jobs:
        try:
            job_id = int(job["job_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if job_id not in seen:
            seen.add(job_id)
            ids.append(job_id)
    found = _descriptions_by_id(ids)
    for job in jobs:
        try:
            job_id = int(job["job_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if job_id in found:
            job["description"] = found[job_id]


def _descriptions_by_id(ids: list[int]) -> dict[int, str]:
    if not ids or not mysql_configured():
        return {}
    found: dict[int, str] = {}
    conn = get_conn()
    if conn is None:
        return {}
    try:
        with conn.cursor() as cur:
            for start in range(0, len(ids), 50):
                chunk = ids[start : start + 50]
                slots = ", ".join(["%s"] * len(chunk))
                cur.execute(
                    f"SELECT id, description FROM {JOBS_TABLE} WHERE id IN ({slots})",
                    chunk,
                )
                for row in cur.fetchall() or []:
                    found[int(row["id"])] = str(row.get("description") or "")
        return found
    except Exception:
        close_conn()
        log.exception("description lookup failed")
        return found


def attach_raw_descriptions(jobs: list[dict]) -> None:
    """Fill raw_description from MySQL for these rows only."""
    ids: list[int] = []
    seen: set[int] = set()
    for job in jobs:
        try:
            job_id = int(job["job_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if job_id not in seen:
            seen.add(job_id)
            ids.append(job_id)
    found = _raw_descriptions_by_id(ids)
    for job in jobs:
        try:
            job_id = int(job["job_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if job_id in found:
            job["raw_description"] = found[job_id]
        else:
            job["raw_description"] = source_extras(job.get("raw_description"))


def _raw_descriptions_by_id(ids: list[int]) -> dict[int, object]:
    if not ids or not mysql_configured():
        return {}
    found: dict[int, object] = {}
    conn = get_conn()
    if conn is None:
        return {}
    try:
        with conn.cursor() as cur:
            for start in range(0, len(ids), 100):
                chunk = ids[start : start + 100]
                slots = ", ".join(["%s"] * len(chunk))
                cur.execute(
                    f"SELECT id, raw_description FROM {JOBS_TABLE} WHERE id IN ({slots})",
                    chunk,
                )
                for row in cur.fetchall() or []:
                    found[int(row["id"])] = _parse_raw_description(row.get("raw_description"))
        return found
    except Exception:
        close_conn()
        log.exception("raw_description lookup failed")
        return found


def load_jobs_by_title(tokens: list[str], *, platform: str = "All", days: int | None = None) -> list[dict]:
    """Title search without reading description text.

    The jobs table stores description as LONGTEXT. Selecting it for every row
    is what made /api/jobs/search take about a minute. This query matches the
    title in SQL and leaves description empty; the API fills it in only for
    the page it returns.
    """
    load_jobs_by_title.last_error = None
    needles = []
    for token in tokens or []:
        cleaned = str(token or "").strip().lower()
        if re.fullmatch(r"[a-z0-9]{2,}", cleaned) and cleaned not in needles:
            needles.append(cleaned)
    if not needles or not mysql_configured():
        return []
    title_expr = (
        "REPLACE(REPLACE(REPLACE(REPLACE(LOWER(title), '-', ''), '.', ''), '/', ''), ' ', '')"
    )
    where = [
        "platform <> %s",
        "(source_id IS NULL OR source_id NOT LIKE %s)",
        "url NOT LIKE %s",
        "url NOT LIKE %s",
    ]
    params: list = ["Seed", "seed-%", "%://jobs.example.com/%", "%://example.com/%"]
    for needle in needles:
        where.append(f"{title_expr} LIKE %s")
        params.append(f"%{needle}%")
    selected = platform_filter_values(platform)
    if selected:
        where.append(f"platform IN ({', '.join(['%s'] * len(selected))})")
        params.extend(selected)
    if days is not None:
        where.append(
            "(posted_at IS NULL OR TIMESTAMPDIFF(DAY, posted_at, UTC_TIMESTAMP()) <= %s)"
        )
        params.append(max(int(days), 0) + 1)
    try:
        conn = get_conn()
        if conn is None:
            return []
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id AS api_id, "
                "COALESCE(NULLIF(source_id, ''), public_id, CAST(id AS CHAR)) AS id, "
                "title, company, skills, state, location, platform, "
                "days_ago, url, '' AS description, "
                "job_type, work_model, experience_level, "
                "years_experience, h1b_sponsorship, clearance_required, us_citizen_required, "
                "salary_min, salary_max, posted_at, e_verified, e_verify_name "
                f"FROM {JOBS_TABLE} "
                f"WHERE {' AND '.join(where)}",
                params,
            )
            rows = cur.fetchall() or []
        load_jobs_by_title.last_error = None
        return [_job_payload(row, include_raw=False) for row in rows]
    except Exception as exc:
        load_jobs_by_title.last_error = str(exc)[:300]
        log.exception("MySQL title search failed")
        close_conn()
        return []


def load_recommend_candidates(
    *,
    title_tokens: list[str] | None = None,
    skill_tokens: list[str] | None = None,
    platform: str = "All",
    days: int | None = None,
) -> list[dict]:
    """Load a recommend pool by title or skill, without reading descriptions.

    Ranking used to SELECT every saved job and a description preview. That scan
    ran past the IIS proxy limit and the dashboard recommend call returned 502.
    """
    load_recommend_candidates.last_error = None
    title_needles = _clean_needles(title_tokens)
    skill_needles = _clean_needles(skill_tokens)
    if (not title_needles and not skill_needles) or not mysql_configured():
        return []
    title_expr = (
        "REPLACE(REPLACE(REPLACE(REPLACE(LOWER(title), '-', ''), '.', ''), '/', ''), ' ', '')"
    )
    skill_expr = "LOWER(CAST(skills AS CHAR))"
    where = [
        "platform <> %s",
        "(source_id IS NULL OR source_id NOT LIKE %s)",
        "url NOT LIKE %s",
        "url NOT LIKE %s",
    ]
    params: list = ["Seed", "seed-%", "%://jobs.example.com/%", "%://example.com/%"]
    match_parts: list[str] = []
    for needle in title_needles:
        match_parts.append(f"{title_expr} LIKE %s")
        params.append(f"%{needle}%")
    for needle in skill_needles:
        match_parts.append(f"{title_expr} LIKE %s")
        params.append(f"%{needle}%")
        match_parts.append(f"{skill_expr} LIKE %s")
        params.append(f"%{needle}%")
    where.append("(" + " OR ".join(match_parts) + ")")
    selected = platform_filter_values(platform)
    if selected:
        where.append(f"platform IN ({', '.join(['%s'] * len(selected))})")
        params.extend(selected)
    if days is not None:
        where.append(
            "(posted_at IS NULL OR TIMESTAMPDIFF(DAY, posted_at, UTC_TIMESTAMP()) <= %s)"
        )
        params.append(max(int(days), 0) + 1)
    try:
        conn = get_conn()
        if conn is None:
            load_recommend_candidates.last_error = "MySQL connection failed"
            return []
        previous_timeout, sock = _set_read_timeout(conn, 40)
        try:
            with conn.cursor() as cur:
                try:
                    cur.execute("SET SESSION max_execution_time=30000")
                except Exception:
                    pass
                cur.execute(
                    "SELECT id AS api_id, "
                    "COALESCE(NULLIF(source_id, ''), public_id, CAST(id AS CHAR)) AS id, "
                    "title, company, skills, state, location, platform, "
                    "days_ago, url, '' AS description, "
                    "job_type, work_model, experience_level, "
                    "years_experience, h1b_sponsorship, clearance_required, us_citizen_required, "
                    "salary_min, salary_max, posted_at, e_verified, e_verify_name "
                    f"FROM {JOBS_TABLE} "
                    f"WHERE {' AND '.join(where)}",
                    params,
                )
                rows = cur.fetchall() or []
                try:
                    cur.execute("SET SESSION max_execution_time=20000")
                except Exception:
                    pass
        finally:
            _set_read_timeout(conn, previous_timeout)
            if sock is not None and previous_timeout is not None:
                try:
                    sock.settimeout(previous_timeout)
                except Exception:
                    pass
        load_recommend_candidates.last_error = None
        return [_job_payload(row, include_raw=False) for row in rows]
    except Exception as exc:
        load_recommend_candidates.last_error = str(exc)[:300]
        log.exception("MySQL recommend lookup failed")
        close_conn()
        return []


def _clean_needles(tokens: list[str] | None) -> list[str]:
    needles: list[str] = []
    for token in tokens or []:
        cleaned = re.sub(r"[^a-z0-9]", "", str(token or "").strip().lower())
        if re.fullmatch(r"[a-z0-9]{2,}", cleaned) and cleaned not in needles:
            needles.append(cleaned)
    return needles


def _set_read_timeout(conn, seconds: int | None) -> tuple[object, object]:
    """Raise the socket read wait for one long listing query, then restore it."""
    previous = getattr(conn, "_read_timeout", None)
    sock = getattr(conn, "_sock", None)
    if seconds is None:
        return previous, sock
    try:
        conn._read_timeout = seconds
    except Exception:
        pass
    if sock is not None:
        try:
            sock.settimeout(seconds)
        except Exception:
            pass
    return previous, sock


def posted_window_seconds(days: int) -> int:
    """Seconds of posted_at history that still fall inside the days menu.

    daysAgo is whole days from posted_at. A posted_at of exactly ``days + 1``
    days ago is already outside the menu, so the window stops one second sooner.
    """
    try:
        count = max(int(days), 0)
    except (TypeError, ValueError):
        count = 0
    return (count + 1) * 86400 - 1


_DAYS_SORT_SQL = (
    "CASE WHEN posted_at IS NULL THEN COALESCE(days_ago, 0) "
    "ELSE GREATEST(0, TIMESTAMPDIFF(SECOND, posted_at, UTC_TIMESTAMP()) DIV 86400) END"
)
_PAGE_COLUMNS = (
    "id AS api_id, "
    "COALESCE(NULLIF(source_id, ''), public_id, "
    "CONVERT(CAST(id AS CHAR) USING utf8mb4) COLLATE utf8mb4_unicode_ci) AS id, "
    "title, company, skills, state, location, platform, "
    "days_ago, url, "
    "CONVERT('' USING utf8mb4) COLLATE utf8mb4_unicode_ci AS description, "
    "job_type, work_model, experience_level, "
    "years_experience, h1b_sponsorship, clearance_required, us_citizen_required, "
    "salary_min, salary_max, posted_at, e_verified, e_verify_name, "
    "last_seen_at, "
    f"{_DAYS_SORT_SQL} AS days_sort"
)
_POSTED_INDEX = "idx_jobs_posted_at"
_POSTED_INDEX_LOCK = threading.Lock()
_POSTED_INDEX_STARTED = False
_WINDOW_SQL = True


def _jobs_page_where(
    *,
    keywords: list[str],
    state: str,
    platforms: list[str] | None,
    city: str,
    e_verified: str,
    work_models: list[str],
    job_types: list[str],
    experience_levels: list[str],
    h1b: list[str],
    clearance: list[str],
    citizen: list[str],
    years: int | None,
) -> tuple[str, list]:
    """Filters that do not depend on posted_at. The date window is added by the caller."""
    from jobscraper.locations import city_filter_sql, state_filter_sql, usa_keep_sql

    clauses = [_VISIBLE_JOB_SQL]
    params: list = list(_VISIBLE_JOB_PARAMS)
    usa_sql, usa_params = usa_keep_sql()
    clauses.append(f"({usa_sql})")
    params.extend(usa_params)
    state_sql, state_params = state_filter_sql(state)
    if state_sql:
        clauses.append(state_sql)
        params.extend(state_params)
    city_sql, city_params = city_filter_sql(city)
    if city_sql:
        clauses.append(city_sql)
        params.extend(city_params)
    if platforms:
        clauses.append(f"platform IN ({', '.join(['%s'] * len(platforms))})")
        params.extend(platforms)
    for token in keywords or []:
        cleaned = str(token or "").strip().lower()
        if not cleaned:
            continue
        clauses.append(
            "LOCATE(%s, LOWER(CONCAT_WS(' ', title, company, location, CAST(skills AS CHAR)))) > 0"
        )
        params.append(cleaned)
    if e_verified in {"true", "false", "unknown"}:
        clauses.append(
            "CASE "
            "WHEN LOWER(IFNULL(e_verified, '')) IN ('true', 'yes', '1') THEN 'true' "
            "WHEN LOWER(IFNULL(e_verified, '')) IN ('false', 'no', '0') THEN 'false' "
            "ELSE 'unknown' END = %s"
        )
        params.append(e_verified)
    _equals = (
        ("work_model", work_models, "unknown"),
        ("job_type", job_types, "fulltime"),
        ("experience_level", experience_levels, "unknown"),
        ("h1b_sponsorship", h1b, "unknown"),
        ("clearance_required", clearance, "unknown"),
        ("us_citizen_required", citizen, "no"),
    )
    for column, values, default in _equals:
        if not values:
            continue
        slots = ", ".join(["%s"] * len(values))
        clauses.append(f"COALESCE(NULLIF({column}, ''), %s) IN ({slots})")
        params.append(default)
        params.extend(values)
    if years is not None:
        clauses.append("(years_experience IS NULL OR years_experience <= %s)")
        params.append(int(years))
    return " AND ".join(clauses), params


def _ranked_from(where_sql: str) -> str:
    partition = (
        "IF("
        "CHAR_LENGTH(TRIM(IFNULL(title, ''))) = 0 "
        "OR CHAR_LENGTH(TRIM(IFNULL(company, ''))) = 0, "
        "CONCAT('#', api_id), "
        "CONCAT(LOWER(TRIM(title)), CHAR(1), LOWER(TRIM(IFNULL(company, ''))), "
        "CHAR(1), LOWER(TRIM(IFNULL(location, ''))))"
        ")"
    )
    window = (
        "(posted_at >= DATE_SUB(UTC_TIMESTAMP(), INTERVAL %s SECOND) "
        "OR (posted_at IS NULL AND COALESCE(days_ago, 0) <= %s))"
    )
    source = (
        f"SELECT {_PAGE_COLUMNS} FROM {JOBS_TABLE} "
        f"WHERE {window} AND {where_sql}"
    )
    if not _WINDOW_SQL:
        return f"SELECT * FROM ({source}) src WHERE days_sort <= %s"
    return (
        "SELECT * FROM ("
        f"SELECT src.*, ROW_NUMBER() OVER (PARTITION BY {partition} "
        "ORDER BY src.last_seen_at DESC, src.api_id DESC) AS rn "
        f"FROM ({source}) src"
        ") numbered WHERE rn = 1 AND days_sort <= %s"
    )


def jobs_page_statement(
    *,
    keywords: list[str] | None = None,
    state: str = "All",
    platforms: list[str] | None = None,
    days: int = 30,
    city: str = "",
    e_verified: str = "",
    work_models: list[str] | None = None,
    job_types: list[str] | None = None,
    experience_levels: list[str] | None = None,
    h1b: list[str] | None = None,
    clearance: list[str] | None = None,
    citizen: list[str] | None = None,
    years: int | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[str, list]:
    """One paged SELECT. total_count is the filtered total, before LIMIT."""
    where_sql, where_params = _jobs_page_where(
        keywords=list(keywords or []),
        state=state,
        platforms=platforms,
        city=city,
        e_verified=e_verified,
        work_models=list(work_models or []),
        job_types=list(job_types or []),
        experience_levels=list(experience_levels or []),
        h1b=list(h1b or []),
        clearance=list(clearance or []),
        citizen=list(citizen or []),
        years=years,
    )
    try:
        day_count = max(int(days), 0)
    except (TypeError, ValueError):
        day_count = 0
    body_params: list = [
        posted_window_seconds(day_count),
        day_count,
        *where_params,
        day_count,
    ]
    body = _ranked_from(where_sql)
    limit_sql = ""
    params = list(body_params)
    if limit is None and offset > 0:
        limit_sql = " LIMIT 18446744073709551615 OFFSET %s"
        params.append(int(offset))
    elif limit is not None:
        limit_sql = " LIMIT %s OFFSET %s"
        params.extend([int(limit), max(int(offset), 0)])
    if _WINDOW_SQL:
        sql = (
            "SELECT filtered.*, COUNT(*) OVER () AS total_count "
            f"FROM ({body}) filtered "
            "ORDER BY days_sort ASC, title ASC"
            f"{limit_sql}"
        )
    else:
        sql = (
            f"SELECT * FROM ({body}) filtered "
            "ORDER BY days_sort ASC, title ASC"
            f"{limit_sql}"
        )
    return sql, params


def _jobs_count_statement(**kwargs) -> tuple[str, list]:
    """Count only. Used when the page query does not carry total_count."""
    kwargs = dict(kwargs)
    kwargs["limit"] = None
    kwargs["offset"] = 0
    where_sql, where_params = _jobs_page_where(
        keywords=list(kwargs.get("keywords") or []),
        state=kwargs.get("state") or "All",
        platforms=kwargs.get("platforms"),
        city=kwargs.get("city") or "",
        e_verified=kwargs.get("e_verified") or "",
        work_models=list(kwargs.get("work_models") or []),
        job_types=list(kwargs.get("job_types") or []),
        experience_levels=list(kwargs.get("experience_levels") or []),
        h1b=list(kwargs.get("h1b") or []),
        clearance=list(kwargs.get("clearance") or []),
        citizen=list(kwargs.get("citizen") or []),
        years=kwargs.get("years"),
    )
    try:
        day_count = max(int(kwargs.get("days") or 0), 0)
    except (TypeError, ValueError):
        day_count = 0
    params: list = [
        posted_window_seconds(day_count),
        day_count,
        *where_params,
        day_count,
    ]
    sql = f"SELECT COUNT(*) AS total_count FROM ({_ranked_from(where_sql)}) filtered"
    return sql, params


def query_jobs_page(
    *,
    keywords: list[str] | None = None,
    state: str = "All",
    platforms: list[str] | None = None,
    days: int = 30,
    city: str = "",
    e_verified: str = "",
    work_models: list[str] | None = None,
    job_types: list[str] | None = None,
    experience_levels: list[str] | None = None,
    h1b: list[str] | None = None,
    clearance: list[str] | None = None,
    citizen: list[str] | None = None,
    years: int | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[dict], int]:
    """Return one page and the filtered total without reading the whole jobs table."""
    global _WINDOW_SQL
    query_jobs_page.last_error = None
    if not mysql_configured():
        return [], 0
    call = dict(
        keywords=keywords,
        state=state,
        platforms=platforms,
        days=days,
        city=city,
        e_verified=e_verified,
        work_models=work_models,
        job_types=job_types,
        experience_levels=experience_levels,
        h1b=h1b,
        clearance=clearance,
        citizen=citizen,
        years=years,
        limit=limit,
        offset=offset,
    )
    conn = None
    previous_timeout = None
    sock = None
    try:
        conn = get_conn()
        if conn is None:
            query_jobs_page.last_error = "MySQL connection failed"
            return [], 0
        previous_timeout, sock = _set_read_timeout(conn, 90)
        with conn.cursor() as cur:
            try:
                cur.execute("SET SESSION max_execution_time=80000")
            except Exception:
                pass
            try:
                rows, total = _fetch_jobs_page(cur, call)
            except Exception as exc:
                if _WINDOW_SQL and _window_unsupported(exc):
                    _WINDOW_SQL = False
                    log.warning("MySQL has no window functions; listing pages skip duplicate folding")
                    rows, total = _fetch_jobs_page(cur, call)
                else:
                    raise
            try:
                cur.execute("SET SESSION max_execution_time=20000")
            except Exception:
                pass
        query_jobs_page.last_error = None
        return rows, total
    except Exception as exc:
        query_jobs_page.last_error = str(exc)[:300]
        log.exception("MySQL jobs page failed")
        close_conn()
        return [], 0
    finally:
        if conn is not None and previous_timeout is not None:
            _set_read_timeout(conn, previous_timeout)
            if sock is not None:
                try:
                    sock.settimeout(previous_timeout)
                except Exception:
                    pass


def _window_unsupported(exc: Exception) -> bool:
    text = str(exc).lower()
    return "row_number" in text or "window" in text or "syntax" in text


def _fetch_jobs_page(cur, call: dict) -> tuple[list[dict], int]:
    sql, params = jobs_page_statement(**call)
    cur.execute(sql, params)
    fetched = list(cur.fetchall() or [])
    page = [_job_payload(row, include_raw=False) for row in fetched]
    if fetched and fetched[0].get("total_count") is not None:
        return page, int(fetched[0].get("total_count") or 0)
    if not fetched and _WINDOW_SQL and int(call.get("offset") or 0) <= 0:
        return [], 0
    count_sql, count_params = _jobs_count_statement(**call)
    cur.execute(count_sql, count_params)
    row = cur.fetchone() or {}
    return page, int(row.get("total_count") or 0)


def _posted_index_present(cur) -> bool:
    cur.execute(f"SHOW INDEX FROM {JOBS_TABLE}")
    for row in cur.fetchall() or []:
        lowered = {str(key).lower(): value for key, value in (row or {}).items()}
        if str(lowered.get("key_name") or "") == _POSTED_INDEX:
            return True
    return False


def ensure_jobs_posted_index() -> None:
    """Add the posted_at index once. /api/jobs filters on that column."""
    if not mysql_configured():
        return
    conn = get_conn()
    if conn is None:
        return
    try:
        with conn.cursor() as cur:
            if _posted_index_present(cur):
                return
            log.info("Adding %s so job pages do not scan the whole table", _POSTED_INDEX)
            try:
                cur.execute(
                    f"ALTER TABLE {JOBS_TABLE} "
                    f"ADD INDEX {_POSTED_INDEX} (posted_at), ALGORITHM=INPLACE, LOCK=NONE"
                )
            except Exception:
                log.exception("Online posted_at index failed; retrying a plain index")
                if not _posted_index_present(cur):
                    cur.execute(
                        f"ALTER TABLE {JOBS_TABLE} ADD INDEX {_POSTED_INDEX} (posted_at)"
                    )
            log.info("Added %s", _POSTED_INDEX)
    except Exception:
        close_conn()
        log.exception("Could not add %s", _POSTED_INDEX)


def start_jobs_posted_index() -> None:
    global _POSTED_INDEX_STARTED
    if not mysql_configured():
        return
    with _POSTED_INDEX_LOCK:
        if _POSTED_INDEX_STARTED:
            return
        _POSTED_INDEX_STARTED = True
    threading.Thread(
        target=ensure_jobs_posted_index,
        name="jobs-posted-index",
        daemon=True,
    ).start()


def load_jobs(description_chars: int = 800) -> list[dict]:
    load_jobs.last_error = None
    if not mysql_configured():
        return []
    try:
        preview = int(description_chars)
    except (TypeError, ValueError):
        preview = 800
    if preview <= 0:
        preview = 0
        description_sql = "'' AS description"
    else:
        preview = max(200, min(preview, 8000))
        description_sql = f"LEFT(description, {preview}) AS description"
    conn = None
    previous_timeout = None
    sock = None
    try:
        conn = get_conn()
        if conn is None:
            load_jobs.last_error = "MySQL connection failed"
            return []
        # The default session kills a statement at 20s, and the client read
        # wait is also 20s. A full listing read of the saved jobs table now
        # takes longer than that, and the API then returned an empty page.
        previous_timeout, sock = _set_read_timeout(conn, 120)
        with conn.cursor() as cur:
            try:
                cur.execute("SET SESSION max_execution_time=0")
            except Exception:
                pass
            # raw_description stays off this query. It is a LONGTEXT, and loading it
            # for every row stalls MySQL. Description here is only a short preview;
            # the jobs API replaces it with the full column for the rows it returns.
            # Title-and-description recommend asks for a longer preview so the
            # posting body can be ranked, not only the opening lines.
            # description_chars=0 skips the preview. /api/jobs filters on the
            # saved columns and loads description only for the page it returns.
            cur.execute(
                f"SELECT id AS api_id, "
                f"COALESCE(NULLIF(source_id, ''), public_id, CAST(id AS CHAR)) AS id, "
                f"title, company, skills, state, location, platform, "
                f"days_ago, url, {description_sql}, "
                f"job_type, work_model, experience_level, "
                f"years_experience, h1b_sponsorship, clearance_required, us_citizen_required, "
                f"salary_min, salary_max, posted_at, e_verified, e_verify_name "
                f"FROM {JOBS_TABLE} "
                f"WHERE platform <> %s "
                f"AND (source_id IS NULL OR source_id NOT LIKE %s) "
                f"AND url NOT LIKE %s AND url NOT LIKE %s "
                f"ORDER BY last_seen_at DESC",
                ("Seed", "seed-%", "%://jobs.example.com/%", "%://example.com/%"),
            )
            rows = cur.fetchall() or []
            try:
                cur.execute("SET SESSION max_execution_time=20000")
            except Exception:
                pass
        load_jobs.last_error = None
        return [_job_from_row(row) for row in rows]
    except Exception as exc:
        load_jobs.last_error = str(exc)[:300]
        log.exception("MySQL load_jobs failed")
        close_conn()
        return []
    finally:
        if conn is not None and previous_timeout is not None:
            _set_read_timeout(conn, previous_timeout)
            if sock is not None:
                try:
                    sock.settimeout(previous_timeout)
                except Exception:
                    pass


_LISTING_VALUE_COLUMNS = (
    "state",
    "platform",
    "work_model",
    "job_type",
    "experience_level",
    "h1b_sponsorship",
    "e_verified",
    "clearance_required",
    "us_citizen_required",
)
_VISIBLE_JOB_SQL = (
    "platform <> %s "
    "AND (source_id IS NULL OR source_id NOT LIKE %s) "
    "AND url NOT LIKE %s AND url NOT LIKE %s"
)
_VISIBLE_JOB_PARAMS = ("Seed", "seed-%", "%://jobs.example.com/%", "%://example.com/%")
_FILTER_CACHE: dict = {"at": 0.0, "values": None}
_FILTER_TTL_SECONDS = 60.0


def _empty_listing_filters() -> dict:
    values = {name: [] for name in _LISTING_VALUE_COLUMNS}
    values["years_min"] = None
    values["years_max"] = None
    return values


def listing_filter_values() -> dict:
    """Distinct values stored on visible jobs.

    Blank and the sentinel ``unknown`` are left out. Years are the lowest and
    highest ``years_experience`` on those jobs. A successful lookup is cached
    for a minute. A database error is not cached.
    """
    now = time.monotonic()
    cached = _FILTER_CACHE.get("values")
    if cached is not None and now - float(_FILTER_CACHE.get("at") or 0) < _FILTER_TTL_SECONDS:
        return cached
    values = _query_listing_filter_values()
    if values is None:
        return _empty_listing_filters()
    _FILTER_CACHE["at"] = now
    _FILTER_CACHE["values"] = values
    return values


def _collect_listing_filters(rows: list[dict]) -> dict:
    """Fold job rows into distinct filter values. One row can fill every menu."""
    found = _empty_listing_filters()
    seen = {name: set() for name in _LISTING_VALUE_COLUMNS}
    years: list[int] = []
    for row in rows or []:
        for column in _LISTING_VALUE_COLUMNS:
            text = str(row.get(column) or "").strip()
            key = text.lower()
            if not key or key == "unknown" or key in seen[column]:
                continue
            seen[column].add(key)
            found[column].append(text)
        raw_years = row.get("years_experience")
        if raw_years is None or str(raw_years).strip() == "":
            continue
        try:
            years.append(int(raw_years))
        except (TypeError, ValueError):
            continue
    if years:
        found["years_min"] = min(years)
        found["years_max"] = max(years)
    return found


def _query_listing_filter_values() -> dict | None:
    """Distinct values, one small query per column.

    Reading every job row in one SELECT, or UNIONing eleven GROUP BYs, either
    hit the 20s MySQL limit or came back without state, platform, work model,
    job type, and experience. Each column is its own DISTINCT. The session
    time limit is lifted for these reads. Description text is not selected.
    """
    if not mysql_configured():
        return _empty_listing_filters()
    found = _empty_listing_filters()
    conn = None
    previous_timeout = None
    sock = None
    try:
        conn = get_conn()
        if conn is None:
            return _empty_listing_filters()
        previous_timeout, sock = _set_read_timeout(conn, 60)
        with conn.cursor() as cur:
            try:
                cur.execute("SET SESSION max_execution_time=0")
            except Exception:
                pass
            columns = ", ".join(f"`{column}`" for column in _LISTING_VALUE_COLUMNS)
            cur.execute(
                f"SELECT {columns}, years_experience FROM {JOBS_TABLE} "
                f"WHERE {_VISIBLE_JOB_SQL}",
                _VISIBLE_JOB_PARAMS,
            )
            found = _collect_listing_filters(list(cur.fetchall() or []))
            try:
                cur.execute("SET SESSION max_execution_time=20000")
            except Exception:
                pass
    except Exception:
        close_conn()
        log.exception("listing filter lookup failed")
        return None
    finally:
        if conn is not None and previous_timeout is not None:
            _set_read_timeout(conn, previous_timeout)
            if sock is not None:
                try:
                    sock.settimeout(previous_timeout)
                except Exception:
                    pass
    return found


def job_count() -> int:
    if not mysql_configured():
        return 0
    try:
        conn = get_conn()
        if conn is None:
            return 0
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n FROM {JOBS_TABLE}")
            row = cur.fetchone() or {}
        return int(row.get("n") or 0)
    except Exception:
        close_conn()
        return 0


def _profile_from_cell(value) -> dict | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def save_candidate(candidate_id: str, profile: dict) -> None:
    conn = get_conn()
    if conn is None:
        raise RuntimeError("MySQL is not configured")
    payload = json.dumps(profile, ensure_ascii=False)
    with conn.cursor() as cur:
        cur.execute(CREATE_CANDIDATES_SQL)
        cur.execute(
            f"INSERT INTO {CANDIDATES_TABLE} (candidate_id, profile, created_at, updated_at) "
            "VALUES (%s, %s, UTC_TIMESTAMP(6), UTC_TIMESTAMP(6)) AS new "
            "ON DUPLICATE KEY UPDATE profile = new.profile, updated_at = UTC_TIMESTAMP(6)",
            (candidate_id, payload),
        )


_IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _quote_ident(name: str) -> str:
    if not _IDENT_RE.fullmatch(name or ""):
        raise ValueError(f"Unsafe SQL name: {name}")
    return f"`{name}`"


def load_app_user(candidate_id: str) -> dict | None:
    """Read an ezyjob.users row (numeric id or public_id) into a recommend profile."""
    if not mysql_configured():
        return None
    conn = get_conn()
    if conn is None:
        return None
    try:
        with conn.cursor() as cur:
            if str(candidate_id).isdigit():
                cur.execute(
                    "SELECT id, email, first_name, last_name FROM users WHERE id = %s LIMIT 1",
                    (int(candidate_id),),
                )
            else:
                cur.execute(
                    "SELECT id, email, first_name, last_name FROM users WHERE public_id = %s LIMIT 1",
                    (candidate_id,),
                )
            user = cur.fetchone()
            if not user:
                return None
            user_id = int(user["id"])
            profile_row = _profile_row(cur, user_id)
            skills = _user_skill_values(cur, user_id, profile_row.get("profile_id"))
            skills.extend(_linked_names(cur, user_id, profile_row.get("profile_id")))
            extra_text = _user_text(cur, user_id, profile_row.get("profile_id"))
            extra_text = "\n".join(
                part for part in (extra_text, _resume_text_from_stored_files(cur, user_id, profile_row.get("profile_id"))) if part
            )
            target_titles, executive_summary = _saved_role_text(cur, user_id, profile_row)
    except Exception:
        log.exception("load_app_user failed for %s", candidate_id)
        close_conn()
        raise
    summary = " ".join(
        part
        for part in (
            profile_row.get("headline") or "",
            profile_row.get("professional_summary") or "",
            extra_text,
        )
        if part
    )
    return {
        "first_name": user.get("first_name") or "",
        "last_name": user.get("last_name") or "",
        "email": user.get("email") or "",
        "phone": profile_row.get("phone") or "",
        "city": profile_row.get("city") or "",
        "linkedin_url": profile_row.get("linkedin_url") or "",
        "skills": skills,
        "resume_text": summary,
        "target_job_titles": target_titles,
        "executive_summary": executive_summary,
    }


_TITLE_NORMS = {
    "targetjobtitles",
    "targetjobtitle",
    "targettitles",
    "targettitle",
    "targetroles",
    "targetrole",
    "desiredjobtitles",
    "desiredjobtitle",
    "preferredjobtitles",
    "preferredjobtitle",
    "preferredroles",
    "preferredrole",
    "desiredroles",
    "desiredrole",
    "jobtitles",
    "jobtitle",
}
_SUMMARY_NORMS = {"executivesummary", "professionalsummary"}


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _profile_row(cur, user_id: int) -> dict:
    try:
        cur.execute("SELECT * FROM profiles WHERE user_id = %s LIMIT 1", (user_id,))
        row = dict(cur.fetchone() or {})
    except Exception:
        log.exception("profiles lookup failed for user %s", user_id)
        return {}
    if row and "profile_id" not in row:
        row["profile_id"] = row.get("id")
    return row


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, list):
        return ", ".join(part for part in (_as_text(item) for item in value) if part)
    if isinstance(value, dict):
        return ""
    text = str(value).strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return text
        if isinstance(parsed, list):
            return ", ".join(part for part in (_as_text(item) for item in parsed) if part)
    return text


def _pick_field(row: dict, norms: set[str]) -> str:
    for key, value in (row or {}).items():
        if _norm_key(key) in norms:
            text = _as_text(value)
            if text:
                return text
    for value in (row or {}).values():
        parsed = None
        if isinstance(value, dict):
            parsed = value
        elif isinstance(value, str) and value.strip().startswith("{"):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                parsed = None
        if isinstance(parsed, dict):
            text = _pick_field(parsed, norms)
            if text:
                return text
    return ""


def _saved_role_text(cur, user_id: int, profile_row: dict) -> tuple[str, str]:
    """Target job titles and executive summary saved on the ezyjob profile."""
    titles = _pick_field(profile_row, _TITLE_NORMS)
    summary = _pick_field(profile_row, _SUMMARY_NORMS)
    profile_id = profile_row.get("profile_id")
    try:
        cur.execute(
            """
            SELECT c.TABLE_NAME AS table_name,
                   c.COLUMN_NAME AS value_column,
                   u.COLUMN_NAME AS owner_column
            FROM information_schema.COLUMNS c
            JOIN information_schema.COLUMNS u
              ON u.TABLE_SCHEMA = c.TABLE_SCHEMA
             AND u.TABLE_NAME = c.TABLE_NAME
             AND u.COLUMN_NAME IN ('user_id', 'profile_id', 'candidate_id')
            WHERE c.TABLE_SCHEMA = DATABASE()
              AND c.DATA_TYPE IN ('varchar', 'char', 'text', 'mediumtext', 'longtext', 'json')
              AND (
                LOWER(c.COLUMN_NAME) LIKE %s
                OR LOWER(c.COLUMN_NAME) LIKE %s
                OR LOWER(c.COLUMN_NAME) LIKE %s
                OR LOWER(c.COLUMN_NAME) LIKE %s
                OR LOWER(c.COLUMN_NAME) LIKE %s
              )
            """,
            ("%target%", "%summary%", "%role%", "%preferen%", "%setting%"),
        )
        links = list(cur.fetchall() or [])
    except Exception:
        log.exception("target title lookup failed for user %s", user_id)
        links = []
    title_values: list[str] = []
    summary_values: list[str] = []
    for link in links:
        column = str(link.get("value_column") or "")
        kind = _norm_key(column)
        if kind in _TITLE_NORMS:
            bucket = title_values
        elif kind in _SUMMARY_NORMS:
            bucket = summary_values
        elif "preferen" in kind or "setting" in kind:
            bucket = None
        else:
            continue
        owner = str(link.get("owner_column") or "")
        key = {"user_id": user_id, "profile_id": profile_id, "candidate_id": user_id}.get(owner)
        if key is None:
            continue
        for row in _rows_for_owner(
            cur,
            str(link.get("table_name") or ""),
            column,
            owner,
            key,
        ):
            value = row.get("value")
            if bucket is None:
                parsed = value if isinstance(value, dict) else None
                if parsed is None and isinstance(value, str) and value.strip().startswith("{"):
                    try:
                        parsed = json.loads(value)
                    except json.JSONDecodeError:
                        parsed = None
                if isinstance(parsed, dict):
                    title_text = _pick_field(parsed, _TITLE_NORMS)
                    summary_text = _pick_field(parsed, _SUMMARY_NORMS)
                    if title_text and title_text not in title_values:
                        title_values.append(title_text)
                    if summary_text and summary_text not in summary_values:
                        summary_values.append(summary_text)
                continue
            text = _as_text(value)
            if text and text not in bucket:
                bucket.append(text)
    if not titles and title_values:
        titles = ", ".join(title_values)
    if not summary and summary_values:
        summary = summary_values[0]
    return titles[:300], summary[:20000]


def _user_skill_values(cur, user_id: int, profile_id) -> list[str]:
    cur.execute(
        """
        SELECT c.TABLE_NAME AS table_name,
               c.COLUMN_NAME AS skill_column,
               u.COLUMN_NAME AS owner_column
        FROM information_schema.COLUMNS c
        JOIN information_schema.COLUMNS u
          ON u.TABLE_SCHEMA = c.TABLE_SCHEMA
         AND u.TABLE_NAME = c.TABLE_NAME
         AND u.COLUMN_NAME IN ('user_id', 'profile_id')
        WHERE c.TABLE_SCHEMA = DATABASE()
          AND (c.COLUMN_NAME LIKE %s OR c.TABLE_NAME LIKE %s)
          AND c.DATA_TYPE IN ('varchar', 'char', 'text', 'mediumtext', 'longtext', 'json')
          AND c.COLUMN_NAME NOT IN ('user_id', 'profile_id', 'id')
        """,
        ("%skill%", "%skill%"),
    )
    found: list[str] = []
    for row in cur.fetchall() or []:
        owner = row.get("owner_column")
        key = user_id if owner == "user_id" else profile_id
        if key is None:
            continue
        table = str(row.get("table_name") or "")
        column = str(row.get("skill_column") or "")
        if not _IDENT_RE.fullmatch(table) or not _IDENT_RE.fullmatch(column) or owner not in {"user_id", "profile_id"}:
            continue
        try:
            cur.execute(
                f"SELECT {_quote_ident(column)} AS skill FROM {_quote_ident(table)} "
                f"WHERE {_quote_ident(owner)} = %s LIMIT 40",
                (key,),
            )
            skill_rows = cur.fetchall() or []
        except Exception:
            log.exception("skill lookup failed on %s.%s", table, column)
            continue
        for skill_row in skill_rows:
            value = skill_row.get("skill")
            if isinstance(value, (bytes, bytearray)):
                value = value.decode("utf-8", "ignore")
            if isinstance(value, str) and value.strip().startswith("["):
                parsed = _profile_from_cell(value)
                if isinstance(parsed, list):
                    found.extend(str(item) for item in parsed)
                    continue
            if value:
                found.append(str(value))
    return found


def _owner_links(cur, column_like: str | None = None, column_names: tuple[str, ...] = ()) -> list[dict]:
    filters = ["u.COLUMN_NAME IN ('user_id', 'profile_id', 'candidate_id')"]
    params: list[str] = []
    if column_like:
        filters.append("c.COLUMN_NAME LIKE %s")
        params.append(column_like)
    if column_names:
        marks = ", ".join(["%s"] * len(column_names))
        filters.append(f"c.COLUMN_NAME IN ({marks})")
        params.extend(column_names)
    cur.execute(
        f"""
        SELECT c.TABLE_NAME AS table_name,
               c.COLUMN_NAME AS value_column,
               u.COLUMN_NAME AS owner_column
        FROM information_schema.COLUMNS c
        JOIN information_schema.COLUMNS u
          ON u.TABLE_SCHEMA = c.TABLE_SCHEMA
         AND u.TABLE_NAME = c.TABLE_NAME
         AND u.COLUMN_NAME IN ('user_id', 'profile_id', 'candidate_id')
        WHERE c.TABLE_SCHEMA = DATABASE()
          AND {" AND ".join(filters)}
        """,
        params,
    )
    return list(cur.fetchall() or [])


def _rows_for_owner(cur, table: str, column: str, owner: str, key) -> list[dict]:
    if not _IDENT_RE.fullmatch(table) or not _IDENT_RE.fullmatch(column) or not _IDENT_RE.fullmatch(owner):
        return []
    try:
        cur.execute(
            f"SELECT {_quote_ident(column)} AS value FROM {_quote_ident(table)} "
            f"WHERE {_quote_ident(owner)} = %s LIMIT 30",
            (key,),
        )
        return list(cur.fetchall() or [])
    except Exception:
        log.exception("lookup failed on %s.%s", table, column)
        return []


def _linked_names(cur, user_id: int, profile_id) -> list[str]:
    """Resolve skill_id / target_role_id links to their display names."""
    catalogs = []
    try:
        cur.execute(
            """
            SELECT TABLE_NAME AS table_name, COLUMN_NAME AS name_column
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME LIKE %s
              AND COLUMN_NAME IN ('name', 'title', 'label', 'skill_name')
            """,
            ("%skill%",),
        )
        catalogs.extend(cur.fetchall() or [])
        cur.execute(
            """
            SELECT TABLE_NAME AS table_name, COLUMN_NAME AS name_column
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME LIKE %s
              AND COLUMN_NAME IN ('name', 'title', 'label')
            """,
            ("%target_role%",),
        )
        catalogs.extend(cur.fetchall() or [])
    except Exception:
        log.exception("catalog lookup failed")
        return []
    found: list[str] = []
    try:
        links = _owner_links(cur, column_like="%id")
    except Exception:
        log.exception("link lookup failed")
        return found
    for link in links:
        owner = link.get("owner_column")
        key = user_id if owner == "user_id" else profile_id
        if key is None or owner == "candidate_id":
            key = user_id if owner == "candidate_id" else key
        fk = str(link.get("value_column") or "")
        if not any(token in fk for token in ("skill", "role")):
            continue
        table = str(link.get("table_name") or "")
        for catalog in catalogs:
            cat_table = str(catalog.get("table_name") or "")
            cat_name = str(catalog.get("name_column") or "")
            if cat_table == table or not _IDENT_RE.fullmatch(cat_table) or not _IDENT_RE.fullmatch(cat_name):
                continue
            if not _IDENT_RE.fullmatch(table) or not _IDENT_RE.fullmatch(fk) or owner not in {"user_id", "profile_id", "candidate_id"}:
                continue
            if key is None:
                continue
            try:
                cur.execute(
                    f"SELECT cat.{_quote_ident(cat_name)} AS skill "
                    f"FROM {_quote_ident(table)} link "
                    f"JOIN {_quote_ident(cat_table)} cat ON cat.id = link.{_quote_ident(fk)} "
                    f"WHERE link.{_quote_ident(owner)} = %s LIMIT 40",
                    (key,),
                )
                for row in cur.fetchall() or []:
                    if row.get("skill"):
                        found.append(str(row["skill"]))
            except Exception:
                continue
    return found


_TEXT_COLUMNS = (
    "headline",
    "professional_summary",
    "summary",
    "description",
    "answer",
    "job_title",
    "title",
    "resume_text",
    "extracted_text",
    "content",
    "body",
    "degree",
    "field_of_study",
)


def _user_text(cur, user_id: int, profile_id) -> str:
    chunks: list[str] = []
    try:
        links = _owner_links(cur, column_names=_TEXT_COLUMNS)
    except Exception:
        log.exception("profile text lookup failed")
        return ""
    for link in links:
        owner = str(link.get("owner_column") or "")
        key = {"user_id": user_id, "profile_id": profile_id, "candidate_id": user_id}.get(owner)
        if key is None:
            continue
        for row in _rows_for_owner(
            cur,
            str(link.get("table_name") or ""),
            str(link.get("value_column") or ""),
            owner,
            key,
        ):
            value = row.get("value")
            if isinstance(value, str) and value.strip():
                chunks.append(value.strip()[:4000])
    return "\n".join(chunks)[:20000]


def _resume_text_from_stored_files(cur, user_id: int, profile_id) -> str:
    """Parse a resume file or blob saved on the user or profile row."""
    try:
        from jobscraper.resume_parser import parse_resume_bytes
    except Exception:
        return ""
    texts: list[str] = []
    try:
        links = _owner_links(
            cur,
            column_names=("file", "file_path", "path", "resume", "document", "upload", "attachment"),
        )
    except Exception:
        log.exception("resume path lookup failed")
        links = []
    for link in links:
        owner = str(link.get("owner_column") or "")
        key = {"user_id": user_id, "profile_id": profile_id, "candidate_id": user_id}.get(owner)
        if key is None:
            continue
        for row in _rows_for_owner(
            cur,
            str(link.get("table_name") or ""),
            str(link.get("value_column") or ""),
            owner,
            key,
        ):
            text = _text_from_resume_value(row.get("value"), parse_resume_bytes)
            if text:
                texts.append(text)
    if texts:
        return "\n".join(texts)[:20000]
    try:
        cur.execute(
            """
            SELECT c.TABLE_NAME AS table_name,
                   c.COLUMN_NAME AS value_column,
                   u.COLUMN_NAME AS owner_column
            FROM information_schema.COLUMNS c
            JOIN information_schema.COLUMNS u
              ON u.TABLE_SCHEMA = c.TABLE_SCHEMA
             AND u.TABLE_NAME = c.TABLE_NAME
             AND u.COLUMN_NAME IN ('user_id', 'profile_id')
            WHERE c.TABLE_SCHEMA = DATABASE()
              AND c.DATA_TYPE IN ('blob', 'mediumblob', 'longblob')
              AND (c.COLUMN_NAME LIKE %s OR c.COLUMN_NAME LIKE %s OR c.COLUMN_NAME LIKE %s)
            """,
            ("%resume%", "%file%", "%document%"),
        )
        blobs = list(cur.fetchall() or [])
    except Exception:
        log.exception("resume blob lookup failed")
        return ""
    for link in blobs:
        owner = str(link.get("owner_column") or "")
        key = user_id if owner == "user_id" else profile_id
        if key is None:
            continue
        table = str(link.get("table_name") or "")
        column = str(link.get("value_column") or "")
        if not _IDENT_RE.fullmatch(table) or not _IDENT_RE.fullmatch(column) or not _IDENT_RE.fullmatch(owner):
            continue
        try:
            cur.execute(
                f"SELECT {_quote_ident(column)} AS value FROM {_quote_ident(table)} "
                f"WHERE {_quote_ident(owner)} = %s LIMIT 1",
                (key,),
            )
            row = cur.fetchone() or {}
        except Exception:
            continue
        text = _text_from_resume_value(row.get("value"), parse_resume_bytes)
        if text:
            texts.append(text)
    return "\n".join(texts)[:20000]


def _text_from_resume_value(value, parse_resume_bytes) -> str:
    if isinstance(value, str):
        path = Path(value.strip())
        if path.suffix.lower() in {".pdf", ".docx", ".txt"} and path.is_file():
            try:
                parsed = parse_resume_bytes(path.read_bytes(), filename=path.name)
            except Exception:
                return ""
            return str(parsed.get("raw_text") or "")[:20000]
        return ""
    if isinstance(value, (bytes, bytearray)) and len(value) > 100:
        try:
            parsed = parse_resume_bytes(bytes(value), filename="resume.pdf")
        except Exception:
            return ""
        return str(parsed.get("raw_text") or "")[:20000]
    return ""


def load_candidate(candidate_id: str) -> dict | None:
    if not mysql_configured():
        return None
    conn = get_conn()
    if conn is None:
        return None
    with conn.cursor() as cur:
        cur.execute(CREATE_CANDIDATES_SQL)
        cur.execute(
            f"SELECT profile FROM {CANDIDATES_TABLE} WHERE candidate_id = %s",
            (candidate_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return _profile_from_cell(row.get("profile"))


def start_scrape_run(keywords: str, state: str, platform: str) -> int | None:
    if not mysql_configured():
        return None
    try:
        conn = get_conn()
        if conn is None:
            return None
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO {RUNS_TABLE} (started_at, keywords, state, platform, status) "
                "VALUES (UTC_TIMESTAMP(), %s, %s, %s, 'running')",
                (keywords[:512] if keywords else None, state or None, platform or None),
            )
            return int(cur.lastrowid)
    except Exception:
        log.exception("Could not record scrape start")
        close_conn()
        return None


def finish_scrape_run(run_id: int | None, *, job_count_value: int, error: str | None = None) -> None:
    if not run_id or not mysql_configured():
        return
    status = "error" if error else "ok"
    try:
        conn = get_conn()
        if conn is None:
            return
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE {RUNS_TABLE} SET finished_at = UTC_TIMESTAMP(), job_count = %s, "
                "status = %s, error = %s WHERE id = %s",
                (job_count_value, status, (error or "")[:4000] or None, run_id),
            )
    except Exception:
        log.exception("Could not record scrape finish")
        close_conn()


def last_scrape_meta() -> dict:
    empty = {"scraped_at": None, "age_seconds": None, "job_count": 0, "status": None}
    if not mysql_configured():
        return empty
    try:
        conn = get_conn()
        if conn is None:
            return empty
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT finished_at, job_count, status FROM {RUNS_TABLE} "
                "WHERE status = 'ok' AND finished_at IS NOT NULL "
                "ORDER BY finished_at DESC LIMIT 1"
            )
            row = cur.fetchone()
        if not row or not row.get("finished_at"):
            return {**empty, "job_count": job_count()}
        finished = row["finished_at"]
        if isinstance(finished, datetime):
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=timezone.utc)
            scraped_at = finished.astimezone(timezone.utc).isoformat()
            age = int((datetime.now(timezone.utc) - finished.astimezone(timezone.utc)).total_seconds())
        else:
            scraped_at = str(finished)
            age = None
        return {
            "scraped_at": scraped_at,
            "age_seconds": age,
            "job_count": int(row.get("job_count") or 0),
            "status": row.get("status"),
        }
    except Exception:
        close_conn()
        return empty


def replace_everify_employers(rows: list[dict]) -> int:
    global _EVERIFY_INDEX
    from jobscraper.everify import build_index, normalize_name

    if not mysql_configured():
        return 0
    conn = get_conn()
    if conn is None:
        return 0
    payload = []
    seen = set()
    for row in rows:
        for name in (row.get("employer"), row.get("dba")):
            key = normalize_name(name or "")[:255]
            if len(key) < 4 or key in seen:
                continue
            seen.add(key)
            payload.append(
                (
                    key,
                    (row.get("employer") or name or "")[:512],
                    (row.get("dba") or None),
                    (row.get("account_status") or None),
                    (row.get("everify_plus") or None),
                    (row.get("date_enrolled") or None),
                    (row.get("hiring_sites") or None),
                )
            )
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM {EVERIFY_TABLE}")
        if payload:
            cur.executemany(
                f"INSERT INTO {EVERIFY_TABLE} "
                "(name_key, employer, dba, account_status, everify_plus, date_enrolled, hiring_sites) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                payload,
            )
    _EVERIFY_INDEX = build_index(rows)
    return len(payload)


def everify_index() -> dict:
    global _EVERIFY_INDEX
    from jobscraper.everify import build_index, load_rows_from_csv

    if _EVERIFY_INDEX is not None:
        return _EVERIFY_INDEX
    rows = []
    if mysql_configured():
        conn = get_conn()
        if conn is not None:
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        f"SELECT employer, dba, account_status, everify_plus, date_enrolled, hiring_sites "
                        f"FROM {EVERIFY_TABLE}"
                    )
                    rows = list(cur.fetchall() or [])
            except Exception:
                close_conn()
                rows = []
    if not rows:
        imported = load_rows_from_csv()
        if imported and mysql_configured():
            replace_everify_employers(imported)
            return _EVERIFY_INDEX or {}
        rows = imported
    _EVERIFY_INDEX = build_index(rows)
    return _EVERIFY_INDEX


def everify_search_rows(company: str) -> list[dict]:
    """Employer rows whose name or DBA contains the company keyword."""
    from jobscraper.everify import load_rows_from_csv, normalize_name

    needle = re.sub(r"[%_\\]", "", (company or "").strip())
    key = normalize_name(needle)
    if len(needle) < 2 and len(key) < 2:
        return []
    if mysql_configured():
        conn = get_conn()
        if conn is not None:
            try:
                like = f"%{needle}%"
                key_like = f"%{key}%" if len(key) >= 2 else like
                with conn.cursor() as cur:
                    cur.execute(
                        f"SELECT employer, dba, account_status, everify_plus, date_enrolled, hiring_sites "
                        f"FROM {EVERIFY_TABLE} "
                        f"WHERE employer LIKE %s OR dba LIKE %s OR name_key LIKE %s",
                        (like, like, key_like),
                    )
                    return list(cur.fetchall() or [])
            except Exception:
                close_conn()
    return load_rows_from_csv()


def everify_count() -> int:
    if not mysql_configured():
        return 0
    try:
        conn = get_conn()
        if conn is None:
            return 0
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n FROM {EVERIFY_TABLE}")
            row = cur.fetchone() or {}
        return int(row.get("n") or 0)
    except Exception:
        close_conn()
        return 0


def enrich_jobs_everify(*, only_unknown: bool = False) -> dict:
    """Set job e_verified from the E-Verify employer table in this database.

    A job stays unknown until that table has rows. Then a name match is true
    and a miss is false. only_unknown skips rows that were already checked.
    """
    from jobscraper.everify import match_company

    empty = {"updated": 0, "true": 0, "false": 0, "unknown": 0, "employers": 0}
    if not mysql_configured():
        return {**empty, "employers": everify_count()}
    conn = get_conn()
    if conn is None:
        return empty
    index = everify_index()
    employers = everify_count()
    if employers <= 0:
        return empty
    where = ""
    if only_unknown:
        where = " WHERE e_verified IS NULL OR TRIM(e_verified) = '' OR LOWER(e_verified) = 'unknown'"
    with conn.cursor() as cur:
        cur.execute(f"SELECT id, company FROM {JOBS_TABLE}{where}")
        jobs = list(cur.fetchall() or [])
        matched = 0
        missed = 0
        for job in jobs:
            hit = match_company(job.get("company") or "", index)
            if hit:
                matched += 1
                status = "true"
                name = hit.get("employer") or hit.get("dba")
            else:
                missed += 1
                status = "false"
                name = ""
            cur.execute(
                f"UPDATE {JOBS_TABLE} SET e_verified = %s, e_verify_name = %s WHERE id = %s",
                (status, (name or "")[:255], job.get("id")),
            )
    return {
        "updated": len(jobs),
        "true": matched,
        "false": missed,
        "unknown": 0,
        "employers": employers,
    }


def _resolved_h1b(company: object, inferred: object) -> str:
    """Posting text wins when it refuses sponsorship. A known sponsor fills unknown."""
    current = str(inferred or "unknown").strip().lower() or "unknown"
    if current == "no":
        return "no"
    if current == "yes":
        return "yes"
    if _company_h1b_note(company):
        return "yes"
    return "unknown"


def _company_h1b_note(company: object) -> str:
    from jobscraper.h1b_sponsors import match_sponsor

    hit = match_sponsor(str(company or ""), h1b_index())
    if not hit:
        return ""
    first = int(hit.get("first_fiscal_year") or 0)
    last = int(hit.get("last_fiscal_year") or 0)
    approvals = int(hit.get("approvals") or 0)
    if first and last:
        span = str(first) if first == last else f"{first}-{last}"
        return f"USCIS H-1B approvals FY{span}: {approvals}"[:255]
    return f"USCIS H-1B approvals: {approvals}"[:255]


def _mark_company_h1b(cur, company_id: int, name: str) -> None:
    note = _company_h1b_note(name)
    if not note:
        return
    try:
        cur.execute(
            "UPDATE companies SET h1b_sponsor = 1, "
            "sponsorship_notes = IF(sponsorship_notes IS NULL OR sponsorship_notes = '', %s, sponsorship_notes) "
            "WHERE id = %s AND (h1b_sponsor IS NULL OR h1b_sponsor = 0)",
            (note, company_id),
        )
    except Exception:
        log.debug("companies.h1b_sponsor was not updated for %s", name)


def _long_conn():
    cfg = mysql_config()
    if not cfg:
        return None
    tuned = dict(cfg)
    tuned["read_timeout"] = 300
    tuned["write_timeout"] = 300
    conn = _connect(tuned)
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION max_execution_time=0")
            cur.execute("SET SESSION wait_timeout=600")
    except Exception:
        pass
    return conn


def h1b_search_rows(company: str) -> list[dict]:
    """Employer rows whose legal name contains the company keyword."""
    from jobscraper.everify import normalize_name

    needle = re.sub(r"[%_\\]", "", (company or "").strip())
    key = normalize_name(needle)
    if len(needle) < 2 and len(key) < 2:
        return []
    if mysql_configured():
        conn = get_conn()
        if conn is not None:
            try:
                like = f"%{needle}%"
                key_like = f"%{key}%" if len(key) >= 2 else like
                with conn.cursor() as cur:
                    cur.execute(
                        f"SELECT employer, approvals, denials, first_fiscal_year, last_fiscal_year "
                        f"FROM {H1B_TABLE} "
                        f"WHERE employer LIKE %s OR name_key LIKE %s",
                        (like, key_like),
                    )
                    return list(cur.fetchall() or [])
            except Exception:
                close_conn()
    return []


def _ensure_ellis_table(cur) -> None:
    cur.execute(CREATE_ELLIS_SQL)


def save_ellis_sponsors(rows: list[dict]) -> int:
    """Upsert Ellis employers that have at least one past H-1B filing."""
    from datetime import datetime, timezone

    if not rows or not mysql_configured():
        return 0
    conn = get_conn()
    if conn is None:
        return 0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    payload = []
    for row in rows:
        filings = int(row.get("h1b_filings") or row.get("approvals") or 0)
        employer = str(row.get("employer") or "").strip()
        key = str(row.get("name_key") or "").strip()
        if not key:
            from jobscraper.everify import normalize_name

            key = normalize_name(employer)[:255]
        if not key or not employer or filings <= 0:
            continue
        payload.append(
            (
                key[:255],
                employer[:512],
                str(row.get("slug") or "")[:255],
                filings,
                int(row.get("perm_filings") or 0),
                int(row.get("first_fiscal_year") or 0),
                int(row.get("last_fiscal_year") or 0),
                str(row.get("ellis_url") or "")[:512],
                now,
            )
        )
    if not payload:
        return 0
    try:
        with conn.cursor() as cur:
            _ensure_ellis_table(cur)
            cur.executemany(
                f"INSERT INTO {ELLIS_TABLE} "
                "(name_key, employer, slug, h1b_filings, perm_filings, "
                "first_fiscal_year, last_fiscal_year, ellis_url, updated_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE "
                "employer = VALUES(employer), slug = VALUES(slug), "
                "h1b_filings = VALUES(h1b_filings), perm_filings = VALUES(perm_filings), "
                "first_fiscal_year = VALUES(first_fiscal_year), "
                "last_fiscal_year = VALUES(last_fiscal_year), "
                "ellis_url = VALUES(ellis_url), updated_at = VALUES(updated_at)",
                payload,
            )
        return len(payload)
    except Exception:
        log.exception("Ellis H-1B rows were not saved")
        close_conn()
        return 0


def load_ellis_sponsors(company: str) -> list[dict]:
    """Saved Ellis rows whose name contains this company."""
    from jobscraper.everify import normalize_name

    needle = re.sub(r"[%_\\]", "", (company or "").strip())
    key = normalize_name(needle)
    if len(needle) < 2 and len(key) < 2:
        return []
    if not mysql_configured():
        return []
    conn = get_conn()
    if conn is None:
        return []
    try:
        like = f"%{needle}%"
        key_like = f"%{key}%" if len(key) >= 2 else like
        with conn.cursor() as cur:
            _ensure_ellis_table(cur)
            cur.execute(
                f"SELECT name_key, employer, slug, h1b_filings, perm_filings, "
                f"first_fiscal_year, last_fiscal_year, ellis_url "
                f"FROM {ELLIS_TABLE} "
                f"WHERE employer LIKE %s OR name_key LIKE %s",
                (like, key_like),
            )
            found = list(cur.fetchall() or [])
        rows = []
        for row in found:
            filings = int(row.get("h1b_filings") or 0)
            slug = str(row.get("slug") or "").strip()
            rows.append(
                {
                    "name_key": row.get("name_key") or "",
                    "employer": row.get("employer") or "",
                    "slug": slug or None,
                    "approvals": filings,
                    "h1b_filings": filings,
                    "perm_filings": int(row.get("perm_filings") or 0),
                    "denials": 0,
                    "first_fiscal_year": int(row.get("first_fiscal_year") or 0),
                    "last_fiscal_year": int(row.get("last_fiscal_year") or 0),
                    "h1b_sponsor": "yes" if filings > 0 else "no",
                    "ellis_url": row.get("ellis_url") or "",
                    "source": "https://www.ellis.com/visa-sponsors?sort=h1b",
                    "trade_name": None,
                }
            )
        return rows
    except Exception:
        log.exception("Ellis H-1B rows were not loaded")
        close_conn()
        return []


def h1b_count() -> int:
    if not mysql_configured():
        return 0
    try:
        conn = get_conn()
        if conn is None:
            return 0
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS n FROM {H1B_TABLE}")
            row = cur.fetchone() or {}
        return int(row.get("n") or 0)
    except Exception:
        close_conn()
        return 0


def replace_h1b_sponsors(rows: list[dict]) -> int:
    global _H1B_INDEX
    from jobscraper.h1b_sponsors import build_index

    if not mysql_configured():
        return 0
    conn = _long_conn()
    if conn is None:
        return 0
    try:
        conn.autocommit(False)
    except Exception:
        pass
    payload = [
        (
            str(row.get("name_key") or "")[:255],
            str(row.get("employer") or "")[:512],
            int(row.get("approvals") or 0),
            int(row.get("denials") or 0),
            int(row.get("first_fiscal_year") or 0),
            int(row.get("last_fiscal_year") or 0),
        )
        for row in rows
        if str(row.get("name_key") or "") and int(row.get("approvals") or 0) > 0
    ]
    try:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM {H1B_TABLE}")
            for start in range(0, len(payload), 1000):
                chunk = payload[start : start + 1000]
                cur.executemany(
                    f"INSERT INTO {H1B_TABLE} "
                    "(name_key, employer, approvals, denials, first_fiscal_year, last_fiscal_year) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    chunk,
                )
            conn.commit()
        _H1B_INDEX = build_index(rows)
        return len(payload)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        log.exception("H-1B sponsor import failed")
        raise
    finally:
        conn.close()


def h1b_index() -> dict:
    global _H1B_INDEX
    from jobscraper.h1b_sponsors import build_index

    if _H1B_INDEX is not None:
        return _H1B_INDEX
    rows: list[dict] = []
    conn = _long_conn()
    if conn is not None:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT name_key, employer, approvals, denials, "
                    f"first_fiscal_year, last_fiscal_year FROM {H1B_TABLE}"
                )
                rows = list(cur.fetchall() or [])
        except Exception:
            log.exception("H-1B sponsor index was not loaded")
            rows = []
        finally:
            conn.close()
    built = build_index(rows)
    if rows:
        _H1B_INDEX = built
    return built


def enrich_jobs_h1b() -> dict:
    """Set h1b_sponsorship to yes when the employer has a USCIS approval and the posting does not refuse it."""
    from jobscraper.h1b_sponsors import match_sponsor

    empty = {"jobs_updated": 0, "companies_updated": 0, "employers": 0}
    if not mysql_configured():
        return empty
    index = h1b_index()
    employers = h1b_count()
    if employers <= 0 or not index:
        return empty
    conn = _long_conn()
    if conn is None:
        return empty
    jobs_updated = 0
    companies_updated = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT id, company FROM {JOBS_TABLE} "
                f"WHERE h1b_sponsorship IS NULL OR h1b_sponsorship = '' "
                f"OR LOWER(h1b_sponsorship) = 'unknown'"
            )
            job_ids = []
            for job in cur.fetchall() or []:
                if match_sponsor(job.get("company") or "", index):
                    job_ids.append(int(job["id"]))
            for start in range(0, len(job_ids), 400):
                chunk = job_ids[start : start + 400]
                slots = ", ".join(["%s"] * len(chunk))
                cur.execute(
                    f"UPDATE {JOBS_TABLE} SET h1b_sponsorship = 'yes' "
                    f"WHERE id IN ({slots}) AND LOWER(h1b_sponsorship) <> 'no'",
                    chunk,
                )
                jobs_updated += int(cur.rowcount or 0)
            try:
                cur.execute("SELECT id, name FROM companies")
                company_ids = []
                for company in cur.fetchall() or []:
                    if match_sponsor(company.get("name") or "", index):
                        company_ids.append(int(company["id"]))
                note = "USCIS H-1B Employer Data Hub approval"
                for start in range(0, len(company_ids), 400):
                    chunk = company_ids[start : start + 400]
                    slots = ", ".join(["%s"] * len(chunk))
                    cur.execute(
                        "UPDATE companies SET h1b_sponsor = 1, "
                        "sponsorship_notes = IF(sponsorship_notes IS NULL OR sponsorship_notes = '', %s, sponsorship_notes) "
                        f"WHERE id IN ({slots}) AND (h1b_sponsor IS NULL OR h1b_sponsor = 0)",
                        [note, *chunk],
                    )
                    companies_updated += int(cur.rowcount or 0)
            except Exception:
                log.exception("Could not mark companies.h1b_sponsor")
    except Exception:
        log.exception("H-1B job enrich failed")
        return empty
    finally:
        conn.close()
    return {
        "jobs_updated": jobs_updated,
        "companies_updated": companies_updated,
        "employers": employers,
    }


def ensure_h1b_sponsors() -> dict:
    """Load USCIS sponsor companies when the table is empty, then mark matching jobs."""
    from jobscraper.h1b_sponsors import collect_sponsors

    with _H1B_LOAD_LOCK:
        if not mysql_configured():
            return {"employers": 0, "downloaded": False, "jobs_updated": 0, "companies_updated": 0}
        init_db()
        downloaded = False
        employers = h1b_count()
        if employers < 1000:
            rows = collect_sponsors()
            if rows:
                employers = replace_h1b_sponsors(rows)
                downloaded = True
                log.info("Saved %s H-1B sponsor companies", employers)
        global _H1B_INDEX
        _H1B_INDEX = None
        stats = enrich_jobs_h1b()
        stats["downloaded"] = downloaded
        stats["employers"] = employers or stats.get("employers") or 0
        return stats


def start_h1b_sponsor_load() -> None:
    global _H1B_LOAD_STARTED
    if _H1B_LOAD_STARTED or not mysql_configured():
        return
    _H1B_LOAD_STARTED = True
    threading.Thread(
        target=ensure_h1b_sponsors,
        name="h1b-sponsors",
        daemon=True,
    ).start()


def health() -> dict:
    """Liveness only. A locked jobs table must not hang this check into an IIS 502."""
    cfg = mysql_config()
    if not cfg:
        return {"configured": False, "ok": False, "jobs": 0}
    conn = None
    try:
        quick = dict(cfg)
        quick["connect_timeout"] = 3
        quick["read_timeout"] = 3
        quick["write_timeout"] = 3
        conn = _connect(quick)
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
        return {
            "configured": True,
            "ok": True,
            "host": cfg["host"],
            "database": cfg["database"],
            "jobs_table": JOBS_TABLE,
        }
    except Exception as exc:
        return {"configured": True, "ok": False, "jobs": 0, "error": str(exc)[:300]}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def import_json_if_empty(path: Path) -> int:
    if not mysql_configured() or not path.exists() or job_count() > 0:
        return 0
    try:
        text = path.read_text(encoding="utf-8").replace("\x00", "").strip()
        if not text:
            return 0
        payload, _ = json.JSONDecoder().raw_decode(text)
    except (OSError, json.JSONDecodeError):
        return 0
    jobs = payload if isinstance(payload, list) else []
    saved = upsert_jobs(jobs)
    if saved:
        log.info("Imported %s jobs from %s", saved, path)
    return saved
