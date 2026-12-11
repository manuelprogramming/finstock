"""Checks on the guidance statements: each reads as a sensible range for a sensible year (pure)."""

from __future__ import annotations

import math

import pandas as pd

from .core import Check

GUIDANCE_RANGES = {  # plausible values per guidance item (fractions, currency units, counts); plugins add their own
    "tax_rate": (0.0, 0.5),
    "operating_margin": (0.0, 1.0),
    "fcf_conversion": (0.0, 2.0),
    "interest_expense_growth": (-0.5, 1.0),
    "capex": (0.0, 1e12),
    "units": (0.0, 1e6),
    "units_opened": (0.0, 1e5),
    "units_net_opened": (-1e5, 1e5),
    "net_unit_growth": (-0.2, 0.2),
}
LONG_TERM_ITEMS = {"units", "net_unit_growth"}


def guidance_checks(guidance: pd.DataFrame, ranges: dict[str, tuple[float, float]] | None = None) -> list[Check]:
    """Each guidance statement reads as a sensible range (low <= high, plausible values), and refers to the report's
    own year or the next. ``ranges``: the plugin's plausible values for its own items (over the common ones)."""
    ranges = GUIDANCE_RANGES | (ranges or {})
    out: list[Check] = []
    for _, row in guidance.iterrows():
        name = f"guidance reads as a range ({row['item'].replace('_', ' ')})"
        lo, hi = ranges.get(row["item"], (-math.inf, math.inf))
        values = [v for v in (row["low"], row["high"]) if not pd.isna(v)]
        year = int(str(row["report_end"])[:4])
        problems = []
        if len(values) == 2 and values[0] > values[1]:
            problems.append("low above high")
        if any(not lo <= v <= hi for v in values):
            problems.append(f"outside [{lo:g}, {hi:g}]")
        # Long-term targets reach further: investor updates, and unit targets inside an outlook ("50,000 by 2028");
        # an investor day's store count goal up to ten years ("approximately 55,000 stores by 2030", from 2022).
        investor_day = row["form"] == "investor_update"
        long_term = row["item"] in LONG_TERM_ITEMS
        horizon = 10 if investor_day and long_term else 5 if investor_day or long_term else 1
        if not year <= int(row["fy"]) <= year + horizon:
            problems.append(f"target year {int(row['fy'])} from a {year} report")
        detail = "; ".join(problems) if problems else f"{row['qualifier']} {values} ({row['report_end']})"
        out.append(Check(name, f"FY{int(row['fy'])}", "fail" if problems else "ok", detail))
    return out
