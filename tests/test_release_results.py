"""Segment results from earnings release supplements: revenues, margins, operating income, currency effects."""

import pandas as pd
from test_kpis import doc, pub, table

from finstock import validate
from finstock.companies.mcd import checks as mcd_checks
from finstock.companies.mcd import kpis as mcd
from finstock.parse import kpis

SEGS = ["U.S.", "International Operated Markets", "International Developmental Licensed Markets & Corporate"]

Q3_2026 = doc(
    "<p>IMPACT OF FOREIGN CURRENCY TRANSLATION</p><p>Dollars in millions, except per share data</p>",
    table(
        ["Currency Translation Benefit/ (Cost)"],
        ["Quarters Ended September 30,", "2026", "2025", "2026"],
        ["Revenues", "$", "7,157", "$", "7,078", "$", "1"],
        ["Operating income", "3,595", "3,357", "(8", ")"],
        ["Earnings per share &#8211; diluted", "$", "3.40", "$", "3.18", "$", "(0.01", ")"],
    ),
    "<p>REVENUES</p><p>Dollars in millions</p>",
    table(
        ["Quarters Ended September 30,", "2026", "2025", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
        ["Company-operated sales"],
        [SEGS[0], "742", "790", "(6)", "(6)"],
        [SEGS[1], "1,591", "1,645", "(3)", "(3)"],
        [SEGS[2], "147", "128", "15", "3"],
        ["Total", "2,480", "2,563", "(3)", "(4)"],
        ["Franchised revenues"],
        [SEGS[0], "1,943", "1,906", "2", "2"],
        [SEGS[1], "2,007", "1,962", "2", "3"],
        [SEGS[2], "537", "496", "8", "8"],
        ["Total", "4,487", "4,363", "3", "3"],
        ["Total Company-operated sales and Franchised revenues"],
        [SEGS[0], "2,685", "2,696", "0", "0"],
        [SEGS[1], "3,598", "3,606", "0", "0"],
        [SEGS[2], "684", "624", "10", "7"],
        ["Total", "6,967", "6,926", "1", "1"],
        ["Total Other revenues", "190", "152", "25", "26"],
        ["Total Revenues", "7,157", "7,078", "1", "1"],
    ),
    "<p>n/m Not meaningful</p>",  # the year-to-date table follows without a heading
    table(
        ["Nine Months Ended September 30,", "2026", "2025", "Inc/ (Dec)", "Inc/ (Dec) Excluding Currency"],
        ["Total Revenues", "20,773", "19,876", "5", "3"],
    ),
    "<p>RESTAURANT MARGINS</p><p>Dollars in millions</p>",
    table(
        ["Inc/ (Dec) Excluding Currency Translation"],
        ["Quarters Ended September 30,", "2026", "2025"],
        ["Franchised"],
        [SEGS[0], "1,619", "1,581", "2", "2"],
        [SEGS[1], "1,645", "1,620", "2", "2"],
        [SEGS[2], "537", "496", "8", "8"],
        ["Total", "3,800", "3,697", "3", "3"],
        ["Company-operated"],
        [SEGS[0], "75", "90", "(16)", "(16)"],
        [SEGS[1], "299", "288", "4", "4"],
        [SEGS[2], "", "", "", ""],  # left blank since 2019
        ["Total", "392", "391", "0", "0"],
    ),
    "<p>OPERATING INCOME &amp; OPERATING MARGIN</p><p>Dollars in millions</p>",
    table(
        ["Quarters Ended September 30,", "2026", "2025"],
        [SEGS[0], "1,625", "1,498", "8", "8"],
        [SEGS[1], "1,796", "1,761", "2", "2"],
        [SEGS[2], "174", "98", "78", "79"],
        ["Total operating income", "3,595", "3,357", "7", "7"],
        ["Non-GAAP operating income", "3,600", "3,396", "6", "6"],
    ),
    "<p>Results reflected gains of $5 million.</p>",
    table(
        ["Nine Months Ended September 30,", "2026", "2025"],
        ["Total operating income", "9,886", "9,237", "7", "6"],
        ["Operating margin", "47.6", "%", "46.5", "%"],
    ),
    "<p>OPERATING INCOME &amp; OPERATING MARGIN RECONCILIATION*</p><p>Dollars in millions</p>",
    table(  # a reconciliation; its year header must not be read as a total
        ["Quarters Ended September 30,"],
        ["", "2026", "2025", "2026", "2025"],
        ["GAAP operating income", "3,595", "3,357", "9,886", "9,237"],
    ),
    "<p>Some prose.</p>",
    table(["Quarters Ended September 30,"], ["", "2026", "2025"], ["Interest income", "10", "12"]),
)

# Until 2019 the margins table starts with margin percentages, and a table gives company-operated cost ratios.
Q4_2012 = doc(
    "<p>FRANCHISED AND COMPANY-OPERATED RESTAURANT MARGINS</p><p>Dollars in millions</p>",
    table(
        ["Percent", "Amount", "% Inc/ (Dec)", "% Inc/ (Dec) Excluding Currency Translation"],
        ["Years Ended December 31,", "2012", "2011", "2012", "2011"],
        ["Franchised"],
        ["U.S.", "83.7", "83.9", "3,602.4", "3,543.5", "2", "2"],
        ["Total", "82.9", "83.1", "7,437.5", "7,231.7", "3", "6"],
    ),
    "<p>COMPANY-OPERATED RESTAURANT EXPENSES AND MARGINS AS A PERCENT OF SALES</p>",
    table(
        ["Quarters Ended December 31,", "Years Ended December 31,"],
        ["", "2012", "2011", "2012", "2011"],
        ["Food &amp; paper", "33.7", "33.7", "34.0", "33.7"],
        ["Company-operated margins", "17.8", "18.7", "18.2", "18.9"],
    ),
)


def rows(content: bytes, end: str) -> pd.DataFrame:
    found, skipped = mcd.extract(pub(end), content)
    assert skipped == []
    return pd.DataFrame(found)


def value(df: pd.DataFrame, kpi: str, seg: str, months: int, end: str) -> float:
    sel = df[(df["kpi"] == kpi) & (df["segment"] == seg) & (df["months"] == months) & (df["end"] == end)]
    assert len(sel) == 1, (kpi, seg, months, end, sel)
    return sel["value"].iloc[0]


def test_segment_results():
    df = rows(Q3_2026, "2026-09-30")
    now, before = "2026-09-30", "2025-09-30"
    assert value(df, "company_operated_sales", "idl", 3, now) == 147e6
    assert value(df, "franchised_revenues", "total", 3, before) == 4363e6
    assert value(df, "restaurant_revenues", "us", 3, now) == 2685e6  # not "revenue": other revenues are apart
    assert value(df, "other_revenues", "total", 3, now) == 190e6
    assert value(df, "revenue", "total", 3, now) == 7157e6
    assert value(df, "revenue", "total", 9, now) == 20773e6  # from the table without a heading
    assert value(df, "company_operated_sales_growth_cc", "idl", 3, now) == 0.03
    assert value(df, "franchised_margin", "iom", 3, now) == 1645e6
    assert not ((df["kpi"] == "company_operated_margin") & (df["segment"] == "idl")).any()
    assert value(df, "operating_income", "total", 3, now) == 3595e6
    assert value(df, "operating_income", "total", 9, before) == 9237e6
    assert value(df, "operating_margin", "total", 9, now) == 0.476
    assert value(df, "currency_impact_operating_income", "total", 3, now) == -8e6
    assert value(df, "currency_impact_eps_diluted", "total", 3, now) == -0.01
    assert not (df["value"] == 2026e6).any()  # the reconciliation's year header is not read
    assert "interest" not in " ".join(df["kpi"])


def test_margin_percentages_and_cost_ratios():
    df = rows(Q4_2012, "2012-12-31")
    assert value(df, "franchised_margin_pct", "us", 12, "2012-12-31") == 0.837
    assert value(df, "franchised_margin", "total", 12, "2011-12-31") == 7231.7e6
    assert value(df, "franchised_margin_growth_cc", "total", 12, "2012-12-31") == 0.06
    assert value(df, "food_paper_pct", "total", 3, "2012-12-31") == 0.337
    assert value(df, "company_operated_margin_pct", "total", 12, "2011-12-31") == 0.189


def test_release_result_checks():
    table_ = kpis.kpi_table(mcd.extract(pub("2026-09-30"), Q3_2026)[0])
    facts = pd.DataFrame(
        [
            {"concept": "revenue", "end": "2026-09-30", "months": 3.0, "value": 7157e6, "filed": "2026-11-05"},
            {"concept": "operating_income", "end": "2026-09-30", "months": 3.0, "value": 3500e6, "filed": "2026-11-05"},
            {"concept": "operating_income", "end": "2025-09-30", "months": 3.0, "value": 3357.4e6, "filed": "x"},
        ]
    )
    segments = pd.DataFrame(columns=["segment", "concept", "end", "months", "value", "filed"])
    checks = validate.release_result_checks(table_, facts, segments, mcd_checks.RESULT_CHECKS)
    by_name = {}
    for c in checks:
        by_name.setdefault(c.name, []).append(c.status)
    assert set(by_name["segments add up (franchised revenues)"]) == {"ok"}
    assert "segments add up (company operated margin)" not in by_name  # idl left blank
    assert set(by_name["franchised revenues + company operated sales = restaurant revenues (us)"]) == {"ok"}
    assert sorted(by_name["release = filing (revenue, total)"]) == ["ok"]
    assert sorted(by_name["release = filing (operating income, total)"]) == ["ok", "warn"]
