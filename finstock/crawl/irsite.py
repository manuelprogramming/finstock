"""Generic crawler for a company's investor-relations website.

A company plugin gives start pages, the path prefixes the crawler may follow, and rules that classify document
links (PDF, XLSX, ...) into publication kinds. The crawler walks pages breadth-first up to ``max_depth`` and returns
every classified document link. Pure logic (``classify``, ``walk``) is separated from fetching so it can be tested
with saved pages.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..models import PublicationRef
from ..parse.links import extract_links

DOCUMENT_EXTENSIONS = (".pdf", ".xlsx", ".xls")


@dataclass(frozen=True)
class LinkRule:
    kind: str
    pattern: str  # regex, matched case-insensitively against "url link-text"


@dataclass(frozen=True)
class IrSite:
    start_urls: tuple[str, ...]
    follow_prefixes: tuple[str, ...]  # "https://host/path/" prefixes of pages that may be crawled
    rules: tuple[LinkRule, ...]
    max_depth: int = 2
    max_pages: int = 200
    year_pattern: str = r"(20\d\d)"
    exclude: tuple[str, ...] = field(default=())


def classify(site: IrSite, url: str, text: str) -> str | None:
    """The publication kind of a document link, or ``None`` if it is not one we want."""
    path = urlsplit(url).path.lower()
    if not path.endswith(DOCUMENT_EXTENSIONS):
        return None
    haystack = f"{url} {text}"
    if any(re.search(p, haystack, re.IGNORECASE) for p in site.exclude):
        return None
    for rule in site.rules:
        if re.search(rule.pattern, haystack, re.IGNORECASE):
            return rule.kind
    return None


def walk(site: IrSite, get_page: Callable[[str], bytes]) -> list[PublicationRef]:
    """Breadth-first walk of the IR pages; returns the classified document links."""
    queue = [(u, 0) for u in site.start_urls]
    seen_pages: set[str] = set()
    found: dict[str, PublicationRef] = {}
    while queue and len(seen_pages) < site.max_pages:
        url, depth = queue.pop(0)
        if url in seen_pages:
            continue
        seen_pages.add(url)
        for link, text in extract_links(get_page(url), url):
            kind = classify(site, link, text)
            if kind:
                if link not in found:
                    year = re.search(site.year_pattern, f"{link} {text}")
                    found[link] = PublicationRef(
                        url=link,
                        kind=kind,
                        source="ir",
                        period_end=f"{year.group(1)}-12-31" if year else None,
                        title=text[:200],
                    )
            elif (
                depth < site.max_depth
                and link.startswith(site.follow_prefixes)
                and urlsplit(link).path.endswith((".html", "/"))
            ):
                queue.append((link, depth + 1))
    return list(found.values())
