"""Plausibility checks on the extracted statements, and a cross-check against SEC's own XBRL extraction (pure)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import pandas as pd

from .parse.ixbrl import duration_months
from .parse.kpis import year_before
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
            # Starbucks reports its share of equity investees' earnings in operating income, after total costs.
            equity = val("equity_investee_income", col)
            rev += (equity or 0.0) + (val("operating_gains", col) or 0.0)  # Starbucks: asset sales
            ok = _close(rev - cost, op, 1e-3, 1e6)
            name = "revenue - costs" + (" + equity investees" if equity else "") + " = operating income"
            out.append(Check(name, col, "ok" if ok else "fail", f"{rev - cost:,.0f} vs {op:,.0f}"))
        pre, tax = val("pretax_income", col), val("income_tax", col)
        if pre is not None and tax is not None and ni is not None:
            disc = val("discontinued_operations", col) or 0.0  # sold businesses (McDonald's 2007: Boston Market)
            calc = pre - tax + disc - (val("noncontrolling_interest", col) or 0.0)
            name = "pretax - tax + discontinued = net income" if disc else "pretax - tax = net income"
            ok = _close(calc, ni, 1e-3, 1e6)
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
            if _close(float(ours), ref, rel_tol, 1e6 if abs(ref) > 1e8 else 0.011):
                out.append(Check(name, col, "ok", f"{ours:,.2f} vs SEC {ref:,.2f}"))
            elif ref and any(
                _close(float(ours) * r, ref, rel_tol, 0.011) or _close(float(ours), ref * r, rel_tol) for r in ratios
            ):
                out.append(Check(name, col, "ok", f"{ours:,.2f} vs SEC {ref:,.2f} (restated for the stock split)"))
            elif ref and _close(float(ours) / ref, 1e6, rel_tol):
                # SEC copies the filing's tagging error; our value carries the repaired "in millions" scale.
                out.append(Check(name, col, "warn", f"{ours:,.0f} vs SEC {ref:,.2f} (filing tagged millions unscaled)"))
            else:
                out.append(Check(name, col, "fail", f"{ours:,.2f} vs SEC {ref:,.2f}"))
    return out


FRANCHISE_TYPES = [
    "restaurants_conventional_franchised",
    "restaurants_developmental_licensed",
    "restaurants_foreign_affiliated",
]


def _kpi_period(row: pd.Series) -> str:
    months = row["months"]
    if pd.isna(months):
        return f"{int(row['fy'])}Q{int(row['fq'])}"
    if months == 12:
        return f"FY{int(row['fy'])}"
    return f"{int(row['fy'])}Q{int(row['fq'])}" + ("" if months == 3 else f" {int(months)}M")


def _sum_check(name: str, parts: pd.DataFrame, total: pd.Series, abs_tol: float, rel: float = 0.0) -> Check | None:
    if len(parts) < 2:
        return None
    s, t = float(parts["value"].sum()), float(total["value"])
    ok = _close(s, t, rel, abs_tol)
    return Check(name, _kpi_period(total), "ok" if ok else "fail", f"{s:,.0f} vs {t:,.0f} ({total['url']})")


def kpi_checks(kpis: pd.DataFrame, facts: pd.DataFrame | None = None) -> list[Check]:
    """Checks on release KPIs: parts add up to totals within each report, restatements between reports, and
    systemwide sales growth against franchised sales plus company-operated sales from the filed statements."""
    if kpis.empty:
        return []
    out: list[Check] = []
    seg_level = ~kpis["segment"].str.contains("/", regex=False)
    keys = ["url", "end", "months"]
    k = kpis.assign(months=kpis["months"].fillna(0))

    # Segments add up to the total (restaurants, franchised sales), within one report.
    for kpi, tol, rel in (("restaurants", 0.5, 0.0), ("stores", 0.5, 0.0), ("franchised_sales", 2e6, 2e-3)):
        rows = k[(k["kpi"] == kpi) & seg_level]
        for _, group in rows.groupby(keys):
            total = group[group["segment"] == "total"]
            parts = group[group["segment"] != "total"]
            name = f"segments add up ({kpi.replace('_', ' ')})"
            if len(total) == 1 and (c := _sum_check(name, parts, total.iloc[0], tol, rel)):
                out.append(c)

    # Ownership types add up: franchised + company-operated = all restaurants; the franchised types = franchised.
    by_type = k[k["kpi"].str.startswith("restaurants")]
    for (_, _, _, seg), group in by_type.groupby([*keys, "segment"]):
        vals = dict(zip(group["kpi"], group.itertuples(), strict=False))
        if {"restaurants", "restaurants_franchised", "restaurants_company_operated"} <= set(vals):
            parts = group[group["kpi"].isin(["restaurants_franchised", "restaurants_company_operated"])]
            total = group[group["kpi"] == "restaurants"].iloc[0]
            if c := _sum_check(f"franchised + company-operated = restaurants ({seg})", parts, total, 0.5):
                out.append(c)
        if "restaurants_franchised" in vals:
            parts = group[group["kpi"].isin(FRANCHISE_TYPES)]
            total = group[group["kpi"] == "restaurants_franchised"].iloc[0]
            if c := _sum_check(f"franchise types = franchised restaurants ({seg})", parts, total, 0.5):
                out.append(c)
    # Starbucks: company-operated + licensed = stores, for the count and for the stores opened in the period.
    stores = k[k["kpi"].str.startswith("stores")]
    for (_, _, _, seg), group in stores.groupby([*keys, "segment"]):
        for total_kpi in ("stores", "stores_net_opened"):
            parts_kpis = [f"{total_kpi}_company_operated", f"{total_kpi}_licensed"]
            total, parts = group[group["kpi"] == total_kpi], group[group["kpi"].isin(parts_kpis)]
            if len(total) == 1 and len(parts) == 2:
                name = f"company-operated + licensed = {total_kpi.replace('_', ' ')} ({seg})"
                if c := _sum_check(name, parts, total.iloc[0], 0.5):
                    out.append(c)
    owners = k[k["kpi"].str.startswith("franchised_sales_") & (k["kpi"] != "franchised_sales_franchised")]
    for (url, end, months), parts in owners.groupby(keys):
        total = k[(k["kpi"] == "franchised_sales") & (k["segment"] == "total") & (k["url"] == url)]
        total = total[(total["end"] == end) & (total["months"] == months)]
        if len(total) == 1:
            c = _sum_check("ownership types add up (franchised sales)", parts, total.iloc[0], 2e6, 2e-3)
            out += [c] if c else []

    # A later report changed a figure (restatement, new definition, divested markets).
    for _, row in kpis[kpis["note"].str.startswith("restated")].iterrows():
        out.append(Check(f"restated ({row['kpi']}, {row['segment']})", _kpi_period(row), "warn", row["note"]))

    out += _openings_checks(kpis)
    out += _store_flow_checks(kpis)
    if facts is not None and not facts.empty:
        out += _systemwide_crosscheck(kpis, facts)
    return out


def _openings_checks(kpis: pd.DataFrame) -> list[Check]:
    """Restaurants opened less closed in a year equal the change in the year-end restaurant count. The count can
    move for other reasons too (acquired or divested markets), so a difference is a warning."""
    total = kpis[(kpis["segment"] == "total")]
    yearly = total[total["kpi"].isin(["restaurant_openings", "restaurant_closings"])]
    if yearly.empty:
        return []
    flows = yearly.pivot_table(index="end", columns="kpi", values="value", aggfunc="last")
    counts = total[(total["kpi"] == "restaurants") & total["months"].isna()]
    counts = counts.sort_values("filed").groupby("end")["value"].last()
    out = []
    for end, row in flows.iterrows():
        prior = f"{int(end[:4]) - 1}{end[4:]}"
        if end not in counts.index or prior not in counts.index:
            continue
        net = row.get("restaurant_openings", 0) - row.get("restaurant_closings", 0)
        change = counts[end] - counts[prior]
        status = "ok" if abs(net - change) < 0.5 else "warn"
        detail = (
            f"opened - closed {net:,.0f}, restaurant count {counts[prior]:,.0f} -> {counts[end]:,.0f} ({change:+,.0f})"
        )
        out.append(Check("openings less closings = change in restaurants", f"FY{end[:4]}", status, detail))
    return out


def _store_flow_checks(kpis: pd.DataFrame) -> list[Check]:
    """Starbucks: net stores opened in the year equal the change in the year-end store count, and the four quarters
    add up to the year. Transfers between segments and ownership types are inside the net figure, so only the company
    total is compared; a difference is a warning (the count may be restated later)."""
    total = kpis[(kpis["segment"] == "total") & kpis["kpi"].isin(["stores", "stores_net_opened"])]
    if total.empty:
        return []
    latest = total.sort_values("filed").groupby(["kpi", "end", "months"], dropna=False)["value"].last()
    counts = {end: v for (kpi, end, months), v in latest.items() if kpi == "stores" and pd.isna(months)}
    flows = {(end, months): v for (kpi, end, months), v in latest.items() if kpi == "stores_net_opened"}
    out = []
    year_ends = sorted(end for end, months in flows if months == 12)
    for end in year_ends:
        net = flows[(end, 12)]
        prior = max(
            (
                e
                for e in counts
                if e < end
                and (date.fromisoformat(end) - date.fromisoformat(e)).days < 380
                and (date.fromisoformat(end) - date.fromisoformat(e)).days > 350
            ),
            default=None,
        )
        if end in counts and prior:
            change = counts[end] - counts[prior]
            ok = abs(net - change) < 0.5
            detail = f"net opened {net:,.0f}, stores {counts[prior]:,.0f} -> {counts[end]:,.0f} ({change:+,.0f})"
            out.append(Check("net stores opened = change in stores", f"FY{end[:4]}", "ok" if ok else "warn", detail))
        quarters = [
            v
            for (e, m), v in flows.items()
            if m == 3 and 0 <= (date.fromisoformat(end) - date.fromisoformat(e)).days < 360
        ]
        if len(quarters) == 4:
            ok = abs(sum(quarters) - net) < 0.5
            detail = f"quarters {sum(quarters):,.0f} vs year {net:,.0f}"
            out.append(Check("quarters add up (net stores opened)", f"FY{end[:4]}", "ok" if ok else "warn", detail))
    return out


def _systemwide_crosscheck(kpis: pd.DataFrame, facts: pd.DataFrame) -> list[Check]:
    """Systemwide sales = franchised sales (release) + company-operated sales (filed statements). The release
    states its growth in whole percent, so the computed growth must be within 1 point."""
    out: list[Check] = []
    co = facts[facts["concept"] == "company_operated_sales"]
    company = {(r.end, r.months): r.value for r in co.itertuples() if not pd.isna(r.months)}
    total = kpis[kpis["segment"] == "total"]
    franchised = {(r.end, r.months): r.value for r in total[total["kpi"] == "franchised_sales"].itertuples()}
    growth = total[total["kpi"] == "systemwide_sales_growth"]
    for _, row in growth.iterrows():
        now, before = (row["end"], row["months"]), (year_before(row["end"]), row["months"])
        if not all(key in d for key in (now, before) for d in (company, franchised)):
            continue
        calc = (franchised[now] + company[now]) / (franchised[before] + company[before]) - 1
        ok = abs(calc - row["value"]) <= 0.01
        out.append(
            Check(
                "systemwide sales growth = franchised + company-operated sales",
                _kpi_period(row),
                "ok" if ok else "warn",
                f"{calc:.1%} computed vs {row['value']:.0%} reported",
            )
        )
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
        ok = _close(s, t, 0.0, 1e6 * len(group))
        period = _kpi_period(pd.Series({"fy": fy, "fq": fq, "months": months or None}))
        detail = f"{s / 1e6:,.1f} vs {t / 1e6:,.1f} million ({', '.join(sorted(group['segment']))})"
        out.append(Check(f"segments add up ({concept.replace('_', ' ')})", period, "ok" if ok else "fail", detail))
    return out


RESULT_MONEY = (  # release KPIs in currency that add up across segments
    "revenue",
    "restaurant_revenues",
    "franchised_revenues",
    "company_operated_sales",
    "restaurant_margin",
    "franchised_margin",
    "company_operated_margin",
    "sga",
    "operating_income",
)
RESULT_PARTS = (  # total <- parts, within one report and segment
    ("restaurant_revenues", ("franchised_revenues", "company_operated_sales")),
    ("restaurant_margin", ("franchised_margin", "company_operated_margin")),
)
FILED_PAIRS = ("revenue", "operating_income", "franchised_revenues", "company_operated_sales", "sga")


def release_result_checks(kpis: pd.DataFrame, facts: pd.DataFrame, segments: pd.DataFrame) -> list[Check]:
    """Checks on the segment results read from the releases (revenues, margins, SG&A, operating income).

    Within each report, segments add up to the total (where the report gives every segment: since 2019 the
    company-operated margin of the developmental licensed markets is left blank) and franchised plus
    company-operated add up. Against the filings, release figures equal the 10-K/10-Q values; a difference up to 5%
    between documents filed at different times is a later restatement or reclassification (warn), more fails.
    """
    if kpis.empty:
        return []
    out: list[Check] = []
    k = kpis.assign(months=kpis["months"].fillna(0))
    keys = ["url", "end", "months"]
    expected = {
        key: set(group["segment"]) - {"total"} for key, group in k[k["kpi"] == "franchised_revenues"].groupby(keys)
    }
    for (kpi, *key), group in k[k["kpi"].isin(RESULT_MONEY)].groupby(["kpi", *keys]):
        total, parts = group[group["segment"] == "total"], group[group["segment"] != "total"]
        if len(total) != 1 or set(parts["segment"]) != expected.get(tuple(key), set(parts["segment"])):
            continue
        if c := _sum_check(f"segments add up ({kpi.replace('_', ' ')})", parts, total.iloc[0], 2e6, 2e-3):
            out.append(c)

    money = k[k["kpi"].isin(RESULT_MONEY)]
    for (*_, seg), group in money.groupby([*keys, "segment"]):
        for total_kpi, part_kpis in RESULT_PARTS:
            total, parts = group[group["kpi"] == total_kpi], group[group["kpi"].isin(part_kpis)]
            if len(total) == 1 and len(parts) == len(part_kpis):
                name = f"{' + '.join(p.replace('_', ' ') for p in part_kpis)} = {total_kpi.replace('_', ' ')} ({seg})"
                if c := _sum_check(name, parts, total.iloc[0], 2e6, 2e-3):
                    out.append(c)

    # Operating margin = operating income / revenues.
    whole = k[k["segment"] == "total"].set_index(["kpi", "end", "months"])["value"]
    for (_, end, months), margin in whole[whole.index.get_level_values(0) == "operating_margin"].items():
        if ("operating_income", end, months) in whole.index and ("revenue", end, months) in whole.index:
            calc = whole[("operating_income", end, months)] / whole[("revenue", end, months)]
            period = _kpi_period(k[(k["end"] == end) & (k["months"] == months)].iloc[0])
            ok = abs(calc - margin) <= 0.0006
            out.append(
                Check(
                    "operating margin = operating income / revenues",
                    period,
                    "ok" if ok else "fail",
                    f"{calc:.2%} computed vs {margin:.1%} reported",
                )
            )

    # Against the filings: company totals in facts.csv, segments in segments.csv.
    filed = pd.concat([facts.assign(segment="total"), segments])
    filed = filed.assign(months=filed["months"].fillna(0)).rename(columns={"concept": "kpi"})
    cols = ["kpi", "segment", "end", "months"]
    both = k[k["kpi"].isin(FILED_PAIRS)].merge(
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
                _kpi_period(row),
                status,
                f"{row['value'] / 1e6:,.1f} (release {row['filed']}) vs {row['value_filed'] / 1e6:,.1f} million "
                f"(filing {row['filed_filed']})",
            )
        )
    return out


RATE_RANGES = {"eur_usd": (0.6, 2.0)}  # anything else is a yield: between -2% and 20%


def market_checks(prices: pd.DataFrame, rates: pd.DataFrame, facts: pd.DataFrame, fye_month: int = 12) -> list[Check]:
    """Checks on market data: the Tiingo series against a Stooq file (when imported) and against the dividends
    declared in the filings, gaps and jumps in the price series, and plausible ranges for the rates."""
    out: list[Check] = []
    tiingo = prices[prices["source"] == "tiingo"].set_index("date").sort_index()
    stooq = prices[prices["source"] == "stooq"].set_index("date").sort_index()["close"]
    if not tiingo.empty and not stooq.empty:
        out += _stooq_checks(tiingo, stooq)
    if not tiingo.empty:
        out += _dividend_checks(tiingo, facts, fye_month)
        dates = pd.to_datetime(pd.Series(tiingo.index))
        gaps = dates.diff().dt.days
        for i in gaps[gaps > 6].index:
            out.append(
                Check(
                    "price series has no gaps",
                    str(dates[i].year),
                    "warn",
                    f"no prices from {dates[i - 1].date()} to {dates[i].date()}",
                )
            )
        adj = tiingo["adj_close"]
        moves = (adj / adj.shift(1) - 1).abs()
        for day, move in moves[moves > 0.25].items():
            out.append(Check("daily move under 25% (adjusted close)", day[:4], "warn", f"{move:.0%} on {day}"))
        out.append(
            Check(
                "price series has no gaps",
                f"{tiingo.index[0][:4]}-{tiingo.index[-1][:4]}",
                "ok" if not (gaps > 6).any() else "warn",
                f"{len(tiingo):,} trading days",
            )
        )
    for series, group in rates.groupby("series"):
        lo, hi = RATE_RANGES.get(series, (-0.02, 0.20))
        bad = group[(group["value"] < lo) | (group["value"] > hi)]
        detail = f"{len(group):,} days, {group['value'].min():.4g} to {group['value'].max():.4g}"
        out.append(
            Check(
                f"rate in plausible range ({series})",
                f"{group['date'].min()[:4]}-{group['date'].max()[:4]}",
                "fail" if len(bad) else "ok",
                detail if bad.empty else f"{len(bad)} outside [{lo}, {hi}]",
            )
        )
    return out


def _stooq_checks(tiingo: pd.DataFrame, stooq: pd.Series) -> list[Check]:
    """Stooq adjusts its closes; compare them with whichever Tiingo series they follow (adjusted for splits and
    dividends, or for splits only), year by year: 99% of days within 0.5%."""
    splits = tiingo["split"].fillna(1.0)
    # Split-adjusted close: divide by every split after the day.
    later = splits[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    candidates = {
        "adjusted for splits and dividends": tiingo["adj_close"],
        "adjusted for splits": tiingo["close"] / later,
    }
    both = {name: (stooq / series).dropna() for name, series in candidates.items()}
    basis = min(both, key=lambda n: (both[n] - 1).abs().median() if len(both[n]) else math.inf)
    ratio = both[basis]
    out = []
    for year, r in ratio.groupby(ratio.index.str[:4]):
        within = ((r - 1).abs() <= 0.005).mean()
        missing = len(tiingo.loc[tiingo.index.str[:4] == year].index.difference(stooq.index))
        status = "ok" if within >= 0.99 else "warn" if (r - 1).abs().median() <= 0.02 else "fail"
        out.append(
            Check(
                "Tiingo = Stooq (daily close)",
                year,
                status,
                f"{within:.1%} of {len(r)} days within 0.5% (Stooq {basis}); {missing} Tiingo days not in Stooq",
            )
        )
    return out


def _dividend_checks(tiingo: pd.DataFrame, facts: pd.DataFrame, fye_month: int) -> list[Check]:
    """Cash dividends by ex-date in each fiscal year (Tiingo) = dividends declared per share (10-K), to a cent.

    Dividends paid before a stock split are restated to today's shares, like the 10-K figures filed before it. A
    company that declares each dividend a quarter before its ex-date (Starbucks) matches the ex-dates of the window
    one quarter later; that is accepted too and said in the detail."""
    dps = facts[(facts["concept"] == "dividends_per_share") & (facts["months"] == 12)]
    splits = tiingo["split"].fillna(1.0) if "split" in tiingo else pd.Series(1.0, index=tiingo.index)
    later_splits = splits[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    paid = tiingo["dividend"].fillna(0) / later_splits
    paid = paid[paid > 0]
    out = []
    for _, row in dps.iterrows():
        fy = int(row["fy"])
        if tiingo.index[0] > row["start"] or tiingo.index[-1] < row["end"]:
            continue  # prices do not cover the whole fiscal year
        got = float(paid[(paid.index >= row["start"]) & (paid.index <= row["end"])].sum())
        later = (pd.Timestamp(row["start"]) + pd.DateOffset(months=3)).date().isoformat()
        later_end = (pd.Timestamp(row["end"]) + pd.DateOffset(months=3)).date().isoformat()
        shifted = float(paid[(paid.index > later) & (paid.index <= later_end)].sum())
        if abs(got - row["value"]) <= 0.011:
            status, detail = "ok", f"{got:.2f} vs {row['value']:.2f} per share"
        elif tiingo.index[-1] >= later_end and abs(shifted - row["value"]) <= 0.011:
            status = "ok"
            detail = f"{shifted:.2f} vs {row['value']:.2f} per share (ex-dates one quarter after declaration)"
        else:
            status, detail = "warn", f"{got:.2f} vs {row['value']:.2f} per share"
        out.append(Check("dividends (Tiingo ex-dates) = dividends declared (10-K)", f"FY{fy}", status, detail))
    return out


GUIDANCE_RANGES = {  # plausible values per guidance item (fractions, currency units, counts)
    "tax_rate": (0.0, 0.5),
    "operating_margin": (0.0, 1.0),
    "fcf_conversion": (0.0, 2.0),
    "sga_pct_systemwide": (0.0, 0.2),
    "unit_growth_contribution": (0.0, 0.2),
    "sga_growth_cc": (-0.5, 0.5),
    "interest_expense_growth": (-0.5, 1.0),
    "capex": (0.0, 1e12),
    "net_restaurant_additions": (-1e5, 1e5),
    "net_unit_growth": (-0.2, 0.2),
    "restaurants": (0.0, 1e6),
    "restaurant_openings": (0.0, 1e5),
}


LONG_TERM_ITEMS = {"restaurants", "net_unit_growth"}


def guidance_checks(guidance: pd.DataFrame) -> list[Check]:
    """Each guidance statement reads as a sensible range (low <= high, plausible values), and refers to the report's
    own year or the next."""
    out: list[Check] = []
    for _, row in guidance.iterrows():
        name = f"guidance reads as a range ({row['item'].replace('_', ' ')})"
        lo, hi = GUIDANCE_RANGES.get(row["item"], (-math.inf, math.inf))
        values = [v for v in (row["low"], row["high"]) if not pd.isna(v)]
        year = int(str(row["report_end"])[:4])
        problems = []
        if len(values) == 2 and values[0] > values[1]:
            problems.append("low above high")
        if any(not lo <= v <= hi for v in values):
            problems.append(f"outside [{lo:g}, {hi:g}]")
        # Long-term targets reach further: investor updates, and unit targets inside an outlook ("50,000 by 2028").
        horizon = 5 if row["form"] == "investor_update" or row["item"] in LONG_TERM_ITEMS else 1
        if not year <= int(row["fy"]) <= year + horizon:
            problems.append(f"target year {int(row['fy'])} from a {year} report")
        detail = "; ".join(problems) if problems else f"{row['qualifier']} {values} ({row['report_end']})"
        out.append(Check(name, f"FY{int(row['fy'])}", "fail" if problems else "ok", detail))
    return out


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
        ok = _close(calc, filed, rel, 2e6)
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
            if t is not None and x is not None and not _close(t, x, 1e-3, 2e6):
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
