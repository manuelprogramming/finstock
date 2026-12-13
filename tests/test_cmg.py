"""Chipotle: readers for its results releases and 10-K text (synthetic documents modelled on Chipotle's layouts),
the 8-K period rule, relabelling on a recrawl, and the majority sign of a fact that one filing tags wrongly."""

import io
import math

import pytest

from finstock import pipeline
from finstock.companies.cmg import documents, guidance, kpis
from finstock.crawl import edgar
from finstock.crawl.archive import Archive
from finstock.crawl.http import Response
from finstock.crawl.irsite import classify
from finstock.models import Publication, PublicationRef, RawFact
from finstock.parse.guidance import parse_range
from finstock.parse.normalize import facts_table
from finstock.plugin import Concept
from finstock.registry import get_plugin


def table(*rows: list[str]) -> str:
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def doc(*parts: str) -> bytes:
    return ("<html><body>" + "".join(parts) + "</body></html>").encode()


def pub(period_end: str, kind: str = "earnings_release", title: str = "8-K (items 2.02, 9.01): EX-99.1") -> Publication:
    return Publication(
        url=f"https://www.sec.gov/x/{kind}-{period_end}.htm",
        kind=kind,
        source="edgar-8k",
        period_end=period_end,
        published=period_end,
        title=title,
        sha256="0",
        path="raw/x.htm",
    )


def values(rows: list[dict]) -> dict[tuple[str, str, float | None], float]:
    return {(r["kpi"], r["end"], r["months"]): r["value"] for r in rows}


# --- restaurant data tables ----------------------------------------------------------------------------------------


def test_unit_table_with_dashes_and_partner_restaurants():
    ends = ["Dec. 31,2025", "Sep. 30,2025", "Jun. 30,2025", "Mar. 31,2025", "Dec. 31,2024"]
    content = doc(
        "<p>The following table details company-owned restaurant unit data for the periods indicated.</p>",
        table(
            ["For the three months ended"],
            ends,
            ["Opened", "132", "84", "61", "57", "119"],
            ["Permanent closures", "(5)", "(4)", "(2)", "(2)", "(2)"],
            ["Relocations", "(1)", "(3)", "(1)", "-", "(6)"],
            ["Total", "4,042", "3,916", "3,839", "3,781", "3,726"],
            ["Average restaurant sales", "$", "3,104", "$", "3,132", "$", "3,142", "$", "3,186", "$", "3,213"],
            [
                "Comparable restaurant sales increase/(decrease)",
                "(2.5",
                "%)",
                "0.3",
                "%",
                "(4.0",
                "%)",
                "(0.4",
                "%)",
                "5.4",
                "%",
            ],
        ),  # fmt: skip
        "<p>The following table details partner-operated restaurant unit data for the periods indicated:</p>",
        table(
            ["For the three months ended"],
            ends,
            ["Opened", "7", "2", "-", "2", "1"],
            ["Total", "14", "7", "5", "5", "3"],
        ),  # fmt: skip
    )
    rows, notes = kpis.release(pub("2025-12-31"), content)
    got = values(rows)
    assert notes == []
    assert got[("units_closed_company_operated", "2025-03-31", 3)] == 2  # the relocations dash is zero
    assert got[("units_closed_company_operated", "2025-12-31", 12)] == 18  # sum of the four quarters
    assert got[("units_opened_company_operated", "2025-12-31", 12)] == 334
    assert got[("units_company_operated", "2025-12-31", None)] == 4042
    assert got[("units_licensed", "2025-12-31", None)] == 14
    assert got[("units", "2025-12-31", None)] == 4056  # company-owned + partner-operated
    assert got[("units_opened_licensed", "2025-12-31", 12)] == 11
    assert got[("units_opened", "2025-12-31", 3)] == 139
    assert got[("average_restaurant_sales", "2025-12-31", None)] == 3_104_000
    assert got[("comparable_sales", "2025-12-31", 3)] == pytest.approx(-0.025)


def test_old_unit_table_split_headers_and_no_closures_row():
    content = doc(
        "<p>Chipotle Mexican Grill, Inc. Supplemental Financial and Other Data (dollars in thousands)</p>",
        table(
            ["For the three months ended"],
            ["December 31,", "September 30,", "June 30,", "March 31,", "December 31,"],
            ["2013", "2013", "2013", "2013", "2012"],
            ["Number of restaurants opened", "56", "37", "44", "48", "60"],
            ["Number of restaurants at end of period", "1,595", "1,539", "1,502", "1,458", "1,410"],
            ["Comparable restaurant sales increases", "9.3", "%", "6.2", "%", "5.5", "%", "1.0", "%", "3.8", "%"],
        ),
    )
    got = values(kpis.release(pub("2013-12-31"), content)[0])
    assert got[("units_company_operated", "2012-12-31", None)] == 1410
    assert got[("units_closed_company_operated", "2013-12-31", 12)] == 0  # no closures row: none closed
    assert got[("units", "2013-12-31", None)] == 1595  # no partner-operated restaurants before 2024 Q2
    assert got[("comparable_sales", "2013-09-30", 3)] == pytest.approx(0.062)


def test_dates_without_separators():
    content = doc(
        "<p>Supplemental Financial Data</p>",
        table(
            ["For the three months ended"],
            ["June 30,2008", "Mar. 31,2008", "Dec. 312007", "Sept. 30,2007", "June 30,2007"],
            ["Number of company-operated restaurants opened", "49", "28", "37", "28", "32"],
        ),
    )
    ends = sorted({r["end"] for r in kpis.release(pub("2008-06-30"), content)[0]})
    assert ends == ["2007-06-30", "2007-09-30", "2007-12-31", "2008-03-31", "2008-06-30"]


def test_year_comparable_sales_and_transactions_from_the_highlights():
    content = doc(
        "<p>Chipotle Mexican Grill, Inc. Reports Fourth Quarter and</p><p>Full Year 2007 Results</p>",
        "<p>10.6% Comparable Restaurant Sales Increases for the Quarter and 10.8% for the Full Year</p>",
        "<p>Highlights for the fourth quarter of 2007 as compared to the fourth quarter of 2006 include:</p>",
        "<p>Comparable restaurant sales increased 10.6%</p>",
        "<p>Highlights for the full year 2007 as compared to full year 2006 include:</p>",
        "<p>Comparable restaurant sales increased 10.8%</p>",
        "<p>Comparable restaurant sales growth was primarily due to an increase in customer visits.</p>",
    )
    got = values(kpis.text_kpis(pub("2007-12-31"), content))
    assert got == {("comparable_sales", "2007-12-31", 3): 0.106, ("comparable_sales", "2007-12-31", 12): 0.108}
    recent = doc(
        "<p>Fourth quarter highlights, year over year:</p>",
        "<p>The increase in total revenue was driven by an 8.4% increase in comparable restaurant sales attributable"
        " to higher transactions of 7.4% and an increase in average check of 1.0%.</p>",
    )
    got = values(kpis.text_kpis(pub("2023-12-31"), recent))
    assert got[("comparable_transactions", "2023-12-31", 3)] == 0.074
    assert got[("comparable_ticket", "2023-12-31", 3)] == 0.010


def test_employees_from_the_10k():
    old = doc("<p>Employees As of December 31, 2007, we had about 18,800 employees, including 1,800 salaried.</p>")
    new = doc("<p>As of December 31, 2024, Chipotle employed 130,504 people worldwide and 1,328 contract workers.</p>")
    assert values(kpis.employees(pub("2007-12-31", "10-K"), old)) == {("employees", "2007-12-31", None): 18_800}
    assert values(kpis.employees(pub("2024-12-31", "10-K"), new)) == {("employees", "2024-12-31", None): 130_504}


# --- guidance ------------------------------------------------------------------------------------------------------


def outlook(*bullets: str) -> bytes:
    return doc("<p>Outlook</p>", *(f"<p>{b}</p>" for b in bullets), "<p>Definitions</p>")


def test_outlook_items_and_years():
    content = outlook(
        "For 2025, management is anticipating the following:",
        "•Full year comparable restaurant sales declines in the low-single digit range",
        "•315 to 345 new company-owned restaurant openings with over 80% having a Chipotlane",
        "•An estimated underlying effective full year tax rate between 25% and 27% before discrete items",
        "For 2026, management is anticipating the following:",
        "•350 to 370 new restaurant openings, including 10 to 15 international partner-operated restaurants.",
        "•Fourth quarter comparable restaurant sales growth in the mid to high-single digits",
    )
    rows, _ = guidance.extract(pub("2025-09-30"), content)
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    assert got == {
        ("comparable_sales", 2025): (-0.03, 0.0),
        ("units_opened_company_operated", 2025): (315, 345),
        ("tax_rate", 2025): (0.25, 0.27),
        ("units_opened", 2026): (350, 370),  # the quarter's comparable sales are left out
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("New restaurant openings at or above the high end of the previously announced range of 190-205", (205, None)),
        ("New restaurants openings at the lower end of the previously announced guidance of 130 to 150", (130, 130)),
        (
            "New restaurant openings slightly below the low end of the previously-disclosed range of 195 to 210",
            (None, 195),
        ),  # fmt: skip
        ("Around 200 new restaurant openings, which assumes minimal construction delays", (200, 200)),
        ("At or slightly above 200 new restaurant openings", (200, None)),
    ],
)
def test_openings_relative_to_an_earlier_range(text, expected):
    rows, _ = guidance.extract(pub("2015-06-30"), outlook("For 2015, management expects the following:", text))
    low, high = rows[0]["low"], rows[0]["high"]
    assert (None if math.isnan(low) else low, None if math.isnan(high) else high) == expected


def test_verbal_ranges():
    assert parse_range("mid-to-low 0% range", "pure")[:2] == (0.0, 0.06)  # "mid to low single digits"
    content = outlook(
        "For 2011, management expects the following:",
        "High single to low double digit comparable restaurant sales growth for the full year",
    )
    assert [(r["low"], r["high"]) for r in guidance.extract(pub("2011-06-30"), content)[0]] == [(0.07, 0.13)]


def test_long_term_unit_growth_target():
    content = doc(
        "<p>Given the healthy and improving cash on cash returns, we are building a real estate pipeline that will"
        " allow us to accelerate unit growth to be in the range of 8% to 10% per year.</p>"
    )
    rows = guidance.targets(pub("2021-12-31"), content)
    assert [(r["item"], r["fy"], r["low"], r["high"]) for r in rows] == [
        ("net_unit_growth", fy, 0.08, 0.10) for fy in range(2022, 2027)
    ]


def test_plugin_registered():
    plugin = get_plugin("CMG")
    assert plugin.unit_name == "restaurants"
    assert plugin.sources() == ["edgar", "edgar-8k", "wayback"]  # not the site itself: robots.txt disallows PDFs
    assert plugin.splits == (("2024-06-26", 50.0),)


# --- 8-K period, relabel on recrawl, majority sign -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "period"),
    [("2015-07-21", "2015-06-30"), ("2015-06-30", "2015-06-30"), ("2026-02-03", "2025-12-31")],
)
def test_results_period_includes_a_quarter_end_event_date(event, period):
    report = edgar.CurrentReport("a", "8-K", event, event, ("2.02", "9.01"))
    ref = edgar.exhibit_refs(report, [edgar.Exhibit("https://www.sec.gov/x.htm", "EX-99.1", "PRESS RELEASE", "x")])
    assert ref[0].period_end == period


def test_recrawl_corrects_the_period_of_an_archived_document(tmp_path, monkeypatch):
    class Fetch:
        def get(self, url):
            return Response(url, 200, b"<html>release</html>", "text/html")

    def refs(period):
        return [PublicationRef("https://www.sec.gov/x/ex99.htm", "earnings_release", "edgar-8k", period, "2015-07-21")]

    monkeypatch.setattr("finstock.plugin.CompanyPlugin.discover", lambda self, fetch, source, since: refs("2015-03-31"))
    pipeline.crawl("CMG", "edgar-8k", root=tmp_path, fetch=Fetch())
    monkeypatch.setattr("finstock.plugin.CompanyPlugin.discover", lambda self, fetch, source, since: refs("2015-06-30"))
    report = pipeline.crawl("CMG", "edgar-8k", root=tmp_path, fetch=Fetch())
    assert (report.skipped, report.relabelled) == (1, ["https://www.sec.gov/x/ex99.htm"])
    assert Archive(tmp_path, "CMG").get("https://www.sec.gov/x/ex99.htm").period_end == "2015-06-30"


def test_majority_sign_overrides_one_filing():
    concepts = {"income_tax": Concept("income_tax", "Tax", "income", ("us-gaap:IncomeTaxExpenseBenefit",))}

    def filing(filed: str, value: float):
        p = Publication(f"https://x/10-K-{filed}.htm", "10-K", "edgar", None, filed, "", "sha", "raw/x.htm")
        return p, [RawFact("us-gaap:IncomeTaxExpenseBenefit", value, "usd", "2018-01-01", "2018-12-31", "-3", ())]

    docs = [filing("2019-02-08", 91.9e6), filing("2020-02-05", 91.9e6), filing("2021-02-09", -91.9e6)]
    row = facts_table(docs, concepts).iloc[0]
    assert row["value"] == 91.9e6
    assert "opposite sign" in row["note"]
    tie = facts_table(docs[1:], concepts).iloc[0]
    assert tie["value"] == -91.9e6  # a tie keeps the latest filing


# --- investor-site documents from the Wayback Machine ---------------------------------------------------------------


def _pdf(text: str) -> bytes:
    """A one-page PDF whose page shows ``text``."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


STATIC = PublicationRef(
    "https://ir.chipotle.com/static-files/0000-aaaa", documents.UNCLASSIFIED, "wayback", title="0000-aaaa"
)


@pytest.mark.parametrize(
    ("text", "kind", "period"),
    [
        ("-2017- ANNUAL REPORT & PROXY STATEMENT", "annual_report", "2017-12-31"),
        ("FOOD WITH INTEGRITY SINCE 1993 ANNUAL REPORT & PROXY STATEMENT 2010", "annual_report", "2010-12-31"),
        ("Non-GAAP Reconciliations for the Third Quarter of 2016 Restaurant level", "non_gaap", "2016-09-30"),
        ("SEC Form 4 FORM 4 UNITED STATES SECURITIES AND EXCHANGE COMMISSION", "other", None),
    ],
)
def test_static_files_are_classified_by_their_first_page(text, kind, period):
    ref = documents.classify(STATIC, _pdf(text))
    assert (ref.kind, ref.period_end) == (kind, period)


def test_named_downloads_are_classified_by_name():
    def kind(name):
        return classify(documents.SITE, f"https://ir.chipotle.com/download/{name}", "")

    assert kind("Chipotle+2024+Annual+Report.pdf") == "annual_report"
    assert kind("Non-GAAP+tables+for+IR+Site+Q125+vFINAL.pdf") == "non_gaap"
    assert kind("2026_Proxy_Statement.pdf") is None
    assert kind("2021_Chipotle_Form_10-K-webhost.pdf") is None


def test_wayback_crawl_archives_the_classified_reference(tmp_path, monkeypatch):
    class Fetch:
        def get(self, url):
            return Response(url, 200, _pdf("2015 ANNUAL REPORT AND PROXY STATEMENT"), "application/pdf")

    monkeypatch.setattr(type(get_plugin("CMG")), "discover", lambda self, fetch, source, since: [STATIC])
    pipeline.crawl("CMG", "wayback", root=tmp_path, fetch=Fetch())
    pub = Archive(tmp_path, "CMG").get(STATIC.url)
    assert (pub.kind, pub.period_end) == ("annual_report", "2015-12-31")
