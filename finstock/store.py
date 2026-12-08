"""Extracted facts per ticker, stored as ``<data>/<TICKER>/facts.csv`` (a findb repository can replace this later)."""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from .parse.kpis import KPI_COLUMNS
from .parse.normalize import FACT_COLUMNS, SEGMENT_COLUMNS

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
