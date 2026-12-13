"""Market behaviour: how the stock has traded, described, not forecast (pure).

No trading signals, chart patterns or oscillators (RSI, MACD): finstock stores closing prices only, and phase 6
decides what, if anything, becomes a signal. Returns use adjusted closes (splits and dividends, so total return);
the benchmark is SPY.

- ``history``: daily series for charts: total-return index, SPY's, relative strength, 50- and 200-day moving
  averages, drawdown from the running peak, 60-day volatility and 1-year beta (both annualised / daily returns).
- ``summary``: one snapshot: trailing returns, 12-1 momentum, excess return over SPY and each peer, trend,
  distance from the 52-week high, volatility, 5-year monthly beta, drawdowns.
- ``bands``: a quarterly multiple (P/E, EV/EBITDA) against the percentiles of its own previous 10 years (only
  earlier quarters, so no hindsight).
- ``events`` / ``reactions``: results releases, guidance changes and long-term targets, and the stock's return
  over SPY around each one.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252
HISTORY_COLUMNS = [
    "close",
    "total_return",
    "spy_total_return",
    "relative_strength",
    "ma_50",
    "ma_200",
    "drawdown",
    "volatility_60d",
    "beta_1y",
]
BAND_COLUMNS = ["value", "p10", "p25", "p50", "p75", "p90", "percentile", "quarters"]
EVENT_COLUMNS = ["date", "type", "detail", "url", "with_results"]
REACTION_COLUMNS = [*EVENT_COLUMNS, "return_event", "spy_event", "excess_event", "excess_drift"]
SUMMARY_LABELS = {
    "date": "Last close",
    "close": "Close",
    "return_1m": "Return, 1 month",
    "return_3m": "Return, 3 months",
    "return_6m": "Return, 6 months",
    "return_12m": "Return, 12 months",
    "momentum_12_1": "Momentum (12 months, skipping the last)",
    "excess_12m_spy": "12-month return over SPY",
    "above_ma_200": "Above the 200-day average (1 = yes)",
    "ma_50_over_ma_200": "50-day / 200-day average - 1",
    "from_52w_high": "Below the 52-week high",
    "volatility_1y": "Volatility, 1 year",
    "spy_volatility_1y": "SPY volatility, 1 year",
    "beta_5y": "Beta, 5 years (monthly, vs SPY)",
    "drawdown": "Drawdown from the peak",
    "max_drawdown_5y": "Largest drawdown, 5 years",
}
BAND_WINDOW, BAND_MIN = 40, 12  # quarters of history behind a band, and the fewest that make one
REACTION_WINDOW, DRIFT_WINDOW = 1, 20  # trading days: the close before the event day to the day after, then to +20
RESULTS_KINDS = ("earnings_release",)
TARGET_FORMS = ("investor_update", "presentation", "annual_report")  # guidance from these is a long-term target


def _aligned(prices: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    """Adjusted closes of the stock and SPY on the stock's trading days (SPY carried over a missing day)."""
    out = pd.DataFrame({"close": prices["close"], "adj": prices["adj_close"]}).sort_index()
    out["spy"] = spy["adj_close"].reindex(out.index.union(spy.index)).sort_index().ffill().reindex(out.index)
    return out


def history(prices: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    """Daily ``HISTORY_COLUMNS`` (index: ISO date). Indexes start at 100 on the first day both trade."""
    df = _aligned(prices, spy).dropna(subset=["adj"])
    start = df["spy"].first_valid_index()
    if start is None or df.empty:
        return pd.DataFrame(columns=HISTORY_COLUMNS)
    df = df.loc[start:]
    ret, spy_ret = df["adj"].pct_change(), df["spy"].pct_change()
    out = pd.DataFrame(index=df.index)
    out["close"] = df["close"]
    out["total_return"] = 100 * df["adj"] / df["adj"].iloc[0]
    out["spy_total_return"] = 100 * df["spy"] / df["spy"].iloc[0]
    out["relative_strength"] = 100 * out["total_return"] / out["spy_total_return"]
    out["ma_50"] = df["close"].rolling(50).mean()
    out["ma_200"] = df["close"].rolling(200).mean()
    out["drawdown"] = df["adj"] / df["adj"].cummax() - 1
    out["volatility_60d"] = ret.rolling(60).std() * np.sqrt(TRADING_DAYS)
    out["beta_1y"] = ret.rolling(TRADING_DAYS).cov(spy_ret) / spy_ret.rolling(TRADING_DAYS).var()
    return out[HISTORY_COLUMNS]


def _back(series: pd.Series, days: int) -> float:
    """Value ``days`` calendar days before the last one (the last close on or before that day)."""
    end = pd.Timestamp(series.index[-1])
    before = series[pd.to_datetime(series.index) <= end - pd.Timedelta(days=days)]
    return float(before.iloc[-1]) if len(before) else np.nan


def _monthly(series: pd.Series) -> pd.Series:
    s = series.copy()
    s.index = pd.to_datetime(s.index)
    return s.resample("ME").last()


def summary(prices: pd.DataFrame, spy: pd.DataFrame, peers: dict[str, pd.DataFrame] | None = None) -> pd.Series:
    """``SUMMARY_LABELS`` on the last trading day, plus ``excess_12m_<peer>`` for each peer."""
    df = _aligned(prices, spy).dropna(subset=["adj"])
    if df.empty:
        return pd.Series(dtype=object)
    adj, close, last = df["adj"], df["close"], df["adj"].iloc[-1]
    ret = lambda days, s=adj: s.iloc[-1] / _back(s, days) - 1  # noqa: E731
    daily, spy_daily = adj.pct_change(), df["spy"].pct_change()
    monthly, spy_monthly = _monthly(adj).pct_change(), _monthly(df["spy"]).pct_change()
    m, sm = monthly.iloc[-60:], spy_monthly.iloc[-60:]
    year = adj[pd.to_datetime(adj.index) > pd.Timestamp(adj.index[-1]) - pd.Timedelta(days=365)]
    five = adj[pd.to_datetime(adj.index) > pd.Timestamp(adj.index[-1]) - pd.Timedelta(days=5 * 365)]
    ma_50, ma_200 = close.rolling(50).mean().iloc[-1], close.rolling(200).mean().iloc[-1]
    out = {
        "date": df.index[-1],
        "close": close.iloc[-1],
        "return_1m": ret(30),
        "return_3m": ret(91),
        "return_6m": ret(182),
        "return_12m": ret(365),
        "momentum_12_1": _back(adj, 30) / _back(adj, 365) - 1,
        "excess_12m_spy": ret(365) - ret(365, df["spy"]),
        "above_ma_200": float(close.iloc[-1] > ma_200) if pd.notna(ma_200) else np.nan,
        "ma_50_over_ma_200": ma_50 / ma_200 - 1,
        "from_52w_high": last / year.max() - 1,
        "volatility_1y": daily.iloc[-TRADING_DAYS:].std() * np.sqrt(TRADING_DAYS),
        "spy_volatility_1y": spy_daily.iloc[-TRADING_DAYS:].std() * np.sqrt(TRADING_DAYS),
        "beta_5y": m.cov(sm) / sm.var() if m.notna().sum() >= 36 else np.nan,
        "drawdown": last / adj.cummax().iloc[-1] - 1,
        "max_drawdown_5y": (five / five.cummax() - 1).min(),
    }
    for name, peer in (peers or {}).items():
        p = peer["adj_close"].dropna().sort_index()
        p = p[p.index <= df.index[-1]]
        out[f"excess_12m_{name.lower()}"] = ret(365) - (p.iloc[-1] / _back(p, 365) - 1) if len(p) else np.nan
    return pd.Series(out)


def bands(multiple: pd.Series) -> pd.DataFrame:
    """Quarter x ``BAND_COLUMNS``: the multiple, the percentiles of its previous ``BAND_WINDOW`` quarters (at least
    ``BAND_MIN``), and where it stands among them (0-1). Values of 0 or below (a loss) are left out."""
    values = multiple.where(multiple > 0).dropna()
    rows = {}
    for i, quarter in enumerate(values.index):
        past = values.iloc[max(0, i - BAND_WINDOW) : i]
        row = {"value": values.iloc[i], "quarters": len(past)}
        if len(past) >= BAND_MIN:
            row |= {f"p{q}": past.quantile(q / 100) for q in (10, 25, 50, 75, 90)}
            row["percentile"] = (past < values.iloc[i]).mean()
        rows[quarter] = row
    return pd.DataFrame.from_dict(rows, orient="index").reindex(columns=BAND_COLUMNS)


def events(documents: pd.DataFrame, guidance: pd.DataFrame) -> pd.DataFrame:
    """Dated events: ``results`` (each results release, one per day), ``outlook`` (the first guidance for a fiscal
    year), ``guidance`` (a later statement that moves the midpoint for an item and year: raised or cut) and
    ``target`` (guidance from an investor update, presentation or annual report; a website document is dated by its
    publication date). ``with_results`` marks events on a results day, whose price reaction is mixed with it."""
    rows = []
    releases = documents[documents["kind"].isin(RESULTS_KINDS) & (documents["published"].fillna("") != "")]
    for date, group in releases.groupby("published"):
        rows.append({"date": date, "type": "results", "detail": group["title"].iloc[0], "url": group["url"].iloc[0]})
    if not guidance.empty:
        published = documents.dropna(subset=["url"]).drop_duplicates("url").set_index("url")["published"]
        g = guidance.assign(filed=guidance["filed"].fillna(guidance["url"].map(published)))  # website documents
        g = g[g["filed"].fillna("").astype(str).str.len() > 0].sort_values(["filed", "url"])  # undated: left out
        mid = g["low"].fillna(g["high"]).add(g["high"].fillna(g["low"])) / 2
        g = g.assign(mid=mid, prev=mid.groupby([g["item"], g["fy"]]).shift(1))
        target = g["form"].isin(TARGET_FORMS)
        for (date, url), group in g[target].groupby(["filed", "url"]):
            items = ", ".join(sorted(set(group["item"])))
            rows.append({"date": date, "type": "target", "detail": items, "url": url})
        # A year's first statement of an item (the outlook for a new year), and later ones that move its midpoint.
        # The release and the call of one day state the same: one event per day.
        first = ~target & g["prev"].isna() & ~g.duplicated(["item", "fy"])
        for date, group in g[first].groupby("filed"):
            years = ", ".join(f"FY{y}: " + ", ".join(sorted(set(x["item"]))) for y, x in group.groupby("fy"))
            rows.append({"date": date, "type": "outlook", "detail": years, "url": group["url"].iloc[0]})
        moved = (g["mid"] - g["prev"]).abs() > 1e-9 * g["prev"].abs().clip(1)
        changed = g[~target & g["prev"].notna() & moved].drop_duplicates(["filed", "item", "fy"])
        for date, group in changed.groupby("filed"):
            moves = [
                f"{r.item} FY{r.fy} {'raised' if r.mid > r.prev else 'cut'}" for r in group.itertuples(index=False)
            ]
            rows.append({"date": date, "type": "guidance", "detail": "; ".join(moves), "url": group["url"].iloc[0]})
    out = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    results_days = set(out.loc[out["type"] == "results", "date"])
    out["with_results"] = out["type"].ne("results") & out["date"].isin(results_days)
    return out.sort_values(["date", "type"]).reset_index(drop=True)


def reactions(event_table: pd.DataFrame, prices: pd.DataFrame, spy: pd.DataFrame) -> pd.DataFrame:
    """Each event with the stock's return from the close before the event day to the close of the day after (a
    release before the open or after the close both fall inside), SPY's over the same days, the difference
    (``excess_event``), and the excess return from there to ``DRIFT_WINDOW`` trading days after the event
    (``excess_drift``)."""
    df = _aligned(prices, spy).dropna()
    if df.empty or event_table.empty:
        return pd.DataFrame(columns=REACTION_COLUMNS)
    days = df.index
    rows = []
    for ev in event_table.itertuples(index=False):
        at = days.searchsorted(ev.date)  # first trading day on or after the event
        base, end, drift = at - REACTION_WINDOW, at + REACTION_WINDOW, at + DRIFT_WINDOW
        if base < 0 or end >= len(days):
            continue
        r = df["adj"].iloc[end] / df["adj"].iloc[base] - 1
        s = df["spy"].iloc[end] / df["spy"].iloc[base] - 1
        later = np.nan
        if drift < len(days):
            later = (df["adj"].iloc[drift] / df["adj"].iloc[end]) - (df["spy"].iloc[drift] / df["spy"].iloc[end])
        rows.append({**ev._asdict(), "return_event": r, "spy_event": s, "excess_event": r - s, "excess_drift": later})
    return pd.DataFrame(rows, columns=REACTION_COLUMNS)
