import asyncio
import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode

import scrapy

from jobscraper.agent_reach import (
    DICE_HEADERS,
    JINA_HEADERS,
    dice_description_from_html,
    dice_detail_url,
    dice_search_url,
    linkedin_board_from_html,
    linkedin_description_from_html,
    smartrecruiters_description,
    yc_description_from_html,
    hn_comments_url,
    hn_latest_thread_url,
    is_antibot,
    linkedin_search_url,
    parse_dice_search_html,
    parse_hn_comment,
    parse_linkedin_markdown,
    parse_yc_markdown,
    bamboohr_description,
    bamboohr_detail_url,
    posting_paragraph,
    workday_description,
    workday_detail_url,
    yc_jobs_url,
)
from jobscraper.aggregator_source import KEYED_PLATFORMS
from jobscraper.aggregator_source import scrape as scrape_aggregators
from jobscraper.ats_boards import (
    ATS_USER_AGENT,
    JOIN_GRAPHQL_URL,
    gem_jobs_url,
    homerun_feed_url,
    join_company_from_html,
    join_company_url,
    join_jobs_body,
    join_page_count,
    jobs_from_gem,
    jobs_from_homerun_xml,
    jobs_from_join,
    jobs_from_rippling,
    rippling_jobs_url,
    rippling_page_count,
)
from jobscraper.boards import (
    ASHBY_BOARDS,
    BAMBOOHR_BOARDS,
    BREEZY_BOARDS,
    DOVER_SLUGS,
    GEM_BOARDS,
    GREENHOUSE_BOARDS,
    HIREHIVE_BOARDS,
    HOMERUN_BOARDS,
    JAZZHR_SLUGS,
    JOBVITE_BOARDS,
    JOIN_BOARDS,
    LEVER_COMPANIES,
    MANATAL_BOARDS,
    PAYLOCITY_BOARDS,
    PERSONIO_BOARDS,
    PINPOINT_BOARDS,
    RECRUITEE_COMPANIES,
    REMOTECO_FEED,
    RIPPLING_BOARDS,
    SMARTRECRUITERS_COMPANIES,
    TEAMTAILOR_BOARDS,
    WORKABLE_ACCOUNTS,
    WORKDAY_BOARDS,
    WWR_FEEDS,
    ZOHO_BOARDS,
)
from jobscraper.feed_sources import (
    dover_jobs_url,
    dover_slug_url,
    jobs_from_dover,
    jobs_from_opentrain,
    opentrain_api_url,
    opentrain_feed_url,
    scrape as scrape_bulk,
)
from jobscraper.items import JobItem
from jobscraper.job_fields import infer_listing_fields
from jobscraper.salary import salary_bounds
from jobscraper.jobspy_source import scrape as scrape_jobspy
from jobscraper.jobspy_source import sites_for_platform
from jobscraper.locations import muse_location, normalize_scraped_location, parse_state
from jobscraper.open_sources import (
    STARTUP_JOB_FEEDS,
    dailyremote_has_next,
    dailyremote_page_url,
    fourdayweek_has_next,
    fourdayweek_jobs_url,
    hirehive_has_next,
    hirehive_jobs_url,
    jobs_from_dailyremote,
    jobs_from_fourdayweek,
    jobs_from_hirehive,
    jobs_from_jobvite_xml,
    jobs_from_manatal,
    jobs_from_paylocity,
    jobs_from_startup_rss,
    jobs_from_zoho,
    jobvite_feed_url,
    manatal_has_next,
    manatal_jobs_url,
    paylocity_board_url,
    zoho_jobs_url,
)

PAGE_SAFETY = 5000
LINKEDIN_PAGE_SIZE = 10
SMARTRECRUITERS_PAGE_SIZE = 100
HIMALAYAS_PAGE_SIZE = 20

HTML_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
SYNONYMS = {
    "developer": ("developer", "engineer", "dev"),
    "engineer": ("engineer", "developer", "dev"),
    "frontend": ("frontend", "front end"),
    "backend": ("backend", "back end"),
    "fullstack": ("fullstack", "full stack"),
}


def _source_json(value) -> str:
    """Scrape fields that are not already our job columns, saved in jobs.raw_description."""
    from jobscraper.db import source_extras_json

    return source_extras_json(value)


def _feed_item_raw(item) -> dict:
    """Every element on an RSS item, including fields we do not map onto the jobs API."""
    raw = {}
    for child in item.xpath("./*"):
        name = (child.xpath("name()").get() or "").split(":")[-1].strip()
        if not name:
            continue
        text = " ".join(part.strip() for part in child.xpath(".//text()").getall() if part.strip())
        if text:
            raw[name] = text
    return raw


def strip_html(value) -> str:
    text = HTML_RE.sub(" ", str(value or ""))
    return WS_RE.sub(" ", text).strip()


def normalize_text(value) -> str:
    return NON_ALNUM_RE.sub(" ", str(value or "").lower()).strip()


def _token_in_blob(word: str, blob: str) -> bool:
    padded = f" {blob} "
    for alt in SYNONYMS.get(word, (word,)):
        if f" {normalize_text(alt)} " in padded:
            return True
    return False


def matches_keywords(keywords, *parts) -> bool:
    """True if no keywords, or if ANY keyword appears (OR)."""
    if not keywords:
        return True
    blob = normalize_text(" ".join(str(part or "") for part in parts))
    for keyword in keywords:
        kw = normalize_text(keyword)
        if not kw:
            continue
        if kw in blob:
            return True
        words = kw.split()
        if words and all(_token_in_blob(word, blob) for word in words):
            return True
    return False


def days_ago(value) -> int:
    if value is None or value == "":
        return 0
    posted = None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            posted = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return 0
    else:
        cleaned = str(value).strip()
        lower = cleaned.lower()
        if "today" in lower:
            return 0
        if "yesterday" in lower:
            return 1
        relative = re.search(r"(\d+)\+?\s*days?\s+ago", lower)
        if relative:
            return int(relative.group(1))
        cleaned = cleaned.replace(" UTC", "+00:00").replace("Z", "+00:00")
        if re.match(r"\d{4}-\d{2}-\d{2} \d{2}:", cleaned):
            cleaned = cleaned.replace(" ", "T", 1)
        try:
            posted = datetime.fromisoformat(cleaned)
        except ValueError:
            try:
                posted = parsedate_to_datetime(cleaned)
            except (TypeError, ValueError, OverflowError):
                return 0
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - posted).days)


def as_list(value):
    if not value:
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]


def split_company_title(raw: str) -> tuple[str, str]:
    text = (raw or "").strip()
    if ": " in text:
        company, title = text.split(": ", 1)
        return company.strip() or "Unknown", title.strip() or text
    return "Unknown", text


MUSE_CATEGORIES = (
    "Software Engineering",
    "Engineering",
    "Data Science",
    "IT",
    "Design",
    "UX",
    "Product",
    "Marketing",
    "Sales",
    "Customer Service",
    "Account Management",
    "HR",
    "Recruiting",
    "Finance",
    "Accounting",
    "Project Management",
    "Operations",
    "Legal",
    "Writing",
    "Education",
    "Data and Analytics",
    "Science and Biotech",
    "Healthcare",
    "Nursing",
    "Administrative",
)

# Used for LinkedIn/Dice when no keyword filter is set (all fields).
DEFAULT_SEARCH_QUERIES = (
    "software engineer",
    "data analyst",
    "product manager",
    "marketing manager",
    "sales representative",
    "registered nurse",
    "accountant",
    "human resources",
    "customer service",
    "project manager",
    "graphic designer",
    "operations manager",
    "teacher",
    "legal assistant",
    "warehouse associate",
)


class JobsSpider(scrapy.Spider):
    """Public job APIs + company ATS boards, filtered by keyword."""

    name = "jobs"

    def __init__(self, keywords="", location="All", city="", platform="All", *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.keywords = [k.strip().lower() for k in keywords.split(",") if k.strip()]
        self.location = location or "All"
        self.city = city or ""
        self.platform = platform or "All"

    def _search_queries(self) -> list[str]:
        if self.keywords:
            return list(self.keywords)
        return list(DEFAULT_SEARCH_QUERIES)

    def _search_query(self) -> str:
        return " ".join(self.keywords) if self.keywords else "software engineer"

    def _search_location(self) -> str:
        hint = muse_location(self.city, self.location)
        if self.location in ("All", "", None) or hint in ("", "Remote"):
            return "United States"
        if "united states" in hint.lower():
            return hint
        return f"{hint}, United States"

    def _jina_request(self, url, callback):
        return scrapy.Request(
            url,
            callback=callback,
            errback=self.errback,
            headers=JINA_HEADERS,
            meta={"download_timeout": 40},
        )

    def _muse_request(self, category, page, city_or_state, headers):
        params = {"page": str(page), "descending": "true", "category": category}
        if city_or_state and city_or_state != "Remote":
            params["location"] = city_or_state
        return scrapy.Request(
            f"https://www.themuse.com/api/public/jobs?{urlencode(params)}",
            callback=self.parse_muse,
            errback=self.errback,
            headers=headers,
            cb_kwargs={"category": category, "page": page, "location": city_or_state},
        )

    def _himalayas_request(self, cursor, headers):
        query = f"limit={HIMALAYAS_PAGE_SIZE}"
        if cursor:
            query += f"&cursor={quote(str(cursor), safe='')}"
        return scrapy.Request(
            f"https://himalayas.app/jobs/api?{query}",
            callback=self.parse_himalayas,
            errback=self.errback,
            headers=headers,
            cb_kwargs={"cursor": cursor or ""},
        )

    def _smartrecruiters_request(self, company, offset, headers):
        query = urlencode({"limit": SMARTRECRUITERS_PAGE_SIZE, "offset": offset})
        return scrapy.Request(
            f"https://api.smartrecruiters.com/v1/companies/{company}/postings?{query}",
            callback=self.parse_smartrecruiters,
            errback=self.errback,
            headers=headers,
            cb_kwargs={"company": company, "offset": offset},
        )

    def _linkedin_search_request(self, query, location, remote, start):
        request = self._jina_request(linkedin_search_url(query, location, remote, start), self.parse_linkedin)
        request.cb_kwargs.update(
            {"query": query, "location": location, "remote": remote, "start": start}
        )
        return request

    def _dice_search_request(self, query, location, page):
        return scrapy.Request(
            dice_search_url(query, location, page),
            callback=self.parse_dice,
            errback=self.errback,
            headers=DICE_HEADERS,
            meta={"download_timeout": 40},
            cb_kwargs={"query": query, "location": location, "page": page},
        )

    def _workday_request(self, board, offset, first_id=""):
        body = json.dumps(
            {
                "appliedFacets": {},
                "limit": 20,
                "offset": offset,
                "searchText": "",
            }
        )
        host = board["host"]
        tenant = board["tenant"]
        site = board["site"]
        return scrapy.Request(
            f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
            method="POST",
            body=body,
            callback=self.parse_workday,
            errback=self.errback,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": f"https://{host}/{site}",
            },
            cb_kwargs={"board": board, "offset": offset, "first_id": first_id},
            dont_filter=True,
        )

    def _wanted(self, selected, name):
        if selected not in ("All", name):
            return False
        from jobscraper.sources import is_platform_active

        if is_platform_active(name):
            return True
        self.logger.info("Skipping inactive source %s", name)
        return False

    def _json(self, response):
        try:
            return response.json()
        except ValueError:
            self.logger.warning("Non-JSON response from %s", response.url)
            return {}

    async def start(self):
        headers = {"Accept": "application/json"}
        rss_headers = {"Accept": "application/rss+xml, application/xml, text/xml"}
        selected = self.platform
        city_or_state = muse_location(self.city, self.location)

        if self._wanted(selected, "RemoteOK"):
            yield scrapy.Request(
                "https://remoteok.com/api",
                callback=self.parse_remoteok,
                errback=self.errback,
                headers=headers,
            )

        if self._wanted(selected, "Remotive"):
            yield scrapy.Request(
                "https://remotive.com/api/remote-jobs",
                callback=self.parse_remotive,
                errback=self.errback,
                headers=headers,
            )

        if self._wanted(selected, "Jobicy"):
            yield scrapy.Request(
                "https://jobicy.com/api/v2/remote-jobs?count=200",
                callback=self.parse_jobicy,
                errback=self.errback,
                headers=headers,
            )

        if self._wanted(selected, "The Muse"):
            for category in MUSE_CATEGORIES:
                yield self._muse_request(category, 0, city_or_state, headers)

        if self._wanted(selected, "Arbeitnow"):
            yield scrapy.Request(
                "https://www.arbeitnow.com/api/job-board-api?page=1",
                callback=self.parse_arbeitnow,
                errback=self.errback,
                headers=headers,
                cb_kwargs={"page": 1},
            )

        if self._wanted(selected, "Himalayas"):
            yield self._himalayas_request("", headers)

        if self._wanted(selected, "We Work Remotely"):
            for feed in WWR_FEEDS:
                yield scrapy.Request(
                    feed,
                    callback=self.parse_wwr,
                    errback=self.errback,
                    headers=rss_headers,
                )

        if self._wanted(selected, "Remote.co"):
            yield scrapy.Request(
                REMOTECO_FEED,
                callback=self.parse_remoteco,
                errback=self.errback,
                headers=rss_headers,
            )

        if self._wanted(selected, "Working Nomads"):
            yield scrapy.Request(
                "https://www.workingnomads.com/api/exposed_jobs/",
                callback=self.parse_workingnomads,
                errback=self.errback,
                headers=headers,
            )

        if self._wanted(selected, "Dover"):
            for slug in DOVER_SLUGS:
                yield scrapy.Request(
                    dover_slug_url(slug),
                    callback=self.parse_dover_slug,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"slug": slug},
                )

        if self._wanted(selected, "OpenTrain"):
            yield scrapy.Request(
                opentrain_feed_url(),
                callback=self.parse_opentrain,
                errback=self.errback_opentrain,
                headers=headers,
                meta={"download_timeout": 90},
            )

        if self._wanted(selected, "Greenhouse"):
            for board in GREENHOUSE_BOARDS:
                yield scrapy.Request(
                    f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
                    callback=self.parse_greenhouse,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "Lever"):
            for company in LEVER_COMPANIES:
                yield scrapy.Request(
                    f"https://api.lever.co/v0/postings/{company}?mode=json",
                    callback=self.parse_lever,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": company},
                )

        if self._wanted(selected, "Ashby"):
            for board in ASHBY_BOARDS:
                yield scrapy.Request(
                    f"https://api.ashbyhq.com/posting-api/job-board/{board}",
                    callback=self.parse_ashby,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "SmartRecruiters"):
            for company in SMARTRECRUITERS_COMPANIES:
                yield self._smartrecruiters_request(company, 0, headers)

        if self._wanted(selected, "Workable"):
            for account in WORKABLE_ACCOUNTS:
                yield scrapy.Request(
                    f"https://apply.workable.com/api/v1/widget/accounts/{account}",
                    callback=self.parse_workable,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": account},
                )

        if self._wanted(selected, "Workday"):
            for board in WORKDAY_BOARDS:
                yield self._workday_request(board, 0)

        if self._wanted(selected, "BambooHR"):
            for board in BAMBOOHR_BOARDS:
                yield scrapy.Request(
                    f"https://{board}.bamboohr.com/careers/list",
                    callback=self.parse_bamboohr,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "Recruitee"):
            for company in RECRUITEE_COMPANIES:
                yield scrapy.Request(
                    f"https://{company}.recruitee.com/api/offers/",
                    callback=self.parse_recruitee,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": company},
                )

        if self._wanted(selected, "Breezy HR"):
            for board in BREEZY_BOARDS:
                yield scrapy.Request(
                    f"https://{board}.breezy.hr/json",
                    callback=self.parse_breezy,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "Personio"):
            xml_headers = {"Accept": "application/xml, text/xml, */*"}
            for board in PERSONIO_BOARDS:
                yield scrapy.Request(
                    f"https://{board}.jobs.personio.de/xml?language=en",
                    callback=self.parse_personio,
                    errback=self.errback,
                    headers=xml_headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "JazzHR"):
            # Widget URL is embed JS; same slug has a structured no-auth XML export.
            xml_headers = {"Accept": "application/xml, text/xml, */*"}
            for slug in JAZZHR_SLUGS:
                yield scrapy.Request(
                    f"https://app.jazz.co/feeds/export/jobs/{slug}",
                    callback=self.parse_jazzhr,
                    errback=self.errback,
                    headers=xml_headers,
                    cb_kwargs={"slug": slug},
                )

        if self._wanted(selected, "Homerun"):
            atom_headers = {
                "Accept": "application/atom+xml, application/xml, text/xml",
                "User-Agent": ATS_USER_AGENT,
            }
            for board in HOMERUN_BOARDS:
                yield scrapy.Request(
                    homerun_feed_url(board["slug"]),
                    callback=self.parse_homerun,
                    errback=self.errback,
                    headers=atom_headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"]},
                )

        if self._wanted(selected, "Rippling"):
            for board in RIPPLING_BOARDS:
                yield scrapy.Request(
                    rippling_jobs_url(board["slug"]),
                    callback=self.parse_rippling,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"], "page": 0},
                )

        if self._wanted(selected, "Gem"):
            for board in GEM_BOARDS:
                yield scrapy.Request(
                    gem_jobs_url(board["slug"]),
                    callback=self.parse_gem,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"]},
                )

        if self._wanted(selected, "Join.com"):
            html_headers = {
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": ATS_USER_AGENT,
            }
            for board in JOIN_BOARDS:
                yield scrapy.Request(
                    join_company_url(board["slug"]),
                    callback=self.parse_join_company,
                    errback=self.errback,
                    headers=html_headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"]},
                )

        if self._wanted(selected, "Pinpoint"):
            for board in PINPOINT_BOARDS:
                yield scrapy.Request(
                    f"https://{board}.pinpointhq.com/postings.json",
                    callback=self.parse_pinpoint,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"company": board},
                )

        if self._wanted(selected, "Teamtailor"):
            for host in TEAMTAILOR_BOARDS:
                yield scrapy.Request(
                    f"https://{host}/jobs.json",
                    callback=self.parse_teamtailor,
                    errback=self.errback,
                    headers=headers,
                    cb_kwargs={"host": host, "company": host.split(".")[0]},
                )

        board_headers = {"Accept": "application/json", "User-Agent": ATS_USER_AGENT}
        html_headers = {
            "Accept": "text/html,application/xhtml+xml",
            "User-Agent": ATS_USER_AGENT,
        }
        if self._wanted(selected, "4 Day Week"):
            query = " ".join(self.keywords)
            yield scrapy.Request(
                fourdayweek_jobs_url(1, query),
                callback=self.parse_fourdayweek,
                errback=self.errback,
                headers=board_headers,
                cb_kwargs={"page": 1, "query": query},
            )

        if self._wanted(selected, "Startup Jobs"):
            for feed in STARTUP_JOB_FEEDS:
                yield scrapy.Request(
                    feed,
                    callback=self.parse_startup_jobs,
                    errback=self.errback,
                    headers=rss_headers,
                )

        if self._wanted(selected, "DailyRemote"):
            yield scrapy.Request(
                dailyremote_page_url(1),
                callback=self.parse_dailyremote,
                errback=self.errback,
                headers=html_headers,
                cb_kwargs={"page": 1},
            )

        if self._wanted(selected, "Manatal"):
            for board in MANATAL_BOARDS:
                yield scrapy.Request(
                    manatal_jobs_url(board["slug"], 1),
                    callback=self.parse_manatal,
                    errback=self.errback,
                    headers=board_headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"], "page": 1},
                )

        if self._wanted(selected, "HireHive"):
            for board in HIREHIVE_BOARDS:
                yield scrapy.Request(
                    hirehive_jobs_url(board["slug"], 1),
                    callback=self.parse_hirehive,
                    errback=self.errback,
                    headers=board_headers,
                    cb_kwargs={"slug": board["slug"], "company": board["company"], "page": 1},
                )

        if self._wanted(selected, "Jobvite"):
            for board in JOBVITE_BOARDS:
                yield scrapy.Request(
                    jobvite_feed_url(board["company_id"]),
                    callback=self.parse_jobvite,
                    errback=self.errback,
                    headers={"Accept": "application/xml, text/xml", "User-Agent": ATS_USER_AGENT},
                    meta={"download_timeout": 120},
                    cb_kwargs={"company_id": board["company_id"], "company": board["company"]},
                )

        if self._wanted(selected, "Paylocity"):
            for board in PAYLOCITY_BOARDS:
                yield scrapy.Request(
                    paylocity_board_url(board),
                    callback=self.parse_paylocity,
                    errback=self.errback,
                    headers=html_headers,
                    cb_kwargs={
                        "host": board["host"],
                        "slug": board["slug"],
                        "company": board["company"],
                    },
                )

        if self._wanted(selected, "Zoho Recruit"):
            for board in ZOHO_BOARDS:
                yield scrapy.Request(
                    zoho_jobs_url(board["host"], board["page"]),
                    callback=self.parse_zoho,
                    errback=self.errback,
                    headers=board_headers,
                    cb_kwargs={"host": board["host"], "company": board["company"]},
                )

        queries = self._search_queries()
        where = self._search_location()
        remote = self.location == "Remote"

        if self._wanted(selected, "LinkedIn"):
            for query in queries:
                yield self._linkedin_search_request(query, where, remote, 0)

        if self._wanted(selected, "Dice"):
            for query in queries:
                yield self._dice_search_request(query, where, 1)

        if self._wanted(selected, "Y Combinator"):
            yield self._jina_request(yc_jobs_url(), self.parse_yc)

        if self._wanted(selected, "Hacker News"):
            yield scrapy.Request(
                hn_latest_thread_url(),
                callback=self.parse_hn_thread,
                errback=self.errback,
                headers=headers,
            )

        jobspy_sites = sites_for_platform(selected)
        if jobspy_sites:
            try:
                rows = await asyncio.to_thread(
                    scrape_jobspy,
                    queries,
                    where,
                    jobspy_sites,
                    is_remote=remote,
                    results_wanted=10000,
                    max_terms=None,
                )
            except Exception:
                self.logger.exception("JobSpy scrape failed")
                rows = []
            self.logger.info("JobSpy returned %s jobs from %s", len(rows), ", ".join(jobspy_sites))
            for row in rows:
                location = row.get("location") or ""
                for item in self._emit(
                    id=row["id"],
                    title=row["title"],
                    company=row["company"],
                    skills=row.get("skills") or [],
                    state=parse_state(location),
                    location=location,
                    platform=row["platform"],
                    daysAgo=days_ago(row.get("posted_at")),
                    url=row["url"],
                    posted_at=row.get("posted_at") or "",
                    job_type=row.get("job_type"),
                    search_text=row.get("search_text") or "",
                    raw=row.get("raw"),
                ):
                    yield item

        if selected in ("All", *KEYED_PLATFORMS):
            try:
                agg_rows = await asyncio.to_thread(
                    scrape_aggregators,
                    selected,
                    queries,
                    where,
                    is_remote=remote,
                )
            except Exception:
                self.logger.exception("Aggregator scrape failed")
                agg_rows = []
            for row in agg_rows:
                for item in self._emit_mapped(row):
                    yield item

        if selected in ("All", "JobDataPool", "Techmap"):
            try:
                bulk_rows = await asyncio.to_thread(
                    scrape_bulk,
                    selected,
                    self.keywords,
                    is_remote=remote,
                )
            except Exception:
                self.logger.exception("JobDataPool/Techmap scrape failed")
                bulk_rows = []
            self.logger.info("JobDataPool/Techmap returned %s jobs", len(bulk_rows))
            for row in bulk_rows:
                for item in self._emit_mapped(row):
                    yield item

    def errback(self, failure):
        self.logger.warning("Source request failed: %s", failure.value)

    def errback_opentrain(self, failure):
        self.logger.warning("OpenTrain feed failed: %s", failure.value)
        return scrapy.Request(
            opentrain_api_url(),
            callback=self.parse_opentrain,
            errback=self.errback,
            headers={"Accept": "application/json"},
            meta={"download_timeout": 40, "opentrain_api": True, "page": 1},
        )

    def _emit_mapped(self, job: dict):
        if not job or not job.get("title") or not job.get("url"):
            return
        location = job.get("location") or ""
        yield from self._emit(
            id=str(job.get("id") or job["url"])[:255],
            title=job["title"],
            company=job.get("company") or "Unknown",
            skills=job.get("skills") or [],
            state=parse_state(location),
            location=location,
            platform=job.get("platform") or "",
            daysAgo=days_ago(job.get("posted_at")),
            url=job["url"],
            posted_at=job.get("posted_at") or "",
            job_type=job.get("job_type") or "",
            search_text=job.get("search_text") or "",
            raw=job.get("raw"),
        )

    def _matches(self, title, company, location, skills, extra=""):
        return matches_keywords(
            self.keywords,
            title,
            company,
            location,
            " ".join(skills or []),
            strip_html(extra),
        )

    def _emit(self, **fields):
        raw = fields.pop("raw", None)
        extra = fields.pop("search_text", "")
        if not self._matches(
            fields.get("title"),
            fields.get("company"),
            fields.get("location"),
            fields.get("skills") or [],
            extra,
        ):
            return
        kept = normalize_scraped_location(
            fields.get("state") or "",
            fields.get("location") or "",
            fields.get("platform") or "",
            extra,
        )
        if not kept:
            return
        fields["state"], fields["location"] = kept
        item = JobItem()
        for key, value in fields.items():
            item[key] = value
        description = strip_html(extra)
        if description:
            item["description"] = description
        item["raw_description"] = _source_json(raw)
        inferred = infer_listing_fields(
            title=fields.get("title") or "",
            location=fields.get("location") or "",
            state=fields.get("state") or "",
            description=description,
            job_type=fields.get("job_type") or "",
        )
        for key, value in inferred.items():
            item[key] = value
        salary_min, salary_max = salary_bounds(
            {
                "title": fields.get("title") or "",
                "description": description,
                "search_text": extra,
                "raw": raw,
            }
        )
        item["salaryMin"] = salary_min
        item["salaryMax"] = salary_max
        yield item

    def parse_remoteok(self, response):
        payload = self._json(response)
        rows = payload if isinstance(payload, list) else []
        for row in rows:
            if not isinstance(row, dict) or not row.get("position"):
                continue
            location = row.get("location") or "Remote"
            posted = row.get("date") or ""
            yield from self._emit(
                id=f"remoteok-{row.get('id')}",
                title=row.get("position"),
                company=row.get("company") or "Unknown",
                skills=as_list(row.get("tags"))[:8],
                state=parse_state(location),
                location=location or "Remote",
                platform="RemoteOK",
                daysAgo=days_ago(posted),
                url=row.get("url") or row.get("apply_url") or "",
                posted_at=str(posted),
                search_text=row.get("description") or "",
                raw=row,
            )

    def parse_remotive(self, response):
        payload = self._json(response)
        for row in payload.get("jobs") or []:
            location = row.get("candidate_required_location") or "Remote"
            posted = row.get("publication_date") or ""
            yield from self._emit(
                id=f"remotive-{row.get('id')}",
                title=row.get("title"),
                company=(row.get("company_name") or "Unknown").strip(),
                skills=as_list(row.get("tags"))[:8],
                state=parse_state(location),
                location=location,
                platform="Remotive",
                daysAgo=days_ago(posted),
                url=row.get("url") or "",
                posted_at=str(posted),
                job_type=row.get("job_type"),
                search_text=row.get("description") or "",
                raw=row,
            )

    def parse_jobicy(self, response):
        payload = self._json(response)
        for row in payload.get("jobs") or []:
            location = row.get("jobGeo") or "Remote"
            posted = row.get("pubDate") or ""
            skills = as_list(row.get("jobIndustry")) + as_list(row.get("jobType"))
            yield from self._emit(
                id=f"jobicy-{row.get('id')}",
                title=row.get("jobTitle"),
                company=row.get("companyName") or "Unknown",
                skills=skills[:8],
                state=parse_state(location),
                location=location,
                platform="Jobicy",
                daysAgo=days_ago(posted),
                url=row.get("url") or "",
                posted_at=str(posted),
                job_type=row.get("jobType"),
                search_text=row.get("jobDescription") or row.get("jobExcerpt") or "",
                raw=row,
            )

    def parse_muse(self, response, category="", page=0, location=""):
        payload = self._json(response)
        results = payload.get("results") or []
        for row in results:
            locations = row.get("locations") or []
            location = ", ".join(loc.get("name", "") for loc in locations if loc.get("name")) or "Remote"
            posted = row.get("publication_date") or ""
            skills = as_list([c.get("name") for c in row.get("categories") or []])
            skills += as_list([t.get("name") for t in row.get("tags") or []])
            company = (row.get("company") or {}).get("name") or "Unknown"
            url = (row.get("refs") or {}).get("landing_page") or ""
            yield from self._emit(
                id=f"muse-{row.get('id')}",
                title=row.get("name"),
                company=company,
                skills=skills[:8],
                state=parse_state(location),
                location=location,
                platform="The Muse",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=str(posted),
                search_text=row.get("contents") or "",
                raw=row,
            )
        try:
            page_count = int(payload.get("page_count") or 0)
        except (TypeError, ValueError):
            page_count = 0
        next_page = int(page) + 1
        if results and next_page < PAGE_SAFETY and (page_count <= 0 or next_page < page_count):
            yield self._muse_request(category, next_page, location, {"Accept": "application/json"})

    def parse_arbeitnow(self, response, page=1):
        payload = self._json(response)
        rows = payload.get("data") or []
        for row in rows:
            location = row.get("location") or ("Remote" if row.get("remote") else "")
            if row.get("remote") and "remote" not in location.lower():
                location = f"{location}, Remote" if location else "Remote"
            posted = row.get("created_at") or ""
            yield from self._emit(
                id=f"arbeitnow-{row.get('slug') or row.get('url')}",
                title=row.get("title"),
                company=row.get("company_name") or "Unknown",
                skills=as_list(row.get("tags"))[:8],
                state=parse_state(location),
                location=location or "Remote",
                platform="Arbeitnow",
                daysAgo=days_ago(posted),
                url=row.get("url") or "",
                posted_at=str(posted),
                job_type=" ".join(as_list(row.get("job_types"))),
                search_text=row.get("description") or "",
                raw=row,
            )
        next_url = ""
        links = payload.get("links") if isinstance(payload, dict) else None
        if isinstance(links, dict):
            next_url = str(links.get("next") or "").strip()
        next_page = int(page) + 1
        if rows and next_page < PAGE_SAFETY:
            yield scrapy.Request(
                next_url or f"https://www.arbeitnow.com/api/job-board-api?page={next_page}",
                callback=self.parse_arbeitnow,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={"page": next_page},
            )

    def parse_himalayas(self, response, cursor=""):
        payload = self._json(response)
        rows = payload.get("jobs") or []
        for row in rows:
            location = ", ".join(as_list(row.get("locationRestrictions"))) or "Remote"
            posted = row.get("pubDate") or ""
            yield from self._emit(
                id=f"himalayas-{row.get('guid') or row.get('title')}",
                title=row.get("title"),
                company=row.get("companyName") or "Unknown",
                skills=as_list(row.get("categories"))[:8],
                state=parse_state(location),
                location=location,
                platform="Himalayas",
                daysAgo=days_ago(posted),
                url=row.get("applicationLink") or row.get("guid") or "",
                posted_at=str(posted),
                job_type=row.get("employmentType"),
                search_text=f"{row.get('excerpt') or ''} {row.get('description') or ''}",
                raw=row,
            )
        next_cursor = str(payload.get("nextCursor") or "").strip() if isinstance(payload, dict) else ""
        page = int(response.meta.get("him_page") or 1)
        if rows and next_cursor and next_cursor != cursor and page < PAGE_SAFETY * 4:
            request = self._himalayas_request(next_cursor, {"Accept": "application/json"})
            request.meta["him_page"] = page + 1
            yield request

    def parse_wwr(self, response):
        for item in response.xpath("//item"):
            raw_title = " ".join(item.xpath("title//text()").getall()).strip()
            company, title = split_company_title(raw_title)
            link = " ".join(item.xpath("link//text()").getall()).strip()
            desc = strip_html(" ".join(item.xpath("description//text()").getall()))
            posted = " ".join(item.xpath("pubDate//text()").getall()).strip()
            location = "Remote"
            hay = f"{title} {desc}".lower()
            if "united states" in hay or "usa" in hay or "u.s." in hay:
                location = "Remote, United States"
            yield from self._emit(
                id=f"wwr-{link or title}",
                title=title,
                company=company,
                skills=[],
                state=parse_state(location),
                location=location,
                platform="We Work Remotely",
                daysAgo=days_ago(posted),
                url=link,
                posted_at=posted,
                search_text=desc,
                raw=_feed_item_raw(item),
            )

    def parse_remoteco(self, response):
        for item in response.xpath("//item"):
            raw_title = " ".join(item.xpath("title//text()").getall()).strip()
            company, title = split_company_title(raw_title)
            if title == raw_title:
                title = raw_title
            link = " ".join(item.xpath("link//text()").getall()).strip()
            desc = strip_html(" ".join(item.xpath("description//text()").getall()))
            posted = " ".join(item.xpath("pubDate//text()").getall()).strip()
            location = "Remote"
            yield from self._emit(
                id=f"remoteco-{link or title}",
                title=title,
                company=company,
                skills=[],
                state=parse_state(location),
                location=location,
                platform="Remote.co",
                daysAgo=days_ago(posted),
                url=link,
                posted_at=posted,
                search_text=desc,
                raw=_feed_item_raw(item),
            )

    def parse_dover_slug(self, response, slug=""):
        payload = self._json(response)
        board = str(payload.get("id") or "").strip()
        if not board:
            self.logger.warning("Dover slug %s did not resolve to a board", slug)
            return
        company = str(payload.get("name") or slug).strip() or slug
        yield scrapy.Request(
            dover_jobs_url(board),
            callback=self.parse_dover,
            errback=self.errback,
            headers={"Accept": "application/json"},
            cb_kwargs={"company": company, "slug": slug, "page": 1},
        )

    def parse_dover(self, response, company="", slug="", page=1):
        payload = self._json(response)
        for job in jobs_from_dover(payload, company=company, slug=slug):
            yield from self._emit_mapped(job)
        nxt = payload.get("next") if isinstance(payload, dict) else None
        if nxt and page < PAGE_SAFETY and (payload.get("results") or []):
            yield scrapy.Request(
                response.urljoin(str(nxt)),
                callback=self.parse_dover,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={"company": company, "slug": slug, "page": page + 1},
            )

    def parse_opentrain(self, response):
        payload = self._json(response)
        for job in jobs_from_opentrain(payload):
            yield from self._emit_mapped(job)
        if not response.meta.get("opentrain_api") or not isinstance(payload, dict):
            return
        cursor = payload.get("nextCursor")
        page = int(response.meta.get("page") or 1)
        if cursor and page < PAGE_SAFETY:
            yield scrapy.Request(
                opentrain_api_url(str(cursor)),
                callback=self.parse_opentrain,
                errback=self.errback,
                headers={"Accept": "application/json"},
                meta={"download_timeout": 40, "opentrain_api": True, "page": page + 1},
            )

    def parse_workingnomads(self, response):
        payload = self._json(response)
        rows = payload if isinstance(payload, list) else []
        for row in rows:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            url = str(row.get("url") or "").strip()
            ident_match = re.search(r"/(\d+)/?$", url)
            ident = ident_match.group(1) if ident_match else (url or row.get("title") or "")
            location = row.get("location") or "Remote"
            posted = row.get("pub_date") or ""
            skills = as_list(row.get("tags"))
            category = str(row.get("category_name") or "").strip()
            if category and category not in skills:
                skills = [*skills, category]
            yield from self._emit(
                id=f"workingnomads-{ident}",
                title=row.get("title"),
                company=(row.get("company_name") or "Unknown").strip(),
                skills=skills[:8],
                state=parse_state(location),
                location=location,
                platform="Working Nomads",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=str(posted),
                search_text=row.get("description") or "",
                raw=row,
            )

    def parse_greenhouse(self, response, company=""):
        payload = self._json(response)
        display = company.replace("-", " ").title()
        for row in payload.get("jobs") or []:
            location = ((row.get("location") or {}).get("name")) or "Remote"
            posted = row.get("updated_at") or row.get("first_published") or ""
            yield from self._emit(
                id=f"greenhouse-{company}-{row.get('id')}",
                title=row.get("title"),
                company=display,
                skills=[],
                state=parse_state(location),
                location=location,
                platform="Greenhouse",
                daysAgo=days_ago(posted),
                url=row.get("absolute_url") or "",
                posted_at=str(posted),
                search_text=row.get("content") or "",
                raw=row,
            )

    def parse_lever(self, response, company=""):
        payload = self._json(response)
        rows = payload if isinstance(payload, list) else []
        display = company.replace("-", " ").title()
        for row in rows:
            cats = row.get("categories") or {}
            location = cats.get("location") or cats.get("commitment") or "Remote"
            posted = row.get("createdAt") or ""
            yield from self._emit(
                id=f"lever-{company}-{row.get('id')}",
                title=row.get("text"),
                company=display,
                skills=as_list([cats.get("team"), cats.get("commitment")]),
                state=parse_state(location),
                location=location,
                platform="Lever",
                daysAgo=days_ago(posted),
                url=row.get("hostedUrl") or row.get("applyUrl") or "",
                posted_at=str(posted),
                job_type=cats.get("commitment"),
                search_text=str((row.get("descriptionPlain") or row.get("description") or "")),
                raw=row,
            )

    def parse_ashby(self, response, company=""):
        payload = self._json(response)
        display = company.replace("-", " ").title()
        for row in payload.get("jobs") or []:
            location = row.get("location") or "Remote"
            extras = []
            for loc in row.get("secondaryLocations") or []:
                if isinstance(loc, dict):
                    extras.append(loc.get("location") or "")
                else:
                    extras.append(str(loc))
            extra_text = ", ".join(part for part in extras if part)
            if extra_text:
                location = f"{location}, {extra_text}" if location else extra_text
            if row.get("isRemote") and "remote" not in (location or "").lower():
                location = f"{location}, Remote" if location else "Remote"
            posted = row.get("publishedAt") or row.get("updatedAt") or ""
            dept = row.get("department")
            yield from self._emit(
                id=f"ashby-{company}-{row.get('id')}",
                title=row.get("title"),
                company=display,
                skills=as_list(dept if isinstance(dept, list) else dept),
                state=parse_state(location),
                location=location or "Remote",
                platform="Ashby",
                daysAgo=days_ago(posted),
                url=row.get("jobUrl") or row.get("applyUrl") or "",
                posted_at=str(posted),
                job_type=row.get("employmentType"),
                search_text=row.get("descriptionPlain") or row.get("descriptionHtml") or "",
                raw=row,
            )

    def parse_smartrecruiters(self, response, company="", offset=0):
        payload = self._json(response)
        rows = payload.get("content") or []
        for row in rows:
            loc = row.get("location") or {}
            parts = [loc.get("city") or "", loc.get("region") or "", loc.get("country") or ""]
            location = ", ".join(part for part in parts if part) or "Remote"
            posted = row.get("releasedDate") or row.get("createdOn") or ""
            ident = row.get("id") or row.get("uuid") or ""
            url = row.get("ref") or (f"https://jobs.smartrecruiters.com/{company}/{ident}" if ident else "")
            fn = row.get("function")
            skills = as_list(fn.get("label") if isinstance(fn, dict) else fn)
            if not ident:
                continue
            yield scrapy.Request(
                f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{ident}",
                callback=self.parse_smartrecruiters_detail,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={
                    "job": {
                        "id": f"smartrecruiters-{company}-{ident}",
                        "title": row.get("name"),
                        "company": company,
                        "skills": skills,
                        "location": location,
                        "url": url,
                        "posted_at": str(posted),
                        "raw": row,
                    }
                },
            )
        try:
            total = int(payload.get("totalFound") or 0)
        except (TypeError, ValueError):
            total = 0
        next_offset = int(offset) + SMARTRECRUITERS_PAGE_SIZE
        more = len(rows) >= SMARTRECRUITERS_PAGE_SIZE or (total and next_offset < total)
        if rows and more and next_offset < PAGE_SAFETY * SMARTRECRUITERS_PAGE_SIZE:
            yield self._smartrecruiters_request(company, next_offset, {"Accept": "application/json"})

    def parse_workable(self, response, company=""):
        payload = self._json(response)
        display = company.replace("-", " ").title()
        for row in payload.get("jobs") or []:
            locs = row.get("locations") or row.get("location") or []
            if isinstance(locs, dict):
                location = locs.get("city") or locs.get("country") or "Remote"
            elif isinstance(locs, list):
                names = []
                for loc in locs:
                    if isinstance(loc, dict):
                        names.append(loc.get("city") or loc.get("name") or loc.get("country") or "")
                    else:
                        names.append(str(loc))
                location = ", ".join(name for name in names if name) or "Remote"
            else:
                location = str(locs or "Remote")
            posted = row.get("created_at") or row.get("published_on") or ""
            shortcode = row.get("shortcode") or row.get("id") or ""
            url = row.get("url") or (f"https://apply.workable.com/{company}/j/{shortcode}/" if shortcode else "")
            yield from self._emit(
                id=f"workable-{company}-{shortcode}",
                title=row.get("title"),
                company=display,
                skills=as_list(row.get("department")),
                state=parse_state(location),
                location=location,
                platform="Workable",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=str(posted),
                search_text=row.get("description") or "",
                raw=row,
            )

    def parse_workday(self, response, board=None, offset=0, first_id=""):
        payload = self._json(response)
        rows = payload.get("jobPostings") or []
        if not rows:
            return
        lead = rows[0].get("externalPath") or ""
        if first_id and lead == first_id:
            return
        board = board or {}
        host = board.get("host") or ""
        site = board.get("site") or ""
        company = board.get("company") or host.split(".")[0].title()
        for row in rows:
            path = row.get("externalPath") or ""
            ident = ""
            bullets = row.get("bulletFields") or []
            if bullets:
                ident = str(bullets[0])
            ident = ident or path
            url = f"https://{host}/{site}{path}" if host and site and path else ""
            location = row.get("locationsText") or "Remote"
            remote_type = str(row.get("remoteType") or "")
            if remote_type and "remote" in remote_type.lower() and "remote" not in location.lower():
                location = f"{location} · Remote"
            posted = row.get("postedOn") or ""
            job = {
                "id": f"workday-{company}-{ident}",
                "title": row.get("title"),
                "company": company,
                "skills": as_list(remote_type),
                "state": parse_state(location),
                "location": location,
                "platform": "Workday",
                "daysAgo": days_ago(posted),
                "url": url,
                "posted_at": str(posted),
                "job_type": "",
                "search_text": f"{row.get('title') or ''} {location}",
                "raw": row,
            }
            detail = workday_detail_url(url)
            if not detail:
                yield from self._emit_listing(job)
                continue
            yield scrapy.Request(
                detail,
                callback=self.parse_workday_detail,
                errback=self.errback_keep_listing,
                headers={
                    "Accept": "application/json",
                    "Referer": f"https://{host}/{site}" if host and site else "",
                },
                cb_kwargs={"job": job},
                meta={"download_timeout": 25},
            )
        if len(rows) >= 20 and offset + 20 < PAGE_SAFETY * 20:
            yield self._workday_request(board, offset + 20, first_id or lead)

    def parse_bamboohr(self, response, company=""):
        payload = self._json(response)
        if isinstance(payload, list):
            rows = payload
        else:
            rows = payload.get("result") or payload.get("jobs") or []
        display = company.replace("-", " ").title()
        for row in rows:
            if not isinstance(row, dict):
                continue
            loc = row.get("location") or {}
            ats = row.get("atsLocation") or {}
            if not isinstance(loc, dict):
                loc = {}
            if not isinstance(ats, dict):
                ats = {}
            parts = [
                loc.get("city") or ats.get("city") or "",
                loc.get("state") or ats.get("state") or ats.get("province") or "",
                ats.get("country") or loc.get("country") or "",
            ]
            location = ", ".join(part for part in parts if part)
            if row.get("isRemote") or str(row.get("locationType") or "") in {"1", "Remote", "remote"}:
                location = f"{location} · Remote" if location else "Remote"
            location = location or "Remote"
            ident = str(row.get("id") or row.get("jobOpeningName") or "")
            url = f"https://{company}.bamboohr.com/careers/{ident}" if ident else ""
            job = {
                "id": f"bamboohr-{company}-{ident}",
                "title": row.get("jobOpeningName") or row.get("title"),
                "company": display,
                "skills": as_list(row.get("departmentLabel")),
                "state": parse_state(location),
                "location": location,
                "platform": "BambooHR",
                "daysAgo": days_ago(row.get("datePosted") or ""),
                "url": url,
                "posted_at": str(row.get("datePosted") or ""),
                "job_type": row.get("employmentStatusLabel") or row.get("employmentType") or "",
                "search_text": row.get("jobOpeningName") or "",
                "raw": row,
            }
            detail = bamboohr_detail_url(url)
            if not detail:
                yield from self._emit_listing(job)
                continue
            yield scrapy.Request(
                detail,
                callback=self.parse_bamboohr_detail,
                errback=self.errback_keep_listing,
                headers={"Accept": "application/json"},
                cb_kwargs={"job": job},
                meta={"download_timeout": 25},
            )

    def _emit_listing(self, job: dict, description: str = ""):
        raw = job.get("raw")
        if description:
            raw = dict(raw or {})
            raw["jobDescription"] = description
        yield from self._emit(
            id=job.get("id"),
            title=job.get("title"),
            company=job.get("company"),
            skills=job.get("skills") or [],
            state=job.get("state") or "",
            location=job.get("location") or "",
            platform=job.get("platform") or "",
            daysAgo=job.get("daysAgo") or 0,
            url=job.get("url") or "",
            posted_at=job.get("posted_at") or "",
            job_type=job.get("job_type") or "",
            search_text=description or job.get("search_text") or "",
            raw=raw,
        )

    def errback_keep_listing(self, failure):
        request = getattr(failure, "request", None)
        job = (getattr(request, "cb_kwargs", None) or {}).get("job") if request else None
        if job:
            yield from self._emit_listing(job)

    def parse_workday_detail(self, response, job):
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        yield from self._emit_listing(job, workday_description(payload))

    def parse_bamboohr_detail(self, response, job):
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        yield from self._emit_listing(job, bamboohr_description(payload))

    def parse_recruitee(self, response, company=""):
        payload = self._json(response)
        display = company.replace("-", " ").title()
        for row in payload.get("offers") or []:
            city = row.get("city") or ""
            country = row.get("country") or row.get("country_code") or ""
            raw_loc = row.get("location")
            if isinstance(raw_loc, dict):
                location = raw_loc.get("city") or raw_loc.get("name") or city or "Remote"
            elif raw_loc:
                location = str(raw_loc)
            else:
                location = ", ".join(part for part in [city, country] if part) or "Remote"
            if row.get("remote") and "remote" not in location.lower():
                location = f"{location} · Remote"
            posted = row.get("published_at") or row.get("created_at") or ""
            ident = str(row.get("id") or "")
            url = row.get("careers_url") or row.get("careers_apply_url") or ""
            description = f"{row.get('description') or ''} {row.get('requirements') or ''}"
            yield from self._emit(
                id=f"recruitee-{company}-{ident}",
                title=row.get("title"),
                company=row.get("company_name") or display,
                skills=as_list(row.get("department") or row.get("department_code")),
                state=parse_state(location),
                location=location,
                platform="Recruitee",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=str(posted),
                job_type=row.get("employment_type_code") or "",
                search_text=description,
                raw=row,
            )

    def parse_breezy(self, response, company=""):
        payload = self._json(response)
        rows = payload if isinstance(payload, list) else payload.get("positions") or []
        display = company.replace("-", " ").title()
        for row in rows:
            if not isinstance(row, dict):
                continue
            loc = row.get("location") or {}
            if not isinstance(loc, dict):
                loc = {}
            country = loc.get("country")
            if isinstance(country, dict):
                country = country.get("name") or country.get("code") or ""
            parts = [loc.get("city") or "", loc.get("state") or "", country or ""]
            location = ", ".join(part for part in parts if part) or "Remote"
            if loc.get("is_remote") and "remote" not in location.lower():
                location = f"{location} · Remote"
            posted = row.get("published_date") or row.get("created_at") or ""
            ident = str(row.get("id") or row.get("friendly_id") or "")
            url = row.get("url") or (f"https://{company}.breezy.hr/p/{ident}" if ident else "")
            company_name = ((row.get("company") or {}).get("name") if isinstance(row.get("company"), dict) else "") or display
            yield from self._emit(
                id=f"breezy-{company}-{ident}",
                title=row.get("name") or row.get("title"),
                company=company_name,
                skills=as_list(row.get("department")),
                state=parse_state(location),
                location=location,
                platform="Breezy HR",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=str(posted),
                job_type=(row.get("type") or {}).get("name") if isinstance(row.get("type"), dict) else row.get("type") or "",
                search_text=row.get("description") or row.get("name") or "",
                raw=row,
            )

    def parse_jazzhr(self, response, slug=""):
        """JazzHR XML export for a company slug (same slug as the basic widget)."""
        company = (
            response.xpath("/jobs/company/text()").get()
            or response.xpath("/*/company/text()").get()
            or slug.replace("-", " ").title()
        ).strip()
        for job in response.xpath("//job"):
            status = (job.xpath("status/text()").get() or "").strip().lower()
            if status and status != "open":
                continue
            title = (job.xpath("title/text()").get() or "").strip()
            url = (job.xpath("url/text()").get() or "").strip()
            if url.startswith("http://"):
                url = "https://" + url[len("http://") :]
            if not title or not url:
                continue
            city = (job.xpath("city/text()").get() or "").strip()
            state = (job.xpath("state/text()").get() or "").strip()
            country = (job.xpath("country/text()").get() or "").strip()
            location = ", ".join(part for part in (city, state, country) if part) or "United States"
            dept = (job.xpath("department/text()").get() or "").strip()
            experience = (job.xpath("experience/text()").get() or "").strip()
            job_type = (job.xpath("type/text()").get() or "").strip()
            description = strip_html(" ".join(job.xpath("description//text()").getall()))
            ident = (job.xpath("id/text()").get() or url).strip()
            yield from self._emit(
                id=f"jazzhr-{slug}-{ident}"[:255],
                title=title,
                company=company or "Unknown",
                skills=as_list(dept or experience)[:8],
                state=parse_state(location),
                location=location,
                platform="JazzHR",
                daysAgo=0,
                url=url,
                posted_at="",
                job_type=job_type,
                search_text=description,
                raw={
                    "id": ident,
                    "status": status,
                    "department": dept,
                    "experience": experience,
                    "city": city,
                    "state": state,
                    "country": country,
                    "slug": slug,
                },
            )

    def parse_personio(self, response, company=""):
        display = company.replace("-", " ").title()
        for pos in response.xpath("//position"):
            ident = (pos.xpath("id/text()").get() or "").strip()
            title = (pos.xpath("name/text()").get() or "").strip()
            office = (pos.xpath("office/text()").get() or "").strip()
            extras = [part.strip() for part in pos.xpath("additionalOffices/office/text()").getall() if part.strip()]
            location = ", ".join(part for part in [office, *extras] if part) or "Remote"
            posted = (pos.xpath("createdAt/text()").get() or "").strip()
            dept = (pos.xpath("department/text()").get() or "").strip()
            job_type = (pos.xpath("employmentType/text()").get() or "").strip()
            desc_parts = pos.xpath("jobDescriptions/jobDescription/value//text()").getall()
            description = strip_html(" ".join(desc_parts))
            url = f"https://{company}.jobs.personio.de/job/{ident}" if ident else ""
            company_name = (pos.xpath("subcompany/text()").get() or "").strip() or display
            yield from self._emit(
                id=f"personio-{company}-{ident}",
                title=title,
                company=company_name,
                skills=as_list(dept),
                state=parse_state(location),
                location=location,
                platform="Personio",
                daysAgo=days_ago(posted),
                url=url,
                posted_at=posted,
                job_type=job_type,
                search_text=description,
                raw={
                    "id": ident,
                    "office": office,
                    "department": dept,
                    "employmentType": job_type,
                },
            )

    def parse_pinpoint(self, response, company=""):
        payload = self._json(response)
        rows = payload.get("data") if isinstance(payload, dict) else payload
        rows = rows if isinstance(rows, list) else []
        display = company.replace("-", " ").title()
        for row in rows:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            loc = row.get("location") if isinstance(row.get("location"), dict) else {}
            location = (
                str(loc.get("name") or "").strip()
                or ", ".join(
                    part
                    for part in (
                        str(loc.get("city") or "").strip(),
                        str(loc.get("province") or "").strip(),
                    )
                    if part
                )
                or "Remote"
            )
            workplace = str(row.get("workplace_type_text") or row.get("workplace_type") or "").strip()
            if workplace and "remote" in workplace.lower() and "remote" not in location.lower():
                location = f"{location}, Remote"
            job_meta = row.get("job") if isinstance(row.get("job"), dict) else {}
            dept = ""
            if isinstance(job_meta.get("department"), dict):
                dept = str(job_meta["department"].get("name") or "").strip()
            elif isinstance(row.get("department"), dict):
                dept = str(row["department"].get("name") or "").strip()
            # Pinpoint postings.json has no published_at; leave blank.
            posted = ""
            description = "\n".join(
                part
                for part in (
                    str(row.get("description") or ""),
                    str(row.get("key_responsibilities") or ""),
                    str(row.get("skills_knowledge_expertise") or ""),
                    str(row.get("benefits") or ""),
                    str(row.get("compensation") or ""),
                )
                if part and part.strip()
            )
            company_name = display
            yield from self._emit(
                id=f"pinpoint-{company}-{row.get('id')}",
                title=row.get("title"),
                company=company_name,
                skills=as_list(dept),
                state=parse_state(location),
                location=location,
                platform="Pinpoint",
                daysAgo=days_ago(posted),
                url=row.get("url") or "",
                posted_at=posted,
                job_type=row.get("employment_type_text") or row.get("employment_type") or "",
                search_text=description,
                raw=row,
            )

    def parse_teamtailor(self, response, host="", company=""):
        payload = self._json(response)
        items = payload.get("items") if isinstance(payload, dict) else []
        items = items if isinstance(items, list) else []
        feed_title = str((payload or {}).get("title") or "").strip() if isinstance(payload, dict) else ""
        display = feed_title or company.replace("-", " ").title() or host
        for row in items:
            if not isinstance(row, dict) or not row.get("title"):
                continue
            posting = row.get("_jobposting") if isinstance(row.get("_jobposting"), dict) else {}
            locations = []
            for loc in posting.get("jobLocation") or []:
                if not isinstance(loc, dict):
                    continue
                addr = loc.get("address") if isinstance(loc.get("address"), dict) else {}
                chunk = ", ".join(
                    str(addr.get(key) or "").strip()
                    for key in ("addressLocality", "addressRegion", "addressCountry")
                    if str(addr.get(key) or "").strip()
                )
                if chunk:
                    locations.append(chunk)
            location = "; ".join(locations) or "Remote"
            org = posting.get("hiringOrganization") if isinstance(posting.get("hiringOrganization"), dict) else {}
            company_name = str(org.get("name") or "").strip() or display
            posted = row.get("date_published") or posting.get("datePosted") or ""
            ident = str(
                row.get("id")
                or ((posting.get("identifier") or {}).get("value") if isinstance(posting.get("identifier"), dict) else "")
                or row.get("url")
                or ""
            )
            yield from self._emit(
                id=f"teamtailor-{company}-{ident}",
                title=row.get("title"),
                company=company_name,
                skills=[],
                state=parse_state(location),
                location=location,
                platform="Teamtailor",
                daysAgo=days_ago(posted),
                url=row.get("url") or "",
                posted_at=str(posted),
                job_type=str(posting.get("employmentType") or ""),
                search_text=row.get("content_html") or posting.get("description") or "",
                raw=row,
            )
        next_url = str((payload or {}).get("next_url") or "").strip() if isinstance(payload, dict) else ""
        page = int(response.meta.get("tt_page") or 1)
        if next_url and page < PAGE_SAFETY:
            yield scrapy.Request(
                next_url,
                callback=self.parse_teamtailor,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={"host": host, "company": company},
                meta={"tt_page": page + 1},
            )

    def parse_homerun(self, response, slug="", company=""):
        """Homerun Atom feed. The /api/jobs path on the career site is HTML."""
        if "404.homerun.co" in (response.url or ""):
            self.logger.warning("Homerun tenant %s is no longer published", slug)
            return
        for job in jobs_from_homerun_xml(response.text, slug=slug, company=company):
            yield from self._emit_mapped(job)

    def parse_rippling(self, response, slug="", company="", page=0):
        payload = self._json(response)
        for job in jobs_from_rippling(payload, slug=slug, company=company):
            yield from self._emit_mapped(job)
        total_pages = rippling_page_count(payload)
        if page + 1 < total_pages and page < PAGE_SAFETY:
            yield scrapy.Request(
                rippling_jobs_url(slug, page + 1),
                callback=self.parse_rippling,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={"slug": slug, "company": company, "page": page + 1},
            )

    def parse_gem(self, response, slug="", company=""):
        payload = self._json(response)
        for job in jobs_from_gem(payload, slug=slug, company=company):
            yield from self._emit_mapped(job)

    def _join_jobs_request(self, company_id, slug, company, page=1):
        return scrapy.Request(
            JOIN_GRAPHQL_URL,
            method="POST",
            body=join_jobs_body(company_id, page),
            callback=self.parse_join_jobs,
            errback=self.errback,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "content-language": "en-us",
                "Origin": "https://join.com",
                "User-Agent": ATS_USER_AGENT,
            },
            cb_kwargs={
                "company_id": company_id,
                "slug": slug,
                "company": company,
                "page": page,
            },
            dont_filter=True,
        )

    def parse_join_company(self, response, slug="", company=""):
        found = join_company_from_html(response.text, slug=slug)
        if not found:
            self.logger.warning("Join.com slug %s did not resolve to a company id", slug)
            return
        yield self._join_jobs_request(
            found["id"],
            slug,
            found.get("name") or company or slug,
            page=1,
        )

    def parse_join_jobs(self, response, company_id=0, slug="", company="", page=1):
        payload = self._json(response)
        for job in jobs_from_join(payload, slug=slug, company=company):
            yield from self._emit_mapped(job)
        if page < join_page_count(payload) and page < PAGE_SAFETY:
            yield self._join_jobs_request(company_id, slug, company, page=page + 1)

    def parse_fourdayweek(self, response, page=1, query=""):
        payload = self._json(response)
        for job in jobs_from_fourdayweek(payload):
            yield from self._emit_mapped(job)
        if fourdayweek_has_next(payload) and page < PAGE_SAFETY:
            yield scrapy.Request(
                fourdayweek_jobs_url(page + 1, query),
                callback=self.parse_fourdayweek,
                errback=self.errback,
                headers={"Accept": "application/json", "User-Agent": ATS_USER_AGENT},
                cb_kwargs={"page": page + 1, "query": query},
            )

    def parse_startup_jobs(self, response):
        for job in jobs_from_startup_rss(response.text):
            yield from self._emit_mapped(job)

    def parse_dailyremote(self, response, page=1):
        for job in jobs_from_dailyremote(response.text):
            yield from self._emit_mapped(job)
        if dailyremote_has_next(response.text, page) and page < PAGE_SAFETY * 20:
            yield scrapy.Request(
                dailyremote_page_url(page + 1),
                callback=self.parse_dailyremote,
                errback=self.errback,
                headers={"Accept": "text/html", "User-Agent": ATS_USER_AGENT},
                cb_kwargs={"page": page + 1},
            )

    def parse_manatal(self, response, slug="", company="", page=1):
        payload = self._json(response)
        for job in jobs_from_manatal(payload, slug=slug, company=company):
            yield from self._emit_mapped(job)
        if manatal_has_next(payload, page) and page < PAGE_SAFETY:
            yield scrapy.Request(
                manatal_jobs_url(slug, page + 1),
                callback=self.parse_manatal,
                errback=self.errback,
                headers={"Accept": "application/json", "User-Agent": ATS_USER_AGENT},
                cb_kwargs={"slug": slug, "company": company, "page": page + 1},
            )

    def parse_hirehive(self, response, slug="", company="", page=1):
        payload = self._json(response)
        for job in jobs_from_hirehive(payload, slug=slug, company=company):
            yield from self._emit_mapped(job)
        if hirehive_has_next(payload, page) and page < PAGE_SAFETY:
            yield scrapy.Request(
                hirehive_jobs_url(slug, page + 1),
                callback=self.parse_hirehive,
                errback=self.errback,
                headers={"Accept": "application/json", "User-Agent": ATS_USER_AGENT},
                cb_kwargs={"slug": slug, "company": company, "page": page + 1},
            )

    def parse_jobvite(self, response, company_id="", company=""):
        for job in jobs_from_jobvite_xml(response.text, company_id=company_id, company=company):
            yield from self._emit_mapped(job)

    def parse_paylocity(self, response, host="", slug="", company=""):
        for job in jobs_from_paylocity(response.text, host=host, slug=slug, company=company):
            yield from self._emit_mapped(job)

    def parse_zoho(self, response, host="", company=""):
        for job in jobs_from_zoho(self._json(response), host=host, company=company):
            yield from self._emit_mapped(job)

    def parse_linkedin(self, response, query="", location="", remote=False, start=0):
        if is_antibot(response.text):
            self.logger.warning("LinkedIn Jina Reader returned an antibot page")
            return
        jobs = parse_linkedin_markdown(response.text)
        for job in jobs:
            match = re.search(r"(\d{6,})", job.get("url") or job.get("id") or "")
            if not match:
                continue
            yield scrapy.Request(
                f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{match.group(1)}",
                callback=self.parse_linkedin_detail,
                errback=self.errback,
                headers=DICE_HEADERS,
                cb_kwargs={"job": job},
                meta={"download_timeout": 25},
            )
        next_start = int(start) + LINKEDIN_PAGE_SIZE
        if jobs and query and next_start < PAGE_SAFETY * LINKEDIN_PAGE_SIZE:
            yield self._linkedin_search_request(query, location, remote, next_start)

    def _dice_items(self, job, description):
        source = dict(job.get("raw") or {})
        if description:
            source["jobDescription"] = description
        yield from self._emit(
            id=job["id"],
            title=job["title"],
            company=job["company"],
            skills=[],
            state=parse_state(job.get("location") or ""),
            location=job.get("location") or "",
            platform="Dice",
            daysAgo=days_ago(job.get("posted_at")),
            url=job["url"],
            posted_at=job.get("posted_at") or "",
            job_type=job.get("job_type") or "",
            search_text=description,
            raw=source or None,
        )

    def parse_dice(self, response, query="", location="", page=1):
        if is_antibot(response.text):
            self.logger.warning("Dice search returned an antibot page")
            return
        jobs = parse_dice_search_html(response.text)
        for job in jobs:
            yield scrapy.Request(
                dice_detail_url(job["url"]),
                callback=self.parse_dice_detail,
                errback=self.errback_dice,
                headers=DICE_HEADERS,
                cb_kwargs={"job": job},
                meta={"download_timeout": 25},
            )
        next_page = int(page) + 1
        if jobs and query and next_page <= PAGE_SAFETY:
            yield self._dice_search_request(query, location, next_page)

    def parse_dice_detail(self, response, job):
        if is_antibot(response.text):
            description = posting_paragraph(job.get("summary") or "", job.get("title") or "")
        else:
            body = dice_description_from_html(response.text)
            summary = job.get("summary") or ""
            description = body if len(body) >= len(summary) else summary
            description = posting_paragraph(description, job.get("title") or "")
        yield from self._dice_items(job, description)

    def errback_dice(self, failure):
        request = getattr(failure, "request", None)
        job = (getattr(request, "cb_kwargs", None) or {}).get("job") if request else None
        if not job:
            return
        description = posting_paragraph(job.get("summary") or "", job.get("title") or "")
        yield from self._dice_items(job, description)

    def parse_smartrecruiters_detail(self, response, job):
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        description = smartrecruiters_description(payload)
        source = dict(job.get("raw") or {})
        source["posting"] = payload
        if description:
            source["jobDescription"] = description
        yield from self._emit(
            id=job["id"],
            title=job["title"],
            company=job["company"],
            skills=job.get("skills") or [],
            state=parse_state(job.get("location") or ""),
            location=job.get("location") or "",
            platform="SmartRecruiters",
            daysAgo=days_ago(job.get("posted_at")),
            url=job["url"],
            posted_at=job.get("posted_at") or "",
            search_text=description,
            raw=source,
        )

    def parse_linkedin_detail(self, response, job):
        blocked = is_antibot(response.text)
        description = "" if blocked else linkedin_description_from_html(response.text)
        source = {} if blocked else linkedin_board_from_html(response.text)
        if description:
            source["jobDescription"] = description
        yield from self._emit(
            id=job["id"],
            title=job["title"],
            company=job["company"],
            skills=[],
            state=parse_state(job.get("location") or ""),
            location=job.get("location") or "",
            platform=job.get("platform") or "LinkedIn",
            daysAgo=job.get("daysAgo") or 0,
            url=job["url"],
            posted_at=job.get("posted_at") or "",
            search_text=description,
            raw=source,
        )

    def parse_yc(self, response):
        if is_antibot(response.text):
            self.logger.warning("Y Combinator Jina Reader returned an antibot page")
            return
        for job in parse_yc_markdown(response.text):
            if not job.get("url"):
                continue
            yield scrapy.Request(
                job["url"],
                callback=self.parse_yc_detail,
                errback=self.errback,
                headers=DICE_HEADERS,
                cb_kwargs={"job": job},
                meta={"download_timeout": 25},
            )

    def parse_yc_detail(self, response, job):
        description = "" if is_antibot(response.text) else yc_description_from_html(response.text)
        source = dict(job)
        if description:
            source["jobDescription"] = description
        yield from self._emit(
            id=job["id"],
            title=job["title"],
            company=job["company"],
            skills=[],
            state=parse_state(job.get("location") or ""),
            location=job.get("location") or "",
            platform=job.get("platform") or "Y Combinator",
            daysAgo=job.get("daysAgo") or 0,
            url=job["url"],
            posted_at=job.get("posted_at") or "",
            search_text=description,
            raw=source,
        )

    def parse_hn_thread(self, response):
        payload = self._json(response)
        hits = payload.get("hits") or []
        if not hits:
            return
        story_id = str(hits[0].get("objectID") or "")
        if not story_id:
            return
        query = " ".join(self.keywords)
        yield scrapy.Request(
            hn_comments_url(story_id, query, 0),
            callback=self.parse_hn_comments,
            errback=self.errback,
            headers={"Accept": "application/json"},
            cb_kwargs={"story_id": story_id, "query": query, "page": 0},
        )

    def parse_hn_comments(self, response, story_id="", query="", page=0):
        payload = self._json(response)
        hits = payload.get("hits") or []
        for hit in hits:
            job = parse_hn_comment(hit)
            if not job:
                continue
            yield from self._emit(
                id=job["id"],
                title=job["title"],
                company=job["company"],
                skills=[],
                state=parse_state(job["location"]),
                location=job["location"],
                platform=job["platform"],
                daysAgo=days_ago(job["posted_at"]),
                url=job["url"],
                posted_at=job["posted_at"],
                search_text=job.get("search_text") or "",
                raw=hit,
            )
        try:
            total_pages = int(payload.get("nbPages") or 0)
        except (TypeError, ValueError):
            total_pages = 0
        next_page = int(page) + 1
        if hits and story_id and next_page < PAGE_SAFETY and (total_pages <= 0 or next_page < total_pages):
            yield scrapy.Request(
                hn_comments_url(story_id, query, next_page),
                callback=self.parse_hn_comments,
                errback=self.errback,
                headers={"Accept": "application/json"},
                cb_kwargs={"story_id": story_id, "query": query, "page": next_page},
            )
