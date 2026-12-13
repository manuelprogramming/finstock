"""Management guidance from earnings release text, and how it compares with the results later reported (pure).

Companies state their outlook in sentences ("The Company expects 2025 capital expenditures to be between $3.0 and
$3.2 billion"). Company plugins pick the sentences; this module reads the figure in them as a range:

- "between 3.0 and 3.2", "3.0 to 3.2", "31%-33%"           -> 3.0 .. 3.2
- "about / approximately / nearly 45%"                      -> 45 .. 45 (a point; compared with a tolerance)
- "greater than / more than / over / at least 90%"          -> 90 .. (open)
- "in the low-to-mid 40% range", "the 40% range"            -> 40 .. 46, 40 .. 49 (low 0-3, mid 4-6, high 7-9)
- "relatively flat"; "increase slightly"                    -> 0 .. 0; 0 .. 2 points
- "decrease about 1% to 3%"                                 -> -3 .. -1 (the direction sets the sign)

Percentages are stored as fractions, money in currency units, counts as numbers. Every row keeps the sentence and
the report it came from, so revisions during the year stay visible.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable

import numpy as np
import pandas as pd

from ..models import Publication
from .words import NUMBER_WORDS

GUIDANCE_COLUMNS = ["item", "fy", "low", "high", "unit", "qualifier", "text", "report_end", "form", "filed", "url"]
GUIDANCE_LABELS = {  # items every company may guide on; plugins add their own (CompanyPlugin.guidance_labels)
    "capex": "Capital expenditures",
    "tax_rate": "Effective tax rate",
    "operating_margin": "Operating margin",
    "fcf_conversion": "Free cash flow conversion (FCF / net income)",
    "interest_expense_growth": "Interest expense growth",
    "revenue_growth": "Revenue growth",
    "eps_growth": "Diluted EPS growth",
    # eps_diluted and comparable_sales keep the statement / KPI label of the same key
    "units_net_opened": "Net units ({unit}) opened",
    "net_unit_growth": "Net unit growth ({unit})",
    "units": "Units ({unit}) at year end",
    "units_opened": "Units ({unit}) opened",
}


def guidance_labels(unit_name: str = "units", extra: dict[str, str] | None = None) -> dict[str, str]:
    """Labels of the guidance items, the common ones first, with the company's word for its units."""
    return {k: v.format(unit=unit_name) for k, v in GUIDANCE_LABELS.items()} | (extra or {})


# Differences within these count as meeting a point estimate ("about 45%", "approximately $2.4 billion").
TOLERANCE = {"pure": 0.005, "usd": 0.025, "count": 0.05, "usd/shares": 0.005}  # pure: absolute; usd, count: relative
# Actuals derived from rounded figures get more room: systemwide growth is reported in whole percents.
ITEM_TOLERANCE = {"unit_growth_contribution": 0.01}

_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_DASH = r"\s*(?:-|–|—|to|and)\s*"
_WORDS = {"low": (0, 3), "mid": (4, 6), "high": (7, 9)}


def section(paras: list[str], heading: str, stop: str) -> list[str]:
    """The paragraphs after the last paragraph that is exactly ``heading`` (a regex; earlier matches are usually a
    table of contents), up to the first paragraph starting with ``stop``."""
    starts = [i for i, p in enumerate(paras) if re.fullmatch(heading, p, re.IGNORECASE)]
    if not starts:
        return []
    out = []
    for p in paras[starts[-1] : starts[-1] + 60]:
        if out and re.match(stop, p, re.IGNORECASE):
            break
        out.append(p)
    return out


def sentences(paras: Iterable[str]) -> list[str]:
    out = []
    for p in paras:
        p = p.lstrip("•·- ").strip()
        out += [s.strip() for s in re.split(r"(?<=[.;])\s+(?=[A-Z•])", p) if s.strip()]
    return out


def normalize(text: str) -> str:
    """Spelled-out and verbal figures in the form ``parse_range`` reads ("three percent" -> "3%", "mid single digits"
    -> "mid 0% range", "double digits" -> "at least 10%"), and the statement without the earlier target it revises
    ("approximately $800 million, an increase from the previous target of ...")."""
    t = text.replace("‑", "-")
    for word, n in sorted(NUMBER_WORDS.items(), key=lambda x: -len(x[0])):
        t = re.sub(rf"\b{word}\b(?=[\s-]+(?:percent|%|to\b))", str(n), t, flags=re.IGNORECASE)
    t = re.sub(r"\s*percent\b", "%", t, flags=re.IGNORECASE)
    t = re.sub(r"\babout flat\b", "be flat", t, flags=re.IGNORECASE)
    # "in the range of 10% to 12% albeit at the low-end of the range"
    t = re.sub(
        r"(\d+(?:\.\d+)?\s*%?\s*(?:to|-|–)\s*\d+(?:\.\d+)?\s*%),?\s*(?:albeit |but )?at the (low|high)[\s-]*end of "
        r"(?:the|that) range",
        r"\2 end of \1",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"\b(\d+(?:\.\d+)?)\s*% or (?:better|more|higher)\b", r"at least \1%", t, flags=re.IGNORECASE)
    t = re.sub(r"\blower end\b", "low end", t, flags=re.IGNORECASE)
    t = re.sub(r"\bupper end\b", "high end", t, flags=re.IGNORECASE)
    t = re.sub(r"\bend of (?:our|the|its) current\b", "end of our", t, flags=re.IGNORECASE)
    # "approximately $800 million, an increase from the previous target of $750 million - $775 million"
    t = re.split(r",?\s*(?:an? (?:increase|decrease|reduction) )?(?:up |down )?from (?:the |our |its )?"
                 r"(?:previous|prior|original|earlier)", t, maxsplit=1, flags=re.IGNORECASE)[0]  # fmt: skip
    t = re.sub(r"(\d)\s*%?\s*to\s*(\d+(?:\.\d+)?)\s*%", r"\1% to \2%", t)
    scale = r"(low|mid|high)(?:[\s-]*to[\s-]*(low|mid|high))?[\s-]*"
    t = re.sub(
        rf"\b{scale}single[\s-]*digits?\b",
        lambda m: f"{m.group(1)}{'-to-' + m.group(2) if m.group(2) else ''} 0% range",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        rf"\b{scale}teens\b",
        lambda m: f"{m.group(1)}{'-to-' + m.group(2) if m.group(2) else ''} 10% range",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"\b(?:in the )?double[\s-]*digits?\b|\b10% or greater\b", "at least 10%", t, flags=re.IGNORECASE)
    return t


def _f(text: str) -> float:
    return float(text.replace(",", ""))


def parse_range(text: str, unit: str) -> tuple[float, float, str] | None:
    """(low, high, qualifier) of the first figure in ``text``; ``nan`` for an open end. See the module docstring."""
    t = text.lower()
    sign = -1.0 if re.search(r"\b(decrease|decline|lower|reduce)", t) else 1.0
    if unit == "usd":
        m = re.search(rf"\${_NUM}\s*(billion|million)?{_DASH}\$?{_NUM}\s*(billion|million)", t)
        if m:
            scale = 1e9 if m.group(4) == "billion" else 1e6
            low_scale = {"billion": 1e9, "million": 1e6}.get(m.group(2) or "", scale)  # "$950 million to $1 billion"
            return _f(m.group(1)) * low_scale, _f(m.group(3)) * scale, "range"
        m = re.search(rf"(about|approximately|nearly|over|more than)?\s*\${_NUM}\s*(billion|million)", t)
        if m:
            value = _f(m.group(2)) * (1e9 if m.group(3) == "billion" else 1e6)
            return _point(value, m.group(1))
        return None
    if unit == "count":
        noun = r"\s+(?:traditional\s+|net\s+)?(?:restaurants\b|restaurant additions|global units|units)"
        m = re.search(rf"{_NUM}{_DASH}{_NUM}{noun}", t)
        if m:
            return _f(m.group(1)), _f(m.group(2)), "range"
        m = re.search(rf"(about|approximately|nearly|over|more than)?\s*{_NUM}{noun}", t)
        return _point(_f(m.group(2)), m.group(1)) if m else None
    # Percentages (and percentage points), stored as fractions.
    # "a low-single-digit decline to flat" (normalised: "low 0% range decline to flat"), "single-digit decline"
    m = re.search(r"\b(low|mid|high)(?:\s*-?\s*to\s*-?\s*(low|mid|high))?\s*-?\s*0\s*%\s*range\s+(?:decline|decrease)"
                  r"(\s+to\s+flat)?", t)  # fmt: skip
    if m:
        words = (m.group(1), m.group(2) or m.group(1))
        lo, hi = min(_WORDS[w][0] for w in words), max(_WORDS[w][1] for w in words)
        return -hi / 100, (0.0 if m.group(3) else -max(lo, 1) / 100), "decline" + (" to flat" if m.group(3) else "")
    if re.search(r"(?<![\w-])single[\s-]*digits?\s+(?:decline|decrease)", t):
        return -0.09, -0.01, "single-digit decline"
    m = re.search(r"\b(low|mid|high)(?:\s*-?\s*to\s*-?\s*(low|mid|high))?\s*-?\s*(\d+)\s*%\s*range", t)
    if m:
        base = int(m.group(3))
        words = (m.group(1), m.group(2) or m.group(1))  # "mid to low single digits" reads as low to mid
        lo, hi = min(_WORDS[w][0] for w in words), max(_WORDS[w][1] for w in words)
        return (base + lo) / 100, (base + hi) / 100, f"{m.group(1)}{'-to-' + m.group(2) if m.group(2) else ''}"
    m = re.search(r"\bthe (\d+)\s*% range", t)
    if m and int(m.group(1)) % 10 == 0:
        return int(m.group(1)) / 100, (int(m.group(1)) + 9) / 100, "range"
    if re.search(r"(relatively |remain |be )flat", t):
        return 0.0, 0.0, "flat"
    m = re.search(
        rf"(high|low) end of (?:the |its |our )?(?:existing |previous |prior )?(?:guidance )?(?:range )?(?:of )?"
        rf"{_NUM}\s*%?{_DASH}{_NUM}\s*%",
        t,
    )
    if m:
        value = _f(m.group(3) if m.group(1) == "high" else m.group(2)) / 100
        return value, value, f"{m.group(1)} end"
    m = re.search(rf"{_NUM}\s*%?{_DASH}{_NUM}\s*(?:%|percentage points?)", t)
    if m:
        lo, hi = sorted((sign * _f(m.group(1)) / 100, sign * _f(m.group(2)) / 100))
        return lo, hi, "range"
    m = re.search(
        rf"(about|approximately|nearly|slightly over|greater than|more than|over|at least)?\s*{_NUM}\s*"
        r"(?:%|percentage points?)",
        t,
    )
    if m:
        low, high, qualifier = _point(_f(m.group(2)) / 100, m.group(1))
        return (low, high, qualifier) if sign > 0 else (-high, -low, qualifier)
    if re.search(r"\b(increase|rise|grow)\w*\s+slightly", t):
        return 0.0, 0.02, "slightly"
    if re.search(r"\b(decrease|decline)\w*\s+slightly", t):
        return -0.02, 0.0, "slightly"
    return None


def _point(value: float, qualifier: str | None) -> tuple[float, float, str]:
    q = (qualifier or "").strip()
    if q in ("greater than", "more than", "over", "at least", "slightly over"):
        return value, math.nan, q
    return value, value, q or "point"


def guidance_row(pub: Publication, item: str, fy: int, rng: tuple[float, float, str], unit: str, text: str) -> dict:
    low, high, qualifier = rng
    if unit == "pure":  # 2.2 / 100 is 0.022000000000000002
        low, high = round(low, 6), round(high, 6)
    return {
        "item": item,
        "fy": fy,
        "low": low,
        "high": high,
        "unit": unit,
        "qualifier": qualifier,
        "text": text,
        "report_end": pub.period_end or "",
        "form": pub.kind,
        "filed": pub.published or "",
        "url": pub.url,
    }


def guidance_table(rows: Iterable[dict]) -> pd.DataFrame:
    """Every guidance statement, ordered by item, target year and report. One row per report and item: a report
    that states an item twice keeps its first statement."""
    df = pd.DataFrame(list(rows), columns=GUIDANCE_COLUMNS)
    if df.empty:
        return df
    df = df.drop_duplicates(["item", "fy", "url"])
    # The same call or event archived twice (the website's copy and an older one): one statement per day and source
    # kind with the same figures.
    df = df.drop_duplicates(["item", "fy", "filed", "form", "low", "high"])
    return df.sort_values(["item", "fy", "filed", "report_end"]).reset_index(drop=True)


# --- against the reported results ----------------------------------------------------------------------------------


def actuals(
    annual: pd.DataFrame, metrics: pd.DataFrame, kpis_annual: pd.DataFrame, extra: dict | None = None
) -> pd.DataFrame:
    """The reported value of each guidance item, item x FY, from the annual statements, metrics and release KPIs;
    ``extra``: the plugin's own items (CompanyPlugin.guidance_actuals)."""
    units = row(kpis_annual, ("units", "total"))
    net_opened = row(kpis_annual, ("units_net_opened", "total"))
    if not len(net_opened):  # no reported net figure: the change in the year-end count
        net_opened = units - units.shift(1)
    revenue, interest, eps = row(annual, "revenue"), row(annual, "interest_expense"), row(annual, "eps_diluted")
    out = {
        "comparable_sales": row(kpis_annual, ("comparable_sales", "total")),
        "revenue_growth": (revenue / revenue.shift(1) - 1).round(4),
        "eps_diluted": row(annual, "eps_diluted"),
        "eps_growth": (eps / eps.shift(1) - 1).where(eps.shift(1) > 0).round(4),
        "capex": row(annual, "capex"),
        "tax_rate": row(metrics, "tax_rate"),
        "operating_margin": row(metrics, "operating_margin"),
        "fcf_conversion": row(metrics, "fcf_conversion"),
        "interest_expense_growth": interest / interest.shift(1) - 1,
        "units": units,
        "units_opened": row(kpis_annual, ("units_opened", "total")),
        "units_net_opened": net_opened,
        "net_unit_growth": (units / units.shift(1) - 1).round(4),
        **(extra or {}),
    }
    frame = pd.DataFrame({k: v for k, v in out.items() if len(v)}).T
    frame.columns = [int(str(c)[2:]) for c in frame.columns]  # "FY2025" -> 2025
    return frame


def row(df: pd.DataFrame, key: object) -> pd.Series:
    """One row of a wide table (statements, metrics, KPIs), empty when the table does not have it."""
    return df.loc[key] if key in df.index else pd.Series(dtype=float)


def _within(value: float, low: float, high: float, unit: str, item: str = "") -> str:
    if np.isnan(value):
        return ""
    tol = ITEM_TOLERANCE.get(item, TOLERANCE.get(unit, 0.0))
    lo = low if np.isnan(low) else low - (tol if unit == "pure" else abs(low) * tol)
    hi = high if np.isnan(high) else high + (tol if unit == "pure" else abs(high) * tol)
    if not np.isnan(lo) and value < lo:
        return "below"
    if not np.isnan(hi) and value > hi:
        return "above"
    return "within"


def compare(guidance: pd.DataFrame, actual: pd.DataFrame, order: Iterable[str] = GUIDANCE_LABELS) -> pd.DataFrame:
    """One row per item and target year: the first and the latest guidance, how often it was stated, the reported
    value and whether it fell within the latest (and the first) range; items in ``order`` (labels) first."""
    rows = []
    for (item, fy), g in guidance.groupby(["item", "fy"], sort=False):
        first, last = g.iloc[0], g.iloc[-1]
        value = float(actual.loc[item, fy]) if item in actual.index and fy in actual.columns else math.nan
        changed = ((g["low"].fillna(-1e18).diff() != 0) | (g["high"].fillna(-1e18).diff() != 0)).iloc[1:].sum()
        rows.append(
            {
                "item": item,
                "fy": int(fy),
                "unit": last["unit"],
                "first_low": first["low"],
                "first_high": first["high"],
                "first_report": first["report_end"],
                "latest_low": last["low"],
                "latest_high": last["high"],
                "latest_report": last["report_end"],
                "statements": len(g),
                "revisions": int(changed),
                "actual": value,
                "vs_latest": _within(value, last["low"], last["high"], last["unit"], item),
                "vs_first": _within(value, first["low"], first["high"], first["unit"], item),
            }
        )
    rank = {k: i for i, k in enumerate(order)}
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values(["item", "fy"], key=lambda s: s.map(rank) if s.name == "item" else s).reset_index(drop=True)
