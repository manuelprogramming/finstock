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
from ...parse.guidance import guidance_row, paragraphs, parse_range, section, sentences

HEADING = r"(?:\d{4}\s+)?outlook(?:\s+for\s+\d{4})?"
STOP = r"restaurant information|systemwide restaurants|long-term|cautionary|forward-looking"
FIRST_REPORT = "2009-12-31"  # earlier "Outlook" pages run into balance sheets and other notes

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
    ("net_restaurant_additions", "count", r"net additions of", r"net additions of.*$"),
    ("restaurant_openings", "count", r"expects to open", r"expects to open.*$"),
    (
        "unit_growth_contribution",
        "pure",
        r"(?:net restaurant additions|net restaurant unit expansion) (?:to add|will contribute|to contribute)",
        r"\b(?:to add|contribute)\b.*$",
    ),
)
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
        r"(?:full[- ]year|for|in|to)\s+(20\d\d)\b|\b(20\d\d)\s+(?:capital|selling|operating|systemwide)",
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
                item == "restaurant_openings"
                and re.search(r"expects to open .{0,40}in the U\.S\.", sentence)
                and not sentence.lower().startswith("globally")
            ):
                continue  # openings in the U.S. and IOM only, not the global figure
            m = re.search(part, sentence, re.IGNORECASE) if part else None
            rng = parse_range(m.group(0) if m else sentence, unit)
            if rng is not None:
                fy = _sentence_year(sentence, default)
                rows.append(guidance_row(pub, item, fy, rng, unit, sentence))
    notes = [] if rows else [f"{pub.url}: Outlook section without readable guidance"]
    return rows, notes
