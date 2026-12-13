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
from ...parse.guidance import _point, guidance_row, normalize, parse_range, row
from ...parse.text import document_text, is_pdf, paragraphs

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


# --- Guidance given on the earnings call -------------------------------------------------------------------------
# From fiscal 2022 Starbucks often states or revises its full-year guidance on the call only (the Q4 FY2021 release
# defers it to the call; in fiscal 2024 the January and April revisions are in the CFO's remarks, not the release):
# "we now expect our full year global revenue growth in the range of 7% to 10%, revised from our previous range of
# ...; full year global and US comp growth in the range of 4% to 6%"; "we are revising our full year fiscal year 2024
# guidance to: Global revenue growth of low- single digits from our previous range of 7% to 10%; Global and US comps
# of low-single digit decline to flat ...". Only the prepared remarks are read (answers in the Q&A restate and
# paraphrase), and a sentence counts only if it names the fiscal year or follows one that does ("guidance for fiscal
# year 2024" ... "we now expect ..."). The previous figure a revision mentions is dropped (``normalize``).

CALL_ITEMS: tuple[tuple[str, str, str, str], ...] = (
    ("comparable_sales", "pure", r"\bcomps?\b|comparable (?:store )?sales", r"non-gaap|\bQ[1-4]\b"),
    ("revenue_growth", "pure", r"revenue (?:growth|to grow)",
     r"segment|channel|\b(?:china|international)\b"),
    ("eps_growth", "pure", r"\b(?:gaap )?eps(?: and non-gaap eps)? growth|earnings per share growth",
     r"^(?!.*\beps and non-gaap eps\b).*non-gaap|representing|reflecting"),
    ("net_unit_growth", "pure", r"(?:net new )?store growth|store portfolio .{0,20}grow", r""),
    ("tax_rate", "pure", r"\btax rates?\b", r"^(?!.*\bgaap and non-gaap\b).*non-gaap"),
    ("capex", "usd", r"\bcapex\b|capital expenditures", r"\brate of\b|net revenue basis"),
    ("operating_margin", "pure",
     r"(?:consolidated |gaap )?operating margins? (?:of|between|in the range|to be|guidance of)",
     r"non-gaap|segment|international|north america|\bu\.?s\.?\b|china|channel|emea|americas|\bcap\b|expansion|"
     r"basis points"),
    ("units_net_opened", "count", r"net new (?:coffeehouses|stores)",
     r"\bu\.?s\.?\b|china|international|north america"),
)  # fmt: skip
_NET_NEW = re.compile(
    r"(more than|approximately|about|over)?\s*(?:([\d,]{3,})\s*(?:to|-|–)\s*)?([\d,]{3,})\s+"
    r"net new (?:coffeehouses|stores)",
    re.IGNORECASE,
)
_EVENT = re.compile(r"Investor Day|Reinvention Update|Biennial Investor", re.IGNORECASE)
TARGET_YEARS = 3  # a year named up to this far ahead is a target ("operating margins between 13.5% and 15% ... by
# fiscal 2028"); a statement carried over from an earlier sentence is for this year or the next only
_PREPARED_END = re.compile(
    r"QUESTION AND ANSWER SECTION|Operator: (?:Thank you\.? )?(?:We will now|At this time|Our first question|"
    r"\[Operator Instructions\])",
)
_YEAR = re.compile(r"\b(?:fiscal (?:year )?|FY ?)(20\d\d|\d\d)\b", re.IGNORECASE)
_GUIDANCE = re.compile(r"\b(?:guidance|outlook|expect\w*|anticipat\w*|revising|revised|now see)\b", re.IGNORECASE)
_NOT_YEAR = re.compile(
    r"\bQ[1-4]\b|quarter|\bhalf\b|long[- ]term|annually|beyond|through (?:fiscal|FY)|by the end of|over the next|"
    r"\b(?:years|exit rate|month)\b|growth model|algorithm",
    re.IGNORECASE,
)
_SEGMENT_ONLY = re.compile(r"\b(?:U\.?S\.?|United States|North America|China|International)\b")
CALL_SEGMENTS = ((r"\bU\.?S\.?\b|\bUnited States\b", "us"), *SEGMENTS[1:])
# A FactSet page header, which falls in the middle of a sentence: "Starbucks Corp. (SBUX) Q4 2022 Earnings Call
# Corrected Transcript 03-Nov-2022 1-877-FACTSET www.callstreet.com 14 Copyright © 2001-2022 FactSet CallStreet, LLC"
_PAGE_HEADER = re.compile(
    r"Starbucks Corp\.? \(SBUX\)[^©]{0,120}?1-877-FACTSET www\.callstreet\.com \d+ Copyright © [\d-]+ FactSet "
    r"CallStreet, LLC ?"
)
_ACHIEVED = re.compile(r"\b(?:did|in line with|delivered|achieved|was|were)\b", re.IGNORECASE)
_FX = re.compile(r"foreign (?:exchange|currency)|\bcurrency\b|\bFX\b", re.IGNORECASE)
_PAST = re.compile(r"\b(?:fueling|fueled|delivered|grew|included|achieved|came in|reported|was|were)\b", re.I)
_PART_END = re.compile(
    r"[,;]| that | which | led by | while | despite | excluding | including | with (?!the)", re.IGNORECASE
)
_OTHER_YEAR = re.compile(r"\b(?:in|by|for|through) (?:fiscal (?:year )?)?(20\d\d)\b", re.IGNORECASE)


def _fiscal_year(day: str, fy_end_month: int = 9) -> int:
    """The fiscal year in progress on ``day`` (Starbucks' ends in late September or early October)."""
    ts = pd.Timestamp(day)
    return ts.year + (ts.month > fy_end_month)


def _call_figure(text: str, item: str, pattern: str, unit: str, exclude: str = "") -> tuple[list[str], tuple] | None:
    """The items and figure a clause gives for ``item``: the first mention followed by a figure, up to the next
    comma ("North America comps of approximately 4%, consolidated operating margin of 13.5% to 14%"), or for comps
    a figure just before the word ("3% or better global comp sales growth"). The market is judged on the clause up
    to that figure."""
    for m in re.finditer(pattern, text, re.IGNORECASE):
        part = _PART_END.split(text[m.start() :], maxsplit=1)[0]
        if unit == "count":  # "add more than 2,000 net new coffeehouses": the figure comes first
            n = _NET_NEW.search(text)
            if n is None or _SEGMENT_ONLY.search(text[: n.end()]):
                return None
            high = float(n.group(3).replace(",", ""))
            if n.group(2):  # "approximately 600 to 650 net new coffeehouses"
                return [item], (float(n.group(2).replace(",", "")), high, "range")
            return [item], ((high, high, "point") if not n.group(1) else _point(high, n.group(1).lower()))
        rng = parse_range(part, unit)
        scope = text[: m.start() + len(part)]
        if exclude and re.search(exclude, text[max(0, m.start() - 30) : m.start() + len(part)], re.IGNORECASE):
            continue  # "Channel Development revenue growth", "non-GAAP tax rate"
        if re.match(r"\s*,?\s*excluding\b", text[m.start() + len(part) :], re.IGNORECASE):
            continue  # "revenue growth in the high single digits excluding approximately 4 points of ...": not reported
        near = text[max(0, m.start() - 60) : m.start() + len(part)]
        if _NOT_YEAR.search(near) or _PAST.search(near):
            continue  # a quarter's or a long-term figure, or a result already reported
        if rng is None and item == "comparable_sales":
            before = _PART_END.split(text[max(0, m.start() - 40) : m.start()])[-1]
            rng = parse_range(before, unit) if re.search(r"\d\s*%", before) else None
        if rng is None:
            continue
        if item == "revenue_growth" and _FX.search(scope):
            return None  # "a negative net impact from foreign exchange, with revenue growth of about 1%"
        if item != "comparable_sales":
            if _SEGMENT_ONLY.search(scope) and not _GLOBAL.search(scope):
                return None  # a market's figure, not the company's
            return [item], rng
        seg = next((key for pat, key in CALL_SEGMENTS if re.search(pat, scope)), None)
        if re.search(r"\bglobal and (?:the )?U\.?S\.?\b", scope, re.IGNORECASE):
            return ["comparable_sales", "comparable_sales_us"], rng
        if seg and not _GLOBAL.search(scope):
            return [f"comparable_sales_{seg}"], rng
        # No market named and not "global": a segment's comp in context, or a quarter's.
        return (["comparable_sales"], rng) if _GLOBAL.search(scope) else None
    return None


def calls(pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
    """Full-year guidance from the prepared remarks of an earnings call (or event) transcript."""
    from ...parse.text import header_date

    pages = document_text(content, pub.url)
    day = pub.published or header_date(pages, pub.period_end or "")
    if not day:
        return [], []
    text = re.sub(r"\s+", " ", _fiscal_text(" ".join(pages)))
    text = _PAGE_HEADER.sub(" ", _PREPARED_END.split(text, maxsplit=1)[0])
    current, carried, rows = _fiscal_year(day), None, []
    event = bool(_EVENT.search(text[:400]))
    for sentence in re.split(r"(?<=[a-z0-9%)])\.\s+(?=[A-Z])", text):
        years = [int(y) % 100 + 2000 for y in _YEAR.findall(sentence)]
        named = [y for y in years if current <= y <= current + TARGET_YEARS]
        if years and not named and _ACHIEVED.search(sentence):
            continue  # a past year's result: "we did all this ..., in line with our guidance of 7% in fiscal 2023"
        if named and named[0] <= current + 1 and re.search(r"guidance|outlook|full[- ]year|expect", sentence, re.I):
            carried = named[0]
        fy = named[0] if named else carried  # "500 net new stores in fiscal 2020 ..., deferred to fiscal 2021"
        if fy is None or not _GUIDANCE.search(sentence):
            continue
        for clause in re.split(r";\s+|:\s+|\.\s+", sentence):
            text_part = normalize(re.split(r",?\s*(?:revised|both revised|both) from\b", clause, maxsplit=1)[0])
            if len(text_part) > 400:
                continue
            if any(int(y) > fy for y in _OTHER_YEAR.findall(text_part)):
                continue  # "we expect comp to normalize to a range of 4% to 6% in 2025"
            if any(int(y) > fy for y in re.findall(r"(?<![-\d])(20\d\d)\b", text_part)):
                continue  # "our 2028 operating margin guidance" while the sentence's year is this one
            for item, unit, pattern, exclude in CALL_ITEMS:
                found = _call_figure(text_part, item, pattern, unit, exclude)
                if found is None:
                    continue
                items, rng = found
                for it in items:
                    row = guidance_row(pub, it, fy, rng, unit, clause.strip()[:300]) | {"filed": day}
                    if event:  # an investor day's transcript: its targets, like the day's release
                        row["form"] = "investor_update"
                    rows.append(row)
    # The same target said twice in one call: keep the first statement.
    seen, out = set(), []
    for r in rows:
        if (r["item"], r["fy"]) not in seen:
            seen.add((r["item"], r["fy"]))
            out.append(r)
    return out, []
