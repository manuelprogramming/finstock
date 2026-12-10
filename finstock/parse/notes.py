"""Figures from the notes to the statements: payment schedules by year, and metrics that need them (pure).

Schedules are amounts due in each of the five years after a fiscal year end and thereafter, undiscounted: debt
principal, lease payments the company owes, and rent it will receive as a lessor. Each is tagged per bucket in the
10-K (``debt_due_y1`` .. ``debt_due_after5``); ``schedules`` lays them out as (schedule, due) x fiscal year.
"""

from __future__ import annotations

import calendar
from datetime import date

import numpy as np
import pandas as pd

SCHEDULES = {"debt": "debt_due", "lease": "lease_due", "rent": "rent_receivable"}
BUCKETS = {"y1": "year 1", "y2": "year 2", "y3": "year 3", "y4": "year 4", "y5": "year 5", "after5": "after 5"}
SCHEDULE_LABELS = {
    "debt": "Debt principal due",
    "lease": "Lease payments due (as lessee)",
    "rent": "Rent receivable (as lessor, from franchisees)",
}
NOTE_METRIC_LABELS = {
    "lease_adjusted_net_debt": "Net debt + lease liabilities",
    "lease_adjusted_leverage": "(Net debt + leases) / EBITDA",
    "debt_due_2y_pct": "Debt due within two years (% of scheduled debt)",
    "rent_coverage": "Rent received / rent paid",
    "sbc_revenue_pct": "Share-based compensation (% of revenue)",
    "fcf_after_sbc": "Free cash flow after share-based compensation",
    "sbc_fcf_pct": "Share-based compensation (% of FCF)",
    "cash_tax_rate": "Cash tax rate (taxes paid / pretax income)",
    "current_tax_pct": "Current tax (% of tax expense)",
    "foreign_pretax_pct": "Foreign pretax income (% of total)",
    "interest_paid_to_expense": "Interest paid / interest expense",
}
NOTE_RATIOS = {"lease_adjusted_leverage", "rent_coverage", "interest_paid_to_expense"}


# Lease liabilities and right-of-use assets are on the balance sheet from ASC 842, required for fiscal years starting
# after 15 December 2018: FY2019 for a December year end (McDonald's), FY2020 for a September one (Starbucks).
# Earlier filings tag a zero asset at the year end before and the opening liability on the adoption date, which
# would land in the year before adoption.
LEASE_BALANCES = ("lease_liabilities", "right_of_use_assets")
ASC_842_FROM = date(2018, 12, 15)


def first_asc_842_year(fye_month: int = 12) -> int:
    """The first fiscal year that starts after 15 December 2018."""
    fy = ASC_842_FROM.year
    while date(fy - 1, fye_month, calendar.monthrange(fy - 1, fye_month)[1]) < ASC_842_FROM:
        fy += 1
    return fy


def clean_notes(wide: pd.DataFrame, fye_month: int = 12) -> pd.DataFrame:
    """Drop lease balances before ASC 842 (columns "FY2018" or "2018Q4"; quarters are labelled by fiscal year)."""
    out = wide.copy()
    first = first_asc_842_year(fye_month)
    early = [c for c in out.columns if int(str(c).removeprefix("FY")[:4]) < first]
    for key in LEASE_BALANCES:
        if key in out.index:
            out.loc[key, early] = np.nan
    return out.dropna(how="all")


def is_note_kpi(keys) -> np.ndarray:
    """KPI rows that belong with the notes (schedule buckets and the employee count read from the 10-K text)."""
    prefixes = tuple(f"{p}_" for p in SCHEDULES.values())
    return np.array([k == "employees" or str(k).startswith(prefixes) for k in keys], dtype=bool)


def with_employees(table: pd.DataFrame, kpis: pd.DataFrame) -> pd.DataFrame:
    """Append the year-end employee count (a 10-K text KPI) as an ``employees`` row."""
    rows = kpis[(kpis["kpi"] == "employees") & (kpis["segment"] == "total")] if len(kpis) else kpis
    if rows.empty:
        return table
    series = pd.Series(rows["value"].to_numpy(), index=[f"FY{fy}" for fy in rows["fy"]], name="employees")
    series = series[~series.index.duplicated(keep="last")]
    out = pd.concat([table, series.to_frame().T])
    return out[sorted(out.columns)]


def text_schedule(kpis: pd.DataFrame) -> pd.DataFrame:
    """Schedule buckets read from filing text (KPI rows such as ``debt_due_y1``) as concept x fiscal year."""
    keys = {f"{prefix}_{b}" for prefix in SCHEDULES.values() for b in [*BUCKETS, "total"]}
    rows = kpis[kpis["kpi"].isin(keys) & (kpis["segment"] == "total")] if len(kpis) else kpis
    if rows.empty:
        return pd.DataFrame()
    wide = rows.pivot_table(index="kpi", columns="fy", values="value", aggfunc="first")
    wide.columns = [f"FY{c}" for c in wide.columns]
    return wide


def schedules(wide: pd.DataFrame, text: pd.DataFrame | None = None) -> pd.DataFrame:
    """(schedule, due) x fiscal year from the bucket concepts; "total" is the filed total, else the buckets' sum.
    ``text`` (concept x fiscal year, from ``text_schedule``) replaces the tagged buckets of a schedule in the years
    it covers: a year comes from one source, never mixed."""
    if text is not None and not text.empty:
        wide = wide.copy() if not wide.empty else pd.DataFrame()
        for prefix in SCHEDULES.values():
            keys = [k for k in text.index if k.startswith(prefix + "_")]
            if not keys:
                continue
            years = [c for c in text.columns if text.loc[keys, c].notna().any()]
            own = [k for k in wide.index if k.startswith(prefix + "_")]
            for col in years:
                if col not in wide.columns:
                    wide[col] = np.nan
                wide.loc[own, col] = np.nan
            for k in keys:
                for col in years:
                    wide.loc[k, col] = text.loc[k, col]
        wide = wide[sorted(wide.columns)]
    rows = {}
    for schedule, prefix in SCHEDULES.items():
        parts = [wide.loc[f"{prefix}_{b}"] for b in BUCKETS if f"{prefix}_{b}" in wide.index]
        if not parts:
            continue
        for bucket, label in BUCKETS.items():
            key = f"{prefix}_{bucket}"
            if key in wide.index:
                rows[(schedule, label)] = wide.loc[key]
        summed = pd.concat(parts, axis=1).sum(axis=1, min_count=1)
        filed = wide.loc[f"{prefix}_total"] if f"{prefix}_total" in wide.index else pd.Series(np.nan, summed.index)
        rows[(schedule, "total")] = filed.fillna(summed)
    if not rows:
        return pd.DataFrame()
    out = pd.DataFrame(rows).T
    out.index = pd.MultiIndex.from_tuples(out.index, names=["schedule", "due"])
    return out.dropna(axis=1, how="all")


def note_metrics(fin: pd.DataFrame, notes: pd.DataFrame, sched: pd.DataFrame, metrics: pd.DataFrame) -> pd.DataFrame:
    """Metrics per fiscal year that combine the notes with the statements (all tables fiscal-year columns)."""
    cols = fin.columns

    def g(df: pd.DataFrame, key) -> pd.Series:
        return df.loc[key].reindex(cols) if key in df.index else pd.Series(np.nan, index=cols)

    revenue = g(fin, "revenue")
    fcf, ebitda, net_debt = g(metrics, "free_cash_flow"), g(metrics, "ebitda"), g(metrics, "net_debt")
    leases = g(notes, "lease_liabilities")
    sbc = g(notes, "sbc_expense")
    debt_total = g(sched, ("debt", "total"))
    tax = g(fin, "income_tax")
    pretax_us, pretax_foreign = g(notes, "pretax_income_us"), g(notes, "pretax_income_foreign")
    out = {
        "lease_adjusted_net_debt": net_debt + leases,
        "lease_adjusted_leverage": (net_debt + leases) / ebitda,
        "debt_due_2y_pct": (g(sched, ("debt", "year 1")).fillna(0) + g(sched, ("debt", "year 2"))) / debt_total,
        "rent_coverage": g(notes, "rental_income") / g(notes, "rent_expense"),
        "sbc_revenue_pct": sbc / revenue,
        "fcf_after_sbc": fcf - sbc,
        "sbc_fcf_pct": sbc / fcf,
        "cash_tax_rate": g(notes, "taxes_paid") / g(fin, "pretax_income"),
        "current_tax_pct": g(notes, "current_tax") / tax,
        "foreign_pretax_pct": pretax_foreign / (pretax_us + pretax_foreign),
        "interest_paid_to_expense": g(notes, "interest_paid") / g(fin, "interest_expense"),
    }
    df = pd.DataFrame(out).T
    return df.dropna(axis=1, how="all")
