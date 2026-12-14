"""The point-in-time input bundle every valuation model gets, and the result every model returns (pure).

``bundle`` builds ``Inputs`` from tables already cut to one day (``api.get_valuation_inputs`` passes ``as_of``):
the latest fiscal year filed by then, the latest quarterly balance sheet and the four quarters up to it (the
trailing cash flow, so the cash already earned since the year end is not counted twice), the share count from the
latest filing cover, and the price, the 10-year Treasury yield and the 5-year beta on that day. Nothing filed or
traded later is used, apart from stock splits: the statements are on today's share basis, so the price is too.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from ..analysis import behaviour
from ..analysis import leases as lease_tables
from ..analysis.metrics import _debt, _investments
from ..parse.market import period_end

HISTORY_YEARS = 5  # fiscal years of cash flow history in the bundle
MAX_TAX_RATE = 0.5
DEFAULT_TAX_RATE = 0.25
DEBT_SPREAD_MAX = 0.05  # cost of debt: reported interest / average debt, between the 10-year yield and this above it
BLUME = (0.67, 0.33)  # adjusted beta = 0.67 x measured + 0.33 (betas drift towards 1)


@dataclass
class Inputs:
    ticker: str
    date: str  # the valuation day
    fy: str  # latest fiscal year filed by then ("FY2025")
    fy_end: str
    anchor: str  # end of the latest quarter: the balance sheet date, and where the forecast starts
    anchor_period: str  # "2026Q3", or the fiscal year when no newer quarter is complete
    revenue_ttm: float  # the four quarters up to the anchor
    fcf_ttm: float
    price: float  # close on the day, on today's share basis
    shares: float
    market_cap: float
    debt: float  # financial debt, latest quarterly balance sheet
    cash: float  # cash and investments
    net_debt: float
    lease_debt: float  # lease liabilities (estimated from the payment schedule before ASC 842)
    lease_debt_estimated: bool
    lease_rate: float
    cost_of_debt: float  # pre-tax
    tax_rate: float  # median effective rate of the history years
    risk_free: float  # 10-year Treasury yield
    beta: float  # Blume-adjusted
    beta_measured: float  # 5 years of monthly returns against SPY
    units: float  # restaurants / stores at the fiscal year end
    revenue: dict[str, float] = field(default_factory=dict)  # fiscal year -> value, oldest first
    fcf: dict[str, float] = field(default_factory=dict)  # operating cash flow - capex - share-based pay
    lease_interest: dict[str, float] = field(default_factory=dict)  # interest part of rent (pre-tax)
    unit_sales: dict[str, float] = field(default_factory=dict)  # systemwide sales where given, else revenue
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Result:
    model: str
    view: str
    date: str
    fy: str
    value_per_share: float = math.nan  # models that value the shares; NaN for implied-figure models
    implied: dict[str, float] = field(default_factory=dict)
    assumptions: dict[str, float | str] = field(default_factory=dict)
    checks: list[tuple[str, str, str]] = field(default_factory=list)  # (check, ok/warn/fail, detail)

    def row(self) -> dict:
        """One flat row for a table: identity, implied figures, assumptions, and the checks that did not pass."""
        failed = [f"{name}: {detail}" for name, status, detail in self.checks if status != "ok"]
        return {
            "model": self.model,
            "view": self.view,
            "date": self.date,
            "fy": self.fy,
            "value_per_share": self.value_per_share,
            **self.implied,
            **self.assumptions,
            "flags": "; ".join(failed),
        }


def _value(frame: pd.DataFrame, key, column) -> float:
    if key not in frame.index or column not in frame.columns:
        return math.nan
    return float(pd.to_numeric(pd.Series([frame.loc[key, column]]), errors="coerce").iloc[0])


def _close_on(prices: pd.DataFrame, day: str) -> float:
    """Close on or before ``day`` (up to 10 days back), divided by every split after it (today's share basis)."""
    tiingo = prices.sort_index()
    if tiingo.empty:
        return math.nan
    later = tiingo["split"].fillna(1.0)[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    before = tiingo.index[tiingo.index <= day]
    if not len(before) or (date.fromisoformat(day) - date.fromisoformat(before[-1])).days > 10:
        return math.nan
    return float(tiingo.loc[before[-1], "close"] / later[before[-1]])


def bundle(
    ticker: str,
    day: str,
    annual: pd.DataFrame,
    quarterly: pd.DataFrame,
    notes: pd.DataFrame,
    schedules: pd.DataFrame,
    kpis: pd.DataFrame,
    shares: pd.DataFrame,
    prices: pd.DataFrame,
    spy: pd.DataFrame,
    rates: pd.DataFrame,
    fye_month: int = 12,
    notes_quarterly: pd.DataFrame | None = None,
    system_sales: pd.Series | None = None,
) -> Inputs | None:
    """``Inputs`` on ``day``; ``prices``: every Tiingo day (date index) so later splits are known, the others cut to
    ``day``. ``system_sales`` (fiscal year -> systemwide sales, for franchisors) scales the implied unit count.
    None without an annual statement or a price on the day."""
    notes_quarterly = notes_quarterly if notes_quarterly is not None else pd.DataFrame()
    years = [c for c in annual.columns if c.startswith("FY") and not math.isnan(_value(annual, "revenue", c))]
    if not years:
        return None
    fy = years[-1]
    history = years[-HISTORY_YEARS:]
    price = _close_on(prices, day)
    if math.isnan(price):
        return None
    out_notes: list[str] = []

    s = shares.sort_values("end")
    s = s[s["end"] <= day]
    n = float(s["value"].iloc[-1]) if len(s) else math.nan

    # Balance sheet: the latest quarter with cash (the annual one if no quarter is newer).
    balance = quarterly if not quarterly.empty else annual
    columns = [c for c in balance.columns if not math.isnan(_value(balance, "cash", c))]
    if not columns:
        balance, columns = annual, [fy]
    col = columns[-1]
    fy_end = period_end(fy, fye_month)
    if balance is quarterly and period_end(col, fye_month) < fy_end:
        balance, col = annual, fy
    debt = float(_debt(balance)[col])
    cash = _value(balance, "cash", col) + float(_investments(balance)[col])

    def pretax(c: str) -> float:  # not tagged in some early filings: net income + tax
        value = _value(annual, "pretax_income", c)
        return value if not math.isnan(value) else _value(annual, "net_income", c) + _value(annual, "income_tax", c)

    tax = pd.Series({c: _value(annual, "income_tax", c) / pretax(c) for c in history}, dtype=float)
    tax_rate = float(tax.clip(0, MAX_TAX_RATE).median())
    if math.isnan(tax_rate):
        tax_rate = DEFAULT_TAX_RATE
        out_notes.append(f"no tax rate reported (assumed {DEFAULT_TAX_RATE:.0%})")

    rf = math.nan
    if not rates.empty and "treasury_10y" in rates.columns:
        ten = rates["treasury_10y"].dropna()
        ten = ten[ten.index <= day]
        rf = float(ten.iloc[-1]) if len(ten) else math.nan

    interest = _value(annual, "interest_expense", fy)
    debt_fy = [float(_debt(annual)[c]) for c in years[-2:]]
    average_debt = float(np.nanmean(debt_fy)) if debt_fy else math.nan
    cost_of_debt = interest / average_debt if average_debt and average_debt > 0 else math.nan
    if not math.isnan(rf):
        cost_of_debt = rf + 0.01 if math.isnan(cost_of_debt) else min(max(cost_of_debt, rf), rf + DEBT_SPREAD_MAX)

    # Before ASC 842 no lease rate is known yet: the schedule is discounted at the cost of debt.
    leases = lease_tables.lease_debt(notes, schedules, fallback_rate=cost_of_debt)
    lease_years = [c for c in leases.columns if c in years and not math.isnan(_value(leases, "lease_debt", c))]
    lease_fy = lease_years[-1] if lease_years else None
    lease_debt = _value(leases, "lease_debt", lease_fy) if lease_fy else math.nan
    estimated = bool(lease_fy and _value(leases, "lease_debt_estimated", lease_fy) == 1)
    lease_rate = _value(leases, "lease_rate", lease_fy) if lease_fy else math.nan
    quarter_lease = _value(notes_quarterly, "lease_liabilities", col) if balance is quarterly else math.nan
    if not math.isnan(quarter_lease):
        lease_debt, estimated, lease_fy = quarter_lease, False, col
    if lease_fy and lease_fy not in (fy, col):
        out_notes.append(f"lease debt from {lease_fy}")

    beta_measured = math.nan
    if not spy.empty:
        beta_measured = float(behaviour.summary(prices[prices.index <= day], spy).get("beta_5y", math.nan))
    beta = BLUME[0] * beta_measured + BLUME[1]

    revenue = {c: _value(annual, "revenue", c) for c in history}
    sbc = {c: _value(notes, "sbc_expense", c) for c in history}
    missing = [c for c, v in sbc.items() if math.isnan(v)]
    if missing:
        out_notes.append(f"no share-based pay for {', '.join(missing)} (counted as 0)")
    fcf = {
        c: _value(annual, "operating_cash_flow", c)
        - _value(annual, "capex", c)
        - (0.0 if math.isnan(sbc[c]) else sbc[c])
        for c in history
    }
    interest = pd.Series({c: _value(leases, "lease_interest", c) for c in history}, dtype=float)
    if interest.notna().any() and interest.isna().any():  # so both views average the same years
        out_notes.append(f"lease interest for {', '.join(interest.index[interest.isna()])} from the nearest year")
        interest = interest.bfill().ffill()
    lease_interest = interest.to_dict()

    # The four quarters up to the balance sheet date, if complete; else the fiscal year.
    anchor_period, revenue_ttm, fcf_ttm = fy, revenue[fy], fcf[fy]
    if balance is quarterly:
        quarters = list(quarterly.columns)
        last4 = quarters[quarters.index(col) - 3 : quarters.index(col) + 1] if quarters.index(col) >= 3 else []
        consecutive = (
            len(last4) == 4 and (period_end(last4[-1], fye_month) - period_end(last4[0], fye_month)).days < 300
        )
        flows = {k: [_value(quarterly, k, q) for q in last4] for k in ("revenue", "operating_cash_flow", "capex")}
        if consecutive and not any(math.isnan(v) for values in flows.values() for v in values):
            paid = [_value(notes_quarterly, "sbc_expense", q) for q in last4]
            if any(math.isnan(v) for v in paid):
                out_notes.append(f"no share-based pay for some quarters to {col} (counted as 0)")
            anchor_period = col
            revenue_ttm = sum(flows["revenue"])
            fcf_ttm = sum(flows["operating_cash_flow"]) - sum(flows["capex"]) - sum(np.nan_to_num(paid))
    anchor = period_end(anchor_period, fye_month).isoformat()
    unit_sales = revenue
    if system_sales is not None:
        found = {c: float(system_sales.get(c, math.nan)) for c in history}
        if not math.isnan(found[fy]):
            unit_sales = found

    units = _value(kpis, ("units", "total"), fy)
    return Inputs(
        ticker=ticker,
        date=day,
        fy=fy,
        fy_end=fy_end.isoformat(),
        anchor=anchor,
        anchor_period=anchor_period,
        revenue_ttm=revenue_ttm,
        fcf_ttm=fcf_ttm,
        price=price,
        shares=n,
        market_cap=price * n,
        debt=debt,
        cash=cash,
        net_debt=debt - cash,
        lease_debt=lease_debt,
        lease_debt_estimated=estimated,
        lease_rate=lease_rate,
        cost_of_debt=cost_of_debt,
        tax_rate=tax_rate,
        risk_free=rf,
        beta=beta,
        beta_measured=beta_measured,
        units=units,
        revenue=revenue,
        fcf=fcf,
        lease_interest=lease_interest,
        unit_sales=unit_sales,
        notes=out_notes,
    )
