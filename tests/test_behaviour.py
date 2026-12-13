"""Phase 1b: market behaviour (returns, trend, beta, drawdowns, valuation bands, event reactions)."""

import numpy as np
import pandas as pd
import pytest

from finstock import api, cli, store
from finstock.analysis import behaviour


def frame(close, start="2020-01-01"):
    days = pd.bdate_range(start, periods=len(close)).strftime("%Y-%m-%d")
    close = np.asarray(close, dtype=float)
    return pd.DataFrame({"close": close, "adj_close": close}, index=days)


def market(n=600, seed=1):
    """SPY with random daily returns; the stock moves 1.5x SPY plus its own noise."""
    rng = np.random.default_rng(seed)
    spy_ret = rng.normal(0.0004, 0.01, n)
    stock_ret = 1.5 * spy_ret + rng.normal(0, 0.005, n)
    return frame(100 * np.cumprod(1 + stock_ret)), frame(300 * np.cumprod(1 + spy_ret))


def test_history_indexes_drawdown_and_beta():
    stock, spy = market()
    h = behaviour.history(stock, spy)
    assert h["total_return"].iloc[0] == 100 and h["spy_total_return"].iloc[0] == 100
    assert h["relative_strength"].iloc[-1] == pytest.approx(
        100 * h["total_return"].iloc[-1] / h["spy_total_return"].iloc[-1]
    )
    assert (h["drawdown"] <= 0).all()
    assert h["beta_1y"].iloc[-1] == pytest.approx(1.5, abs=0.15)
    assert h["ma_200"].iloc[198] != h["ma_200"].iloc[198]  # NaN until 200 days
    assert behaviour.history(stock, spy.iloc[:0]).empty


def test_summary():
    stock, spy = market(900)  # 41 months: enough for a 5-year beta (36 at least)
    peer = frame(np.linspace(50, 60, 600))
    s = behaviour.summary(stock, spy, {"PEER": peer})
    adj = stock["adj_close"]
    year_ago = adj[pd.to_datetime(adj.index) <= pd.Timestamp(adj.index[-1]) - pd.Timedelta(days=365)].iloc[-1]
    assert s["return_12m"] == pytest.approx(adj.iloc[-1] / year_ago - 1)
    assert s["beta_5y"] == pytest.approx(1.5, abs=0.25)
    assert s["volatility_1y"] > s["spy_volatility_1y"]
    assert "excess_12m_peer" in s and -1 < s["from_52w_high"] <= 0

    falling = behaviour.summary(frame(np.linspace(100, 50, 300)), frame(np.linspace(100, 110, 300)))
    assert falling["drawdown"] == pytest.approx(-0.5) and falling["above_ma_200"] == 0
    assert np.isnan(falling["beta_5y"])  # fewer than 36 months


def test_bands_use_only_earlier_quarters():
    pe = pd.Series([10.0] * 12 + [20.0, -5.0, 15.0], index=[f"Q{i:02d}" for i in range(15)])
    b = behaviour.bands(pe)
    assert np.isnan(b.loc["Q11", "p50"])  # 11 earlier quarters: too few
    assert b.loc["Q12", "p50"] == 10 and b.loc["Q12", "percentile"] == 1
    assert "Q13" not in b.index  # a loss has no P/E
    assert b.loc["Q14", "quarters"] == 13 and b.loc["Q14", "percentile"] == pytest.approx(12 / 13)


def documents():
    return pd.DataFrame(
        {
            "url": ["r1", "r2", "day"],
            "kind": ["earnings_release", "earnings_release", "investor_update"],
            "title": ["Q1", "Q2", "Investor day"],
            "published": ["2020-02-05", "2020-05-06", ""],
        }
    )


def guidance():
    return pd.DataFrame(
        {
            "item": ["capex", "capex", "capex", "units", "units"],
            "fy": [2020, 2020, 2020, 2022, 2023],
            "low": [1.0, 1.0, 1.2, 100, 100],
            "high": [2.0, 2.0, 1.4, 100, 100],
            "form": ["earnings_release", "earnings_release", "earnings_release", "investor_update", "investor_update"],
            "filed": ["2020-02-05", "2020-05-06", "2020-08-05", np.nan, np.nan],
            "url": ["r1", "r2", "r3", "day", "nodate"],
        }
    )


def test_events():
    docs = documents()
    docs.loc[2, "published"] = "2020-03-10"
    ev = behaviour.events(docs, guidance())
    assert ev["type"].tolist() == ["outlook", "results", "target", "results", "guidance"]
    by_type = ev.set_index("type")
    assert by_type.loc["outlook", "detail"] == "FY2020: capex" and by_type.loc["outlook", "with_results"]
    assert by_type.loc["guidance", "detail"] == "capex FY2020 cut"  # unchanged in May: no event
    assert by_type.loc["guidance", "date"] == "2020-08-05"
    assert by_type.loc["target", "detail"] == "units" and not by_type.loc["target", "with_results"]  # undated left out
    assert behaviour.events(documents(), guidance())["type"].tolist() == ["outlook", "results", "results", "guidance"]
    # The release and the call of one day: one event.
    same_day = pd.concat([guidance(), guidance().iloc[[2]].assign(url="call", form="transcript")])
    ev = behaviour.events(documents(), same_day)
    assert (ev["type"] == "guidance").sum() == 1
    ev = behaviour.events(documents(), guidance().assign(filed=["2020-02-05", "2020-05-06", "2020-05-06", None, None]))
    assert ev.loc[ev["type"] == "guidance", "with_results"].tolist() == [True]


def test_reactions():
    stock, spy = frame([100.0] * 40), frame([100.0] * 40)
    stock.iloc[10:, :] = 110.0  # jump on day 10
    stock.iloc[30:, :] = 121.0  # and again within the next 20 days
    day = stock.index[10]
    ev = pd.DataFrame({"date": [day, stock.index[0], "2030-01-01"], "type": "results", "detail": "", "url": ""})
    r = behaviour.reactions(ev.assign(with_results=False), stock, spy)
    assert len(r) == 1  # no day before the first, nothing after the last
    assert r.loc[0, "excess_event"] == pytest.approx(0.10) and r.loc[0, "spy_event"] == 0
    assert r.loc[0, "excess_drift"] == pytest.approx(0.10)
    assert behaviour.reactions(ev.iloc[:0], stock, spy).empty


def test_api_and_cli(mcd_archive, capsys):
    from finstock import pipeline

    tmp_path = mcd_archive
    pipeline.extract("MCD", tmp_path)
    stock, spy = market()
    rows = lambda df: df.rename_axis("date").reset_index().assign(source="tiingo", dividend=0.0, split=1.0, volume=1)  # noqa: E731
    store.save_prices("MCD", rows(stock), tmp_path)
    store.save_benchmarks(rows(spy).assign(symbol="SPY"), tmp_path)
    store.save_prices("CMG", rows(frame(np.linspace(50, 60, 600))), tmp_path)
    assert api.get_price_history("MCD", root=tmp_path)["beta_1y"].iloc[-1] == pytest.approx(1.5, abs=0.15)
    summary = api.get_market_summary("MCD", root=tmp_path)
    assert "excess_12m_cmg" in summary
    assert api.get_market_summary("MCD", root=tmp_path, as_of="2020-06-30")["date"] <= "2020-06-30"
    assert api.get_valuation_bands("MCD", "nope", root=tmp_path).empty
    assert list(api.get_valuation_bands("MCD", root=tmp_path).columns) == behaviour.BAND_COLUMNS
    assert list(api.get_event_reactions("MCD", root=tmp_path).columns) == behaviour.REACTION_COLUMNS
    assert api.get_market_summary("SBUX", root=tmp_path).empty and api.get_price_history("SBUX", root=tmp_path).empty
    assert cli.main(["--data", str(tmp_path), "show", "MCD", "--market"]) in (0, 1)
    assert "Market behaviour" in capsys.readouterr().out


def test_header_date():
    from finstock.parse.text import header_date

    caption = "Howard Schultz on stage. (Photo: Business Wire) "
    assert header_date([caption + "NEWS RELEASE Starbucks Enters New Era 9/13/2022 Introduces"]) == "2022-09-13"
    assert header_date(["NEWS RELEASE Triple Shot 11/2/2023 Triple Shot"], "2023-09-30") == "2023-11-02"
    factset = "Corrected Transcript 1-877-FACTSET www.callstreet.com Copyright © 2001-2022 FactSet CallStreet, LLC "
    assert header_date([factset + "13-Sep-2022 Starbucks Corp."]) == "2022-09-13"
    assert header_date(["11 - 02 - 2023 Starbucks 2023 Reinvention Update"]) == "2023-11-02"
    assert header_date(["Annual Meeting Date: March 16, 2022 Minutes"]) == "2022-03-16"
    assert header_date(["NEWS RELEASE Old news 1/5/2015 text"], "2023-09-30") == ""  # far from the period
    assert header_date(["Revenue rose 9/13/2022 NEWS RELEASE"]) == ""  # not a header
    assert header_date(["NEWS RELEASE Bad 13/45/2022 text"]) == "" and header_date([]) == ""
    assert header_date(["InComm Conferencing Page 1 Starbucks Investor Day January 29, 2026 CORRECTED"]) == "2026-01-29"
    assert header_date(["Page | 1 03.25.2026 Conference Title: Annual Meeting Date: Wednesday, 25th March 2026"]) == (
        "2026-03-25"
    )
