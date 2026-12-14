"""Public boards that were not in the scrape yet.

4 Day Week, Startup Jobs, and DailyRemote are single feeds. Manatal, HireHive,
Jobvite, Paylocity, and Zoho Recruit are per-company public endpoints. None of
these need a key. GitHub's old jobs API is gone, so the Startup Jobs RSS feed
covers that row. JustRemote renders its list in the browser and has no public
feed. Common Crawl is a web archive index, not a job board.
"""

from __future__ import annotations

import html
import json
import logging
import re
from urllib.parse import quote, urlencode
from xml.etree import ElementTree as ET

log = logging.getLogger("jobscraper.open_sources")

FOURDAYWEEK_PAGE_SIZE = 100
MANATAL_PAGE_SIZE = 100
HIREHIVE_PAGE_SIZE = 100

STARTUP_JOB_FEEDS = (
    "https://startup.jobs/feeds/jobs?workplace=remote",
    "https://startup.jobs/feeds/jobs?role=engineering",
    "https://startup.jobs/feeds/jobs?role=software-engineer",
    "https://startup.jobs/feeds/jobs?role=product",
    "https://startup.jobs/feeds/jobs?role=design",
    "https://startup.jobs/feeds/jobs?role=data",
    "https://startup.jobs/feeds/jobs?role=sales",
)

_US_COUNTRY = {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"}
_CARD_RE = re.compile(
    r'<article class="lst-card\b[^"]*"\s+data-id="(?P<id>\d+)"(?P<attrs>[^>]*)>(?P<body>.*?)</article>',
    re.S,
)
_COMPANY_RE = re.compile(r'data-company-name="([^"]*)"')
_TITLE_RE = re.compile(r'<a href="(/remote-job/[^"]+)"[^>]*>([^<]+)</a>')
_PILL_RE = re.compile(r'<span class="lst-pill">(?:(?!</span>).)*?<span>([^<]+)</span>', re.S)
_SUMMARY_RE = re.compile(r'<p class="lst-card__summary">([^<]*)</p>')
_POSTED_RE = re.compile(r'data-posted="([^"]*)"')
_TYPE_RE = re.compile(
    r"<span>\s*(Full Time|Part Time|Contract|Internship|Temporary|Freelance)\s*</span>",
    re.I,
)
_TAG_RE = re.compile(r'class="lst-tag[^"]*"[^>]*>([^<]+)</a>')
_MDY_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


def _blank(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node, name: str) -> str:
    for child in list(node):
        if _local(child.tag) == name:
            return "".join(child.itertext()).strip()
    return ""


def _as_skills(*values) -> list[str]:
    names = []
    for value in values:
        if isinstance(value, list):
            for item in value:
                text = _blank(item.get("name") if isinstance(item, dict) else item)
                if text and text not in names:
                    names.append(text)
            continue
        text = _blank(value)
        if text and text not in names:
            names.append(text)
    return names[:8]


def _dollars(value) -> int | None:
    """4 Day Week publishes pay in cents. 8000000 is $80,000."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    if number >= 100000:
        number = number / 100.0
    return int(round(number))


def _https(url: str) -> str:
    text = _blank(url)
    if text.startswith("http://"):
        return "https://" + text[len("http://") :]
    return text


def _mdy(value: str) -> str:
    match = _MDY_RE.match(_blank(value))
    if not match:
        return _blank(value)
    month, day, year = match.groups()
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def _us_label(city: str, state: str, country: str, *, remote: bool = False) -> str:
    country_name = _blank(country)
    if country_name.upper() in _US_COUNTRY:
        country_name = "United States"
    label = ", ".join(part for part in (_blank(city), _blank(state), country_name) if part)
    if remote and label and "remote" not in label.lower():
        return f"Remote, {label}"
    if remote and not label:
        return "Remote, United States" if country_name == "United States" else "Remote"
    return label


def fourdayweek_jobs_url(page: int = 1, query: str = "") -> str:
    params = {
        "country": "United States",
        "limit": FOURDAYWEEK_PAGE_SIZE,
        "page": max(1, int(page)),
    }
    text = _blank(query)
    if text:
        params["q"] = text
    return f"https://4dayweek.io/api/v2/jobs?{urlencode(params)}"


def fourdayweek_has_next(payload) -> bool:
    return isinstance(payload, dict) and bool(payload.get("has_more"))


def jobs_from_fourdayweek(payload) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    found = []
    for row in payload.get("data") or []:
        if not isinstance(row, dict):
            continue
        title = _blank(row.get("title"))
        url = _https(row.get("url"))
        ident = _blank(row.get("id") or row.get("slug"))
        if not title or not url:
            continue
        company = row.get("company") if isinstance(row.get("company"), dict) else {}
        company_name = _blank(company.get("name")) or "Unknown"
        arrangement = _blank(row.get("work_arrangement")).lower()
        location = ""
        for loc in row.get("locations") or []:
            if not isinstance(loc, dict):
                continue
            country = _blank(loc.get("country"))
            spot = _us_label(
                _blank(loc.get("city")),
                _blank(loc.get("state")),
                country,
                remote=arrangement == "remote" or _blank(loc.get("work_arrangement")).lower() == "remote",
            )
            us = country.upper() in _US_COUNTRY or "united states" in spot.lower()
            if us and spot:
                location = spot
                break
            if not location and spot:
                location = spot
        if not location and arrangement == "remote":
            location = "Remote"
        salary_min = _dollars(row.get("salary_min"))
        salary_max = _dollars(row.get("salary_max"))
        period = _blank(row.get("salary_period")) or "year"
        raw = {
            "id": ident,
            "slug": _blank(row.get("slug")),
            "category": _blank(row.get("category")),
            "level": _blank(row.get("level")),
            "schedule_type": _blank(row.get("schedule_type")),
            "work_arrangement": arrangement,
            "salaryPeriod": period,
        }
        if salary_min:
            raw["salaryMin"] = salary_min
        if salary_max:
            raw["salaryMax"] = salary_max
        found.append(
            {
                "id": f"fourdayweek-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(row.get("skills"), row.get("stack"), row.get("tools")),
                "location": location,
                "platform": "4 Day Week",
                "url": url,
                "posted_at": _blank(row.get("posted_at")),
                "job_type": _blank(row.get("contract_type") or row.get("schedule_type")),
                "search_text": _blank(row.get("description")),
                "raw": raw,
            }
        )
    return found


def jobs_from_startup_rss(xml_text: str) -> list[dict]:
    lowered = (xml_text or "").lower()
    if "<rss" not in lowered and "<item" not in lowered:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("Startup Jobs feed could not be parsed: %s", exc)
        return []
    found = []
    for item in root.iter():
        if _local(item.tag) != "item":
            continue
        raw_title = _child_text(item, "title")
        title, company = _startup_title(raw_title)
        link = _child_text(item, "link").split("?")[0]
        guid = _child_text(item, "guid").split("?")[0]
        url = guid if guid.startswith("http") else link
        if not title or not url:
            continue
        description = _child_text(item, "description")
        categories = []
        for child in list(item):
            if _local(child.tag) == "category":
                name = "".join(child.itertext()).strip()
                if name and name not in categories:
                    categories.append(name)
        ident = url.rstrip("/").rsplit("/", 1)[-1] or title
        found.append(
            {
                "id": f"startupjobs-{ident}"[:255],
                "title": title,
                "company": company,
                "skills": categories[:8],
                "location": _startup_location(description),
                "platform": "Startup Jobs",
                "url": url,
                "posted_at": _child_text(item, "pubDate"),
                "job_type": "",
                "search_text": description,
                "raw": {"guid": guid or url, "categories": categories[:8]},
            }
        )
    return found


def _startup_title(raw_title: str) -> tuple[str, str]:
    text = _blank(raw_title)
    if " at " not in text:
        return text, "Unknown"
    title, company = text.rsplit(" at ", 1)
    return title.strip() or text, company.strip() or "Unknown"


def _startup_location(description: str) -> str:
    lines = [line.strip() for line in (description or "").splitlines() if line.strip()]
    if not lines:
        return "Remote"
    tail = lines[-1]
    for sep in (" · ", " | "):
        if sep in tail:
            tail = tail.split(sep)[0].strip()
            break
    # "U.S." does not match the scraper's United States check when it ends the line.
    return _expand_us(tail) or "Remote"


def dailyremote_page_url(page: int = 1) -> str:
    page_no = max(1, int(page))
    if page_no == 1:
        return "https://dailyremote.com/remote-jobs"
    return f"https://dailyremote.com/remote-jobs?page={page_no}"


def dailyremote_has_next(html_text: str, page: int) -> bool:
    return f"remote-jobs?page={int(page) + 1}" in (html_text or "")


def jobs_from_dailyremote(html_text: str) -> list[dict]:
    if not html_text or "lst-card" not in html_text:
        return []
    found = []
    for card in _CARD_RE.finditer(html_text):
        ident = card.group("id")
        body = card.group("body")
        title_match = _TITLE_RE.search(body)
        if not title_match:
            continue
        path = title_match.group(1).strip()
        title = html.unescape(title_match.group(2)).strip()
        if not title or not path.startswith("/"):
            continue
        company_match = _COMPANY_RE.search(card.group("attrs"))
        company = html.unescape(company_match.group(1)).strip() if company_match else "Unknown"
        pills = [html.unescape(part).strip() for part in _PILL_RE.findall(body)]
        places = [part for part in pills if part and "$" not in part]
        pay = [part for part in pills if "$" in part]
        location = _dailyremote_location(places[0] if places else "")
        summary_match = _SUMMARY_RE.search(body)
        summary = html.unescape(summary_match.group(1)).strip() if summary_match else ""
        posted_match = _POSTED_RE.search(body)
        type_match = _TYPE_RE.search(body)
        tags = [html.unescape(tag).strip() for tag in _TAG_RE.findall(body) if tag.strip()]
        found.append(
            {
                "id": f"dailyremote-{ident}"[:255],
                "title": title,
                "company": company or "Unknown",
                "skills": tags[:8],
                "location": location,
                "platform": "DailyRemote",
                "url": f"https://dailyremote.com{path}",
                "posted_at": posted_match.group(1).strip() if posted_match else "",
                "job_type": type_match.group(1).strip() if type_match else "",
                "search_text": "\n".join(part for part in (summary, *pay) if part),
                "raw": {"id": ident, "location": places[0] if places else ""},
            }
        )
    return found


def _expand_us(text: str) -> str:
    cleaned = re.sub(r"\bU\.S\.A\.?(?!\w)", "United States", text, flags=re.I)
    return re.sub(r"\bU\.S\.(?!\w)", "United States", cleaned, flags=re.I)


def _dailyremote_location(label: str) -> str:
    text = _expand_us(_blank(label))
    if not text:
        return ""
    lowered = text.lower()
    if lowered in {"united states", "usa", "us"}:
        return "Remote, United States"
    if "united states" in lowered or lowered == "usa":
        if "remote" not in lowered:
            return f"Remote, {text}"
        return text
    return text


def manatal_jobs_url(slug: str, page: int = 1) -> str:
    query = urlencode(
        {
            "page": max(1, int(page)),
            "size": MANATAL_PAGE_SIZE,
            "country__icontains": "United States",
        }
    )
    return (
        "https://api.careers-page.com/open/v1/career-pages/"
        f"{quote(slug, safe='')}/job-posts?{query}"
    )


def manatal_has_next(payload, page: int) -> bool:
    if not isinstance(payload, dict):
        return False
    try:
        pages = int(payload.get("pages") or 0)
    except (TypeError, ValueError):
        return False
    return int(page) < pages


def jobs_from_manatal(payload, *, slug: str, company: str = "") -> list[dict]:
    if not isinstance(payload, dict):
        return []
    company_name = _blank(company) or slug.replace("-", " ").title() or "Unknown"
    found = []
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        if _blank(row.get("status")).lower() not in {"", "published"}:
            continue
        if _blank(row.get("visibility")).lower() not in {"", "public"}:
            continue
        translation = _manatal_translation(row)
        title = _blank(translation.get("name"))
        ident = _blank(row.get("id"))
        if not title or not ident:
            continue
        loc = row.get("location") if isinstance(row.get("location"), dict) else {}
        location = _us_label(_blank(loc.get("city")), _blank(loc.get("state")), _blank(loc.get("country")))
        currency = _blank(row.get("currency")).upper()
        raw = {"id": ident, "slug": slug, "currency": currency}
        if currency == "USD" and not row.get("is_hide_salary"):
            raw["salaryMin"] = _blank(row.get("minimum_salary"))
            raw["salaryMax"] = _blank(row.get("maximum_salary"))
            raw["salaryPeriod"] = _blank(row.get("payment_frequency"))
        found.append(
            {
                "id": f"manatal-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": [],
                "location": location,
                "platform": "Manatal",
                "url": f"https://{quote(slug, safe='')}.careers-page.com/jobs/{quote(ident, safe='')}",
                "posted_at": "",
                "job_type": "",
                "search_text": _blank(translation.get("description")),
                "raw": raw,
            }
        )
    return found


def _manatal_translation(row: dict) -> dict:
    translations = [item for item in (row.get("translations") or []) if isinstance(item, dict)]
    for item in translations:
        if _blank(item.get("language_code")).lower() == "en" and _blank(item.get("name")):
            return item
    for item in translations:
        if _blank(item.get("name")):
            return item
    return {}


def hirehive_jobs_url(slug: str, page: int = 1) -> str:
    query = urlencode(
        {
            "page": max(1, int(page)),
            "page_size": HIREHIVE_PAGE_SIZE,
            "countries": "US",
        }
    )
    return f"https://{quote(slug, safe='')}.hirehive.com/api/v2/jobs?{query}"


def hirehive_has_next(payload, page: int) -> bool:
    if not isinstance(payload, dict):
        return False
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    return bool(meta.get("has_next_page"))


def jobs_from_hirehive(payload, *, slug: str, company: str = "") -> list[dict]:
    if not isinstance(payload, dict):
        return []
    company_name = _blank(company) or slug.replace("-", " ").title() or "Unknown"
    found = []
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        title = _blank(row.get("title"))
        ident = _blank(row.get("id"))
        url = _https(row.get("hosted_url"))
        if not title or not ident or not url:
            continue
        country = row.get("country") if isinstance(row.get("country"), dict) else {}
        state = _blank(row.get("state_code"))
        city = _blank(row.get("location"))
        if state and state.lower() not in city.lower():
            city = f"{city}, {state}" if city else state
        location = _us_label("", "", _blank(country.get("name") or country.get("code")))
        if city and location and location.lower() not in city.lower():
            location = f"{city}, {location}"
        elif city:
            location = city
        description = row.get("description") if isinstance(row.get("description"), dict) else {}
        category = row.get("category") if isinstance(row.get("category"), dict) else {}
        job_type = row.get("type") if isinstance(row.get("type"), dict) else {}
        found.append(
            {
                "id": f"hirehive-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(category.get("name")),
                "location": location,
                "platform": "HireHive",
                "url": url,
                "posted_at": _blank(row.get("published_date")),
                "job_type": _blank(job_type.get("name")),
                "search_text": _blank(description.get("text") or description.get("html")),
                "raw": {"id": ident, "slug": slug, "experience": (row.get("experience") or {}).get("name") if isinstance(row.get("experience"), dict) else ""},
            }
        )
    return found


def jobvite_feed_url(company_id: str) -> str:
    return f"https://app.jobvite.com/CompanyJobs/Xml.aspx?c={quote(company_id, safe='')}"


def jobs_from_jobvite_xml(xml_text: str, *, company_id: str, company: str = "") -> list[dict]:
    lowered = (xml_text or "").lower()
    if "<job" not in lowered:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("Jobvite feed for %s could not be parsed: %s", company_id, exc)
        return []
    company_name = _blank(company) or "Unknown"
    found = []
    for job in root.iter():
        if _local(job.tag) != "job":
            continue
        title = _child_text(job, "title")
        ident = _child_text(job, "id")
        url = _https(_child_text(job, "detail-url") or _child_text(job, "apply-url"))
        if not title or not url:
            continue
        description = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _child_text(job, "description"))).strip()
        category = _child_text(job, "category")
        found.append(
            {
                "id": f"jobvite-{company_id}-{ident or url}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(category),
                "location": _child_text(job, "location"),
                "platform": "Jobvite",
                "url": url,
                "posted_at": _mdy(_child_text(job, "date")),
                "job_type": _child_text(job, "jobtype"),
                "search_text": description[:6000],
                "raw": {
                    "id": ident,
                    "requisitionid": _child_text(job, "requisitionid"),
                    "category": category,
                    "region": _child_text(job, "region"),
                    "company_id": company_id,
                },
            }
        )
    return found


def paylocity_board_url(board: dict) -> str:
    host = _blank(board.get("host"))
    guid = _blank(board.get("guid"))
    slug = _blank(board.get("slug"))
    return f"https://{host}/recruiting/jobs/All/{quote(guid, safe='')}/{quote(slug, safe='')}"


def paylocity_job_url(host: str, slug: str, job_id) -> str:
    return f"https://{host}/Recruiting/Jobs/Details/{quote(str(job_id), safe='')}/{quote(slug, safe='')}"


def jobs_from_paylocity(html_text: str, *, host: str, slug: str, company: str = "") -> list[dict]:
    payload = _page_data(html_text)
    company_name = _blank(company) or slug.replace("-", " ").title() or "Unknown"
    found = []
    seen = set()
    for row in payload.get("Jobs") or []:
        if not isinstance(row, dict) or row.get("IsInternal") is True:
            continue
        title = _blank(row.get("JobTitle"))
        ident = _blank(row.get("JobId"))
        if not title or not ident or ident in seen:
            continue
        seen.add(ident)
        loc = row.get("JobLocation") if isinstance(row.get("JobLocation"), dict) else {}
        city = _blank(loc.get("City"))
        state = _blank(loc.get("State"))
        country = _blank(loc.get("Country"))
        label = _blank(row.get("LocationName"))
        if not label:
            label = ", ".join(part for part in (city, state) if part)
        if country.upper() in _US_COUNTRY and "united states" not in label.lower():
            label = f"{label}, United States" if label else "United States"
        elif country and country.upper() not in _US_COUNTRY and country.lower() not in label.lower():
            label = f"{label}, {country}" if label else country
        if row.get("IsRemote") and label and "remote" not in label.lower():
            label = f"Remote, {label}"
        department = _blank(row.get("HiringDepartment"))
        found.append(
            {
                "id": f"paylocity-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(department),
                "location": label,
                "platform": "Paylocity",
                "url": paylocity_job_url(host, slug, ident),
                "posted_at": _blank(row.get("PublishedDate")),
                "job_type": "",
                "search_text": _blank(row.get("Description")),
                "raw": {
                    "JobId": ident,
                    "LocationName": _blank(row.get("LocationName")),
                    "IsRemote": bool(row.get("IsRemote")),
                    "HiringDepartment": department,
                    "slug": slug,
                },
            }
        )
    return found


def _page_data(html_text: str) -> dict:
    marker = "window.pageData = "
    start = (html_text or "").find(marker)
    if start < 0:
        return {}
    try:
        data, _ = json.JSONDecoder().raw_decode(html_text[start + len(marker) :].lstrip())
    except json.JSONDecodeError as exc:
        log.warning("Paylocity pageData could not be parsed: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def zoho_jobs_url(host: str, page_name: str) -> str:
    return (
        f"https://{host}/recruit/v2/public/Job_Openings?"
        + urlencode({"pagename": page_name})
    )


def jobs_from_zoho(payload, *, host: str, company: str = "") -> list[dict]:
    if not isinstance(payload, dict):
        return []
    company_name = _blank(company) or "Unknown"
    found = []
    for row in payload.get("data") or []:
        if not isinstance(row, dict):
            continue
        if row.get("Publish") is False:
            continue
        title = _blank(row.get("Posting_Title") or row.get("Job_Opening_Name"))
        ident = _blank(row.get("id"))
        url = _https(row.get("$url"))
        if not title or not ident:
            continue
        if not url:
            url = f"https://{host}/jobs/Careers/{quote(ident, safe='')}"
        remote = _blank(row.get("Remote_Job")).lower() in {"yes", "true", "1"} or row.get("Remote_Job") is True
        location = _us_label(
            _blank(row.get("City")),
            _blank(row.get("State")),
            _blank(row.get("Country1") or row.get("Country")),
            remote=remote,
        )
        found.append(
            {
                "id": f"zoho-{host}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(row.get("Job_Type")),
                "location": location,
                "platform": "Zoho Recruit",
                "url": url,
                "posted_at": _blank(row.get("Date_Opened")),
                "job_type": _blank(row.get("Job_Type")),
                "search_text": _blank(row.get("Job_Description")),
                "raw": {"id": ident, "host": host, "remote": remote},
            }
        )
    return found
