"""Plausibility checks on everything ``extract`` and ``market`` produce, and a cross-check against SEC's own XBRL
extraction (pure). One module per kind of data; company-specific relations come from the plugin
(``finstock.rules``)."""

from .core import Check, apply_known
from .coverage import coverage_checks, gap_keys
from .guidance import guidance_checks
from .kpis import kpi_checks, release_result_checks
from .market import market_checks
from .notes import note_checks
from .statements import edgar_crosscheck, outlier_checks, quarter_checks, segment_checks, statement_checks

__all__ = [
    "Check",
    "apply_known",
    "coverage_checks",
    "gap_keys",
    "edgar_crosscheck",
    "guidance_checks",
    "kpi_checks",
    "market_checks",
    "note_checks",
    "outlier_checks",
    "quarter_checks",
    "release_result_checks",
    "segment_checks",
    "statement_checks",
]
