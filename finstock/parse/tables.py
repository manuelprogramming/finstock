"""HTML tables in reading order, with the text that precedes each one (pure).

Earnings releases and supplements present their numbers in plain HTML tables. A table seldom names itself: its
title is the heading just above it ("COMPARABLE SALES"). ``tables`` therefore returns, for every table, the text
between the previous table and this one. Row values are read from the row's text as a whole, because filings
split a value across cells: ``(1.7`` and ``)%`` sit in two cells for -1.7%.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from lxml import html

CONTEXT_CHARS = 400

# A number, optionally in parentheses (negative); "—" means zero, "n/m" not meaningful.
# A hyphen-minus right before a number is its sign ("-6 %", Starbucks 2010), unless it joins words or numbers
# ("27-Jun-10", "2010-2011").
_TOKEN = re.compile(
    r"\(\s*\d[\d,]*(?:\.\d+)?\s*\)|(?<![\w.)-])-?\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?|n/m|[—–]", re.IGNORECASE
)
_LABEL_NOISE = re.compile(r"[*†‡]+|\(\d\)$")


@dataclass(frozen=True)
class Row:
    label: str  # first cell, footnote markers removed; "" if the row starts with a number
    values: tuple[float | None, ...]  # numbers in the other cells; None for "n/m"
    text: str  # every cell, joined with " | "


@dataclass(frozen=True)
class Table:
    index: int  # position among the document's data tables (two or more rows)
    context: str  # up to CONTEXT_CHARS characters of text before the table, whitespace collapsed
    rows: tuple[Row, ...]

    @property
    def text(self) -> str:
        return "\n".join(r.text for r in self.rows)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def numbers(text: str) -> list[float | None]:
    out: list[float | None] = []
    for tok in _TOKEN.findall(text):
        if tok.lower() == "n/m":
            out.append(None)
        elif tok in ("—", "–"):
            out.append(0.0)
        else:
            negative = tok.startswith(("(", "-"))
            value = float(tok.strip("()- ").replace(",", ""))
            out.append(-value if negative else value)
    return out


def _row(cells: list[str]) -> Row:
    first = cells[0]
    if numbers(first) and not re.search(r"[A-Za-z]", first):
        label, rest = "", cells
    else:
        label, rest = _LABEL_NOISE.sub("", first).strip().rstrip(":"), cells[1:]
    return Row(label=label, values=tuple(numbers(" ".join(rest))), text=" | ".join(cells))


def tables(content: bytes) -> list[Table]:
    doc = html.fromstring(content)
    found: list[Table] = []
    text: list[str] = []

    def walk(el) -> None:  # noqa: ANN001 - lxml element
        if not isinstance(el.tag, str):  # comments, processing instructions
            if el.tail:
                text.append(el.tail)
            return
        if el.tag == "table":
            rows = []
            for tr in el.iter("tr"):
                cells = [_clean(td.text_content()) for td in tr if td.tag in ("td", "th")]
                cells = [c for c in cells if c]
                if cells:
                    rows.append(_row(cells))
            if len(rows) == 1:  # a layout table (bullet point, footnote): part of the running text
                text.append(rows[0].text.replace(" | ", " "))
            elif rows:
                context = _clean(" ".join(text))[-CONTEXT_CHARS:]
                found.append(Table(len(found), context, tuple(rows)))
                text.clear()
            if el.tail:
                text.append(el.tail)
            return
        if el.text:
            text.append(el.text)
        for child in el:
            walk(child)
        if el.tail:
            text.append(el.tail)

    walk(doc)
    return found
