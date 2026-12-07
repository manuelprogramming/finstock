"""McDonald's Corporation (NYSE: MCD)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from ...crawl.irsite import IrSite, LinkRule
from ...plugin import CompanyPlugin
from ...registry import register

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

    extra_labels = {
        "franchised_margin": "Franchised margin",
        "franchised_margin_pct": "Franchised margin %",
        "company_operated_margin": "Company-operated margin",
        "company_operated_margin_pct": "Company-operated margin %",
        "franchised_revenue_share_pct": "Franchised share of revenue",
    }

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
