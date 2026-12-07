"""Public interface for other applications (e.g. emfin). Reads extracted data only; never touches the network.

>>> from finstock import api
>>> api.get_financials("MCD")             # concept x FY2016..FY2025
>>> api.get_financials("MCD", "quarterly")
>>> api.get_metrics("MCD")
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from . import analysis
from .parse import normalize
from .registry import get_plugin, tickers
from .store import load_facts

__all__ = ["get_facts", "get_financials", "get_metrics", "labels", "list_companies"]


def list_companies() -> list[dict[str, str]]:
    out = []
    for t in tickers():
        p = get_plugin(t)
        out.append({"ticker": p.ticker, "name": p.name, "currency": p.currency})
    return out


def get_facts(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """Long table of every extracted value with its source document, XBRL tag and filing date."""
    return load_facts(ticker, root)


def get_financials(ticker: str, freq: str = "annual", root: str | Path | None = None) -> pd.DataFrame:
    """Statements as concept x period. ``freq`` is "annual" (FY2025, ...) or "quarterly" (2025Q3, ...)."""
    plugin = get_plugin(ticker)
    concepts = plugin.concepts()
    facts = load_facts(ticker, root)
    if freq == "annual":
        return normalize.annual(facts, concepts)
    if freq == "quarterly":
        return normalize.quarterly(facts, concepts)[0]
    raise ValueError("freq must be 'annual' or 'quarterly'")


def get_metrics(ticker: str, freq: str = "annual", root: str | Path | None = None) -> pd.DataFrame:
    plugin = get_plugin(ticker)
    wide = get_financials(ticker, freq, root)
    out = analysis.metrics(wide, 1 if freq == "annual" else 4)
    extra = plugin.extra_metrics(wide)
    return out if extra is None else pd.concat([out, extra])


def labels(ticker: str) -> dict[str, str]:
    """Human-readable labels for concept and metric keys."""
    plugin = get_plugin(ticker)
    return {k: c.label for k, c in plugin.concepts().items()} | analysis.METRIC_LABELS | plugin.extra_labels
