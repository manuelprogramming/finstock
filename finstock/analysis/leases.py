"""Lease debt for the lease-adjusted view (pure).

From ASC 842 (fiscal 2019, Starbucks 2020) the balance sheet carries the operating lease liabilities. Before, the
10-K gave only the payments due by year (``get_schedules``: year 1-5, after 5); their present value stands in for the
liability. The discount rate is the first reported weighted average rate (the earliest known), and the amount due
after year 5 is spread at the year-5 payment until it runs out. The estimate reproduces the reported liability
within about 1% where both exist (Chipotle, Starbucks). It is lower than the ASC 842 figure for a company whose
new liability counts renewal options the old schedule left out (McDonald's: $9.4B estimated for FY2018, $13.4B
reported for FY2019), so ``lease_debt_estimated`` marks those years.
"""

from __future__ import annotations

import pandas as pd

LEASE_ROWS = ("lease_debt", "lease_rate", "lease_interest", "lease_debt_estimated")
DUE = ("year 1", "year 2", "year 3", "year 4", "year 5")


def present_value(payments: pd.Series, rate: float) -> float:
    """Present value at year end of a payment schedule (``DUE`` and "after 5"), payments at each year's end."""
    if payments.reindex([*DUE, "after 5"]).isna().any():
        return float("nan")
    value = sum(payments[d] / (1 + rate) ** (i + 1) for i, d in enumerate(DUE))
    after, last = payments["after 5"], payments["year 5"]
    year = 6
    while after > 1e-9 and last > 0:
        paid = min(last, after)
        value += paid / (1 + rate) ** year
        after -= paid
        year += 1
    return float(value)


def lease_debt(notes: pd.DataFrame, schedules: pd.DataFrame, fallback_rate: float = float("nan")) -> pd.DataFrame:
    """``LEASE_ROWS`` x fiscal year: the lease liability (reported, else estimated from the schedule), the rate,
    the interest part of rent (rate x opening liability, or closing in the first year) and the estimate flag.
    ``fallback_rate`` discounts the schedule when no rate has been reported yet (a point-in-time view before
    ASC 842)."""
    reported = notes.loc["lease_liabilities"] if "lease_liabilities" in notes.index else pd.Series(dtype=float)
    rates = notes.loc["lease_discount_rate"] if "lease_discount_rate" in notes.index else pd.Series(dtype=float)
    reported, rates = reported.dropna(), rates.dropna()
    schedule = schedules.loc["lease"] if len(schedules) and "lease" in schedules.index.get_level_values(0) else None
    years = sorted(set(reported.index) | set(schedule.columns if schedule is not None else []))
    first_rate = rates.iloc[0] if len(rates) else fallback_rate
    debt, rate, estimated = {}, {}, {}
    for fy in years:
        rate[fy] = rates.get(fy, first_rate)
        if fy in reported.index:
            debt[fy], estimated[fy] = reported[fy], False
        elif schedule is not None and fy in schedule.columns and pd.notna(rate[fy]):
            debt[fy], estimated[fy] = present_value(schedule[fy], rate[fy]), True
    out = pd.DataFrame({"lease_debt": debt, "lease_rate": rate, "lease_debt_estimated": estimated}).T
    out = out.reindex(columns=years)
    lease = out.loc["lease_debt"].astype(float)
    opening = lease.shift(1).fillna(lease)
    out.loc["lease_interest"] = opening * out.loc["lease_rate"].astype(float)
    return out.loc[list(LEASE_ROWS)]
