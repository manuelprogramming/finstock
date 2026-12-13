"""Base class for company plugins: where a company publishes, and how its line items map to our concepts."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .crawl import edgar, wayback
from .crawl.http import Fetcher
from .crawl.irsite import IrSite, walk
from .models import Publication, PublicationRef
from .rules import Coverage, GuidanceCoverage, KpiRule, ResultChecks

DEFAULT_MAPPING = Path(__file__).with_name("concepts.toml")


# Statement groups read from the notes: kept out of the statements (``api.get_financials``) and shown apart.
NOTE_STATEMENTS = ("debt", "leases", "sbc", "tax", "schedule")


@dataclass(frozen=True)
class Concept:
    key: str
    label: str
    statement: str  # "income", "balance", "cashflow", "per_share", "cover", or a note group (NOTE_STATEMENTS)
    tags: tuple[str, ...]  # XBRL tags in order of preference
    additive: bool = True  # quarters of a flow can be derived from year-to-date differences
    components: tuple[str, ...] = ()  # tags that add up to the concept, used when no tag in ``tags`` is reported


def load_mapping(*paths: Path) -> dict[str, Concept]:
    """Concepts from the default mapping, overridden / extended by company mappings (later files win)."""
    concepts: dict[str, Concept] = {}
    for path in paths:
        data = tomllib.loads(Path(path).read_text())
        for key, spec in data.get("concepts", {}).items():
            base = concepts.get(key)
            concepts[key] = Concept(
                key=key,
                label=spec.get("label", base.label if base else key),
                statement=spec.get("statement", base.statement if base else "other"),
                tags=tuple(spec.get("tags", base.tags if base else ())),
                additive=spec.get("additive", base.additive if base else True),
                components=tuple(spec.get("components", base.components if base else ())),
            )
    return concepts


class CompanyPlugin:
    """Subclass per company. Set the class attributes; override methods only where the company differs."""

    ticker: str = ""
    name: str = ""
    currency: str = "USD"
    fiscal_year_end_month: int = 12
    sec_cik: int | None = None  # set for SEC filers
    ir_site: IrSite | None = None
    mapping_file: Path | None = None
    edgar_forms: tuple[str, ...] = edgar.DEFAULT_FORMS  # amendments included
    market_symbol: str = ""  # symbol at the price provider (Tiingo); the ticker when empty
    edgar_8k_items: tuple[str, ...] = edgar.DEFAULT_8K_ITEMS  # 8-K items whose exhibits ``edgar-8k`` archives
    # 8-K filings tagged with the wrong items, or whose release is not exhibit 99.1: accession -> (the items it
    # should report, the release's exhibit type). Each with a comment saying what the filing is.
    edgar_8k_corrections: edgar.Corrections = {}
    extra_labels: dict[str, str] = {}  # labels for rows from extra_metrics
    kpi_kinds: frozenset[str] = frozenset()  # publication kinds that extract_kpis reads (e.g. {"supplement"})
    kpi_labels: dict[str, str] = {}  # labels for KPI keys
    # Release tables with segment results (revenues, margins, operating income) rather than operating KPIs; the
    # values are in kpis.csv all the same, `show --results` lists them apart from `--kpis`.
    result_tables: frozenset[str] = frozenset()
    segment_labels: dict[str, str] = {}  # labels for KPI segment keys
    # Stock splits since the first XBRL filing: (first trading day on the new basis, ratio). Share counts and
    # per-share amounts filed before a split are restated to today's basis.
    splits: tuple[tuple[str, float], ...] = ()
    # Check failures that were investigated and are explained by the filings: (check name, period) -> reason.
    # `validate` reports them as warnings with the reason.
    known_differences: dict[tuple[str, str], str] = {}
    # What the company calls its units ("restaurants", "stores"): unit KPIs share the keys units, units_opened, ...
    # and show as "Units (restaurants)".
    unit_name: str = "units"
    # Relations between the release KPIs that `validate` checks (finstock.rules): segments and parts that add up,
    # flows that explain a count. ``result_checks`` covers the segment results read from release tables.
    kpi_rules: tuple[KpiRule, ...] = ()
    result_checks: ResultChecks | None = None
    # Core KPIs (and guidance) every report should give, and the periods known to be missing with the reason:
    # (KPI or "guidance", period such as "2008Q2" or "FY2025") -> reason. `validate` lists any other gap.
    coverage: tuple[Coverage | GuidanceCoverage, ...] = ()
    known_gaps: dict[tuple[str, str], str] = {}
    guidance_kinds: frozenset[str] = frozenset()  # publication kinds that extract_guidance reads
    # Labels and plausible ranges for the company's own guidance items (the common ones are in parse.guidance and
    # validate.guidance); guidance_actuals gives their reported values.
    guidance_labels: dict[str, str] = {}
    guidance_ranges: dict[str, tuple[float, float]] = {}

    def concepts(self) -> dict[str, Concept]:
        files = [DEFAULT_MAPPING] + ([self.mapping_file] if self.mapping_file else [])
        return load_mapping(*files)

    def sources(self) -> list[str]:
        sources = (("edgar", self.sec_cik), ("edgar-8k", self.sec_cik), ("ir", self.ir_site), ("wayback", self.ir_site))
        return [s for s, ok in sources if ok]

    def discover(self, fetch: Fetcher, source: str, since: str = "") -> list[PublicationRef]:
        if source == "edgar":
            if not self.sec_cik:
                raise ValueError(f"{self.ticker} has no SEC CIK")
            return edgar.filings(fetch, self.sec_cik, self.edgar_forms, since)
        if source == "edgar-8k":
            if not self.sec_cik:
                raise ValueError(f"{self.ticker} has no SEC CIK")
            return edgar.eight_k_exhibits(fetch, self.sec_cik, since, self.edgar_8k_items, self.edgar_8k_corrections)
        if source == "ir":
            if not self.ir_site:
                raise ValueError(f"{self.ticker} has no IR site configuration")
            refs = walk(self.ir_site, lambda url: fetch.get(url).content)
            return [r for r in refs if not since or (r.period_end or "9999") >= since]
        if source == "wayback":
            if not self.ir_site:
                raise ValueError(f"{self.ticker} has no IR site configuration")
            return wayback.documents(fetch, self.ir_site, since)
        raise ValueError(f"unknown source {source!r}")

    def system_sales(self, annual, kpis_annual):  # pandas objects, kept import-free here
        """Sales of all units (currency units by fiscal year) for the growth split and unit economics in
        ``analysis.quality``, where revenue is not that (a franchisor's rent and royalties); default ``None``:
        revenue."""
        return None

    def classify_download(self, ref: PublicationRef, content: bytes) -> PublicationRef:
        """The reference to archive a downloaded document under: for documents whose kind or period only their
        content tells (files named by a code); default: ``ref`` unchanged."""
        return ref

    def segment_key(self, member: str) -> str | None:
        """Key of a business segment from its XBRL member ("abc:NorthAmericaMember" -> "northamerica"); ``None``
        leaves the member out. Companies whose segments change name override this to keep keys stable."""
        return member.split(":")[-1].removesuffix("Member").lower() or None

    def extract_kpis(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        """Operating KPIs from one release or supplement (rows from ``parse.kpis.kpi_row``) and notes on what
        could not be read. Release formats differ per company; default: none."""
        return [], []

    def extract_guidance(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        """Guidance statements from one release (rows from ``parse.guidance.guidance_row``) and notes on what could
        not be read; default: none."""
        return [], []

    def guidance_actuals(self, annual, metrics, kpis_annual) -> dict:  # pandas DataFrames, kept import-free here
        """Reported values of the company's own guidance items: item -> Series by fiscal year ("FY2025"), from the
        annual statements, metrics and release KPIs (``parse.kpis.wide(..., "annual")``); default: none."""
        return {}

    def extra_checks(self, kpis, facts) -> list:  # pandas DataFrames, kept import-free here
        """Company-specific checks that the declared ``kpi_rules`` cannot express (validate.Check list)."""
        return []

    def extra_metrics(self, wide):  # wide: pandas DataFrame, kept import-free here
        """Company-specific derived rows (e.g. restaurant margins); default: none."""
        return None
