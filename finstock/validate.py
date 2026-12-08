"""Plausibility checks on the extracted statements, and a cross-check against SEC's own XBRL extraction (pure)."""

from __future__ import annotations

import math
from dataclasses import dataclass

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
            disc = val("discontinued_operations", col) or 0.0  # sold businesses (McDonald's 2007: Boston Market)
            calc = pre - tax + disc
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
    for kpi, tol, rel in (("restaurants", 0.5, 0.0), ("franchised_sales", 2e6, 2e-3)):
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

    if facts is not None and not facts.empty:
        out += _systemwide_crosscheck(kpis, facts)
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
