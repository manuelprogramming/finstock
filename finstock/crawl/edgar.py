"""SEC EDGAR: the official, free archive of the filings US companies also link from their IR sites.

* ``filings`` lists 10-K / 10-Q (or other forms) from the submissions API. Filings from before inline XBRL
  (mid-2009 to mid-2017 for large filers) carry their numbers in a separate XBRL instance document; ``filings``
  lists that too, found on the filing's index page.
* ``eight_k_exhibits`` lists the exhibits of current reports (8-K): earnings releases and their supplements
  (item 2.02), and material furnished under Regulation FD (item 7.01) such as investor-day releases and slides.
* ``company_facts`` loads SEC's own XBRL extraction, used only to cross-check our numbers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from urllib.parse import urljoin

from lxml import html

from ..models import PublicationRef
from .http import Fetcher

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
FILING_INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{accession_dashed}-index.htm"

# 8-K items worth archiving: 2.02 results of operations (the earnings release), 7.01 Regulation FD disclosure
# (investor days, investor updates, presentations), 8.01 other events (often press releases).
DEFAULT_8K_ITEMS = ("2.02", "7.01")


# Amendments (10-K/A, 10-Q/A) carry the original's period: their facts are later versions of the same values, so a
# full amendment that restates the statements wins, and one that only adds Part III or exhibits changes nothing.
DEFAULT_FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A")


def parse_submissions(data: dict, cik: int, forms: Iterable[str], since: str = "") -> list[PublicationRef]:
    """Filings of the given forms from one page of the submissions API (pure)."""
    wanted = set(forms)
    columns = data.get("filings", {}).get("recent", data)  # older pages are the bare column dict
    keys = list(columns)
    refs = []
    for row in zip(*(columns[k] for k in keys), strict=True):
        f = dict(zip(keys, row, strict=True))
        if f["form"] not in wanted or (since and (f.get("reportDate") or f["filingDate"]) < since):
            continue
        if not f.get("primaryDocument"):
            continue
        accession = f["accessionNumber"].replace("-", "")
        refs.append(
            PublicationRef(
                url=ARCHIVE_URL.format(cik=cik, accession=accession, document=f["primaryDocument"]),
                kind=f["form"],
                source="edgar",
                period_end=f.get("reportDate") or None,
                published=f["filingDate"],
                title=f"{f['form']} for period ending {f.get('reportDate')}"
                + (" (inline XBRL)" if f.get("isInlineXBRL") else ""),
            )
        )
    return refs


def parse_xbrl_only(data: dict, forms: Iterable[str], since: str = "") -> list[dict]:
    """Filings of the given forms with an XBRL instance but no inline XBRL, from one submissions page (pure)."""
    wanted = set(forms)
    columns = data.get("filings", {}).get("recent", data)
    keys = list(columns)
    out = []
    for row in zip(*(columns[k] for k in keys), strict=True):
        f = dict(zip(keys, row, strict=True))
        if f["form"] not in wanted or (since and (f.get("reportDate") or f["filingDate"]) < since):
            continue
        if f.get("isXBRL") and not f.get("isInlineXBRL"):
            out.append(f)
    return out


def parse_instance_link(content: bytes, base_url: str) -> str | None:
    """URL of the XBRL instance document (EX-101.INS) on a filing's ``-index.htm`` page (pure)."""
    doc = html.fromstring(content)
    for tr in doc.xpath('//table[@class="tableFile"]//tr[td]'):
        cells = [" ".join(td.text_content().split()) for td in tr.xpath("td")]
        hrefs = tr.xpath(".//a/@href")
        if len(cells) >= 4 and cells[3].upper() == "EX-101.INS" and hrefs:
            return urljoin(base_url, hrefs[0])
    return None


def _submission_pages(fetch: Fetcher, cik: int, since: str = "") -> Iterator[dict]:
    """The submissions API: the recent page, then older pages that reach back to ``since``."""
    data = json.loads(fetch.get(SUBMISSIONS_URL.format(cik=cik)).content)
    yield data
    for page in data.get("filings", {}).get("files", []):
        if since and page.get("filingTo", "9999") < since:
            continue
        yield json.loads(fetch.get(SUBMISSIONS_PAGE_URL.format(name=page["name"])).content)


def filings(fetch: Fetcher, cik: int, forms: Iterable[str] = DEFAULT_FORMS, since: str = "") -> list[PublicationRef]:
    """The filings' main documents, plus the XBRL instance of each filing without inline XBRL.

    Finding an instance costs one request for the filing's index page (about 30 for a company filing since 2009).
    """
    forms = tuple(forms)
    pages = list(_submission_pages(fetch, cik, since))
    refs = [r for data in pages for r in parse_submissions(data, cik, forms, since)]
    for f in (f for data in pages for f in parse_xbrl_only(data, forms, since)):
        accession = f["accessionNumber"]
        url = FILING_INDEX_URL.format(cik=cik, accession=accession.replace("-", ""), accession_dashed=accession)
        instance = parse_instance_link(fetch.get(url).content, url)
        if instance:
            refs.append(
                PublicationRef(
                    url=instance,
                    kind=f["form"],
                    source="edgar",
                    period_end=f.get("reportDate") or None,
                    published=f["filingDate"],
                    title=f"{f['form']} for period ending {f.get('reportDate')} (XBRL instance)",
                )
            )
    return sorted(set(refs), key=lambda r: (r.period_end or "", r.published or "", r.url))


@dataclass(frozen=True)
class CurrentReport:
    """An 8-K (or 8-K/A) filing from the submissions API."""

    accession: str  # with dashes, e.g. "0000063908-23-000112"
    form: str
    filed: str
    event: str  # date of the reported event (reportDate), falls back to the filing date
    items: tuple[str, ...]
    release_exhibit: str = "EX-99.1"  # the exhibit that is the earnings release in a results (2.02) filing


@dataclass(frozen=True)
class Exhibit:
    """One row of a filing's document table."""

    url: str
    type: str  # "EX-99.1", "8-K", "GRAPHIC", ...
    description: str
    document: str


Corrections = dict[str, tuple[tuple[str, ...], str]]  # accession -> (items it should report, release exhibit)


def parse_current_reports(
    data: dict, items: Iterable[str], since: str = "", corrections: Corrections | None = None
) -> list[CurrentReport]:
    """8-K / 8-K/A filings that report at least one of ``items``, from one page of the submissions API (pure).
    ``corrections`` fixes filings tagged with the wrong items (CompanyPlugin.edgar_8k_corrections)."""
    wanted = set(items)
    columns = data.get("filings", {}).get("recent", data)
    keys = list(columns)
    out = []
    for row in zip(*(columns[k] for k in keys), strict=True):
        f = dict(zip(keys, row, strict=True))
        if f["form"] not in ("8-K", "8-K/A"):
            continue
        reported = tuple(i.strip() for i in (f.get("items") or "").split(",") if i.strip())
        reported, release = (corrections or {}).get(f["accessionNumber"], (reported, "EX-99.1"))
        event = f.get("reportDate") or f["filingDate"]
        if not wanted & set(reported) or (since and event < since):
            continue
        out.append(CurrentReport(f["accessionNumber"], f["form"], f["filingDate"], event, reported, release))
    return out


def parse_filing_index(content: bytes, base_url: str) -> list[Exhibit]:
    """The documents of a filing from its ``-index.htm`` page (pure); data files (XBRL schemas) are left out."""
    doc = html.fromstring(content)
    out = []
    for table in doc.xpath('//table[@class="tableFile"]'):
        if "data files" in (table.get("summary") or "").lower():
            continue
        for tr in table.xpath(".//tr[td]"):
            cells = [" ".join(td.text_content().split()) for td in tr.xpath("td")]
            hrefs = tr.xpath(".//a/@href")
            if len(cells) < 4 or not hrefs:
                continue
            href = hrefs[0].removeprefix("/ix?doc=")  # inline XBRL viewer link -> the document itself
            url = urljoin(base_url, href)
            out.append(Exhibit(url=url, type=cells[3], description=cells[1], document=url.rsplit("/", 1)[-1]))
    return out


_PRESENTATION = re.compile(r"presentation|slides|deck|webcast", re.IGNORECASE)
_INVESTOR_EVENT = re.compile(r"investor[-_ ]?(update|day|conference|meeting)|strategy", re.IGNORECASE)
_SUPPLEMENT = re.compile(r"supplement", re.IGNORECASE)
_RELEASE = re.compile(r"release|press|announce", re.IGNORECASE)


def classify_exhibit(report: CurrentReport, exhibit: Exhibit) -> str | None:
    """Publication kind of an 8-K exhibit; ``None`` for the cover document, graphics and other non-99 exhibits."""
    if not exhibit.type.upper().startswith("EX-99"):
        return None
    text = f"{exhibit.description} {exhibit.document}"
    if _PRESENTATION.search(text):
        return "presentation"
    if "2.02" in report.items:
        return "earnings_release" if exhibit.type.upper() == report.release_exhibit else "supplement"
    if _SUPPLEMENT.search(text):
        return "supplement"
    if _INVESTOR_EVENT.search(text):
        return "investor_update"
    if _RELEASE.search(text):
        return "press_release"
    return "exhibit"


def _previous_quarter_end(day: str) -> str:
    """The last calendar quarter end on or before ``day``: the period an earnings release of ``day`` reports on.
    Some filers give the quarter end itself as the event date (Chipotle: 2015-06-30 for the Q2 2015 release)."""
    d = date.fromisoformat(day) + timedelta(days=1)
    first_of_quarter = date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)
    return (first_of_quarter - timedelta(days=1)).isoformat()


def exhibit_refs(report: CurrentReport, exhibits: Iterable[Exhibit]) -> list[PublicationRef]:
    """Classified exhibits of one 8-K as publications (pure)."""
    refs = []
    for ex in exhibits:
        kind = classify_exhibit(report, ex)
        if not kind:
            continue
        results = "2.02" in report.items
        refs.append(
            PublicationRef(
                url=ex.url,
                kind=kind,
                source="edgar-8k",
                period_end=_previous_quarter_end(report.event) if results else report.event,
                published=report.filed,
                title=f"{report.form} {report.filed} (items {', '.join(report.items)}): {ex.type} {ex.description}",
            )
        )
    return refs


def eight_k_exhibits(
    fetch: Fetcher,
    cik: int,
    since: str = "",
    items: Iterable[str] = DEFAULT_8K_ITEMS,
    corrections: Corrections | None = None,
) -> list[PublicationRef]:
    """Exhibit 99 documents of the company's 8-K filings that report one of ``items``.

    Costs one request per filing for its index page, on top of the submissions API.
    """
    items = tuple(items)
    reports = [
        r
        for data in _submission_pages(fetch, cik, since)
        for r in parse_current_reports(data, items, since, corrections)
    ]
    refs: list[PublicationRef] = []
    for report in sorted(set(reports), key=lambda r: r.filed):
        url = FILING_INDEX_URL.format(
            cik=cik, accession=report.accession.replace("-", ""), accession_dashed=report.accession
        )
        refs += exhibit_refs(report, parse_filing_index(fetch.get(url).content, url))
    return refs


def company_facts(fetch: Fetcher, cik: int) -> dict:
    return json.loads(fetch.get(COMPANY_FACTS_URL.format(cik=cik)).content)
