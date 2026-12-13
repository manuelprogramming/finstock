"""Chipotle guidance from the "Outlook" section of the quarterly results release (8-K item 2.02, exhibit 99.1).

The section opens with the year ("For the full year 2008, management expects the following:", "For 2026, management
is anticipating the following:"); a third-quarter release often adds the next year ("For 2016, management expects
the following:"). Each bullet is one item in stable wording:

    Comparable restaurant sales increases in the low to mid single digit range
    350 to 370 new restaurant openings, which includes 10 to 15 international partner-operated restaurants
    New restaurant openings at or above the high end of the previously-disclosed range of 220 to 235
    An estimated underlying effective full year tax rate between 24% and 26% before discrete items

Quarter guidance ("Third quarter comparable restaurant sales growth in the low to mid double-digits range", "In Q3,
we expect our effective tax rate to be around 30.3%") is left out unless it names the full year too. The tax rate
target is the "underlying" rate before discrete items (stock option exercises, from 2019): the reported GAAP rate
can fall outside it. From 2024 Q3 the openings are company-owned only (partner-operated restaurants are counted
apart), from 2026 again all restaurants; the 2027 outlook splits them by region.
"""

from __future__ import annotations

import math
import re

import pandas as pd

from ...models import Publication
from ...parse.guidance import guidance_row, normalize, parse_range, row, section, sentences
from ...parse.text import is_pdf, paragraphs

GUIDANCE_LABELS = {
    "units_opened_company_operated": "Units (restaurants) opened, company-owned",
    "units_opened_north_america": "Units (restaurants) opened, company-owned in the U.S. and Canada",
    "units_opened_international": "Units (restaurants) opened outside the U.S. and Canada",
}
GUIDANCE_RANGES = {
    "units_opened_company_operated": (0.0, 1000.0),
    "units_opened_north_america": (0.0, 1000.0),
    "units_opened_international": (0.0, 200.0),
}

_HEADING = r"(?:20\d\d )?(?:Outlook|Guidance)(?: for 20\d\d)?:?"
_STOP = r"(?:Definitions|Conference Call|About Chipotle|Forward[- ]Looking|Non-GAAP|Restaurant level|1[A-Z]|\(1\))"
_YEAR = re.compile(
    r"^(?:For (?:the )?(?:full year )?(?:of )?(20\d\d),? management|Management also (?:continues to )?expects? "
    r"(?:the following )?for (?:the )?(?:full year )?(20\d\d))",
    re.IGNORECASE,
)
_QUARTER = re.compile(r"\b(?:first|second|third|fourth) quarter\b|\bQ[1-4]\b", re.IGNORECASE)
_HEAD = re.compile(r",?\s+(?:which (?:includes|assumes)|including|with (?:over|around|about)|\(including)\b", re.I)

_HIGH_SINGLE_TO_LOW_DOUBLE = re.compile(r"high single(?:[\s-]*digits?)? to low double[\s-]*digits?", re.I)  # 2011
_COMPS = re.compile(r"comparable restaurant (?:sales|increases)|sales comps", re.IGNORECASE)
_TAX = re.compile(r"\btax rate\b", re.IGNORECASE)
_OPENINGS = re.compile(r"\bopenings?\b|\bnew restaurants\b|\brestaurants outside\b", re.IGNORECASE)

_NUM = r"(\d[\d,]*)"
_RANGE = re.compile(rf"{_NUM}\s*(?:-|–|to)\s*{_NUM}(?=\s+(?:new|company|opening|restaurants?|\)|$))", re.IGNORECASE)
_RANGE_OF = re.compile(rf"(?:range of|our|guidance of)\s+{_NUM}\s*(?:-|–|to)\s*{_NUM}", re.IGNORECASE)
_POINT = re.compile(rf"(around|about|approximately|at or (?:slightly )?above)?\s*{_NUM}\s+new\b", re.IGNORECASE)


def _f(text: str) -> float:
    return float(text.replace(",", ""))


def _openings(text: str) -> tuple[float, float, str] | None:
    """(low, high, qualifier) of an openings target: a range, a point ("Around 200"), or a position in an earlier
    range ("at or above the high end of ... 220 to 235", "at the lower end of ... 130 to 150", "slightly below the
    low end of ... 195 to 210", "at or slightly below our prior guidance of 140 to 155")."""
    t = text.lower()
    if m := _RANGE_OF.search(t):
        low, high = _f(m.group(1)), _f(m.group(2))
        if re.search(r"at or above the high end|at, or above,? the|at or above (?:the )?(?:previously|prior)", t):
            return high, math.nan, "at or above high end" if "high end" in t else "at or above"
        if re.search(r"(?:at|near) the (?:low|lower) end", t):
            return low, low, "low end"
        if re.search(r"slightly below the low(?:er)? end", t):
            return math.nan, low, "slightly below low end"
        if re.search(r"at or slightly below", t):
            return math.nan, high, "at or slightly below"
        if not _RANGE.search(t):
            return low, high, "range"
    if m := _RANGE.search(t):
        return _f(m.group(1)), _f(m.group(2)), "range"
    if m := _POINT.search(t):
        value = _f(m.group(2))
        qualifier = (m.group(1) or "point").lower()
        return (value, math.nan, qualifier) if qualifier.startswith("at or") else (value, value, qualifier)
    return None


def _openings_item(text: str, fy: int) -> str:
    if re.search(r"outside the u\.?s\.?", text, re.IGNORECASE):
        return "units_opened_international"
    if re.search(r"in the u\.?s\.? and canada", text, re.IGNORECASE):
        return "units_opened_north_america"
    if re.search(r"company-(?:operated|owned) restaurant openings", text, re.IGNORECASE):
        return "units_opened_company_operated"
    return "units_opened"


def extract(pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
    """Guidance rows from one results release: comparable sales, restaurant openings and the tax rate for each
    year its outlook names, and the long-term unit growth target (``targets``)."""
    if is_pdf(content) or "2.02" not in pub.title:
        return [], []
    body = section(paragraphs(content), _HEADING, _STOP)
    rows: list[dict] = []
    fy: int | None = None
    for sentence in sentences(body[1:]):
        if m := _YEAR.search(sentence):
            fy = int(m.group(1) or m.group(2))
            continue
        if fy is None or re.search(r"not providing|no longer providing", sentence, re.IGNORECASE):
            continue
        if _QUARTER.search(sentence) and not re.search(r"\bfull year\b", sentence, re.IGNORECASE):
            continue
        text = _HIGH_SINGLE_TO_LOW_DOUBLE.sub("7% to 13%", _HEAD.split(sentence, maxsplit=1)[0])
        text = normalize(text)
        if _COMPS.search(text):
            rng = parse_range(text, "pure")
            if rng and re.search(r"\bdeclines?\b", text, re.IGNORECASE) and rng[0] >= 0:
                rng = (0.0 - rng[1], 0.0 - rng[0] + 0.0, rng[2])  # "declines in the low-single digit range"
            if rng and not re.search(r"top end of our prior", text, re.IGNORECASE):
                rows.append(guidance_row(pub, "comparable_sales", fy, rng, "pure", sentence))
        elif _TAX.search(text):
            if rng := parse_range(text, "pure"):
                rows.append(guidance_row(pub, "tax_rate", fy, rng, "pure", sentence))
        elif _OPENINGS.search(sentence):
            if rng := _openings(text):
                rows.append(guidance_row(pub, _openings_item(sentence, fy), fy, rng, "count", sentence))
    return rows + targets(pub, content), []


# --- Long-term targets ----------------------------------------------------------------------------------------
# Chipotle has held no investor day filed with the SEC; its long-term development targets are in the results
# releases. The fourth-quarter 2021 release (8 February 2022) set them: "Over time, we believe there can be at
# least 7,000 Chipotle restaurants in North America, up from the prior goal of 6,000 restaurants" and "... accelerate
# unit growth to be in the range of 8% to 10% per year". Later releases repeat the 7,000 restaurants and add AUVs
# "beyond $4 million" (2024-2025), always without a year: those goals have no fiscal year to check against and are
# not rows. The unit growth target is read for the five fiscal years after the release (the horizon of a long-term
# item in ``validate.guidance``).

_UNIT_GROWTH = re.compile(r"unit growth (?:to be )?(?:in the range )?of (\d+)% to (\d+)%(?: per year)?", re.IGNORECASE)
TARGET_YEARS = 5


def targets(pub: Publication, content: bytes) -> list[dict]:
    """Net unit growth targets from a results release, one row per fiscal year of the horizon."""
    report_fy = int((pub.period_end or pub.published or "0000")[:4])
    rows: list[dict] = []
    for sentence in sentences(paragraphs(content)):
        m = _UNIT_GROWTH.search(sentence)
        if not m or re.search(r"forward-looking|statements about", sentence, re.IGNORECASE):
            continue
        rng = (int(m.group(1)) / 100, int(m.group(2)) / 100, "range per year")
        rows += [
            guidance_row(pub, "net_unit_growth", fy, rng, "pure", sentence[:300])
            for fy in range(report_fy + 1, report_fy + 1 + TARGET_YEARS)
        ]
    return rows


def guidance_actuals(kpis_annual: pd.DataFrame) -> dict[str, pd.Series]:
    return {"units_opened_company_operated": row(kpis_annual, ("units_opened_company_operated", "total"))}
