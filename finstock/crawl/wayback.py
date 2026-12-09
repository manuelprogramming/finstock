"""IR documents as archived by the Internet Archive's Wayback Machine.

For IR sites that refuse automated clients, the Wayback Machine often holds copies of the same PDFs. Its CDX index
(https://archive.org/developers/wayback-cdx-server.html) lists every archived URL under a prefix. We classify those
URLs with the company's IR link rules and download the archived bytes unchanged (the ``id_`` capture mode). Each
reference keeps the original IR URL as its identity, so a later crawl of the IR site itself (or a manual import with
``--url``) does not download the same document twice. Coverage depends on what was archived, and new documents
appear with a delay of days to months.

The pure part (``parse_cdx``) is separate from fetching so it can be tested with a saved index response.
"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote, urlencode, urlsplit

from ..models import PublicationRef
from .http import Fetcher
from .irsite import DOCUMENT_EXTENSIONS, IrSite, classify, period_end

CDX_URL = "https://web.archive.org/cdx/search/cdx"
SNAPSHOT_URL = "https://web.archive.org/web/{timestamp}id_/{url}"


def canonical_url(url: str) -> str:
    """The original URL without query, fragment, default port or http/https difference."""
    parts = urlsplit(url if "://" in url else f"https://{url}")
    host = (parts.hostname or "").lower()
    return f"https://{host}{parts.path}"


def cdx_query(prefix: str) -> str:
    """CDX request for every successful capture under ``prefix``, first capture per distinct URL."""
    prefix = re.sub(r"^https?://", "", prefix)
    params = {
        "url": prefix.rstrip("*") + "*",
        "output": "json",
        "fl": "timestamp,original,statuscode",
        "filter": "statuscode:200",
        "collapse": "urlkey",
    }
    return f"{CDX_URL}?{urlencode(params)}"


def parse_cdx(rows: list[list[str]], site: IrSite, since: str = "") -> list[PublicationRef]:
    """Classified document references from a CDX JSON response (first row is the header)."""
    if not rows:
        return []
    header, *captures = rows
    col = {name: i for i, name in enumerate(header)}
    found: dict[str, PublicationRef] = {}
    for row in captures:
        timestamp, original = row[col["timestamp"]], row[col["original"]]
        url = canonical_url(original)
        if url in found or not urlsplit(url).path.lower().endswith(DOCUMENT_EXTENSIONS):
            continue
        # No link text in an index: the file name stands in for it ("Investor%20Overview%20Deck.pdf").
        name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        kind = classify(site, url, name)
        if not kind:
            continue
        period = period_end(site, name, unquote(url))
        if since and (period or "9999") < since:
            continue
        found[url] = PublicationRef(
            url=url,
            kind=kind,
            source="wayback",
            period_end=period,
            title=name[:200],
            fetch_url=SNAPSHOT_URL.format(timestamp=timestamp, url=original),
        )
    return list(found.values())


def documents(fetch: Fetcher, site: IrSite, since: str = "") -> list[PublicationRef]:
    """Archived IR documents under the site's document prefixes."""
    found: dict[str, PublicationRef] = {}
    for prefix in site.document_prefixes or site.follow_prefixes:
        rows = json.loads(fetch.get(cdx_query(prefix)).content or b"[]")
        for ref in parse_cdx(rows, site, since):
            found.setdefault(ref.url, ref)
    return list(found.values())


def captures_query(url: str) -> str:
    """CDX request for every successful capture of one URL (newest last)."""
    params = {
        "url": re.sub(r"^https?://", "", url),
        "output": "json",
        "fl": "timestamp,original,length",
        "filter": "statuscode:200",
    }
    return f"{CDX_URL}?{urlencode(params)}"


def alternative_captures(fetch: Fetcher, url: str, tried: str = "") -> list[str]:
    """Snapshot URLs of the other captures of ``url``, newest first, one per distinct record size. Some captures
    are cut off (the archive stored only the first megabytes); a later or earlier one may be whole."""
    rows = json.loads(fetch.get(captures_query(url)).content or b"[]")
    if not rows:
        return []
    header, *captures = rows
    col = {name: i for i, name in enumerate(header)}
    out, sizes = [], set()
    for row in reversed(captures):
        snapshot = SNAPSHOT_URL.format(timestamp=row[col["timestamp"]], url=row[col["original"]])
        size = row[col["length"]] if "length" in col else snapshot
        if snapshot == tried or size in sizes:
            continue
        sizes.add(size)
        out.append(snapshot)
    return out


def is_complete(content: bytes, url: str) -> bool:
    """False for a PDF without its end-of-file marker (a truncated download or capture); other types pass."""
    if not urlsplit(url).path.lower().endswith(".pdf") and not content.startswith(b"%PDF"):
        return True
    return b"%%EOF" in content[-2048:]
