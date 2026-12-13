"""Operating KPIs from earnings releases and supplements: the record format and its tables (pure).

Company plugins read their own release tables (formats differ per company) and return rows built with ``kpi_row``.
Each value has a KPI key ("comparable_sales"), a segment ("us", "iom", "total", or "iom/France" for a country in
a segment), a period and the document it came from. Percentages are stored as fractions (0.057 for 5.7%), money in
currency units, counts as numbers.

The same value appears in several documents: this year's release repeats last year's figure as its comparison
column. ``kpi_table`` keeps the most recently filed value, so restated figures win, and notes when a later document
changed a value.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterable
from datetime import date, timedelta

import pandas as pd

from ..models import Publication
from .normalize import fiscal_period

KPI_COLUMNS = [
    "kpi",
    "segment",
    "fy",
    "fq",
    "months",
    "start",
    "end",
    "value",
    "unit",
    "source_table",
    "form",
    "filed",
    "url",
    "note",
]
# Differences smaller than these are rounding, not restatements (money is reported to $0.1M or $1M).
TOLERANCE = {"pure": 0.0005, "usd": 1.0e6, "usd/shares": 0.005, "count": 0.5}


def months_before(end: str, months: int) -> str:
    """Start date of the ``months``-long period ending on ``end`` (both inclusive)."""
    d = date.fromisoformat(end) + timedelta(days=1)
    m = d.month - months
    y = d.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    return date(y, m, min(d.day, monthrange(y, m)[1])).isoformat()


def year_before(day: str) -> str:
    d = date.fromisoformat(day)
    return date(d.year - 1, d.month, min(d.day, monthrange(d.year - 1, d.month)[1])).isoformat()


def kpi_row(
    pub: Publication,
    kpi: str,
    segment: str,
    value: float | None,
    unit: str,
    end: str,
    months: int | None,
    source_table: str,
    fye_month: int = 12,
    note: str = "",
) -> dict | None:
    """One KPI value; ``months`` is None for a point-in-time value (restaurant count)."""
    if value is None:
        return None
    fy, fq = fiscal_period(end, fye_month)
    return {
        "kpi": kpi,
        "segment": segment,
        "fy": fy,
        "fq": fq,
        "months": months,
        "start": months_before(end, months) if months else None,
        "end": end,
        "value": value,
        "unit": unit,
        "source_table": source_table,
        "form": pub.kind,
        "filed": pub.published or "",
        "url": pub.url,
        "note": note,
    }


def kpi_versions(rows: Iterable[dict | None]) -> pd.DataFrame:
    """Every KPI value each report gives, before ``kpi_table`` picks one per period."""
    return pd.DataFrame([r for r in rows if r is not None], columns=KPI_COLUMNS)


def latest_kpis(versions: pd.DataFrame, as_of: str | None = None) -> pd.DataFrame:
    """``kpi_table`` of the versions, optionally only from reports filed on or before ``as_of`` (ISO date)."""
    df = versions if as_of is None else versions[versions["filed"] <= as_of]
    return kpi_table(df.astype(object).where(df.notna(), None).to_dict("records"))


def kpi_table(rows: Iterable[dict | None]) -> pd.DataFrame:
    """One row per (kpi, segment, period): the most recently filed value, noting restatements."""
    rows = [r for r in rows if r is not None]
    if not rows:
        return pd.DataFrame(columns=KPI_COLUMNS)
    df = pd.DataFrame(rows, columns=KPI_COLUMNS)
    df["_start"] = df["start"].fillna("")
    # Latest filing first; within one filing the current-period column before a comparison column.
    df["_comparison"] = df["note"].str.startswith("comparison")
    df = df.sort_values(
        ["kpi", "segment", "_start", "end", "filed", "_comparison"], ascending=[True, True, True, True, False, True]
    )
    key = ["kpi", "segment", "_start", "end"]
    df["_order"] = range(len(df))
    best = df.drop_duplicates(key, keep="first")
    # Older reports that gave a different value: the oldest of them is the original figure.
    both = df.merge(best[[*key, "value", "filed", "unit"]], on=key, suffixes=("", "_best"))
    tol = both["unit_best"].map(TOLERANCE).fillna(0)
    older = both[(both["filed"] < both["filed_best"]) & ((both["value"] - both["value_best"]).abs() > tol)]
    first = older.sort_values("_order").groupby(key, sort=False).tail(1)
    notes = [
        f"restated: was {v:g} in the report filed {f}" for v, f in zip(first["value"], first["filed"], strict=True)
    ]
    first = first.assign(_restated=notes)
    out = best.merge(first[[*key, "_restated"]], on=key, how="left")
    out["note"] = [r if isinstance(r, str) else n for r, n in zip(out["_restated"], out["note"], strict=True)]
    out = out.sort_values(["kpi", "segment", "_start", "end"])
    return out[KPI_COLUMNS].reset_index(drop=True)


def wide(kpis: pd.DataFrame, freq: str = "quarterly") -> pd.DataFrame:
    """(kpi, segment) x period: quarters ("2025Q3") or fiscal years ("FY2025")."""
    if kpis.empty:
        return pd.DataFrame()
    point = kpis["months"].isna()
    if freq == "quarterly":
        sel = kpis[point | (kpis["months"] == 3)]
        cols = sel["fy"].astype(int).astype(str) + "Q" + sel["fq"].astype(int).astype(str)
    elif freq == "annual":
        sel = kpis[(point & (kpis["fq"] == 4)) | (kpis["months"] == 12)]
        cols = "FY" + sel["fy"].astype(int).astype(str)
    else:
        raise ValueError("freq must be 'annual' or 'quarterly'")
    out = sel.assign(period=cols).pivot_table(
        index=["kpi", "segment"], columns="period", values="value", aggfunc="first"
    )
    return out[sorted(out.columns)]
