"""Ticker -> company plugin."""

from __future__ import annotations

from .plugin import CompanyPlugin

_PLUGINS: dict[str, type[CompanyPlugin]] = {}


def register(cls: type[CompanyPlugin]) -> type[CompanyPlugin]:
    _PLUGINS[cls.ticker.upper()] = cls
    return cls


def _load_builtin() -> None:
    from .companies import cmg, mcd, sbux  # noqa: F401 - registers on import


def get_plugin(ticker: str) -> CompanyPlugin:
    _load_builtin()
    try:
        return _PLUGINS[ticker.upper()]()
    except KeyError:
        known = ", ".join(sorted(_PLUGINS)) or "none"
        raise KeyError(f"no crawler for {ticker!r} (available: {known})") from None


def tickers() -> list[str]:
    _load_builtin()
    return sorted(_PLUGINS)
