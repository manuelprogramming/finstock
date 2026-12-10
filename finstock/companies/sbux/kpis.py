"""Starbucks figures read from documents: the 10-K's employee count, and the store data and comparable sales from the
quarterly earnings release (8-K item 2.02, exhibit 99.1).
"""

from __future__ import annotations

import re
from datetime import datetime

from ...models import Publication
from ...parse.guidance import paragraphs
from ...parse.kpis import kpi_row
from ...parse.tables import tables

_DATE = r"((?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4})"
_N = r"([\d,]{5,9})"
_WORLDWIDE = re.compile(
    rf"(?:As of {_DATE}, (?:Starbucks|the Company) employed approximately {_N} people(?: worldwide)?"
    rf"|(?:Starbucks|The Company) employed approximately {_N} people worldwide as of {_DATE})",
    re.IGNORECASE,
)
_COUNTRY = r"(?:U\.?S\.?|United States)"
_US = re.compile(rf"In the {_COUNTRY}, Starbucks employed approximately {_N} people", re.IGNORECASE)
_OUTSIDE = re.compile(rf"Approximately {_N} employees were employed outside (?:of )?the {_COUNTRY}", re.IGNORECASE)


def _iso(day: str) -> str:
    return datetime.strptime(day, "%B %d, %Y").date().isoformat()


def employees(pub: Publication, content: bytes, fye_month: int = 9) -> list[dict]:
    """People employed at the fiscal year end, worldwide and split U.S. / outside the U.S., from Item 1 of the 10-K
    ("As of September 28, 2025, Starbucks employed approximately 381,000 people worldwide. In the U.S., Starbucks
    employed approximately 223,000 people, ... Approximately 158,000 employees were employed outside of the U.S.").
    Unlike McDonald's, most of them work in company-operated stores: Starbucks licenses rather than franchises."""
    for text in paragraphs(content):
        m = _WORLDWIDE.search(text)
        if not m:
            continue
        day, total = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        end = _iso(day)
        note = m.group(0)[:300]
        rows = [
            kpi_row(
                pub,
                "employees",
                "total",
                float(total.replace(",", "")),
                "count",
                end,
                None,
                "10-K text",
                fye_month,
                note,
            )
        ]
        rest = text[m.end() :]
        for segment, pattern in (("us", _US), ("outside_us", _OUTSIDE)):
            if found := pattern.search(rest):
                value = float(found.group(1).replace(",", ""))
                rows.append(kpi_row(pub, "employees", segment, value, "count", end, None, "10-K text", fye_month, note))
        return [r for r in rows if r]
    return []


# --- The quarterly earnings release (8-K exhibit 99.1) ---------------------------------------------------------------

_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_DAY = re.compile(
    rf"(?<![A-Za-z])({_MONTHS})[a-z]*\.? ?(\d{{1,2}}), ?(\d{{4}})"  # Sep 28, 2025 / January 1,2012 / Sept 30,
    rf"|(?<!\d)(\d{{1,2}})-({_MONTHS})-(\d\d)(?!\d)"  # 27-Dec-09
)
# Period words in a table header, in column order -> months covered.
_SPAN = re.compile(
    r"(quarter|(?:13|14)[- ]weeks?|(?:26|27)[- ]weeks?|two quarters|six months|(?:39|40)[- ]weeks?|three quarters"
    r"|nine months|(?:52|53)[- ]weeks?|year|1[67][- ]weeks?|3[01][- ]weeks?|4[34][- ]weeks?)",
    re.IGNORECASE,
)

# Segment names in the releases -> segment keys (those of the plugin's XBRL segments where they match).
SEGMENT_NAMES = (
    (r"consolidated|total company|total", "total"),
    (r"north america", "north_america"),
    (r"americas", "americas"),
    (r"u\.?s\.?|united states", "us"),
    (r"china ?/ ?asia pacific|cap", "cap"),
    (r"china", "china"),
    (r"emea", "emea"),
    (r"international", "international"),
    (r"siren retail", "siren_retail"),
    (r"teavana", "teavana"),
    (r"channel development", "channel_development"),
    (r"all other segments|other", "other"),
    (r"corporate and other", "corporate"),
)

SEGMENT_LABELS = {
    "total": "Total company",
    "north_america": "North America",
    "americas": "Americas",
    "us": "U.S.",
    "cap": "China/Asia Pacific",
    "china": "China",
    "emea": "EMEA",
    "international": "International",
    "siren_retail": "Siren Retail",
    "teavana": "Teavana",
    "other": "All other segments",
    "corporate": "Corporate and other",
}

KPI_LABELS = {
    "employees": "Employees (10-K, fiscal year end)",
    "comparable_sales": "Change in comparable store sales (company-operated stores open 13 months or longer)",
    "comparable_transactions": "Change in comparable transactions",
    "comparable_ticket": "Change in comparable average ticket",
    "stores": "Stores open at period end",
    "stores_company_operated": "Company-operated stores open at period end",
    "stores_licensed": "Licensed stores open at period end",
    "stores_net_opened": "Net stores opened/(closed) and transferred during the period",
    "stores_net_opened_company_operated": "Net company-operated stores opened/(closed) and transferred",
    "stores_net_opened_licensed": "Net licensed stores opened/(closed) and transferred",
}


def segment_of(name: str) -> str | None:
    name = re.sub(r"\([\d,\s]+\)|\s+", " ", name).strip(" :").lower()
    name = re.sub(r"^total\s+(?=\S)", "", name) if name not in ("total", "total company") else name
    for pattern, key in SEGMENT_NAMES:
        if re.fullmatch(pattern, name):
            return key
    return None


def _date(text: str) -> str | None:
    if not (m := _DAY.search(text)):
        return None
    if m.group(1):
        month, day, year = m.group(1), int(m.group(2)), int(m.group(3))
    else:
        day, month, year = int(m.group(4)), m.group(5), 2000 + int(m.group(6))
    return datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y").date().isoformat()


def _months(word: str) -> int | None:
    word = word.lower()
    if word.startswith(("quarter", "13", "14")):
        return 3
    if word.startswith(("26", "27", "two", "six")):
        return 6
    if word.startswith(("39", "40", "three", "nine")):
        return 9
    if word.startswith(("52", "53", "year")):
        return 12
    return None  # 17, 30, 43 weeks: the 2006 monthly sales releases run to a calendar month end


def _spans(text: str) -> list[int | None]:
    return [_months(m.group(1)) for m in _SPAN.finditer(text)]


def _pct(value: float | None) -> float | None:
    return None if value is None else round(value / 100, 6)


def _is_pdf(content: bytes) -> bool:
    return content.lstrip()[:5] == b"%PDF-"


def release(pub: Publication, content: bytes, fye_month: int = 9) -> tuple[list[dict], list[str]]:
    """Comparable sales (with transactions and ticket) by segment, and the store data table, from one release."""
    if _is_pdf(content):
        return [], []  # the IR site's PDF copies of the releases filed on EDGAR

    found = tables(content)
    end = fiscal_end(pub, " ".join(paragraphs(content)))
    rows: list[dict | None] = []
    for table in found:
        rows += _comparable(pub, table, fye_month)
        rows += _store_data(pub, table, fye_month, end)
    rows = [r for r in rows if r]
    # Prose fills only what the tables of this release do not give.
    have = {(r["kpi"], r["segment"], r["months"]) for r in rows}
    rows += [r for r in prose_comparable(pub, content, fye_month) if (r["kpi"], r["segment"], r["months"]) not in have]
    return rows, []


_COMPS = re.compile(r"comparable (?:store|coffeehouse) sales", re.IGNORECASE)
_RESULTS = re.compile(r"(Segment Results|Supplemental Data)(?: \(\d\))?\s*$")
_SUMMARY = re.compile(r"(Summary|Financial Results)\s*$")


def _comparable(pub: Publication, table, fye_month: int) -> list[dict | None]:  # noqa: ANN001 - parse.tables.Table
    text = table.text
    if not _COMPS.search(text) or text.lstrip().startswith(("•", "¡")):
        return []
    context = table.context.rstrip(" -0123456789")
    spans = [s for s in _spans(" ".join(r.text for r in table.rows[:3])) if s]
    months = spans[0] if spans else None
    end = _date(" ".join(r.text for r in table.rows[:4]))
    if not months or not end:
        return []
    out: list[dict | None] = []

    def add(kpi: str, segment: str, value: float | None, note: str) -> None:
        out.append(kpi_row(pub, kpi, segment, _pct(value), "pure", end, months, "comparable_sales", fye_month, note))

    header = next((r for r in table.rows if _COMPS.search(r.text) and not r.values), None)
    if header is not None and "|" in header.text:
        # 2011-2018 summary: one row per segment, columns comparable sales | transactions | ticket.
        columns = [c.strip().lower() for c in header.text.split("|")][1:]  # the first column holds the segment
        kpis = [
            "comparable_sales"
            if _COMPS.search(c) or "growth" in c
            else "comparable_transactions"
            if "transaction" in c.replace(" ", "")
            else "comparable_ticket"
            if "ticket" in c
            else None
            for c in columns
        ]
        for row in table.rows:
            if (segment := segment_of(row.label)) and row.values:
                for kpi, value in zip(kpis, row.values, strict=False):
                    if kpi:
                        add(kpi, segment, value, row.text[:200])
        return out

    # Segment results and supplemental data: one table per segment, current period in the first column.
    if m := _RESULTS.search(context):
        # The heading ends the context: "... Q4 North America Segment Results"; take the longest name that matches.
        words = context[: m.start()].split()[-4:]
        segment = next((seg for i in range(len(words)) if (seg := segment_of(" ".join(words[i:])))), None)
    elif _SUMMARY.search(context):
        segment = "total"
    else:
        return []
    if segment is None:
        return []
    for row in table.rows:
        if not row.values:
            continue
        label = row.label.lower()
        if _COMPS.search(label):
            add("comparable_sales", segment, row.values[0], row.text[:200])
        elif re.search(r"change in transactions|comparable transactions", label):
            add("comparable_transactions", segment, row.values[0], row.text[:200])
        elif re.search(r"change in (?:average )?ticket|comparable ticket", label):
            add("comparable_ticket", segment, row.values[0], row.text[:200])
    return out


_STORE_TABLE = re.compile(r"(?:store|coffeehouse) data|(?:stores|coffeehouses) open as of", re.IGNORECASE)


def _near(day: str, period_end: str | None, days: int = 8) -> bool:
    if not period_end:
        return True
    return abs((datetime.fromisoformat(day) - datetime.fromisoformat(period_end)).days) <= days


def _store_data(pub: Publication, table, fye_month: int, release_end: str | None) -> list[dict | None]:  # noqa: ANN001
    """ "Store Data": net stores opened/(closed) and transferred in the quarter (and year to date), and stores open at
    the period end, by segment and by company-operated / licensed. From fiscal 2026 they are "coffeehouses".
    The tables of the 2006 monthly sales releases (17, 30 or 43 weeks, no prior-year column) are left out."""
    if not _STORE_TABLE.search(table.context[-200:] + " " + table.text[:400]):
        return []
    first = next((i for i, r in enumerate(table.rows) if segment_of(r.label) and not r.values), None)
    if first is None:
        return []
    header = " ".join(r.text for r in table.rows[:first])
    end = _date(header)
    if not end or not _near(end, pub.period_end):
        end = release_end  # the date is split over two header rows ("April 3, | March 28," / "2005 | 2004")
    columns = re.split(r"opened", header, maxsplit=1)[-1]  # not the heading ("Fiscal Fourth Quarter 2011 Store Data")
    spans = _spans(re.split(r"(?:stores|coffeehouses) open as of", columns, flags=re.I)[0])
    if not end or not spans or None in spans:
        return []
    pairs = max(0, (max(len(r.values) for r in table.rows[first:]) - 2) // 2)
    if len(spans) == 2 * pairs:
        spans = spans[::2]  # "14 Weeks Ended | 13 Weeks Ended | 53 Weeks Ended | 52 Weeks Ended": one per pair
    out: list[dict | None] = []
    section = None
    for row in table.rows[first:]:
        label = re.sub(r"\s*\([\d,\s]+\)", " ", row.label).strip()
        if not row.values:
            if label and not label.startswith("("):
                section = segment_of(label) or section
            continue
        low = label.lower()
        if low.startswith("company-operated"):
            kind = "_company_operated"
        elif low.startswith("licensed"):
            kind = "_licensed"
        elif label == "" or low.startswith("total"):
            kind = ""
            if low.startswith("total") and (named := segment_of(label)) not in (None, "total"):
                section = named
            elif low in ("total", "total company"):
                section = "total"
        elif named := segment_of(label):
            kind, section = "", named  # a segment shown on one line (Siren Retail)
        else:
            continue
        if section is None or len(row.values) < 2:
            continue
        values = list(row.values)
        note = row.text[:200]
        out.append(
            kpi_row(pub, f"stores{kind}", section, values[-2], "count", end, None, "store_data", fye_month, note)
        )
        flows = values[:-2][::2]  # current-period column of each pair
        for months, value in zip(spans, flows, strict=False):
            if months:
                out.append(
                    kpi_row(
                        pub,
                        f"stores_net_opened{kind}",
                        section,
                        value,
                        "count",
                        end,
                        months,
                        "store_data",
                        fye_month,
                        note,
                    )
                )
    return out


# --- Comparable sales stated in prose (releases before fiscal 2010; the global figure from fiscal 2019) -------------

_WORDS = {
    w: i
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ]
    )
}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
_PCT = rf"(?:negative |positive )?{_NUM}(?: |-)?(?:percent|%)"
_UP = r"increased|increase|grew|growth|rose|rise|up|were up|improved"
_DOWN = r"declined|decline|decreased|decrease|contracted|down|were down|negative"
_CS = r"comparable (?:store|coffeehouse) sales"
_PROSE = (
    re.compile(rf"{_CS} (?:growth|increase|decline|decrease) of {_PCT}", re.IGNORECASE),
    re.compile(rf"{_CS} (?:{_UP}|{_DOWN})(?: by)? {_PCT}", re.IGNORECASE),
    re.compile(rf"(?:a |an )?{_PCT} (?:{_UP}|{_DOWN}) in (?:the )?(?:[\w./-]+ ){{0,3}}?{_CS}", re.IGNORECASE),
    re.compile(rf"{_CS} of {_PCT}", re.IGNORECASE),
)
_PART = re.compile(
    rf"{_PCT} (?:({_UP})|({_DOWN})|rise) in (?:the |comparable )?"
    r"(average value per transaction|average ticket|ticket|number of (?:customer )?transactions|transactions"
    r"|comparable transactions|traffic)",
    re.IGNORECASE,
)
_NOT_ACTUAL = re.compile(
    r"\bexpects?\b|expecting|expectation|target|assum|range of|guidance|outlook|anticipat|forward-looking"
    r"|will |would |mid-single|low-single",
    re.IGNORECASE,
)
_MONTH_NAME = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December)\b"
)
_FULL_YEAR = re.compile(
    r"full[- ](?:fiscal )?year|fiscal year|for the year|12-month period|\b5[23] weeks|^(?:For |In )?fiscal 20\d\d\b",
    re.IGNORECASE,
)
# A single month or week ("through the month of March", "in the last week of March"), not the quarter.
_ONE_MONTH = re.compile(r"\b(?:month|week) of\b|\bfor the (?:month|week)\b|\bweekly\b", re.IGNORECASE)
_ODD_WEEKS = re.compile(r"\b(?!1[34] |5[23] )\d\d weeks", re.IGNORECASE)  # 17 / 30 / 43 weeks: monthly releases
_QUARTER = re.compile(r"quarter|13 weeks|14 weeks|q[1-4]\b|\bq[1-4]\d\d", re.IGNORECASE)
_SEGMENT_WORDS = (
    (re.compile(r"\b(?:global|consolidated)\b", re.IGNORECASE), "total"),
    (re.compile(r"\bnorth america\b", re.IGNORECASE), "north_america"),
    (re.compile(r"\bamericas\b", re.IGNORECASE), "americas"),
    (re.compile(r"\bU\.S\.(?! dollar)|\bUnited States\b(?! dollar)|\bUS\b"), "us"),
    (re.compile(r"\bchina ?/ ?asia pacific\b|\bCAP\b", re.IGNORECASE), "cap"),
    (re.compile(r"\bchina\b", re.IGNORECASE), "china"),
    (re.compile(r"\bEMEA\b"), "emea"),
    (re.compile(r"\binternational\b", re.IGNORECASE), "international"),
)


def _value(word: str) -> float:
    return float(_WORDS.get(word.lower(), word) if word.lower() in _WORDS else word)


def _signed(match: re.Match, text: str) -> float:
    value = _value(next(g for g in match.groups() if g))
    return -value if re.search(rf"\b(?:{_DOWN})\b", text, re.IGNORECASE) else value


def _segment_in(text: str) -> str | None:
    hits = [(m.start(), key) for pattern, key in _SEGMENT_WORDS if (m := pattern.search(text))]
    return min(hits)[1] if hits else None


def fiscal_end(pub: Publication, text: str) -> str | None:
    """The fiscal period end the release reports on: the date named in its text closest to the manifest's month end
    (Starbucks' quarters end on a Sunday, up to a week either side of the calendar month end)."""
    if not pub.period_end:
        return None
    target = datetime.fromisoformat(pub.period_end)
    best = None
    for m in _DAY.finditer(text):
        day = _date(m.group(0))
        if day and abs((datetime.fromisoformat(day) - target).days) <= 8:
            if best is None or abs((datetime.fromisoformat(day) - target).days) < best[0]:
                best = (abs((datetime.fromisoformat(day) - target).days), day)
    return best[1] if best else None


def prose_comparable(pub: Publication, content: bytes, fye_month: int = 9) -> list[dict]:
    """Comparable sales and their transaction / ticket split stated in sentences: before fiscal 2010 the releases had
    no comparable-sales table ("comparable store sales growth of eight percent for the quarter. The increase ... was
    due to a four percent increase in the average value per transaction and a four percent increase in the number of
    customer transactions"), and from fiscal 2019 the global figure is only in the highlights ("Global comparable
    store sales increased 4%, driven by a 3% increase in average ticket"). The segment is the one the sentence or its
    paragraph names; the period is the quarter unless the sentence or paragraph speaks of the fiscal year. Targets
    and monthly figures are left out."""
    texts = paragraphs(content)
    end = fiscal_end(pub, " ".join(texts))
    if not end:
        return []
    rows: dict[tuple[str, str, int], dict] = {}
    year_section = False
    for para in texts:
        if re.match(
            r"^(?:Q[1-4] |Fourth Quarter |First Quarter |Second Quarter |Third Quarter ).{0,60}Highlights", para
        ):
            year_section = False
        if re.match(
            r"^(?:Fiscal (?:Year )?20\d\d )?Full[- ]Year.{0,60}(?:Highlights|Results)|^Fiscal 20\d\d Highlights", para
        ):
            year_section = True
        sentences = re.split(r"(?<=[a-z0-9%)])[.;]\s+(?=[A-Z(])", para)
        para_segment = _segment_in(para[:60])
        for i, sentence in enumerate(sentences):
            if _NOT_ACTUAL.search(sentence) or _MONTH_NAME.match(sentence.strip()) or len(sentence) < 25:
                continue
            if _ODD_WEEKS.search(sentence) or _ONE_MONTH.search(sentence):
                continue
            match = next((m for p in _PROSE if (m := p.search(sentence))), None)
            if not match:
                continue
            before = sentence[: match.start()]
            segment = (
                _segment_in(before[-40:] + match.group(0))
                or _segment_in(sentence.strip()[:40])
                or para_segment
                or ("total" if re.search(r"company-operated retail revenues|consolidated", para[:120], re.I) else None)
            )
            if segment is None:
                continue
            scope = sentence if (_FULL_YEAR.search(sentence) or _QUARTER.search(sentence)) else para
            months = 12 if (year_section or (_FULL_YEAR.search(scope) and not _QUARTER.search(scope))) else 3
            if months == 3 and not (_QUARTER.search(scope) or re.search(r"Highlights", para[:80])):
                if not re.search(r"\bglobal\b", sentence, re.I):
                    continue  # neither a quarter nor the year is named
            note = sentence.strip()[:300]
            key = ("comparable_sales", segment, months)
            if key in rows:
                continue  # the first statement in the release is the headline figure
            rows[key] = kpi_row(
                pub,
                "comparable_sales",
                segment,
                _signed(match, before[-30:] + match.group(0)) / 100,
                "pure",
                end,
                months,
                "comparable_sales (text)",
                fye_month,
                note,
            )
            rest = sentence[match.end() :] + " " + (sentences[i + 1] if i + 1 < len(sentences) else "")
            for part in _PART.finditer(rest):
                what = part.group(4).lower()
                kpi = "comparable_ticket" if ("ticket" in what or "value" in what) else "comparable_transactions"
                value = _value(part.group(1)) * (-1 if part.group(3) else 1) / 100
                if (kpi, segment, months) not in rows:
                    rows[(kpi, segment, months)] = kpi_row(
                        pub, kpi, segment, value, "pure", end, months, "comparable_sales (text)", fye_month, note
                    )
    return [r for r in rows.values() if r]
