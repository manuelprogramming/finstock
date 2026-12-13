"""Checks on the filed statements: accounting identities, quarters against year-to-date values, large
year-on-year moves, business segments against the company total, and SEC's own XBRL extraction (pure)."""

from __future__ import annotations

import math

import pandas as pd

from ..parse.ixbrl import duration_months
from ..parse.normalize import fiscal_period
from ..plugin import Concept
from .core import Check, close, kpi_period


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
            ok = close(a, le, 1e-4)
            out.append(Check("assets = liabilities + equity", col, "ok" if ok else "fail", f"{a:,.0f} vs {le:,.0f}"))
        ni, sh, eps = val("net_income", col), val("shares_diluted", col), val("eps_diluted", col)
        if ni is not None and sh and eps is not None:
            calc = ni / sh
            ok = close(calc, eps, 0.02, 0.02)
            out.append(
                Check("EPS = net income / diluted shares", col, "ok" if ok else "fail", f"{calc:.2f} vs {eps:.2f}")
            )
        rev, cost, op = val("revenue", col), val("total_costs", col), val("operating_income", col)
        if rev is not None and cost is not None and op is not None:
            # Starbucks reports its share of equity investees' earnings in operating income, after total costs.
            equity = val("equity_investee_income", col)
            rev += (equity or 0.0) + (val("operating_gains", col) or 0.0)  # Starbucks: asset sales
            ok = close(rev - cost, op, 1e-3, 1e6)
            name = "revenue - costs" + (" + equity investees" if equity else "") + " = operating income"
            out.append(Check(name, col, "ok" if ok else "fail", f"{rev - cost:,.0f} vs {op:,.0f}"))
        pre, tax = val("pretax_income", col), val("income_tax", col)
        if pre is not None and tax is not None and ni is not None:
            disc = val("discontinued_operations", col) or 0.0  # sold businesses (McDonald's 2007: Boston Market)
            calc = pre - tax + disc - (val("noncontrolling_interest", col) or 0.0)
            name = "pretax - tax + discontinued = net income" if disc else "pretax - tax = net income"
            ok = close(calc, ni, 1e-3, 1e6)
            out.append(Check(name, col, "ok" if ok else "fail", f"{calc:,.0f} vs {ni:,.0f}"))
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
            status = "ok" if close(total, ytd, 1e-3, 1.5e6) else "warn" if close(total, ytd, 1e-2) else "fail"
            out.append(Check(f"Q1+Q2+Q3 = 9M YTD ({concept})", f"FY{fy}", status, f"{total:,.0f} vs {ytd:,.0f}"))
    return out


# Securities bought and held to maturity move by more than half from year to year as they mature and are rebought
# (Chipotle): treasury management, not a change in the business.
NO_OUTLIER_CHECK = frozenset({"short_term_investments", "long_term_investments"})


def outlier_checks(annual: pd.DataFrame, threshold: float = 0.5) -> list[Check]:
    out = []
    for concept in annual.index.difference(sorted(NO_OUTLIER_CHECK), sort=False):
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
    splits: tuple[tuple[str, float], ...] = (),
    tags_used: dict[tuple[str, str], str] | None = None,
) -> list[Check]:
    """Compare each annual value with SEC's companyfacts (latest 10-K filing per period, same tag preference).
    SEC keeps values as filed: a share count or per-share amount that differs by a stock split's ratio is ours
    restated (``splits``), and passes. ``tags_used`` ((concept, "FY2025") -> tag of our value) compares each value
    with SEC's for the same tag; a company's own tags (``sbux:...``) are not in SEC's dataset and are skipped."""
    ratios = {r for _day, r in splits}
    total = math.prod(ratios) if ratios else None
    if total:
        ratios.add(total)
    gaap = {}
    for taxonomy, tags in company_facts.get("facts", {}).items():
        prefix = {"us-gaap": "us-gaap", "dei": "dei"}.get(taxonomy, taxonomy)
        for name, spec in tags.items():
            gaap[f"{prefix}:{name}"] = spec
    out = []
    for concept in annual.index:
        reference: dict[str, float] = {}
        by_tag: dict[str, dict[str, float]] = {}
        for tag in reversed(concepts[concept].tags):  # preferred tag last, so it wins
            by_tag[tag] = {}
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
                    by_tag[tag][f"FY{fy}"] = float(e["val"])
        for col, ours in annual.loc[concept].dropna().items():
            source = (tags_used or {}).get((concept, col))
            ref = by_tag.get(source, {}).get(col) if source else reference.get(col)
            if ref is None:
                continue
            name = f"EDGAR cross-check ({concept})"
            if close(float(ours), ref, rel_tol, 1e6 if abs(ref) > 1e8 else 0.011):
                out.append(Check(name, col, "ok", f"{ours:,.2f} vs SEC {ref:,.2f}"))
            elif ref and any(
                close(float(ours) * r, ref, rel_tol, 0.011) or close(float(ours), ref * r, rel_tol) for r in ratios
            ):
                out.append(Check(name, col, "ok", f"{ours:,.2f} vs SEC {ref:,.2f} (restated for the stock split)"))
            elif ref and close(float(ours) / ref, 1e6, rel_tol):
                # SEC copies the filing's tagging error; our value carries the repaired "in millions" scale.
                out.append(Check(name, col, "warn", f"{ours:,.0f} vs SEC {ref:,.2f} (filing tagged millions unscaled)"))
            else:
                out.append(Check(name, col, "fail", f"{ours:,.2f} vs SEC {ref:,.2f}"))
    return out


def segment_checks(segments: pd.DataFrame, facts: pd.DataFrame) -> list[Check]:
    """Business segments add up to the company total of each concept and period (within $1M of rounding a segment)."""
    if segments.empty:
        return []
    key = ["concept", "fy", "fq", "months", "end"]
    seg = segments.assign(months=segments["months"].fillna(0))
    totals = facts.assign(months=facts["months"].fillna(0)).drop_duplicates(key).set_index(key)["value"]
    out = []
    for (concept, fy, fq, months, end), group in seg.groupby(key):
        if len(group) < 2 or (concept, fy, fq, months, end) not in totals.index:
            continue
        s, t = float(group["value"].sum()), float(totals.loc[(concept, fy, fq, months, end)])
        ok = close(s, t, 0.0, 1e6 * len(group))
        period = kpi_period(pd.Series({"fy": fy, "fq": fq, "months": months or None}))
        detail = f"{s / 1e6:,.1f} vs {t / 1e6:,.1f} million ({', '.join(sorted(group['segment']))})"
        out.append(Check(f"segments add up ({concept.replace('_', ' ')})", period, "ok" if ok else "fail", detail))
    return out
