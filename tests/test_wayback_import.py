"""The ``wayback`` source and ``finstock import`` (no network)."""

import json

import pytest

from finstock import cli, pipeline
from finstock.crawl import irsite, wayback
from finstock.crawl.archive import Archive
from finstock.crawl.http import Response
from finstock.registry import get_plugin

PDF = "corporate.mcdonalds.com/content/dam/sites/corp/nfl/pdf/"
CDX = [
    ["timestamp", "original", "statuscode"],
    ["20240509120000", f"https://{PDF}Investor%20Overview%20Deck%20v2024.4.8.pdf", "200"],
    ["20250716000000", f"https://{PDF}McD%20-%202024%20Annual%20Report%20to%20Shareholders.pdf?utm_source=x", "200"],
    [
        "20250415000000",
        f"http://{PDF.replace('.com/', '.com:80/')}McD%20-%202024%20Annual%20Report%20to%20Shareholders.pdf",
        "200",
    ],
    ["20261105000000", f"https://{PDF}McD_InvestorDay_2026_Supporting%20Slides.pdf", "200"],
    ["20221202000000", f"https://{PDF}Investor_Update_Transcript_vF.pdf", "200"],
    ["20261107000000", f"https://{PDF}McDonalds_PurposeImpact_ProgressReport_2025.pdf", "200"],
    ["20240617000000", f"https://{PDF}2024%20Annual%20Meeting%20Voting%20Results%208-K.pdf", "200"],
    ["20240101000000", f"https://{PDF}logo.png", "200"],
]


def site():
    return get_plugin("MCD").ir_site


def test_parse_cdx_classifies_and_deduplicates():
    refs = {r.title: r for r in wayback.parse_cdx(CDX, site())}
    assert set(refs) == {
        "Investor Overview Deck v2024.4.8.pdf",
        "McD - 2024 Annual Report to Shareholders.pdf",
        "McD_InvestorDay_2026_Supporting Slides.pdf",
        "Investor_Update_Transcript_vF.pdf",
    }
    deck = refs["Investor Overview Deck v2024.4.8.pdf"]
    assert (deck.kind, deck.source, deck.period_end) == ("presentation", "wayback", "2024-12-31")
    assert deck.url == f"https://{PDF}Investor%20Overview%20Deck%20v2024.4.8.pdf"
    assert deck.fetch_url == f"https://web.archive.org/web/20240509120000id_/{deck.url}"
    report = refs["McD - 2024 Annual Report to Shareholders.pdf"]
    # Query string and port are dropped from the identity; the first listed capture is the one downloaded.
    assert report.url == f"https://{PDF}McD%20-%202024%20Annual%20Report%20to%20Shareholders.pdf"
    assert report.kind == "annual_report" and "20250716000000id_" in report.fetch_url
    assert refs["Investor_Update_Transcript_vF.pdf"].kind == "transcript"


def test_parse_cdx_since_and_empty():
    # Documents without a year in their name are kept, as in the ``ir`` source.
    assert {r.period_end for r in wayback.parse_cdx(CDX, site(), since="2026-01-01")} == {"2026-12-31", None}
    assert wayback.parse_cdx([], site()) == []


def test_cdx_query_is_a_prefix_search():
    q = wayback.cdx_query(f"https://{PDF}")
    assert q.startswith(wayback.CDX_URL) and "corp%2Fnfl%2Fpdf%2F%2A" in q and "statuscode%3A200" in q


class Fetch:
    def __init__(self):
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        if url.startswith(wayback.CDX_URL):
            return Response(url, 200, json.dumps(CDX).encode(), "application/json")
        return Response(url, 200, b"%PDF-1.7 " + url.encode() + b"\n%%EOF\n", "application/pdf")


def test_wayback_crawl_downloads_snapshots_under_original_urls(tmp_path):
    fetch = Fetch()
    report = pipeline.crawl("MCD", "wayback", root=tmp_path, fetch=fetch)
    assert (report.found, len(report.downloaded), report.errors) == (4, 4, [])
    assert all(c.startswith("https://web.archive.org/") for c in fetch.calls)
    pubs = Archive(tmp_path, "MCD").publications()
    assert all(p.url.startswith("https://corporate.mcdonalds.com/") and "id_/" in p.fetch_url for p in pubs)
    assert all(p.path.endswith(".pdf") for p in pubs)
    again = pipeline.crawl("MCD", "wayback", root=tmp_path, fetch=Fetch())
    assert (len(again.downloaded), again.skipped) == (0, 4)


def test_import_guesses_kind_and_year_and_is_idempotent(tmp_path):
    doc = tmp_path / "Investor Overview Deck v2026.5.13.pdf"
    doc.write_bytes(b"%PDF-1.7 deck")
    pub, new = pipeline.import_file("MCD", doc, root=tmp_path / "data")
    assert new and (pub.kind, pub.source, pub.period_end) == ("presentation", "manual", "2026-12-31")
    assert pub.url.startswith("local:sha256:") and pub.path.endswith(".pdf") and pub.fetch_url == doc.as_uri()
    assert pipeline.import_file("MCD", doc, root=tmp_path / "data") == (pub, False)


def test_import_with_url_is_skipped_by_wayback_crawl(tmp_path):
    doc = tmp_path / "slides.pdf"
    doc.write_bytes(b"%PDF-1.7 slides")
    url = f"https://{PDF}McD_InvestorDay_2026_Supporting%20Slides.pdf"
    pub, _ = pipeline.import_file("MCD", doc, kind="presentation", url=url, root=tmp_path / "data")
    assert pub.url == url and pub.period_end is None
    report = pipeline.crawl("MCD", "wayback", root=tmp_path / "data", fetch=Fetch())
    assert (len(report.downloaded), report.skipped) == (3, 1)


def test_import_unknown_kind_needs_flag(tmp_path, capsys):
    doc = tmp_path / "notes.pdf"
    doc.write_bytes(b"%PDF-1.7")
    with pytest.raises(ValueError, match="--kind"):
        pipeline.import_file("MCD", doc, root=tmp_path / "data")
    assert cli.main(["--data", str(tmp_path / "data"), "import", "MCD", str(doc), "--kind", "other"]) == 0
    assert "imported: other" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Dividend_Release-Q118 (1).pdf", "2018-03-31"),
        ("Q4-23 Dividend Release.pdf", "2023-12-31"),
        ("MCD - Q4'26 Dividend Release.pdf", "2026-12-31"),
        ("Q3.21 Dividend Release.pdf", "2021-09-30"),
        ("MCD Q326 - Exhibit 99.1.pdf", "2026-09-30"),
        ("2026 Q1 Dividend Release .pdf", "2026-12-31"),
        ("Investor Overview Deck v2025.6.2.pdf", "2025-12-31"),
        ("McDonald's Investor Overview Deck.pdf", None),
    ],
)
def test_period_end_from_name(name, expected):
    assert irsite.period_end(site(), name) == expected


def test_only_investor_fact_sheets_are_presentations():
    assert irsite.classify(site(), "x/McD_IU_FactSheet_Nov_2020.pdf", "McD_IU_FactSheet_Nov_2020.pdf")
    assert irsite.classify(site(), "x/Food Safety Fact Sheet.pdf", "Overall Food Safety Fact Sheet.pdf") is None


class TruncatingFetch(Fetch):
    """The first capture of the annual report is cut off; an older capture of it is whole."""

    def get(self, url):
        self.calls.append(url)
        if url.startswith(wayback.CDX_URL) and "Annual" in url and "collapse" not in url:
            rows = [
                ["timestamp", "original", "length"],
                ["20240101000000", ANNUAL, "900"],
                ["20250716000000", ANNUAL, "500"],
            ]
            return Response(url, 200, json.dumps(rows).encode(), "application/json")
        if url.startswith(wayback.CDX_URL):
            return Response(url, 200, json.dumps(CDX).encode(), "application/json")
        whole = "20240101000000" in url or "Annual" not in url
        return Response(url, 200, b"%PDF-1.7 " + url.encode() + (b"\n%%EOF\n" if whole else b""), "application/pdf")


ANNUAL = f"https://{PDF}McD%20-%202024%20Annual%20Report%20to%20Shareholders.pdf"


def test_cut_off_capture_is_replaced_by_a_whole_one(tmp_path):
    fetch = TruncatingFetch()
    report = pipeline.crawl("MCD", source="wayback", root=tmp_path, fetch=fetch)
    assert report.errors == []
    archive = Archive(tmp_path, "MCD")
    pub = next(p for p in archive.publications() if p.kind == "annual_report")
    assert b"20240101000000" in archive.read(pub) and archive.complete(pub.url)
    # A second crawl finds everything whole and downloads nothing.
    assert pipeline.crawl("MCD", source="wayback", root=tmp_path, fetch=TruncatingFetch()).downloaded == []
