"""Checks on the 10-K notes: tax split, pretax split, schedules, debt maturities (pure)."""

from __future__ import annotations

import pandas as pd

from .core import Check, close


def note_checks(annual: pd.DataFrame, notes: pd.DataFrame, schedule: pd.DataFrame, text: pd.DataFrame) -> list[Check]:
    """Checks on the 10-K notes (all tables concept x fiscal year): the income tax split adds up to the statement's
    tax expense and the U.S. / foreign pretax income to pretax income; each schedule's buckets add up to its filed
    total; tagged debt maturities agree with the 10-K text (a warning: the text is used where they differ); the
    scheduled debt is close to the balance sheet's debt (it is before fair value adjustments and debt costs)."""
    out: list[Check] = []

    def val(df: pd.DataFrame, key: str, col: str) -> float | None:
        if key not in df.index or col not in df.columns or pd.isna(df.at[key, col]):
            return None
        return float(df.at[key, col])

    def add(name: str, col: str, calc: float, filed: float, status_bad: str = "fail", rel: float = 1e-3) -> None:
        ok = close(calc, filed, rel, 2e6)
        out.append(Check(name, col, "ok" if ok else status_bad, f"{calc / 1e6:,.1f} vs {filed / 1e6:,.1f}"))

    for col in notes.columns:
        cur, dfr, tax = val(notes, "current_tax", col), val(notes, "deferred_tax", col), val(annual, "income_tax", col)
        if cur is not None and dfr is not None and tax is not None:
            add("current + deferred tax = income tax", col, cur + dfr, tax)
        for kind, total in (("current", cur), ("deferred", dfr)):
            parts = [val(notes, f"{kind}_tax_{p}", col) for p in ("federal", "state", "foreign")]
            if total is not None and all(p is not None for p in parts):
                add(f"{kind} tax: federal + state + foreign = total", col, sum(parts), total)
        us, foreign, pre = val(notes, "pretax_income_us", col), val(notes, "pretax_income_foreign", col), None
        pre = val(annual, "pretax_income", col)
        if us is not None and foreign is not None and pre is not None:
            add("pretax income: U.S. + foreign = total", col, us + foreign, pre)

    buckets = ("y1", "y2", "y3", "y4", "y5", "after5")
    for col in schedule.columns:
        for prefix, name in (("lease_due", "lease payments"), ("rent_receivable", "rent receivable")):
            parts = [val(schedule, f"{prefix}_{b}", col) for b in buckets]
            total = val(schedule, f"{prefix}_total", col)
            if total is not None and all(p is not None for p in parts):
                add(f"{name}: years 1-5 + thereafter = total", col, sum(parts), total)
    for col in text.columns if not text.empty else []:
        diffs = []
        for b in buckets:
            t, x = val(text, f"debt_due_{b}", col), val(schedule, f"debt_due_{b}", col)
            if t is not None and x is not None and not close(t, x, 1e-3, 2e6):
                diffs.append(f"{b} {x / 1e6:,.0f} tagged vs {t / 1e6:,.0f} in the text")
        tagged = any(val(schedule, f"debt_due_{b}", col) is not None for b in buckets)
        if tagged:
            status = "warn" if diffs else "ok"
            out.append(Check("debt maturities: XBRL = 10-K text", col, status, "; ".join(diffs) or "all buckets"))
        parts = [val(text, f"debt_due_{b}", col) for b in buckets]
        debt = val(annual, "long_term_debt", col)
        if debt is not None and all(p is not None for p in parts):
            debt += val(annual, "short_term_debt", col) or 0.0
            add("debt maturities ~ balance sheet debt", col, sum(parts), debt, "warn", rel=0.05)
    return out
