"""McDonald's guidance from the "Outlook" section of the quarterly supplement (8-K item 2.02, exhibit 99.2).

The section is a list of bullets in stable wording ("The Company expects the effective income tax rate for the full
year 2025 to be between 20% and 22%"). Each bullet names the year it is about, or the section does ("2020 Outlook",
"... future results for 2021"); otherwise a fourth-quarter report speaks about the next year and other reports
about the current one. Statements about part of a year ("second half", "fourth quarter") and adjusted figures
("Excluding ...") are left out, as are those with no reported counterpart besides openings and unit growth.
"""

from __future__ import annotations

import re

from ...models import Publication
from ...parse.guidance import guidance_row, parse_range, section, sentences
from ...parse.tables import tables
from ...parse.text import paragraphs

HEADING = r"(?:\d{4}\s+)?outlook(?:\s+for\s+\d{4})?"
STOP = r"restaurant information|systemwide restaurants|long-term|cautionary|forward-looking"
FIRST_REPORT = "2006-12-31"  # the outlook for 2007 (statements before 2007 are out of scope)

# item, unit, the sentence must match, and the part of it holding the figure (default: the whole sentence)
ITEMS: tuple[tuple[str, str, str, str | None], ...] = (
    ("capex", "usd", r"capital expenditures", None),
    ("tax_rate", "pure", r"effective (?:income )?tax rate for (?:the )?full[- ]year", None),
    ("operating_margin", "pure", r"(?<!adjusted )operating margin", None),
    ("fcf_conversion", "pure", r"free cash flow conversion rate", None),
    ("sga_pct_systemwide", "pure", r"selling, general .{0,80}% of systemwide sales", r"^.*?% of systemwide sales"),
    (
        "sga_growth_cc",
        "pure",
        r"selling, general .*(?:increase|decrease|flat|reflecting a)",
        r"\b(?:reflecting|to)\b.*$",
    ),
    ("interest_expense_growth", "pure", r"interest expense .*(?:increase|decrease|flat)", r"interest expense.*$"),
    ("units_net_opened", "count", r"net additions of", r"net additions of.*$"),
    # from 2026: "approximately 2,100 net restaurant additions in 2026, targeting 50,000 global units by ... 2028"
    (
        "units_net_opened",
        "count",
        r"[\d,]+ net restaurant additions",
        r"[^,;]*?[\d,]+ net restaurant additions[^,;]*",
    ),
    ("units", "count", r"targeting [\d,]+ global units", r"targeting [\d,]+ global units[^.;]*"),
    ("units_opened", "count", r"expects to open", r"expects to open.*$"),
    (
        "unit_growth_contribution",
        "pure",
        r"(?:net restaurant additions|net restaurant unit expansion) (?:to add|will contribute|to contribute)",
        r"\b(?:to add|contribute)\b.*$",
    ),
)
CLAUSE_YEAR_ITEMS = {"units"}
_SKIP = re.compile(
    r"\bfor the (?:second half|first half|first|second|third|fourth) quarter|\bfor the (?:first|second) half"
    r"|^excluding|adjusted operating",
    re.IGNORECASE,
)
_YEAR = re.compile(r"\b(20\d\d)\b")


def _section_year(paras: list[str], report_end: str) -> int:
    # "2020 Outlook", "Outlook for 2021", "... forecasting the Company's future results for 2021"; not a year
    # merely mentioned in the introduction ("challenges faced in 2013 to persist in 2014")
    m = _YEAR.search(paras[0]) or re.search(r"results for (20\d\d)", " ".join(paras[1:4]))
    if m:
        return int(m.group(1))
    year = int(report_end[:4])
    return year + 1 if report_end[5:7] == "12" else year


def _sentence_year(sentence: str, default: int) -> int:
    m = re.search(
        r"(?:full[- ]year|for|in|to|end of)\s+(20\d\d)\b|\b(20\d\d)\s+(?:capital|selling|operating|systemwide)",
        sentence,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1) or m.group(2))
    return default


def extract(pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
    """Guidance rows from one supplement, and a note if it has an Outlook section with nothing readable in it."""
    if (pub.period_end or "") < FIRST_REPORT:
        return [], []
    paras = section(paragraphs(content), HEADING, STOP)
    if not paras:
        return [], []
    default = _section_year(paras, pub.period_end or "")
    rows = []
    for sentence in sentences(paras[1:]):
        if not re.search(r"\bexpect", sentence, re.IGNORECASE) or _SKIP.search(sentence):
            continue
        for item, unit, pattern, part in ITEMS:
            if not re.search(pattern, sentence, re.IGNORECASE):
                continue
            if (
                item == "units_opened"
                and re.search(r"expects to open .{0,40}in the U\.S\.", sentence)
                and not sentence.lower().startswith("globally")
            ):
                continue  # openings in the U.S. and IOM only, not the global figure
            # "... interest expense in 2008 to increase approximately 35%, while 2008 interest income is expected to
            # decrease ...": the clause after "while" is about another item.
            clause = re.split(r",?\s+while\b", sentence, maxsplit=1)[0]
            m = re.search(part, clause, re.IGNORECASE) if part else None
            rng = parse_range(m.group(0) if m else clause, unit)
            if rng is not None:
                # A unit target names its own year in a sentence about another ("2,100 net restaurant additions in
                # 2026, targeting 50,000 global units by the end of 2028"); elsewhere the sentence's first year
                # is the target year (later ones are reasons: "due in part to certain items in 2010").
                fy = _sentence_year(m.group(0), 0) if m and item in CLAUSE_YEAR_ITEMS else 0
                fy = fy or _sentence_year(sentence, default)
                rows.append(guidance_row(pub, item, fy, rng, unit, sentence))
    notes = [] if rows else [f"{pub.url}: Outlook section without readable guidance"]
    return rows, notes


# Investor updates (2023, 2026): a table of financial targets, row label -> item and unit. Rows without a figure
# ("Continued expansion") or with a relative one ("Sequential increases of about $300-$500 million") are left out.
TARGET_ROWS: tuple[tuple[str, str, str], ...] = (
    (r"net restaurant unit expansion|sales from unit expansion", "unit_growth_contribution", "pure"),
    (r"net new restaurant unit growth", "net_unit_growth", "pure"),
    (r"operating margin", "operating_margin", "pure"),
    (r"g&a % of systemwide sales|(?:s?g&a|general).*systemwide", "sga_pct_systemwide", "pure"),
    (r"free cash flow conversion", "fcf_conversion", "pure"),
    (r"capital expenditures", "capex", "usd"),
)
_BY_YEAR = re.compile(r"(.+?)\b(?:in|by|through)\s+(20\d\d)\b", re.IGNORECASE)
_UNITS = re.compile(r"([\d,]{5,})\s+(?:global\s+)?(?:units|restaurants)\s+by\s+(20\d\d)", re.IGNORECASE)
LONG_TERM_YEARS = 3  # "average, annual long-term targets beyond 2024": read as the three years after


def _column_years(header: str, report_year: int) -> list[list[int]]:
    """Target years per value column: "Preliminary 2024 guidance" -> [2024]; "long-term ... beyond 2024" ->
    [2025, 2026, 2027]; no header -> [] (each figure names its own year)."""
    out = []
    for cell in header.split(" | "):
        years = [int(y) for y in re.findall(r"\b(20\d\d)\b", cell)] or [report_year + 1]
        if re.search(r"beyond|long-term", cell, re.IGNORECASE):
            out.append(list(range(years[-1] + 1, years[-1] + 1 + LONG_TERM_YEARS)))
        else:
            out.append([years[0]])
    return out


def targets(pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
    """Guidance rows from an investor update's financial targets table."""
    report_year = int((pub.period_end or pub.published or "0000")[:4])
    rows: list[dict] = []
    for table in tables(content):
        if not re.search(r"target|guidance", table.text, re.IGNORECASE):
            continue
        header_row = next((r for r in table.rows if re.search(r"guidance|targets", r.text, re.IGNORECASE)), None)
        # The header has no cell over the row labels: its columns line up with the value cells from the right.
        columns = _column_years(header_row.text, report_year) if header_row and " | " in header_row.text else []
        for row in table.rows:
            cells = row.text.split(" | ")
            label, values = cells[0], cells[1:]
            for n, text in enumerate(values):
                col = n - len(values) + len(columns)
                default = columns[col] if 0 <= col < len(columns) else []
                m = _UNITS.search(text)
                if m:  # "targeting 50,000 global units by 2027"
                    count = float(m.group(1).replace(",", ""))
                    rows.append(
                        guidance_row(
                            pub, "units", int(m.group(2)), (count, count, "target"), "count", f"{label}: {text}"
                        )
                    )
                for pattern, item, unit in TARGET_ROWS:
                    if not re.search(pattern, label, re.IGNORECASE):
                        continue
                    if item == "capex" and re.search(r"increase|cumulative", text, re.IGNORECASE):
                        break
                    parts = [(m.group(1), [int(m.group(2))]) for m in _BY_YEAR.finditer(text)]
                    if not parts or re.search(r"\bannually\b", text, re.IGNORECASE):  # "4% to 5% annually, ..."
                        parts = [(text, default)]
                    for part, years in parts:
                        rng = parse_range(part, unit)
                        for fy in years if rng else []:
                            rows.append(guidance_row(pub, item, fy, rng, unit, f"{label}: {text}"))
                    break
    return rows, [] if rows else [f"{pub.url}: no financial targets table"]
