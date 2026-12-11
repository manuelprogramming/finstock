"""Starbucks Corporation (NASDAQ: SBUX).

The fiscal year is 52 or 53 weeks and ends on the Sunday closest to 30 September (fiscal 2025: 28 September 2025),
so quarters end late in December, March, June and September.
"""

from __future__ import annotations

import re
from pathlib import Path

from ...crawl.irsite import IrSite, LinkRule
from ...models import Publication
from ...plugin import CompanyPlugin
from ...registry import register
from ...rules import CountChange, Coverage, GuidanceCoverage, PartsAddUp, SegmentsAddUp
from . import guidance, kpis

IR_BASE = "https://investor.starbucks.com/"


@register
class Starbucks(CompanyPlugin):
    ticker = "SBUX"
    name = "Starbucks Corporation"
    currency = "USD"
    fiscal_year_end_month = 9
    sec_cik = 829224
    mapping_file = Path(__file__).with_name("mapping.toml")
    splits = (("2015-04-09", 2.0),)  # 2-for-1, distributed 8 April 2015 (earlier splits predate XBRL)

    # XBRL members of the business segments axis -> stable segment keys. Starbucks reorganised three times:
    # FY2009-11 U.S. / International / Global Consumer Products; FY2012-18 Americas / China-Asia Pacific / EMEA /
    # Channel Development / other; FY2019-21 Americas / International; from FY2022 North America / International.
    # The FY2011 "International" (everything outside the U.S.) is not the FY2019 one (outside North America), so
    # it has its own key. The reportable-segments total and the brand members (Teavana, ...) are left out.
    SEGMENT_MEMBERS = (
        ("us", r"sbux:(?:US|UnitedStates)Member"),
        ("international_fy2011", r"sbux:InternationalMember"),
        ("consumer_products", r"sbux:Global(?:CPG|ConsumerProductsGroup)Member"),
        ("americas", r"sbux:Americas(?:Segment)?Member"),
        ("cap", r"sbux:China(?:And)?AsiaPacific(?:Segment)?Member"),
        ("emea", r"sbux:(?:EMEASegment|EuropeMiddleEastAndAfrica)Member"),
        ("north_america", r"sbux:NorthAmericaSegmentMember"),
        ("international", r"sbux:InternationalSegmentMember"),
        ("channel_development", r"sbux:ChannelDevelopmentMember"),
        ("other", r"(?:sbux:AllOther|us-gaap:AllOtherSegments)Member"),
        ("corporate", r"(?:sbux:UnallocatedCorporate|us-gaap:(?:CorporateAndOther|UnallocatedAmountToSegment))Member"),
    )

    kpi_kinds = frozenset({"10-K", "earnings_release"})
    kpi_labels = kpis.KPI_LABELS
    segment_labels = {**kpis.SEGMENT_LABELS, "outside_us": "Outside the U.S."}
    unit_name = "stores"
    kpi_rules = (
        SegmentsAddUp("units"),
        PartsAddUp("units", ("units_company_operated", "units_licensed"), "company-operated + licensed = units"),
        PartsAddUp(
            "units_net_opened",
            ("units_net_opened_company_operated", "units_net_opened_licensed"),
            "company-operated + licensed = units net opened",
        ),
        # Transfers between segments and ownership types are inside the net figure; the company total is compared.
        CountChange("units", ("units_net_opened",), name="net opened = change in units"),
    )
    guidance_labels = guidance.GUIDANCE_LABELS

    def guidance_actuals(self, annual, metrics, kpis_annual) -> dict:  # pandas DataFrames
        return guidance.guidance_actuals(kpis_annual)

    def extract_kpis(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        if pub.kind == "10-K":
            return kpis.employees(pub, content, self.fiscal_year_end_month), []
        if pub.kind == "earnings_release":
            return kpis.release(pub, content, self.fiscal_year_end_month)
        return [], []

    guidance_kinds = frozenset({"earnings_release", "investor_update"})

    def extract_guidance(self, pub: Publication, content: bytes) -> tuple[list[dict], list[str]]:
        if pub.kind == "investor_update":
            return guidance.targets(pub, content)
        return guidance.extract(pub, content, self.splits)

    def segment_key(self, member: str) -> str | None:
        for key, pattern in self.SEGMENT_MEMBERS:
            if re.fullmatch(pattern, member):
                return key
        return None

    _DIVIDENDS = "dividends (Tiingo ex-dates) = dividends declared (10-K)"
    _OPERATING = "revenue - costs + equity investees = operating income"
    _PARTIAL = "FY2012 reorganisation: the filing tags only some of the segments"
    # Core KPIs from fiscal 2007 (earlier statements are out of scope).
    coverage = (
        Coverage("comparable_sales", "2006-12-31"),
        Coverage("units", "2006-12-31", months=None),
        Coverage("units_net_opened", "2006-12-31"),
        Coverage("employees", "2007-09-30", months=None, annual=True),
        GuidanceCoverage(2007),
    )
    _NO_TOTAL = "the release gives U.S. and International comparable sales, no company total"
    known_gaps = {
        ("comparable_sales", "2008Q2"): "the release gives only a 'mid-single-digit decline' in U.S. comparable sales",
        (
            "comparable_sales",
            "2008Q3",
        ): "the release gives only a 'slight deterioration' from Q2 in U.S. comparable sales",
        ("comparable_sales", "2008Q4"): _NO_TOTAL + " for the quarter (-8% and flat)",
        ("guidance", "FY2022"): "the Q4 FY2021 release defers the fiscal 2022 targets to the earnings call",
    }
    known_differences = {
        # The dividend usually declared in the fourth quarter was declared in Q1 FY2021 during the pandemic: FY2020
        # declares three dividends (3 x $0.41), FY2021 five (4 x $0.45 + $0.49).
        (_DIVIDENDS, "FY2020"): "Q4 FY2020 dividend declared in Q1 FY2021 (three declarations in FY2020)",
        (_DIVIDENDS, "FY2021"): "Q4 FY2020 dividend declared in Q1 FY2021 (five declarations in FY2021)",
        # The $91.3M gain on selling the Seattle's Best Coffee brand to Nestlé is a separate line after total costs;
        # its element (GainLossOnDispositionOfAssets1) means a line inside costs in the FY2020-22 10-Qs.
        (_OPERATING, "FY2023"): "Seattle's Best Coffee divestiture gain ($91.3M) is outside total costs",
        (_OPERATING, "2023Q2"): "Seattle's Best Coffee divestiture gain ($91.3M) is outside total costs",
        # The FY2011 gain on sale of properties ($30.2M) fell in Q4; the 9-month 10-Q has no such line to derive it.
        (_OPERATING, "2011Q4"): "gain on sale of properties ($30.2M) is only in the full-year figures",
        # Revenue restated in later filings (FY2014 10-Qs); the segments are as first filed.
        ("segments add up (revenue)", "FY2012"): "total restated later ($22.7M lower); segments as first filed",
        ("segments add up (revenue)", "2013Q1"): "total restated later ($6.4M lower); segments as first filed",
        ("segments add up (revenue)", "2013Q2"): "total restated later ($6.3M lower); segments as first filed",
        # During the FY2012 reorganisation some filings tag only part of the segments (no "all other", no
        # unallocated corporate, or only two segments for a balance).
        ("segments add up (revenue)", "2011Q1"): _PARTIAL,
        ("segments add up (operating income)", "2011Q1"): _PARTIAL,
        ("segments add up (goodwill)", "2011Q4"): _PARTIAL,
        ("segments add up (goodwill)", "2012Q1"): _PARTIAL,
        ("segments add up (equity investee income)", "2012Q1"): _PARTIAL,
    }
    # investor.starbucks.com (a Q4 site) allows crawling with a 10-second Crawl-delay, which the fetcher keeps. Its
    # listing pages are drawn by JavaScript, so the crawl starts from the sitemap's event pages, which link the
    # call transcript, the slides, the "Earnings at a Glance" summary and the release. Documents sit on Q4's CDN;
    # the ``wayback`` source lists archived copies there for the years the event pages no longer reach.
    ir_site = IrSite(
        start_urls=(),
        follow_prefixes=(IR_BASE,),
        sitemap_urls=(f"{IR_BASE}Sitemap.ashx",),
        sitemap_pattern=r"/events-presentations/event-details/",
        document_prefixes=("s203.q4cdn.com/326826266/files/doc_",),
        fiscal_year_end_month=9,
        rules=(
            LinkRule("transcript", r"transcript|earnings[-_ ]?call|call[-_ ]?transcript"),
            LinkRule("annual_report", r"annual[-_ ]?report"),
            LinkRule("10-K", r"10-?k\b"),
            LinkRule("10-Q", r"10-?q\b"),
            LinkRule("supplement", r"at[-_ ]?a[-_ ]?glance|supplement|financial[-_ ]?(?:data|summary)"),
            LinkRule("earnings_release", r"exhibit[-_ ]?99|earnings[-_ ]?release|results[-_ ]?release"),
            LinkRule("investor_update", r"investor[-_ ]?day|biennial|reinvention|strategy"),
            LinkRule("presentation", r"presentation|slides|\bdeck\b|webcast"),
        ),
        exclude=(r"proxy", r"governance", r"code[-_ ]of[-_ ]conduct", r"impact[-_ ]?report|esg", r"voting"),
        max_depth=0,
    )
