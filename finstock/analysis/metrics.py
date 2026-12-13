"""Derived metrics from the statement tables (pure)."""

from __future__ import annotations

import numpy as np
import pandas as pd

METRIC_LABELS = {
    "revenue_growth": "Revenue growth",
    "operating_margin": "Operating margin",
    "net_margin": "Net margin",
    "tax_rate": "Effective tax rate",
    "ebitda": "EBITDA",
    "ebitda_margin": "EBITDA margin",
    "free_cash_flow": "Free cash flow",
    "fcf_margin": "FCF margin",
    "fcf_conversion": "FCF / net income",
    "fcf_per_share": "FCF per share",
    "shareholder_returns": "Dividends + buybacks",
    "returns_to_fcf": "Shareholder returns / FCF",
    "net_debt": "Net debt",
    "net_debt_to_ebitda": "Net debt / EBITDA",
    "interest_coverage": "Operating income / interest",
    "eps_growth": "EPS growth (diluted)",
    "share_count_change": "Diluted share count change",
}


# Metrics shown as percentages; company plugins mark theirs with a "_pct" suffix.
PERCENT = {
    "revenue_growth",
    "operating_margin",
    "net_margin",
    "tax_rate",
    "ebitda_margin",
    "fcf_margin",
    "fcf_conversion",
    "returns_to_fcf",
    "eps_growth",
    "share_count_change",
}
RATIOS = {"net_debt_to_ebitda", "interest_coverage", "fcf_per_share"}


RATIOS |= {"price", "pe", "ev_ebitda", "eur_usd", "price_eur"}  # valuation (parse/market.py)
PERCENT |= {"fcf_yield", "dividend_yield", "earnings_yield", "treasury_10y", "earnings_yield_spread", "total_return_1y"}


RATIOS |= {"lease_adjusted_leverage", "rent_coverage", "interest_paid_to_expense"}  # notes (parse/notes.py)
PERCENT |= {"cash_tax_rate", "lease_discount_rate"}
COUNTS = {"employees"}  # shown as whole numbers, not in millions


def is_percent(key: str) -> bool:
    return key in PERCENT or key.endswith("_pct")


def _row(wide: pd.DataFrame, key: str) -> pd.Series:
    return wide.loc[key] if key in wide.index else pd.Series(np.nan, index=wide.columns)


def _debt(wide: pd.DataFrame) -> pd.Series:
    """Financial debt (long-term plus current maturities). A company that tags no debt in any period has none
    (Chipotle: "no outstanding borrowings"); one that tags it in some periods only stays unknown in the others."""
    if "long_term_debt" not in wide.index and "short_term_debt" not in wide.index:
        return pd.Series(0.0, index=wide.columns).where(_row(wide, "cash").notna())
    return _row(wide, "long_term_debt") + _row(wide, "short_term_debt").fillna(0)


def _investments(wide: pd.DataFrame) -> pd.Series:
    """Short- and long-term investments in securities: cash-like, so net debt subtracts them."""
    return _row(wide, "short_term_investments").fillna(0) + _row(wide, "long_term_investments").fillna(0)


def metrics(wide: pd.DataFrame, periods_per_year: int = 1) -> pd.DataFrame:
    """Metrics per period. For quarterly tables (``periods_per_year=4``) growth is year-over-year and balance-to-flow
    ratios (net debt / EBITDA) are left out because they need trailing-twelve-month flows."""
    g = _row
    lag = periods_per_year
    revenue, op, ni = g(wide, "revenue"), g(wide, "operating_income"), g(wide, "net_income")
    ebitda = op + g(wide, "depreciation_amortization")
    fcf = g(wide, "operating_cash_flow") - g(wide, "capex")
    returns = g(wide, "dividends_paid").fillna(0) + g(wide, "buybacks").fillna(0)
    net_debt = _debt(wide) - g(wide, "cash") - _investments(wide)
    out = {
        "revenue_growth": revenue / revenue.shift(lag) - 1,
        "operating_margin": op / revenue,
        "net_margin": ni / revenue,
        "tax_rate": g(wide, "income_tax") / g(wide, "pretax_income"),
        "ebitda": ebitda,
        "ebitda_margin": ebitda / revenue,
        "free_cash_flow": fcf,
        "fcf_margin": fcf / revenue,
        "fcf_conversion": fcf / ni,
        "fcf_per_share": fcf / g(wide, "shares_diluted"),
        "shareholder_returns": returns.where(fcf.notna()),
        "returns_to_fcf": returns / fcf,
        "net_debt": net_debt,
        "interest_coverage": op / g(wide, "interest_expense"),
        "eps_growth": g(wide, "eps_diluted") / g(wide, "eps_diluted").shift(lag) - 1,
        "share_count_change": g(wide, "shares_diluted") / g(wide, "shares_diluted").shift(lag) - 1,
    }
    if periods_per_year == 1:
        out["net_debt_to_ebitda"] = net_debt / ebitda
    df = pd.DataFrame(out).T
    return df.loc[[k for k in METRIC_LABELS if k in df.index]]
