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
from lxml import html

from ..models import Publication

GUIDANCE_COLUMNS = ["item", "fy", "low", "high", "unit", "qualifier", "text", "report_end", "form", "filed", "url"]
GUIDANCE_LABELS = {
    "capex": "Capital expenditures",
    "tax_rate": "Effective tax rate",
    "operating_margin": "Operating margin",
    "fcf_conversion": "Free cash flow conversion (FCF / net income)",
    "sga_growth_cc": "SG&A growth (constant currency)",
    "sga_pct_systemwide": "SG&A as % of systemwide sales",
    "interest_expense_growth": "Interest expense growth",
    "net_restaurant_additions": "Net restaurant additions",
    "net_unit_growth": "Net restaurant unit growth",
    "restaurants": "Restaurants (year end)",
    "restaurant_openings": "Restaurant openings",
    "unit_growth_contribution": "Net unit growth contribution to systemwide sales growth (cc)",
    # eps_diluted and comparable_sales keep the statement / KPI label of the same key
    "revenue_growth": "Revenue growth",
    "comparable_sales_us": "Comparable sales growth (U.S.)",
    "comparable_sales_north_america": "Comparable sales growth (North America)",
    "comparable_sales_americas": "Comparable sales growth (Americas)",
    "comparable_sales_china": "Comparable sales growth (China)",
    "comparable_sales_international": "Comparable sales growth (International)",
    "net_new_stores": "Net new stores (global)",
}
# Differences within these count as meeting a point estimate ("about 45%", "approximately $2.4 billion").
TOLERANCE = {"pure": 0.005, "usd": 0.025, "count": 0.05, "usd/shares": 0.005}  # pure: absolute; usd, count: relative
# Actuals derived from rounded figures get more room: systemwide growth is reported in whole percents.
ITEM_TOLERANCE = {"unit_growth_contribution": 0.01}

_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_DASH = r"\s*(?:-|–|—|to|and)\s*"
_WORDS = {"low": (0, 3), "mid": (4, 6), "high": (7, 9)}


def paragraphs(content: bytes) -> list[str]:
    """The text blocks of an HTML document in reading order (paragraphs, list items, innermost divs and cells)."""
    tree = html.fromstring(content)
    out = []
    for el in tree.iter("p", "div", "li", "td"):
        if el.tag in ("div", "td") and any(child.tag in ("p", "div", "table") for child in el):
            continue
        text = re.sub(r"\s+", " ", el.text_content().replace("\xa0", " ")).strip()
        if text:
            out.append(text)
    return out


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
    m = re.search(r"\b(low|mid|high)(?:\s*-?\s*to\s*-?\s*(low|mid|high))?\s*-?\s*(\d+)\s*%\s*range", t)
    if m:
        base = int(m.group(3))
        lo, hi = _WORDS[m.group(1)][0], _WORDS[m.group(2) or m.group(1)][1]
        return (base + lo) / 100, (base + hi) / 100, f"{m.group(1)}{'-to-' + m.group(2) if m.group(2) else ''}"
    m = re.search(r"\bthe (\d+)\s*% range", t)
    if m and int(m.group(1)) % 10 == 0:
        return int(m.group(1)) / 100, (int(m.group(1)) + 9) / 100, "range"
    if re.search(r"(relatively |remain |be )flat", t):
        return 0.0, 0.0, "flat"
    m = re.search(rf"(high|low) end of (?:the |its |our )?(?:existing )?{_NUM}\s*%?{_DASH}{_NUM}\s*%", t)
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
    return df.sort_values(["item", "fy", "filed", "report_end"]).reset_index(drop=True)


# --- against the reported results ----------------------------------------------------------------------------------


COMPARABLE_SEGMENTS = ("us", "north_america", "americas", "china", "international")


def actuals(annual: pd.DataFrame, metrics: pd.DataFrame, kpis_annual: pd.DataFrame) -> pd.DataFrame:
    """The reported value of each guidance item, item x FY, from the annual statements, metrics and release KPIs."""

    def row(df: pd.DataFrame, key) -> pd.Series:
        return df.loc[key] if key in df.index else pd.Series(dtype=float)

    franchised = row(kpis_annual, ("franchised_sales", "total"))
    systemwide = franchised + row(annual, "company_operated_sales").reindex(franchised.index)
    restaurants = row(kpis_annual, ("restaurants", "total"))
    # Systemwide sales growth in constant currencies is comparable sales plus net unit expansion (and small effects
    # such as a leap day): the difference approximates what new restaurants contributed.
    unit_growth = row(kpis_annual, ("systemwide_sales_growth_cc", "total")) - row(
        kpis_annual, ("comparable_sales", "total")
    )
    interest = row(annual, "interest_expense")
    revenue = row(annual, "revenue")
    stores = {f"comparable_sales_{seg}": row(kpis_annual, ("comparable_sales", seg)) for seg in COMPARABLE_SEGMENTS}
    out = {
        **stores,
        "comparable_sales": row(kpis_annual, ("comparable_sales", "total")),
        "net_new_stores": row(kpis_annual, ("stores_net_opened", "total")),
        "revenue_growth": (revenue / revenue.shift(1) - 1).round(4),
        "eps_diluted": row(annual, "eps_diluted"),
        "capex": row(annual, "capex"),
        "tax_rate": row(metrics, "tax_rate"),
        "operating_margin": row(metrics, "operating_margin"),
        "fcf_conversion": row(metrics, "fcf_conversion"),
        "interest_expense_growth": interest / interest.shift(1) - 1,
        "sga_growth_cc": row(kpis_annual, ("sga_growth_cc", "total")),
        "sga_pct_systemwide": row(annual, "sga").reindex(systemwide.index) / systemwide,
        "net_restaurant_additions": restaurants - restaurants.shift(1),
        "net_unit_growth": (restaurants / restaurants.shift(1) - 1).round(4),
        "restaurants": restaurants,
        "restaurant_openings": row(kpis_annual, ("restaurant_openings", "total")),
        "unit_growth_contribution": unit_growth.round(4),
    }
    frame = pd.DataFrame({k: v for k, v in out.items() if len(v)}).T
    frame.columns = [int(str(c)[2:]) for c in frame.columns]  # "FY2025" -> 2025
    return frame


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


def compare(guidance: pd.DataFrame, actual: pd.DataFrame) -> pd.DataFrame:
    """One row per item and target year: the first and the latest guidance, how often it was stated, the reported
    value and whether it fell within the latest (and the first) range."""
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
    order = {k: i for i, k in enumerate(GUIDANCE_LABELS)}
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values(["item", "fy"], key=lambda s: s.map(order) if s.name == "item" else s).reset_index(drop=True)
