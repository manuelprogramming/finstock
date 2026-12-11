"""Coverage: the periods for which a core KPI or the guidance is missing (pure).

The other checks look at the values that were read; a period the reader skipped leaves nothing to check. Here the
plugin names the KPIs every report should give (``CompanyPlugin.coverage``), and each fiscal period without one is a
warning: a release format the reader does not handle, a document the crawl did not find, or a figure the company
never published. The last kind is listed in ``CompanyPlugin.known_gaps`` with its reason, so a clean run shows
only new gaps.
"""

from __future__ import annotations

from collections.abc import Iterable

import pandas as pd

from ..parse.normalize import fiscal_period
from ..rules import Coverage, GuidanceCoverage
from .core import Check


def coverage_checks(
    kpis: pd.DataFrame,
    guidance: pd.DataFrame,
    facts: pd.DataFrame,
    rules: Iterable[Coverage | GuidanceCoverage],
    fye_month: int = 12,
) -> list[Check]:
    """One ``ok`` per rule when nothing is missing, otherwise a warning per missing period. The periods run to the
    latest period in the filed statements."""
    ends = facts.loc[facts["months"].isin((3, 6, 9, 12)), "end"] if len(facts) else []
    if not len(ends):
        return []
    last_fy, last_fq = max(fiscal_period(e, fye_month) for e in ends)
    out: list[Check] = []
    for rule in rules:
        if isinstance(rule, GuidanceCoverage):
            have = set(guidance["fy"].astype(int)) if len(guidance) else set()
            missing = [f"FY{fy}" for fy in range(rule.since, last_fy + 2) if fy not in have]
            name, span = "coverage (guidance)", f"FY{rule.since}-FY{last_fy + 1}"
        else:
            rows = kpis[(kpis["kpi"] == rule.kpi) & (kpis["segment"] == rule.segment)]
            rows = rows[rows["months"].isna()] if rule.months is None else rows[rows["months"] == rule.months]
            have = {fiscal_period(e, fye_month) for e in rows["end"]}
            first = fiscal_period(rule.since, fye_month)
            if rule.annual:
                periods = [(fy, 4) for fy in range(first[0], last_fy + (last_fq == 4))]
                have = {(fy, 4) for fy, q in have if q == 4}
            else:
                periods = [(fy, q) for fy in range(first[0], last_fy + 1) for q in range(1, 5)]
                periods = [p for p in periods if first <= p <= (last_fy, last_fq)]
            missing = [f"FY{fy}" if rule.annual else f"{fy}Q{q}" for fy, q in periods if (fy, q) not in have]
            name = f"coverage ({rule.kpi}, {rule.segment})"
            span = (
                (
                    f"FY{periods[0][0]}-FY{periods[-1][0]}"
                    if rule.annual
                    else f"{periods[0][0]}Q{periods[0][1]}-{last_fy}Q{last_fq}"
                )
                if periods
                else rule.since
            )
        if missing:
            out += [Check(name, period, "warn", "no value for this period") for period in missing]
        else:
            out.append(Check(name, span, "ok", "every period"))
    return out


def gap_keys(known_gaps: dict[tuple[str, str], str]) -> dict[tuple[str, str], str]:
    """``CompanyPlugin.known_gaps`` as ``apply_known`` keys: ("comparable_sales", "2008Q2") is the total,
    ("comparable_sales, us", ...) a segment, ("guidance", "FY2022") the guidance."""
    return {
        (f"coverage ({kpi})" if kpi == "guidance" or "," in kpi else f"coverage ({kpi}, total)", period): reason
        for (kpi, period), reason in known_gaps.items()
    }
