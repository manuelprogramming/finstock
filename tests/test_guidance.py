"""Guidance from the Outlook section of the supplements, and how it compares with reported results."""

import math

import pandas as pd
import pytest
from test_kpis import doc, pub

from finstock import validate
from finstock.companies.mcd import checks as mcd_checks
from finstock.companies.mcd import guidance as mcd
from finstock.parse import guidance as g
from finstock.rules import CountChange

OUTLOOK_Q4 = doc(
    "<p>Outlook</p>",  # an earlier mention, e.g. in a table of contents
    "<p>Some other section</p>",
    "<p>Outlook</p>",
    "<p>While the Company does not provide specific guidance on earnings per share, the following information is "
    "provided to assist in forecasting the Company's future results.</p>",
    "<p>•The Company expects 2025 capital expenditures to be between $3.0 and $3.2 billion, with the majority "
    "directed towards new restaurant unit expansion.</p>",
    "<p>•The Company expects the effective income tax rate for the full year 2025 to be between 20% and 22%. "
    "Some volatility may result in a quarterly tax rate outside of this range.</p>",
    "<p>•The Company expects 2025 operating margin percent to be in the mid-to-high 40% range.</p>",
    "<p>•The Company expects to achieve a free cash flow conversion rate in the low-to-mid 80% range.</p>",
    "<p>•The Company expects full year 2025 selling, general and administrative expenses of about 2.2% of "
    "Systemwide sales.</p>",
    "<p>•Based on current interest and foreign currency exchange rates, the Company expects interest expense for "
    "the full year 2025 to decrease about 1% to 3%.</p>",
    "<p>•The Company expects net restaurant unit expansion will contribute slightly over 2% to 2025 Systemwide sales "
    "growth, in constant currencies.</p>",
    "<p>Globally, the Company expects to open approximately 2,200 restaurants.</p>",
    "<p>•The Company expects the effective income tax rate for the fourth quarter to be about 21%.</p>",
    "<p>Restaurant Information</p>",
    "<p>The Company expects capital expenditures for 2030 to be $9.9 billion.</p>",  # after the section
)


def test_parse_range():
    assert g.parse_range("to be between $2.2 and $2.4 billion", "usd") == (2.2e9, 2.4e9, "range")
    assert g.parse_range("to be approximately $2.4 billion", "usd") == (2.4e9, 2.4e9, "approximately")
    assert g.parse_range("to be in the 31%-33% range", "pure") == (0.31, 0.33, "range")
    assert g.parse_range("to be at the high end of the existing 31%-33% range", "pure") == (0.33, 0.33, "high end")
    assert g.parse_range("in the low-to-mid 40% range", "pure") == (0.40, 0.46, "low-to-mid")
    assert g.parse_range("in the mid 40% range", "pure") == (0.44, 0.46, "mid")
    assert g.parse_range("to decrease about 1-2% in constant currencies", "pure") == (-0.02, -0.01, "range")
    assert g.parse_range("to decrease about 4% in constant currencies", "pure") == (-0.04, -0.04, "about")
    assert g.parse_range("to be relatively flat in constant currencies", "pure") == (0.0, 0.0, "flat")
    assert g.parse_range("to increase slightly compared with 2009", "pure") == (0.0, 0.02, "slightly")
    assert g.parse_range("to add 1.5 to 2 percentage points to growth", "pure") == (0.015, 0.02, "range")
    low, high, qualifier = g.parse_range("a free cash flow conversion rate greater than 90%", "pure")
    assert (low, qualifier) == (0.9, "greater than") and math.isnan(high)
    assert g.parse_range("net additions of between 1,200 - 1,300 traditional restaurants", "count") == (
        1200,
        1300,
        "range",
    )
    assert g.parse_range("no figure here", "pure") is None


def test_outlook_section():
    rows, notes = mcd.extract(pub("2024-12-31"), OUTLOOK_Q4)
    assert notes == []
    got = {r["item"]: (r["fy"], r["low"], r["high"]) for r in rows}
    assert got["capex"] == (2025, 3.0e9, 3.2e9)
    assert got["tax_rate"] == (2025, 0.20, 0.22)  # not the fourth-quarter rate
    assert got["operating_margin"] == (2025, 0.44, 0.49)
    assert got["fcf_conversion"] == (2025, 0.80, 0.86)  # no year in the sentence: a Q4 report speaks of the next
    assert got["sga_pct_systemwide"] == (2025, 0.022, 0.022)
    assert got["interest_expense_growth"] == (2025, -0.03, -0.01)
    assert got["unit_growth_contribution"][:2] == (2025, 0.02) and math.isnan(got["unit_growth_contribution"][2])
    assert got["units_opened"] == (2025, 2200, 2200)
    assert len(rows) == 8  # nothing from after the section


def test_year_from_the_section_not_the_introduction():
    content = doc(
        "<p>Outlook</p>",
        "<p>The Company expects many of the challenges faced in 2013 to persist in 2014.</p>",
        "<p>The Company expects net additions of between 1,000-1,100 restaurants.</p>",
        "<p>Cautionary Statement</p>",
    )
    rows, _ = mcd.extract(pub("2014-03-31"), content)
    assert [(r["item"], r["fy"]) for r in rows] == [("units_net_opened", 2014)]


def test_compare_with_actuals():
    p1, p2 = pub("2023-12-31", url="https://x/q4.htm"), pub("2024-06-30", url="https://x/q2.htm")
    rows = [
        g.guidance_row(p1, "capex", 2024, (2.5e9, 2.7e9, "range"), "usd", "a"),
        g.guidance_row(p2, "capex", 2024, (2.6e9, 2.8e9, "range"), "usd", "b"),
        g.guidance_row(p1, "tax_rate", 2024, (0.20, 0.22, "range"), "pure", "c"),
        g.guidance_row(p1, "operating_margin", 2024, (0.45, 0.45, "about"), "pure", "d"),
        g.guidance_row(p1, "fcf_conversion", 2024, (0.9, math.nan, "greater than"), "pure", "e"),
    ]
    table = g.guidance_table(rows)
    actual = pd.DataFrame(
        {2024: [2.775e9, 0.23, 0.454, 0.81]}, index=["capex", "tax_rate", "operating_margin", "fcf_conversion"]
    )
    out = g.compare(table, actual).set_index("item")
    assert out.loc["capex", "revisions"] == 1 and out.loc["capex", "statements"] == 2
    assert (out.loc["capex", "vs_first"], out.loc["capex", "vs_latest"]) == ("above", "within")
    assert out.loc["tax_rate", "vs_latest"] == "above"
    assert out.loc["operating_margin", "vs_latest"] == "within"  # "about 45%": within half a point
    assert out.loc["fcf_conversion", "vs_latest"] == "below"


def test_actuals_from_statements():
    annual = pd.DataFrame(
        {"FY2023": [2.357e9, 1.0e9, 2.8e9, 1e10], "FY2024": [2.775e9, 1.1e9, 2.9e9, 1e10]},
        index=["capex", "interest_expense", "sga", "company_operated_sales"],
    )
    metrics = pd.DataFrame({"FY2023": [0.2], "FY2024": [0.21]}, index=["tax_rate"])
    kpis = pd.DataFrame(
        {"FY2023": [1.2e11, 41800], "FY2024": [1.2e11, 43400]},
        index=pd.MultiIndex.from_tuples([("franchised_sales", "total"), ("units", "total")]),
    )
    out = g.actuals(annual, metrics, kpis, mcd_checks.guidance_actuals(annual, kpis))
    assert out.loc["capex", 2024] == 2.775e9
    assert out.loc["interest_expense_growth", 2024] == pytest.approx(0.1)
    assert out.loc["sga_pct_systemwide", 2024] == pytest.approx(2.9e9 / 1.3e11)
    assert out.loc["units_net_opened", 2024] == 1600


def test_guidance_checks():
    p = pub("2024-12-31")
    table = g.guidance_table(
        [
            g.guidance_row(p, "tax_rate", 2025, (0.20, 0.22, "range"), "pure", "ok"),
            g.guidance_row(p, "operating_margin", 2025, (0.49, 0.44, "range"), "pure", "reversed"),
            g.guidance_row(p, "capex", 2031, (3e9, 3e9, "about"), "usd", "far year"),
        ]
    )
    status = {c.name.split("(")[1].rstrip(")"): c.status for c in validate.guidance_checks(table)}
    assert status == {"tax rate": "ok", "operating margin": "fail", "capex": "fail"}


def test_openings_from_the_10k():
    from finstock.companies.mcd import kpis

    content = doc(
        "<p>In 2014, the Company opened 1,298 traditional restaurants and 18 satellite restaurants (small, "
        "limited-menu restaurants for which the land and building are generally leased), and closed 317 traditional "
        "restaurants and 170 satellite restaurants. In 2013, the Company opened 1,393 traditional restaurants and 45 "
        "satellite restaurants and closed 295 traditional restaurants and 194 satellite restaurants.</p>",
        "<p>In 2018, the Company opened 1,081 restaurants and closed 467 restaurants.</p>",
    )
    p = pub("2014-12-31")
    rows = {(r["kpi"], r["fy"]): r["value"] for r in kpis.openings(p, content)}
    assert rows[("units_opened", 2014)] == 1316
    assert rows[("units_closed", 2014)] == 487
    assert rows[("units_opened", 2013)] == 1438
    assert rows[("units_opened", 2018)] == 1081


def test_sga_growth_from_the_text():
    from finstock.companies.mcd import kpis

    def growth(text: str, end: str = "2011-12-31") -> float | None:
        rows = kpis.sga_text(pub(end), doc(f"<p>{text}</p>"))
        return rows[0]["value"] if rows else None

    q_and_year = (
        "Selling, general &amp; administrative expenses decreased 1% (1% in constant currencies) for the quarter"
    )
    assert growth(q_and_year + " and increased 3% (flat in constant currencies) for the year.") == 0.0
    assert growth(q_and_year + " and decreased 5% (2% in constant currencies) for the year.") == -0.02
    assert (
        growth(
            "Selling, general and administrative expenses increased 1% (decreased 3% in constant currencies) "
            "for the year."
        )
        == -0.03
    )
    assert (
        growth(
            "Selling, general and administrative expenses increased $41 million, or 1% (1% in constant "
            "currencies) for the year."
        )
        == 0.01
    )
    assert growth(q_and_year + " and increased 3% (flat in constant currencies) for the year.", "2011-09-30") is None


def test_openings_and_unit_growth_actuals():
    kpis = pd.DataFrame(
        {"FY2024": [1.2e11, 43400, 2116, 0.02, -0.001]},
        index=pd.MultiIndex.from_tuples(
            [
                ("franchised_sales", "total"),
                ("units", "total"),
                ("units_opened", "total"),
                ("systemwide_sales_growth_cc", "total"),
                ("comparable_sales", "total"),
            ]
        ),
    )
    out = g.actuals(pd.DataFrame(), pd.DataFrame(), kpis, mcd_checks.guidance_actuals(pd.DataFrame(), kpis))
    assert out.loc["units_opened", 2024] == 2116
    assert out.loc["unit_growth_contribution", 2024] == pytest.approx(0.021)
    # derived from whole-percent growth: a point away still counts as within
    guidance = g.guidance_table(
        [g.guidance_row(pub("2023-12-31"), "unit_growth_contribution", 2024, (0.03, 0.03, "about"), "pure", "x")]
    )
    assert g.compare(guidance, out).loc[0, "vs_latest"] == "within"


def test_openings_less_closings_check():
    def kpi(name: str, value: float, end: str, months: float | None) -> dict:
        return {
            "kpi": name,
            "segment": "total",
            "value": value,
            "end": end,
            "months": months,
            "filed": end,
            "url": "u",
            "note": "",
        }

    kpis = pd.DataFrame(
        [
            kpi("units", 36258, "2013-12-31", None),
            kpi("units", 36258 + 829, "2014-12-31", None),
            kpi("units_opened", 1316, "2014-12-31", 12),
            kpi("units_closed", 487, "2014-12-31", 12),
        ]
    )
    (check,) = validate.kpi_checks(kpis, [r for r in mcd_checks.KPI_RULES if isinstance(r, CountChange)])
    assert check.status == "ok"


def test_parse_range_call_wording():
    def read(text):
        return g.parse_range(g.normalize(text), "pure")

    assert read("Global and US comps of low-single digit decline to flat") == (-0.03, 0.0, "decline to flat")
    assert read("China comp of single-digit decline") == (-0.09, -0.01, "single-digit decline")
    assert read("a mid-single-digit decline")[:2] == (-0.06, -0.04)
    low, high, qualifier = read("global comp growth to 5% or better")
    assert (low, qualifier) == (0.05, "at least") and math.isnan(high)
    assert read("in the range of 10% to 12% albeit at the low-end of the range") == (0.1, 0.1, "low end")
    assert read("at the low end of our previous guidance range of 8% to 10%") == (0.08, 0.08, "low end")


def test_same_statement_twice_in_a_day():
    from finstock.models import Publication

    release = Publication("https://x/r.htm", "earnings_release", "edgar-8k", "2024-03-31", "2024-04-30", "", "0", "x")
    copy = Publication("https://x/c.pdf", "earnings_release", "ir", "2024-03-31", "2024-04-30", "", "0", "x")
    rows = [g.guidance_row(p, "capex", 2024, (3e9, 3e9, "approximately"), "usd", "capex") for p in (release, copy)]
    rows.append(g.guidance_row(copy, "capex", 2025, (3e9, 3e9, "approximately"), "usd", "capex"))
    assert len(g.guidance_table(rows)) == 2
