"""Numbers and dates written in words, as releases and filings state them (pure).

"comparable store sales growth of eight percent", "approximately twenty-five new stores", "Sep 28, 2025",
"September 28, 2025", "27-Dec-09": every company's text readers need the same few conversions.
"""

from __future__ import annotations

import re
from datetime import datetime

NUMBER_WORDS = {
    **{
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
    },
    "twenty-five": 25,
    "thirty": 30,
}
# Longest first, so "twenty-five" wins over "twenty".
NUMBER_PATTERN = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))


def number(word: str) -> float:
    """A number written in digits or words ("8", "8.5", "eight")."""
    return float(NUMBER_WORDS.get(word.lower(), word) if word.lower() in NUMBER_WORDS else word)


MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
DATE = re.compile(
    rf"(?<![A-Za-z])({MONTHS})[a-z]*\.? ?(\d{{1,2}}), ?(\d{{4}})"  # Sep 28, 2025 / January 1,2012 / Sept 30, 2018
    rf"|(?<!\d)(\d{{1,2}})-({MONTHS})-(\d\d)(?!\d)"  # 27-Dec-09
)


def first_date(text: str) -> str | None:
    """The first date in ``text`` as an ISO date ("Sep 28, 2025" -> "2025-09-28"), or None."""
    if not (m := DATE.search(text)):
        return None
    if m.group(1):
        month, day, year = m.group(1), int(m.group(2)), int(m.group(3))
    else:
        day, month, year = int(m.group(4)), m.group(5), 2000 + int(m.group(6))
    return datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y").date().isoformat()
