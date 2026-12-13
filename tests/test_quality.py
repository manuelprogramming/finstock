"""Phase 1: lease debt before ASC 842, returns in both lease views, growth split, unit economics, track record."""

import numpy as np
import pandas as pd
import pytest

from finstock import api, cli
from finstock.analysis import leases, quality

DUE = ["year 1", "year 2", "year 3", "year 4", "year 5", "after 5", "total"]


def schedule(columns: dict[str, list[float]]) -> pd.DataFrame:
    index = pd.MultiIndex.from_product([["lease"], DUE], names=["schedule", "due"])
    return pd.DataFrame(columns, index=index)


def test_present_value_spreads_the_tail_at_the_year_5_payment():
    payments = pd.Series([100.0, 100, 100, 100, 100, 250, 750], index=DUE)
    expected = sum(100 / 1.05**t for t in range(1, 8)) + 50 / 1.05**8
    assert leases.present_value(payments, 0.05) == pytest.approx(expected)
    assert np.isnan(leases.present_value(payments.drop("after 5"), 0.05))


def test_lease_debt_reported_where_given_else_estimated_at_the_first_rate():
    notes = pd.DataFrame(
        {"FY2018": [np.nan, np.nan], "FY2019": [500.0, 0.05], "FY2020": [520.0, 0.04]},
        index=["lease_liabilities", "lease_discount_rate"],
    )
    sched = schedule({"FY2018": [100.0, 100, 100, 100, 100, 0, 500]})
    table = leases.lease_debt(notes, sched)
    assert list(table.columns) == ["FY2018", "FY2019", "FY2020"]
    assert table.loc["lease_debt", "FY2018"] == pytest.approx(sum(100 / 1.05**t for t in range(1, 6)))
    assert table.loc["lease_debt_estimated"].tolist() == [True, False, False]
    assert table.loc["lease_rate", "FY2018"] == 0.05
    assert table.loc["lease_interest", "FY2020"] == pytest.approx(500 * 0.04)  # opening liability x the year's rate


def annual_inputs():
    years = ["FY2021", "FY2022", "FY2023", "FY2024"]
    annual = pd.DataFrame(
        {
            "operating_income": [100.0, 110, 121, 140],
            "income_tax": [20.0, 22, 24.2, 28],
            "pretax_income": [80.0, 88, 96.8, 112],
            "equity": [200.0, 220, 240, 300],
            "revenue": [1000.0, 1100, 1210, 1331],
            "capex": [50.0, 60, 70, 80],
        },
        index=years,
    ).T
    metrics = pd.DataFrame({"net_debt": [100.0, 100, 100, 100]}, index=years).T
    lease_table = pd.DataFrame(
        {y: [400.0, 0.05, 20.0, False] for y in years}, index=list(leases.LEASE_ROWS[:3]) + ["lease_debt_estimated"]
    )
    kpis = pd.DataFrame(
        {"FY2021": [100, 0.05, 5], "FY2022": [104, 0.06, 6], "FY2023": [108, 0.06, 6], "FY2024": [112, 0.05, 5]},
        index=pd.MultiIndex.from_tuples(
            [("units", "total"), ("comparable_sales", "total"), ("units_opened", "total")], names=["kpi", "segment"]
        ),
    )
    return annual, metrics, lease_table, kpis


def test_returns_in_both_lease_views():
    q = quality.quality(*annual_inputs())
    assert q.loc["nopat", "FY2022"] == pytest.approx(110 * 0.75)
    assert q.loc["invested_capital", "FY2022"] == 320
    assert q.loc["roic", "FY2022"] == pytest.approx(82.5 / 310)
    assert q.loc["nopat_lease", "FY2022"] == pytest.approx((110 + 20) * 0.75)
    assert q.loc["roic_lease", "FY2022"] == pytest.approx(97.5 / 710)
    assert q.loc["roic_new_capital", "FY2024"] == pytest.approx((140 - 100) * 0.75 / (400 - 300))
    assert q.loc["reinvestment_rate", "FY2024"] == pytest.approx(60 / 105)


def test_return_on_new_capital_needs_capital_to_grow():
    annual, metrics, lease_table, kpis = annual_inputs()
    annual.loc["equity"] = [200.0, 200, 200, 210]  # 3.3% over three years
    assert np.isnan(quality.quality(annual, metrics, lease_table, kpis).loc["roic_new_capital", "FY2024"])


def test_growth_split_and_unit_economics():
    q = quality.quality(*annual_inputs())
    units_growth = (106 / 102) - 1
    assert q.loc["growth_units", "FY2023"] == pytest.approx(units_growth)
    assert q.loc["growth_remainder", "FY2023"] == pytest.approx(1.1 / (1.06 * (1 + units_growth)) - 1)
    assert q.loc["sales_per_unit", "FY2023"] == pytest.approx(1210 / 106)
    assert q.loc["capex_per_opening", "FY2023"] == pytest.approx(70 / 6)


def test_system_sales_and_comps_from_quarters():
    annual, metrics, lease_table, kpis = annual_inputs()
    kpis.loc[("comparable_sales", "total"), "FY2024"] = np.nan
    quarters = pd.Series([0.02, 0.04, 0.06, 0.08], index=["2024Q1", "2024Q2", "2024Q3", "2024Q4"])
    sales = pd.Series([2000.0, 2100, 2200, 2400], index=annual.columns)
    q = quality.quality(annual, metrics, lease_table, kpis, sales, quarters)
    assert q.loc["growth_comps", "FY2024"] == pytest.approx(0.05)
    assert q.loc["growth_comps_from_quarters"].tolist()[1:] == [0.0, 0.0, 1.0]
    assert q.loc["sales_growth", "FY2024"] == pytest.approx(2400 / 2200 - 1)


def test_track_record():
    compared = pd.DataFrame(
        {
            "item": ["capex", "capex", "capex", "tax_rate"],
            "fy": [2021, 2022, 2023, 2023],
            "first_low": [1.0, 2.0, 2.0, 0.2],
            "first_high": [2.0, 3.0, 3.0, 0.2],
            "latest_low": [1.5, 2.0, 2.5, 0.2],
            "latest_high": [2.5, 3.0, 3.5, 0.2],
            "actual": [2.0, 3.5, np.nan, 0.21],
            "vs_latest": ["within", "above", "", "above"],
            "vs_first": ["within", "above", "", "above"],
        }
    )
    record = quality.track_record(compared).set_index("item")
    assert record.loc["capex", "years"] == 2 and record.loc["capex", "within_latest"] == 0.5
    assert record.loc["capex", "miss_vs_mid"] == pytest.approx(np.median([0.0, 1.0]))
    assert (record.loc["capex", "raised"], record.loc["capex", "unchanged"]) == (1, 1)
    assert record.loc["all", "years"] == 3 and np.isnan(record.loc["all", "miss_vs_mid"])


def test_api_and_cli(mcd_archive, capsys):
    from finstock import pipeline

    pipeline.extract("MCD", mcd_archive)
    q = api.get_quality("MCD", root=mcd_archive)
    assert "roic" in q.index and list(q.columns) == ["FY2023", "FY2024", "FY2025"]
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", "--quality"]) == 0
    assert "Business quality" in capsys.readouterr().out
