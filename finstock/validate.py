"""Plausibility checks on the extracted statements, and a cross-check against SEC's own XBRL extraction (pure)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from .parse.ixbrl import duration_months
from .parse.normalize import fiscal_period
from .plugin import Concept


@dataclass(frozen=True)
class Check:
    name: str
    period: str
    status: str  # "ok", "warn", "fail"
    detail: str


def _close(a: float, b: float, rel: float, abs_tol: float = 0.0) -> bool:
    return math.isclose(a, b, rel_tol=rel, abs_tol=abs_tol)


def statement_checks(wide: pd.DataFrame) -> list[Check]:
    out: list[Check] = []

    def val(key: str, col: str) -> float | None:
        if key not in wide.index:
            return None
        v = wide.at[key, col]
        return None if pd.isna(v) else float(v)

    for col in wide.columns:
        a, le = val("total_assets", col), val("liabilities_and_equity", col)
        if a is not None and le is not None:
            ok = _close(a, le, 1e-4)
            out.append(Check("assets = liabilities + equity", col, "ok" if ok else "fail", f"{a:,.0f} vs {le:,.0f}"))
        ni, sh, eps = val("net_income", col), val("shares_diluted", col), val("eps_diluted", col)
        if ni is not None and sh and eps is not None:
            calc = ni / sh
            ok = _close(calc, eps, 0.02, 0.02)
            out.append(
                Check("EPS = net income / diluted shares", col, "ok" if ok else "fail", f"{calc:.2f} vs {eps:.2f}")
            )
        rev, cost, op = val("revenue", col), val("total_costs", col), val("operating_income", col)
        if rev is not None and cost is not None and op is not None:
            ok = _close(rev - cost, op, 1e-3, 1e6)
            out.append(
                Check(
                    "revenue - costs = operating income", col, "ok" if ok else "fail", f"{rev - cost:,.0f} vs {op:,.0f}"
                )
            )
        pre, tax = val("pretax_income", col), val("income_tax", col)
        if pre is not None and tax is not None and ni is not None:
            ok = _close(pre - tax, ni, 1e-3, 1e6)
            out.append(
                Check("pretax - tax = net income", col, "ok" if ok else "fail", f"{pre - tax:,.0f} vs {ni:,.0f}")
            )
    return out


def quarter_checks(facts: pd.DataFrame, concepts: dict[str, Concept]) -> list[Check]:
    """Reported quarters Q1+Q2+Q3 must add up to the reported nine-month year-to-date value."""
    out = []
    flows = facts[facts["months"].notna()]
    for (concept, fy), grp in flows.groupby(["concept", "fy"]):
        if not concepts[concept].additive:
            continue
        q = {int(r.fq): r.value for r in grp[grp["months"] == 3].itertuples()}
        nine = grp[grp["months"] == 9]
        if {1, 2, 3} <= set(q) and len(nine):
            total, ytd = q[1] + q[2] + q[3], float(nine["value"].iloc[0])
            status = "ok" if _close(total, ytd, 1e-3, 1.5e6) else "warn" if _close(total, ytd, 1e-2) else "fail"
            out.append(Check(f"Q1+Q2+Q3 = 9M YTD ({concept})", f"FY{fy}", status, f"{total:,.0f} vs {ytd:,.0f}"))
    return out


def outlier_checks(annual: pd.DataFrame, threshold: float = 0.5) -> list[Check]:
    out = []
    for concept in annual.index:
        row = annual.loc[concept].dropna()
        for prev, cur in zip(row.index[:-1], row.index[1:], strict=True):
            a, b = row[prev], row[cur]
            if a and abs(b / a - 1) > threshold and abs(a) > 1e6:
                out.append(Check(f"YoY change > {threshold:.0%} ({concept})", cur, "warn", f"{a:,.0f} -> {b:,.0f}"))
    return out


def edgar_crosscheck(
    annual: pd.DataFrame,
    company_facts: dict,
    concepts: dict[str, Concept],
    fye_month: int = 12,
    rel_tol: float = 0.005,
) -> list[Check]:
    """Compare each annual value with SEC's companyfacts (latest 10-K filing per period, same tag preference)."""
    gaap = {}
    for taxonomy, tags in company_facts.get("facts", {}).items():
        prefix = {"us-gaap": "us-gaap", "dei": "dei"}.get(taxonomy, taxonomy)
        for name, spec in tags.items():
            gaap[f"{prefix}:{name}"] = spec
    out = []
    for concept in annual.index:
        reference: dict[str, float] = {}
        for tag in reversed(concepts[concept].tags):  # preferred tag last, so it wins
            for unit_values in gaap.get(tag, {}).get("units", {}).values():
                entries = sorted(
                    (e for e in unit_values if e.get("form", "").startswith("10-K")), key=lambda e: e.get("filed", "")
                )
                for e in entries:
                    if "start" in e and duration_months(e["start"], e["end"]) != 12:
                        continue
                    fy, fq = fiscal_period(e["end"], fye_month)
                    if "start" not in e and fq != 4:
                        continue
                    reference[f"FY{fy}"] = float(e["val"])
        for col, ours in annual.loc[concept].dropna().items():
            if col not in reference:
                continue
            ref = reference[col]
            name = f"EDGAR cross-check ({concept})"
            if _close(float(ours), ref, rel_tol, 1e6 if abs(ref) > 1e8 else 0.011):
                out.append(Check(name, col, "ok", f"{ours:,.2f} vs SEC {ref:,.2f}"))
            elif ref and _close(float(ours) / ref, 1e6, rel_tol):
                # SEC copies the filing's tagging error; our value carries the repaired "in millions" scale.
                out.append(Check(name, col, "warn", f"{ours:,.0f} vs SEC {ref:,.2f} (filing tagged millions unscaled)"))
            else:
                out.append(Check(name, col, "fail", f"{ours:,.2f} vs SEC {ref:,.2f}"))
    return out
