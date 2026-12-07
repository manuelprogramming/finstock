"""Links in an HTML page (pure)."""

from __future__ import annotations

from urllib.parse import urldefrag, urljoin

from lxml import html


def extract_links(content: bytes, base_url: str) -> list[tuple[str, str]]:
    """``(absolute_url, link_text)`` for every ``<a href>`` in the page, in document order, without duplicates."""
    doc = html.fromstring(content)
    seen, out = set(), []
    for a in doc.iter("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("mailto:", "javascript:", "tel:", "#")):
            continue
        url = urldefrag(urljoin(base_url, href)).url
        if url not in seen:
            seen.add(url)
            out.append((url, " ".join(a.text_content().split())))
    return out
