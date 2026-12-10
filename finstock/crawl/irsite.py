"""Generic crawler for a company's investor-relations website.

A company plugin gives start pages, the path prefixes the crawler may follow, and rules that classify document
links (PDF, XLSX, ...) into publication kinds. The crawler walks pages breadth-first up to ``max_depth`` and returns
every classified document link. Pure logic (``classify``, ``walk``) is separated from fetching so it can be tested
with saved pages.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..models import PublicationRef
from ..parse.links import extract_links

DOCUMENT_EXTENSIONS = (".pdf", ".xlsx", ".xls")


@dataclass(frozen=True)
class LinkRule:
    kind: str
    pattern: str  # regex, matched case-insensitively against "url link-text"


@dataclass(frozen=True)
class IrSite:
    start_urls: tuple[str, ...]
    follow_prefixes: tuple[str, ...]  # "https://host/path/" prefixes of pages that may be crawled
    rules: tuple[LinkRule, ...]
    max_depth: int = 2
    max_pages: int = 200
    year_pattern: str = r"(20\d\d)"
    exclude: tuple[str, ...] = field(default=())
    # "host/path/" prefixes under which the documents themselves are stored, for the ``wayback`` source
    # (default: ``follow_prefixes``)
    document_prefixes: tuple[str, ...] = field(default=())
    # Sitemaps whose pages (``<loc>``) matching ``sitemap_pattern`` are crawled like start pages; for sites whose
    # listing pages are rendered by JavaScript (Starbucks: the event pages carry the transcripts and slides).
    sitemap_urls: tuple[str, ...] = field(default=())
    sitemap_pattern: str = ""
    # Document names give fiscal quarters and years ("Q4 FY25" ends in September for a September fiscal year end).
    fiscal_year_end_month: int = 12


QUARTER_PATTERN = r"(?<![a-z0-9])q([1-4])\s?[-_.' ]?\s?(\d\d)(?!\d)"  # Q118, Q4-23, Q3'25, Q2 26
# Q4-2025, Q4 FY25, Q4-and-Full-Fiscal-Year-2025, Q1-Fiscal-2021
QUARTER_YEAR_PATTERN = (
    r"(?<![a-z0-9])q([1-4])(?:[-_ ]?(?:and|full|fiscal|year|fy|of)){0,5}[-_ ]?(?:fy)?[-_ ]?(20\d\d|\d\d)(?!\d)"
)
YEAR_QUARTER_PATTERN = r"(?<!\d)(20\d\d)/q([1-4])/"  # .../doc_financials/2025/q4/...
QUARTER_FIRST_PATTERN = r"(?<![a-z0-9])([1-4])q[-_ ]?(?:fy)?(\d\d)(?!\d)"  # 1Q23, 4Q-FY24
RUN_ON_PATTERN = r"q([1-4])[-_ ]?(20\d\d)(?!\d)"  # SBUXQ22023EarningsCall: a quarter and a full year, run on
PAGE_EXTENSIONS = (".html", "/", ".aspx")


def _month_end(year: int, month: int) -> str:
    return f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def fiscal_quarter_end(fy: int, quarter: int, fye_month: int = 12) -> str:
    """Last day of the month that ends fiscal quarter ``quarter`` of fiscal year ``fy`` (Q1 FY2026 of a September
    year end: 2025-12-31). 52/53-week years end a few days earlier; ``fiscal_period`` tolerates that."""
    month = (fye_month + 3 * quarter - 1) % 12 + 1
    return _month_end(fy if month <= fye_month else fy - 1, month)


def period_end(site: IrSite | None, *texts: str) -> str | None:
    """The period a document reports on, from its name: a quarter ("Q3'25", "Q4-2025", "2025/q4/") if given, else
    the fiscal year. Quarters and years are fiscal (calendar for a December year end)."""
    fye = site.fiscal_year_end_month if site else 12
    for text in texts:
        for pattern, q_group, y_group in (
            (QUARTER_PATTERN, 1, 2),
            (QUARTER_YEAR_PATTERN, 1, 2),
            (YEAR_QUARTER_PATTERN, 2, 1),
            (QUARTER_FIRST_PATTERN, 1, 2),
            (RUN_ON_PATTERN, 1, 2),
        ):
            if q := re.search(pattern, text, re.IGNORECASE):
                year = int(q.group(y_group))
                return fiscal_quarter_end(year + 2000 if year < 100 else year, int(q.group(q_group)), fye)
    for text in texts:
        if year := re.search(site.year_pattern if site else r"(20\d\d)", text):
            return _month_end(int(year.group(1)), fye)
    return None


def sitemap_pages(site: IrSite, content: bytes) -> list[str]:
    """Pages listed in a sitemap that match the site's ``sitemap_pattern`` and may be followed (pure)."""
    urls = re.findall(rb"<loc>\s*([^<\s]+)\s*</loc>", content)
    pages = [u.decode("utf-8", "replace").replace("&amp;", "&") for u in urls]
    return [
        u for u in pages if u.startswith(site.follow_prefixes) and re.search(site.sitemap_pattern, u, re.IGNORECASE)
    ]


def classify(site: IrSite, url: str, text: str) -> str | None:
    """The publication kind of a document link, or ``None`` if it is not one we want."""
    path = urlsplit(url).path.lower()
    if not path.endswith(DOCUMENT_EXTENSIONS):
        return None
    haystack = f"{url} {text}"
    if any(re.search(p, haystack, re.IGNORECASE) for p in site.exclude):
        return None
    for rule in site.rules:
        if re.search(rule.pattern, haystack, re.IGNORECASE):
            return rule.kind
    return None


def walk(site: IrSite, get_page: Callable[[str], bytes]) -> list[PublicationRef]:
    """Breadth-first walk of the IR pages; returns the classified document links."""
    queue = [(u, 0) for u in site.start_urls]
    for sitemap in site.sitemap_urls:
        queue += [(u, 0) for u in sitemap_pages(site, get_page(sitemap))]
    seen_pages: set[str] = set()
    found: dict[str, PublicationRef] = {}
    while queue and len(seen_pages) < site.max_pages:
        url, depth = queue.pop(0)
        if url in seen_pages:
            continue
        seen_pages.add(url)
        for link, text in extract_links(get_page(url), url):
            kind = classify(site, link, text)
            if kind:
                if link not in found:
                    found[link] = PublicationRef(
                        url=link,
                        kind=kind,
                        source="ir",
                        period_end=period_end(site, text, link),
                        title=text[:200],
                    )
            elif (
                depth < site.max_depth
                and link.startswith(site.follow_prefixes)
                and urlsplit(link).path.endswith(PAGE_EXTENSIONS)
            ):
                queue.append((link, depth + 1))
    return list(found.values())
