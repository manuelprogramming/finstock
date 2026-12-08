"""McDonald's operating KPIs from the quarterly supplemental information (8-K item 2.02, exhibit 99.2).

The supplement has carried the same tables for years, each under a heading:

- COMPARABLE SALES: % change by segment for the quarter and year-to-date, this year and last. Some fourth-quarter
  reports add comparable guest counts for the year; until 2015 a column for the last month comes first.
- SYSTEMWIDE SALES: % change by segment, quarter and year-to-date, reported and in constant currency.
- FRANCHISED SALES: $ millions by segment and by ownership type, quarter and year-to-date, this year and last.
- SYSTEMWIDE RESTAURANTS (BY TYPE): restaurant counts at the period end by segment and country, and by ownership
  type, this year and last.

Which columns a table has is read from its header ("Quarters Ended | Years Ended"), not assumed. Segments changed
in mid-2015 (from U.S., Europe, APMEA, Other Countries & Corporate to U.S., International Lead Markets, High Growth
Markets, Foundational Markets & Corporate) and again in 2019 (U.S., International Operated Markets, International
Developmental Licensed Markets & Corporate). Each keeps its own key, so old and new segments never mix; "total" is
the whole company.
"""

from __future__ import annotations

import re

from ...models import Publication
from ...parse.kpis import kpi_row, year_before
from ...parse.tables import Row, Table, tables

SECTIONS = (  # heading in the text above a table -> section; the heading closest to the table wins
    ("restaurants_by_type", r"SYSTEMWIDE RESTAURANTS BY TYPE"),
    ("restaurants", r"SYSTEMWIDE RESTAURANTS(?! BY TYPE)"),
    ("franchised_sales", r"FRANCHISED SALES"),
    ("systemwide_sales", r"SYSTEMWIDE SALES"),
    ("comparable_sales", r"COMPARABLE SALES|Comparable sales are driven"),
)
SEGMENTS = (
    ("us", r"u\.\s?s\."),
    ("iom", r"international operated markets"),
    ("idl", r"international developmental licensed markets(?: (?:&|and) corporate)?"),
    ("ilm", r"international lead markets"),
    ("hgm", r"high growth markets"),
    ("fm", r"foundational markets(?: (?:&|and) corporate)?"),
    ("europe", r"europe"),  # segments until mid-2015
    ("apmea", r"apmea|asia/pacific, middle east (?:and|&) africa"),
    ("occ", r"other countries (?:&|and) corporate"),
    ("total", r"systemwide(?: restaurants)?|company|comparable sales|"),  # "Total", "Total Company", "Total Systemwide"
)
SEGMENT_LABELS = {  # also the display order
    "us": "U.S.",
    "iom": "International Operated Markets",
    "idl": "International Developmental Licensed Markets",
    "ilm": "International Lead Markets",
    "hgm": "High Growth Markets",
    "fm": "Foundational Markets & Corporate",
    "europe": "Europe",
    "apmea": "Asia/Pacific, Middle East & Africa",
    "occ": "Other Countries & Corporate",
    "total": "Total",
}
OWNERSHIP = (
    ("conventional_franchised", r"conventional franchised"),
    ("developmental_licensed", r"developmental licensed"),
    ("foreign_affiliated", r"(?:foreign )?affiliated"),  # "Affiliated" until 2010
    ("franchised", r"total franchised"),
    ("company_operated", r"company[- ](?:owned and )?operated"),
)
KPI_LABELS = {  # also the display order
    "comparable_sales": "Comparable sales growth",
    "comparable_guest_counts": "Comparable guest counts growth",
    "systemwide_sales_growth": "Systemwide sales growth",
    "systemwide_sales_growth_cc": "Systemwide sales growth (constant currency)",
    "franchised_sales": "Franchised sales",
    **{f"franchised_sales_{key}": f"Franchised sales ({key.replace('_', ' ')})" for key, _ in OWNERSHIP},
    "restaurants": "Restaurants",
    **{f"restaurants_{key}": f"Restaurants ({key.replace('_', ' ')})" for key, _ in OWNERSHIP},
    "countries": "Countries",
}
_PERIOD = re.compile(
    r"(quarters?|(?:two|three|six|nine|twelve)\s*months?|years?|months?)\s*ended", re.IGNORECASE
)  # filings vary the spelling: "SixMonths EndedJune 30", "Six Month Ended"
_MONTH_COUNTS = {"two": 2, "three": 3, "six": 6, "nine": 9, "twelve": 12}


def section(table: Table) -> str | None:
    best: tuple[int, str] | None = None
    for name, pattern in SECTIONS:
        for m in re.finditer(pattern, table.context):
            if best is None or m.start() > best[0]:
                best = (m.start(), name)
    return best[1] if best else None


def segment(label: str) -> str | None:
    text = re.sub(r"^total\s*", "", label.strip().lower())
    for key, pattern in SEGMENTS:
        if re.fullmatch(pattern, text):
            return key
    return None


def ownership(label: str) -> str | None:
    text = label.strip().lower()
    for key, pattern in OWNERSHIP:
        if re.fullmatch(pattern, text):
            return key
    return None


def _months(text: str) -> int | None:
    """Length of the first period named in ``text``: 3 for "Quarter Ended", 6 for "Six Months Ended", 1 for a
    single month ("Month Ended", "Months Ended December 31")."""
    m = _PERIOD.search(text)
    if not m:
        return None
    word = m.group(1).lower()
    if word.startswith("quarter"):
        return 3
    if word.startswith("year"):
        return 12
    count = re.match(r"(two|three|six|nine|twelve)", word)
    return _MONTH_COUNTS[count.group(1)] if count else 1


def _header(table: Table) -> str:
    """Text of the rows before the first data row."""
    out = []
    for row in table.rows:
        if row.label and segment(row.label) is not None and row.values:
            break
        out.append(row.text)
    return " ".join(out)


def _body(table: Table) -> list[Row]:
    """The data rows under the header, up to the next period heading (older reports put the systemwide sales
    table in the same HTML table as comparable sales)."""
    rows, started = [], False
    for row in table.rows:
        is_data = bool(row.label) and segment(row.label) is not None and bool(row.values)
        if started and not is_data and _PERIOD.search(row.text):
            break
        started = started or is_data
        if started:
            rows.append(row)
    return rows


class _Reader:
    def __init__(self, pub: Publication, fye_month: int) -> None:
        self.pub = pub
        self.fye = fye_month
        self.end = pub.period_end or ""
        self.prior_end = year_before(self.end)
        self.ytd_months = (int(self.end[5:7]) - fye_month - 1) % 12 + 1  # months into the fiscal year
        self.rows: list[dict | None] = []
        self.skipped: list[str] = []

    def add(
        self,
        kpi: str,
        seg: str,
        value: float | None,
        unit: str,
        months: int | None,
        table: str,
        prior: bool = False,
        scale: float = 1.0,
    ) -> None:
        if value is None:
            return
        end = self.prior_end if prior else self.end
        note = "comparison column (prior year)" if prior else ""
        value = round(value * scale, 6 if scale < 1 else 0)  # 2.8 * 0.01 is 0.027999...
        self.rows.append(kpi_row(self.pub, kpi, seg, value, unit, end, months, table, self.fye, note))

    def _pairs(self, table: Table, values: tuple[float | None, ...]) -> list[tuple[int, float | None, float | None]]:
        """(months, first, second) for each pair of value columns, from the header ("Quarters Ended | Years Ended").

        Usually each period heading spans two columns (this year and last, or reported and constant currency).
        Columns for one or two months (reported until 2015 and in 2020) come first and vary in number, so the
        pairs are taken from the right. Some reports instead give every column its own heading with its year
        ("Quarter ended March 31, 2020 | Quarter ended March 31, 2019"); their columns are matched by year.
        """
        header = _header(table)
        found = list(_PERIOD.finditer(header))
        if len(found) == len(values):
            columns: dict[int, dict[str, float | None]] = {}
            for n, m in enumerate(found):
                after = header[m.end() : found[n + 1].start() if n + 1 < len(found) else len(header)]
                year = re.search(r"\b(?:19|20)\d\d\b", after)
                months = _months(m.group(0)) or 0
                if year and months >= 3:
                    columns.setdefault(months, {})[year.group(0)] = values[n]
            if columns:
                this, last = self.end[:4], self.prior_end[:4]
                return [(months, cols.get(this), cols.get(last)) for months, cols in columns.items()]
        groups = [mo for mo in (_months(m.group(0)) for m in found) if mo is not None and mo >= 3]
        groups = groups[: len(values) // 2]
        tail = values[len(values) - 2 * len(groups) :]
        return [(months, tail[2 * n], tail[2 * n + 1]) for n, months in enumerate(groups)]

    def comparable_sales(self, table: Table) -> None:
        guest = re.search(r"guest\s*count", _header(table), re.IGNORECASE) is not None
        for row in _body(table):
            seg = segment(row.label) if row.label else None
            if seg is None or len(row.values) < 2:
                continue
            pairs = self._pairs(table, row.values)
            for n, (months, cur, prior) in enumerate(pairs):
                kpi = "comparable_guest_counts" if guest and n == len(pairs) - 1 else "comparable_sales"
                self.add(kpi, seg, cur, "pure", months, "comparable_sales", scale=0.01)
                self.add(kpi, seg, prior, "pure", months, "comparable_sales", True, 0.01)

    def systemwide_sales(self, table: Table) -> None:
        for row in _body(table):
            seg = segment(row.label) if row.label else None
            if seg is None or len(row.values) < 2:
                continue
            for months, reported, constant in self._pairs(table, row.values):
                self.add("systemwide_sales_growth", seg, reported, "pure", months, "systemwide_sales", scale=0.01)
                self.add("systemwide_sales_growth_cc", seg, constant, "pure", months, "systemwide_sales", scale=0.01)

    def franchised_sales(self, table: Table) -> None:
        months, by_type = None, False
        for row in table.rows:
            if _PERIOD.search(row.text):
                months, by_type = _months(row.text), False
                continue
            if row.label.lower().startswith("ownership type"):
                by_type = True
                continue
            if months is None or len(row.values) < 2:
                continue
            if by_type:
                kind = ownership(row.label)
                kpi, seg = (f"franchised_sales_{kind}", "total") if kind else ("franchised_sales", segment(row.label))
            else:
                kpi, seg = "franchised_sales", segment(row.label)
            if seg is None:
                continue
            self.add(kpi, seg, row.values[0], "usd", months, "franchised_sales", scale=1e6)
            self.add(kpi, seg, row.values[1], "usd", months, "franchised_sales", True, 1e6)

    def restaurants(self, table: Table, by_type: bool) -> None:
        group: str | None = None
        name = "restaurants_by_type" if by_type else "restaurants"
        for row in table.rows:
            label = row.label
            if not label or _PERIOD.search(row.text) or label.lower().startswith("at "):
                continue
            seg = segment(label)
            if not row.values:  # a group heading: "International Operated Markets", "Systemwide"
                group = seg
                continue
            if len(row.values) < 2:
                continue
            if label.lower() == "countries":
                kpi, key = "countries", "total"
            elif by_type:
                kind = ownership(label)
                if kind:
                    kpi, key = f"restaurants_{kind}", group
                elif seg is not None:
                    kpi, key = "restaurants", seg
                else:
                    continue
            elif seg is not None and (label.lower().startswith("total") or group is None or seg == "total"):
                kpi, key = "restaurants", seg
            elif group is not None and label.lower() != "other":  # "Other" changes with the countries listed
                kpi, key = "restaurants", f"{group}/{label}"
            else:
                continue
            if key is None:
                continue
            self.add(kpi, key, row.values[0], "count", None, name)
            self.add(kpi, key, row.values[1], "count", None, name, True)


# Reports before this use other table layouts (Latin America and Canada segments, other ownership types) that
# these readers do not handle; their parts no longer add up to their totals.
FIRST_PERIOD = "2010-01-01"


def extract(pub: Publication, content: bytes, fye_month: int = 12) -> tuple[list[dict], list[str]]:
    """KPI rows from one supplement, and notes on tables that could not be read."""
    if (pub.period_end or "") < FIRST_PERIOD:
        return [], []
    reader = _Reader(pub, fye_month)
    year = reader.end[:4]
    done: set[str] = set()
    for table in tables(content):
        name = section(table)
        # Only the first table under a heading: some reports add a breakdown by quarter below the main one.
        if name is None or name in done:
            continue
        done.add(name)
        years = set(re.findall(r"\b(?:19|20)\d\d\b", _header(table)))
        if years and year not in years:  # some Q1 tables give no year at all
            reader.skipped.append(f"{pub.url}: {name} table does not cover {year}")
            continue
        if name == "comparable_sales":
            reader.comparable_sales(table)
        elif name == "systemwide_sales":
            reader.systemwide_sales(table)
        elif name == "franchised_sales":
            reader.franchised_sales(table)
        else:
            reader.restaurants(table, by_type=name == "restaurants_by_type")
    return [r for r in reader.rows if r is not None], reader.skipped
