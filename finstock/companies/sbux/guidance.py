"""Starbucks guidance from the "Fiscal 20XX Targets" / "Fiscal 20XX Guidance" section of the quarterly earnings
release (8-K item 2.02, exhibit 99.1).

The section heading names the fiscal year ("Fiscal 2006 Targets", "Introducing Fiscal 2008 Targets:", "Fiscal Year
2027 Guidance"); a release may carry two, the current year updated and the next one introduced. Each bullet is one
target in stable wording: "Global comparable store sales growth of 3% to 4%", "Approximately 2,000 net new Starbucks
stores globally", "GAAP EPS range of $2.09 to $2.11", "Capital expenditures are expected to be in the range of $700
million to $725 million". Before 2009 the figures are spelled out ("three percent to seven percent"); ranges in words
("mid single digits", "double digits", "mid-teens") are read like McDonald's "low-to-mid 40% range".

Non-GAAP figures and quarter targets ("Q4 Fiscal 2012 Targets") are left out, as are segment operating margins and
growth in basis points: they have no reported counterpart here. Multi-year targets come from the investor-day releases
(``targets``).
"""

from __future__ import annotations

import re

import pandas as pd

from ...models import Publication
from ...parse.guidance import guidance_row, parse_range, row
from ...parse.text import document_text, is_pdf, paragraphs
from ...parse.words import NUMBER_WORDS

HEADING = re.compile(
    r"^(?:Updated |Introducing |Maintaining |Full[- ]Year )?(?:Fiscal|FY) ?(?:Year )?(20\d\d) "
    r"(?:Financial )?(?:Targets|Guidance|Metrics|Outlook)\s*:?$",
    re.IGNORECASE,
)
STOP = re.compile(
    r"^(?:Conference Call|Company Updates|About Starbucks|Starbucks will (?:be )?hold|The company will (?:continue|"
    r"provide|discuss)|Please (?:refer|note)|- more -|Long[- ]?term|Longer-Term|Q[1-4] (?:Fiscal|FY)|Fiscal|FY ?\d)",
    re.IGNORECASE,
)


# item, unit, what the sentence must say, what it must not
# Comparable sales targets by market; their reported values are the KPI of the same segment.
COMPARABLE_SEGMENTS = ("us", "north_america", "americas", "china", "international")
GUIDANCE_LABELS = {
    f"comparable_sales_{seg}": f"Comparable sales growth ({label})"
    for seg, label in (
        ("us", "U.S."),
        ("north_america", "North America"),
        ("americas", "Americas"),
        ("china", "China"),
        ("international", "International"),
    )
}


def guidance_actuals(kpis_annual: pd.DataFrame) -> dict[str, pd.Series]:
    return {f"comparable_sales_{seg}": row(kpis_annual, ("comparable_sales", seg)) for seg in COMPARABLE_SEGMENTS}


ITEMS: tuple[tuple[str, str, str, str], ...] = (
    ("comparable_sales", "pure", r"comparable (?:store |coffeehouse )?sales", r"non-gaap"),
    ("units_net_opened", "count",
     r"net new (?:starbucks )?(?:stores|coffeehouses)|open approximately [\d,]+ new stores",
     r"\b(?:u\.s\.|united states|americas|international|china|north america|emea|cap)\b(?!.*global)"),
    ("revenue_growth", "pure", r"revenue(?:s)? (?:growth|to (?:grow|increase|decline))|revenue growth",
     r"comparable|segment|non-gaap|\b(?:americas|international|china|channel)\b"),
    ("eps_diluted", "usd/shares", r"\b(?:gaap )?(?:eps|earnings per share)\b",
     r"non-gaap|adjusted|\bgrowth (?:of|in)\b|^excluding|impact of|equates to"),
    ("tax_rate", "pure", r"\btax rate\b", r"non-gaap"),
    ("capex", "usd", r"capital expenditures", r"non-gaap"),
    ("operating_margin", "pure", r"(?:consolidated )?(?:gaap )?operating margin (?:of|in the range|range|between)",
     r"non-gaap|basis points|improvement|expansion|segment|americas|international|emea|cap\b"),
)  # fmt: skip
SEGMENTS = (
    (r"\bU\.S\.|\bUnited States\b", "us"),
    (r"\bNorth America\b", "north_america"),
    (r"\bAmericas\b", "americas"),
    (r"\bChina\b", "china"),
    (r"\bInternational\b", "international"),
)


def normalize(text: str) -> str:
    """Spelled-out and verbal figures in the form ``parse_range`` reads."""
    t = text.replace("‑", "-")
    for word, n in sorted(NUMBER_WORDS.items(), key=lambda x: -len(x[0])):
        t = re.sub(rf"\b{word}\b(?=[\s-]+(?:percent|%|to\b))", str(n), t, flags=re.IGNORECASE)
    t = re.sub(r"\s*percent\b", "%", t, flags=re.IGNORECASE)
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


def _per_share(text: str) -> tuple[float, float, str] | None:
    m = re.search(r"\$(\d+\.\d\d)\s*(?:to|-|–|and)\s*\$?(\d+\.\d\d)", text)
    if m:
        return float(m.group(1)), float(m.group(2)), "range"
    m = re.search(r"(approximately|about)?\s*\$(\d+\.\d\d)\b", text, re.IGNORECASE)
    return (float(m.group(2)), float(m.group(2)), m.group(1) or "point") if m else None


_HEAD = re.compile(
    r",?\s+(?:reflecting|representing|which (?:includes|reflects|represents|equates)|excluding|including|consisting"
    r"|compared|on a comparable|primarily|due to|driven by)\b",
    re.IGNORECASE,
)
_SUBSECTION = re.compile(r"\bQ[1-4] (?:fiscal |FY)?(?:20)?\d\d (?:targets|guidance)", re.IGNORECASE)


def _sections(paras: list[str]) -> list[tuple[int, list[str]]]:
    out = []
    for i, p in enumerate(paras):
        m = HEADING.match(p.strip())
        if not m:
            continue
        body = []
        for q in paras[i + 1 : i + 40]:
            if _SUBSECTION.search(q) or (STOP.match(q.strip()) and body):
                break  # a list of quarter targets ends the year's targets
            body.append(q)
        out.append((int(m.group(1)), body))
    return out


def _items(sentence: str) -> list[tuple[str, str]]:
    found = []
    for item, unit, pattern, exclude in ITEMS:
        if re.search(pattern, sentence, re.IGNORECASE) and not re.search(exclude, sentence, re.IGNORECASE):
            found.append((item, unit))
    return found


def extract(
    pub: Publication, content: bytes, splits: tuple[tuple[str, float], ...] = ()
) -> tuple[list[dict], list[str]]:
    """Guidance rows from one earnings release. EPS targets filed before a stock split are restated per new share,
    as the reported EPS is."""
    factor = 1.0
    for day, ratio in splits:
        if (pub.published or "") < day:
            factor *= ratio
    if is_pdf(content):
        return [], []
    paras = paragraphs(content)
    rows: list[dict] = []
    for fy, body in _sections(paras):
        bullets = [b.lstrip("•·§▪◦- ").strip() for b in body]
        for bullet in bullets:
            if len(bullet) < 12:
                continue
            # One target per clause: "... revenue growth of approximately 20 percent and continues to expect
            # comparable store sales growth in the range of ..." holds two.
            for clause in re.split(
                r";\s+|(?<=[a-z0-9%)])\.\s+(?=[A-Z])|\s+and (?:continues to |now )?(?:expects?|targets?)\b", bullet
            ):
                # The target itself, not the explanation after it ("EPS of $1.41 to $1.47, reflecting 15% to 20%
                # growth over fiscal 2010 non-GAAP EPS"; "$2.12 - $2.18, consisting of $0.50 - $0.53 in Q3 ...").
                text = normalize(_HEAD.split(clause, maxsplit=1)[0])
                if re.search(r"\bQ[1-4]\b|\b(?:first|second|third|fourth) quarter|\bhalf\b", text, re.IGNORECASE):
                    continue  # a quarter or half year, not the fiscal year
                for item, unit in _items(text):
                    if item == "comparable_sales":
                        seg = next((key for pattern, key in SEGMENTS if re.search(pattern, text)), None)
                        if seg and not re.search(r"\bglobal(?:ly)?\b|consolidated", text, re.IGNORECASE):
                            item = f"comparable_sales_{seg}"
                        part = re.search(r"comparable.*?(?=,? (?:driven|with|and approximately|reflecting)|$)", text,
                                         re.IGNORECASE)  # fmt: skip
                        text_part = part.group(0) if part else text
                    else:
                        text_part = text
                    if unit == "usd/shares":
                        rng = _per_share(text_part)
                        if rng is not None and factor != 1.0:
                            rng = (round(rng[0] / factor, 4), round(rng[1] / factor, 4), rng[2])
                    else:
                        rng = parse_range(text_part, unit)
                        if unit == "count":
                            # "approximately 2,150 new store openings and 1,100 net new stores": the net figure
                            m = re.search(r"(approximately|about|at least)?\s*([\d,]{3,})\s+net new", text_part, re.I)
                            m = m or re.search(r"(approximately|about|at least)?\s*([\d,]{3,})\s+new", text_part, re.I)
                            rng = (
                                (float(m.group(2).replace(",", "")),) * 2 + ((m.group(1) or "point").lower(),)
                                if m
                                else None
                            )
                    if rng is not None:
                        rows.append(guidance_row(pub, item, fy, rng, unit, clause.strip()))
    return rows, []


# --- Investor-day targets ----------------------------------------------------------------------------------------
# The investor-day news releases state multi-year targets in sentences, not in a table as McDonald's investor
# updates do: "From fiscal 2023 to fiscal 2025, Starbucks expects comparable store sales growth to be in the range of
# 7% to 9% annually, both globally and in the U.S."; "The company's global store portfolio is expected to grow by
# roughly 7% annually on a net basis from fiscal 2023 to fiscal 2025"; "Globally, Starbucks expects to approach
# 45,000 stores by the end of 2025"; "Earlier today, the company set guidance for FY24. Global comps between 5-7
# percent, with revenue growth at the low end of the 10-12 percent range ...". The slide decks of the same days are
# left out: their text is a jumble of slide labels and figures.

_SPAN = re.compile(r"\bfrom fiscal (20\d\d) (?:to|through) fiscal (20\d\d)\b", re.IGNORECASE)
_THROUGH = re.compile(r"\bannually through fiscal (20\d\d)\b", re.IGNORECASE)
_SET_FOR = re.compile(r"\b(?:guidance|targets) for (?:fiscal (?:year )?|FY ?)(20\d\d|\d\d)\b", re.IGNORECASE)
_STORES_BY = re.compile(
    r"(approach(?:ing)?|approximately|about|more than|over|roughly)?\s*([\d,]{5,})\s+(?:global\s+)?"
    r"(?:stores|coffeehouses|units|globally)\b.{0,40}?\bby (?:the end of )?(?:fiscal )?(20\d\d)\b",
    re.IGNORECASE,
)
_UNIT_GROWTH = re.compile(
    r"store portfolio is expected to grow|net (?:new )?(?:store|unit) growth|store (?:count )?growth", re.IGNORECASE
)
_SEGMENT_NAMED = re.compile(r"\bU\.S\.|\bUnited States\b|\bNorth America\b|\bAmericas\b|\bChina\b|\bInternational\b")
_GLOBAL = re.compile(r"\bglobal(?:ly)?\b|\bconsolidated\b", re.IGNORECASE)


def _fiscal_text(text: str) -> str:
    """PDF text loses the "fi" ligature (a NUL character: "From \\x00 scal 2023 to \\x00 scal 2025")."""
    return re.sub(r"\x00 ?(?=scal|nanc)", "fi", text)


def targets(pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
    """Guidance rows from an investor-day release or deck: multi-year targets for each fiscal year they span, store
    count targets for the year named, and the next year's guidance when the release restates it."""
    pages = document_text(content, pub.url)
    text = re.sub(r"\s+", " ", _fiscal_text(" ".join(pages)))
    if not re.search(r"NEWS RELEASE|BUSINESS WIRE", text):
        return [], []  # a slide deck: labels and figures, no sentences
    report_fy = int((pub.period_end or pub.published or "0000")[:4])
    rows: list[dict] = []
    set_for: int | None = None
    for sentence in re.split(r"(?:(?<=[a-z0-9%)”])[.;]|(?<=[.;]”))\s+(?=[A-Z“])", text):
        sentence = sentence.strip()
        span = _SPAN.search(sentence)
        through = _THROUGH.search(sentence)
        years = (
            list(range(int(span.group(1)), int(span.group(2)) + 1))
            if span
            else list(range(report_fy + 1, int(through.group(1)) + 1))
            if through
            else [set_for]
            if set_for
            else []
        )
        m = _SET_FOR.search(sentence)
        set_for = (int(m.group(1)) % 100 + 2000) if m else None  # the next sentence states it
        clean = normalize(_HEAD.split(sentence, maxsplit=1)[0])
        for count in _STORES_BY.finditer(sentence):
            if _SEGMENT_NAMED.search(sentence[: count.end()]) or re.search(r"\boutside\b", sentence, re.IGNORECASE):
                continue
            qualifier = (count.group(1) or "point").lower()
            qualifier = "approximately" if qualifier in ("approach", "approaching", "roughly") else qualifier
            value = float(count.group(2).replace(",", ""))
            rows.append(guidance_row(pub, "units", int(count.group(3)), (value, value, qualifier), "count", sentence))
        if not years or re.search(r"non-gaap|\beps\b|earnings", clean, re.IGNORECASE) and "comp" not in clean.lower():
            continue
        found: list[tuple[str, str, str]] = []  # item, unit, the part of the sentence with its figure
        if re.search(r"\bcomp(?:arable (?:store |coffeehouse )?sales|s)\b", clean, re.IGNORECASE):
            part = re.search(r"\bcomp.*?(?=,? (?:with|and|driven|reflecting)\b|$)", clean, re.IGNORECASE)
            part_text = part.group(0) if part else clean
            seg = next((key for pattern, key in SEGMENTS if re.search(pattern, clean)), None)
            if not seg or _GLOBAL.search(clean):
                found.append(("comparable_sales", "pure", part_text))
            if seg and (not _GLOBAL.search(clean) or re.search(r"both globally and in", clean, re.IGNORECASE)):
                found.append((f"comparable_sales_{seg}", "pure", part_text))
        if re.search(r"\brevenue growth\b", clean, re.IGNORECASE) and not _SEGMENT_NAMED.search(clean):
            part = re.search(r"\brevenue growth.*?(?=,? (?:and|driven|reflecting)\b|$)", clean, re.IGNORECASE)
            found.append(("revenue_growth", "pure", part.group(0) if part else clean))
        if _UNIT_GROWTH.search(clean) and not _SEGMENT_NAMED.search(clean) and "%" in clean:
            found.append(("net_unit_growth", "pure", clean))
        for item, unit, part_text in found:
            rng = parse_range(part_text, unit)
            for fy in years if rng else []:
                rows.append(guidance_row(pub, item, fy, rng, unit, sentence[:300]))
    return rows, []
