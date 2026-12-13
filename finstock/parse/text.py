"""Plain text of archived documents, for reading and searching what the tables leave out (transcripts, letters,
decks, the text of filings).

``document_text`` returns one string per page: PDF pages as the PDF has them, an HTML document as one page of
paragraphs. Slides that are pictures have no text layer and give (almost) nothing; there is no OCR. ``search`` finds
a regular expression in stored texts and returns each hit with some context.
"""

from __future__ import annotations

import functools
import io
import logging
import re
from collections.abc import Iterable

import pandas as pd
from lxml import html

PAGE_BREAK = "\f"
DOCUMENT_COLUMNS = ["url", "kind", "source", "title", "period_end", "published", "pages", "chars", "text_path", "note"]
SEARCH_COLUMNS = ["date", "kind", "title", "page", "snippet", "url"]
SPARSE_CHARS_PER_PAGE = 200  # fewer on average: slides that are pictures
_SPACE = re.compile(r"\s+")


_MONTH_NAMES = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTHS = {m: i for i, m in enumerate(_MONTH_NAMES, 1)}
_HEADER_DATES = [  # (pattern, order of the groups) - only formats that date the document itself, at its start
    # IR news release PDF, sometimes after a photo caption
    (
        re.compile(
            r"^(?:.{0,300}?\(Photo: [^)]{1,40}\) )?NEWS RELEASE"
            r"\b.{0,300}?\b(\d{1,2})/(\d{1,2})/(20\d\d)\b"
        ),
        "mdy",
    ),
    (re.compile(r"^Corrected Transcript .{0,120}?LLC (\d{2})-([A-Z][a-z]{2})-(20\d\d)\b"), "dby"),  # FactSet
    (re.compile(r"^(\d{2}) - (\d{2}) - (20\d\d) "), "mdy"),  # event transcript header
    (re.compile(r"^.{0,200}?Date: ([A-Z][a-z]+) (\d{1,2}), (20\d\d)\b"), "bdy"),  # conference-call cover page
    (re.compile(r"^.{0,200}?Date: (?:[A-Z][a-z]+, )?(\d{1,2})(?:st|nd|rd|th)? ([A-Z][a-z]+) (20\d\d)\b"), "dby"),
    # an event transcript's title line: "... Starbucks Coffee Company Investor Day January 29, 2026 CORRECTED"
    (
        re.compile(
            r"^.{0,200}?\b(?:Investor Day|Earnings Call|Conference Call|Annual Meeting)\s+([A-Z][a-z]+) (\d{1,2}), "
            r"(20\d\d)\b"
        ),
        "bdy",
    ),
]
HEADER_DATE_WINDOW_DAYS = 550  # a header date further than this from the document's period is not trusted


def header_date(pages: list[str], period_end: str = "") -> str:
    """The date a document gives itself at the top of its first page (ISO), for documents a website listed without
    one; "" if none of the known header formats is there or the date is far from ``period_end``."""
    if not pages:
        return ""
    start = _SPACE.sub(" ", pages[0][:600]).strip()
    for pattern, order in _HEADER_DATES:
        m = pattern.search(start)
        if not m:
            continue
        parts = dict(zip(order, m.groups(), strict=True))
        month = _MONTHS.get(parts["b"][:3].lower()) if "b" in parts else int(parts["m"])
        try:
            date = pd.Timestamp(year=int(parts["y"]), month=month or 0, day=int(parts["d"]))
        except (TypeError, ValueError):
            continue
        if period_end and abs((date - pd.Timestamp(period_end)).days) > HEADER_DATE_WINDOW_DAYS:
            return ""
        return date.strftime("%Y-%m-%d")
    return ""


def paragraphs(content: bytes) -> list[str]:
    """The text blocks of an HTML document in reading order (paragraphs, list items, innermost divs and cells).

    Several readers look at the same document one after another (a release's KPIs, then its outlook); the last few
    documents are kept parsed, so each is parsed once."""
    return list(_paragraphs(content))


@functools.lru_cache(maxsize=8)
def _paragraphs(content: bytes) -> tuple[str, ...]:
    tree = html.fromstring(content)
    out = []
    for el in tree.iter("p", "div", "li", "td"):
        if el.tag in ("div", "td") and any(child.tag in ("p", "div", "table") for child in el):
            continue
        text = _SPACE.sub(" ", el.text_content().replace("\xa0", " ")).strip()
        if text:
            out.append(text)
    return tuple(out)


def is_pdf(content: bytes) -> bool:
    return content.lstrip()[:5] == b"%PDF-"


def document_text(content: bytes, name: str) -> list[str]:
    """Text per page; empty for formats without text (images, XBRL instances, JSON)."""
    lower = name.lower()
    if lower.endswith(".pdf") or content.startswith(b"%PDF"):
        return _pdf_pages(content)
    if lower.endswith((".htm", ".html")):
        return ["\n".join(paragraphs(content))]
    if lower.endswith(".txt"):
        return [content.decode("utf-8", "replace")]
    return []


def _pdf_pages(content: bytes) -> list[str]:
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # font warnings on nearly every deck
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        reader.decrypt("")  # permission-only encryption (empty user password); anything else raises
    return [re.sub(r"[ \t]+", " ", page.extract_text() or "").strip() for page in reader.pages]


def note_for(pages: list[str], name: str) -> str:
    chars = sum(len(p) for p in pages)
    if not pages:
        if name.lower().endswith(".xml"):
            return "XBRL data: the filing's own document is archived separately"
        return "no text (format)"
    if chars < SPARSE_CHARS_PER_PAGE * len(pages) and name.lower().endswith(".pdf"):
        return "little text: pages are mostly pictures (no OCR)"
    return ""


def search(texts: Iterable[tuple[dict, str]], pattern: str, context: int = 160) -> pd.DataFrame:
    """Every match of ``pattern`` (case-insensitive regex) in ``(document row, stored text)`` pairs, newest first."""
    rx = re.compile(pattern, re.IGNORECASE)
    rows = []
    for doc, text in texts:
        for page_no, page in enumerate(text.split(PAGE_BREAK), start=1):
            for m in rx.finditer(page):
                start, end = max(0, m.start() - context), min(len(page), m.end() + context)
                snippet = re.sub(r"\s+", " ", page[start:end]).strip()
                rows.append(
                    {
                        "date": doc.get("published") or doc.get("period_end") or "",
                        "kind": doc["kind"],
                        "title": doc["title"],
                        "page": page_no,
                        "snippet": ("…" if start else "") + snippet + ("…" if end < len(page) else ""),
                        "url": doc["url"],
                    }
                )
    df = pd.DataFrame(rows, columns=SEARCH_COLUMNS)
    return df.sort_values(["date", "url", "page"], ascending=[False, True, True]).reset_index(drop=True)
