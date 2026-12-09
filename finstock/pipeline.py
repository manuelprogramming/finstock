"""Crawl -> archive -> extract -> store. The only module that combines network, files and parsing."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .crawl import market as market_source
from .crawl.archive import Archive
from .crawl.http import AccessDenied, Fetcher, FetchError
from .crawl.irsite import classify
from .crawl.irsite import period_end as period_from_name
from .models import Publication, PublicationRef
from .parse import market
from .parse.guidance import guidance_table
from .parse.ixbrl import IxbrlError, parse_xbrl
from .parse.kpis import kpi_table
from .parse.normalize import facts_table, segment_facts_table
from .registry import get_plugin
from .store import (
    data_dir,
    load_prices,
    load_rates,
    market_dir,
    save_facts,
    save_guidance,
    save_kpis,
    save_prices,
    save_rates,
    save_segments,
)

log = logging.getLogger("finstock.pipeline")

XBRL_KINDS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}


def _blocked_hint(source: str) -> str:
    if source.startswith("edgar"):
        return (
            "SEC refuses clients without a contact address: set FINSTOCK_USER_AGENT, "
            'e.g. "finstock your.name@example.com"'
        )
    if source == "wayback":
        return "The Wayback Machine refused the request; try again later."
    return (
        "The site refuses automated clients. Try --source wayback for archived copies, or download the documents "
        "in a browser and add them with `finstock import`."
    )


@dataclass
class CrawlReport:
    found: int = 0
    downloaded: list[str] = field(default_factory=list)
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def crawl(
    ticker: str,
    source: str = "edgar",
    since: str = "",
    root: str | Path | None = None,
    fetch: Fetcher | None = None,
    limit: int | None = None,
) -> CrawlReport:
    plugin = get_plugin(ticker)
    # SEC allows 10 requests a second; the Wayback Machine throttles bursts, so it gets the slowest pace.
    interval = 0.25 if source.startswith("edgar") else 2.0 if source == "wayback" else 1.0
    fetch = fetch or Fetcher(min_interval=interval)
    archive = Archive(data_dir(root), plugin.ticker)
    report = CrawlReport()
    try:
        refs = plugin.discover(fetch, source, since)
    except AccessDenied as exc:
        report.errors.append(f"{exc}. {_blocked_hint(source)}")
        return report
    report.found = len(refs)
    for ref in refs:
        if ref.url in archive:
            report.skipped += 1
            continue
        if limit is not None and len(report.downloaded) >= limit:
            break
        try:
            resp = fetch.get(ref.fetch_url or ref.url)
        except AccessDenied as exc:
            report.errors.append(f"{exc}. {_blocked_hint(source)}")
            break
        except FetchError as exc:
            report.errors.append(str(exc))
            continue
        archive.add(ref, resp.content, resp.content_type)
        report.downloaded.append(ref.url)
        log.info("downloaded %s %s", ref.kind, ref.url)
    return report


def import_file(
    ticker: str,
    path: str | Path,
    kind: str | None = None,
    url: str | None = None,
    period_end: str | None = None,
    published: str | None = None,
    title: str | None = None,
    root: str | Path | None = None,
) -> tuple[Publication, bool]:
    """Add a document downloaded by hand to the archive. Returns the publication and whether it was new.

    ``url`` should be the address the document was downloaded from: it becomes its identity, so the ``ir`` and
    ``wayback`` sources skip it later. Without it the document is keyed by its content hash. ``kind`` defaults to
    the IR link rules applied to the file name; ``period_end`` to the quarter or year in the file name.
    """
    plugin = get_plugin(ticker)
    file = Path(path).expanduser().resolve()
    content = file.read_bytes()
    archive = Archive(data_dir(root), plugin.ticker)
    key = url or f"local:sha256:{hashlib.sha256(content).hexdigest()}"
    if key in archive:
        return next(p for p in archive.publications() if p.url == key), False
    if not kind and plugin.ir_site:
        kind = classify(plugin.ir_site, file.name, file.name)  # None unless a document type (PDF, XLSX, ...)
    if not kind:
        raise ValueError(f"cannot tell what {file.name} is from its name; pass --kind (e.g. presentation)")
    period_end = period_end or period_from_name(plugin.ir_site, file.name)
    ref = PublicationRef(
        url=key,
        kind=kind,
        source="manual",
        period_end=period_end,
        published=published,
        title=title or file.stem,
        fetch_url=file.as_uri(),
    )
    content_type = mimetypes.guess_type(file.name)[0] or ""
    return archive.add(ref, content, content_type), True


@dataclass
class ExtractReport:
    documents: int = 0
    facts: int = 0
    skipped: list[str] = field(default_factory=list)
    segment_facts: int = 0
    kpi_documents: int = 0
    kpis: int = 0
    kpi_skipped: list[str] = field(default_factory=list)
    guidance_documents: int = 0
    guidance: int = 0
    guidance_skipped: list[str] = field(default_factory=list)


def _folder(url: str) -> str:
    return url.rsplit("/", 1)[0]


def _is_instance_url(url: str) -> bool:
    return url.lower().endswith(".xml")


def extract(ticker: str, root: str | Path | None = None) -> tuple[pd.DataFrame, ExtractReport]:
    plugin = get_plugin(ticker)
    archive = Archive(data_dir(root), plugin.ticker)
    concepts = plugin.concepts()
    docs, report = [], ExtractReport()
    pubs = archive.publications(XBRL_KINDS)
    # Filings from 2009 to mid-2017 are plain HTML; their numbers are in a separate XBRL instance (.xml) filed
    # with them, in the same folder of the EDGAR archive.
    with_instance = {_folder(p.url) for p in pubs if _is_instance_url(p.url)}
    for pub in pubs:
        if not _is_instance_url(pub.url) and _folder(pub.url) in with_instance:
            continue
        try:
            facts = parse_xbrl(archive.read(pub))
        except IxbrlError as exc:
            report.skipped.append(f"{pub.kind} {pub.period_end}: {exc}")
            continue
        docs.append((pub, facts))
        report.documents += 1
    table = facts_table(docs, concepts, plugin.fiscal_year_end_month)
    report.facts = len(table)
    save_facts(plugin.ticker, table, root)
    segments = segment_facts_table(docs, concepts, plugin.segment_key, plugin.fiscal_year_end_month)
    report.segment_facts = len(segments)
    save_segments(plugin.ticker, segments, root)
    if plugin.kpi_kinds:
        rows = []
        for pub in archive.publications(set(plugin.kpi_kinds)):
            found, skipped = plugin.extract_kpis(pub, archive.read(pub))
            rows += found
            report.kpi_skipped += skipped
            report.kpi_documents += bool(found)
        kpis = kpi_table(rows)
        report.kpis = len(kpis)
        save_kpis(plugin.ticker, kpis, root)
    if plugin.guidance_kinds:
        rows = []
        for pub in archive.publications(set(plugin.guidance_kinds)):
            found, skipped = plugin.extract_guidance(pub, archive.read(pub))
            rows += found
            report.guidance_skipped += skipped
            report.guidance_documents += bool(found)
        guidance = guidance_table(rows)
        report.guidance = len(guidance)
        save_guidance(plugin.ticker, guidance, root)
    return table, report


@dataclass
class MarketReport:
    prices: int = 0  # Tiingo days now stored
    first: str = ""
    last: str = ""
    rates: dict[str, int] = field(default_factory=dict)  # series -> observations stored
    errors: list[str] = field(default_factory=list)


def update_market(
    ticker: str, since: str = "2000-01-01", root: str | Path | None = None, fetcher: Fetcher | None = None
) -> MarketReport:
    """Download daily prices (Tiingo) for ``ticker`` and the shared rates (Treasury, ECB) since ``since``.

    Prices are re-downloaded in one request each time (dividend adjustments change the whole adjusted series);
    completed Treasury years are cached. A missing Tiingo key or a failing provider is reported, not fatal.
    """
    plugin = get_plugin(ticker)
    fetch = fetcher or Fetcher(min_interval=1.0)
    report = MarketReport()
    try:
        new = market_source.tiingo_prices(fetch, plugin.market_symbol or plugin.ticker, since)
        old = load_prices(plugin.ticker, root)
        prices = market.merge(old[old["source"] != "tiingo"], new, ["source", "date"])
        save_prices(plugin.ticker, prices, root)
        report.prices, report.first, report.last = len(new), new["date"].min(), new["date"].max()
    except (FetchError, market.MarketDataError) as exc:
        report.errors.append(f"tiingo: {exc}")
    frames = []
    for name, get in (
        ("treasury", lambda: market_source.treasury(fetch, int(since[:4]), market_dir(root) / "raw")),
        ("ecb", lambda: market_source.ecb(fetch, since)),
    ):
        try:
            frames.append(get())
        except (FetchError, market.MarketDataError) as exc:
            report.errors.append(f"{name}: {exc}")
    if frames:
        rates = market.merge(load_rates(root), pd.concat(frames, ignore_index=True), ["series", "date"])
        save_rates(rates, root)
        report.rates = rates.groupby("series").size().to_dict()
    return report


def import_prices(ticker: str, path: str | Path, source: str = "stooq", root: str | Path | None = None) -> int:
    """Add a price file downloaded by hand (Stooq: stooq.com/q/d/?s=mcd.us, "Download data in csv file")."""
    if source != "stooq":
        raise ValueError(f"unknown price file source {source!r} (supported: stooq)")
    plugin = get_plugin(ticker)
    new = market.parse_stooq(Path(path).read_bytes())
    prices = market.merge(load_prices(plugin.ticker, root), new, ["source", "date"])
    save_prices(plugin.ticker, prices, root)
    return len(new)
