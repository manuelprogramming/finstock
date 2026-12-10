"""Checks on the release KPIs: the relations a company plugin declares (``finstock.rules``), restatements between
reports, and the segment results against the filed statements (pure)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

import pandas as pd

from ..rules import CountChange, KpiRule, PartsAddUp, ResultChecks, SegmentsAddUp
from .core import Check, kpi_period, sum_check

REPORT = ["url", "end", "months"]  # one table of one report


def kpi_checks(kpis: pd.DataFrame, rules: Iterable[KpiRule] = ()) -> list[Check]:
    """The plugin's KPI relations (segments and parts add up within each report, flows explain the change in a
    count), and a warning for each figure a later report changed."""
    if kpis.empty:
        return []
    out: list[Check] = []
    k = kpis.assign(months=kpis["months"].fillna(0))
    for rule in rules:
        if isinstance(rule, SegmentsAddUp):
            out += _segments_add_up(k, rule)
        elif isinstance(rule, PartsAddUp):
            out += _parts_add_up(k, rule)
        elif isinstance(rule, CountChange):
            out += _count_change(kpis, rule)
    # A later report changed a figure (restatement, new definition, divested markets).
    for _, row in kpis[kpis["note"].str.startswith("restated")].iterrows():
        out.append(Check(f"restated ({row['kpi']}, {row['segment']})", kpi_period(row), "warn", row["note"]))
    return out


def _segments_add_up(k: pd.DataFrame, rule: SegmentsAddUp) -> list[Check]:
    out = []
    rows = k[(k["kpi"] == rule.kpi) & ~k["segment"].str.contains("/", regex=False)]  # segments, not countries
    for _, group in rows.groupby(REPORT):
        total, parts = group[group["segment"] == "total"], group[group["segment"] != "total"]
        name = f"segments add up ({rule.kpi.replace('_', ' ')})"
        if len(total) == 1 and (c := sum_check(name, parts, total.iloc[0], rule.abs_tol, rule.rel_tol)):
            out.append(c)
    return out


def _parts_add_up(k: pd.DataFrame, rule: PartsAddUp) -> list[Check]:
    out = []
    rows = k[k["kpi"].isin([rule.total, *rule.parts])]
    for (*_, seg), group in rows.groupby([*REPORT, "segment"]):
        total, parts = group[group["kpi"] == rule.total], group[group["kpi"].isin(rule.parts)]
        if len(total) != 1 or (rule.all_parts and len(parts) != len(rule.parts)):
            continue
        if c := sum_check(f"{rule.label} ({seg})", parts, total.iloc[0], rule.abs_tol, rule.rel_tol):
            out.append(c)
    return out


def _count_change(kpis: pd.DataFrame, rule: CountChange) -> list[Check]:
    flows_kpis = [*rule.inflows, *rule.outflows]
    total = kpis[(kpis["segment"] == "total") & kpis["kpi"].isin([rule.count, *flows_kpis])]
    if total.empty:
        return []
    latest = total.sort_values("filed").groupby(["kpi", "end", "months"], dropna=False)["value"].last()
    counts = {end: v for (kpi, end, months), v in latest.items() if kpi == rule.count and pd.isna(months)}
    net: dict[tuple[str, float], float] = {}  # (end, months) -> inflows - outflows
    for (kpi, end, months), v in latest.items():
        if kpi in flows_kpis and not pd.isna(months):
            net[(end, months)] = net.get((end, months), 0.0) + (v if kpi in rule.inflows else -v)
    out = []
    for end in sorted(e for e, m in net if m == 12):
        year = net[(end, 12)]
        prior = max((e for e in counts if 350 < _days(e, end) < 380), default=None)
        if end in counts and prior:
            change = counts[end] - counts[prior]
            detail = (
                f"flows {year:+,.0f}, {rule.count.replace('_', ' ')} {counts[prior]:,.0f} -> {counts[end]:,.0f} "
                f"({change:+,.0f})"
            )
            out.append(Check(rule.label, f"FY{end[:4]}", "ok" if abs(year - change) < 0.5 else "warn", detail))
        quarters = [v for (e, m), v in net.items() if m == 3 and 0 <= _days(e, end) < 360]
        if len(quarters) == 4:
            detail = f"quarters {sum(quarters):,.0f} vs year {year:,.0f}"
            status = "ok" if abs(sum(quarters) - year) < 0.5 else "warn"
            out.append(
                Check(f"quarters add up ({' - '.join(flows_kpis).replace('_', ' ')})", f"FY{end[:4]}", status, detail)
            )
    return out


def _days(earlier: str, later: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def release_result_checks(
    kpis: pd.DataFrame, facts: pd.DataFrame, segments: pd.DataFrame, rules: ResultChecks | None = None
) -> list[Check]:
    """Checks on the segment results read from the releases (revenues, margins, SG&A, operating income).

    Operating margin = operating income / revenues wherever a release gives all three. With the plugin's
    ``rules``: within each report, segments add up to the total (where the report gives every segment: since 2019
    McDonald's leaves the company-operated margin of the developmental licensed markets blank) and the parts add up.
    Against the filings, release figures equal the 10-K/10-Q values; a difference up to 5% between documents filed
    at different times is a later restatement or reclassification (warn), more fails.
    """
    if kpis.empty:
        return []
    out: list[Check] = []
    k = kpis.assign(months=kpis["months"].fillna(0))

    # Operating margin = operating income / revenues.
    whole = k[k["segment"] == "total"].set_index(["kpi", "end", "months"])["value"]
    for (_, end, months), margin in whole[whole.index.get_level_values(0) == "operating_margin"].items():
        if ("operating_income", end, months) in whole.index and ("revenue", end, months) in whole.index:
            calc = whole[("operating_income", end, months)] / whole[("revenue", end, months)]
            period = kpi_period(k[(k["end"] == end) & (k["months"] == months)].iloc[0])
            ok = abs(calc - margin) <= 0.0006
            detail = f"{calc:.2%} computed vs {margin:.1%} reported"
            out.append(Check("operating margin = operating income / revenues", period, "ok" if ok else "fail", detail))
    if rules is None:
        return out

    complete = k[k["kpi"] == rules.complete] if rules.complete else k.iloc[0:0]
    expected = {key: set(group["segment"]) - {"total"} for key, group in complete.groupby(REPORT)}
    for (kpi, *key), group in k[k["kpi"].isin(rules.money)].groupby(["kpi", *REPORT]):
        total, parts = group[group["segment"] == "total"], group[group["segment"] != "total"]
        if len(total) != 1 or set(parts["segment"]) != expected.get(tuple(key), set(parts["segment"])):
            continue
        if c := sum_check(f"segments add up ({kpi.replace('_', ' ')})", parts, total.iloc[0], 2e6, 2e-3):
            out.append(c)

    money = k[k["kpi"].isin(rules.money)]
    for (*_, seg), group in money.groupby([*REPORT, "segment"]):
        for total_kpi, part_kpis in rules.parts:
            total, parts = group[group["kpi"] == total_kpi], group[group["kpi"].isin(part_kpis)]
            if len(total) == 1 and len(parts) == len(part_kpis):
                name = f"{' + '.join(p.replace('_', ' ') for p in part_kpis)} = {total_kpi.replace('_', ' ')} ({seg})"
                if c := sum_check(name, parts, total.iloc[0], 2e6, 2e-3):
                    out.append(c)

    # Against the filings: company totals in facts.csv, segments in segments.csv.
    filed = pd.concat([facts.assign(segment="total"), segments])
    filed = filed.assign(months=filed["months"].fillna(0)).rename(columns={"concept": "kpi"})
    cols = ["kpi", "segment", "end", "months"]
    both = k[k["kpi"].isin(rules.filed)].merge(
        filed[[*cols, "value", "filed"]].drop_duplicates(cols), on=cols, suffixes=("", "_filed")
    )
    for _, row in both.iterrows():
        diff = row["value"] - row["value_filed"]
        if abs(diff) <= 1e6:
            status = "ok"
        elif abs(diff) <= 0.05 * abs(row["value_filed"]) and row["filed"] != row["filed_filed"]:
            status = "warn"
        else:
            status = "fail"
        out.append(
            Check(
                f"release = filing ({row['kpi'].replace('_', ' ')}, {row['segment']})",
                kpi_period(row),
                status,
                f"{row['value'] / 1e6:,.1f} (release {row['filed']}) vs {row['value_filed'] / 1e6:,.1f} million "
                f"(filing {row['filed_filed']})",
            )
        )
    return out
