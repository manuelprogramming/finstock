import io
import json
import urllib.error

import pytest

from finstock.crawl import edgar, http
from finstock.crawl.archive import Archive
from finstock.crawl.irsite import IrSite, LinkRule, classify, walk
from finstock.models import PublicationRef

SUBMISSIONS = {
    "cik": "63908",
    "filings": {
        "recent": {
            "accessionNumber": ["0000063908-26-000035", "0000063908-26-000030", "0000063908-25-000059"],
            "filingDate": ["2026-02-24", "2026-02-10", "2025-11-05"],
            "reportDate": ["2025-12-31", "", "2025-09-30"],
            "form": ["10-K", "8-K", "10-Q"],
            "primaryDocument": ["mcd-20251231.htm", "x.htm", "mcd-20250930.htm"],
            "isInlineXBRL": [1, 0, 1],
        },
        "files": [],
    },
}


def test_parse_submissions_filters_forms_and_builds_archive_urls():
    refs = edgar.parse_submissions(SUBMISSIONS, 63908, ("10-K", "10-Q"))
    assert [r.kind for r in refs] == ["10-K", "10-Q"]
    assert refs[0].url == "https://www.sec.gov/Archives/edgar/data/63908/000006390826000035/mcd-20251231.htm"
    assert refs[0].period_end == "2025-12-31"
    assert edgar.parse_submissions(SUBMISSIONS, 63908, ("10-K", "10-Q"), since="2025-10-01")[0].kind == "10-K"
    assert len(edgar.parse_submissions(SUBMISSIONS, 63908, ("10-K", "10-Q"), since="2025-10-01")) == 1


class FakeFetcher:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        if url not in self.pages:
            raise http.FetchError(f"{url}: HTTP 404")
        return http.Response(url, 200, self.pages[url], "application/json")


def test_filings_follows_older_pages():
    data = json.loads(json.dumps(SUBMISSIONS))
    data["filings"]["files"] = [{"name": "CIK0000063908-submissions-001.json", "filingTo": "2017-02-06"}]
    older = {
        "accessionNumber": ["0000063908-17-000017"],
        "filingDate": ["2017-03-01"],
        "reportDate": ["2016-12-31"],
        "form": ["10-K"],
        "primaryDocument": ["mcd-12312016x10k.htm"],
        "isInlineXBRL": [0],
    }
    fetch = FakeFetcher(
        {
            edgar.SUBMISSIONS_URL.format(cik=63908): json.dumps(data).encode(),
            edgar.SUBMISSIONS_PAGE_URL.format(name="CIK0000063908-submissions-001.json"): json.dumps(older).encode(),
        }
    )
    refs = edgar.filings(fetch, 63908)
    assert [r.period_end for r in refs] == ["2016-12-31", "2025-09-30", "2025-12-31"]
    # with `since` after the old page's last filing, that page is not fetched
    fetch.calls.clear()
    edgar.filings(fetch, 63908, since="2020-01-01")
    assert len(fetch.calls) == 1


SITE = IrSite(
    start_urls=("https://ir.example.com/investors.html",),
    follow_prefixes=("https://ir.example.com/investors",),
    rules=(LinkRule("annual_report", r"annual[-_ ]?report"), LinkRule("earnings_release", r"investor[-_ ]?release")),
    exclude=(r"proxy",),
)
PAGES = {
    "https://ir.example.com/investors.html": b"""<html><body>
        <a href="/investors/financial-information.html">Financial information</a>
        <a href="https://other.example.com/investors/x.html">elsewhere</a>
        <a href="/content/dam/2024-annual-report.pdf">2024 Annual Report</a>
        <a href="mailto:ir@example.com">mail</a></body></html>""",
    "https://ir.example.com/investors/financial-information.html": b"""<html><body>
        <a href="/content/dam/q4-2025.pdf">Q4 2025 Investor Release</a>
        <a href="/content/dam/2025-proxy-annual-report.pdf">Proxy statement and annual report</a>
        <a href="/content/dam/2024-annual-report.pdf">duplicate</a>
        <a href="/content/dam/menu.pdf">Menu</a></body></html>""",
}


def test_classify():
    assert classify(SITE, "https://ir.example.com/a/2024-annual-report.pdf", "") == "annual_report"
    assert classify(SITE, "https://ir.example.com/a/annual-report.html", "") is None  # pages are not documents
    assert classify(SITE, "https://ir.example.com/a/proxy-annual-report.pdf", "") is None


def test_walk_collects_documents_within_the_site():
    visited = []

    def get_page(url):
        visited.append(url)
        return PAGES[url]

    refs = {r.url: r for r in walk(SITE, get_page)}
    assert set(refs) == {
        "https://ir.example.com/content/dam/2024-annual-report.pdf",
        "https://ir.example.com/content/dam/q4-2025.pdf",
    }
    assert refs["https://ir.example.com/content/dam/q4-2025.pdf"].kind == "earnings_release"
    assert refs["https://ir.example.com/content/dam/2024-annual-report.pdf"].period_end == "2024-12-31"
    assert "https://other.example.com/investors/x.html" not in visited


def test_archive_is_incremental_and_deduplicates(tmp_path):
    archive = Archive(tmp_path, "mcd")
    ref = PublicationRef("https://x/a.htm", "10-K", "edgar", "2025-12-31", "2026-02-24")
    pub = archive.add(ref, b"<html/>", "text/html")
    archive.add(PublicationRef("https://x/b.htm", "10-K", "edgar"), b"<html/>", "text/html")
    reopened = Archive(tmp_path, "MCD")
    assert "https://x/a.htm" in reopened and len(reopened) == 2
    assert reopened.read(reopened.publications()[0]) == b"<html/>"
    assert len(list((tmp_path / "MCD" / "raw").iterdir())) == 1
    assert pub.path.endswith(".htm")


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(b""))


def test_fetcher_reports_403_as_access_denied(monkeypatch):
    def deny(*args, **kwargs):
        raise _http_error(403)

    monkeypatch.setattr(http.urllib.request, "urlopen", deny)
    fetch = http.Fetcher(min_interval=0, respect_robots=False)
    with pytest.raises(http.AccessDenied):
        fetch.get("https://blocked.example.com/page.html")


def test_fetcher_blocked_robots_txt_blocks_the_site(monkeypatch):
    monkeypatch.setattr(http.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(_http_error(403)))
    with pytest.raises(http.AccessDenied, match="refuses automated requests"):
        http.Fetcher(min_interval=0).get("https://blocked.example.com/page.html")


def test_fetcher_rejects_non_http_urls():
    with pytest.raises(http.FetchError):
        http.Fetcher(respect_robots=False).get("file:///etc/passwd")


def test_user_agent_from_environment(monkeypatch):
    monkeypatch.setenv(http.USER_AGENT_ENV, "finstock tester@example.com")
    assert http.Fetcher().user_agent == "finstock tester@example.com"
