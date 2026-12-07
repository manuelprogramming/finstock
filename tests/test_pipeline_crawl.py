"""pipeline.crawl with a fake fetcher (no network)."""

from finstock import pipeline
from finstock.crawl.http import AccessDenied, Response
from finstock.models import PublicationRef

REFS = [
    PublicationRef("https://www.sec.gov/a/mcd-20241231.htm", "10-K", "edgar", "2024-12-31", "2025-02-25"),
    PublicationRef("https://www.sec.gov/a/mcd-20251231.htm", "10-K", "edgar", "2025-12-31", "2026-02-24"),
]


class Fetch:
    def __init__(self, deny=False):
        self.deny = deny
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        if self.deny:
            raise AccessDenied(f"{url}: 403 Forbidden")
        return Response(url, 200, f"<html>{url}</html>".encode(), "text/html")


def test_crawl_is_incremental(tmp_path, monkeypatch):
    monkeypatch.setattr("finstock.plugin.edgar.filings", lambda fetch, cik, forms, since: REFS)
    first = pipeline.crawl("MCD", "edgar", root=tmp_path, fetch=Fetch(), limit=1)
    assert (first.found, len(first.downloaded), first.skipped) == (2, 1, 0)
    fetch = Fetch()
    second = pipeline.crawl("MCD", "edgar", root=tmp_path, fetch=fetch)
    assert (len(second.downloaded), second.skipped) == (1, 1)
    assert fetch.calls == [REFS[1].url]
    assert (tmp_path / "MCD" / "manifest.json").exists()


def test_crawl_reports_blocked_site_once(tmp_path, monkeypatch):
    monkeypatch.setattr("finstock.plugin.edgar.filings", lambda fetch, cik, forms, since: REFS)
    report = pipeline.crawl("MCD", "edgar", root=tmp_path, fetch=Fetch(deny=True))
    assert len(report.errors) == 1 and "FINSTOCK_USER_AGENT" in report.errors[0]
    assert report.downloaded == []


def test_ir_crawl_blocked_by_bot_protection(tmp_path):
    report = pipeline.crawl("MCD", "ir", root=tmp_path, fetch=Fetch(deny=True))
    assert report.found == 0
    assert "normal connection" in report.errors[0]
