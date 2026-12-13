"""Business quality from reported figures only: no prices, no assumptions (pure).

``quality`` gives metric x fiscal year:

- **Returns**, in both lease views. Rent in cash flow: after-tax operating profit (NOPAT, at the effective tax rate
  bounded to 0-50%) over invested capital (equity + net debt, the average of opening and closing). Lease-adjusted:
  operating profit plus the interest part of rent, over invested capital plus lease debt (``leases.lease_debt``).
  Return on new capital: the 3-year change in NOPAT over the 3-year change in invested capital (empty unless
  capital grew by 5% or more: a smaller change makes the ratio noise). Reinvestment rate: the year's change in
  invested capital over NOPAT.
- **Growth split**: sales growth = (1 + comparable sales) x (1 + growth in average units) x (1 + remainder) - 1. The
  remainder is what comps and units leave out: currency, refranchising, new units' sales below the average, pricing
  outside comps; a large one also points at a reading error. Sales are revenue, or the system sales a plugin gives
  (``CompanyPlugin.system_sales``: McDonald's revenue is mostly rent and royalties).
- **Unit economics**: sales and operating income per average unit, the company's own average unit sales where it
  reports them, capex per unit opened (gross openings, or net where only those are given).

``track_record`` turns ``guidance.compare`` into one row per guidance item.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

QUALITY_LABELS = {
    "nopat": "NOPAT (rent in cash flow)",
    "invested_capital": "Invested capital (equity + net debt)",
    "roic": "ROIC",
    "roic_new_capital": "Return on new capital (3 years)",
    "reinvestment_rate": "Reinvestment rate",
    "lease_debt": "Lease debt",
    "lease_debt_estimated": "Lease debt estimated from the schedule (1 = yes)",
    "nopat_lease": "NOPAT, lease-adjusted",
    "invested_capital_lease": "Invested capital incl. lease debt",
    "roic_lease": "ROIC, lease-adjusted",
    "roic_new_capital_lease": "Return on new capital, lease-adjusted",
    "reinvestment_rate_lease": "Reinvestment rate, lease-adjusted",
    "sales_growth": "Sales growth",
    "growth_comps": "  comparable sales",
    "growth_comps_from_quarters": "  (comparable sales: average of the quarters, 1 = yes)",
    "growth_units": "  growth in average units",
    "growth_remainder": "  remainder (currency, refranchising, new units, ...)",
    "sales_per_unit": "Sales per average unit",
    "average_unit_sales_reported": "Average unit sales (company's own)",
    "operating_income_per_unit": "Operating income per average unit",
    "capex_per_opening": "Capex per unit opened",
}
QUALITY_PERCENT = {
    "roic",
    "roic_new_capital",
    "reinvestment_rate",
    "roic_lease",
    "roic_new_capital_lease",
    "reinvestment_rate_lease",
    "sales_growth",
    "growth_comps",
    "growth_units",
    "growth_remainder",
}
TRACK_COLUMNS = ["item", "years", "within_latest", "within_first", "miss_vs_mid", "raised", "cut", "unchanged"]
MAX_TAX_RATE = 0.5
MIN_NEW_CAPITAL = 0.05  # return on new capital needs capital to grow by 5% over the 3 years (else noise)


def _row(df: pd.DataFrame, key, columns) -> pd.Series:
    if key in df.index:
        return pd.to_numeric(df.loc[key], errors="coerce").reindex(columns)
    return pd.Series(np.nan, index=columns)


def _returns(nopat: pd.Series, capital: pd.Series) -> dict[str, pd.Series]:
    average = (capital + capital.shift(1)) / 2
    change3 = capital - capital.shift(3)
    grew = change3 > MIN_NEW_CAPITAL * capital.shift(3).abs()
    return {
        "roic": nopat / average,
        "roic_new_capital": ((nopat - nopat.shift(3)) / change3).where(grew),
        "reinvestment_rate": (capital - capital.shift(1)) / nopat,
    }


def quality(
    annual: pd.DataFrame,
    metrics: pd.DataFrame,
    leases: pd.DataFrame,
    kpis: pd.DataFrame,
    system_sales: pd.Series | None = None,
    quarterly_comps: pd.Series | None = None,
) -> pd.DataFrame:
    """Metric x fiscal year (``QUALITY_LABELS`` order). ``kpis``: ``parse.kpis.wide(..., "annual")``.
    ``quarterly_comps`` (fiscal quarter "2025Q3" -> comparable sales) stands in, as the average of a year's four
    quarters, where a company gives no full-year figure (Starbucks from FY2025); marked in the table."""
    cols = list(annual.columns)
    g = lambda key: _row(annual, key, cols)  # noqa: E731
    k = lambda key: _row(kpis, (key, "total"), cols)  # noqa: E731

    tax = (g("income_tax") / g("pretax_income")).clip(0, MAX_TAX_RATE)
    tax = tax.fillna(tax.median())
    nopat = g("operating_income") * (1 - tax)
    capital = g("equity") + _row(metrics, "net_debt", cols)
    out: dict[str, pd.Series] = {"nopat": nopat, "invested_capital": capital, **_returns(nopat, capital)}

    lease = _row(leases, "lease_debt", cols)
    nopat_lease = (g("operating_income") + _row(leases, "lease_interest", cols)) * (1 - tax)
    capital_lease = capital + lease
    lease_returns = _returns(nopat_lease, capital_lease)
    out |= {
        "lease_debt": lease,
        "lease_debt_estimated": _row(leases, "lease_debt_estimated", cols).astype(float),
        "nopat_lease": nopat_lease.where(lease.notna()),
        "invested_capital_lease": capital_lease,
        **{f"{key}_lease": value for key, value in lease_returns.items()},
    }

    sales = system_sales.reindex(cols) if system_sales is not None else g("revenue")
    units = k("units")
    average_units = (units + units.shift(1)) / 2
    growth, comps = sales / sales.shift(1) - 1, k("comparable_sales")
    from_quarters = _annual_mean(quarterly_comps, cols).where(comps.isna())
    comps = comps.fillna(from_quarters)
    unit_growth = average_units / average_units.shift(1) - 1
    openings = k("units_opened").fillna(k("units_net_opened"))
    out |= {
        "sales_growth": growth,
        "growth_comps": comps,
        "growth_comps_from_quarters": from_quarters.notna().astype(float).where(comps.notna()),
        "growth_units": unit_growth,
        "growth_remainder": (1 + growth) / ((1 + comps) * (1 + unit_growth)) - 1,
        "sales_per_unit": sales / average_units,
        "average_unit_sales_reported": k("average_restaurant_sales"),
        "operating_income_per_unit": g("operating_income") / average_units,
        "capex_per_opening": (g("capex") / openings).where(openings > 0),
    }
    table = pd.DataFrame(out).T
    return table.loc[[key for key in QUALITY_LABELS if key in table.index]]


def _annual_mean(quarterly: pd.Series | None, columns) -> pd.Series:
    """Average of each fiscal year's four quarters ("2025Q1".."2025Q4" -> "FY2025"); NaN unless all four exist."""
    if quarterly is None or quarterly.empty:
        return pd.Series(np.nan, index=columns)
    values = quarterly.dropna()
    years = pd.Series(["FY" + str(q)[:4] for q in values.index], index=values.index)
    grouped = values.groupby(years.values)
    return grouped.mean().where(grouped.size() == 4).reindex(columns)


def track_record(compared: pd.DataFrame) -> pd.DataFrame:
    """Per guidance item (and "all"): years with a reported result, the share within the latest and within the first
    guidance, the median miss against the latest range's midpoint (an open range: its given end; the median, as one
    odd year, such as Starbucks' FY2013 tax rate of 104% after a litigation charge, would swamp a mean), and how often
    the latest guidance was above (raised), below (cut) or equal to the first."""
    if compared.empty:
        return pd.DataFrame(columns=TRACK_COLUMNS)
    done = compared[compared["vs_latest"].isin(["within", "above", "below"])].copy()
    if done.empty:
        return pd.DataFrame(columns=TRACK_COLUMNS)
    mid = lambda low, high: low.fillna(high).add(high.fillna(low)) / 2  # noqa: E731
    done["_miss"] = done["actual"] - mid(done["latest_low"], done["latest_high"])
    move = mid(done["latest_low"], done["latest_high"]) - mid(done["first_low"], done["first_high"])
    scale = mid(done["first_low"], done["first_high"]).abs()
    tolerance = np.maximum(scale * 1e-3, 1e-9)
    done["_raised"], done["_cut"] = move > tolerance, move < -tolerance
    done["_same"] = ~(done["_raised"] | done["_cut"])

    def summary(rows: pd.DataFrame, item: str) -> dict:
        return {
            "item": item,
            "years": len(rows),
            "within_latest": (rows["vs_latest"] == "within").mean(),
            "within_first": (rows["vs_first"] == "within").mean(),
            "miss_vs_mid": rows["_miss"].median() if item != "all" else np.nan,  # units differ between items
            "raised": int(rows["_raised"].sum()),
            "cut": int(rows["_cut"].sum()),
            "unchanged": int(rows["_same"].sum()),
        }

    rows = [summary(group, item) for item, group in done.groupby("item", sort=False)]
    rows.append(summary(done, "all"))
    return pd.DataFrame(rows, columns=TRACK_COLUMNS)
