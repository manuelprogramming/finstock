"""Crawl -> archive -> extract -> store. The only module that combines network, files and parsing."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

from .crawl import market as market_source
from .crawl import wayback
from .crawl.archive import Archive
from .crawl.http import AccessDenied, Fetcher, FetchError
from .crawl.irsite import classify
from .crawl.irsite import period_end as period_from_name
from .models import Publication, PublicationRef
from .parse import changes, market
from .parse import text as doc_text
from .parse.changes import Changes
from .parse.guidance import guidance_table
from .parse.ixbrl import IxbrlError, parse_xbrl
from .parse.kpis import kpi_versions, latest_kpis
from .parse.normalize import fact_versions, latest_facts, latest_segments, segment_fact_versions
from .registry import get_plugin
from .store import (
    data_dir,
    facts_path,
    guidance_path,
    kpis_path,
    load_benchmarks,
    load_prices,
    load_rates,
    market_dir,
    save_benchmarks,
    save_documents,
    save_facts,
    save_guidance,
    save_kpis,
    save_prices,
    save_rates,
    save_segments,
    save_versions,
    segments_path,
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
    relabelled: list[str] = field(default_factory=list)  # archived documents whose kind or period was corrected
    rechecked: int = 0  # archived website documents fetched again (``recheck``)
    revised: list[str] = field(default_factory=list)  # of those, the ones whose text had changed
    errors: list[str] = field(default_factory=list)


def crawl(
    ticker: str,
    source: str = "edgar",
    since: str = "",
    root: str | Path | None = None,
    fetch: Fetcher | None = None,
    limit: int | None = None,
    recheck: bool = False,
) -> CrawlReport:
    """Download the publications ``source`` lists that are not archived yet. ``recheck`` (website documents only):
    fetch the archived ones again and keep a new version where the text changed; SEC filings and Wayback captures
    never change, a filing is corrected by an amendment."""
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
        # A cut-off Wayback copy is fetched again (another capture may be whole); imported files are never replaced.
        if ref.url in archive and (archive.get(ref.url).source != "wayback" or archive.complete(ref.url)):
            if archive.relabel(ref):
                report.relabelled.append(ref.url)
            report.skipped += 1
            if recheck and archive.get(ref.url).source == "ir":
                try:
                    _recheck(fetch, archive, ref, report)
                except AccessDenied as exc:
                    report.errors.append(f"{exc}. {_blocked_hint(source)}")
                    break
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
        content, content_type = resp.content, resp.content_type
        if source == "wayback" and not wayback.is_complete(content, ref.url):
            content, content_type = _whole_capture(fetch, ref, content, content_type, report)
            if ref.url in archive and not wayback.is_complete(content, ref.url):
                continue  # already stored, and no capture is any better
        archive.add(plugin.classify_download(ref, content), content, content_type)
        report.downloaded.append(ref.url)
        log.info("downloaded %s %s", ref.kind, ref.url)
    if report.relabelled:
        archive.save()
    return report


def _recheck(fetch: Fetcher, archive: Archive, ref: PublicationRef, report: CrawlReport) -> None:
    """Fetch an archived website document again; a changed text (not only markup) is kept as a new version. A failed
    fetch is noted and the next document tried; a refusal (``AccessDenied``) ends the crawl."""
    try:
        resp = fetch.get(ref.fetch_url or ref.url)
    except FetchError as exc:
        report.errors.append(f"recheck: {exc}")
        return
    report.rechecked += 1
    old = archive.get(ref.url)
    if hashlib.sha256(resp.content).hexdigest() == old.sha256:
        return
    if _text(resp.content, ref.url) == _text(archive.read(old), ref.url):
        return
    archive.revise(ref, resp.content, resp.content_type, date.today().isoformat())
    report.revised.append(ref.url)
    log.info("changed since archived: %s %s", ref.kind, ref.url)


def _text(content: bytes, url: str) -> str:
    """The words of a document, whitespace collapsed: what a reader would see change. A page that is neither PDF
    nor HTML compares as its bytes."""
    try:
        if doc_text.is_pdf(content):
            pages = doc_text.document_text(content, "x.pdf")
        elif b"<html" in content[:4096].lower() or url.lower().endswith((".htm", ".html")):
            pages = doc_text.paragraphs(content)
        else:
            pages = []
    except Exception:  # unreadable text: compare the bytes
        pages = []
    words = " ".join(" ".join(pages).split())
    return words or hashlib.sha256(content).hexdigest()


def _whole_capture(
    fetch: Fetcher, ref: PublicationRef, content: bytes, content_type: str, report: CrawlReport
) -> tuple[bytes, str]:
    """Another capture of a document whose archived copy is cut off, if the Wayback Machine has a whole one;
    otherwise the cut-off copy, noted in the report."""
    try:
        for snapshot in wayback.alternative_captures(fetch, ref.url, ref.fetch_url or ""):
            resp = fetch.get(snapshot)
            if wayback.is_complete(resp.content, ref.url):
                log.info("whole copy of %s at %s", ref.url, snapshot)
                return resp.content, resp.content_type
    except FetchError as exc:
        report.errors.append(str(exc))
    report.errors.append(f"{ref.url}: every archived copy is cut off ({len(content) // 1024} KB kept)")
    return content, content_type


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
    fact_versions: int = 0  # every value each filing gave (fact_versions.csv)
    skipped: list[str] = field(default_factory=list)
    segment_facts: int = 0
    kpi_documents: int = 0
    kpis: int = 0
    kpi_skipped: list[str] = field(default_factory=list)
    guidance_documents: int = 0
    guidance: int = 0
    guidance_skipped: list[str] = field(default_factory=list)
    text_documents: int = 0
    text_pages: int = 0
    text_errors: list[str] = field(default_factory=list)
    changes: list[Changes] = field(default_factory=list)  # against the tables this run replaced


def _folder(url: str) -> str:
    return url.rsplit("/", 1)[0]


def _is_instance_url(url: str) -> bool:
    return url.lower().endswith(".xml")


def extract(ticker: str, root: str | Path | None = None) -> tuple[pd.DataFrame, ExtractReport]:
    plugin = get_plugin(ticker)
    archive = Archive(data_dir(root), plugin.ticker)
    concepts = plugin.concepts()
    docs, report = [], ExtractReport()
    # PDF copies of the filings (from the IR site or the Wayback Machine) carry no XBRL.
    pubs = [p for p in archive.publications(XBRL_KINDS) if not p.path.lower().endswith(".pdf")]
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
    versions = fact_versions(docs, concepts, plugin.fiscal_year_end_month, plugin.splits)
    save_versions(plugin.ticker, "facts", versions, root)
    table = latest_facts(versions)
    report.facts, report.fact_versions = len(table), len(versions)
    _save(report, "facts", facts_path(plugin.ticker, root), lambda: save_facts(plugin.ticker, table, root))
    seg_versions = segment_fact_versions(docs, concepts, plugin.segment_key, plugin.fiscal_year_end_month)
    save_versions(plugin.ticker, "segments", seg_versions, root)
    segments = latest_segments(seg_versions)
    report.segment_facts = len(segments)
    _save(report, "segments", segments_path(plugin.ticker, root), lambda: save_segments(plugin.ticker, segments, root))
    # One pass over the releases: a document read for its KPIs and its outlook is read (and parsed) once.
    kpi_rows, guidance_rows = [], []
    kinds = set(plugin.kpi_kinds) | set(plugin.guidance_kinds)
    # Earlier versions of documents a website changed in place give earlier KPI versions; their outlook is not read
    # again (guidance keeps the statements of each report once, from its current version).
    for pub in archive.publications(kinds, replaced=True) if kinds else []:
        content = archive.read(pub)
        if pub.replaced and pub.kind not in plugin.kpi_kinds:
            continue
        if pub.kind in plugin.kpi_kinds:
            found, skipped = plugin.extract_kpis(pub, content)
            kpi_rows += found
            report.kpi_skipped += skipped
            report.kpi_documents += bool(found)
        if pub.kind in plugin.guidance_kinds and not pub.replaced:
            found, skipped = plugin.extract_guidance(pub, content)
            guidance_rows += found
            report.guidance_skipped += skipped
            report.guidance_documents += bool(found)
    if plugin.kpi_kinds:
        found = kpi_versions(kpi_rows)
        save_versions(plugin.ticker, "kpis", found, root)
        kpis = latest_kpis(found)
        report.kpis = len(kpis)
        _save(report, "kpis", kpis_path(plugin.ticker, root), lambda: save_kpis(plugin.ticker, kpis, root))
    documents = extract_texts(archive, report)
    if plugin.guidance_kinds:
        guidance = guidance_table(guidance_rows)
        # A website document listed without a date: the date it gives itself (``extract_texts``).
        dated = documents.loc[documents["published"] != "", ["url", "published"]].drop_duplicates("url")
        undated = guidance["filed"].fillna("") == ""
        guidance.loc[undated, "filed"] = guidance.loc[undated, "url"].map(dated.set_index("url")["published"])
        report.guidance = len(guidance)
        _save(
            report, "guidance", guidance_path(plugin.ticker, root), lambda: save_guidance(plugin.ticker, guidance, root)
        )
    save_documents(plugin.ticker, documents, root)
    return table, report


def _save(report: ExtractReport, table: str, path: Path, save: Callable[[], object]) -> None:
    """Write a table and note what changed against the one it replaces (nothing on the first run)."""
    old = pd.read_csv(path, dtype=str) if path.exists() else None
    save()
    if old is not None:
        report.changes.append(changes.compare(table, old, pd.read_csv(path, dtype=str)))


def extract_texts(archive: Archive, report: ExtractReport) -> pd.DataFrame:
    """Plain text of every archived document, stored once per content (``text/<sha256>.txt``, pages separated by
    form feeds) and indexed in ``documents.csv``. A text already stored is not extracted again."""
    folder = archive.root / "text"
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for pub in archive.publications():
        target = folder / f"{pub.sha256}.txt"
        note = ""
        if target.exists():
            pages = target.read_text().split(doc_text.PAGE_BREAK)
        else:
            try:
                pages = doc_text.document_text(archive.read(pub), pub.path)
            except Exception as exc:  # a broken PDF must not stop the run
                report.text_errors.append(f"{pub.url}: {exc}")
                pages, note = [], f"unreadable: {exc}"
            if pages:
                tmp = target.with_suffix(".part")
                tmp.write_text(doc_text.PAGE_BREAK.join(pages))
                tmp.replace(target)
        note = note or doc_text.note_for(pages, pub.path)
        published = pub.published or ""
        if not published and (published := doc_text.header_date(pages, pub.period_end or "")):
            note = "; ".join(filter(None, [note, "date read from the document"]))
        report.text_documents += bool(pages)
        report.text_pages += len(pages)
        rows.append(
            {
                "url": pub.url,
                "kind": pub.kind,
                "source": pub.source,
                "title": pub.title,
                "period_end": pub.period_end or "",
                "published": published,
                "pages": len(pages),
                "chars": sum(len(p) for p in pages),
                "text_path": f"text/{pub.sha256}.txt" if pages else "",
                "note": note,
            }
        )
    return pd.DataFrame(rows, columns=doc_text.DOCUMENT_COLUMNS)


@dataclass
class MarketReport:
    prices: int = 0  # Tiingo days now stored
    first: str = ""
    last: str = ""
    rates: dict[str, int] = field(default_factory=dict)  # series -> observations stored
    benchmarks: dict[str, int] = field(default_factory=dict)  # symbol -> days stored
    errors: list[str] = field(default_factory=list)


def update_market(
    ticker: str, since: str = "2000-01-01", root: str | Path | None = None, fetcher: Fetcher | None = None
) -> MarketReport:
    """Download daily prices (Tiingo) for ``ticker``, the shared benchmarks (SPY) and rates (Treasury, ECB) since
    ``since``.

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
    for symbol in market.BENCHMARKS if not report.errors else ():  # without a Tiingo key: reported once above
        try:
            new = market_source.tiingo_prices(fetch, symbol, since).assign(symbol=symbol)
            old = load_benchmarks(root)
            kept = old[(old["symbol"] != symbol) | (old["source"] != "tiingo")]
            save_benchmarks(market.merge(kept, new, ["symbol", "source", "date"])[market.BENCHMARK_COLUMNS], root)
            report.benchmarks[symbol] = len(new)
        except (FetchError, market.MarketDataError) as exc:
            report.errors.append(f"tiingo {symbol}: {exc}")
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
