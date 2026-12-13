"""Inputs for the analysis: net debt with investments and without debt, Chipotle's rent, outlier exclusions."""

import pandas as pd
import pytest

from finstock import analysis
from finstock.registry import get_plugin
from finstock.validate import outlier_checks


def wide(rows: dict[str, list[float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, index=["FY2024", "FY2025"]).T


def test_net_debt_subtracts_cash_and_investments():
    m = analysis.metrics(
        wide(
            {
                "long_term_debt": [10e9, 11e9],
                "short_term_debt": [1e9, float("nan")],
                "cash": [2e9, 3e9],
                "short_term_investments": [0.5e9, float("nan")],
                "long_term_investments": [0.25e9, 0.5e9],
            }
        )
    )
    assert m.loc["net_debt"].tolist() == pytest.approx([8.25e9, 7.5e9])


def test_a_company_without_debt_tags_has_none():
    m = analysis.metrics(wide({"cash": [0.75e9, 0.35e9], "short_term_investments": [0.67e9, 0.7e9]}))
    assert m.loc["net_debt"].tolist() == pytest.approx([-1.42e9, -1.05e9])


def test_debt_tagged_in_some_years_stays_unknown_in_the_others():
    m = analysis.metrics(wide({"long_term_debt": [10e9, float("nan")], "cash": [1e9, 1e9]}))
    assert m.loc["net_debt", "FY2024"] == 9e9 and pd.isna(m.loc["net_debt", "FY2025"])


def test_chipotle_rent_mapping():
    concepts = get_plugin("CMG").concepts()
    assert concepts["rent_expense"].tags[-1] == "us-gaap:OperatingLeasesRentExpenseMinimumRentals"
    total = concepts["lease_cost_total"]
    assert total.tags == ("us-gaap:LeaseCost",) and len(total.components) == 2


def test_investment_balances_are_not_outliers():
    annual = wide({"long_term_investments": [800e6, 120e6], "revenue": [100e6, 300e6]})
    assert [c.name for c in outlier_checks(annual)] == ["YoY change > 50% (revenue)"]
