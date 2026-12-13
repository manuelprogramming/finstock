"""Restatements: values whose first report differs from the latest one (pure).

Works on the version tables ``extract`` writes (``fact_versions.csv``, ``kpi_versions.csv``): for every period, the
value as first reported (chosen among the versions of the earliest filing exactly as the latest view chooses) is set
against today's value.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

from .kpis import TOLERANCE, latest_kpis
from .normalize import latest_facts

RESTATEMENT_COLUMNS = [
    "item",
    "segment",
    "fy",
    "fq",
    "months",
    "start",
    "end",
    "first_value",
    "first_filed",
    "first_form",
    "value",
    "filed",
    "form",
    "change",
    "kind",
    "tag_changed",
    "url",
]
REL_TOL = 0.001  # besides the rounding per unit (``kpis.TOLERANCE``): 0.1% of the value


def restatements(versions: pd.DataFrame, table: str = "facts") -> pd.DataFrame:
    """Every period whose latest value differs from the first reported one. ``table``: "facts" (statement and note
    concepts) or "kpis". ``change`` is latest / first - 1 (NaN where the first value is 0). ``kind`` is "sign" where
    only the sign changed (a sign error in the XBRL of one filing, set right by a later one), else "value";
    ``tag_changed`` marks a fact now read from another XBRL tag (a definition change rather than a new figure is
    possible)."""
    if versions.empty:
        return pd.DataFrame(columns=RESTATEMENT_COLUMNS)
    if table == "facts":
        item, key, latest = "concept", ["concept", "_start", "end"], latest_facts
    elif table == "kpis":
        item, key, latest = "kpi", ["kpi", "segment", "_start", "end"], latest_kpis
    else:
        raise ValueError("table must be 'facts' or 'kpis'")
    now = _keyed(latest(versions), key)
    first = _keyed(_first_reports(versions, key, latest), key)
    both = now.merge(first, on=key, suffixes=("", "_first"))
    diff = (both["value"] - both["value_first"]).abs()
    scale = both[["value", "value_first"]].abs().max(axis=1)
    tol = both["unit"].map(TOLERANCE).fillna(0.0)
    moved = (diff > tol) & (diff > REL_TOL * scale) & (both["filed"] > both["filed_first"])
    out = both[moved]
    if out.empty:
        return pd.DataFrame(columns=RESTATEMENT_COLUMNS)
    first_value = out["value_first"]
    change = (out["value"] / first_value.where(first_value != 0)) - 1
    tags = out["tag"] != out["tag_first"] if "tag" in out else pd.Series(False, index=out.index)
    result = pd.DataFrame(
        {
            "item": out[item],
            "segment": out.get("segment"),  # KPIs only
            "fy": out["fy"],
            "fq": out["fq"],
            "months": out["months"],
            "start": out["start"],
            "end": out["end"],
            "first_value": first_value,
            "first_filed": out["filed_first"],
            "first_form": out["form_first"],
            "value": out["value"],
            "filed": out["filed"],
            "form": out["form"],
            "change": change,
            "kind": ((out["value"] + first_value).abs() <= tol[moved]).map({True: "sign", False: "value"}),
            "tag_changed": tags,
            "url": out["url"],
        }
    )
    return result.sort_values(["item", "end", "start"], na_position="first")[RESTATEMENT_COLUMNS].reset_index(drop=True)


def _keyed(df: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    df = df.assign(_start=df["start"].fillna(""))
    if "segment" in key:
        df = df.assign(segment=df["segment"].fillna(""))
    return df


def _first_reports(versions: pd.DataFrame, key: list[str], latest: Callable[..., pd.DataFrame]) -> pd.DataFrame:
    """The latest view of only the earliest filing of each period."""
    df = _keyed(versions, key)
    earliest = df.groupby(key, dropna=False)["filed"].transform("min")
    first = df[df["filed"] == earliest].drop(columns=["_start"])
    if "segment" in key:
        first = first.assign(segment=first["segment"].replace("", None))
    return latest(first)
