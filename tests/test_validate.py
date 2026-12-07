import pandas as pd

from finstock.plugin import Concept
from finstock.validate import edgar_crosscheck, outlier_checks, quarter_checks, statement_checks

CONCEPTS = {
    "revenue": Concept("revenue", "Revenue", "income", ("us-gaap:Revenues",)),
    "total_assets": Concept("total_assets", "Assets", "balance", ("us-gaap:Assets",)),
    "shares_diluted": Concept(
        "shares_diluted",
        "Shares",
        "per_share",
        ("us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",),
        additive=False,
    ),
}


def statuses(checks):
    return {(c.name.split(" (")[0], c.period): c.status for c in checks}


def test_statement_checks():
    wide = pd.DataFrame(
        {"FY2024": [100.0, 100.0, 20e9, 1e9, 20.0], "FY2025": [100.0, 90.0, 20e9, 1e9, 25.0]},
        index=["total_assets", "liabilities_and_equity", "net_income", "shares_diluted", "eps_diluted"],
    )
    s = statuses(statement_checks(wide))
    assert s[("assets = liabilities + equity", "FY2024")] == "ok"
    assert s[("assets = liabilities + equity", "FY2025")] == "fail"
    assert s[("EPS = net income / diluted shares", "FY2024")] == "ok"
    assert s[("EPS = net income / diluted shares", "FY2025")] == "fail"


def test_quarter_checks():
    rows = [("revenue", 2025, q, 3, v) for q, v in [(1, 10.0), (2, 12.0), (3, 11.0)]] + [("revenue", 2025, 3, 9, 33.0)]
    rows += [("revenue", 2024, q, 3, v) for q, v in [(1, 10e9), (2, 12e9), (3, 11e9)]] + [("revenue", 2024, 3, 9, 40e9)]
    facts = pd.DataFrame(rows, columns=["concept", "fy", "fq", "months", "value"])
    s = statuses(quarter_checks(facts, CONCEPTS))
    assert s[("Q1+Q2+Q3 = 9M YTD", "FY2025")] == "ok"
    assert s[("Q1+Q2+Q3 = 9M YTD", "FY2024")] == "fail"


def test_outlier_checks_warn_only():
    wide = pd.DataFrame({"FY2024": [10e9], "FY2025": [20e9]}, index=["revenue"])
    checks = outlier_checks(wide)
    assert [c.status for c in checks] == ["warn"]


def test_edgar_crosscheck():
    annual = pd.DataFrame(
        {"FY2024": [25920e6, 55182e6, 721.9e6], "FY2025": [26885e6, 59000e6, 716.4e6]},
        index=["revenue", "total_assets", "shares_diluted"],
    )
    company_facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2024-01-01",
                                "end": "2024-12-31",
                                "val": 25920e6,
                                "form": "10-K",
                                "filed": "2025-02-25",
                            },
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 26885e6,
                                "form": "10-K",
                                "filed": "2026-02-24",
                            },
                            {
                                "start": "2025-07-01",
                                "end": "2025-09-30",
                                "val": 7078e6,
                                "form": "10-Q",
                                "filed": "2025-11-05",
                            },
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            {"end": "2024-12-31", "val": 55182e6, "form": "10-K", "filed": "2025-02-25"},
                            {"end": "2025-12-31", "val": 59515e6, "form": "10-K", "filed": "2026-02-24"},
                        ]
                    }
                },
                "WeightedAverageNumberOfDilutedSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 716.4,
                                "form": "10-K",
                                "filed": "2026-02-24",
                            },
                        ]
                    }
                },
            }
        }
    }
    s = statuses(edgar_crosscheck(annual, company_facts, CONCEPTS))
    assert s[("EDGAR cross-check", "FY2024")] == "ok"
    checks = {(c.name, c.period): c.status for c in edgar_crosscheck(annual, company_facts, CONCEPTS)}
    assert checks[("EDGAR cross-check (revenue)", "FY2025")] == "ok"
    assert checks[("EDGAR cross-check (total_assets)", "FY2025")] == "fail"
    assert checks[("EDGAR cross-check (shares_diluted)", "FY2025")] == "warn"
