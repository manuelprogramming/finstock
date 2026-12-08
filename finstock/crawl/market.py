"""Fetch market data: daily prices from Tiingo, US Treasury yields, ECB exchange rates and euro yields (I/O).

Tiingo needs a free API key in ``TIINGO_API_KEY`` (sent in the Authorization header, never in a URL). Treasury and
ECB data need none. Stooq is not fetched: its robots.txt allows no automated clients, so its files are imported by
hand (``finstock prices-import``).
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode

import pandas as pd

from ..parse import market
from .http import Fetcher, FetchError

TIINGO_KEY_ENV = "TIINGO_API_KEY"
TIINGO_URL = "https://api.tiingo.com/tiingo/daily/{symbol}/prices"
TREASURY_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"
)
ECB_URL = "https://data-api.ecb.europa.eu/service/data/{key}"
TREASURY_FIRST_YEAR = 1990  # the daily par yield curve starts in 1990


class MissingKey(FetchError):
    pass


def tiingo_key() -> str:
    key = os.environ.get(TIINGO_KEY_ENV, "").strip()
    if not key:
        raise MissingKey(
            f"set {TIINGO_KEY_ENV} to your Tiingo API key (free account at https://www.tiingo.com; "
            "the key is on the account's API page)"
        )
    return key


def tiingo_prices(fetch: Fetcher, symbol: str, start: str = "1990-01-01") -> pd.DataFrame:
    """Daily prices since ``start`` (one request; Tiingo's free tier allows about 1,000 a day)."""
    url = TIINGO_URL.format(symbol=quote(symbol.lower())) + "?" + urlencode({"startDate": start})
    resp = fetch.get(url, headers={"Authorization": f"Token {tiingo_key()}", "Content-Type": "application/json"})
    return market.parse_tiingo(resp.content)


def treasury_year(fetch: Fetcher, year: int, cache: Path | None = None) -> pd.DataFrame:
    """One year of daily Treasury yields. Completed years are kept in ``cache`` and fetched only once."""
    path = cache / f"treasury-{year}.csv" if cache else None
    if path and path.exists() and year < date.today().year:
        return market.parse_treasury(path.read_bytes())
    query = urlencode(
        {"type": "daily_treasury_yield_curve", "field_tdr_date_value": year, "page": "", "_format": "csv"}
    )
    content = fetch.get(TREASURY_URL.format(year=year) + "?" + query).content
    table = market.parse_treasury(content)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return table


def treasury(fetch: Fetcher, since_year: int, cache: Path | None = None) -> pd.DataFrame:
    years = range(max(since_year, TREASURY_FIRST_YEAR), date.today().year + 1)
    frames = [treasury_year(fetch, y, cache) for y in years]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=market.RATE_COLUMNS)


def ecb(fetch: Fetcher, since: str) -> pd.DataFrame:
    frames = []
    for key, series in market.ECB_SERIES.items():
        url = ECB_URL.format(key=key) + "?" + urlencode({"format": "csvdata", "startPeriod": since})
        frames.append(market.parse_ecb(fetch.get(url).content, series))
    return pd.concat(frames, ignore_index=True)
