"""Coverage of the core KPIs and guidance, and the readers that closed the gaps it found: Starbucks investor-day
targets and highlight bullets, McDonald's 2007-2009 supplements and outlooks (synthetic documents)."""

import pandas as pd
from test_kpis import doc, pub, table

from finstock import validate
from finstock.companies.mcd import guidance as mcd_guidance
from finstock.companies.mcd import kpis as mcd_kpis
from finstock.companies.sbux import guidance as sbux_guidance
from finstock.companies.sbux import kpis as sbux_kpis
from finstock.models import Publication
from finstock.parse import guidance as g
from finstock.rules import Coverage, GuidanceCoverage

# --- coverage check --------------------------------------------------------------------------------------------------


def _kpi(kpi: str, end: str, months: float | None, segment: str = "total") -> dict:
    return {"kpi": kpi, "segment": segment, "end": end, "months": months, "value": 1.0}


FACTS = pd.DataFrame({"end": ["2024-03-31", "2024-06-30", "2024-09-30"], "months": [3, 3, 3]})


def test_coverage_lists_each_missing_period():
    kpis = pd.DataFrame(
        [
            _kpi("comparable_sales", "2023-12-31", 3),
            _kpi("comparable_sales", "2024-06-30", 3),
            _kpi("comparable_sales", "2024-03-31", 3, segment="us"),  # another segment does not count
            _kpi("comparable_sales", "2024-03-31", 6),  # nor does a half year
            _kpi("comparable_sales", "2024-09-30", 3),
            _kpi("units", "2023-12-31", None),
            _kpi("units", "2024-03-31", None),
            _kpi("units", "2024-06-30", None),
            _kpi("units", "2024-09-30", None),
            _kpi("employees", "2022-12-31", None),
        ]
    )
    guidance = pd.DataFrame({"fy": [2023, 2025]})
    rules = (
        Coverage("comparable_sales", "2023-12-31"),
        Coverage("units", "2023-12-31", months=None),
        Coverage("employees", "2022-12-31", months=None, annual=True),
        GuidanceCoverage(2023),
    )
    got = {(c.name, c.period): c.status for c in validate.coverage_checks(kpis, guidance, FACTS, rules)}
    assert got == {
        ("coverage (comparable_sales, total)", "2024Q1"): "warn",
        ("coverage (units, total)", "2023Q4-2024Q3"): "ok",
        ("coverage (employees, total)", "FY2023"): "warn",  # 2024 is not over yet
        ("coverage (guidance)", "FY2024"): "warn",  # through the year after the latest quarter
    }


def test_coverage_needs_statements():
    assert validate.coverage_checks(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), (GuidanceCoverage(2020),)) == []


def test_known_gaps_name_the_checks():
    keys = validate.gap_keys(
        {("comparable_sales", "2008Q2"): "a", ("comparable_sales, us", "2008Q3"): "b", ("guidance", "FY2022"): "c"}
    )
    assert keys == {
        ("coverage (comparable_sales, total)", "2008Q2"): "a",
        ("coverage (comparable_sales, us)", "2008Q3"): "b",
        ("coverage (guidance)", "FY2022"): "c",
    }
    checks = [validate.Check("coverage (guidance)", "FY2022", "warn", "no value for this period")]
    assert "(known: c)" in validate.apply_known(checks, keys)[0].detail


# --- Starbucks: investor-day targets ---------------------------------------------------------------------------------


def _investor_day(text: str) -> tuple[Publication, bytes]:
    p = Publication(
        url="https://example.com/investor-day.htm",
        kind="investor_update",
        source="ir",
        period_end="2022-09-30",
        published=None,
        title="Investor Day",
        sha256="0",
        path="raw/x.htm",
    )
    return p, doc("<p>NEWS RELEASE</p>", f"<p>{text}</p>")


def test_investor_day_targets():
    p, content = _investor_day(
        "Starbucks hosted its Investor Day. From fiscal 2023 to fiscal 2025, Starbucks expects comparable store sales "
        "growth to be in the range of 7% to 9% annually, both globally and in the U.S., up from the previous range "
        "of 4% to 5%. The company's global store portfolio is expected to grow by roughly 7% annually on a net basis "
        "from fiscal 2023 to fiscal 2025. In the U.S., the company expects net new store growth of 3% to 4% annually "
        "from fiscal 2023 to fiscal 2025. Globally, Starbucks expects to approach 45,000 stores by the end of 2025. "
        "Starbucks China expects to operate 9,000 stores by 2025. Non-GAAP EPS growth is expected to be in the range "
        "of 15% to 20% annually through fiscal 2025. Earlier today, the company set guidance for FY24. Global comps "
        "between 5-7 percent, with revenue growth at the low end of the 10-12 percent range and earnings growth of "
        "15-20 percent."
    )
    rows, notes = sbux_guidance.targets(p, content)
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    for fy in (2023, 2024, 2025):
        assert got[("comparable_sales_us", fy)] == (0.07, 0.09)
        assert got[("net_unit_growth", fy)] == (0.07, 0.07)  # not the U.S. figure
    assert got[("comparable_sales", 2023)] == (0.07, 0.09)
    assert got[("units", 2025)] == (45000, 45000)  # not China's 9,000
    assert got[("comparable_sales", 2024)] == (0.05, 0.07)  # the FY24 guidance, stated after the 3-year range
    assert got[("revenue_growth", 2024)] == (0.10, 0.10)
    assert not any("eps" in item for item, _ in got)
    assert len(rows) == 12 and notes == []


def test_investor_day_deck_is_left_out():
    p, _ = _investor_day("")
    deck = doc("<p>FY24 GUIDANCE Comp Growth 8% 5–7% Expect to operate 9,000 stores by 2025</p>")
    assert sbux_guidance.targets(p, deck) == ([], [])


def test_ligature_lost_in_pdf_text():
    assert sbux_guidance._fiscal_text("From \x00 scal 2023 to \x00scal 2025, the \x00nancial") == (
        "From fiscal 2023 to fiscal 2025, the financial"
    )


def test_ten_year_store_goal_from_an_investor_day():
    p, _ = _investor_day("")
    table_ = g.guidance_table(
        [
            g.guidance_row(p, "units", 2030, (55000, 55000, "approximately"), "count", "55,000 stores by 2030"),
            g.guidance_row(p, "revenue_growth", 2030, (0.1, 0.12, "range"), "pure", "too far for a growth rate"),
        ]
    )
    status = {c.name: c.status for c in validate.guidance_checks(table_)}
    assert status == {"guidance reads as a range (units)": "ok", "guidance reads as a range (revenue growth)": "fail"}


# --- Starbucks: highlight bullets name no segment ---------------------------------------------------------------


def test_highlights_without_a_segment_are_the_company():
    content = doc(
        "<p>Starbucks reports results for the quarter ended December 27, 2009</p>",
        "<p>Fiscal First Quarter 2010 Highlights:</p>",
        "<p>•</p>",
        "<p>Comparable store sales increased 4% driven by 1% increase in traffic and a 4% increase in average "
        "ticket</p>",
        "<p>•</p>",
        "<p>Consolidated net revenues increased 4% to $2.7 billion</p>",
        "<p>" + "U.S. net revenues were $1.9 billion in Q1 FY10. " * 8 + "</p>",
        "<p>Comparable store sales increased 7% in the period</p>",  # after the list: no segment, no quarter
    )
    p = pub("2009-12-31")
    rows = sbux_kpis.prose_comparable(p, content)
    got = {(r["kpi"], r["segment"], r["months"]): r["value"] for r in rows}
    assert got == {
        ("comparable_sales", "total", 3): 0.04,
        ("comparable_transactions", "total", 3): 0.01,
        ("comparable_ticket", "total", 3): 0.04,
    }


# --- McDonald's: 2007-2009 --------------------------------------------------------------------------------------


def test_early_supplement_keeps_only_company_totals():
    content = doc(
        "<p>COMPARABLE SALES - McDONALD'S RESTAURANTS*</p>",
        table(
            ["% Increase"],
            ["", "Quarters Ended June 30,", "", "Six Months Ended June 30,"],
            ["", "2007", "2006", "2007", "2006"],
            ["U.S.", "5.0", "4.2", "4.7", "5.4"],
            ["Latin America", "24.2", "13.1", "19.5", "14.2"],
            ["McDonald's Restaurants", "7.4", "5.5", "6.9", "5.4"],
        ),
    )
    rows, notes = mcd_kpis.extract(pub("2007-06-30"), content)
    got = {(r["kpi"], r["segment"], r["months"], r["end"]): r["value"] for r in rows}
    assert got == {
        ("comparable_sales", "total", 3, "2007-06-30"): 0.074,
        ("comparable_sales", "total", 6, "2007-06-30"): 0.069,
    }
    assert notes == []
    assert mcd_kpis.extract(pub("2006-12-31"), content) == ([], [])  # before 2007: out of scope


def test_outlook_clause_after_while_is_another_item():
    content = doc(
        "<p>Outlook</p>",
        "<p>•Based on current interest and foreign currency exchange rates, the Company expects interest expense in "
        "2008 to increase approximately 35% compared with 2007, while 2008 interest income is expected to decrease "
        "about 20%.</p>",
        "<p>Restaurant Information</p>",
    )
    rows, _ = mcd_guidance.extract(pub("2008-03-31"), content)
    assert [(r["item"], r["fy"], r["low"]) for r in rows] == [("interest_expense_growth", 2008, 0.35)]
