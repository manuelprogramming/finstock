"""Extracted facts per ticker, stored as ``<data>/<TICKER>/facts.csv`` (a findb repository can replace this later)."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from .parse.guidance import GUIDANCE_COLUMNS
from .parse.kpis import KPI_COLUMNS
from .parse.market import BENCHMARK_COLUMNS, PRICE_COLUMNS, RATE_COLUMNS
from .parse.normalize import FACT_COLUMNS, SEGMENT_COLUMNS, SEGMENT_VERSION_COLUMNS, VERSION_COLUMNS
from .parse.text import DOCUMENT_COLUMNS

DATA_ENV = "FINSTOCK_DATA"


def data_dir(path: str | Path | None = None) -> Path:
    return Path(path or os.environ.get(DATA_ENV) or "data")


def facts_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "facts.csv"


def save_facts(ticker: str, facts: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = facts_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    facts.to_csv(path, index=False)
    return path


def load_facts(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    path = facts_path(ticker, root)
    if not path.exists():
        raise FileNotFoundError(f"no extracted data for {ticker.upper()} in {path.parent}; run `finstock extract`")
    df = pd.read_csv(path, dtype={"start": "string", "end": "string", "note": "string", "fact_id": "string"})
    df["start"] = df["start"].astype(object).where(df["start"].notna(), None)
    df["note"] = df["note"].fillna("")
    return df[FACT_COLUMNS]


# Every value each document gave (``*_versions.csv``), from which the tables above are the latest view: what an
# as-of query reads. Written by ``extract`` next to the tables.
VERSION_FILES = {"facts": "fact_versions.csv", "segments": "segment_versions.csv", "kpis": "kpi_versions.csv"}
_VERSION_COLUMNS = {"facts": VERSION_COLUMNS, "segments": SEGMENT_VERSION_COLUMNS, "kpis": KPI_COLUMNS}


def versions_path(ticker: str, table: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / VERSION_FILES[table]


def save_versions(ticker: str, table: str, versions: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = versions_path(ticker, table, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    versions.to_csv(path, index=False)
    return path


def load_versions(ticker: str, table: str, root: str | Path | None = None) -> pd.DataFrame:
    """Every filed version of the ``table``'s values ("facts", "segments" or "kpis")."""
    path = versions_path(ticker, table, root)
    if not path.exists():
        raise FileNotFoundError(f"no version history for {ticker.upper()} in {path.parent}; run `finstock extract`")
    text = {"segment": "string", "start": "string", "end": "string", "note": "string", "fact_id": "string"}
    df = pd.read_csv(path, dtype={**text, "filed": "string"})
    for col in ("segment", "start", "fact_id", "filed"):
        if col in df:
            df[col] = df[col].astype(object).where(df[col].notna(), None)
    df["note"] = df["note"].fillna("")
    return df[_VERSION_COLUMNS[table]]


def kpis_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "kpis.csv"


def save_kpis(ticker: str, kpis: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = kpis_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    kpis.to_csv(path, index=False)
    return path


def load_kpis(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """Operating KPIs; empty if the company's plugin reads none or ``extract`` has not run since they were added."""
    path = kpis_path(ticker, root)
    if not path.exists():
        return pd.DataFrame(columns=KPI_COLUMNS)
    df = pd.read_csv(path, dtype={"segment": "string", "start": "string", "end": "string", "note": "string"})
    df["segment"] = df["segment"].astype(object)
    df["start"] = df["start"].astype(object).where(df["start"].notna(), None)
    df["note"] = df["note"].fillna("")
    return df[KPI_COLUMNS]


def segments_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "segments.csv"


def save_segments(ticker: str, segments: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = segments_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    segments.to_csv(path, index=False)
    return path


def load_segments(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """Facts per business segment; empty if ``extract`` has not run since segments were added."""
    path = segments_path(ticker, root)
    if not path.exists():
        return pd.DataFrame(columns=SEGMENT_COLUMNS)
    df = pd.read_csv(
        path, dtype={"segment": "string", "start": "string", "end": "string", "note": "string", "fact_id": "string"}
    )
    df["segment"] = df["segment"].astype(object)
    df["start"] = df["start"].astype(object).where(df["start"].notna(), None)
    df["note"] = df["note"].fillna("")
    return df[SEGMENT_COLUMNS]


def prices_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "prices.csv"


def market_dir(root: str | Path | None = None) -> Path:
    """Data shared by all companies (interest and exchange rates); ``raw/`` keeps downloaded files."""
    return data_dir(root) / "_market"


def rates_path(root: str | Path | None = None) -> Path:
    return market_dir(root) / "rates.csv"


def save_prices(ticker: str, prices: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = prices_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    prices.to_csv(path, index=False)
    return path


def load_prices(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """Daily prices from every source; empty if ``finstock market`` has not run."""
    path = prices_path(ticker, root)
    if not path.exists():
        return pd.DataFrame(columns=PRICE_COLUMNS)
    return pd.read_csv(path, dtype={"date": str, "source": str}).reindex(columns=PRICE_COLUMNS)  # older: no OHLC


def save_rates(rates: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = rates_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    rates.to_csv(path, index=False)
    return path


def load_rates(root: str | Path | None = None) -> pd.DataFrame:
    path = rates_path(root)
    if not path.exists():
        return pd.DataFrame(columns=RATE_COLUMNS)
    return pd.read_csv(path, dtype={"date": str, "series": str, "source": str})[RATE_COLUMNS]


def benchmarks_path(root: str | Path | None = None) -> Path:
    return market_dir(root) / "benchmarks.csv"


def save_benchmarks(benchmarks: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = benchmarks_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    benchmarks.to_csv(path, index=False)
    return path


def load_benchmarks(root: str | Path | None = None) -> pd.DataFrame:
    """Daily prices of the market benchmarks (``parse.market.BENCHMARKS``); empty until ``finstock market`` runs."""
    path = benchmarks_path(root)
    if not path.exists():
        return pd.DataFrame(columns=BENCHMARK_COLUMNS)
    return pd.read_csv(path, dtype={"symbol": str, "date": str, "source": str}).reindex(columns=BENCHMARK_COLUMNS)


def guidance_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "guidance.csv"


def save_guidance(ticker: str, guidance: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = guidance_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    guidance.to_csv(path, index=False)
    return path


def load_guidance(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """Every guidance statement; empty if the plugin reads none or ``extract`` has not run since it was added."""
    path = guidance_path(ticker, root)
    if not path.exists():
        return pd.DataFrame(columns=GUIDANCE_COLUMNS)
    df = pd.read_csv(path, dtype={"report_end": str, "filed": str, "qualifier": str})
    df["qualifier"] = df["qualifier"].fillna("")
    return df[GUIDANCE_COLUMNS]


def documents_path(ticker: str, root: str | Path | None = None) -> Path:
    return data_dir(root) / ticker.upper() / "documents.csv"


def save_documents(ticker: str, documents: pd.DataFrame, root: str | Path | None = None) -> Path:
    path = documents_path(ticker, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    documents.to_csv(path, index=False)
    return path


def load_documents(ticker: str, root: str | Path | None = None) -> pd.DataFrame:
    """One row per archived document with its stored text (``text_path`` relative to the company folder)."""
    path = documents_path(ticker, root)
    if not path.exists():
        return pd.DataFrame(columns=DOCUMENT_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df["pages"] = df["pages"].astype(int)
    df["chars"] = df["chars"].astype(int)
    return df[DOCUMENT_COLUMNS]
