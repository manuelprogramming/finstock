"""Public interface for other applications (e.g. emfin). Reads extracted data only; never touches the network.

>>> from finstock import api
>>> api.get_financials("MCD")             # concept x FY2016..FY2025
>>> api.get_financials("MCD", "quarterly")
>>> api.get_metrics("MCD")
>>> api.get_kpis("MCD")                   # comparable sales, systemwide sales, restaurant counts by segment
>>> api.get_segments("MCD")               # revenue, operating income, capex, ... per business segment
>>> api.get_guidance_vs_actual("MCD")     # outlook statements (capex, tax rate, margin, ...) against results
>>> api.search_documents("MCD", "loyalty", ["transcript"])   # text of transcripts, decks, letters, filings
>>> api.get_restatements("MCD")          # values a later filing changed: first report against the latest
>>> api.get_financials("MCD", as_of="2019-03-01")   # point in time: only what was filed by then
>>> api.get_benchmark("SPY")             # S&P 500 ETF daily prices, for beta and relative strength
>>> api.get_quality("MCD")                # ROIC (both lease views), growth split, unit economics
>>> api.get_guidance_record("MCD")        # how often guidance was met, raised or cut
>>> api.get_market_summary("MCD")         # returns, momentum, vs SPY and peers, volatility, beta, drawdowns
>>> api.get_event_reactions("MCD")        # the stock against SPY around releases, guidance changes, targets
>>> api.get_valuation("MCD")              # price, market cap, P/E, EV/EBITDA, yields (needs `finstock market`)
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import analysis, valuation
from .analysis import behaviour
from .analysis import leases as lease_tables
from .analysis import quality as quality_tables
from .parse import guidance as guidance_tables
from .parse import kpis as kpi_tables
from .parse import market, normalize, notes
from .parse import text as doc_text
from .parse import versions as version_tables
from .plugin import NOTE_STATEMENTS
from .registry import get_plugin, tickers
from .store import (
    data_dir,
    load_benchmarks,
    load_documents,
    load_facts,
    load_guidance,
    load_kpis,
    load_prices,
    load_rates,
    load_segments,
    load_versions,
    versions_path,
)
from .valuation import inputs as valuation_inputs
from .valuation import reverse_dcf

__all__ = [
    "get_facts",
    "get_documents",
    "get_financials",
    "get_guidance",
    "get_guidance_vs_actual",
    "get_kpis",
    "get_kpi_facts",
    "get_metrics",
    "get_note_metrics",
    "get_notes",
    "get_schedules",
    "get_prices",
    "get_rates",
    "get_quality",
    "get_price_history",
    "get_market_summary",
    "get_valuation_bands",
    "get_events",
    "get_event_reactions",
    "get_guidance_record",
    "get_benchmark",
    "get_restatements",
    "get_segment_facts",
    "get_segments",
    "get_valuation",
    "search_documents",
    "labels",
    "list_companies",
]


# ``as_of`` (ISO date) on the functions below: the data as known at the end of that day, from the documents filed by
# then and as they first reported it (a later restatement is not seen). None is today's view, restatements included.


def _facts(ticker: str, root: str | Path | None, as_of: str | None) -> pd.DataFrame:
    if as_of is None:
        return load_facts(ticker, root)
    return normalize.latest_facts(load_versions(ticker, "facts", root), as_of)


def _kpis(ticker: str, root: str | Path | None, as_of: str | None) -> pd.DataFrame:
    if as_of is None:
        return load_kpis(ticker, root)
    if not versions_path(ticker, "kpis", root).exists() and not get_plugin(ticker).kpi_kinds:
        return load_kpis(ticker, root)  # the company has no KPI readers
    return kpi_tables.latest_kpis(load_versions(ticker, "kpis", root), as_of)


def _segments(ticker: str, root: str | Path | None, as_of: str | None) -> pd.DataFrame:
    if as_of is None:
        return load_segments(ticker, root)
    return normalize.latest_segments(load_versions(ticker, "segments", root), as_of)


def _until(daily: pd.DataFrame, as_of: str | None) -> pd.DataFrame:
    """Daily rows (prices, rates) up to and including ``as_of``. Adjusted closes keep today's adjustment: a later
    split or dividend changes the old ``adj_close``, so a point-in-time model uses ``close``."""
    return daily if as_of is None else daily[daily["date"] <= as_of]


def _guidance(ticker: str, root: str | Path | None, as_of: str | None) -> pd.DataFrame:
    guidance = load_guidance(ticker, root)  # every statement is kept with its report: the history already
    return guidance if as_of is None or guidance.empty else guidance[guidance["filed"] <= as_of].reset_index(drop=True)


def list_companies() -> list[dict[str, str]]:
    out = []
    for t in tickers():
        p = get_plugin(t)
        out.append({"ticker": p.ticker, "name": p.name, "currency": p.currency})
    return out


def get_facts(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Long table of every extracted value with its source document, XBRL tag and filing date."""
    return _facts(ticker, root, as_of)


def _statement_concepts(ticker: str, notes: bool) -> dict:
    concepts = get_plugin(ticker).concepts()
    return {k: c for k, c in concepts.items() if (c.statement in NOTE_STATEMENTS) == notes}


def get_financials(
    ticker: str, freq: str = "annual", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Statements as concept x period. ``freq`` is "annual" (FY2025, ...) or "quarterly" (2025Q3, ...)."""
    concepts = _statement_concepts(ticker, notes=False)
    facts = _facts(ticker, root, as_of)
    facts = facts[facts["concept"].isin(concepts)]  # the notes are in get_notes
    if freq == "annual":
        return normalize.annual(facts, concepts)
    if freq == "quarterly":
        return normalize.quarterly(facts, concepts)[0]
    raise ValueError("freq must be 'annual' or 'quarterly'")


def get_notes(
    ticker: str, freq: str = "annual", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Figures from the notes to the statements, concept x period: debt (fair value, commercial paper, interest
    paid), leases (liabilities, right-of-use assets, rent paid and received), share-based compensation, and income
    taxes (current / deferred, U.S. federal / state / foreign, cash paid, pretax income U.S. / foreign), and (annual
    only) the employee count where a company plugin reads it from the 10-K text. Mostly annual (10-K); payment
    schedules by year are in ``get_schedules``."""
    found = {k: c for k, c in _statement_concepts(ticker, notes=True).items() if c.statement != "schedule"}
    # Grouped by note (a company's mapping can add concepts to a group after the shared ones).
    concepts = {k: found[k] for g in NOTE_STATEMENTS for k in found if found[k].statement == g}
    facts = _facts(ticker, root, as_of)
    facts = facts[facts["concept"].isin(concepts)]
    if freq == "annual":
        fye = get_plugin(ticker).fiscal_year_end_month
        table = notes.clean_notes(normalize.annual(facts, concepts), fye)
        return notes.with_employees(table, _kpis(ticker, root, as_of))
    if freq == "quarterly":
        return notes.clean_notes(normalize.quarterly(facts, concepts)[0], get_plugin(ticker).fiscal_year_end_month)
    raise ValueError("freq must be 'annual' or 'quarterly'")


def get_schedules(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Amounts due by year after each fiscal year end, (schedule, due) x fiscal year: ``debt`` (principal),
    ``lease`` (payments the company owes as lessee), ``rent`` (rent it will receive from franchisees as lessor);
    ``due`` is "year 1" .. "year 5", "after 5" and "total" (the sum where the filing gives no total). Where a
    company plugin reads a schedule from the filing text (McDonald's debt, back to FY2003), the text wins."""
    concepts = {k: c for k, c in _statement_concepts(ticker, notes=True).items() if c.statement == "schedule"}
    facts = _facts(ticker, root, as_of)
    wide = normalize.annual(facts[facts["concept"].isin(concepts)], concepts)
    return notes.schedules(wide, notes.text_schedule(_kpis(ticker, root, as_of)))


def get_note_metrics(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Annual metrics that combine the notes with the statements: lease-adjusted net debt and leverage, debt due
    within two years, rent received / rent paid, share-based compensation against revenue and FCF, cash tax rate,
    current share of tax expense, foreign share of pretax income, interest paid / expense."""
    fin = get_financials(ticker, "annual", root, as_of)
    return notes.note_metrics(
        fin,
        get_notes(ticker, "annual", root, as_of),
        get_schedules(ticker, root, as_of),
        get_metrics(ticker, "annual", root, as_of),
    )


def get_metrics(
    ticker: str, freq: str = "annual", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    plugin = get_plugin(ticker)
    wide = get_financials(ticker, freq, root, as_of)
    out = analysis.metrics(wide, 1 if freq == "annual" else 4)
    extra = plugin.extra_metrics(wide)
    return out if extra is None else pd.concat([out, extra])


def get_quality(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Business quality, metric x fiscal year, from reported figures only: NOPAT, invested capital, ROIC, return on
    new capital and reinvestment rate in both lease views (lease debt estimated from the payment schedule before
    ASC 842, flagged); sales growth split into comparable sales, unit growth and a remainder; sales and operating
    income per unit, capex per opening. See ``analysis.quality``."""
    annual = get_financials(ticker, "annual", root, as_of)
    if annual.empty:
        return pd.DataFrame()
    kpis = kpi_tables.wide(_kpis(ticker, root, as_of), "annual")
    leases = lease_tables.lease_debt(get_notes(ticker, "annual", root, as_of), get_schedules(ticker, root, as_of))
    sales = get_plugin(ticker).system_sales(annual, kpis)
    quarterly = kpi_tables.wide(_kpis(ticker, root, as_of), "quarterly")
    comps = quarterly.loc[("comparable_sales", "total")] if ("comparable_sales", "total") in quarterly.index else None
    metrics = get_metrics(ticker, "annual", root, as_of)
    return quality_tables.quality(annual, metrics, leases, kpis, sales, comps)


def _prices(ticker: str, root: str | Path | None, as_of: str | None) -> pd.DataFrame:
    return get_prices(ticker, root=root, as_of=as_of).sort_index()


def get_price_history(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Daily series for charts (index: ISO date): close, total-return index and SPY's (100 on the first common
    day), relative strength, 50/200-day averages, drawdown, 60-day volatility, 1-year beta. Needs ``finstock
    market``."""
    return behaviour.history(_prices(ticker, root, as_of), get_benchmark("SPY", root=root, as_of=as_of))


def get_market_summary(
    ticker: str, peers: list[str] | None = None, root: str | Path | None = None, as_of: str | None = None
) -> pd.Series:
    """Snapshot on the last trading day (by ``as_of``): trailing returns, 12-1 momentum, excess return over SPY and
    each peer (default: the other companies with prices), trend, distance from the 52-week high, volatility, 5-year
    beta, drawdowns."""
    if peers is None:
        peers = [t for t in tickers() if t != ticker.upper()]
    peer_prices = {p: _prices(p, root, as_of) for p in peers}
    peer_prices = {p: df for p, df in peer_prices.items() if len(df)}
    spy = get_benchmark("SPY", root=root, as_of=as_of)
    return behaviour.summary(_prices(ticker, root, as_of), spy, peer_prices)


def get_valuation_bands(
    ticker: str, multiple: str = "pe", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Quarter x (value, p10..p90 of the previous 10 years, percentile, quarters of history) for a quarterly
    multiple from ``get_valuation`` ("pe", "ev_ebitda", "fcf_yield", ...)."""
    valuation = get_valuation(ticker, "quarterly", root, as_of)
    if multiple not in valuation.index:
        return pd.DataFrame(columns=behaviour.BAND_COLUMNS)
    return behaviour.bands(pd.to_numeric(valuation.loc[multiple], errors="coerce"))


def get_events(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Dated events for chart markers: results releases, guidance raised or cut, long-term targets."""
    return behaviour.events(get_documents(ticker, root, as_of), _guidance(ticker, root, as_of))


def get_event_reactions(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Each event with the stock's return over SPY from the close before it to the day after, and over the next
    20 trading days."""
    spy = get_benchmark("SPY", root=root, as_of=as_of)
    return behaviour.reactions(get_events(ticker, root, as_of), _prices(ticker, root, as_of), spy)


def get_guidance_record(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """How the company's guidance turned out, per item and overall: years with a result, share within the latest
    and the first guidance, average miss against the latest midpoint, and how often guidance was raised or cut."""
    return quality_tables.track_record(get_guidance_vs_actual(ticker, root, as_of))


def get_kpi_facts(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Long table of every operating KPI from the earnings releases, with its source document and filing date."""
    return _kpis(ticker, root, as_of)


def get_kpis(
    ticker: str, freq: str = "quarterly", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Operating KPIs as (kpi, segment) x period. ``freq`` is "quarterly" (2025Q3, ...) or "annual" (FY2025, ...).

    Growth rates are fractions (0.031 for 3.1%), sales in currency units, restaurant counts at the period end.
    Segments are the company's own ("us", "iom", ...; "total" for the whole company, "iom/France" for a country).
    """
    return kpi_tables.wide(_kpis(ticker, root, as_of), freq)


def get_segment_facts(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Long table of every business-segment fact from the filings, with its segment key and source filing."""
    return _segments(ticker, root, as_of)


def get_segments(
    ticker: str, freq: str = "annual", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Business-segment results as (concept, segment) x period, plus operating_margin per segment.

    Segments are the company's own keys ("us", "iom", "idl" for McDonald's since 2019); a period shows the segment
    structure of the latest filing reporting it, so the segments of each period add up to the company total.
    """
    concepts = get_plugin(ticker).concepts()
    wide = normalize.segment_wide(_segments(ticker, root, as_of), concepts, freq)
    if wide.empty or "revenue" not in wide.index or "operating_income" not in wide.index:
        return wide
    margin = wide.loc["operating_income"] / wide.loc["revenue"]
    margin = margin.dropna(how="all")
    margin.index = pd.MultiIndex.from_product([["operating_margin"], margin.index], names=wide.index.names)
    return pd.concat([wide, margin])


def get_guidance(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Every guidance statement: item, target fiscal year, low/high (fractions, currency units or counts; NaN for an
    open end), qualifier ("about", "range", "greater than", ...), the sentence and the report it came from."""
    return _guidance(ticker, root, as_of)


def get_guidance_vs_actual(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Per guidance item and year: the first and latest guidance, revisions, the reported value and whether it fell
    within the latest / first range ("within", "above", "below"; empty until reported)."""
    guidance = _guidance(ticker, root, as_of)
    if guidance.empty:
        return pd.DataFrame()
    plugin = get_plugin(ticker)
    kpis = kpi_tables.wide(_kpis(ticker, root, as_of), "annual")
    annual, metrics = get_financials(ticker, "annual", root, as_of), get_metrics(ticker, "annual", root, as_of)
    actual = guidance_tables.actuals(annual, metrics, kpis, plugin.guidance_actuals(annual, metrics, kpis))
    order = guidance_tables.guidance_labels(plugin.unit_name, plugin.guidance_labels)
    return guidance_tables.compare(guidance, actual, order)


def get_restatements(ticker: str, table: str = "facts", root: str | Path | None = None) -> pd.DataFrame:
    """Values whose latest report differs from the first one: per item (concept or KPI) and period, the first value
    with its filing date and form, the latest one, ``change`` (latest / first - 1) and, for facts, ``tag_changed``.
    ``table``: "facts" (statements and notes) or "kpis" (operating KPIs). Rounding is not a restatement."""
    return version_tables.restatements(load_versions(ticker, table, root), table)


def get_documents(ticker: str, root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Every archived document: kind, title, dates, pages and characters of text, and a note where the text is
    missing or thin (XBRL data files, slides that are pictures). ``as_of``: those published by then (a document
    without a publication date counts from its period end)."""
    docs = load_documents(ticker, root)
    if as_of is None:
        return docs
    date = docs["published"].where(docs["published"] != "", docs["period_end"])
    return docs[(date != "") & (date <= as_of)].reset_index(drop=True)


def search_documents(
    ticker: str,
    pattern: str,
    kinds: list[str] | None = None,
    since: str = "",
    root: str | Path | None = None,
) -> pd.DataFrame:
    """Matches of ``pattern`` (case-insensitive regex) in the text of every archived document, newest first: date,
    kind, title, page, snippet, url. ``kinds`` limits the document kinds ("transcript", "annual_report", ...);
    ``since`` the date. A document archived under several URLs (Wayback copies of one PDF) is searched once."""
    docs = load_documents(ticker, root)
    docs = docs[docs["text_path"] != ""]
    if kinds:
        docs = docs[docs["kind"].isin(kinds)]
    date = docs["published"].where(docs["published"] != "", docs["period_end"])
    if since:
        docs = docs[date >= since]
    docs = docs.drop_duplicates("text_path")
    folder = data_dir(root) / ticker.upper()
    texts = ((row, (folder / row["text_path"]).read_text()) for row in docs.to_dict("records"))
    return doc_text.search(texts, pattern)


def get_prices(
    ticker: str, source: str = "tiingo", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Daily prices: date index; close as traded, adj_close (splits and dividends), dividend, split, volume."""
    prices = _until(load_prices(ticker, root), as_of)
    return prices[prices["source"] == source].drop(columns="source").set_index("date")


def get_benchmark(
    symbol: str = "SPY", source: str = "tiingo", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Daily prices of a market benchmark (SPY, the S&P 500 ETF): date index; close, adj_close (dividends
    reinvested, for total returns), dividend, split, volume. Empty until ``finstock market`` has run."""
    rows = _until(load_benchmarks(root), as_of)
    rows = rows[(rows["symbol"] == symbol.upper()) & (rows["source"] == source)]
    return rows.drop(columns=["symbol", "source"]).set_index("date").sort_index()


def get_rates(root: str | Path | None = None, as_of: str | None = None) -> pd.DataFrame:
    """Daily rates, date x series: treasury_3m/2y/10y/30y, euro_aaa_10y (fractions), eur_usd (USD per EUR)."""
    rates = _until(load_rates(root), as_of)
    if rates.empty:
        return pd.DataFrame()
    return rates.pivot_table(index="date", columns="series", values="value", aggfunc="last").sort_index()


def get_valuation(
    ticker: str, freq: str = "annual", root: str | Path | None = None, as_of: str | None = None
) -> pd.DataFrame:
    """Valuation per period end: price, shares outstanding (filing cover), market cap, EV, P/E, EV/EBITDA, FCF and
    dividend yields, earnings yield against the 10-year Treasury, 1-year total return, and euro figures. Quarterly
    ratios use trailing-twelve-month flows. Empty until ``finstock market`` has downloaded prices."""
    plugin = get_plugin(ticker)
    facts = _facts(ticker, root, as_of)
    shares = facts.loc[facts["concept"] == "shares_outstanding", ["end", "value"]]
    return market.valuation(
        get_financials(ticker, freq, root, as_of),
        get_metrics(ticker, freq, root, as_of),
        _until(load_prices(ticker, root), as_of),
        _until(load_rates(root), as_of),
        shares,
        freq,
        plugin.fiscal_year_end_month,
    )


def get_valuation_inputs(
    ticker: str, root: str | Path | None = None, as_of: str | None = None
) -> valuation.Inputs | None:
    """The point-in-time bundle every valuation model gets: what was filed and traded by ``as_of`` (default: the
    last trading day). None without prices or statements by then."""
    plugin = get_plugin(ticker)
    prices = get_prices(ticker, root=root)
    if prices.empty:
        return None
    day = as_of or prices.index.max()
    notes_table = get_notes(ticker, "annual", root, day)
    annual = get_financials(ticker, "annual", root, day)
    facts = _facts(ticker, root, day)
    return valuation_inputs.bundle(
        plugin.ticker,
        day,
        annual,
        get_financials(ticker, "quarterly", root, day),
        notes_table,
        get_schedules(ticker, root, day),
        kpi_tables.wide(_kpis(ticker, root, day), "annual"),
        facts.loc[facts["concept"] == "shares_outstanding", ["end", "value"]],
        prices,
        get_benchmark("SPY", root=root, as_of=day),
        get_rates(root, day),
        plugin.fiscal_year_end_month,
        get_notes(ticker, "quarterly", root, day),
        plugin.system_sales(annual, kpi_tables.wide(_kpis(ticker, root, day), "annual")),
    )


def list_valuation_models() -> list[dict[str, str]]:
    """Registered valuation models: name and label."""
    return valuation.list_models()


def get_implied(
    ticker: str, root: str | Path | None = None, as_of: str | None = None, model: str = "reverse_dcf", **params
) -> pd.DataFrame:
    """What the price implies on ``as_of`` (default: the last trading day), one row per lease view: implied growth
    and figures, the assumptions, and flags for checks that did not pass. ``params`` go to the model (reverse DCF:
    ``erp``, ``terminal``, ``base``)."""
    inputs = get_valuation_inputs(ticker, root, as_of)
    if inputs is None:
        return pd.DataFrame()
    runner = valuation.get_model(model)
    return pd.DataFrame([runner.run(inputs, view, **params).row() for view in valuation.VIEWS])


def get_implied_history(
    ticker: str, root: str | Path | None = None, since: int = 2010, model: str = "reverse_dcf", **params
) -> pd.DataFrame:
    """``get_implied`` on the day each 10-K since fiscal ``since`` was filed (with the prices of that day), to see
    how the market's expectations moved. Each row uses only what was known that day, apart from the reverse DCF's
    ``realized_growth_5y``: the growth of the same base cash flow over the next 5 years (``realized_years``: fewer
    where not reported yet, at least 3), from today's figures, to set against ``implied_growth``."""
    docs = load_documents(ticker, root)
    tenk = docs[(docs["kind"] == "10-K") & (docs["published"] != "") & (docs["period_end"].str[:4] >= str(since))]
    frames = [get_implied(ticker, root, day, model, **params) for day in sorted(tenk["published"].unique())]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame()
    history = pd.concat(frames, ignore_index=True)
    if model == "reverse_dcf":  # what happened next, from today's figures
        annual, notes_table = get_financials(ticker, "annual", root), get_notes(ticker, "annual", root)
        leases = lease_tables.lease_debt(notes_table, get_schedules(ticker, root))
        bases = {view: reverse_dcf.base_series(annual, notes_table, leases, view) for view in valuation.VIEWS}
        later = [reverse_dcf.realized(bases[r.view], r.fy) for r in history.itertuples()]
        history["realized_growth_5y"] = [g for g, _ in later]
        history["realized_years"] = [n for _, n in later]
    return history


def get_implied_sensitivity(
    ticker: str,
    root: str | Path | None = None,
    as_of: str | None = None,
    view: str = "rent",
    erps: tuple[float, ...] = (0.04, 0.05, 0.06),
    terminals: tuple[float, ...] = (0.015, 0.025, 0.035),
) -> pd.DataFrame:
    """Implied growth (reverse DCF) for each equity risk premium (rows) and terminal growth rate (columns)."""
    inputs = get_valuation_inputs(ticker, root, as_of)
    if inputs is None:
        return pd.DataFrame()
    runner = valuation.get_model("reverse_dcf")
    grid = {
        t: {e: runner.run(inputs, view, erp=e, terminal=t).implied["implied_growth"] for e in erps} for t in terminals
    }
    table = pd.DataFrame(grid)
    table.index.name, table.columns.name = "erp", "terminal_growth"
    return table


def labels(ticker: str) -> dict[str, str]:
    """Human-readable labels for concept, metric, KPI and KPI segment keys."""
    plugin = get_plugin(ticker)
    out = (
        {k: c.label for k, c in plugin.concepts().items()}
        | analysis.METRIC_LABELS
        | quality_tables.QUALITY_LABELS
        | behaviour.SUMMARY_LABELS
        | plugin.extra_labels
        | market.VALUATION_LABELS
        | notes.NOTE_METRIC_LABELS
    )
    # KPI keys that are also statement concepts ("revenue" read from a release) keep the statement label, and
    # guidance items that are also KPIs ("units") keep the KPI label; `show --guidance` uses guidance_labels.
    out |= {k: v for k, v in (plugin.kpi_labels | plugin.segment_labels).items() if k not in out}
    return out | {k: v for k, v in guidance_labels(ticker).items() if k not in out}


def guidance_labels(ticker: str) -> dict[str, str]:
    """Labels of the guidance items: the common ones (with the company's word for its units) and its own."""
    plugin = get_plugin(ticker)
    return guidance_tables.guidance_labels(plugin.unit_name, plugin.guidance_labels)
