"""Market data: parsers, the download pipeline (offline, with a fake fetcher), valuation and checks."""

import json

import numpy as np
import pandas as pd
import pytest

from finstock import api, pipeline, validate
from finstock.crawl import market as market_source
from finstock.crawl.http import Response
from finstock.parse import market
from finstock.store import load_prices, load_rates
from finstock.validate import market as market_validation

TIINGO = json.dumps(
    [
        {
            "date": "2024-12-30T00:00:00.000Z",
            "open": 288.0,
            "high": 291.0,
            "low": 287.5,
            "close": 290.0,
            "adjOpen": 278.0,
            "adjHigh": 281.0,
            "adjLow": 277.5,
            "adjClose": 280.0,
            "divCash": 0.0,
            "splitFactor": 1.0,
            "volume": 100,
        },
        {
            "date": "2024-12-31T00:00:00.000Z",
            "close": 289.89,
            "adjClose": 279.9,
            "divCash": 1.77,
            "splitFactor": 1.0,
            "volume": 120,
        },
    ]
).encode()
TREASURY = (
    b'Date,"1 Mo","3 Mo","2 Yr","10 Yr","30 Yr"\n12/31/2024,4.4,4.37,4.25,4.58,4.78\n12/30/2024,4.4,4.37,4.24,4.55,\n'
)
ECB_FX = (
    b"KEY,FREQ,TIME_PERIOD,OBS_VALUE\n"
    b"EXR.D.USD.EUR.SP00.A,D,2024-12-30,1.0444\n"
    b"EXR.D.USD.EUR.SP00.A,D,2024-12-31,1.0389\n"
)
ECB_YC = b"KEY,TIME_PERIOD,OBS_VALUE\nYC.B.U2,2024-12-31,2.3612345\n"


def test_parsers():
    p = market.parse_tiingo(TIINGO)
    assert list(p["date"]) == ["2024-12-30", "2024-12-31"]
    assert p["dividend"].tolist() == [0.0, 1.77] and set(p["source"]) == {"tiingo"}
    first = p.iloc[0]
    assert (first["open"], first["high"], first["low"], first["close"]) == (288.0, 291.0, 287.5, 290.0)
    assert (first["adj_open"], first["adj_low"]) == (278.0, 277.5)
    assert np.isnan(p["open"].iloc[1])  # a day the response gives no open for
    with pytest.raises(market.MarketDataError, match="Invalid token"):
        market.parse_tiingo(b'{"detail": "Invalid token."}')

    s = market.parse_stooq(b"Date,Open,High,Low,Close,Volume\n2024-12-31,290,291,288,279.9,1000\n")
    assert s["close"].tolist() == [279.9] and np.isnan(s["adj_close"].iloc[0])
    assert s[["open", "high", "low"]].iloc[0].tolist() == [290.0, 291.0, 288.0]
    with pytest.raises(market.MarketDataError):
        market.parse_stooq(b"<html>captcha</html>")

    t = market.parse_treasury(TREASURY)
    ten = t[t["series"] == "treasury_10y"].set_index("date")["value"]
    assert ten["2024-12-31"] == 0.0458
    assert len(t[t["series"] == "treasury_30y"]) == 1  # blank cells are left out

    e = market.parse_ecb(ECB_FX, "eur_usd")
    assert e["value"].tolist() == [1.0444, 1.0389]
    assert market.parse_ecb(ECB_YC, "euro_aaa_10y")["value"].iloc[0] == pytest.approx(0.023612345)


class FakeFetcher:
    def __init__(self):
        self.calls = []

    def get(self, url, headers=None):
        self.calls.append((url, headers or {}))
        if "tiingo" in url:
            return Response(url, 200, TIINGO, "application/json")
        if "treasury" in url:
            return Response(url, 200, TREASURY, "text/csv")
        return Response(url, 200, ECB_FX if "EXR" in url else ECB_YC, "text/csv")


def test_update_market_and_import(tmp_path, monkeypatch):
    monkeypatch.setenv(market_source.TIINGO_KEY_ENV, "secret-test-key")
    monkeypatch.setattr(
        market_source, "date", type("D", (), {"today": staticmethod(lambda: pd.Timestamp("2025-06-01"))})
    )
    fetch = FakeFetcher()
    rep = pipeline.update_market("MCD", "2024-01-01", tmp_path, fetch)
    assert rep.errors == [] and rep.prices == 2 and rep.last == "2024-12-31"
    tiingo_url, headers = fetch.calls[0]
    assert "secret-test-key" not in tiingo_url and headers["Authorization"] == "Token secret-test-key"
    assert "startDate=2024-01-01" in tiingo_url
    assert len([u for u, _ in fetch.calls if "treasury" in u]) == 2  # 2024 and 2025
    assert (tmp_path / "_market" / "raw" / "treasury-2024.csv").exists()
    assert set(load_rates(tmp_path)["series"]) >= {"treasury_10y", "eur_usd", "euro_aaa_10y"}
    spy = api.get_benchmark("SPY", root=tmp_path)
    assert len(spy) == 2 and spy.index[-1] == "2024-12-31"
    assert len(api.get_benchmark("SPY", root=tmp_path, as_of="2024-12-30")) == 1

    # A completed year comes from the cache; prices are merged, not duplicated.
    fetch2 = FakeFetcher()
    pipeline.update_market("MCD", "2024-01-01", tmp_path, fetch2)
    assert len([u for u, _ in fetch2.calls if "treasury" in u]) == 1
    assert len(load_prices("MCD", tmp_path)) == 2
    assert len(api.get_benchmark("SPY", root=tmp_path)) == 2

    csv = tmp_path / "mcd_us_d.csv"
    csv.write_bytes(b"Date,Open,High,Low,Close,Volume\n2024-12-30,1,1,1,280.0,5\n2024-12-31,1,1,1,279.9,5\n")
    assert pipeline.import_prices("MCD", csv, "stooq", tmp_path) == 2
    assert load_prices("MCD", tmp_path).groupby("source").size().to_dict() == {"stooq": 2, "tiingo": 2}


def test_missing_key_is_reported(tmp_path, monkeypatch):
    monkeypatch.delenv(market_source.TIINGO_KEY_ENV, raising=False)
    monkeypatch.setattr(
        market_source, "date", type("D", (), {"today": staticmethod(lambda: pd.Timestamp("2024-06-01"))})
    )
    rep = pipeline.update_market("MCD", "2024-01-01", tmp_path, FakeFetcher())
    assert len(rep.errors) == 1 and "TIINGO_API_KEY" in rep.errors[0]
    assert rep.rates  # the rates are downloaded all the same


def prices(days, close, adj=None, dividend=None, split=None, source="tiingo"):
    n = len(days)
    return pd.DataFrame(
        {
            "date": days,
            "source": source,
            "close": close,
            "adj_close": adj if adj is not None else [np.nan] * n,
            "dividend": dividend if dividend is not None else [0.0] * n,
            "split": split if split is not None else [1.0] * n,
            "volume": [1.0] * n,
        }
    )


def test_valuation():
    wide = pd.DataFrame({"FY2023": [10.0, 700e6], "FY2024": [11.0, 690e6]}, index=["eps_diluted", "x"])
    metrics = pd.DataFrame(
        {"FY2023": [12e9, 8e9, 30e9], "FY2024": [13e9, 7e9, 32e9]}, index=["ebitda", "free_cash_flow", "net_debt"]
    )
    p = prices(
        ["2023-12-29", "2024-06-14", "2024-12-31"], [300.0, 280.0, 290.0], [280.0, 270.0, 290.0], [0, 1.67, 1.77]
    )
    rates = pd.DataFrame(
        {
            "date": ["2024-12-31", "2024-12-31"],
            "series": ["treasury_10y", "eur_usd"],
            "value": [0.0458, 1.0389],
            "source": ["treasury", "ecb"],
        }
    )
    shares = pd.DataFrame({"end": ["2024-01-31", "2025-01-31"], "value": [722e6, 714e6]})
    v = market.valuation(wide, metrics, p, rates, shares)
    assert v.loc["price", "FY2024"] == 290.0
    assert v.loc["shares_outstanding", "FY2024"] == 714e6  # cover count of the FY2024 10-K
    cap = 290.0 * 714e6
    assert v.loc["market_cap", "FY2024"] == cap
    assert v.loc["enterprise_value", "FY2024"] == cap + 32e9
    assert v.loc["pe", "FY2024"] == pytest.approx(290 / 11)
    assert v.loc["ev_ebitda", "FY2024"] == pytest.approx((cap + 32e9) / 13e9)
    assert v.loc["dividend_yield", "FY2024"] == pytest.approx((1.67 + 1.77) / 290)
    assert v.loc["earnings_yield_spread", "FY2024"] == pytest.approx(11 / 290 - 0.0458)
    assert v.loc["total_return_1y", "FY2024"] == pytest.approx(290 / 280 - 1)
    assert v.loc["price_eur", "FY2024"] == pytest.approx(290 / 1.0389)
    assert np.isnan(v.loc["treasury_10y", "FY2023"])  # no rate near that date
    assert market.period_end("2025Q3").isoformat() == "2025-09-30"
    assert market.period_end("FY2025", fye_month=6).isoformat() == "2025-06-30"


def test_market_checks():
    days = ["2019-12-31", "2020-08-28", "2020-08-31", "2020-12-31"]
    # A 4:1 split on 2020-08-31: Stooq is adjusted for splits only.
    t = prices(days, [396.0, 400.0, 101.0, 102.0], [98.0, 99.0, 100.0, 101.0], [0, 0, 0, 0.5], [1.0, 1.0, 4.0, 1.0])
    s = prices(days, [99.0, 100.0, 101.0, 102.0], source="stooq")
    facts = pd.DataFrame(
        {
            "concept": ["dividends_per_share"] * 2,
            "fy": [2020, 2019],
            "months": [12.0] * 2,
            "value": [0.5, 9.0],
            "start": ["2020-01-01", "2019-01-01"],
            "end": ["2020-12-31", "2019-12-31"],
        }
    )
    rates = pd.DataFrame(
        {"date": ["2020-08-31", "2020-09-01"], "series": "treasury_10y", "value": [0.007, 0.25], "source": "treasury"}
    )
    checks = validate.market_checks(pd.concat([t, s]), rates, facts)
    by = {c.name: c for c in checks}
    assert by["Tiingo = Stooq (daily close)"].status == "ok"
    assert "adjusted for splits" in by["Tiingo = Stooq (daily close)"].detail
    dividends = [c for c in checks if c.name.startswith("dividends")]
    assert [(c.period, c.status) for c in dividends] == [("FY2020", "ok")]  # FY2019 is not covered by the prices
    assert by["rate in plausible range (treasury_10y)"].status == "fail"


def test_daily_range_check():
    days = pd.DataFrame(
        {"open": [10.0, 10.0], "high": [11.0, 10.5], "low": [9.5, 9.0], "close": [10.5, 10.8]},
        index=["2024-01-02", "2024-01-03"],
    )
    check = market_validation._range_check(days)
    assert check.status == "fail" and "2024-01-03" in check.detail  # the close is above the high
    days.loc["2024-01-03", "high"] = 11.0
    assert market_validation._range_check(days).status == "ok"
    assert market_validation._range_check(days.drop(columns=["open"])).status == "warn"  # saved before OHLC


def test_old_price_file_loads(tmp_path):
    path = tmp_path / "MCD" / "prices.csv"
    path.parent.mkdir()
    path.write_text("date,source,close,adj_close,dividend,split,volume\n2024-12-31,tiingo,289.89,279.9,0,1,120\n")
    loaded = load_prices("MCD", tmp_path)
    assert list(loaded.columns) == market.PRICE_COLUMNS and np.isnan(loaded["open"].iloc[0])
