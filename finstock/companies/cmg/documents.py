"""Chipotle's investor-site documents, from the Wayback Machine.

ir.chipotle.com's ``robots.txt`` disallows its PDFs and its listings are drawn by JavaScript, so the site itself
is not crawled; at the user's request the archived copies are (``crawl CMG --source wayback``). Two places hold
them:

- ``/download/<name>.pdf`` (since 2021): named files, classified by name like any IR site. Only the annual reports
  and the non-GAAP reconciliations are taken; 10-K and proxy copies are in the SEC filings.
- ``/static-files/<uuid>`` (captured in 2018, the site of 2016-2018): no name to classify by, so every PDF is
  downloaded and ``classify`` reads its first page. Annual reports (with the shareholder letter, FY2005-FY2017) and
  non-GAAP reconciliations get their kind and year; copies of SEC filings, charters and codes are kept as
  ``other`` (stored once, so a later crawl skips them). Three reports are images without text: their year comes
  from the PDF's creation date (printed in the spring after the fiscal year).
"""

from __future__ import annotations

import io
import json
import logging
import re
from dataclasses import replace
from urllib.parse import urlencode

from ...crawl import wayback
from ...crawl.http import Fetcher
from ...crawl.irsite import IrSite, LinkRule
from ...models import PublicationRef
from ...parse import text as doc_text

UNCLASSIFIED = "ir_document"  # a static file before its first page is read
STATIC_PREFIX = "ir.chipotle.com/static-files/"

SITE = IrSite(
    start_urls=("https://ir.chipotle.com/",),
    follow_prefixes=("https://ir.chipotle.com/",),
    document_prefixes=("ir.chipotle.com/download/",),
    rules=(
        LinkRule("annual_report", r"annual[-_+ ]?report"),
        LinkRule("non_gaap", r"non[-_+ ]?gaap"),
    ),
    exclude=(r"proxy", r"10-?k", r"eeo"),
)

_ANNUAL = re.compile(r"(20\d\d)\W{0,3}annual\s+report|annual\s+report\b.{0,30}?(20\d\d)", re.IGNORECASE)
_NON_GAAP = re.compile(
    r"non-gaap reconciliations?\s+for\s+the\s+(first|second|third|fourth)\s+quarter\s+of\s+(20\d\d)", re.IGNORECASE
)
_QUARTER_END = {"first": "03-31", "second": "06-30", "third": "09-30", "fourth": "12-31"}


def static_files(fetch: Fetcher) -> list[PublicationRef]:
    """Every archived PDF under /static-files/ (Excel and XML files there are XBRL renderings of the filings)."""
    params = {
        "url": STATIC_PREFIX + "*",
        "output": "json",
        "fl": "timestamp,original",
        "filter": ["statuscode:200", "mimetype:application/pdf"],
        "collapse": "urlkey",
    }
    rows = json.loads(fetch.get(f"{wayback.CDX_URL}?{urlencode(params, doseq=True)}").content or b"[]")
    refs = {}
    for timestamp, original in rows[1:]:
        url = wayback.canonical_url(original)
        refs.setdefault(
            url,
            PublicationRef(
                url=url,
                kind=UNCLASSIFIED,
                source="wayback",
                title=url.rsplit("/", 1)[-1],
                fetch_url=wayback.SNAPSHOT_URL.format(timestamp=timestamp, url=original),
            ),
        )
    return list(refs.values())


def classify(ref: PublicationRef, content: bytes) -> PublicationRef:
    """Kind, period and title of a static file from its first page (other documents pass unchanged)."""
    if ref.kind != UNCLASSIFIED:
        return ref
    try:
        pages = doc_text.document_text(content, "x.pdf")
    except Exception:  # not a readable PDF
        pages = []
    first = " ".join(" ".join(pages[:1]).split())
    if m := _ANNUAL.search(first[:200]):
        year = m.group(1) or m.group(2)
        return replace(ref, kind="annual_report", period_end=f"{year}-12-31", title=first[:80])
    if m := _NON_GAAP.search(first[:200]):
        quarter, year = m.groups()
        return replace(ref, kind="non_gaap", period_end=f"{year}-{_QUARTER_END[quarter.lower()]}", title=first[:80])
    if not first and (year := _image_report_year(content)):
        title = f"{year} Annual Report (pictures only; year from the PDF's creation date)"
        return replace(ref, kind="annual_report", period_end=f"{year}-12-31", title=title)
    return replace(ref, kind="other", title=first[:80] or ref.title)


def _image_report_year(content: bytes) -> int | None:
    """Fiscal year of a long PDF without text, made in the first half of the next year (an annual report)."""
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = PdfReader(io.BytesIO(content))
        created = str((reader.metadata or {}).get("/CreationDate", ""))
        pages = len(reader.pages)
    except Exception:
        return None
    m = re.match(r"D:(20\d\d)(\d\d)", created)
    if not m or pages < 40 or int(m.group(2)) > 6:
        return None
    return int(m.group(1)) - 1
