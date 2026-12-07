"""Crawl -> archive -> extract -> store. The only module that combines network, files and parsing."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from .crawl.archive import Archive
from .crawl.http import AccessDenied, Fetcher, FetchError
from .parse.ixbrl import IxbrlError, parse_ixbrl
from .parse.normalize import facts_table
from .registry import get_plugin
from .store import data_dir, save_facts

log = logging.getLogger("finstock.pipeline")

XBRL_KINDS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}


def _blocked_hint(source: str) -> str:
    if source.startswith("edgar"):
        return (
            "SEC refuses clients without a contact address: set FINSTOCK_USER_AGENT, "
            'e.g. "finstock your.name@example.com"'
        )
    return "The site blocks this network (common for cloud servers); run this crawler from a normal connection."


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
    fetch = fetch or Fetcher(min_interval=0.25 if source.startswith("edgar") else 1.0)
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
            resp = fetch.get(ref.url)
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


@dataclass
class ExtractReport:
    documents: int = 0
    facts: int = 0
    skipped: list[str] = field(default_factory=list)


def extract(ticker: str, root: str | Path | None = None) -> tuple[pd.DataFrame, ExtractReport]:
    plugin = get_plugin(ticker)
    archive = Archive(data_dir(root), plugin.ticker)
    concepts = plugin.concepts()
    docs, report = [], ExtractReport()
    for pub in archive.publications(XBRL_KINDS):
        try:
            facts = parse_ixbrl(archive.read(pub))
        except IxbrlError as exc:
            # Filings before mid-2017 are plain HTML with a separate XBRL instance; not supported yet.
            report.skipped.append(f"{pub.kind} {pub.period_end}: {exc}")
            continue
        docs.append((pub, facts))
        report.documents += 1
    table = facts_table(docs, concepts, plugin.fiscal_year_end_month)
    report.facts = len(table)
    save_facts(plugin.ticker, table, root)
    return table, report
