"""Public Homerun, Rippling ATS, Gem, and Join.com boards.

The career sites are public and need no key. Homerun publishes an Atom feed,
Rippling and Gem publish JSON, and Join.com resolves a company id from the
careers page and then lists jobs through its public GraphQL endpoint.
"""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote, urlencode
from xml.etree import ElementTree as ET

log = logging.getLogger("jobscraper.ats")

RIPPLING_PAGE_SIZE = 1000
JOIN_PAGE_SIZE = 50
JOIN_GRAPHQL_URL = "https://join.com/candidate-api/graphql"
# Homerun and Join.com reject the Scrapy default UA that includes a scrapy.org link.
ATS_USER_AGENT = "JobDiscovery/1.0 (personal job search aggregator)"
JOIN_JOBS_QUERY = """
query PublicJobsList($input: PublicJobsQueryInput!) {
  publicJobs(input: $input) {
    items {
      id
      idParam
      title
      createdAt
      closedAt
      status
      descriptionHtml
      workplaceType
      remoteType
      city { cityName countryName }
      country { name }
    }
    pageInfo { page pageCount rowCount pageSize }
  }
}
""".strip()

_US_COUNTRY = {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"}
_COMPANY_ID_RE = re.compile(r'"company"\s*:\s*\{\s*"id"\s*:\s*(\d+)')
_COMPANY_ID_FALLBACK_RE = re.compile(r'"companyId"\s*:\s*(\d+)')
_OG_TITLE_RE = re.compile(r'property="og:title"\s+content="Jobs at ([^"|]+)', re.I)
_US_HINT_RE = re.compile(
    r"\b(?:united states(?: of america)?|u\.s\.a\.?|usa|u\.s\.)\b",
    re.I,
)


def _blank(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node, name: str) -> str:
    for child in list(node):
        if _local(child.tag) == name:
            nested = _child_text(child, "name")
            if nested:
                return nested
            return "".join(child.itertext()).strip()
    return ""


def _as_skills(*values) -> list[str]:
    names = []
    for value in values:
        text = _blank(value)
        if text and text not in names:
            names.append(text)
    return names[:8]


def _unique(parts: list[str]) -> list[str]:
    found = []
    for part in parts:
        text = _blank(part)
        if text and text not in found:
            found.append(text)
    return found


def _looks_us(text: str) -> bool:
    value = _blank(text)
    if not value:
        return False
    if _US_HINT_RE.search(value):
        return True
    if re.search(r",\s*[A-Z]{2}\b", value):
        code = re.search(r",\s*([A-Z]{2})\b", value)
        if code and code.group(1) not in {"UK", "EU"}:
            return True
    return False


def _us_facing_label(text: str, *, remote: bool = False) -> str:
    """Keep a US-readable location when a board also names Canada or another country."""
    label = _blank(text)
    if not label:
        return "Remote, United States" if remote else ""
    if re.search(r"united states\s*/\s*canada|usa\s*/\s*canada|us\s*/\s*canada", label, re.I):
        return "Remote, United States" if remote or "remote" in label.lower() else "United States"
    if remote and "remote" not in label.lower():
        if _looks_us(label) or label.lower() in {"united states", "usa", "us"}:
            return f"Remote, {label}" if label.lower() not in {"united states", "usa", "us"} else "Remote, United States"
        return f"Remote, {label}"
    return label


def prefer_us_location(labels: list[str], *, remote: bool = False) -> str:
    cleaned = [_us_facing_label(label, remote=remote) for label in labels if _blank(label)]
    us_labels = [label for label in cleaned if _looks_us(label) or label in {"United States", "Remote, United States"}]
    chosen = _unique(us_labels or cleaned)
    if chosen:
        return "; ".join(chosen)
    if remote:
        return "Remote"
    return ""


def homerun_feed_url(slug: str) -> str:
    return f"https://feed.homerun.co/{quote(slug, safe='')}"


def rippling_jobs_url(slug: str, page: int = 0) -> str:
    query = urlencode(
        {
            "page": page,
            "pageSize": RIPPLING_PAGE_SIZE,
            "groupJobsByLocation": "true",
        }
    )
    return f"https://ats.rippling.com/api/v2/board/{quote(slug, safe='')}/jobs?{query}"


def gem_jobs_url(slug: str) -> str:
    return f"https://api.gem.com/job_board/v0/{quote(slug, safe='')}/job_posts/"


def join_company_url(slug: str) -> str:
    return f"https://join.com/companies/{quote(slug, safe='')}"


def join_jobs_body(company_id: int, page: int = 1) -> str:
    payload = {
        "query": JOIN_JOBS_QUERY,
        "variables": {
            "input": {
                "companyId": int(company_id),
                "paginationPage": {"page": int(page), "pageSize": JOIN_PAGE_SIZE},
            }
        },
    }
    return json.dumps(payload)


def join_company_from_html(html: str, slug: str = "") -> dict | None:
    text = html or ""
    if slug and f"/companies/{slug}" not in text and f'"domain":"{slug}"' not in text and slug not in text:
        return None
    match = _COMPANY_ID_RE.search(text) or _COMPANY_ID_FALLBACK_RE.search(text)
    if not match:
        return None
    company_id = int(match.group(1))
    if company_id <= 0:
        return None
    name = ""
    title = _OG_TITLE_RE.search(text)
    if title:
        name = title.group(1).strip()
    return {"id": company_id, "name": name, "slug": slug}


def jobs_from_homerun_xml(xml_text: str, *, slug: str, company: str = "") -> list[dict]:
    lowered = (xml_text or "").lower()
    if not xml_text or ("<feed" not in lowered and "<entry" not in lowered):
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("Homerun feed for %s could not be parsed: %s", slug, exc)
        return []
    company_name = _blank(company) or _child_text(root, "title") or slug.replace("-", " ").title()
    found = []
    for entry in root.iter():
        if _local(entry.tag) != "entry":
            continue
        title = _child_text(entry, "title")
        url = ""
        for child in list(entry):
            if _local(child.tag) == "link" and (child.attrib.get("rel") in {"", "alternate"}):
                href = _blank(child.attrib.get("href"))
                if href.startswith("http"):
                    url = href
                    if child.attrib.get("rel") == "alternate":
                        break
        ident = _child_text(entry, "id") or url
        if not title or not url:
            continue
        location = _child_text(entry, "location")
        remote = "remote" in location.lower()
        location = prefer_us_location([location], remote=remote) or location
        description = _child_text(entry, "description") or _child_text(entry, "content") or _child_text(entry, "summary")
        posted = _child_text(entry, "published") or _child_text(entry, "updated")
        found.append(
            {
                "id": f"homerun-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name or "Unknown",
                "skills": _as_skills(_child_text(entry, "department")),
                "location": location,
                "platform": "Homerun",
                "url": url,
                "posted_at": posted,
                "job_type": _child_text(entry, "type"),
                "search_text": "\n".join(
                    part for part in (description, _child_text(entry, "salary_indication")) if part and part != "N/A"
                ),
                "raw": {
                    "id": ident,
                    "department": _child_text(entry, "department"),
                    "location": _child_text(entry, "location"),
                    "type": _child_text(entry, "type"),
                    "slug": slug,
                },
            }
        )
    return found


def _rippling_labels(row: dict) -> tuple[list[str], bool]:
    labels = []
    remote = False
    for loc in row.get("locations") or []:
        if not isinstance(loc, dict):
            labels.append(_blank(loc))
            continue
        name = _blank(loc.get("name")) or ", ".join(
            part for part in (_blank(loc.get("city")), _blank(loc.get("stateCode") or loc.get("state"))) if part
        )
        country = _blank(loc.get("country") or loc.get("countryCode"))
        workplace = _blank(loc.get("workplaceType")).upper()
        if workplace == "REMOTE":
            remote = True
        us = _blank(loc.get("countryCode")).upper() in _US_COUNTRY or _blank(loc.get("country")).upper() in _US_COUNTRY
        if us and country and country.lower() not in name.lower() and "united states" not in name.lower():
            name = f"{name}, United States" if name else "United States"
        if workplace == "REMOTE" and name and "remote" not in name.lower():
            name = f"Remote, {name}"
        elif workplace == "REMOTE" and not name:
            name = "Remote, United States" if us else "Remote"
        labels.append(name)
    return labels, remote


def jobs_from_rippling(payload, *, slug: str, company: str = "") -> list[dict]:
    rows = payload.get("items") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    company_name = _blank(company) or slug.replace("-", " ").title()
    found = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = _blank(row.get("name") or row.get("title"))
        ident = _blank(row.get("id") or row.get("uuid"))
        url = _blank(row.get("url"))
        if not title or not ident or not url.startswith("https://ats.rippling.com/"):
            continue
        if ident in seen:
            continue
        seen.add(ident)
        labels, remote = _rippling_labels(row)
        location = prefer_us_location(labels, remote=remote)
        dept = row.get("department") if isinstance(row.get("department"), dict) else {}
        found.append(
            {
                "id": f"rippling-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(dept.get("displayName") or dept.get("name") or dept.get("label")),
                "location": location,
                "platform": "Rippling",
                "url": url,
                "posted_at": "",
                "job_type": "",
                "search_text": " ".join(part for part in (title, location) if part),
                "raw": row,
            }
        )
    return found


def _gem_labels(row: dict) -> tuple[list[str], bool]:
    labels = []
    location = row.get("location")
    if isinstance(location, dict):
        labels.append(_blank(location.get("name")))
    else:
        labels.append(_blank(location))
    for office in row.get("offices") or []:
        if isinstance(office, dict):
            labels.append(_blank(office.get("name")))
            nested = office.get("location")
            if isinstance(nested, dict):
                labels.append(_blank(nested.get("name")))
            else:
                labels.append(_blank(nested))
        else:
            labels.append(_blank(office))
    remote = _blank(row.get("location_type")).lower() == "remote"
    return labels, remote


def jobs_from_gem(payload, *, slug: str, company: str = "") -> list[dict]:
    rows = payload if isinstance(payload, list) else (payload.get("jobs") if isinstance(payload, dict) else None)
    if not isinstance(rows, list):
        return []
    company_name = _blank(company) or slug.replace("-", " ").title()
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = _blank(row.get("title"))
        url = _blank(row.get("absolute_url") or row.get("url"))
        ident = _blank(row.get("id") or row.get("internal_job_id")) or url
        if not title or not url.startswith("http"):
            continue
        labels, remote = _gem_labels(row)
        location = prefer_us_location(labels, remote=remote)
        departments = []
        for dept in row.get("departments") or []:
            if isinstance(dept, dict):
                departments.append(_blank(dept.get("name")))
            else:
                departments.append(_blank(dept))
        found.append(
            {
                "id": f"gem-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": _as_skills(*departments),
                "location": location,
                "platform": "Gem",
                "url": url,
                "posted_at": _blank(row.get("first_published_at") or row.get("created_at") or row.get("updated_at")),
                "job_type": _blank(row.get("employment_type")).replace("_", " "),
                "search_text": _blank(row.get("content_plain") or row.get("content")),
                "raw": {key: value for key, value in row.items() if key != "content"},
            }
        )
    return found


def _join_location(row: dict) -> str:
    city = row.get("city") if isinstance(row.get("city"), dict) else {}
    country = row.get("country") if isinstance(row.get("country"), dict) else {}
    city_name = _blank(city.get("cityName"))
    country_name = _blank(city.get("countryName") or country.get("name"))
    workplace = _blank(row.get("workplaceType")).upper()
    remote_type = _blank(row.get("remoteType")).upper()
    remote = workplace == "REMOTE" or remote_type in {"COUNTRY", "ANYWHERE"}
    if remote_type == "ANYWHERE":
        return "Remote"
    if remote_type == "COUNTRY":
        label = country_name or city_name
        return prefer_us_location([label], remote=True) or ("Remote, United States" if _looks_us(label) else "Remote")
    label = ", ".join(part for part in (city_name, country_name) if part)
    return prefer_us_location([label], remote=remote) or label


def jobs_from_join(payload, *, slug: str, company: str = "") -> list[dict]:
    listing = payload
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        listing = payload["data"].get("publicJobs") or {}
    rows = listing.get("items") if isinstance(listing, dict) else None
    if not isinstance(rows, list):
        return []
    company_name = _blank(company) or slug.replace("-", " ").title()
    found = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        status = _blank(row.get("status")).upper()
        if status and status != "ONLINE":
            continue
        if row.get("closedAt"):
            continue
        title = _blank(row.get("title"))
        ident = _blank(row.get("id"))
        id_param = _blank(row.get("idParam")) or ident
        if not title or not ident:
            continue
        location = _join_location(row)
        found.append(
            {
                "id": f"join-{slug}-{ident}"[:255],
                "title": title,
                "company": company_name,
                "skills": [],
                "location": location,
                "platform": "Join.com",
                "url": f"https://join.com/companies/{quote(slug, safe='')}/{quote(id_param, safe='')}",
                "posted_at": _blank(row.get("createdAt")),
                "job_type": _blank(row.get("workplaceType")).replace("_", " ").title(),
                "search_text": _blank(row.get("descriptionHtml")),
                "raw": {key: value for key, value in row.items() if key != "descriptionHtml"},
            }
        )
    return found


def join_page_count(payload) -> int:
    listing = payload
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        listing = payload["data"].get("publicJobs") or {}
    info = listing.get("pageInfo") if isinstance(listing, dict) else {}
    try:
        return max(1, int((info or {}).get("pageCount") or 1))
    except (TypeError, ValueError):
        return 1


def rippling_page_count(payload) -> int:
    if not isinstance(payload, dict):
        return 1
    try:
        return max(1, int(payload.get("totalPages") or 1))
    except (TypeError, ValueError):
        return 1
