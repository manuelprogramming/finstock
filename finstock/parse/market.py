"""Market data: share prices and interest rates, and the valuation built from them and the statements (pure).

Prices are daily, one row per date and source:

- ``tiingo``: open, high, low and close as traded, the same adjusted for splits and dividends (total return), the
  cash dividend on its ex-date and the split factor on its date. Rows saved before December 2026 have the close only
  until the next ``finstock market`` run re-downloads them.
- ``stooq``: a CSV downloaded by hand from stooq.com (its robots.txt allows no automated clients); open, high, low
  and close per day, adjusted by Stooq. Used to cross-check the Tiingo series.

Rates are daily series stored as fractions (0.0418 for 4.18%), apart from exchange rates:

- ``treasury_3m``, ``treasury_2y``, ``treasury_10y``, ``treasury_30y``: US Treasury par yield curve (home.treasury.gov).
- ``eur_usd``: ECB reference rate, US dollars per euro.
- ``euro_aaa_10y``: ECB euro area AAA government bond yield curve, 10-year spot rate.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd

OHLC = ("open", "high", "low", "close")
PRICE_COLUMNS = [
    "date",
    "source",
    *OHLC,
    *(f"adj_{c}" for c in OHLC),
    "dividend",
    "split",
    "volume",
]
RATE_COLUMNS = ["date", "series", "value", "source"]
BENCHMARK_COLUMNS = ["symbol", *PRICE_COLUMNS]  # market indexes (ETFs) shared by every company
BENCHMARKS = ("SPY",)  # S&P 500 (SPDR ETF): beta, relative strength and excess returns

TREASURY_SERIES = {"3 Mo": "treasury_3m", "2 Yr": "treasury_2y", "10 Yr": "treasury_10y", "30 Yr": "treasury_30y"}
ECB_SERIES = {  # ECB data portal key -> series
    "EXR/D.USD.EUR.SP00.A": "eur_usd",
    "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y": "euro_aaa_10y",
}
PERCENT_SERIES = {*TREASURY_SERIES.values(), "euro_aaa_10y"}


class MarketDataError(ValueError):
    pass


def _prices(rows: list[dict], source: str) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=PRICE_COLUMNS[2:] + ["date"]).assign(source=source)
    if df.empty:
        return pd.DataFrame(columns=PRICE_COLUMNS)
    return df[PRICE_COLUMNS].sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)


def _num(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return np.nan


def parse_tiingo(content: bytes) -> pd.DataFrame:
    """Tiingo end-of-day prices (JSON list, as returned by /tiingo/daily/<ticker>/prices)."""
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise MarketDataError(f"Tiingo returned no JSON: {content[:200]!r}") from exc
    if isinstance(data, dict):  # {"detail": "..."} on errors
        raise MarketDataError(f"Tiingo: {data.get('detail') or data}")
    rows = [
        {
            "date": str(r["date"])[:10],
            **{c: _num(r.get(c)) for c in OHLC},
            **{f"adj_{c}": _num(r.get("adj" + c.title())) for c in OHLC},
            "dividend": np.nan_to_num(_num(r.get("divCash")), nan=0.0),
            "split": np.nan_to_num(_num(r.get("splitFactor")), nan=1.0),
            "volume": _num(r.get("volume")),
        }
        for r in data
    ]
    return _prices(rows, "tiingo")


_STOOQ_HEADERS = {  # English and Polish column names
    "date": ("Date", "Data"),
    "open": ("Open", "Otwarcie"),
    "high": ("High", "Najwyzszy"),
    "low": ("Low", "Najnizszy"),
    "close": ("Close", "Zamkniecie"),
    "volume": ("Volume", "Wolumen"),
}


def parse_stooq(content: bytes) -> pd.DataFrame:
    """Daily prices downloaded from stooq.com (CSV: Date,Open,High,Low,Close,Volume)."""
    text = content.decode("utf-8-sig", "replace")
    reader = csv.DictReader(io.StringIO(text))
    fields = reader.fieldnames or []

    def column(key: str) -> str | None:
        return next((name for name in _STOOQ_HEADERS[key] if name in fields), None)

    date_col, close_col, volume_col = column("date"), column("close"), column("volume")
    if not date_col or not close_col:
        raise MarketDataError(f"not a Stooq price file (columns: {', '.join(fields) or 'none'})")
    rows = [
        {
            "date": r[date_col][:10],
            **{c: _num(r.get(column(c) or "")) for c in OHLC},
            **{f"adj_{c}": np.nan for c in OHLC},
            "dividend": np.nan,
            "split": np.nan,
            "volume": _num(r.get(volume_col)) if volume_col else np.nan,
        }
        for r in reader
        if r.get(date_col)
    ]
    return _prices(rows, "stooq")


def parse_treasury(content: bytes) -> pd.DataFrame:
    """One year of the daily Treasury par yield curve (CSV with MM/DD/YYYY dates, yields in percent)."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig", "replace")))
    if "Date" not in (reader.fieldnames or []):
        raise MarketDataError("not a Treasury yield curve file")
    rows = []
    for r in reader:
        month, day, year = r["Date"].split("/")
        for column, series in TREASURY_SERIES.items():
            value = _num(r.get(column))
            if not np.isnan(value):
                rows.append({"date": f"{year}-{month}-{day}", "series": series, "value": round(value / 100, 6)})
    return pd.DataFrame(rows, columns=RATE_COLUMNS[:3]).assign(source="treasury")[RATE_COLUMNS]


def parse_ecb(content: bytes, series: str) -> pd.DataFrame:
    """An ECB data portal series in ``format=csvdata`` (TIME_PERIOD, OBS_VALUE)."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig", "replace")))
    if not {"TIME_PERIOD", "OBS_VALUE"} <= set(reader.fieldnames or []):
        raise MarketDataError(f"not an ECB data file ({series})")
    scale = 0.01 if series in PERCENT_SERIES else 1.0
    rows = [
        {"date": r["TIME_PERIOD"], "series": series, "value": round(_num(r["OBS_VALUE"]) * scale, 8)}
        for r in reader
        if r.get("OBS_VALUE")
    ]
    return pd.DataFrame(rows, columns=RATE_COLUMNS[:3]).assign(source="ecb")[RATE_COLUMNS]


def merge(old: pd.DataFrame, new: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Rows of ``new`` replace those of ``old`` with the same keys (a provider may revise recent days)."""
    if old.empty:
        return new.sort_values(keys).reset_index(drop=True)
    out = pd.concat([old, new]).drop_duplicates(keys, keep="last")
    return out.sort_values(keys).reset_index(drop=True)


# --- valuation ----------------------------------------------------------------------------------------------------

VALUATION_LABELS = {
    "price": "Share price (period end)",
    "shares_outstanding": "Shares outstanding",
    "market_cap": "Market capitalisation",
    "enterprise_value": "Enterprise value",
    "pe": "P/E (diluted EPS)",
    "ev_ebitda": "EV / EBITDA",
    "fcf_yield": "Free cash flow yield",
    "dividend_yield": "Dividend yield",
    "earnings_yield": "Earnings yield",
    "treasury_10y": "10-year Treasury yield",
    "earnings_yield_spread": "Earnings yield - 10-year Treasury",
    "total_return_1y": "Total shareholder return (1 year)",
    "eur_usd": "EUR/USD",
    "price_eur": "Share price in EUR",
    "market_cap_eur": "Market capitalisation in EUR",
}
VALUATION_PERCENT = {
    "fcf_yield",
    "dividend_yield",
    "earnings_yield",
    "treasury_10y",
    "earnings_yield_spread",
    "total_return_1y",
}
VALUATION_RATIOS = {"price", "pe", "ev_ebitda", "eur_usd", "price_eur"}


def period_end(column: str, fye_month: int = 12) -> date:
    """Last day of a period column: "FY2025" or "2025Q3"."""
    if column.startswith("FY"):
        year, quarter = int(column[2:]), 4
    else:
        year, quarter = int(column[:4]), int(column[-1])
    month = (fye_month + 3 * quarter - 1) % 12 + 1
    year -= 1 if month > fye_month else 0
    first_next = date(year + (month == 12), month % 12 + 1, 1)
    return first_next - timedelta(days=1)


def _asof(series: pd.Series, day: date, max_gap: int = 10) -> float:
    """The last value on or before ``day`` (dates as ISO strings in the index), if at most ``max_gap`` days old."""
    if series.empty:  # a rate series that was not downloaded
        return np.nan
    key = day.isoformat()
    before = series[series.index <= key]
    if before.empty or (day - date.fromisoformat(before.index[-1])).days > max_gap:
        return np.nan
    return float(before.iloc[-1])


def shares_at(shares: pd.DataFrame, day: date) -> float:
    """Shares outstanding for a period ending ``day``: the cover count of the filing for that period, dated a few
    weeks after it (or on the period end), else the latest count before it. ``shares`` has columns end, value."""
    s = shares.sort_values("end")
    after = s[(s["end"] >= day.isoformat()) & (s["end"] <= (day + timedelta(days=75)).isoformat())]
    if len(after):
        return float(after["value"].iloc[0])
    before = s[s["end"] <= day.isoformat()]
    return float(before["value"].iloc[-1]) if len(before) else np.nan


def _ttm(wide: pd.DataFrame, key: str) -> pd.Series:
    row = wide.loc[key] if key in wide.index else pd.Series(np.nan, index=wide.columns)
    return row.rolling(4, min_periods=4).sum()


def valuation(
    wide: pd.DataFrame,
    metrics: pd.DataFrame,
    prices: pd.DataFrame,
    rates: pd.DataFrame,
    shares: pd.DataFrame,
    freq: str = "annual",
    fye_month: int = 12,
) -> pd.DataFrame:
    """Valuation per period from period-end prices (Tiingo), the statements and metrics of the same period, and
    rates. Quarterly flows are trailing twelve months (sum of the last four quarters); quarterly P/E is market cap
    over trailing net income, as diluted EPS is not reported for fourth quarters."""
    tiingo = prices[prices["source"] == "tiingo"].set_index("date").sort_index()
    if tiingo.empty or wide.empty:
        return pd.DataFrame()
    # Prices and dividends as traded, restated to today's share basis like the share counts and EPS: divided by
    # every split after the day (Tiingo gives the split factor on the first day on the new basis).
    later_splits = tiingo["split"].fillna(1.0)[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    close, adj = tiingo["close"] / later_splits, tiingo["adj_close"]
    divs = tiingo["dividend"].fillna(0) / later_splits
    rate = {s: g.set_index("date")["value"].sort_index() for s, g in rates.groupby("series")}
    empty = pd.Series(dtype=float)

    def row(key: str, source: pd.DataFrame = wide) -> pd.Series:
        return source.loc[key] if key in source.index else pd.Series(np.nan, index=wide.columns)

    if freq == "annual":
        eps, ebitda, fcf = row("eps_diluted"), row("ebitda", metrics), row("free_cash_flow", metrics)
    else:  # EPS is not reported for fourth quarters: earnings per share from trailing net income instead
        eps, fcf = _ttm(wide, "net_income"), _ttm(wide, "operating_cash_flow") - _ttm(wide, "capex")
        ebitda = _ttm(wide, "operating_income") + _ttm(wide, "depreciation_amortization")
    net_debt = row("net_debt", metrics)

    out: dict[str, dict[str, float]] = {}
    for col in wide.columns:
        end = period_end(col, fye_month)
        price = _asof(close, end)
        if np.isnan(price):
            continue
        n = shares_at(shares, end)
        cap = price * n
        if freq != "annual":
            eps[col] = eps[col] / n
        ev = cap + net_debt[col]
        year_ago = end - timedelta(days=365)
        dividends = divs[(divs.index > year_ago.isoformat()) & (divs.index <= end.isoformat())].sum()
        t10 = _asof(rate.get("treasury_10y", empty), end)
        fx = _asof(rate.get("eur_usd", empty), end)
        ey = eps[col] / price
        out[col] = {
            "price": price,
            "shares_outstanding": n,
            "market_cap": cap,
            "enterprise_value": ev,
            "pe": price / eps[col] if eps[col] > 0 else np.nan,
            "ev_ebitda": ev / ebitda[col] if ebitda[col] > 0 else np.nan,
            "fcf_yield": fcf[col] / cap,
            "dividend_yield": dividends / price,
            "earnings_yield": ey,
            "treasury_10y": t10,
            "earnings_yield_spread": ey - t10,
            "total_return_1y": _asof(adj, end) / _asof(adj, year_ago) - 1,
            "eur_usd": fx,
            "price_eur": price / fx,
            "market_cap_eur": cap / fx,
        }
    if not out:
        return pd.DataFrame()
    df = pd.DataFrame(out)
    return df.loc[[k for k in VALUATION_LABELS if k in df.index]]
