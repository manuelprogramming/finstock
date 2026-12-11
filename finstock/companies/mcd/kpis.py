"""McDonald's operating KPIs from the quarterly supplemental information (8-K item 2.02, exhibit 99.2).

The supplement has carried the same tables for years, each under a heading:

- COMPARABLE SALES: % change by segment for the quarter and year-to-date, this year and last. Some fourth-quarter
  reports add comparable guest counts for the year; until 2015 a column for the last month comes first.
- SYSTEMWIDE SALES: % change by segment, quarter and year-to-date, reported and in constant currency.
- FRANCHISED SALES: $ millions by segment and by ownership type, quarter and year-to-date, this year and last.
- SYSTEMWIDE RESTAURANTS (BY TYPE): restaurant counts at the period end by segment and country, and by ownership
  type, this year and last.

and the segment results behind the statements, in $ millions by segment, this year and last, with the % change
excluding currency translation (a table for the quarter, followed by one without a heading for the year-to-date):

- REVENUES: company-operated sales, franchised revenues and their total (from 2018 other revenues apart).
- (FRANCHISED AND COMPANY-OPERATED) RESTAURANT MARGINS: franchised and company-operated margins, until 2019 also
  as a percent of the revenues they come from.
- SELLING, GENERAL & ADMINISTRATIVE EXPENSES (some reports) and OPERATING INCOME (& OPERATING MARGIN).
- IMPACT OF FOREIGN CURRENCY TRANSLATION: what currency movements added to revenues, margins, operating income,
  net income and EPS (whole company).
- COMPANY-OPERATED RESTAURANT EXPENSES AND MARGINS AS A PERCENT OF SALES (until 2019): food & paper, payroll and
  occupancy costs as a share of company-operated sales.

Which columns a table has is read from its header ("Quarters Ended | Years Ended"), not assumed. Segments changed
in mid-2015 (from U.S., Europe, APMEA, Other Countries & Corporate to U.S., International Lead Markets, High Growth
Markets, Foundational Markets & Corporate) and again in 2019 (U.S., International Operated Markets, International
Developmental Licensed Markets & Corporate). Each keeps its own key, so old and new segments never mix; "total" is
the whole company.
"""

from __future__ import annotations

import calendar
import re

from ...models import Publication
from ...parse.kpis import kpi_row, year_before
from ...parse.tables import Row, Table, tables
from ...parse.text import paragraphs

SECTIONS = (  # heading in the text above a table -> section; the heading closest to the table wins
    # Tables read by no reader; named so that they are not taken for the continuation of the table above.
    ("ignored", r"RECONCILIATION|OTHER OPERATING \(INCOME\) EXPENSE|NONOPERATING \(INCOME\) EXPENSE"),
    ("currency", r"IMPACT OF FOREIGN CURRENCY TRANSLATION"),
    ("revenues", r"REVENUES Dollars"),
    ("restaurant_margins", r"RESTAURANT MARGINS Dollars"),
    ("cost_ratios", r"RESTAURANT EXPENSES AND MARGINS AS A PERCENT OF SALES"),
    ("sga", r"SELLING, GENERAL & ADMINISTRATIVE EXPENSES|Selling, General & Administrative Expenses$"),
    ("operating_income", r"OPERATING INCOME(?: & OPERATING MARGIN)? Dollars"),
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
    # "Total", "Total Company", "Total Systemwide"; "McDonald's Restaurants" in the 2007 comparable sales table
    ("total", r"systemwide(?: restaurants)?|company|comparable sales|mcdonald.s restaurants|"),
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
    "units": "Units (restaurants)",
    **{f"units_{key}": f"Units (restaurants), {key.replace('_', ' ')}" for key, _ in OWNERSHIP},
    "countries": "Countries",
    "units_opened": "Units (restaurants) opened",
    "units_closed": "Units (restaurants) closed",
    "employees": "Employees (Company and Company-operated restaurants)",
    "revenue": "Revenues",
    "restaurant_revenues": "Franchised revenues + company-operated sales",
    "franchised_revenues": "Franchised revenues",
    "company_operated_sales": "Company-operated sales",
    "other_revenues": "Other revenues",
    "restaurant_margin": "Restaurant margins",
    "franchised_margin": "Franchised margins",
    "franchised_margin_pct": "Franchised margin (% of franchised revenues)",
    "company_operated_margin": "Company-operated margins",
    "company_operated_margin_pct": "Company-operated margin (% of sales)",
    "food_paper_pct": "Food & paper (% of company-operated sales)",
    "payroll_pct": "Payroll & employee benefits (% of company-operated sales)",
    "occupancy_pct": "Occupancy & other operating expenses (% of company-operated sales)",
    "sga": "Selling, general & administrative",
    "operating_income": "Operating income",
    "operating_margin": "Operating margin",
    **{
        f"{key}_growth_cc": f"{label} growth (constant currency)"
        for key, label in (
            ("revenue", "Revenues"),
            ("restaurant_revenues", "Franchised revenues + company-operated sales"),
            ("franchised_revenues", "Franchised revenues"),
            ("company_operated_sales", "Company-operated sales"),
            ("other_revenues", "Other revenues"),
            ("restaurant_margin", "Restaurant margins"),
            ("franchised_margin", "Franchised margins"),
            ("company_operated_margin", "Company-operated margins"),
            ("sga", "SG&A"),
            ("operating_income", "Operating income"),
        )
    },
    **{
        f"currency_impact_{key}": f"Currency translation impact on {label}"
        for key, label in (
            ("revenue", "revenues"),
            ("franchised_margin", "franchised margins"),
            ("company_operated_margin", "company-operated margins"),
            ("sga", "SG&A"),
            ("operating_income", "operating income"),
            ("net_income", "net income"),
            ("eps_diluted", "diluted EPS"),
        )
    },
}
# Group headings inside the segment money tables -> KPI key ("Franchised" in a margins table is franchised margins).
GROUPS = {
    "revenues": (
        (
            "restaurant_revenues",
            r"total (?:franchised revenues and company[- ](?:owned and )?operated sales"
            r"|company[- ](?:owned and )?operated sales and franchised revenues)",
        ),
        ("franchised_revenues", r"franchised revenues"),
        ("company_operated_sales", r"company[- ](?:owned and )?operated sales"),
        ("revenue", r"total revenues"),
    ),
    "restaurant_margins": (
        ("franchised_margin", r"franchised(?: margins)?"),
        ("company_operated_margin", r"company[- ](?:owned and )?operated(?: margins)?"),
        ("restaurant_margin", r"total restaurant margins"),
    ),
}
ONE_ROW = {  # whole-company rows without a segment
    "revenues": (("other_revenues", r"total other revenues"), ("revenue", r"total revenues")),
    "operating_income": (("operating_margin", r"operating margin"), ("operating_income", r"total operating income")),
    "sga": (("sga", r"total \(?selling, general (?:&|and) administrative expenses\)?"),),
}
CURRENCY_ROWS = (
    ("revenue", r"revenues"),
    ("franchised_margin", r"franchised margins"),
    ("company_operated_margin", r"company[- ](?:owned and )?operated margins"),
    ("sga", r"selling, general (?:&|and) administrative expenses"),
    ("operating_income", r"operating income"),
    ("net_income", r"net income"),
    ("eps_diluted", r"earnings per share\s*[-–]\s*diluted"),
)
COST_ROWS = (
    ("food_paper_pct", r"food (?:&|and) paper"),
    ("payroll_pct", r"payroll (?:&|and) employee benefits"),
    ("occupancy_pct", r"occupancy (?:&|and) other operating expenses"),
    ("company_operated_margin_pct", r"company[- ](?:owned and )?operated margins"),
)
# Sections of the segment results; each may continue in a table without a heading (the year-to-date).
RESULT_SECTIONS = {"currency", "revenues", "restaurant_margins", "cost_ratios", "sga", "operating_income"}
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


def _match(rules: tuple[tuple[str, str], ...], label: str) -> str | None:
    text = re.sub(r"\s+", " ", label.strip().lower())
    for key, pattern in rules:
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
        self.seen: set[tuple] = set()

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
        digits = 6 if scale < 1 else 4 if unit == "usd/shares" else 0
        value = round(value * scale, digits)  # 2.8 * 0.01 is 0.027999...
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
            # Until mid-2015 the table opens with the quarter's last month ("Months Ended | Quarters Ended | ..."):
            # the two values left of the pairs. The monthly sales releases skip that month.
            first = _PERIOD.search(_header(table))
            if first and _months(first.group(0)) == 1 and len(row.values) - 2 * len(pairs) == 2:
                self.add("comparable_sales", seg, row.values[0], "pure", 1, "comparable_sales", scale=0.01)
                self.add("comparable_sales", seg, row.values[1], "pure", 1, "comparable_sales", True, 0.01)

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

    def add_once(self, kpi: str, seg: str, value: float | None, unit: str, months: int, table: str, **kw) -> None:
        """Like ``add``, but a value already read from this report (a repeated table) is not added again."""
        key = (kpi, seg, months, kw.get("prior", False))
        if value is None or key in self.seen:
            return
        self.seen.add(key)
        self.add(kpi, seg, value, unit, months, table, **kw)

    def segment_results(self, table: Table, name: str) -> None:
        """Revenues, restaurant margins, SG&A or operating income by segment. Rows give this year and last, then
        the % change and the % change excluding currency translation; margin tables until 2019 start with this
        year's and last year's margin percent."""
        default = name if name in ("sga", "operating_income") else None
        months, kpi = None, default
        # Once other revenues are shown apart (2019), "Total revenues" by segment is franchised revenues plus
        # company-operated sales only; the company's total revenues follow as one row.
        other = any(_match(ONE_ROW["revenues"][:1], r.label or "") for r in table.rows)
        for row in table.rows:
            if _PERIOD.search(row.text) and not (row.label and segment(row.label)):
                months = _months(row.text)
                continue
            label = row.label or ""
            if not row.values:
                if _PERIOD.search(label) is None and not re.search(r"percent|inc\s*/\s*\(dec\)", label, re.I):
                    kpi = _match(GROUPS.get(name, ()), label) or default  # an unknown group is not read
                    kpi = "restaurant_revenues" if other and kpi == "revenue" else kpi
                continue
            if months is None or months < 3:
                continue
            whole = _match(ONE_ROW.get(name, ()), label)
            seg = None if whole else segment(label)
            if whole:
                if whole == "operating_margin":
                    self.add_once(whole, "total", row.values[0], "pure", months, name, scale=0.01)
                    if len(row.values) > 1:
                        self.add_once(whole, "total", row.values[1], "pure", months, name, prior=True, scale=0.01)
                    continue
                kpi_here, seg = whole, "total"
            elif not label.strip() or seg is None or kpi is None or len(row.values) < 2:
                continue
            else:
                kpi_here = kpi
            values = row.values
            if len(values) == 6:  # margin %, margin % last year, amount, amount last year, % change, excl. currency
                pct, values = values[:2], values[2:]
                self.add_once(f"{kpi_here}_pct", seg, pct[0], "pure", months, name, scale=0.01)
                self.add_once(f"{kpi_here}_pct", seg, pct[1], "pure", months, name, prior=True, scale=0.01)
            self.add_once(kpi_here, seg, values[0], "usd", months, name, scale=1e6)
            if len(values) > 1:
                self.add_once(kpi_here, seg, values[1], "usd", months, name, prior=True, scale=1e6)
            if len(values) == 4:
                self.add_once(f"{kpi_here}_growth_cc", seg, values[3], "pure", months, name, scale=0.01)

    def currency(self, table: Table) -> None:
        """Currency translation benefit/(cost): rows give this year, last year and the impact."""
        months = None
        for row in table.rows:
            if _PERIOD.search(row.text):
                months = _months(row.text)
                continue
            kpi = _match(CURRENCY_ROWS, row.label or "")
            if kpi is None or months is None or len(row.values) != 3:
                continue
            per_share = kpi == "eps_diluted"
            unit, scale = ("usd/shares", 1.0) if per_share else ("usd", 1e6)
            self.add_once(f"currency_impact_{kpi}", "total", row.values[2], unit, months, "currency", scale=scale)

    def cost_ratios(self, table: Table) -> None:
        """Company-operated costs as % of sales: this year and last for the quarter, then for the year-to-date."""
        for row in table.rows:
            kpi = _match(COST_ROWS, row.label or "")
            if kpi is None or len(row.values) < 2:
                continue
            for months, cur, prior in self._pairs(table, row.values):
                self.add_once(kpi, "total", cur, "pure", months, "cost_ratios", scale=0.01)
                self.add_once(kpi, "total", prior, "pure", months, "cost_ratios", prior=True, scale=0.01)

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
                    kpi, key = f"units_{kind}", group
                elif seg is not None:
                    kpi, key = "units", seg
                else:
                    continue
            elif seg is not None and (label.lower().startswith("total") or group is None or seg == "total"):
                kpi, key = "units", seg
            elif group is not None and label.lower() != "other":  # "Other" changes with the countries listed
                kpi, key = "units", f"{group}/{label}"
            else:
                continue
            if key is None:
                continue
            self.add(kpi, key, row.values[0], "count", None, name)
            self.add(kpi, key, row.values[1], "count", None, name, True)


# Reports before this use other table layouts (Latin America and Canada segments, other ownership types) that
# these readers do not handle; their parts no longer add up to their totals. From EARLY_PERIOD to FIRST_PERIOD only
# the company totals of the core KPIs are kept (EARLY_KPIS), for this report's period.
FIRST_PERIOD = "2010-01-01"
EARLY_PERIOD = "2007-01-01"
EARLY_KPIS = {"comparable_sales", "units"}


def extract(pub: Publication, content: bytes, fye_month: int = 12) -> tuple[list[dict], list[str]]:
    """KPI rows from one supplement, and notes on tables that could not be read."""
    early = (pub.period_end or "") < FIRST_PERIOD
    if (pub.period_end or "") < EARLY_PERIOD:
        return [], []
    reader = _Reader(pub, fye_month)
    year = reader.end[:4]
    done: set[str] = set()
    last: str | None = None
    for table in tables(content):
        name = section(table)
        starts_with_period = bool(table.rows) and _PERIOD.search(table.rows[0].text) is not None
        if name is None and last in RESULT_SECTIONS and starts_with_period:
            name = last  # the year-to-date table under the quarter's
        last = name
        # Only the first table under a heading: some reports add a breakdown by quarter below the main one.
        if name in (None, "ignored") or (name in done and name not in RESULT_SECTIONS):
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
        elif name == "currency":
            reader.currency(table)
        elif name == "cost_ratios":
            reader.cost_ratios(table)
        elif name in RESULT_SECTIONS:
            reader.segment_results(table, name)
        else:
            reader.restaurants(table, by_type=name == "restaurants_by_type")
    rows = [r for r in reader.rows if r is not None]
    if early:
        rows = [
            r
            for r in rows
            if r["kpi"] in EARLY_KPIS and r["segment"] == "total" and r["end"] == reader.end and not r["note"]
        ]
        return rows, []
    return rows, reader.skipped


_OPENED = re.compile(r"In (\d{4}),? (?:the Company|we) opened (.+?),? and closed (.+?)(?:\.(?:\s|$)|;)", re.IGNORECASE)
_COUNT = re.compile(r"([\d,]+) (?:traditional |satellite |new )?(?:McDonald.s )?restaurants", re.IGNORECASE)


def openings(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """Restaurants opened and closed per year from the 10-K's restaurant development text ("In 2014, the Company
    opened 1,298 traditional restaurants and 18 satellite restaurants (...), and closed 317 traditional restaurants
    and 170 satellite restaurants"). Satellites count: the outlook's openings include them (until 2014 the 10-K
    lists them apart, then as one figure). Each 10-K gives the current and the prior year."""
    rows: list[dict] = []
    seen: set[str] = set()
    for text in paragraphs(content):
        for m in _OPENED.finditer(text):
            year = m.group(1)
            if year in seen:
                continue
            opened, closed = (
                sum(int(n.replace(",", "")) for n in _COUNT.findall(re.sub(r"\([^)]*\)", "", g)))
                for g in (m.group(2), m.group(3))
            )
            if not opened:
                continue
            seen.add(year)
            end = f"{year}-{fye_month:02d}-{calendar.monthrange(int(year), fye_month)[1]:02d}"
            for kpi, value in (("units_opened", opened), ("units_closed", closed)):
                row = kpi_row(
                    pub, kpi, "total", float(value), "count", end, 12, "10-K text", fye_month, note=m.group(0)[:300]
                )
                if row and value:
                    rows.append(row)
    return rows


_DEBT = re.compile(
    r"debt (?:balances|obligations)[^:]{0,160}?\(in millions\):?\s*"
    r"(.{0,400}?thereafter\s*[–—-]\s*\$\s*[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)
_DEBT_YEAR = re.compile(r"(\d{4})\s*[–—-]\s*\$\s*([\d,]+(?:\.\d+)?)")
_DEBT_AFTER = re.compile(r"thereafter\s*[–—-]\s*\$\s*([\d,]+(?:\.\d+)?)", re.IGNORECASE)


def debt_maturities(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """Debt principal due in each of the next five years and thereafter, from the 10-K's financing note ("... for
    2023 debt balances, before fair value adjustments ..., are as follows (in millions): 2024–$2,192.4; ...;
    Thereafter-$24,439.3"). The text goes back to 2003, and the FY2023 XBRL tags are shifted by a year (the
    year-two tag holds 2024, the after-five tag 2028), so ``api.get_schedules`` prefers these values."""
    for text in paragraphs(content):
        m = _DEBT.search(text)
        if not m:
            continue
        years = [(int(y), float(v.replace(",", ""))) for y, v in _DEBT_YEAR.findall(m.group(1))]
        after = _DEBT_AFTER.search(m.group(1))
        base = years[0][0] - 1 if years else 0
        if len(years) != 5 or [y for y, _ in years] != list(range(base + 1, base + 6)) or not after:
            continue
        end = f"{base}-{fye_month:02d}-{calendar.monthrange(base, fye_month)[1]:02d}"
        values = [v for _, v in years] + [float(after.group(1).replace(",", ""))]
        keys = ["debt_due_y1", "debt_due_y2", "debt_due_y3", "debt_due_y4", "debt_due_y5", "debt_due_after5"]
        note = m.group(0)[:300]
        rows = [
            kpi_row(pub, k, "total", float(round(v * 1e6)), "USD", end, None, "10-K text", fye_month, note)
            for k, v in zip(keys, values, strict=True)
        ]
        return [r for r in rows if r]
    return []


_EMPLOYEES = re.compile(
    r"employees[^.]{0,220}?\b(?:was|were|totaling|totaled)\s+(?:approximately|about|over|more than)\s+([\d,]{6,9})"
    r"(?:\s+worldwide)?(?:\s+as of year[- ]end\s*(\d{4})?)?",
    re.IGNORECASE,
)
_EMPLOYEES_AVERAGE = re.compile(
    r"During (\d{4}), the Company.s average number of employees worldwide[^.]{0,120}?was approximately ([\d,]{6,9})",
    re.IGNORECASE,
)


def employees(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """Company employees worldwide (corporate offices and Company-operated restaurants; not the franchisees' staff)
    from Item 1 of the 10-K: "... was approximately 205,000 as of year-end 2019", "totaled over 150,000 worldwide
    as of year-end 2025". Until FY2005 the 10-K gives the year's average ("During 2005, the Company's average number
    of employees ... was approximately 447,000"), kept with that note. A year-end figure without a year (FY2006) is
    the report's own year."""
    year_end = (pub.period_end or "")[:4]
    for text in paragraphs(content):
        m = _EMPLOYEES_AVERAGE.search(text)
        if m:
            year, value, note = m.group(1), m.group(2), "average for the year: " + m.group(0)[:250]
        else:
            m = _EMPLOYEES.search(text)
            if not m or not (m.group(2) or year_end):
                continue
            year, value, note = m.group(2) or year_end, m.group(1), m.group(0)[:300]
        end = f"{year}-{fye_month:02d}-{calendar.monthrange(int(year), fye_month)[1]:02d}"
        row = kpi_row(
            pub, "employees", "total", float(value.replace(",", "")), "count", end, None, "10-K text", fye_month, note
        )
        return [row] if row else []
    return []


_SGA = re.compile(r"selling, general (?:&|and) administrative expenses", re.IGNORECASE)
_SGA_YEAR = re.compile(
    r"(increased|decreased)\s+(?:\$[\d,]+ million, or )?[\d.]+%\s*"
    r"\((?:(increased|decreased)\s+)?(flat|[\d.]+%) in constant currenc\w+\) for the (?:full )?year",
    re.IGNORECASE,
)


def sga_text(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """The full-year SG&A change in constant currencies from a fourth-quarter supplement's text ("... increased 3%
    (flat in constant currencies) for the year"), for years whose tables leave it out. The sign is the verb in the
    parentheses ("increased 1% (decreased 3% in constant currencies)"), else the one before them."""
    if (pub.period_end or "")[5:7] != f"{fye_month:02d}":
        return []
    for text in paragraphs(content):
        start = _SGA.search(text)
        m = _SGA_YEAR.search(text, start.end()) if start else None
        if not m:
            continue
        cc = m.group(3).lower()
        value = 0.0 if cc == "flat" else float(cc.rstrip("%")) / 100
        if (m.group(2) or m.group(1)).lower() == "decreased":
            value = -value
        row = kpi_row(
            pub,
            "sga_growth_cc",
            "total",
            value + 0.0,
            "pure",
            pub.period_end,
            12,
            "text",
            fye_month,
            note=text[start.start() : m.end()][:300],
        )
        return [row] if row else []
    return []


_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_MONTH_END = re.compile(r"\b(" + "|".join(_MONTHS) + r")\b(?:\s+(\d{1,2}),?)?", re.IGNORECASE)


def _month_end(text: str, year: int) -> str | None:
    m = _MONTH_END.search(text)
    if not m:
        return None
    month = _MONTHS.index(m.group(1).lower()) + 1
    return f"{year}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"


def monthly_sales(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """Comparable sales and systemwide sales growth for one month, by segment, from the monthly sales releases
    (8-K item 7.01, 2007 to 2015). Two layouts:

    - until 2009: "February Comparable Sales" over "Month-to-Date | Year-to-Date", columns this year, last year,
      year-to-date this year, last year;
    - from 2010: "Month ended May 31, | 2011 | 2010 | Reported | Currency": comparable sales this year and last,
      systemwide sales growth as reported and in constant currencies, then the same for the year-to-date.

    Only this month's figures are kept: last year's are in the release a year earlier, and the year-to-date ones
    repeat the quarterly supplements."""
    if not pub.path.endswith((".htm", ".html")):
        return []
    rows: list[dict] = []
    for table in tables(content):
        text = table.text.lower()
        if "comparable" not in text or "month" not in text:
            continue
        years = [int(y) for y in re.findall(r"\b(20\d\d)\b", text)]
        if not years:
            continue
        year = years[0]
        month_line = next(
            (
                r.text
                for r in table.rows
                if re.search(r"month ended|comparable sales", r.text, re.I) and _MONTH_END.search(r.text)
            ),
            "",
        )
        end = _month_end(month_line or table.context[-200:], year)
        if end is None:
            continue
        new_layout = "constant" in text
        for row in table.rows:
            if re.match(r"year[- ]to[- ]date", row.text, re.IGNORECASE):
                break  # the year-to-date block of the newer layout
            label = row.label
            seg = "total" if re.search(r"mcdonald", label, re.IGNORECASE) else segment(label)
            if seg is None or seg == "total" and not re.search(r"mcdonald", label, re.IGNORECASE):
                continue
            values = row.values
            if len(values) < 2:
                continue
            found = [("comparable_sales", values[0])]
            if new_layout and len(values) >= 4:
                found += [("systemwide_sales_growth", values[2]), ("systemwide_sales_growth_cc", values[3])]
            for kpi, value in found:
                if value is None:
                    continue
                r = kpi_row(pub, kpi, seg, round(value / 100, 4), "pure", end, 1, "monthly sales", fye_month)
                if r:
                    rows.append(r)
        if rows:
            break
    return rows
