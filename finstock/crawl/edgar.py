"""SEC EDGAR: the official, free archive of the filings US companies also link from their IR sites.

* ``filings`` lists 10-K / 10-Q (or other forms) from the submissions API.
* ``company_facts`` loads SEC's own XBRL extraction, used only to cross-check our numbers.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from ..models import PublicationRef
from .http import Fetcher

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE_URL = "https://data.sec.gov/submissions/{name}"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"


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


def filings(fetch: Fetcher, cik: int, forms: Iterable[str] = ("10-K", "10-Q"), since: str = "") -> list[PublicationRef]:
    forms = tuple(forms)
    data = json.loads(fetch.get(SUBMISSIONS_URL.format(cik=cik)).content)
    refs = parse_submissions(data, cik, forms, since)
    for page in data.get("filings", {}).get("files", []):
        if since and page.get("filingTo", "9999") < since:
            continue
        older = json.loads(fetch.get(SUBMISSIONS_PAGE_URL.format(name=page["name"])).content)
        refs += parse_submissions(older, cik, forms, since)
    return sorted(set(refs), key=lambda r: (r.period_end or "", r.published or ""))


def company_facts(fetch: Fetcher, cik: int) -> dict:
    return json.loads(fetch.get(COMPANY_FACTS_URL.format(cik=cik)).content)
