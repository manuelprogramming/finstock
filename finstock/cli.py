"""Command line: ``finstock crawl|import|extract|validate|show|list``."""

from __future__ import annotations

import argparse
import logging
import sys

import pandas as pd

from . import analysis, api, pipeline, validate
from .crawl import edgar
from .crawl.http import Fetcher, FetchError
from .parse import normalize
from .registry import get_plugin
from .store import load_facts


def _fmt_row(key: str, values: pd.Series, per_share: bool) -> list[str]:
    out = []
    for v in values:
        if pd.isna(v):
            out.append("")
        elif analysis.is_percent(key):
            out.append(f"{v:.1%}")
        elif per_share or key in analysis.RATIOS:
            out.append(f"{v:.2f}")
        else:
            out.append(f"{v / 1e6:,.0f}")
    return out


def print_table(df: pd.DataFrame, labels: dict[str, str], last: int, statements: dict[str, str] | None = None) -> None:
    df = df.iloc[:, -last:] if last else df
    rows, current = [], None
    for key in df.index:
        section = (statements or {}).get(key)
        if section and section != current:
            rows.append([f"[{section}]"] + [""] * len(df.columns))
            current = section
        per_share = section == "per_share" and not key.startswith("shares_")
        rows.append([labels.get(key, key)] + _fmt_row(key, df.loc[key], per_share))
    header = [""] + list(df.columns)
    widths = [max(len(str(r[i])) for r in rows + [header]) for i in range(len(header))]
    print("  ".join(h.ljust(widths[0]) if i == 0 else h.rjust(widths[i]) for i, h in enumerate(header)))
    for r in rows:
        print("  ".join(c.ljust(widths[0]) if i == 0 else c.rjust(widths[i]) for i, c in enumerate(r)))


def cmd_crawl(args: argparse.Namespace) -> int:
    plugin = get_plugin(args.ticker)
    sources = plugin.sources() if args.source == "all" else [args.source]
    rc = 0
    for source in sources:
        rep = pipeline.crawl(args.ticker, source, args.since, args.data, limit=args.limit)
        print(f"[{source}] found {rep.found}, downloaded {len(rep.downloaded)}, already archived {rep.skipped}")
        for err in rep.errors:
            print(f"[{source}] error: {err}", file=sys.stderr)
            rc = 1
    return rc


def cmd_import(args: argparse.Namespace) -> int:
    if args.url and len(args.files) > 1:
        raise ValueError("--url names one document; import files one at a time when giving it")
    for path in args.files:
        pub, new = pipeline.import_file(
            args.ticker, path, args.kind, args.url, args.period_end, args.published, args.title, args.data
        )
        state = "imported" if new else "already archived"
        print(f"{state}: {pub.kind} {pub.period_end or '-'} {pub.title} ({pub.url})")
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    table, rep = pipeline.extract(args.ticker, args.data)
    print(f"parsed {rep.documents} documents -> {rep.facts} facts")
    for s in rep.skipped:
        print(f"skipped {s}")
    scaled = table[table["note"].str.startswith("scaled")]
    if len(scaled):
        print(f"repaired {len(scaled)} values with filing errors (see the 'note' column in facts.csv)")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    plugin = get_plugin(args.ticker)
    concepts = plugin.concepts()
    facts = load_facts(args.ticker, args.data)
    annual = normalize.annual(facts, concepts)
    quarterly, _ = normalize.quarterly(facts, concepts)
    checks = (
        validate.statement_checks(annual)
        + validate.statement_checks(quarterly)
        + validate.quarter_checks(facts, concepts)
        + validate.outlier_checks(annual)
    )
    if args.edgar and plugin.sec_cik:
        try:
            cf = edgar.company_facts(Fetcher(), plugin.sec_cik)
            checks += validate.edgar_crosscheck(annual, cf, concepts, plugin.fiscal_year_end_month)
        except FetchError as exc:
            print(f"EDGAR cross-check skipped: {exc}", file=sys.stderr)
    counts = {s: sum(c.status == s for c in checks) for s in ("ok", "warn", "fail")}
    for c in checks:
        if c.status != "ok" or args.verbose:
            print(f"{c.status.upper():4s} {c.period:8s} {c.name}: {c.detail}")
    print(f"{counts['ok']} ok, {counts['warn']} warnings, {counts['fail']} failed")
    return 1 if counts["fail"] else 0


def cmd_show(args: argparse.Namespace) -> int:
    plugin = get_plugin(args.ticker)
    labels = api.labels(args.ticker)
    statements = {k: c.statement for k, c in plugin.concepts().items()}
    freq = "quarterly" if args.quarterly else "annual"
    print(f"{plugin.name} ({plugin.ticker}), {plugin.currency} millions except per-share data\n")
    print_table(api.get_financials(args.ticker, freq, args.data), labels, args.last, statements)
    if args.metrics:
        print()
        print_table(api.get_metrics(args.ticker, freq, args.data), labels, args.last, None)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    for c in api.list_companies():
        print(f"{c['ticker']:6s} {c['name']} ({c['currency']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="finstock", description=__doc__)
    parser.add_argument("--data", help="data folder (default: $FINSTOCK_DATA or ./data)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("crawl", help="download publications into the raw archive")
    p.add_argument("ticker")
    p.add_argument("--source", default="edgar", choices=["edgar", "edgar-8k", "ir", "wayback", "all"])
    p.add_argument("--since", default="", help="only publications for periods ending on/after this ISO date")
    p.add_argument("--limit", type=int, help="download at most this many new documents")
    p.set_defaults(func=cmd_crawl)

    p = sub.add_parser("import", help="add documents downloaded by hand (e.g. from an IR site that blocks crawlers)")
    p.add_argument("ticker")
    p.add_argument("files", nargs="+")
    p.add_argument("--kind", help="presentation, annual_report, ... (default: guessed from the file name)")
    p.add_argument("--url", help="where the document was downloaded from; later crawls then skip it")
    p.add_argument("--period-end", help="ISO date the document reports on (default: year in the file name)")
    p.add_argument("--published", help="ISO date it was published")
    p.add_argument("--title")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("extract", help="parse archived filings into facts.csv")
    p.add_argument("ticker")
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("validate", help="plausibility checks (and EDGAR cross-check)")
    p.add_argument("ticker")
    p.add_argument("--no-edgar", dest="edgar", action="store_false")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("show", help="print statements and metrics")
    p.add_argument("ticker")
    p.add_argument("--quarterly", action="store_true")
    p.add_argument("--metrics", action="store_true")
    p.add_argument("--last", type=int, default=10, help="number of periods (0 = all)")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("list", help="companies with a crawler")
    p.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    try:
        return args.func(args)
    except (KeyError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
