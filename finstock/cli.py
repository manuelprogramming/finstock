"""Command line: ``finstock crawl|import|extract|validate|show|list``."""

from __future__ import annotations

import argparse
import logging
import sys

import pandas as pd

from . import analysis, api, pipeline, validate
from .crawl import edgar
from .crawl.http import Fetcher, FetchError
from .parse import normalize, notes
from .plugin import NOTE_STATEMENTS
from .registry import get_plugin
from .store import load_facts, load_guidance, load_kpis, load_prices, load_rates, load_segments


def _fmt_row(key: str, values: pd.Series, per_share: bool) -> list[str]:
    out = []
    for v in values:
        if pd.isna(v):
            out.append("")
        elif analysis.is_percent(key):
            out.append(f"{v:.1%}")
        elif key in analysis.COUNTS:
            out.append(f"{v:,.0f}")
        elif key in analysis.THOUSANDS:
            out.append(f"{v / 1e3:,.0f}k")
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
        rep = pipeline.crawl(args.ticker, source, args.since, args.data, limit=args.limit, recheck=args.recheck)
        print(f"[{source}] found {rep.found}, downloaded {len(rep.downloaded)}, already archived {rep.skipped}")
        if rep.rechecked:
            print(f"[{source}] rechecked {rep.rechecked} archived documents: {len(rep.revised)} changed")
            for url in rep.revised:
                print(f"[{source}]   changed: {url} (both versions kept; run `finstock extract`)")
        if rep.relabelled:
            print(f"[{source}] corrected the kind or period of {len(rep.relabelled)} archived documents")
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


def cmd_market(args: argparse.Namespace) -> int:
    rep = pipeline.update_market(args.ticker, args.since, args.data)
    if rep.prices:
        print(f"[tiingo] {rep.prices:,} daily prices, {rep.first} to {rep.last}")
    for symbol, n in sorted(rep.benchmarks.items()):
        print(f"[benchmark] {symbol}: {n:,} daily prices")
    for series, n in sorted(rep.rates.items()):
        print(f"[rates] {series}: {n:,} days")
    for err in rep.errors:
        print(f"error: {err}", file=sys.stderr)
    return 1 if rep.errors else 0


def cmd_prices_import(args: argparse.Namespace) -> int:
    for path in args.files:
        n = pipeline.import_prices(args.ticker, path, args.source, args.data)
        print(f"imported {n:,} {args.source} prices from {path}")
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    table, rep = pipeline.extract(args.ticker, args.data)
    print(
        f"parsed {rep.documents} documents -> {rep.facts} facts ({rep.fact_versions} filed values),"
        f" {rep.segment_facts} business-segment facts"
    )
    if rep.kpi_documents or rep.kpi_skipped:
        print(f"read {rep.kpi_documents} documents -> {rep.kpis} operating KPIs")
    for s in rep.kpi_skipped:
        print(f"skipped {s}")
    if rep.guidance_documents or rep.guidance_skipped:
        print(f"read {rep.guidance_documents} outlook sections -> {rep.guidance} guidance statements")
    for s in rep.guidance_skipped:
        print(f"skipped {s}")
    print(f"stored the text of {rep.text_documents} documents ({rep.text_pages:,} pages) for `finstock search`")
    for s in rep.text_errors:
        print(f"unreadable {s}")
    old = [s for s in rep.skipped if s.endswith("not an inline XBRL document")]
    if old:
        first, last = old[0].split()[1].rstrip(":"), old[-1].split()[1].rstrip(":")
        print(f"skipped {len(old)} filings without XBRL ({first} to {last}; SEC filings carry XBRL from 2009)")
    for s in rep.skipped:
        if s not in old:
            print(f"skipped {s}")
    scaled = table[table["note"].str.startswith("scaled")]
    if len(scaled):
        print(f"repaired {len(scaled)} values with filing errors (see the 'note' column in facts.csv)")
    if rep.changes and not any(rep.changes):
        print("no changes since the last extract")
    for c in filter(None, rep.changes):
        print(f"changed since the last extract: {c.summary()}" + ("" if args.changes else " (--changes lists them)"))
        for line in c.lines() if args.changes else []:
            print(f"  {line}")
    return 0


def _annual_tags(facts: pd.DataFrame) -> dict[tuple[str, str], str]:
    """(concept, "FY2025") -> the tag of the annual value (12-month flow or fourth-quarter balance)."""
    annual = facts[(facts["months"] == 12) | (facts["months"].isna() & (facts["fq"] == 4))]
    return {(r.concept, f"FY{r.fy}"): r.tag for r in annual.itertuples()}


def cmd_validate(args: argparse.Namespace) -> int:
    plugin = get_plugin(args.ticker)
    concepts = plugin.concepts()
    facts = load_facts(args.ticker, args.data)
    # Statement identities and year-on-year outliers apply to the statements; the notes get their own checks.
    statements = {k: c for k, c in concepts.items() if c.statement not in NOTE_STATEMENTS}
    annual = normalize.annual(facts, statements)
    quarterly, _ = normalize.quarterly(facts[facts["concept"].isin(statements)], statements)
    checks = (
        validate.statement_checks(annual)
        + validate.statement_checks(quarterly)
        + validate.quarter_checks(facts, concepts)
        + validate.outlier_checks(annual)
    )
    kpis = load_kpis(args.ticker, args.data)
    checks += validate.kpi_checks(kpis, plugin.kpi_rules) + plugin.extra_checks(kpis, facts)
    segments = load_segments(args.ticker, args.data)
    checks += validate.segment_checks(segments, facts)
    checks += validate.release_result_checks(kpis, facts, segments, plugin.result_checks)
    checks += validate.guidance_checks(load_guidance(args.ticker, args.data), plugin.guidance_ranges)
    note_concepts = {k: c for k, c in concepts.items() if c.statement in NOTE_STATEMENTS}
    note_wide = normalize.annual(facts[facts["concept"].isin(note_concepts)], note_concepts)
    is_schedule = note_wide.index.map(lambda k: concepts[k].statement == "schedule") if len(note_wide) else []
    checks += validate.note_checks(
        annual,
        note_wide[~is_schedule] if len(note_wide) else note_wide,
        note_wide[is_schedule] if len(note_wide) else note_wide,
        notes.text_schedule(kpis),
    )
    checks += validate.market_checks(load_prices(args.ticker, args.data), load_rates(args.data), facts)
    if args.edgar and plugin.sec_cik:
        try:
            cf = edgar.company_facts(Fetcher(), plugin.sec_cik)
            checks += validate.edgar_crosscheck(
                annual, cf, concepts, plugin.fiscal_year_end_month, splits=plugin.splits, tags_used=_annual_tags(facts)
            )
        except FetchError as exc:
            print(f"EDGAR cross-check skipped: {exc}", file=sys.stderr)
    checks += validate.coverage_checks(
        kpis, load_guidance(args.ticker, args.data), facts, plugin.coverage, plugin.fiscal_year_end_month
    )
    checks = validate.apply_known(checks, plugin.known_differences | validate.gap_keys(plugin.known_gaps))
    counts = {s: sum(c.status == s for c in checks) for s in ("ok", "warn", "fail")}
    for c in checks:
        if c.status != "ok" or args.verbose:
            print(f"{c.status.upper():4s} {c.period:8s} {c.name}: {c.detail}")
    print(f"{counts['ok']} ok, {counts['warn']} warnings, {counts['fail']} failed")
    restated = [(api.get_restatements(args.ticker, t, args.data)["kind"] == "value").sum() for t in ("facts", "kpis")]
    print(f"{restated[0]} facts and {restated[1]} KPIs restated since first reported (`finstock restatements`)")
    return 1 if counts["fail"] else 0


def cmd_restatements(args: argparse.Namespace) -> int:
    """Values a later filing or report changed, newest change first."""
    table = "kpis" if args.kpis else "facts"
    found = api.get_restatements(args.ticker, table, args.data)
    if args.item:
        found = found[found["item"] == args.item]
    signs = int((found["kind"] == "sign").sum())
    if found.empty or (not args.signs and signs == len(found)):
        print("no restated values" + (f" ({signs} sign corrections: --signs)" if signs else ""))
        return 0
    found = found.sort_values(["filed", "item", "end"], ascending=[False, True, True])
    if not args.signs:
        found = found[found["kind"] != "sign"]
    cols = ["item", "segment", "start", "end", "first_value", "first_filed", "value", "filed", "form", "change"]
    if table == "facts":
        cols = [c for c in cols if c != "segment"] + ["tag_changed"]
    shown = {"display.width": 200, "display.max_rows": args.limit, "display.float_format": "{:,.4g}".format}
    with pd.option_context(*(x for kv in shown.items() for x in kv)):
        print(found[cols].head(args.limit).to_string(index=False))
    shown = f" (first {args.limit} shown)" if len(found) > args.limit else ""
    hidden = "" if args.signs or not signs else f"; {signs} sign corrections (--signs)"
    print(f"{len(found)} restated values{shown}{hidden}")
    return 0


IMPLIED_ROWS = [  # (key, label, format)
    ("price", "Share price", "{:,.2f}"),
    ("enterprise_value", "Enterprise value", "money"),
    ("base_fcf", "Base FCF (3-year margin x trailing revenue)", "money"),
    ("risk_free", "10-year Treasury", "{:.2%}"),
    ("beta_measured", "Beta, 5 years (measured)", "{:.2f}"),
    ("beta", "Beta (adjusted towards 1)", "{:.2f}"),
    ("cost_of_equity", "Cost of equity", "{:.2%}"),
    ("debt_weight", "Debt weight", "{:.1%}"),
    ("wacc", "WACC", "{:.2%}"),
    ("terminal_growth", "Terminal growth", "{:.2%}"),
    ("implied_growth", "Implied FCF growth, years 1-5", "{:+.1%}"),
    ("implied_fcf_cagr_10y", "Implied FCF growth, 10-year average", "{:+.1%}"),
    ("implied_revenue_cagr_10y", "Implied revenue growth (median FCF margin)", "{:+.1%}"),
    ("implied_units_10y", "Implied units in 10 years", "{:,.0f}"),
    ("terminal_share", "Terminal value share", "{:.0%}"),
]


def _cell(value: object, fmt: str) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    if fmt == "money":
        return f"{value / 1e9:,.1f}bn"
    return fmt.format(value)


def print_implied(ticker: str, args: argparse.Namespace) -> None:
    """Reverse DCF: what today's price implies, in both lease views, its sensitivity, and its history."""
    now = api.get_implied(ticker, root=args.data)
    if now.empty:
        print("\n[What the price implies] no prices or statements: run `finstock market` and `finstock extract`")
        return
    rent, lease = now.iloc[0], now.iloc[1]
    print(f"\n[What the price implies] reverse DCF on {rent.date} (cash flow of the 4 quarters to {rent.anchor})")
    print(f"  {'':46s} {'rent in cash flow':>18s} {'lease-adjusted':>15s}")
    for key, label, fmt in IMPLIED_ROWS:
        print(f"  {label:46s} {_cell(rent.get(key), fmt):>18s} {_cell(lease.get(key), fmt):>15s}")
    for view, row in (("rent", rent), ("lease", lease)):
        if row["flags"]:
            print(f"  ({view}) {row['flags']}")
    grids = {view: api.get_implied_sensitivity(ticker, root=args.data, view=view) for view in ("rent", "lease")}
    print("\n  Implied growth by equity risk premium (rows) and terminal growth (columns):")
    columns = grids["rent"].columns
    print(f"  {'':6s} {'rent in cash flow':>27s}  {'lease-adjusted':>27s}")
    print("  " + " " * 6 + ("".join(f"{t:>9.1%}" for t in columns) + "  ") * 2)
    for erp in grids["rent"].index:
        cells = [
            "".join(f"{v:>+9.1%}" if pd.notna(v) else f"{'':>9s}" for v in grids[view].loc[erp])
            for view in ("rent", "lease")
        ]
        print(f"  {erp:>6.1%}" + "  ".join(cells))
    history = api.get_implied_history(ticker, root=args.data)
    if history.empty:
        return
    print("\n[Implied growth on each 10-K filing day] years 1-5, against what followed (rent / lease view)")
    print(f"  {'':18s} {'implied':>17s}   {'realized':>17s}  {'years':>5s}   {'WACC':>5s}  {'price':>8s}"[1:])
    for (day, fy), group in history.groupby(["date", "fy"], sort=True):
        by = group.set_index("view")
        implied = [_cell(by.implied_growth.get(v), "{:+.1%}") for v in ("rent", "lease")]
        later = [_cell(by.realized_growth_5y.get(v), "{:+.1%}") for v in ("rent", "lease")]
        r = by.loc["rent"]
        years = f"{int(r.realized_years)}" if r.realized_years else ""
        print(
            f"  {day} {fy:7s} {implied[0]:>8s} {implied[1]:>8s}   {later[0]:>8s} {later[1]:>8s}  {years:>5s}"
            f"   {r.wacc:5.1%}  {r.price:8,.2f}"
        )


def print_market(ticker: str, labels: dict[str, str], args: argparse.Namespace) -> None:
    """Market behaviour: the snapshot, P/E and EV/EBITDA against their own 10 years, and the event reactions."""
    summary = api.get_market_summary(ticker, root=args.data)
    if summary.empty:
        print("\n[Market behaviour] no prices: run `finstock market` first")
        return
    print(f"\n[Market behaviour] on {summary['date']}")
    for key, value in summary.drop("date").items():
        label = labels.get(key) or f"12-month return over {key.removeprefix('excess_12m_').upper()}"
        if key in ("close", "beta_5y", "above_ma_200"):
            text = f"{value:,.2f}"
        else:
            text = f"{value:.1%}" if key.startswith(("volatility", "spy_volatility")) else f"{value:+.1%}"
        print(f"  {label:42s} {'' if pd.isna(value) else text:>9s}")
    print("\n[Valuation against its own previous 10 years] (percentile: share of those quarters below today)")
    for multiple in ("pe", "ev_ebitda"):
        band = api.get_valuation_bands(ticker, multiple, root=args.data).dropna(subset=["p50"])
        if len(band):
            last = band.iloc[-1]
            print(
                f"  {labels.get(multiple, multiple):30s} {band.index[-1]}  {last.value:6.1f}   10-90%: {last.p10:5.1f}"
                f" - {last.p90:5.1f}   median {last.p50:5.1f}   percentile {last.percentile:4.0%}"
            )
    reactions = api.get_event_reactions(ticker, root=args.data)
    if reactions.empty:
        return
    print("\n[Reaction to events] return over SPY, close before the event day to the day after; then 20 days")
    by_type = reactions.groupby("type")[["excess_event", "excess_drift"]]
    stats = by_type.agg(["count", "mean", lambda x: x.abs().median()])
    for kind, r in stats.iterrows():
        print(
            f"  {kind:9s} {int(r.iloc[0]):4d} events   mean {r.iloc[1]:+6.1%}   typical move (median abs.) "
            f"{r.iloc[2]:5.1%}   next 20 days mean {r.iloc[4]:+6.1%}"
        )
    print("  latest:")
    for r in reactions.tail(args.last or 8).itertuples():
        mixed = " (on a results day)" if r.with_results else ""
        print(f"    {r.date}  {r.type:8s} {r.excess_event:+6.1%}  {str(r.detail)[:70]}{mixed}")


def print_track_record(record: pd.DataFrame, labels: dict[str, str]) -> None:
    """One line per guidance item: years with a result, share within the latest / first guidance, median miss."""
    if record.empty:
        return
    print("\n[Guidance track record]")
    head = ("years", "in latest", "in first", "raised", "cut", "same")
    columns = " ".join(f"{h:>{w}s}" for h, w in zip(head, (5, 9, 8, 6, 4, 4), strict=True))
    print(f"{'':40s} {columns}  median miss")
    for r in record.itertuples():
        miss = "" if pd.isna(r.miss_vs_mid) else f"{r.miss_vs_mid:+.3g}"
        print(
            f"{labels.get(r.item, r.item)[:40]:40s} {r.years:5d} {r.within_latest:9.0%} {r.within_first:8.0%}"
            f" {r.raised:6d} {r.cut:4d} {r.unchanged:4d}  {miss}"
        )


NOTE_TITLES = {"debt": "Debt", "leases": "Leases", "sbc": "Share-based compensation", "tax": "Income taxes"}


def print_notes(ticker: str, labels: dict[str, str], statements: dict[str, str], args: argparse.Namespace) -> None:
    """The 10-K notes (annual): debt, leases, share-based compensation, taxes, employees; the payment schedules by
    year after each fiscal year end; and the metrics built on them."""
    table = api.get_notes(ticker, "annual", args.data)
    print("Notes to the financial statements (10-K)")
    print_table(table, labels, args.last, {k: NOTE_TITLES.get(statements.get(k, ""), "Employees") for k in table.index})
    sched = api.get_schedules(ticker, args.data)
    if len(sched):
        print("\nAmounts due by year after the fiscal year end (undiscounted)")
        flat = sched.copy()
        flat.index = [f"{s}:{d}" for s, d in sched.index]
        sections = {f"{s}:{d}": notes.SCHEDULE_LABELS[s] for s, d in sched.index}
        print_table(flat, {k: k.split(":")[1] for k in flat.index}, args.last, sections)
    print("\nMetrics from the notes")
    print_table(api.get_note_metrics(ticker, args.data), labels, args.last, None)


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
    if args.kpis or args.results:
        kpi_facts = api.get_kpi_facts(args.ticker, args.data)
        kpi_facts = kpi_facts[~notes.is_note_kpi(kpi_facts["kpi"])]  # 10-K text values: shown with --notes
        wide = api.get_kpis(args.ticker, freq, args.data)
        wide = wide[~notes.is_note_kpi(wide.index.get_level_values(0))] if len(wide) else wide
        results = set(kpi_facts.loc[kpi_facts["source_table"].isin(plugin.result_tables), "kpi"])
        is_result = wide.index.get_level_values(0).isin(results) if not wide.empty else []
    if args.kpis:
        print()
        print_kpis(wide[~is_result] if len(wide) else wide, kpi_facts, labels, args)
    if args.results:
        print()
        units = dict(zip(kpi_facts["kpi"], kpi_facts["unit"], strict=False))
        if not any(is_result):
            print("no segment results from the releases (run `finstock extract`; not every company plugin reads them)")
        else:
            ordered = plugin.kpi_labels | plugin.segment_labels | labels  # the plugin's KPI order first
            _print_blocks("Results from the releases", wide[is_result], units, ordered, args.last)
    if args.notes:
        print()
        print_notes(args.ticker, labels, statements, args)
    if args.guidance:
        print()
        print_guidance(
            api.get_guidance_vs_actual(args.ticker, args.data), labels | api.guidance_labels(args.ticker), args.last
        )
    if args.valuation:
        print()
        valuation = api.get_valuation(args.ticker, freq, args.data)
        if valuation.empty:
            print("no valuation: run `finstock market` first (needs TIINGO_API_KEY)")
        else:
            print_table(valuation, labels, args.last, None)
    if args.quality:
        print("\n[Business quality] (money in millions, per-unit figures in thousands)")
        print_table(api.get_quality(args.ticker, args.data), labels, args.last, None)
        print_track_record(api.get_guidance_record(args.ticker, args.data), labels | api.guidance_labels(args.ticker))
    if args.market:
        print_market(args.ticker, labels, args)
    if args.implied:
        print_implied(args.ticker, args)
    if args.segments:
        print()
        print_segments(api.get_segments(args.ticker, freq, args.data), labels, args)
    return 0


def _fmt_range(low: float, high: float, unit: str) -> str:
    def one(v: float) -> str:
        if unit == "usd":
            return f"${v / 1e9:,.2f}bn" if abs(v) >= 1e9 else f"${v / 1e6:,.0f}m"
        if unit == "pure":
            return f"{v:.1%}"
        return f"{v:,.0f}"

    if pd.isna(low) and pd.isna(high):
        return ""
    if pd.isna(high):
        return f">= {one(low)}"
    if pd.isna(low):
        return f"<= {one(high)}"
    return one(low) if low == high else f"{one(low)} to {one(high)}"


def print_guidance(table: pd.DataFrame, labels: dict[str, str], last: int) -> None:
    """Guidance against results: per item, the first and latest guidance for each year and the reported value."""
    if table.empty:
        print("no guidance extracted (run `finstock extract`; not every company plugin reads it)")
        return
    header = ["Guidance", "FY", "first", "latest", "revised", "actual", "result"]
    rows = []
    for item, group in table.groupby("item", sort=False):
        group = group.tail(last) if last else group
        rows.append([f"[{labels.get(item, item)}]"] + [""] * (len(header) - 1))
        for r in group.itertuples():
            actual = "" if pd.isna(r.actual) else _fmt_range(r.actual, r.actual, r.unit)
            rows.append(
                [
                    "",
                    str(r.fy),
                    _fmt_range(r.first_low, r.first_high, r.unit),
                    _fmt_range(r.latest_low, r.latest_high, r.unit),
                    f"{r.revisions}x" if r.revisions else "",
                    actual,
                    r.vs_latest,
                ]
            )
    widths = [max(len(r[i]) for r in rows + [header]) for i in range(len(header))]
    print("  ".join(h.ljust(widths[i]) if i in (0, 6) else h.rjust(widths[i]) for i, h in enumerate(header)))
    for r in rows:
        print("  ".join(c.ljust(widths[i]) if i in (0, 6) else c.rjust(widths[i]) for i, c in enumerate(r)))


def print_segments(wide: pd.DataFrame, labels: dict[str, str], args: argparse.Namespace) -> None:
    """Business-segment results in millions, one block per concept with a row per segment."""
    if wide.empty:
        print("no business-segment data extracted (run `finstock extract`)")
        return
    units = {k: "pure" if k == "operating_margin" else "usd" for k in wide.index.get_level_values(0)}
    _print_blocks("Business segments", wide, units, labels, args.last)


def print_kpis(wide: pd.DataFrame, facts: pd.DataFrame, labels: dict[str, str], args: argparse.Namespace) -> None:
    """Operating KPIs, one block per KPI with a row per segment. Countries only with --countries."""
    if wide.empty:
        print("no operating KPIs extracted (run `finstock extract`; not every company plugin reads them)")
        return
    wide = wide if args.countries else wide[~wide.index.get_level_values(1).str.contains("/", regex=False)]
    units = dict(zip(facts["kpi"], facts["unit"], strict=False))
    _print_blocks("Operating KPIs", wide, units, labels, args.last)


def _print_blocks(title: str, wide: pd.DataFrame, units: dict[str, str], labels: dict[str, str], last: int) -> None:
    """(key, segment) x period as one block per key with a row per segment, in the plugin's label order."""
    wide = wide.iloc[:, -last:] if last else wide
    header = [title] + list(wide.columns)
    rows: list[list[str]] = []
    rank = {key: i for i, key in enumerate(labels)}  # plugins list KPIs and segments in display order
    keys = sorted(dict.fromkeys(wide.index.get_level_values(0)), key=lambda k: (rank.get(k, len(rank)), k))
    for key in keys:
        block = wide.loc[key].dropna(how="all")
        if block.empty:
            continue
        rows.append([f"[{labels.get(key, key)}]"] + [""] * len(wide.columns))
        # Each segment followed by its countries, the total last.
        order = sorted(block.index, key=lambda s: (rank.get(s.split("/")[0], len(rank)), s.split("/")[0], s))
        for seg in order:
            name = labels.get(seg, seg) if "/" not in seg else "  " + seg.split("/", 1)[1]
            rows.append([name] + [_fmt_kpi(v, units.get(key, "")) for v in block.loc[seg]])
    widths = [max(len(r[i]) for r in rows + [header]) for i in range(len(header))]
    print("  ".join(h.ljust(widths[0]) if i == 0 else h.rjust(widths[i]) for i, h in enumerate(header)))
    for r in rows:
        print("  ".join(c.ljust(widths[0]) if i == 0 else c.rjust(widths[i]) for i, c in enumerate(r)))


def _fmt_kpi(value: float, unit: str) -> str:
    if pd.isna(value):
        return ""
    if unit == "pure":
        return f"{value:.1%}"
    if unit == "usd":
        return f"{value / 1e6:,.0f}"
    if unit == "usd/shares":
        return f"{value:.2f}"
    return f"{value:,.0f}"


def cmd_search(args: argparse.Namespace) -> int:
    hits = api.search_documents(args.ticker, args.pattern, args.kind or None, args.since, args.data)
    if hits.empty:
        print("no matches (run `finstock extract` first to store the documents' text)")
        return 0
    shown = hits.head(args.limit) if args.limit else hits
    for r in shown.itertuples():
        print(f"{r.date}  {r.kind}  {r.title[:70]}  (p. {r.page})")
        print(f"    {r.snippet}")
        print(f"    {r.url}")
    print(
        f"{len(hits)} matches in {hits['url'].nunique()} documents"
        + (f", first {len(shown)} shown" if len(shown) < len(hits) else "")
    )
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
    p.add_argument(
        "--recheck",
        action="store_true",
        help="fetch archived website documents again and keep a new version where the text changed (slow)",
    )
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

    p = sub.add_parser("market", help="download daily prices (Tiingo) and rates (US Treasury, ECB)")
    p.add_argument("ticker")
    p.add_argument("--since", default="2000-01-01", help="ISO date of the first day to download")
    p.set_defaults(func=cmd_market)

    p = sub.add_parser("prices-import", help="add a price file downloaded by hand (Stooq CSV)")
    p.add_argument("ticker")
    p.add_argument("files", nargs="+")
    p.add_argument("--source", default="stooq", choices=["stooq"])
    p.set_defaults(func=cmd_prices_import)

    p = sub.add_parser("extract", help="parse archived filings into facts.csv")
    p.add_argument("ticker")
    p.add_argument(
        "--changes", action="store_true", help="list every value added, removed or changed since the last run"
    )
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("validate", help="plausibility checks (and EDGAR cross-check)")
    p.add_argument("ticker")
    p.add_argument("--no-edgar", dest="edgar", action="store_false")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("restatements", help="values whose latest report differs from the first one")
    p.add_argument("ticker")
    p.add_argument("--kpis", action="store_true", help="operating KPIs instead of statement and note facts")
    p.add_argument("--item", help="one concept or KPI key, e.g. revenue")
    p.add_argument("--signs", action="store_true", help="also list sign corrections (a filing's sign error set right)")
    p.add_argument("--limit", type=int, default=60, help="print at most this many (default 60)")
    p.set_defaults(func=cmd_restatements)

    p = sub.add_parser("show", help="print statements and metrics")
    p.add_argument("ticker")
    p.add_argument("--quarterly", action="store_true")
    p.add_argument("--metrics", action="store_true")
    p.add_argument("--kpis", action="store_true", help="operating KPIs from the earnings releases")
    p.add_argument("--countries", action="store_true", help="with --kpis: restaurant counts by country too")
    p.add_argument("--segments", action="store_true", help="revenue, operating income, ... per business segment")
    p.add_argument("--valuation", action="store_true", help="price, market cap, P/E, EV/EBITDA, yields")
    p.add_argument(
        "--market",
        action="store_true",
        help="returns, momentum, vs SPY and peers, volatility, beta, valuation bands, reactions to events",
    )
    p.add_argument(
        "--quality", action="store_true", help="ROIC (both lease views), growth split, unit economics, guidance record"
    )
    p.add_argument(
        "--implied",
        action="store_true",
        help="reverse DCF: the growth the price implies (both lease views), sensitivity, history since FY2010",
    )
    p.add_argument("--guidance", action="store_true", help="outlook statements against reported results")
    p.add_argument(
        "--notes", action="store_true", help="10-K notes: debt, leases, share-based pay, taxes, schedules by year"
    )
    p.add_argument(
        "--results", action="store_true", help="segment revenues, margins and currency effects from the releases"
    )
    p.add_argument("--last", type=int, default=10, help="number of periods (0 = all)")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("search", help="find a word or regex in the text of every archived document")
    p.add_argument("ticker")
    p.add_argument("pattern", help='case-insensitive regular expression, e.g. "loyalty|digital"')
    p.add_argument("--kind", action="append", help="document kind (repeatable): transcript, annual_report, ...")
    p.add_argument("--since", default="", help="only documents dated on/after this ISO date")
    p.add_argument("--limit", type=int, default=20, help="matches to print (0 = all)")
    p.set_defaults(func=cmd_search)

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
