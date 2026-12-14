"""Checks on market data: Tiingo against Stooq, dividends against the 10-K, gaps, jumps and rate ranges (pure)."""

from __future__ import annotations

import math

import pandas as pd

from .core import Check

RATE_RANGES = {"eur_usd": (0.6, 2.0)}  # anything else is a yield: between -2% and 20%


def market_checks(prices: pd.DataFrame, rates: pd.DataFrame, facts: pd.DataFrame) -> list[Check]:
    """Checks on market data: the Tiingo series against a Stooq file (when imported) and against the dividends
    declared in the filings, gaps and jumps in the price series, and plausible ranges for the rates."""
    out: list[Check] = []
    tiingo = prices[prices["source"] == "tiingo"].set_index("date").sort_index()
    stooq = prices[prices["source"] == "stooq"].set_index("date").sort_index()["close"]
    if not tiingo.empty and not stooq.empty:
        out += _stooq_checks(tiingo, stooq)
    if not tiingo.empty:
        out += _dividend_checks(tiingo, facts)
        dates = pd.to_datetime(pd.Series(tiingo.index))
        gaps = dates.diff().dt.days
        for i in gaps[gaps > 6].index:
            out.append(
                Check(
                    "price series has no gaps",
                    str(dates[i].year),
                    "warn",
                    f"no prices from {dates[i - 1].date()} to {dates[i].date()}",
                )
            )
        out.append(_range_check(tiingo))
        adj = tiingo["adj_close"]
        moves = (adj / adj.shift(1) - 1).abs()
        for day, move in moves[moves > 0.25].items():
            out.append(Check("daily move under 25% (adjusted close)", day[:4], "warn", f"{move:.0%} on {day}"))
        out.append(
            Check(
                "price series has no gaps",
                f"{tiingo.index[0][:4]}-{tiingo.index[-1][:4]}",
                "ok" if not (gaps > 6).any() else "warn",
                f"{len(tiingo):,} trading days",
            )
        )
    for series, group in rates.groupby("series"):
        lo, hi = RATE_RANGES.get(series, (-0.02, 0.20))
        bad = group[(group["value"] < lo) | (group["value"] > hi)]
        detail = f"{len(group):,} days, {group['value'].min():.4g} to {group['value'].max():.4g}"
        out.append(
            Check(
                f"rate in plausible range ({series})",
                f"{group['date'].min()[:4]}-{group['date'].max()[:4]}",
                "fail" if len(bad) else "ok",
                detail if bad.empty else f"{len(bad)} outside [{lo}, {hi}]",
            )
        )
    return out


def _range_check(tiingo: pd.DataFrame) -> Check:
    """Each day's high is the highest and its low the lowest of open, high, low and close (candlesticks)."""
    days = tiingo.reindex(columns=["open", "high", "low", "close"]).dropna()
    name = "daily high and low bound open and close"
    if days.empty:
        return Check(name, "", "warn", "no open, high or low prices: run `finstock market` again")
    top, bottom = days[["open", "close"]].max(axis=1), days[["open", "close"]].min(axis=1)
    bad = days[(days["high"] < top - 1e-6) | (days["low"] > bottom + 1e-6) | (days["low"] <= 0)]
    detail = f"{len(days):,} days from {days.index[0]}" + (
        f"; {len(bad)} not: {', '.join(bad.index[:5])}" if len(bad) else ""
    )
    return Check(name, f"{days.index[0][:4]}-{days.index[-1][:4]}", "fail" if len(bad) else "ok", detail)


def _stooq_checks(tiingo: pd.DataFrame, stooq: pd.Series) -> list[Check]:
    """Stooq adjusts its closes; compare them with whichever Tiingo series they follow (adjusted for splits and
    dividends, or for splits only), year by year: 99% of days within 0.5%."""
    splits = tiingo["split"].fillna(1.0)
    # Split-adjusted close: divide by every split after the day.
    later = splits[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    candidates = {
        "adjusted for splits and dividends": tiingo["adj_close"],
        "adjusted for splits": tiingo["close"] / later,
    }
    both = {name: (stooq / series).dropna() for name, series in candidates.items()}
    basis = min(both, key=lambda n: (both[n] - 1).abs().median() if len(both[n]) else math.inf)
    ratio = both[basis]
    out = []
    for year, r in ratio.groupby(ratio.index.str[:4]):
        within = ((r - 1).abs() <= 0.005).mean()
        missing = len(tiingo.loc[tiingo.index.str[:4] == year].index.difference(stooq.index))
        status = "ok" if within >= 0.99 else "warn" if (r - 1).abs().median() <= 0.02 else "fail"
        out.append(
            Check(
                "Tiingo = Stooq (daily close)",
                year,
                status,
                f"{within:.1%} of {len(r)} days within 0.5% (Stooq {basis}); {missing} Tiingo days not in Stooq",
            )
        )
    return out


def _dividend_checks(tiingo: pd.DataFrame, facts: pd.DataFrame) -> list[Check]:
    """Cash dividends by ex-date in each fiscal year (Tiingo) = dividends declared per share (10-K), to a cent.

    Dividends paid before a stock split are restated to today's shares, like the 10-K figures filed before it. A
    company that declares each dividend a quarter before its ex-date (Starbucks) matches the ex-dates of the window
    one quarter later; that is accepted too and said in the detail."""
    dps = facts[(facts["concept"] == "dividends_per_share") & (facts["months"] == 12)]
    splits = tiingo["split"].fillna(1.0) if "split" in tiingo else pd.Series(1.0, index=tiingo.index)
    later_splits = splits[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    paid = tiingo["dividend"].fillna(0) / later_splits
    paid = paid[paid > 0]
    out = []
    for _, row in dps.iterrows():
        fy = int(row["fy"])
        if tiingo.index[0] > row["start"] or tiingo.index[-1] < row["end"]:
            continue  # prices do not cover the whole fiscal year
        got = float(paid[(paid.index >= row["start"]) & (paid.index <= row["end"])].sum())
        later = (pd.Timestamp(row["start"]) + pd.DateOffset(months=3)).date().isoformat()
        later_end = (pd.Timestamp(row["end"]) + pd.DateOffset(months=3)).date().isoformat()
        shifted = float(paid[(paid.index > later) & (paid.index <= later_end)].sum())
        if abs(got - row["value"]) <= 0.011:
            status, detail = "ok", f"{got:.2f} vs {row['value']:.2f} per share"
        elif tiingo.index[-1] >= later_end and abs(shifted - row["value"]) <= 0.011:
            status = "ok"
            detail = f"{shifted:.2f} vs {row['value']:.2f} per share (ex-dates one quarter after declaration)"
        else:
            status, detail = "warn", f"{got:.2f} vs {row['value']:.2f} per share"
        out.append(Check("dividends (Tiingo ex-dates) = dividends declared (10-K)", f"FY{fy}", status, detail))
    return out
