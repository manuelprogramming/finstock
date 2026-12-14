"""Reverse DCF: the cash-flow growth today's enterprise value implies.

Free cash flow (operating cash flow - capex - share-based pay; lease view: plus the after-tax interest part of rent)
grows at a constant rate for 5 years, fades in a straight line to the terminal rate by year 10, and then grows at
the terminal rate for ever. The model solves for the first-5-year rate that makes the present value equal the
enterprise value on the valuation day (market cap + net debt; lease view: + lease debt), discounted at the WACC:
cost of equity = 10-year Treasury + beta x equity risk premium; cost of debt = reported interest over average debt
(lease view: the lease discount rate for lease debt), after tax.

The base cash flow is the latest revenue at the average FCF margin of the last 3 fiscal years (``base="average"``),
so one unusual year does not set it alone, or the latest year's FCF (``base="last"``).

Implied figures, besides the growth rate: FCF in year 10, the revenue growth it needs at the median FCF margin of
the last 5 years, and the unit count it needs if sales per unit grow at the terminal rate (roughly inflation).
"""

from __future__ import annotations

import math
from datetime import date

import numpy as np
import pandas as pd

from . import dcf
from .inputs import Inputs, Result

GROWTH_BOUNDS = (-0.5, 1.0)  # the solver searches this range
ERP, TERMINAL = 0.05, 0.025  # defaults: equity risk premium, terminal growth (at most the 10-year yield)
MAX_TERMINAL_SHARE = 0.85  # above this share of the value in the terminal value, the result says little


def _base(inputs: Inputs, flows: dict[str, float], extra: float, base: str) -> float:
    """The cash flow of the four quarters up to the anchor: as reported (``last``), or their revenue at the average
    FCF margin of the last 3 fiscal years. ``extra``: the lease view's after-tax lease interest."""
    if base == "last":
        return inputs.fcf_ttm + extra
    years = list(flows)
    recent = [y for y in years[-3:] if not math.isnan(flows[y]) and inputs.revenue.get(y)]
    if not recent:
        return math.nan
    margin = float(np.mean([flows[y] / inputs.revenue[y] for y in recent]))
    return margin * inputs.revenue_ttm


MIN_REALIZED_YEARS = 3  # fewest later years that make a realized growth rate


def base_series(annual: pd.DataFrame, notes: pd.DataFrame, leases: pd.DataFrame, view: str = "rent") -> pd.Series:
    """Fiscal year -> the base cash flow as the model defines it (revenue at the 3-year average FCF margin), from
    today's figures: what later happened, to set against what the price implied."""
    years = [c for c in annual.columns if c.startswith("FY")]

    def row(frame: pd.DataFrame, key: str) -> pd.Series:
        if key not in frame.index:
            return pd.Series(np.nan, index=years)
        return pd.to_numeric(frame.loc[key], errors="coerce").reindex(years)

    revenue = row(annual, "revenue")
    fcf = row(annual, "operating_cash_flow") - row(annual, "capex") - row(notes, "sbc_expense").fillna(0)
    if view == "lease":
        pretax = row(annual, "pretax_income").fillna(row(annual, "net_income") + row(annual, "income_tax"))
        tax = (row(annual, "income_tax") / pretax).clip(0, 0.5)
        tax = tax.fillna(tax.median())
        interest = row(leases, "lease_interest").bfill().ffill()  # a year without a schedule: the nearest year
        fcf = fcf + interest * (1 - tax)
    margin = (fcf / revenue).rolling(3, min_periods=1).mean()
    return margin * revenue


def realized(base: pd.Series, fy: str, years: int = dcf.HIGH_GROWTH_YEARS) -> tuple[float, int]:
    """Annual growth of ``base`` from ``fy`` over the next ``years`` (fewer if the later years are not reported
    yet, at least ``MIN_REALIZED_YEARS``), and the years it covers; NaN if too few or a sign change."""
    later = base.dropna()
    start = int(fy[2:])
    known = [y for y in range(start + 1, start + years + 1) if f"FY{y}" in later.index]
    if fy not in later.index or not known or known[-1] - start < MIN_REALIZED_YEARS:
        return math.nan, 0
    first, last, span = later[fy], later[f"FY{known[-1]}"], known[-1] - start
    if first <= 0 or last <= 0:
        return math.nan, span
    return (last / first) ** (1 / span) - 1, span


class ReverseDCF:
    name = "reverse_dcf"
    label = "Reverse DCF (implied growth)"

    def run(
        self,
        inputs: Inputs,
        view: str = "rent",
        erp: float = ERP,
        terminal: float | None = None,
        base: str = "average",
    ) -> Result:
        if terminal is None:  # long-run growth above the risk-free rate would be a bet on the economy
            terminal = min(TERMINAL, inputs.risk_free) if not math.isnan(inputs.risk_free) else TERMINAL
        lease = view == "lease"
        tax = inputs.tax_rate
        flows = dict(inputs.fcf)
        extra = 0.0
        if lease:
            flows = {y: v + inputs.lease_interest.get(y, math.nan) * (1 - tax) for y, v in flows.items()}
            extra = inputs.lease_interest.get(inputs.fy, math.nan) * (1 - tax)
        cash_flow = _base(inputs, flows, extra, base)

        ev = inputs.market_cap + inputs.net_debt + (inputs.lease_debt if lease else 0.0)
        debt = max(inputs.debt, 0.0) + (inputs.lease_debt if lease else 0.0)
        cost_of_debt = inputs.cost_of_debt
        if lease and debt > 0 and not math.isnan(inputs.lease_rate):
            financial = max(inputs.debt, 0.0)
            cost_of_debt = (financial * inputs.cost_of_debt + inputs.lease_debt * inputs.lease_rate) / debt
        cost_of_equity = inputs.risk_free + inputs.beta * erp
        discount = dcf.wacc(inputs.market_cap, debt, cost_of_equity, cost_of_debt, tax)

        # Year 1 is the year after the anchor quarter: its cash is not in the balance sheet yet.
        start = (date.fromisoformat(inputs.anchor) - date.fromisoformat(inputs.date)).days / 365.25
        times = [start + i for i in range(1, dcf.YEARS + 1)]

        def gap(g: float) -> float:
            return sum(dcf.present_value(cash_flow, g, discount, terminal, times)) - ev

        checks: list[tuple[str, str, str]] = []
        usable = not any(math.isnan(x) for x in (cash_flow, ev, discount))
        if lease and math.isnan(inputs.lease_debt):
            usable = False
            checks.append(("lease debt known", "fail", "no lease liability or payment schedule"))
        checks.append(
            (
                "discount rate above terminal growth",
                "ok" if usable and discount > terminal else "fail",
                f"{discount:.2%} vs {terminal:.2%}",
            )
        )
        positive = cash_flow > 0
        checks.append(("base cash flow positive", "ok" if positive else "fail", f"{cash_flow / 1e6:,.0f}m"))
        growth = math.nan
        if usable and positive and discount > terminal:
            growth = dcf.bisect(gap, *GROWTH_BOUNDS)
            if math.isnan(growth):
                checks.append(
                    ("solution in range", "fail", f"outside {GROWTH_BOUNDS[0]:.0%} to {GROWTH_BOUNDS[1]:.0%}")
                )
        if not math.isnan(growth):
            error = abs(gap(growth)) / ev
            checks.append(("model reproduces the market value", "ok" if error < 1e-6 else "fail", f"{error:.1e}"))
            grid = np.linspace(*GROWTH_BOUNDS, 31)
            values = [gap(g) for g in grid]
            rising = all(b > a for a, b in zip(values, values[1:], strict=False))
            checks.append(("solution unique (value rises with growth)", "ok" if rising else "fail", ""))
        negative = [y for y, v in flows.items() if v < 0]
        if negative:
            checks.append(("no negative cash flow years", "warn", ", ".join(negative)))
        if lease and inputs.lease_debt_estimated:
            checks.append(("lease debt reported", "warn", "estimated from the payment schedule (before ASC 842)"))
        for note in inputs.notes:
            checks.append(("inputs complete", "warn", note))

        implied: dict[str, float] = {"implied_growth": growth}
        if not math.isnan(growth):
            path = dcf.cash_flows(cash_flow, dcf.growth_path(growth, terminal))
            explicit, tail = dcf.present_value(cash_flow, growth, discount, terminal, times)
            margins = [
                flows[y] / inputs.revenue[y] for y in flows if inputs.revenue.get(y) and not math.isnan(flows[y])
            ]
            margin = float(np.median(margins)) if margins else math.nan
            revenue_10 = path[-1] / margin if margin > 0 else math.nan
            ratio = revenue_10 / inputs.revenue_ttm
            # Units: FCF against systemwide sales where the company gives them (franchisors), else revenue.
            per_sales = [flows[y] / inputs.unit_sales[y] for y in flows if inputs.unit_sales.get(y, 0) > 0]
            sales_margin = float(np.median(per_sales)) if per_sales else math.nan
            sales_now = inputs.unit_sales[inputs.fy] * inputs.revenue_ttm / inputs.revenue[inputs.fy]
            sales_ratio = path[-1] / sales_margin / sales_now if sales_margin > 0 else math.nan
            implied |= {
                "implied_fcf_10y": path[-1],
                "implied_fcf_cagr_10y": (path[-1] / cash_flow) ** (1 / dcf.YEARS) - 1,
                "implied_revenue_cagr_10y": ratio ** (1 / dcf.YEARS) - 1 if ratio > 0 else math.nan,
                "implied_units_10y": inputs.units * sales_ratio / (1 + terminal) ** dcf.YEARS,
                "terminal_share": tail / (explicit + tail),
            }
            share = implied["terminal_share"]
            checks.append(
                (
                    "terminal value under 85% of the total",
                    "ok" if share <= MAX_TERMINAL_SHARE else "warn",
                    f"{share:.0%} (discount rate {discount:.1%}, terminal growth {terminal:.1%})",
                )
            )
        assumptions = {
            "anchor": inputs.anchor_period,
            "price": inputs.price,
            "market_cap": inputs.market_cap,
            "enterprise_value": ev,
            "base_fcf": cash_flow,
            "base": base,
            "fcf_margin_median_5y": float(
                np.median([flows[y] / inputs.revenue[y] for y in flows if inputs.revenue.get(y)])
            )
            if flows
            else math.nan,
            "units": inputs.units,
            "risk_free": inputs.risk_free,
            "beta": inputs.beta,
            "beta_measured": inputs.beta_measured,
            "erp": erp,
            "cost_of_equity": cost_of_equity,
            "cost_of_debt": cost_of_debt,
            "tax_rate": tax,
            "debt_weight": debt / (debt + inputs.market_cap) if debt > 0 else 0.0,
            "wacc": discount,
            "terminal_growth": terminal,
        }
        return Result(self.name, view, inputs.date, inputs.fy, math.nan, implied, assumptions, checks)


def register() -> None:
    from . import register_model

    register_model(ReverseDCF)


register()
