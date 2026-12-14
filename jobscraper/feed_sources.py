"""Dover, OpenTrain, JobDataPool, and Techmap.

Dover and OpenTrain are public and need no key. JobDataPool's anonymous
monthly CSV is the bulk path; one live /v1/jobs call adds a fresher US slice.
Techmap's RSS feed is skipped until a RapidAPI key is set.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

log = logging.getLogger("jobscraper.feeds")

DOVER_PAGE_SIZE = 300
OPENTRAIN_FEED_URL = "https://app.opentrain.ai/feeds/jobs.json"
OPENTRAIN_API_URL = "https://app.opentrain.ai/api/public/v1/jobs"
OPENTRAIN_PAGE_SIZE = 100
JOBDATAPOOL_JOBS_URL = "https://api.jobdatapool.com/v1/jobs"
JOBDATAPOOL_SNAPSHOT_URL = "https://jobdatapool.com/datasets/latest.csv"
JOBDATAPOOL_PAGE_SIZE = 50
PAGE_SAFETY = 5000
JOBDATAPOOL_CACHE_SECONDS = 12 * 60 * 60
TECHMAP_URL = "https://job-postings-rss-feed.p.rapidapi.com/api/rss/v1/jobs_full"
TIMEOUT = 30
SNAPSHOT_TIMEOUT = 120
USER_AGENT = "JobDiscovery/1.0 (personal job search aggregator)"

_INTL_REGION_NAMES = {"international", "worldwide", "global", "anywhere", "world"}
_US_TEXT_RE = re.compile(r"\b(?:united states(?: of america)?|u\.s\.a\.?|u\.s\.|usa)\b", re.I)
_ROOT = Path(__file__).resolve().parent.parent
_SNAPSHOT_PATH = _ROOT / "data" / "jobdatapool-latest.csv"


def _env(*names: str) -> str:
    for name in names:
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return ""


def _wanted(selected: str, name: str) -> bool:
    if selected not in ("All", name):
        return False
    from jobscraper.sources import is_platform_active

    if is_platform_active(name):
        return True
    log.info("Skipping inactive job source %s", name)
    return False


def _blank(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return text


def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    return _blank(value).lower() in {"true", "1", "yes"}


def _matches(keywords, *parts) -> bool:
    if not keywords:
        return True
    from jobscraper.spiders.jobs import matches_keywords

    return matches_keywords(keywords, *parts)


def dover_slug_url(slug: str) -> str:
    return f"https://app.dover.com/api/v1/careers-page-slug/{quote(slug, safe='')}"


def dover_jobs_url(board_id: str, offset: int = 0) -> str:
    """Jobs path takes the board id. A company slug here returns 404."""
    query = urlencode({"limit": DOVER_PAGE_SIZE, "offset": offset})
    return f"https://app.dover.com/api/v1/careers-page/{quote(board_id, safe='')}/jobs?{query}"


def dover_location(row: dict) -> str:
    """Prefer a US office. Dover's worldwide option is a US-coded International region."""
    workplace = _blank(row.get("workplace_type")).upper()
    spots = []
    for loc in row.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        option = loc.get("location_option") if isinstance(loc.get("location_option"), dict) else {}
        name = _blank(option.get("display_name") or loc.get("name"))
        kind = _blank(option.get("location_type")).upper()
        country = _blank(option.get("country")).upper()
        spot_workplace = _blank(loc.get("location_type") or workplace).upper()
        if kind == "REGION" and name.lower() in _INTL_REGION_NAMES:
            spots.append(("intl", "Remote (International)", bool(loc.get("is_primary"))))
            continue
        label = name
        if spot_workplace == "REMOTE":
            if label and "remote" not in label.lower():
                label = f"Remote, {label}"
            elif not label:
                label = "Remote, United States" if country in {"", "US", "USA"} else "Remote"
        if country in {"US", "USA"}:
            spots.append(("us", label or "United States", bool(loc.get("is_primary"))))
        else:
            spots.append(("other", label, bool(loc.get("is_primary"))))
    us_spots = [item for item in spots if item[0] == "us" and item[1]]
    if us_spots:
        primary = [item for item in us_spots if item[2]]
        return (primary or us_spots)[0][1]
    if spots and all(item[0] == "intl" for item in spots):
        return "Remote (International)"
    others = [item[1] for item in spots if item[1]]
    if others:
        return others[0]
    if workplace == "REMOTE":
        return "Remote"
    return ""


def jobs_from_dover(payload, *, company: str, slug: str) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    company_name = _blank(company) or _blank(slug) or "Unknown"
    found = []
    for row in payload.get("results") or []:
        if not isinstance(row, dict):
            continue
        if row.get("is_published") is False or row.get("is_sample") is True:
            continue
        title = _blank(row.get("title"))
        job_id = _blank(row.get("id"))
        if not title or not job_id:
            continue
        location = dover_location(row)
        slug_part = quote(slug or company_name, safe="")
        found.append(
            {
                "id": f"dover-{slug}-{job_id}"[:255],
                "title": title,
                "company": company_name,
                "skills": [],
                "location": location,
                "platform": "Dover",
                "url": f"https://app.dover.com/apply/{slug_part}/{job_id}",
                "posted_at": "",
                "job_type": _blank(row.get("workplace_type")).replace("_", " ").title(),
                "search_text": " ".join(
                    part for part in (title, location, _blank(row.get("workplace_type"))) if part
                ),
                "raw": row,
            }
        )
    return found


def opentrain_feed_url() -> str:
    return OPENTRAIN_FEED_URL


def opentrain_api_url(cursor: str = "") -> str:
    params = {
        "country": "US",
        "view": "compact",
        "order": "newest",
        "limit": str(OPENTRAIN_PAGE_SIZE),
    }
    if cursor:
        params["cursor"] = cursor
    return f"{OPENTRAIN_API_URL}?{urlencode(params)}"


def _opentrain_countries(row: dict) -> list[str]:
    raw = row.get("countries") or []
    if isinstance(raw, str):
        raw = [part.strip() for part in raw.split(",")]
    codes = []
    for part in raw:
        code = _blank(part).upper()
        if code:
            codes.append(code)
    return codes


def _opentrain_open_to_us(row: dict) -> bool:
    countries = _opentrain_countries(row)
    if "US" in countries or "USA" in countries:
        return True
    if countries:
        return False
    return bool(_US_TEXT_RE.search(_blank(row.get("location"))))


def _opentrain_pay(row: dict) -> str:
    pay = row.get("pay")
    if isinstance(pay, str):
        return pay.strip()
    if not isinstance(pay, dict):
        return ""
    low = pay.get("hourlyMin")
    high = pay.get("hourlyMax")
    if low or high:
        if low and high and str(low) != str(high):
            return f"${low}-${high} per hour"
        return f"${low or high} per hour"
    if pay.get("fixedPrice"):
        return f"${pay.get('fixedPrice')}"
    if pay.get("perLabelRate"):
        return f"${pay.get('perLabelRate')} per label"
    return ""


def _opentrain_location(row: dict) -> str:
    remote = row.get("remote")
    if remote is None:
        workplace = _blank(row.get("workplaceType") or row.get("workplace") or row.get("workPlace"))
        remote = "remote" in workplace.lower()
    if _flag(remote):
        return "Remote, United States"
    return "United States"


def _as_skills(*values) -> list[str]:
    names = []
    for value in values:
        if not value:
            continue
        if isinstance(value, list):
            parts = value
        else:
            parts = str(value).split(",")
        for part in parts:
            name = _blank(part)
            if name and name not in names:
                names.append(name)
    return names[:8]


def jobs_from_opentrain(payload) -> list[dict]:
    rows = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    found = []
    for row in rows:
        if not isinstance(row, dict) or not _opentrain_open_to_us(row):
            continue
        title = _blank(row.get("title"))
        url = _blank(row.get("url") or row.get("applyUrl"))
        job_id = _blank(row.get("id")) or url
        if not title or not url:
            continue
        pay = _opentrain_pay(row)
        description = _blank(row.get("description") or row.get("summary") or row.get("descriptionText"))
        posted = _blank(row.get("datePosted") or row.get("publishedAt") or row.get("updatedAt"))
        raw = {key: value for key, value in row.items() if key != "descriptionHtml"}
        found.append(
            {
                "id": f"opentrain-{job_id}"[:255],
                "title": title,
                "company": _blank(row.get("company")) or "OpenTrain AI",
                "skills": _as_skills(row.get("categoryLabel"), row.get("category"), row.get("domains"), row.get("languages")),
                "location": _opentrain_location(row),
                "platform": "OpenTrain",
                "url": url,
                "posted_at": posted,
                "job_type": _job_type(row.get("jobType") or row.get("employmentTypes")),
                "search_text": "\n".join(part for part in (description, pay) if part),
                "raw": raw,
            }
        )
    return found


def _job_type(value) -> str:
    if isinstance(value, list):
        return ", ".join(_blank(part) for part in value if _blank(part))
    return _blank(value)


def _is_us_listing(row: dict) -> bool:
    code = _blank(row.get("country_code")).upper()
    if code in {"US", "USA"}:
        return True
    if code:
        return False
    return bool(_US_TEXT_RE.search(_blank(row.get("job_location") or row.get("location"))))


def _listing_link(row: dict) -> str:
    for key in ("apply_link", "url", "posting_url"):
        link = _blank(row.get(key))
        if link.startswith("http"):
            return link
    return ""


def jobdatapool_job(row: dict) -> dict | None:
    if not isinstance(row, dict) or _flag(row.get("listing_closed")) or not _is_us_listing(row):
        return None
    title = _blank(row.get("job_title") or row.get("title"))
    url = _listing_link(row)
    job_id = _blank(row.get("id")) or url
    if not title or not url:
        return None
    location = _blank(row.get("job_location") or row.get("location")) or "United States"
    summary = _blank(row.get("job_summary") or row.get("description"))
    pay = _blank(row.get("job_base_pay_range"))
    return {
        "id": f"jobdatapool-{job_id}"[:255],
        "title": title,
        "company": _blank(row.get("company_name") or row.get("company")) or "Unknown",
        "skills": _as_skills(row.get("skills"), row.get("job_industries"), row.get("industries")),
        "location": location,
        "platform": "JobDataPool",
        "url": url,
        "posted_at": _blank(row.get("job_posted_date") or row.get("posted_at")),
        "job_type": _blank(row.get("job_employment_type") or row.get("employment_type")),
        "search_text": "\n".join(part for part in (summary, pay) if part),
        "raw": row,
    }


def _safe_url(url: str) -> str:
    return url.split("?")[0]


def _read_bytes(url: str, *, timeout: int, headers: dict | None = None) -> bytes | None:
    hdrs = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    request = Request(url, headers=hdrs)
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.read()
    except HTTPError as exc:
        log.warning("%s returned HTTP %s", _safe_url(url), exc.code)
    except (URLError, TimeoutError, OSError) as exc:
        log.warning("%s failed: %s", _safe_url(url), exc)
    return None


def _read_json(url: str, *, timeout: int = TIMEOUT, headers: dict | None = None):
    raw = _read_bytes(url, timeout=timeout, headers=headers)
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        log.warning("%s returned invalid JSON: %s", url.split("?")[0], exc)
        return None


def _snapshot_path() -> Path | None:
    cached = _SNAPSHOT_PATH
    fresh = (
        cached.exists()
        and cached.stat().st_size > 1000
        and (cached.stat().st_mtime + JOBDATAPOOL_CACHE_SECONDS) > _now()
    )
    if fresh:
        log.info("JobDataPool using cached monthly snapshot")
        return cached
    cached.parent.mkdir(parents=True, exist_ok=True)
    partial = cached.with_suffix(".csv.part")
    request = Request(JOBDATAPOOL_SNAPSHOT_URL, headers={"User-Agent": USER_AGENT, "Accept": "text/csv"})
    try:
        with urlopen(request, timeout=SNAPSHOT_TIMEOUT) as response, partial.open("wb") as handle:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
        if partial.stat().st_size < 1000:
            partial.unlink(missing_ok=True)
            log.warning("JobDataPool snapshot was empty")
            return cached if cached.exists() else None
        os.replace(partial, cached)
        log.info("JobDataPool downloaded monthly snapshot (%s bytes)", cached.stat().st_size)
        return cached
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        log.warning("JobDataPool snapshot failed: %s", exc)
        partial.unlink(missing_ok=True)
        if cached.exists() and cached.stat().st_size > 1000:
            log.info("JobDataPool using stale monthly snapshot")
            return cached
        return None


def _now() -> float:
    import time

    return time.time()


def _iter_snapshot(path: Path):
    try:
        csv.field_size_limit(min(sys.maxsize, 10_000_000))
    except OverflowError:
        csv.field_size_limit(2**31 - 1)
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if isinstance(row, dict):
                yield row


def _jobdatapool(keywords) -> list[dict]:
    found = []
    seen = set()

    def add(row: dict) -> bool:
        job = jobdatapool_job(row)
        if not job or job["id"] in seen:
            return False
        if not _matches(
            keywords,
            job["title"],
            job["company"],
            job["location"],
            " ".join(job["skills"]),
            job["search_text"],
        ):
            return False
        seen.add(job["id"])
        found.append(job)
        return False

    offset = 0
    raw_seen = set()
    for _ in range(PAGE_SAFETY):
        live = _read_json(
            f"{JOBDATAPOOL_JOBS_URL}?{urlencode({'limit': JOBDATAPOOL_PAGE_SIZE, 'offset': offset, 'country_code': 'US'})}"
        )
        if not isinstance(live, list):
            if live is not None:
                log.warning("JobDataPool /v1/jobs did not return a list")
            break
        fresh = 0
        for row in live:
            if not isinstance(row, dict):
                continue
            ident = str(row.get("id") or row.get("url") or "")
            if ident and ident in raw_seen:
                continue
            if ident:
                raw_seen.add(ident)
            fresh += 1
            add(row)
        if not live or fresh == 0 or len(live) < JOBDATAPOOL_PAGE_SIZE:
            break
        offset += JOBDATAPOOL_PAGE_SIZE

    path = _snapshot_path()
    if path is not None:
        try:
            for row in _iter_snapshot(path):
                add(row)
        except OSError as exc:
            log.warning("JobDataPool snapshot could not be read: %s", exc)
    log.info("JobDataPool returned %s US jobs", len(found))
    return found


def _techmap_title(terms: list[str]) -> str:
    parts = []
    for term in terms:
        cleaned = _blank(term).replace('"', "")
        if not cleaned:
            continue
        parts.append(f'"{cleaned}"' if " " in cleaned else cleaned)
    return ",".join(parts)


def _techmap_page_size() -> int:
    raw = _env("TECHMAP_PAGE_SIZE") or "100"
    try:
        size = int(raw)
    except ValueError:
        size = 100
    return min(max(size, 1), 100)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _item_text(item, name: str) -> str:
    for child in list(item):
        if _local(child.tag) == name:
            return "".join(child.itertext()).strip()
    return ""


def jobs_from_techmap_xml(xml_text: str) -> list[dict]:
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("Techmap RSS could not be parsed: %s", exc)
        return []
    found = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        country = _item_text(item, "country").lower()
        if country and country not in {"us", "usa", "united states", "u.s.", "u.s.a."}:
            continue
        title = _item_text(item, "title")
        url = _item_text(item, "link") or _item_text(item, "guid")
        if not title or not url.startswith("http"):
            continue
        city = _item_text(item, "city")
        state = _item_text(item, "state")
        place = ", ".join(part for part in (city, state) if part) or _item_text(item, "location")
        workplace = _item_text(item, "workPlace")
        if workplace and "remote" in workplace.lower() and "remote" not in place.lower():
            place = f"Remote, {place}" if place else "Remote, United States"
        if place and not _US_TEXT_RE.search(place):
            place = f"{place}, United States"
        elif not place:
            place = "United States"
        posted = _item_text(item, "pubDate")
        description = _item_text(item, "description")
        ident = _item_text(item, "guid") or url
        raw = {
            "title": title,
            "company": _item_text(item, "company"),
            "location": place,
            "city": city,
            "state": state,
            "country": _item_text(item, "country"),
            "workPlace": workplace,
            "workType": _item_text(item, "workType"),
            "contractType": _item_text(item, "contractType"),
            "skills": _item_text(item, "skills"),
            "category": _item_text(item, "category"),
            "occupation": _item_text(item, "occupation"),
            "pubDate": posted,
            "link": url,
        }
        found.append(
            {
                "id": f"techmap-{ident}"[:255],
                "title": title,
                "company": raw["company"] or "Unknown",
                "skills": _as_skills(raw["skills"], raw["category"], raw["occupation"]),
                "location": place,
                "platform": "Techmap",
                "url": url,
                "posted_at": posted,
                "job_type": " ".join(part for part in (raw["workType"], raw["contractType"]) if part),
                "search_text": description,
                "raw": raw,
            }
        )
    return found


def _techmap(terms: list[str], *, is_remote: bool) -> list[dict]:
    key = _env("TECHMAP_RAPIDAPI_KEY", "RAPIDAPI_KEY")
    if not key:
        log.warning("Techmap skipped: set TECHMAP_RAPIDAPI_KEY")
        return []
    found = []
    seen = set()
    title = _techmap_title(terms)
    page_size = _techmap_page_size()
    headers = {
        "Accept": "application/rss+xml, application/xml, text/xml",
        "X-RapidAPI-Key": key,
        "X-RapidAPI-Host": "job-postings-rss-feed.p.rapidapi.com",
    }
    for page in range(1, PAGE_SAFETY + 1):
        params = {
            "countryCode": "us",
            "language": "en",
            "page": str(page),
            "pageSize": str(page_size),
            "rapidapi-key": key,
        }
        if title:
            params["title"] = title
        if is_remote:
            params["workPlace"] = "remote"
        raw = _read_bytes(f"{TECHMAP_URL}?{urlencode(params)}", timeout=TIMEOUT, headers=headers)
        if not raw:
            break
        jobs = jobs_from_techmap_xml(raw.decode("utf-8", errors="replace"))
        new_jobs = 0
        for job in jobs:
            ident = job.get("id") or job.get("url")
            if not ident or ident in seen:
                continue
            seen.add(ident)
            found.append(job)
            new_jobs += 1
        if not jobs or new_jobs == 0:
            break
    log.info("Techmap returned %s US jobs", len(found))
    return found


def scrape(selected: str, search_terms: list[str], *, is_remote: bool = False) -> list[dict]:
    """US jobs from JobDataPool and Techmap. Dover and OpenTrain stay on the spider."""
    selected = selected or "All"
    if selected not in ("All", "JobDataPool", "Techmap"):
        return []
    terms = [term.strip() for term in search_terms if term and term.strip()]
    found: list[dict] = []
    if _wanted(selected, "JobDataPool"):
        found.extend(_jobdatapool(terms))
    if _wanted(selected, "Techmap"):
        found.extend(_techmap(terms, is_remote=is_remote))
    return found
