"""Check results and the helpers every group of checks uses (pure)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class Check:
    name: str
    period: str
    status: str  # "ok", "warn", "fail"
    detail: str


def close(a: float, b: float, rel: float, abs_tol: float = 0.0) -> bool:
    return math.isclose(a, b, rel_tol=rel, abs_tol=abs_tol)


def apply_known(checks: list[Check], known: dict[tuple[str, str], str]) -> list[Check]:
    """Turn failures that were investigated and explained (``CompanyPlugin.known_differences``: (check name,
    period) -> reason) into warnings that carry the reason; a warning gets the reason too. Passed checks are
    unchanged."""
    out = []
    for c in checks:
        reason = known.get((c.name, c.period))
        if reason and c.status in ("fail", "warn"):
            c = Check(c.name, c.period, "warn", f"{c.detail} (known: {reason})")
        out.append(c)
    return out


def kpi_period(row: pd.Series) -> str:
    months = row["months"]
    if pd.isna(months):
        return f"{int(row['fy'])}Q{int(row['fq'])}"
    if months == 12:
        return f"FY{int(row['fy'])}"
    return f"{int(row['fy'])}Q{int(row['fq'])}" + ("" if months == 3 else f" {int(months)}M")


def sum_check(name: str, parts: pd.DataFrame, total: pd.Series, abs_tol: float, rel: float = 0.0) -> Check | None:
    if len(parts) < 2:
        return None
    s, t = float(parts["value"].sum()), float(total["value"])
    ok = close(s, t, rel, abs_tol)
    return Check(name, kpi_period(total), "ok" if ok else "fail", f"{s:,.0f} vs {t:,.0f} ({total['url']})")
