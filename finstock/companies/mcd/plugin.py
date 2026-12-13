"""McDonald's Corporation (NYSE: MCD)."""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from ...crawl.irsite import IrSite, LinkRule
from ...models import Publication
from ...plugin import CompanyPlugin
from ...registry import register
from . import checks, guidance, kpis

IR_BASE = "https://corporate.mcdonalds.com/corpmcd/investors"


@register
class McDonalds(CompanyPlugin):
    ticker = "MCD"
    name = "McDonald's Corporation"
    currency = "USD"
    fiscal_year_end_month = 12
    sec_cik = 63908
    mapping_file = Path(__file__).with_name("mapping.toml")
    # The IR site sits behind bot protection that refuses automated clients on any network (robots.txt answers 403),
    # so `--source ir` finds nothing; `--source wayback` gets archived copies of the same documents. The link rules
    # match the document names used on the site; adjust them here if McDonald's renames its publications.
    ir_site = IrSite(
        start_urls=(f"{IR_BASE}.html",),
        follow_prefixes=(IR_BASE,),
        # The site's PDFs live outside the investor pages; the ``wayback`` source lists archived copies from here.
        document_prefixes=("corporate.mcdonalds.com/content/dam/sites/corp/nfl/pdf/",),
        rules=(
            LinkRule("transcript", r"transcript"),
            LinkRule("annual_report", r"annual[-_ ]?report"),
            LinkRule("10-K", r"10-?k\b"),
            LinkRule("10-Q", r"10-?q\b"),
            LinkRule("earnings_release", r"investor[-_ ]?release|earnings[-_ ]?release|financial[-_ ]?results"),
            LinkRule("supplement", r"supplement|financial[-_ ]?information|data[-_ ]?book"),
            LinkRule("press_release", r"press[-_ ]?release|dividend[-_ ]?release"),
            LinkRule(
                "presentation",
                r"presentation|investor[-_ ]?(day|update|overview)|slides|\bdeck\b|(?<![a-z])iu[-_ ]?fact[-_ ]?sheet",
            ),
        ),
        exclude=(
            r"proxy",
            r"governance",
            r"code[-_ ]of[-_ ]conduct",
            r"esg|impact[-_ ]?report|purpose[-_ ]?impact",
            r"voting[-_ ]results",
        ),
        max_depth=2,
    )

    # Comparable sales, systemwide sales, franchised sales and restaurant counts from the quarterly supplement
    # (8-K item 2.02, exhibit 99.2); see kpis.py.
    # 10-K: restaurants opened and closed, debt maturities, employees.
    # Exhibits and investor releases (2007-2015): monthly sales.
    kpi_kinds = frozenset({"supplement", "10-K", "exhibit", "press_release"})
    kpi_labels = kpis.KPI_LABELS
    result_tables = frozenset(kpis.RESULT_SECTIONS)
    segment_labels = kpis.SEGMENT_LABELS
    unit_name = "restaurants"
    kpi_rules = checks.KPI_RULES
    coverage = checks.COVERAGE
    result_checks = checks.RESULT_CHECKS
    guidance_labels = checks.GUIDANCE_LABELS
    guidance_ranges = checks.GUIDANCE_RANGES

    # XBRL members of the business segments axis -> the segment keys of the release KPIs.
    SEGMENT_MEMBERS = (
        ("us", r"(?:mcd:U\.?S\.?Market|mcd:UnitedStates|country:US)(?:Member)?"),
        ("iom", r"mcd:InternationalOperatedMarkets(?:Segment)?Member"),
        ("idl", r"mcd:InternationalDevelopmentalLicensedMarkets(?:and|And)?Corporate(?:Segment)?Member"),
        ("ilm", r"mcd:InternationalLeadMarkets(?:Segment)?Member"),
        ("hgm", r"mcd:HighGrowthMarkets(?:Segment)?Member"),
        ("fm", r"mcd:FoundationalMarkets(?:and|And)?Corporate(?:Segment)?Member"),
        ("europe", r"(?:mcd|us-gaap):Europe(?:Segment)?Member"),
        ("apmea", r"mcd:AsiaPacificMiddleEastAfrica(?:Segment)?Member"),
        # The Q3 2010 10-Q names Other Countries & Corporate "CorporateAndOther" (same values as occ elsewhere).
        ("occ", r"mcd:(?:OtherCountriesAndCorporate|CorporateAndOther)(?:Segment)?Member"),
    )

    def segment_key(self, member: str) -> str | None:
        for key, pattern in self.SEGMENT_MEMBERS:
            if re.fullmatch(pattern, member):
                return key
        return None

    guidance_kinds = frozenset({"supplement", "investor_update"})

    def extract_guidance(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        if pub.kind == "investor_update":
            return guidance.targets(pub, content)
        if "2.02" not in pub.title:
            return [], []
        return guidance.extract(pub, content)

    def extract_kpis(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        if pub.kind == "10-K":
            fye = self.fiscal_year_end_month
            rows = kpis.openings(pub, content, fye) + kpis.debt_maturities(pub, content, fye)
            return rows + kpis.employees(pub, content, fye), []
        if pub.kind in ("exhibit", "press_release"):
            return kpis.monthly_sales(pub, content, self.fiscal_year_end_month), []
        if "2.02" not in pub.title:  # supplements to investor-day releases (item 7.01) have other tables
            return [], []
        rows, skipped = kpis.extract(pub, content, self.fiscal_year_end_month)
        if not any(r["kpi"] == "sga_growth_cc" and r["segment"] == "total" and r["months"] == 12 for r in rows):
            rows += kpis.sga_text(pub, content, self.fiscal_year_end_month)  # e.g. FY2011: only in the text
        return rows, skipped

    def guidance_actuals(self, annual: pd.DataFrame, metrics: pd.DataFrame, kpis_annual: pd.DataFrame) -> dict:
        return checks.guidance_actuals(annual, kpis_annual)

    def extra_checks(self, kpis: pd.DataFrame, facts: pd.DataFrame) -> list:
        return checks.systemwide_crosscheck(kpis, facts)

    extra_labels = {
        "franchised_margin": "Franchised margin",
        "franchised_margin_pct": "Franchised margin %",
        "company_operated_margin": "Company-operated margin",
        "company_operated_margin_pct": "Company-operated margin %",
        "franchised_revenue_share_pct": "Franchised share of revenue",
    }

    def system_sales(self, annual: pd.DataFrame, kpis_annual: pd.DataFrame) -> pd.Series | None:
        """Systemwide sales (franchised + company-operated restaurants, from the supplement), FY2009 on: revenue is
        mostly franchisees' rent and royalties."""
        keys = [("franchised_sales", "total"), ("company_operated_sales", "total")]
        if not all(key in kpis_annual.index for key in keys):
            return None
        return kpis_annual.loc[keys[0]] + kpis_annual.loc[keys[1]]

    def extra_metrics(self, wide: pd.DataFrame) -> pd.DataFrame | None:
        """Restaurant-level margins, the figures McDonald's itself reports as 'restaurant margins'."""
        need = {"company_operated_sales", "company_operated_expenses", "franchised_revenues", "franchised_occupancy"}
        if not need <= set(wide.index):
            return None
        co_margin = wide.loc["company_operated_sales"] - wide.loc["company_operated_expenses"]
        fr_margin = wide.loc["franchised_revenues"] - wide.loc["franchised_occupancy"]
        return pd.DataFrame(
            {
                "franchised_margin": fr_margin,
                "franchised_margin_pct": fr_margin / wide.loc["franchised_revenues"],
                "company_operated_margin": co_margin,
                "company_operated_margin_pct": co_margin / wide.loc["company_operated_sales"],
                "franchised_revenue_share_pct": wide.loc["franchised_revenues"] / wide.loc["revenue"],
            }
        ).T
