"""H-1B likelihood from the Ellis visa-sponsor search.

https://www.ellis.com/visa-sponsors?sort=h1b
https://www.ellis.com/api/companies/search?q=

A company is H-1B likely when Ellis shows at least one past H-1B filing
for a name that matches the employer. No matching past filing is false.
"""

from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from jobscraper.h1b_sponsors import brand_tokens, normalize_name

log = logging.getLogger("jobscraper.ellis_h1b")

SEARCH_URL = "https://www.ellis.com/api/companies/search"
SOURCE_PAGE = "https://www.ellis.com/visa-sponsors?sort=h1b"
_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()
_DNS_LOCK = threading.Lock()
_CACHE_TTL = 60 * 60


def _same_employer(query: str, employer: str) -> bool:
    """True when the Ellis legal name is this company, not a fuzzy neighbor.

    'GE Vernova' matches 'GE Vernova Operations LLC' and
    'Ge Vernova Hitachi Nuclear Energy LLC'. 'Veranova' does not.
    """
    left = brand_tokens(query)
    right = brand_tokens(employer)
    if not left or not right:
        return False
    shared = 0
    for a, b in zip(left, right):
        if a != b:
            break
        shared += 1
    if shared == 0:
        return False
    stem = "".join(left[:shared])
    if shared == len(left) or shared == len(right):
        return len(stem) >= 4
    return shared >= 2 and len(stem) >= 6


def _year(value: object) -> int:
    text = str(value or "")[:4]
    if text.isdigit():
        year = int(text)
        if 1990 <= year <= 2100:
            return year
    return 0


def _covers_year(row: dict, fiscal_year: str) -> bool:
    if fiscal_year == "All":
        return True
    year = int(fiscal_year)
    first = _year(row.get("lca_first_filing") or row.get("first_filing_date"))
    last = _year(row.get("lca_last_filing") or row.get("last_filing_date"))
    if not first and not last:
        return True
    if not first:
        first = last
    if not last:
        last = first
    return first <= year <= last


def company_url(name: str) -> str:
    """Ellis sponsor search for this employer, same page as ?sort=h1b."""
    query = urllib.parse.urlencode({"q": str(name or "").strip(), "sort": "h1b"})
    return f"https://www.ellis.com/visa-sponsors?{query}"


def _result(row: dict) -> dict:
    filings = int(row.get("lca_h1b_count") or 0)
    slug = str(row.get("slug") or "").strip()
    employer = str(row.get("canonical_name") or "").strip()
    return {
        "employer": employer,
        "trade_name": (str(row.get("trade_name")).strip() if row.get("trade_name") else None),
        "approvals": filings,
        "denials": 0,
        "h1b_filings": filings,
        "perm_filings": int(row.get("perm_filings") or 0),
        "first_fiscal_year": _year(row.get("lca_first_filing") or row.get("first_filing_date")),
        "last_fiscal_year": _year(row.get("lca_last_filing") or row.get("last_filing_date")),
        "h1b_sponsor": "yes" if filings > 0 else "no",
        "slug": slug or None,
        "ellis_url": company_url(employer) if employer else SOURCE_PAGE,
        "source": SOURCE_PAGE,
    }


def _dns_a(host: str, server: str = "1.1.1.1") -> str:
    """Resolve an A record when the machine DNS resolver is down."""
    header = struct.pack(">HHHHHH", 0x1E11, 0x0100, 1, 0, 0, 0)
    question = b"".join(bytes([len(part)]) + part.encode() for part in host.split(".")) + b"\x00"
    packet = header + question + struct.pack(">HH", 1, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(3)
    try:
        sock.sendto(packet, (server, 53))
        data, _ = sock.recvfrom(2048)
    finally:
        sock.close()
    offset = 12
    while offset < len(data) and data[offset] != 0:
        offset += 1 + data[offset]
    offset += 5
    answers = struct.unpack(">H", data[6:8])[0]
    for _ in range(answers):
        if offset >= len(data):
            break
        if data[offset] & 0xC0 == 0xC0:
            offset += 2
        else:
            while offset < len(data) and data[offset] != 0:
                offset += 1 + data[offset]
            offset += 1
        rtype, _rclass, _ttl, rdlength = struct.unpack(">HHIH", data[offset : offset + 10])
        offset += 10
        rdata = data[offset : offset + rdlength]
        offset += rdlength
        if rtype == 1 and rdlength == 4:
            return ".".join(str(part) for part in rdata)
    raise OSError(f"No address for {host}")


def _open_json(request: urllib.request.Request) -> dict:
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def _read_json(url: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
    )
    last_error: Exception | None = None
    for _attempt in range(2):
        try:
            return _open_json(request)
        except urllib.error.URLError as exc:
            last_error = exc
            reason = getattr(exc, "reason", None)
            if isinstance(reason, socket.gaierror):
                break
            if not isinstance(reason, (TimeoutError, socket.timeout)):
                raise
    if not isinstance(getattr(last_error, "reason", None), socket.gaierror):
        if last_error:
            raise last_error
    host = urllib.parse.urlparse(url).hostname or ""
    address = _dns_a(host)
    with _DNS_LOCK:
        original = socket.getaddrinfo

        def resolve(name, port, *args, **kwargs):
            if name == host:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]
            return original(name, port, *args, **kwargs)

        socket.getaddrinfo = resolve
        try:
            with urllib.request.urlopen(request, timeout=12) as response:
                return json.loads(response.read().decode("utf-8"))
        finally:
            socket.getaddrinfo = original


def fetch_companies(company: str) -> list[dict]:
    query = urllib.parse.urlencode({"q": company.strip()})
    payload = _read_json(f"{SEARCH_URL}?{query}")
    rows = payload.get("companies") if isinstance(payload, dict) else None
    return list(rows or [])


def match_rows(company: str, rows: list[dict], fiscal_year: str = "All") -> list[dict]:
    matched = []
    seen = set()
    for row in rows:
        names = [row.get("canonical_name") or "", row.get("trade_name") or ""]
        if not any(name and _same_employer(company, name) for name in names):
            continue
        if not _covers_year(row, fiscal_year):
            continue
        result = _result(row)
        key = normalize_name(result["employer"])
        if not key or key in seen:
            continue
        seen.add(key)
        matched.append(result)
    query_len = len(brand_tokens(company))
    matched.sort(
        key=lambda item: (
            abs(len(brand_tokens(item["employer"])) - query_len),
            -item["h1b_filings"],
            item["employer"].lower(),
        )
    )
    return matched


def _store_matches(rows: list[dict]) -> int:
    if not rows:
        return 0
    try:
        from jobscraper.db import save_ellis_sponsors

        return int(save_ellis_sponsors(rows) or 0)
    except Exception:
        log.exception("Ellis H-1B rows were not saved")
        return 0


def _saved_matches(company: str, fiscal_year: str) -> list[dict]:
    try:
        from jobscraper.db import load_ellis_sponsors
    except Exception:
        return []
    kept = []
    for row in load_ellis_sponsors(company):
        if not _same_employer(company, row.get("employer") or ""):
            continue
        if fiscal_year != "All":
            year = int(fiscal_year)
            first = int(row.get("first_fiscal_year") or 0)
            last = int(row.get("last_fiscal_year") or 0)
            if first and last and not (first <= year <= last):
                continue
        if int(row.get("h1b_filings") or 0) <= 0:
            continue
        kept.append(row)
    query_len = len(brand_tokens(company))
    kept.sort(
        key=lambda item: (
            abs(len(brand_tokens(item.get("employer") or "")) - query_len),
            -int(item.get("h1b_filings") or 0),
            str(item.get("employer") or "").lower(),
        )
    )
    return kept


def _message(likely: bool, employer: str, filings: int, *, unavailable: bool) -> str:
    if unavailable:
        return "H-1B likely false. Ellis could not be checked for this company."
    if likely:
        return (
            f"H-1B likely true. Ellis shows {filings} past H-1B filings for {employer}."
        )
    return "H-1B likely false. Ellis has no past H-1B filing for this company."


def ellis_h1b(company: str, fiscal_year: str = "All") -> dict:
    """Look up one company on Ellis. h1b_likely is true only for a past H-1B filing."""
    key = f"{normalize_name(company)}|{fiscal_year}"
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return cached[1]

    unavailable = False
    rows: list[dict] = []
    try:
        rows = fetch_companies(company)
    except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        unavailable = True
        log.warning("Ellis H-1B search failed for %s: %s", company, exc)

    saved = 0
    if unavailable:
        past = _saved_matches(company, fiscal_year)
        unavailable = not past
    else:
        matched = match_rows(company, rows, fiscal_year)
        past = [row for row in matched if row["h1b_filings"] > 0]
        saved = _store_matches(past)
    likely = bool(past)
    top = past[0] if past else None
    payload = {
        "h1b_likely": likely,
        "h1b_sponsor": "yes" if likely else "no",
        "source": SOURCE_PAGE,
        "unavailable": unavailable,
        "saved": saved,
        "employer": top["employer"] if top else None,
        "h1b_filings": top["h1b_filings"] if top else 0,
        "ellis_url": top["ellis_url"] if top else None,
        "total": len(past),
        "message": _message(
            likely,
            top["employer"] if top else "",
            top["h1b_filings"] if top else 0,
            unavailable=unavailable,
        ),
        "results": past,
    }
    if not unavailable:
        with _CACHE_LOCK:
            _CACHE[key] = (now, payload)
    return payload
