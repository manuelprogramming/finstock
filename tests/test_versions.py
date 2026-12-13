"""Filed versions: as-of views, restatements, amendments, and website documents changed at the same URL."""

import json

import pytest

from finstock import api, pipeline
from finstock.crawl import edgar
from finstock.crawl.archive import Archive
from finstock.crawl.http import Response
from finstock.models import Publication, PublicationRef, RawFact
from finstock.parse.kpis import kpi_row, kpi_versions, latest_kpis
from finstock.parse.normalize import fact_versions, facts_table, latest_facts
from finstock.parse.versions import restatements
from finstock.plugin import Concept

CONCEPTS = {
    "revenue": Concept("revenue", "Revenue", "income", ("us-gaap:Revenues",)),
    "income_tax": Concept("income_tax", "Tax", "income", ("us-gaap:IncomeTaxExpenseBenefit",)),
}


def filing(filed: str, kind: str = "10-K", **values: float) -> tuple[Publication, list[RawFact]]:
    pub = Publication(f"https://x/{kind}-{filed}.htm", kind, "edgar", "2019-12-31", filed, "", "sha", "raw/x.htm")
    tags = {"revenue": "us-gaap:Revenues", "income_tax": "us-gaap:IncomeTaxExpenseBenefit"}
    return pub, [RawFact(tags[k], v, "usd", "2019-01-01", "2019-12-31", "-6") for k, v in values.items()]


DOCS = [
    filing("2020-02-26", revenue=21_077e6, income_tax=1_993e6),
    filing("2021-02-25", revenue=21_077e6, income_tax=-1_993e6),  # a sign error in one filing
    filing("2022-02-24", revenue=21_365e6, income_tax=1_993e6),  # revenue reclassified
]


def test_versions_keep_every_filing_and_latest_matches_facts_table():
    versions = fact_versions(DOCS, CONCEPTS)
    assert len(versions) == 6
    latest = latest_facts(versions)
    assert latest.equals(facts_table(DOCS, CONCEPTS))
    assert latest.set_index("concept").loc["revenue", "value"] == 21_365e6


def test_as_of_sees_only_filings_made_by_then():
    versions = fact_versions(DOCS, CONCEPTS)
    then = latest_facts(versions, as_of="2021-12-31").set_index("concept")
    assert then.loc["revenue", "value"] == 21_077e6
    assert then.loc["revenue", "filed"] == "2021-02-25"
    assert latest_facts(versions, as_of="2020-01-01").empty


def test_restatements_list_value_changes_and_sign_corrections():
    found = restatements(fact_versions(DOCS, CONCEPTS)).set_index("item")
    assert found.loc["revenue", "first_value"] == 21_077e6
    assert found.loc["revenue", "first_filed"] == "2020-02-26"
    assert found.loc["revenue", "change"] == pytest.approx(21_365 / 21_077 - 1)
    assert found.loc["revenue", "kind"] == "value"
    # The first filing's sign is the majority's: nothing to report for the tax.
    assert "income_tax" not in found.index
    sign = restatements(fact_versions([DOCS[1], DOCS[2]], CONCEPTS)).set_index("item")
    assert sign.loc["income_tax", "kind"] == "sign"


def test_rounding_is_not_a_restatement():
    docs = [filing("2020-02-26", revenue=21_077.4e6), filing("2021-02-25", revenue=21_077e6)]
    assert restatements(fact_versions(docs, CONCEPTS)).empty


def test_kpi_versions_as_of_and_restatements():
    first = Publication("https://x/r1.htm", "earnings_release", "ir", "2019-12-31", "2020-01-29", "", "s", "raw/a.htm")
    later = Publication("https://x/r2.htm", "earnings_release", "ir", "2020-12-31", "2021-01-28", "", "s", "raw/b.htm")
    rows = [
        kpi_row(first, "comparable_sales", "us", 0.051, "pure", "2019-12-31", 12, "t"),
        kpi_row(later, "comparable_sales", "us", 0.050, "pure", "2019-12-31", 12, "t", note="comparison"),
    ]
    versions = kpi_versions(rows)
    assert latest_kpis(versions)["value"].item() == 0.050
    assert latest_kpis(versions, as_of="2020-06-30")["value"].item() == 0.051
    found = restatements(versions, "kpis")
    row = found.iloc[0]
    assert len(found) == 1 and (row["item"], row["segment"], row["first_value"]) == ("comparable_sales", "us", 0.051)


def test_amendments_are_crawled_by_default():
    data = {
        "form": ["10-K", "10-K/A", "8-K"],
        "accessionNumber": ["0001-24-000001", "0001-24-000002", "0001-24-000003"],
        "filingDate": ["2024-02-01", "2024-03-01", "2024-03-02"],
        "reportDate": ["2023-12-31", "2023-12-31", "2024-03-02"],
        "primaryDocument": ["k.htm", "ka.htm", "8k.htm"],
    }
    refs = edgar.parse_submissions(data, 1, edgar.DEFAULT_FORMS)
    assert [(r.kind, r.period_end) for r in refs] == [("10-K", "2023-12-31"), ("10-K/A", "2023-12-31")]


def test_api_as_of(mcd_archive):
    pipeline.extract("MCD", mcd_archive)
    assert list(api.get_financials("MCD", root=mcd_archive, as_of="2025-03-01").columns) == ["FY2023", "FY2024"]
    assert list(api.get_financials("MCD", root=mcd_archive).columns) == ["FY2023", "FY2024", "FY2025"]
    assert api.get_facts("MCD", root=mcd_archive, as_of="2024-01-01").empty
    assert (api.get_documents("MCD", root=mcd_archive, as_of="2025-03-01")["published"] <= "2025-03-01").all()
    assert len(api.get_restatements("MCD", root=mcd_archive)) == 0


# --- website documents changed at the same URL --------------------------------------------------------------------

URL = "https://investor.example.com/q4-release.htm"
REF = PublicationRef(URL, "earnings_release", "ir", "2023-12-31", "2024-01-30")


class Site:
    def __init__(self, body: bytes):
        self.body = body

    def get(self, url):
        return Response(url, 200, self.body, "text/html")


def crawl(tmp_path, monkeypatch, body: bytes, recheck: bool):
    monkeypatch.setattr("finstock.plugin.CompanyPlugin.discover", lambda self, fetch, source, since: [REF])
    return pipeline.crawl("SBUX", "ir", root=tmp_path, fetch=Site(body), recheck=recheck)


def test_recheck_keeps_both_versions_of_a_changed_document(tmp_path, monkeypatch):
    crawl(tmp_path, monkeypatch, b"<html><p>Comparable sales rose 5%.</p></html>", recheck=False)
    same = crawl(tmp_path, monkeypatch, b"<html><p>Comparable sales rose 9%.</p></html>", recheck=False)
    assert (same.skipped, same.rechecked, same.revised) == (1, 0, [])  # without --recheck nothing is fetched
    report = crawl(tmp_path, monkeypatch, b"<html><p>Comparable sales rose 9%.</p></html>", recheck=True)
    assert (report.rechecked, report.revised) == (1, [URL])
    archive = Archive(tmp_path, "SBUX")
    assert len(archive.publications()) == 1
    (new,) = archive.publications()
    assert "9%" in archive.read(new).decode() and new.published != "2024-01-30" and "revised" in new.title
    old = [p for p in archive.publications(replaced=True) if p.replaced]
    assert len(old) == 1 and "5%" in archive.read(old[0]).decode() and old[0].published == "2024-01-30"
    manifest = json.loads((tmp_path / "SBUX" / "manifest.json").read_text())
    assert sorted(bool(m["replaced"]) for m in manifest) == [False, True]


def test_recheck_ignores_a_markup_only_change(tmp_path, monkeypatch):
    crawl(tmp_path, monkeypatch, b"<html><p>Comparable sales rose 5%.</p></html>", recheck=False)
    restyled = b'<html><div class="new"><p>Comparable sales  rose 5%.</p></div></html>'
    report = crawl(tmp_path, monkeypatch, restyled, recheck=True)
    assert (report.rechecked, report.revised) == (1, [])
    assert len(Archive(tmp_path, "SBUX").publications(replaced=True)) == 1


def test_recheck_leaves_sec_filings_alone(tmp_path, monkeypatch):
    ref = PublicationRef("https://www.sec.gov/a/k.htm", "10-K", "edgar", "2023-12-31", "2024-02-01")
    monkeypatch.setattr("finstock.plugin.CompanyPlugin.discover", lambda self, fetch, source, since: [ref])
    pipeline.crawl("MCD", "edgar", root=tmp_path, fetch=Site(b"<html>one</html>"))
    report = pipeline.crawl("MCD", "edgar", root=tmp_path, fetch=Site(b"<html>two</html>"), recheck=True)
    assert (report.skipped, report.rechecked) == (1, 0)
