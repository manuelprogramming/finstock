"""From raw XBRL facts to clean statements (pure).

1. ``facts_table``: keep company-level facts (no dimensions) whose tag maps to a concept; resolve duplicates
   across filings (preferred tag first, then the most recent filing, so restatements win); repair obvious scale
   errors in the filings and note them.
2. ``annual`` / ``quarterly``: wide tables (concept x period). Quarterly flows that are only reported year-to-date
   (cash flow, fourth quarter) are derived as differences of consecutive year-to-date values and flagged.
3. ``segment_facts_table`` / ``segment_wide``: the same for each business segment, from the facts tagged with
   one member of the business segments axis.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, timedelta

import pandas as pd

from ..models import Publication, RawFact
from ..plugin import Concept
from .ixbrl import duration_months

FACT_COLUMNS = [
    "concept",
    "fy",
    "fq",
    "months",
    "start",
    "end",
    "value",
    "unit",
    "tag",
    "form",
    "filed",
    "url",
    "fact_id",
    "note",
]
SHARE_CONCEPTS_MIN = 100_000  # fewer weighted shares than this means the filing forgot the "in millions" scale


def fiscal_period(end: str, fye_month: int = 12) -> tuple[int, int]:
    """(fiscal year, fiscal quarter 1-4) of a period end. Tolerates 52/53-week years ending a few days late."""
    d = date.fromisoformat(end) - timedelta(days=10)
    fy = d.year + (1 if d.month > fye_month else 0)
    fq = ((d.month - fye_month - 1) % 12) // 3 + 1
    return fy, fq


def _component_rows(
    documents: list[tuple[Publication, list[RawFact]]], concepts: dict[str, Concept], fye_month: int
) -> list[dict]:
    """Rows for concepts computed as the sum of component tags (latest filing per tag and period)."""
    wanted = {tag for c in concepts.values() for tag in c.components}
    if not wanted:
        return []
    latest: dict[tuple[str, str | None, str], tuple[str, RawFact, Publication]] = {}
    for pub, facts in documents:
        for f in facts:
            if not is_total(f) or f.name not in wanted:
                continue
            key = (f.name, f.start, f.end)
            if key not in latest or (pub.published or "") > latest[key][0]:
                latest[key] = (pub.published or "", f, pub)
    rows = []
    for c in concepts.values():
        if not c.components:
            continue
        periods = {(s, e) for (tag, s, e) in latest if tag == c.components[0]}
        for start, end in periods:
            parts = [latest.get((tag, start, end)) for tag in c.components]
            if any(p is None for p in parts):
                continue
            months = duration_months(start, end) if start else None
            if months is not None and months not in (3, 6, 9, 12):
                continue
            filed, f, pub = max(parts, key=lambda p: p[0])
            fy, fq = fiscal_period(end, fye_month)
            rows.append(
                {
                    "concept": c.key,
                    "fy": fy,
                    "fq": fq,
                    "months": months,
                    "start": start,
                    "end": end,
                    "value": sum(p[1].value for p in parts),
                    "unit": f.unit,
                    "tag": "+".join(c.components),
                    "form": pub.kind,
                    "filed": filed,
                    "url": pub.url,
                    "fact_id": None,
                    "note": "sum of components",
                    "_priority": len(c.tags),
                }
            )
    return rows


SHARE_COUNT_CONCEPTS = {"options_outstanding"}  # besides "shares_*": counts restated for stock splits


def split_factor(concept: Concept, published: str, splits: Iterable[tuple[str, float]]) -> float:
    """Factor that restates a value filed on ``published`` to today's share basis: share counts multiply by the
    ratio of every later split, per-share amounts divide by it; other values are unchanged (1.0)."""
    ratio = 1.0
    for day, r in splits:
        if published and published < day:
            ratio *= r
    if ratio == 1.0:
        return 1.0
    if concept.key.startswith("shares_") or concept.key in SHARE_COUNT_CONCEPTS:
        return ratio
    if concept.statement == "per_share":
        return 1 / ratio
    return 1.0


def facts_table(
    documents: Iterable[tuple[Publication, list[RawFact]]],
    concepts: dict[str, Concept],
    fye_month: int = 12,
    splits: Iterable[tuple[str, float]] = (),
) -> pd.DataFrame:
    """``splits``: (first day of trading on the new basis, ratio), e.g. ("2015-04-09", 2.0) for 2-for-1."""
    splits = tuple(splits)
    documents = list(documents)
    tag_index = {tag: (c.key, i) for c in concepts.values() for i, tag in enumerate(c.tags)}
    rows = _component_rows(documents, concepts, fye_month)
    for pub, facts in documents:
        for f in facts:
            if not is_total(f) or f.name not in tag_index:
                continue
            concept, priority = tag_index[f.name]
            months = duration_months(f.start, f.end) if f.start else None
            if months is not None and months not in (3, 6, 9, 12):
                continue
            value, note = f.value, ""
            if concept.startswith("shares_") and 0 < abs(value) < SHARE_CONCEPTS_MIN:
                value, note = value * 1e6, "scaled x1e6 (filing tagged millions without scale)"
            factor = split_factor(concepts[concept], pub.published or "", splits)
            if factor != 1.0:
                note = "; ".join(filter(None, [note, f"split-adjusted x{factor:g} (filed before a stock split)"]))
                value *= factor
            fy, fq = fiscal_period(f.end, fye_month)
            if concepts[concept].statement == "cover" and pub.period_end and f.end > pub.period_end:
                # Cover counts dated after the period end (Starbucks: the cover date, weeks later) belong to the
                # period of the filing; the date stays as reported, valuation looks it up from the period end.
                fy, fq = fiscal_period(pub.period_end, fye_month)
            rows.append(
                {
                    "concept": concept,
                    "fy": fy,
                    "fq": fq,
                    "months": months,
                    "start": f.start,
                    "end": f.end,
                    "value": value,
                    "unit": f.unit,
                    "tag": f.name,
                    "form": pub.kind,
                    "filed": pub.published or "",
                    "url": pub.url,
                    "fact_id": f.fact_id,
                    "note": note,
                    "_priority": priority,
                }
            )
    if not rows:
        return pd.DataFrame(columns=FACT_COLUMNS)
    df = pd.DataFrame(rows)
    df["_start"] = df["start"].fillna("")
    df = df.sort_values(["concept", "_start", "end", "_priority", "filed"], ascending=[True, True, True, True, False])
    df = _majority_sign(df)
    df = df.drop_duplicates(["concept", "_start", "end"], keep="first")
    return df[FACT_COLUMNS].reset_index(drop=True)


def _majority_sign(df: pd.DataFrame) -> pd.DataFrame:
    """Where filings give a tag and period the same amount with both signs, keep the sign most of them give: a
    sign error in one filing (Chipotle's FY2020 10-K tags its 2018 and 2019 tax lines with ``sign="-"`` and its own
    2020 tax benefit as an expense; the other 10-Ks agree). A tie keeps the latest filing. A restatement does not
    change only the sign."""
    key = ["concept", "_start", "end", "tag"]
    grouped = df.groupby(key, sort=False)["value"]
    one_amount = grouped.transform(lambda v: v.abs().nunique() == 1)
    positive = df["value"] > 0
    pos = positive.groupby([df[k] for k in key], sort=False).transform("sum")
    count = grouped.transform("size")
    neg = count - pos
    wrong = one_amount & (pos > 0) & (neg > 0) & (pos != neg) & (positive != (pos > neg))
    if not wrong.any():
        return df
    hit = pd.MultiIndex.from_frame(df.loc[wrong, key])
    df = df[~wrong].copy()
    mark = pd.MultiIndex.from_frame(df[key]).isin(hit)
    note = "another filing gives the opposite sign (kept the sign most filings give)"
    df.loc[mark, "note"] = [f"{n}; {note}" if n else note for n in df.loc[mark, "note"]]
    return df


def is_total(f: RawFact) -> bool:
    """A company-level fact: no dimensions, or only an axis's own domain member, which by XBRL convention is the
    same as the total (McDonald's tags its FY2020-21 rent schedule with ``PropertySubjectToOrAvailableForOperating
    LeaseDomain``). Only standard-taxonomy domains count: a company's own "...Domain" member can be a part
    (McDonald's ``mcd:LongtermincometaxesDomain`` is one balance sheet line of its unrecognised tax benefits)."""
    return all(member.endswith("Domain") and member.startswith(("us-gaap:", "srt:")) for _axis, member in f.dimensions)


def _order(concepts: dict[str, Concept], present: Iterable[str]) -> list[str]:
    present = set(present)
    return [k for k in concepts if k in present]


def annual(facts: pd.DataFrame, concepts: dict[str, Concept]) -> pd.DataFrame:
    """Concept x fiscal year ("FY2025"): 12-month flows and fiscal-year-end balances."""
    flows = facts[facts["months"] == 12]
    instants = facts[facts["months"].isna() & (facts["fq"] == 4)]
    both = pd.concat([flows, instants])
    if both.empty:
        return pd.DataFrame()
    wide = both.pivot_table(index="concept", columns="fy", values="value", aggfunc="first")
    wide.columns = [f"FY{c}" for c in wide.columns]
    return wide.loc[_order(concepts, wide.index)]


def quarterly(facts: pd.DataFrame, concepts: dict[str, Concept]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Concept x quarter ("2025Q3") plus a same-shaped boolean frame marking derived values.

    A quarter can be reported directly (3-month value) or derived from two year-to-date values with the same start
    (Q_n = YTD(3n) - YTD(3n-3)); this is how the fourth quarter and most cash-flow quarters are obtained. When both
    exist, the one based on the more recent filing wins, so restated years stay internally consistent (a company
    restates Q1-Q3 and the full year in later filings, but rarely republishes the old fourth quarter).
    """
    best: dict[tuple[str, str], tuple[str, bool, float]] = {}  # (concept, quarter) -> (filed, derived, value)

    def offer(concept: str, quarter: str, filed: str, is_derived: bool, value: float) -> None:
        current = best.get((concept, quarter))
        # Later filing wins; on the same filing date a directly reported value wins.
        if current is None or (filed, not is_derived) > (current[0], not current[1]):
            best[(concept, quarter)] = (filed, is_derived, value)

    def label(fy: int, fq: int) -> str:
        return f"{fy}Q{fq}"

    for row in facts[facts["months"].isna()].itertuples():
        offer(row.concept, label(row.fy, row.fq), row.filed, False, row.value)

    flows = facts[facts["months"].notna()]
    for row in flows[flows["months"] == 3].itertuples():
        offer(row.concept, label(row.fy, row.fq), row.filed, False, row.value)

    for (concept, _start), chain in flows.groupby(["concept", "start"]):
        if not concepts[concept].additive:
            continue
        ytd = {int(r.months): r for r in chain.itertuples()}
        for months, row in ytd.items():
            prev = ytd.get(months - 3)
            if months > 3 and prev is not None:
                filed = max(row.filed, prev.filed)
                offer(concept, label(row.fy, row.fq), filed, True, row.value - prev.value)

    if not best:
        return pd.DataFrame(), pd.DataFrame()
    idx = pd.MultiIndex.from_tuples(list(best))
    wide = pd.Series([v[2] for v in best.values()], index=idx).unstack()
    flags = pd.Series([v[1] for v in best.values()], index=idx).unstack().fillna(False).astype(bool)
    cols = sorted(wide.columns)
    order = _order(concepts, wide.index)
    return wide.loc[order, cols], flags.loc[order, cols]


SEGMENT_AXIS = "StatementBusinessSegmentsAxis"  # us-gaap: and srt: both define it
SEGMENT_COLUMNS = ["segment", *FACT_COLUMNS]


def segment_facts_table(
    documents: Iterable[tuple[Publication, list[RawFact]]],
    concepts: dict[str, Concept],
    segment_key: Callable[[str], str | None],
    fye_month: int = 12,
) -> pd.DataFrame:
    """Facts per business segment: those with exactly one dimension, a member of the business segments axis.

    ``segment_key`` turns a member ("mcd:USMarketMember") into the company's segment key ("us"), or ``None`` to
    leave it out. Per segment, values are chosen exactly as in ``facts_table`` (preferred tag, latest filing); then
    each concept and period keeps only the segments of the latest filing reporting it, so that a period never mixes
    two segment structures (a reorganisation recasts the prior years into the new segments).
    """
    per_segment: dict[str, list[tuple[Publication, list[RawFact]]]] = defaultdict(list)
    for pub, facts in documents:
        found: dict[str, list[RawFact]] = defaultdict(list)
        for f in facts:
            if len(f.dimensions) != 1 or f.dimensions[0][0].split(":")[-1] != SEGMENT_AXIS:
                continue
            key = segment_key(f.dimensions[0][1])
            if key:
                found[key].append(replace(f, dimensions=()))
        for key, seg_facts in found.items():
            per_segment[key].append((pub, seg_facts))
    frames = []
    for key, docs in sorted(per_segment.items()):
        table = facts_table(docs, concepts, fye_month)
        if len(table):
            frames.append(table.assign(segment=key))
    if not frames:
        return pd.DataFrame(columns=SEGMENT_COLUMNS)
    out = pd.concat(frames)[SEGMENT_COLUMNS].reset_index(drop=True)
    period = [out["concept"], out["end"], out["months"].fillna(0)]
    latest = out.groupby(period)["filed"].transform("max")
    return out[out["filed"] == latest].reset_index(drop=True)


def segment_wide(segments: pd.DataFrame, concepts: dict[str, Concept], freq: str = "annual") -> pd.DataFrame:
    """(concept, segment) x period, built per segment like ``annual`` / ``quarterly``."""
    if freq not in ("annual", "quarterly"):
        raise ValueError("freq must be 'annual' or 'quarterly'")
    parts = {}
    for key, group in segments.groupby("segment"):
        facts = group[FACT_COLUMNS]
        wide = annual(facts, concepts) if freq == "annual" else quarterly(facts, concepts)[0]
        if not wide.empty:
            parts[key] = wide
    if not parts:
        return pd.DataFrame()
    out = pd.concat(parts, names=["segment", "concept"]).swaplevel().sort_index(level=0, sort_remaining=False)
    order = {k: i for i, k in enumerate(concepts)}
    out = out.loc[sorted(out.index, key=lambda ix: (order.get(ix[0], len(order)), ix[1]))]
    return out[sorted(out.columns)]
