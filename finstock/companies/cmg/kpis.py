"""Chipotle KPIs from the quarterly results release (8-K item 2.02, exhibit 99.1).

Every release since 2006 ends with a restaurant data table over five quarters, this one first (the heading was
"Supplemental Financial Data", later "Supplemental Financial and Other Data", from 2025 "company-owned restaurant
unit data"):

    For the three months ended | Dec. 31,2025 | Sep. 30,2025 | Jun. 30,2025 | Mar. 31,2025 | Dec. 31,2024
    Opened | 132 | 84 | 61 | 57 | 119
    Permanent closures | (5) | (4) | (2) | (2) | (2)
    Relocations | (1) | (3) | (1) | - | (6)
    Total | 4,042 | 3,916 | 3,839 | 3,781 | 3,726
    Average restaurant sales | $ | 3,104 | ...                      (thousands, trailing 12 months)
    Comparable restaurant sales increase/(decrease) | (2.5 | %) | 0.3 | % | ...

Row labels vary ("Number of restaurants opened", "Restaurant relocations or closures", "Number of restaurants at end
of period", "Comparable restaurant sales increases"); 2007 adds "Franchise acquisitions", 2023-2024 "Non-Chipotle
permanent closures" (the group's other brands). From 2026 a second table gives the partner-operated (licensed)
restaurants abroad, opened and open. The year's openings and closures are the sum of its four quarters in the
fourth-quarter release. The year's comparable sales, the partner openings before 2026 and the split of comparable
sales into transactions and average check come from the highlights and the text.
"""

from __future__ import annotations

import re

from ...models import Publication
from ...parse.kpis import kpi_row
from ...parse.tables import Table, tables
from ...parse.text import is_pdf, paragraphs
from ...parse.words import DATE, NUMBER_PATTERN, first_date, number

KPI_LABELS = {
    "comparable_sales": "Comparable restaurant sales growth",
    "comparable_transactions": "Comparable restaurant transactions growth",
    "comparable_ticket": "Average check growth (comparable restaurants)",
    "units": "Units (restaurants), including partner-operated",
    "units_company_operated": "Units (restaurants), company-owned",
    "units_licensed": "Units (restaurants), partner-operated (licensed)",
    "units_opened": "Units (restaurants) opened, including partner-operated",
    "units_opened_company_operated": "Units (restaurants) opened, company-owned",
    "units_opened_licensed": "Units (restaurants) opened, partner-operated",
    "units_closed_company_operated": "Units (restaurants) closed or relocated, company-owned",
    "units_acquired": "Units (restaurants) acquired from franchisees",
    "average_restaurant_sales": "Average restaurant sales (trailing 12 months)",
    "employees": "Employees (worldwide, year end)",
}

# The first partner-operated restaurant opened in the second quarter of 2024 (Kuwait); before, every restaurant is
# company-owned.
FIRST_PARTNER_PERIOD = "2024-04-01"

# row label -> KPI; the closures and relocations rows add up to one outflow
_ROWS: tuple[tuple[str, str], ...] = (
    (r"(?:number of )?(?:company[- ](?:operated|owned) )?restaurants opened|opened", "units_opened_company_operated"),
    (r"franchise acquisitions", "units_acquired"),
    (r".*(?:closures|relocations).*", "units_closed_company_operated"),
    (
        r"(?:number of )?(?:company[- ](?:operated|owned) )?restaurants(?: at end of period)?|total",
        "units_company_operated",
    ),
    (r"average restaurant sales", "average_restaurant_sales"),
    (r"comparable restaurant sales.*", "comparable_sales"),
)


def _row_kpi(label: str) -> str | None:
    text = re.sub(r"[*\s]+$", "", label.strip().lower())
    return next((kpi for pattern, kpi in _ROWS if re.fullmatch(pattern, text)), None)


def _column_ends(table: Table) -> list[str]:
    """Period end of each value column, from the header rows: "Dec. 31,2025 | Sep. 30,2025 | ...", or the month
    and day in one row ("Dec. 31, | Sep. 30, | ...") and the years in the next."""
    header = []
    for row in table.rows:
        if _row_kpi(row.label or "") and row.values:
            break
        header.append(row.text)
    # "Dec. 312007" and "Dec. 31 2006" in the older releases
    cells = [re.sub(r"(\d{1,2}),? ?(20\d\d)\b", r"\1, \2", c) for h in header for c in h.split(" | ")]
    dates = [first_date(c) for c in cells if DATE.search(c)]
    if dates:
        return dates
    days = next((h.split(" | ") for h in header if re.search(r"(?:Jan|Mar|Jun|Sep|Dec)\w*\.? \d{1,2},?", h)), [])
    years = next((re.findall(r"\b(20\d\d)\b", h) for h in header if len(re.findall(r"\b20\d\d\b", h)) >= 2), [])
    days = [d for d in days if re.search(r"\d", d)]
    if len(days) == len(years):
        return [first_date(f"{d.strip().rstrip(',')}, {y}") for d, y in zip(days, years, strict=True)]
    return []


_DASH = {"-", "—", "–", "─"}


def _cells(row_text: str) -> list[float]:
    """The numbers of one row, one per column: "$" and "%" cells dropped, "(5" or "(5)" negative, a dash zero
    (``Row.values`` leaves dashes out, which shifts the columns)."""
    out = []
    for cell in row_text.split(" | ")[1:]:
        cell = cell.strip()
        if cell in _DASH:
            out.append(0.0)
        elif m := re.fullmatch(r"(\()?\$?\s*([\d,]+\.?\d*)\s*%?\)?", cell):
            value = float(m.group(2).replace(",", ""))
            out.append(-value if m.group(1) else value)
    return out


def unit_table(pub: Publication, table: Table, fye_month: int = 12) -> list[dict]:
    """Rows from the restaurant data table (company-owned) or, from 2026, the partner-operated one."""
    ends = _column_ends(table)
    if not ends:
        return []
    partner = re.search(r"partner-operated", table.context[-200:], re.IGNORECASE) is not None
    found: dict[tuple[str, str], float] = {}
    for row in table.rows:
        label = row.label or ""
        if re.match(r"licensed restaurants", label, re.IGNORECASE):  # 2024-2025: "Licensed restaurants opened"
            partner, label = True, label[len("licensed ") :]
        kpi = _row_kpi(label)
        values = _cells(row.text) if kpi else []
        if not kpi or len(values) != len(ends):
            continue
        if partner:
            kpi = {
                "units_opened_company_operated": "units_opened_licensed",
                "units_company_operated": "units_licensed",
            }.get(kpi)
            if kpi is None:
                continue
        for end, value in zip(ends, values, strict=True):
            if kpi == "units_closed_company_operated":
                value = found.get((kpi, end), 0.0) + abs(value)
            found[(kpi, end)] = value
    kpis_found = {kpi for kpi, _ in found}
    if (
        not partner
        and "units_opened_company_operated" in kpis_found
        and "units_closed_company_operated" not in kpis_found
    ):
        # 2013: no closures row when none closed (1,410 + 185 opened = 1,595)
        found.update({("units_closed_company_operated", end): 0.0 for end in ends})
    rows: list[dict | None] = []
    for (kpi, end), value in found.items():
        if kpi == "comparable_sales":
            rows.append(kpi_row(pub, kpi, "total", round(value / 100, 4), "pure", end, 3, "restaurant data", fye_month))
        elif kpi == "average_restaurant_sales":
            rows.append(kpi_row(pub, kpi, "total", value * 1000, "usd", end, None, "restaurant data", fye_month,
                                "trailing 12 months"))  # fmt: skip
        elif kpi in ("units_company_operated", "units_licensed"):
            rows.append(kpi_row(pub, kpi, "total", value, "count", end, None, "restaurant data", fye_month))
        else:
            rows.append(kpi_row(pub, kpi, "total", value, "count", end, 3, "restaurant data", fye_month))
    rows += _year_sums(pub, found, fye_month)
    return [r for r in rows if r]


def _year_sums(pub: Publication, found: dict[tuple[str, str], float], fye_month: int) -> list[dict | None]:
    """In the fourth-quarter release, the year's openings and closures: the sum of its four quarters."""
    end = pub.period_end or ""
    if not end or int(end[5:7]) != fye_month:
        return []
    year = [e for (_, e) in found if e[:4] == end[:4] and e <= end]
    out = []
    for kpi in ("units_opened_company_operated", "units_closed_company_operated", "units_acquired",
                "units_opened_licensed"):  # fmt: skip
        quarters = [v for (k, e), v in found.items() if k == kpi and e in year]
        if len(quarters) == 4:
            out.append(kpi_row(pub, kpi, "total", sum(quarters), "count", end, 12, "restaurant data", fye_month,
                               "sum of the four quarters"))  # fmt: skip
    return out


# --- the text ----------------------------------------------------------------------------------------------------

_COMPS = re.compile(
    r"comparable restaurant sales (?:(increased|decreased|grew|declined)(?: by)? ?(\d+\.?\d*)%|(were flat))",
    re.IGNORECASE,
)
_TRANSACTIONS = (
    re.compile(r"(higher|lower) (?:comparable restaurant )?transactions of (\d+\.?\d*)%", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)% (increase|decrease|decline) in (?:comparable restaurant )?transactions", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)% of comparable restaurant transactions (growth)", re.IGNORECASE),
)
_CHECK = (
    re.compile(r"(increase|decrease) in average check of (\d+\.?\d*)%", re.IGNORECASE),
    re.compile(r"(\d+\.?\d*)% (increase|decrease) in average check", re.IGNORECASE),
)
_PARTNER_OPENED = re.compile(
    rf"(?<!to )\b(\d+|{NUMBER_PATTERN}) international (?:licensed|partner-operated) restaurants?"
    r"(?: (?:were|was) opened)?",
    re.IGNORECASE,
)
_MARKER = re.compile(r"results|highlights|overview|:$", re.IGNORECASE)


def _section_months(para: str) -> int | None:
    """12 for a heading of the year's part ("Highlights for the full year 2007 ...:", "Full year 2025 highlights,
    year over year:", "Overview for the year ended ..."), 3 for the quarter's, None for anything else (the title
    "Fourth Quarter and Full Year 2007 Results" names both)."""
    if len(para) > 160 or not _MARKER.search(para):
        return None
    year = re.search(r"full[- ]year|for the year|year ended|fiscal year|twelve months|\bfor 20\d\d\b", para, re.I)
    quarter = re.search(r"quarter|three months", para, re.IGNORECASE)
    return 12 if year and not quarter else 3 if quarter and not year else None


def _signed(word: str, value: str) -> float:
    down = re.match(r"decreas|declin|lower", word, re.IGNORECASE)
    return -float(value) if down else float(value)


def text_kpis(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """The year's comparable sales (fourth-quarter release), comparable transactions and average check, and the
    partner-operated openings, from the highlights and the text. A heading of the year ("Highlights for the full
    year 2007 ...:") starts the year's part of a fourth-quarter release, one of the quarter ("Results for the three
    months ended ...:") the quarter's (``_section_months``); without headings the highlights list the quarter first,
    then the year."""
    end = pub.period_end or ""
    if not end:
        return []
    q4 = int(end[5:7]) == fye_month
    found: dict[tuple[str, int], tuple[float, str]] = {}
    comps_seen = 0
    months, marked = 3, False
    for para in paragraphs(content):
        if (section := _section_months(para)) is not None:
            months, marked = (12 if q4 else 3) if section == 12 else 3, True
        for sentence in re.split(r"(?<=[a-z0-9%)])[.;]\s+(?=[A-Z])", para):
            if re.search(r"expect|anticipat|guidance|outlook|target|represent the change", sentence, re.IGNORECASE):
                continue
            m = _COMPS.search(sentence)
            if m and re.match(r"^[•\s]*comparable restaurant sales", sentence, re.IGNORECASE):
                comps_seen += 1
                period = months if marked else 12 if q4 and comps_seen == 2 else 3
                value = 0.0 if m.group(3) else _signed(m.group(1), m.group(2))
                found.setdefault(("comparable_sales", period), (value / 100, sentence))
            if re.search(r"comparable restaurant sales|transactions|average check", sentence, re.IGNORECASE):
                period = months
                for pattern in _TRANSACTIONS:
                    if t := pattern.search(sentence):
                        word, value = (
                            (t.group(1), t.group(2)) if not t.group(1)[0].isdigit() else (t.group(2), t.group(1))
                        )
                        found.setdefault(("comparable_transactions", period), (_signed(word, value) / 100, sentence))
                        break
                for pattern in _CHECK:
                    if c := pattern.search(sentence):
                        word, value = (
                            (c.group(1), c.group(2)) if not c.group(1)[0].isdigit() else (c.group(2), c.group(1))
                        )
                        found.setdefault(("comparable_ticket", period), (_signed(word, value) / 100, sentence))
                        break
            if (
                end >= FIRST_PARTNER_PERIOD
                and (p := _PARTNER_OPENED.search(sentence))
                and re.search(r"\bopen", sentence, re.IGNORECASE)
            ):
                found.setdefault(("units_opened_licensed", months), (number(p.group(1)), sentence))
    rows = []
    for (kpi, period), (value, note) in found.items():
        unit = "count" if kpi.startswith("units") else "pure"
        rows.append(kpi_row(pub, kpi, "total", round(value, 4), unit, end, period, "text", fye_month, note[:300]))
    return [r for r in rows if r]


def _totals(rows: list[dict]) -> list[dict]:
    """All restaurants (``units``) and all openings (``units_opened``): company-owned plus partner-operated. Before
    2024 Q2 there were no partner-operated restaurants; after, the total needs the partner figure for the period."""
    by_key = {(r["kpi"], r["end"], r["months"]): r for r in rows}
    out = []
    for (kpi, end, months), r in list(by_key.items()):
        if kpi not in ("units_company_operated", "units_opened_company_operated"):
            continue
        total_kpi = "units" if kpi == "units_company_operated" else "units_opened"
        partner_kpi = "units_licensed" if kpi == "units_company_operated" else "units_opened_licensed"
        partner = by_key.get((partner_kpi, end, months))
        if end < FIRST_PARTNER_PERIOD:
            out.append({**r, "kpi": total_kpi, "note": "no partner-operated restaurants before 2024 Q2"})
        elif partner is not None:
            out.append(
                {**r, "kpi": total_kpi, "value": r["value"] + partner["value"], "note": "company-owned + partner"}
            )
    return out


def release(pub: Publication, content: bytes, fye_month: int = 12) -> tuple[list[dict], list[str]]:
    """KPI rows from one results release, and a note when it has no restaurant data table."""
    if is_pdf(content):
        return [], []
    rows: list[dict] = []
    for table in tables(content):
        rows += unit_table(pub, table, fye_month)
    # The text gives what the tables do not (the year's comparable sales, partner openings before 2026).
    have = {(r["kpi"], r["end"], r["months"]) for r in rows}
    rows += [r for r in text_kpis(pub, content, fye_month) if (r["kpi"], r["end"], r["months"]) not in have]
    rows += _totals(rows)
    notes = (
        [] if any(r["source_table"] == "restaurant data" for r in rows) else [f"{pub.url}: no restaurant data table"]
    )
    return rows, notes


# --- the 10-K ------------------------------------------------------------------------------------------------------

_EMPLOYEES = re.compile(
    r"As of (\w+ \d{1,2}, \d{4}),? (?:we had|Chipotle employed) (?:about|nearly|approximately)?\s*([\d,]{5,7}) "
    r"(?:employees|people worldwide)",
    re.IGNORECASE,
)


def employees(pub: Publication, content: bytes, fye_month: int = 12) -> list[dict]:
    """Employees at year end from Item 1 of the 10-K: "As of December 31, 2007, we had about 18,800 employees"
    (until 2019), "As of December 31, 2024, Chipotle employed 130,504 people worldwide" (from 2020)."""
    for para in paragraphs(content):
        if m := _EMPLOYEES.search(para):
            end = first_date(m.group(1))
            row = kpi_row(pub, "employees", "total", float(m.group(2).replace(",", "")), "count", end, None,
                          "10-K text", fye_month, m.group(0)[:300])  # fmt: skip
            return [row] if row and end else []
    return []
