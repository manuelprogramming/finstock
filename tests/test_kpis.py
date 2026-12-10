"""Operating KPIs from earnings release supplements (synthetic documents modelled on McDonald's layouts)."""

import pandas as pd
import pytest

from finstock import api, cli, pipeline, validate
from finstock.companies.mcd import checks as mcd_checks
from finstock.companies.mcd import kpis as mcd
from finstock.crawl.archive import Archive
from finstock.models import Publication, PublicationRef
from finstock.parse import kpis, tables


def table(*rows: list[str]) -> str:
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def doc(*parts: str) -> bytes:
    return ("<html><body>" + "".join(parts) + "</body></html>").encode()


def pub(period_end: str, items: str = "2.02, 9.01", url: str = "https://www.sec.gov/x/exhibit992.htm") -> Publication:
    return Publication(
        url=url,
        kind="supplement",
        source="edgar-8k",
        period_end=period_end,
        published=f"{int(period_end[:4]) + (period_end[5:7] == '12')}-{'02' if period_end[5:7] == '12' else '11'}-04",
        title=f"8-K (items {items}): EX-99.2 SUPPLEMENTAL INFORMATION",
        sha256="0",
        path="raw/x.htm",
    )


# A third-quarter supplement in the current layout (2019 onwards).
Q3_2026 = doc(
    "<p>Comparable sales are driven by changes in guest counts and average check.</p>",
    table(
        ["Increase/(Decrease)"],
        ["Quarters Ended September 30,", "Nine Months Ended September 30,"],
        ["2026", "2025", "2026", "2025"],
        ["U.S.", "(0.2", ")%", "2.4", "%", "1.4", "%", "0.5", "%"],
        ["International Operated Markets", "1.4", "4.3", "2.2", "2.6"],
        ["International Developmental Licensed Markets", "4.2", "4.7", "3.2", "4.6"],
        ["Total Company", "1.5", "%", "3.6", "%", "2.1", "%", "2.2", "%"],
    ),
    # A one-row layout table (bullet point) between heading and table must not hide the heading.
    "<p>SYSTEMWIDE SALES*</p>",
    table(["•", "Systemwide sales include sales at all restaurants."]),
    table(
        ["Quarter Ended September 30, 2026", "Nine Months Ended September 30, 2026"],
        ["Inc/ (Dec)", "Inc/ (Dec) Excluding Currency Translation", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
        ["U.S.", "1", "%", "1", "%", "3", "%", "3", "%"],
        ["International Operated Markets", "3", "4", "8", "5"],
        ["International Developmental Licensed Markets", "9", "9", "10", "8"],
        ["Total Company", "4", "%", "4", "%", "6", "%", "5", "%"],
    ),
    "<p>FRANCHISED SALES</p><p>Dollars in millions</p>",
    table(
        ["Quarters Ended September 30,", "2026", "2025", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
        ["U.S.", "$", "13,582", "$", "13,376", "2", "%", "2", "%"],
        ["International Operated Markets", "11,931", "11,439", "4", "5"],
        ["International Developmental Licensed Markets", "10,113", "9,279", "9", "9"],
        ["Total", "$", "35,625", "$", "34,093", "4", "%", "5", "%"],
        ["Ownership type"],
        ["Conventional franchised", "$", "25,293", "$", "24,635", "3", "%", "3", "%"],
        ["Developmental licensed", "6,500", "5,885", "10", "11"],
        ["Foreign affiliated", "3,832", "3,573", "7", "8"],
        ["Total", "$", "35,625", "$", "34,093", "4", "%", "5", "%"],
        ["Nine Months Ended September 30,", "2026", "2025", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
        ["U.S.", "$", "39,493", "$", "38,378", "3", "%", "3", "%"],
        ["International Operated Markets", "33,885", "31,135", "9", "5"],
        ["International Developmental Licensed Markets", "28,616", "26,143", "9", "8"],
        ["Total", "$", "101,994", "$", "95,656", "7", "%", "5", "%"],
    ),
    "<p>11 Restaurant Information</p><p>SYSTEMWIDE RESTAURANTS</p>",
    table(
        ["At September 30,", "2026", "2025", "Inc/ (Dec)"],
        ["U.S.", "13,821", "13,633", "188"],
        ["International Operated Markets"],
        ["France", "1,652", "1,617", "35"],
        ["Other", "9,334", "9,026", "308"],
        ["Total International Operated Markets", "10,986", "10,643", "343"],
        ["International Developmental Licensed Markets"],
        ["China", "8,395", "7,502", "893"],
        ["Other", "13,352", "12,821", "531"],
        ["Total International Developmental Licensed Markets", "21,747", "20,323", "1,424"],
        ["Systemwide restaurants", "46,554", "44,599", "1,955"],
        ["Countries", "114", "114", "—"],
    ),
    "<p>12</p><p>SYSTEMWIDE RESTAURANTS BY TYPE</p>",
    table(
        ["At September 30,", "2026", "2025", "Inc/ (Dec)"],
        ["U.S."],
        ["Conventional franchised", "13,244", "12,966", "278"],
        ["Company-owned and operated", "577", "667", "(90", ")"],
        ["Total U.S.", "13,821", "13,633", "188"],
        ["Systemwide"],
        ["Conventional franchised", "22,930", "22,280", "650"],
        ["Developmental licensed", "9,952", "9,459", "493"],
        ["Foreign affiliated", "11,748", "10,807", "941"],
        ["Total Franchised", "44,630", "42,546", "2,084"],
        ["Company-owned and operated", "1,924", "2,053", "(129", ")"],
        ["Total Systemwide", "46,554", "44,599", "1,955"],
    ),
)


def by_key(rows: list[dict]) -> dict[tuple, float]:
    return {(r["kpi"], r["segment"], r["months"], r["end"]): r["value"] for r in rows}


def test_tables_reads_split_negatives_and_context():
    found = tables.tables(Q3_2026)
    assert len(found) == 5  # the one-row bullet table is running text
    assert found[0].rows[3].label == "U.S." and found[0].rows[3].values == (-0.2, 2.4, 1.4, 0.5)
    assert found[1].context.endswith("Systemwide sales include sales at all restaurants.")
    assert "SYSTEMWIDE SALES" in found[1].context
    assert tables.numbers("(1,234.5) — n/m 7") == [-1234.5, 0.0, None, 7.0]


def test_current_layout():
    rows, skipped = mcd.extract(pub("2026-09-30"), Q3_2026)
    assert skipped == []
    v = by_key(rows)
    assert v[("comparable_sales", "us", 3, "2026-09-30")] == -0.002
    assert v[("comparable_sales", "total", 9, "2026-09-30")] == 0.021
    assert v[("comparable_sales", "iom", 3, "2025-09-30")] == 0.043  # comparison column
    assert v[("systemwide_sales_growth", "idl", 9, "2026-09-30")] == 0.10
    assert v[("systemwide_sales_growth_cc", "total", 3, "2026-09-30")] == 0.04
    assert v[("franchised_sales", "us", 3, "2026-09-30")] == 13_582e6
    assert v[("franchised_sales", "total", 9, "2025-09-30")] == 95_656e6
    assert v[("franchised_sales_foreign_affiliated", "total", 3, "2026-09-30")] == 3_832e6
    assert v[("units", "us", None, "2026-09-30")] == 13_821
    assert v[("units", "iom/France", None, "2025-09-30")] == 1_617
    assert v[("units", "idl", None, "2026-09-30")] == 21_747
    assert v[("units", "total", None, "2026-09-30")] == 46_554
    assert v[("countries", "total", None, "2026-09-30")] == 114
    assert v[("units_company_operated", "us", None, "2025-09-30")] == 667
    assert v[("units_franchised", "total", None, "2026-09-30")] == 44_630
    assert not any("Other" in r["segment"] for r in rows)
    starts = {r["start"] for r in rows if r["months"] == 9}
    assert starts == {"2026-01-01", "2025-01-01"}


def test_layout_with_monthly_columns_and_guest_counts():
    """Until 2015 the last month came first; guest counts ("GuestCount") last; old segments."""
    content = doc(
        "<p>COMPARABLE SALES</p>",
        table(
            ["Comparable Sales % Increase / (Decrease)", "Comparable GuestCount % Increase"],
            ["Months EndedDecember 31,*", "Quarters EndedDecember 31,", "Years EndedDecember 31,", "Years Ended"],
            ["2011", "2010", "2011", "2010", "2011", "2010", "2011", "2010"],
            ["U.S.", "9.8", "2.6", "7.1", "4.4", "4.8", "3.8", "3.3", "5.3"],
            ["Europe", "10.8", "(0.5", ")", "7.3", "3.4", "5.9", "4.4", "3.4", "2.7"],
            ["Total", "9.6", "3.7", "7.5", "5.0", "5.6", "5.0", "3.7", "4.9"],
        ),
    )
    v = by_key(mcd.extract(pub("2011-12-31"), content)[0])
    assert v[("comparable_sales", "us", 3, "2011-12-31")] == 0.071
    assert v[("comparable_sales", "europe", 12, "2011-12-31")] == 0.059
    assert v[("comparable_sales", "europe", 12, "2010-12-31")] == 0.044
    assert v[("comparable_guest_counts", "total", 12, "2011-12-31")] == 0.037
    assert v[("comparable_sales", "us", 1, "2011-12-31")] == 0.098  # the month: the monthly releases skip it
    assert v[("comparable_sales", "europe", 1, "2010-12-31")] == -0.005


def test_layout_with_a_heading_per_column():
    """First quarter 2020: two months, one month, then each quarter with its own year."""
    content = doc(
        "<p>COMPARABLE SALES</p>",
        table(
            ["Increase/(Decrease)"],
            [
                "Two months ended February 29, 2020",
                "Month ended March 31, 2020",
                "Quarter ended March 31, 2020",
                "Quarter ended March 31, 2019",
            ],
            ["U.S.", "8.1", "%", "(13.4", ")%", "0.1", "%", "4.5", "%"],
            ["Total", "7.2", "%", "(22.2", ")%", "(3.4", ")%", "5.4", "%"],
        ),
    )
    v = by_key(mcd.extract(pub("2020-03-31"), content)[0])
    assert v == {
        ("comparable_sales", "us", 3, "2020-03-31"): 0.001,
        ("comparable_sales", "us", 3, "2019-03-31"): 0.045,
        ("comparable_sales", "total", 3, "2020-03-31"): -0.034,
        ("comparable_sales", "total", 3, "2019-03-31"): 0.054,
    }


@pytest.mark.parametrize("heading", ["Six Month Ended June 30, 2020", "SixMonths EndedJune 30,"])
def test_period_spellings(heading):
    content = doc(
        "<p>SYSTEMWIDE SALES*</p>",
        table(
            ["Quarter Ended June 30, 2020", heading],
            ["Inc/ (Dec)", "Inc/ (Dec) Excluding Currency", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
            ["U.S.", "(9", ")%", "(9", ")%", "(5", ")%", "(5", ")%"],
            ["Total", "(24", ")%", "(23", ")%", "(14", ")%", "(13", ")%"],
        ),
    )
    v = by_key(mcd.extract(pub("2020-06-30"), content)[0])
    assert v[("systemwide_sales_growth", "total", 3, "2020-06-30")] == -0.24
    assert v[("systemwide_sales_growth_cc", "total", 6, "2020-06-30")] == -0.13


def test_combined_table_and_second_breakdown_table_are_not_misread():
    """2007 layout: systemwide sales inside the comparable table; 2017: a quarter breakdown after the main one."""
    content = doc(
        "<p>COMPARABLE SALES</p>",
        table(
            ["% Increase"],
            ["Quarters Ended December 31,", "Years Ended December 31,"],
            ["2010", "2009", "2010", "2009"],
            ["U.S.", "3.3", "5.9", "4.5", "5.2"],
            ["Total comparable sales", "6.7", "6.3", "6.8", "5.7"],
            ["Quarter Ended December 31, 2010", "Year Ended December 31, 2010"],
            ["U.S.", "4", "4", "5", "5"],
        ),
        table(["Quarters Ended", "March 31, 2010", "June 30, 2010"], ["U.S.", "1.0", "2.0"], ["Total", "3.0", "4.0"]),
    )
    v = by_key(mcd.extract(pub("2010-12-31"), content)[0])
    assert v[("comparable_sales", "us", 3, "2010-12-31")] == 0.033
    assert v[("comparable_sales", "total", 12, "2010-12-31")] == 0.068


def test_reports_outside_scope_are_ignored():
    plugin = __import__("finstock.registry", fromlist=["get_plugin"]).get_plugin("MCD")
    assert plugin.extract_kpis(pub("2026-09-30", items="7.01, 9.01"), Q3_2026) == ([], [])
    assert mcd.extract(pub("2008-12-31"), Q3_2026) == ([], [])
    rows, skipped = mcd.extract(pub("2027-09-30"), Q3_2026)  # tables for another year
    assert rows == [] and len(skipped) == 5


def test_kpi_table_prefers_latest_report_and_notes_restatements():
    old, new = pub("2025-09-30"), pub("2026-09-30", url="https://www.sec.gov/x/new.htm")
    rows = [
        kpis.kpi_row(old, "comparable_sales", "total", 0.036, "pure", "2025-09-30", 3, "t"),
        kpis.kpi_row(new, "comparable_sales", "total", 0.035, "pure", "2025-09-30", 3, "t", note="comparison x"),
        kpis.kpi_row(old, "franchised_sales", "us", 13_376.4e6, "usd", "2025-09-30", 3, "t"),
        kpis.kpi_row(new, "franchised_sales", "us", 13_376e6, "usd", "2025-09-30", 3, "t", note="comparison x"),
    ]
    table_ = kpis.kpi_table(rows)
    comp = table_[table_["kpi"] == "comparable_sales"].iloc[0]
    assert comp["value"] == 0.035 and comp["url"] == new.url and comp["note"].startswith("restated: was 0.036")
    sales = table_[table_["kpi"] == "franchised_sales"].iloc[0]
    assert sales["note"] == "comparison x"  # $0.4M is rounding, not a restatement


def test_wide_and_checks():
    rows, _ = mcd.extract(pub("2026-09-30"), Q3_2026)
    table_ = kpis.kpi_table(rows)
    q = kpis.wide(table_, "quarterly")
    assert q.loc[("comparable_sales", "us"), "2026Q3"] == -0.002
    assert q.loc[("units", "total"), "2025Q3"] == 44_599
    assert kpis.wide(table_, "annual").empty  # no 12-month values or year-end counts in a Q3 report
    checks = validate.kpi_checks(table_, mcd_checks.KPI_RULES)
    assert checks and all(c.status == "ok" for c in checks)
    names = {c.name for c in checks}
    assert {"segments add up (units)", "segments add up (franchised sales)"} <= names
    assert "franchised + company-operated = units (total)" in names
    broken = table_.copy()
    broken.loc[(broken["kpi"] == "units") & (broken["segment"] == "us"), "value"] = 13_000
    assert any(c.status == "fail" for c in validate.kpi_checks(broken, mcd_checks.KPI_RULES))


def test_systemwide_crosscheck_against_statements():
    rows, _ = mcd.extract(pub("2026-09-30"), Q3_2026)
    table_ = kpis.kpi_table(rows)
    # Q3 systemwide growth is reported as 4%; franchised sales grew 35,625 / 34,093.
    facts = pd.DataFrame(
        {
            "concept": ["company_operated_sales"] * 2,
            "end": ["2026-09-30", "2025-09-30"],
            "months": [3.0, 3.0],
            "value": [2_480e6, 2_563e6],
        }
    )
    check = mcd_checks.systemwide_crosscheck(table_, facts)
    assert len(check) == 1 and check[0].status == "ok" and "4.0% computed" in check[0].detail


def test_pipeline_api_and_cli(mcd_archive, capsys):
    archive = Archive(mcd_archive, "MCD")
    p = pub("2026-09-30")
    ref = PublicationRef(p.url, "supplement", "edgar-8k", p.period_end, p.published, p.title)
    archive.add(ref, Q3_2026, "text/html")
    _, report = pipeline.extract("MCD", mcd_archive)
    assert report.kpi_documents == 1 and report.kpis > 50 and report.facts > 0
    assert (mcd_archive / "MCD" / "kpis.csv").exists()
    q = api.get_kpis("MCD", root=mcd_archive)
    assert q.loc[("franchised_sales", "total"), "2026Q3"] == 35_625e6
    assert api.labels("MCD")["iom"] == "International Operated Markets"
    assert set(api.get_kpi_facts("MCD", mcd_archive).columns) == set(kpis.KPI_COLUMNS)
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", "--quarterly", "--kpis", "--last", "2"]) == 0
    out = capsys.readouterr().out
    assert "[Comparable sales growth]" in out and "-0.2%" in out and "France" not in out
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", "--quarterly", "--kpis", "--countries"]) == 0
    assert "  France" in capsys.readouterr().out


def test_months_before_and_year_before():
    assert kpis.months_before("2026-09-30", 9) == "2026-01-01"
    assert kpis.months_before("2026-12-31", 12) == "2026-01-01"
    assert kpis.months_before("2026-06-30", 3) == "2026-04-01"
    assert kpis.year_before("2024-02-29") == "2023-02-28"
