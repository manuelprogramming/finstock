"""Monthly sales releases, investor-update targets, the quarter's last month in supplements, and document text."""

from test_kpis import doc, pub, table

from finstock import api
from finstock.companies.mcd import guidance, kpis
from finstock.crawl.archive import Archive
from finstock.models import Publication, PublicationRef
from finstock.parse import text
from finstock.pipeline import ExtractReport, extract_texts


def release(published: str, kind: str = "press_release") -> Publication:
    return Publication(
        url=f"https://www.sec.gov/x/{published}.htm",
        kind=kind,
        source="edgar-8k",
        period_end=published,
        published=published,
        title=f"8-K {published} (items 7.01, 9.01): EX-99 INVESTOR RELEASE",
        sha256="0",
        path="raw/x.htm",
    )


def values(rows: list[dict]) -> dict[tuple, float]:
    return {(r["kpi"], r["segment"], r["end"], r["months"]): r["value"] for r in rows}


MAY_2011 = doc(
    table(["Investor Release"], ["FOR IMMEDIATE RELEASE", "FOR MORE INFORMATION CONTACT:"]),
    table(
        ["Percent Increase", "Comparable", "Systemwide Sales"],
        ["Sales", "As", "Constant"],
        ["Month ended May 31,", "2011", "2010", "Reported", "Currency"],
        ["McDonald's Corporation", "3.1", "4.8", "12.0", "4.7"],
        ["Major Segments:"],
        ["U.S.", "2.4", "3.4", "3.2", "3.2"],
        ["Europe", "(1.5", ")", "5.7", "19.0", "4.8"],
        ["APMEA*", "4.3", "3.8", "19.0", "6.5"],
        ["Year-To-Date May 31,"],
        ["McDonald's Corporation", "5.0", "4.0", "10.0", "5.0"],
    ),
)
FEB_2007 = doc(
    table(
        ["February Comparable Sales"],
        ["Month-to-Date", "Year-to-Date"],
        ["Percent Increase/ (Decrease)", "2007", "2006", "2007", "2006"],
        ["McDonald’s Restaurants*", "5.7", "4.7", "5.3", "5.2"],
        ["Major Segments:"],
        ["U.S.", "3.1", "3.6", "3.4", "6.7"],
    )
)


def test_monthly_sales_releases():
    got = values(kpis.monthly_sales(release("2011-06-08"), MAY_2011))
    assert got[("comparable_sales", "total", "2011-05-31", 1)] == 0.031
    assert got[("comparable_sales", "europe", "2011-05-31", 1)] == -0.015
    assert got[("systemwide_sales_growth_cc", "apmea", "2011-05-31", 1)] == 0.065
    assert all(end == "2011-05-31" for _, _, end, _ in got)  # nothing from the year-to-date block
    old = values(kpis.monthly_sales(release("2007-03-08", "exhibit"), FEB_2007))
    assert old == {
        ("comparable_sales", "total", "2007-02-28", 1): 0.057,
        ("comparable_sales", "us", "2007-02-28", 1): 0.031,
    }


def test_supplement_reads_the_quarters_last_month():
    content = doc(
        "<p>COMPARABLE SALES</p>",
        table(
            ["% Increase", "Months Ended March 31,*", "Quarters Ended March 31,**"],
            ["", "2011", "2010", "2011", "2010"],
            ["U.S.", "3.6", "5.2", "4.2", "4.2"],
            ["Total", "3.6", "5.2", "4.2", "4.2"],
        ),
    )
    rows, _ = kpis.extract(pub("2011-03-31"), content)
    got = values(rows)
    assert got[("comparable_sales", "us", "2011-03-31", 1)] == 0.036
    assert got[("comparable_sales", "us", "2010-03-31", 1)] == 0.052
    assert got[("comparable_sales", "us", "2011-03-31", 3)] == 0.042


TARGETS_2023 = doc(
    table(
        ["Preliminary 2024 guidance", "Average, annual long-term financial targets beyond 2024"],
        [
            "Net restaurant unit expansion",
            "Nearly 2% of Systemwide sales growth",
            "About 2.5% of Systemwide sales growth",
        ],
        ["Operating margin", "In the mid-to-high 40% range", "Continued expansion"],
        [
            "Net new restaurant unit growth",
            "Over 4%",
            "Between 4% to 5% annually, targeting 50,000 global units by 2027",
        ],
        ["Capital expenditures", "About $2.5 billion", "Sequential increases of about $300-$500 million each year"],
    )
)
TARGETS_2026 = doc(
    table(
        ["Financial Targets"],
        [
            "Sales from unit expansion",
            "Nearly 2.5% contribution to Systemwide sales growth in 2027, moderating to about 2% by 2030",
        ],
        ["Operating margin %", "Low-to-mid 50% range by 2030"],
        ["Free cash flow conversion %", "Mid-to-high 80% range by 2030"],
    )
)


def test_investor_update_targets():
    rows, notes = guidance.targets(release("2023-12-06", "investor_update"), TARGETS_2023)
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    assert notes == []
    assert got[("unit_growth_contribution", 2024)] == (0.02, 0.02)
    assert got[("unit_growth_contribution", 2027)] == (0.025, 0.025)
    assert got[("operating_margin", 2024)] == (0.44, 0.49) and ("operating_margin", 2025) not in got
    assert got[("net_unit_growth", 2025)] == got[("net_unit_growth", 2027)] == (0.04, 0.05)  # "annually"
    assert got[("restaurants", 2027)] == (50000, 50000)
    assert got[("capex", 2024)] == (2.5e9, 2.5e9) and ("capex", 2025) not in got  # relative: left out
    rows, _ = guidance.targets(release("2026-09-23", "investor_update"), TARGETS_2026)
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    assert got == {
        ("unit_growth_contribution", 2027): (0.025, 0.025),
        ("unit_growth_contribution", 2030): (0.02, 0.02),
        ("operating_margin", 2030): (0.5, 0.56),
        ("fcf_conversion", 2030): (0.84, 0.89),
    }


def test_outlook_net_additions_and_unit_target():
    content = doc(
        "<p>Outlook</p>",
        "<p>•The Company expects approximately 2,100 net restaurant additions in 2026, targeting 50,000 global "
        "units by the end of 2028.</p>",
        "<p>•The Company expects full-year 2026 selling, general &amp; administrative expenses to decrease 2-3%, in "
        "constant currencies, due in part to certain items in 2025.</p>",
        "<p>Restaurant Information</p>",
    )
    rows, _ = guidance.extract(pub("2026-06-30"), content)
    assert {(r["item"], r["fy"], r["low"]) for r in rows} == {
        ("net_restaurant_additions", 2026, 2100),
        ("restaurants", 2028, 50000),
        ("sga_growth_cc", 2026, -0.03),  # the sentence's year, not the one in its reason
    }


def test_document_text_and_search(tmp_path):
    archive = Archive(tmp_path, "MCD")
    for url, body in (
        ("https://x/a.htm", b"<html><body><p>Loyalty members drive sales.</p><p>Other text.</p></body></html>"),
        ("https://x/b.htm", b"<html><body><p>Nothing here.</p></body></html>"),
        ("https://x/c.htm", b"<html><body><p>Loyalty members drive sales.</p><p>Other text.</p></body></html>"),
    ):
        archive.add(PublicationRef(url=url, kind="transcript", source="manual", title=url[-5:]), body, "text/html")
    report = ExtractReport()
    docs = extract_texts(archive, tmp_path, report)
    assert report.text_documents == 3 and len(list((tmp_path / "MCD" / "text").iterdir())) == 2  # stored once
    from finstock.store import save_documents

    save_documents("MCD", docs, tmp_path)
    hits = api.search_documents("MCD", r"loyalty\s+members", root=tmp_path)
    assert len(hits) == 1 and "drive sales" in hits.loc[0, "snippet"]  # a.htm and c.htm are the same text
    assert api.search_documents("MCD", "loyalty", kinds=["annual_report"], root=tmp_path).empty


def test_notes_for_thin_texts():
    assert text.note_for([], "x.xml").startswith("XBRL data")
    assert "pictures" in text.note_for(["a"] * 5, "deck.pdf")
    assert text.note_for(["word " * 100], "deck.pdf") == ""
