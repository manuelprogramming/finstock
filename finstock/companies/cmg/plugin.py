"""Chipotle Mexican Grill, Inc. (NYSE: CMG).

Calendar fiscal year. Nearly every restaurant is company-operated; licensed restaurants in the Middle East (from
2023) are counted apart. The stock split 50-for-1 on 26 June 2024.

Sources: the SEC filings, and the Wayback Machine's copies of the investor site's documents (annual reports with the
shareholder letters, non-GAAP reconciliations; see documents.py). ir.chipotle.com itself is not crawled: it draws its
listings with JavaScript and its robots.txt disallows PDFs. The quarterly results release (8-K item 2.02, exhibit
99.1) carries the statements, the restaurant data and the outlook.
"""

from __future__ import annotations

from pathlib import Path

from ...crawl import wayback
from ...crawl.http import Fetcher
from ...models import Publication, PublicationRef
from ...plugin import CompanyPlugin
from ...registry import register
from ...rules import CountChange, Coverage, GuidanceCoverage, PartsAddUp
from . import documents, guidance, kpis

# The deferred tax table has a fourth line, "Valuation allowance", that federal + state + foreign leave out (until
# FY2022; from FY2023 the foreign line includes it). The filings tag it
# us-gaap:ValuationAllowanceDeferredTaxAssetChangeInAmount with the opposite sign to the table, so it is not read.
_DEFERRED = "deferred tax: federal + state + foreign = total"
_ALLOWANCE = {2014: 3.0, 2015: 2.3, 2016: 2.4, 2019: 2.7, 2020: 6.9, 2021: 7.5, 2022: -3.5}
KNOWN_DIFFERENCES = {
    (_DEFERRED, f"FY{fy}"): f"the table's valuation allowance line (${amount:+.1f}M) is not among the parts"
    for fy, amount in _ALLOWANCE.items()
} | {
    # The FY2020 10-K tags the FY2018 tax lines with sign="-"; SEC's company facts keep that filing's value,
    # extract keeps the sign the other 10-Ks give (pretax 268.4 - tax 91.9 = net income 176.6).
    ("EDGAR cross-check (income_tax)", "FY2018"): "SEC keeps the FY2020 10-K's sign error; the other 10-Ks agree",
    # 2006 is before the coverage period: two closures in 2006 appear only in later releases' quarter columns.
    **{
        key: "2006: the releases' openings and closures differ from the change in the count by two"
        for key in (
            ("opened - closed = change in company-owned units", "FY2006"),
            (
                "quarters add up (units opened company operated - units acquired - units closed company operated)",
                "FY2006",
            ),
            ("restated (units_closed_company_operated, total)", "2006Q3"),
            ("restated (units_closed_company_operated, total)", "2006Q4"),
        )
    },
}


@register
class Chipotle(CompanyPlugin):
    ticker = "CMG"
    name = "Chipotle Mexican Grill, Inc."
    currency = "USD"
    fiscal_year_end_month = 12
    sec_cik = 1058090
    mapping_file = Path(__file__).with_name("mapping.toml")
    splits = (("2024-06-26", 50.0),)  # 50-for-1, first trading day on the split basis
    unit_name = "restaurants"
    ir_site = documents.SITE  # for the Wayback Machine only (``sources``)

    def sources(self) -> list[str]:
        return ["edgar", "edgar-8k", "wayback"]  # not "ir": robots.txt disallows the site's PDFs

    def discover(self, fetch: Fetcher, source: str, since: str = "") -> list[PublicationRef]:
        if source == "ir":
            raise ValueError("ir.chipotle.com is not crawled (robots.txt disallows its PDFs); use --source wayback")
        if source == "wayback":
            return wayback.documents(fetch, self.ir_site, since) + documents.static_files(fetch)
        return super().discover(fetch, source, since)

    edgar_8k_corrections = {
        # Q1 2016 results (26 April 2016): the release is exhibit 99, not 99.1.
        "0001058090-16-000067": (("2.02", "9.01"), "EX-99"),
        # Q2 2016 results (21 July 2016): filed with item 9.01 only, so a search for results (2.02) misses it.
        "0001058090-16-000078": (("2.02", "9.01"), "EX-99.1"),
    }

    def classify_download(self, ref: PublicationRef, content: bytes) -> PublicationRef:
        return documents.classify(ref, content)

    # Supplements: the exhibit 99.2 tables some releases come with. The 10-K: employees.
    kpi_kinds = frozenset({"earnings_release", "supplement", "10-K"})
    kpi_labels = kpis.KPI_LABELS
    kpi_rules = (
        PartsAddUp("units", ("units_company_operated", "units_licensed"), "company-owned + partner-operated = units"),
        PartsAddUp(
            "units_opened",
            ("units_opened_company_operated", "units_opened_licensed"),
            "company-owned + partner-operated = units opened",
        ),
        CountChange(
            "units_company_operated",
            ("units_opened_company_operated", "units_acquired"),
            ("units_closed_company_operated",),
            name="opened - closed = change in company-owned units",
        ),
    )

    guidance_kinds = frozenset({"earnings_release", "supplement"})
    guidance_labels = guidance.GUIDANCE_LABELS
    guidance_ranges = guidance.GUIDANCE_RANGES

    def extract_guidance(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        return guidance.extract(pub, content)

    def guidance_actuals(self, annual, metrics, kpis_annual) -> dict:  # pandas DataFrames
        return guidance.guidance_actuals(kpis_annual)

    # From fiscal 2007 (earlier statements are out of scope).
    coverage = (
        Coverage("comparable_sales", "2007-03-31"),
        Coverage("comparable_sales", "2007-12-31", months=12, annual=True),
        Coverage("units", "2007-03-31", months=None),
        Coverage("units_opened", "2007-03-31"),
        Coverage("average_restaurant_sales", "2007-03-31", months=None),
        Coverage("employees", "2007-12-31", months=None, annual=True),
        GuidanceCoverage(2007),
    )
    known_gaps = {
        ("guidance", "FY2020"): "from 2020 Q1 the releases withdraw the 2020 outlook (COVID-19)",
    }

    def extract_kpis(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        if pub.kind == "10-K":
            return kpis.employees(pub, content, self.fiscal_year_end_month), []
        if "2.02" not in pub.title:
            return [], []
        return kpis.release(pub, content, self.fiscal_year_end_month)

    known_differences = KNOWN_DIFFERENCES
