"""McDonald's checks that the declared KPI rules cannot express, and its guidance items' reported values (pure)."""

from __future__ import annotations

import pandas as pd

from ...parse.guidance import row
from ...parse.kpis import year_before
from ...rules import CountChange, Coverage, GuidanceCoverage, PartsAddUp, ResultChecks, SegmentsAddUp
from ...validate import Check
from ...validate.core import kpi_period

FRANCHISE_TYPES = ("conventional_franchised", "developmental_licensed", "foreign_affiliated")

KPI_RULES = (
    SegmentsAddUp("units"),
    SegmentsAddUp("franchised_sales", 2e6, 2e-3),
    PartsAddUp("units", ("units_franchised", "units_company_operated"), "franchised + company-operated = units"),
    PartsAddUp(
        "units_franchised",
        tuple(f"units_{t}" for t in FRANCHISE_TYPES),
        "franchise types = franchised units",
        all_parts=False,
    ),
    PartsAddUp(
        "franchised_sales",
        tuple(f"franchised_sales_{t}" for t in FRANCHISE_TYPES),
        "ownership types add up (franchised sales)",
        2e6,
        2e-3,
        all_parts=False,
    ),
    CountChange("units", ("units_opened",), ("units_closed",), "opened - closed = change in units"),
)

RESULT_CHECKS = ResultChecks(
    money=(
        "revenue",
        "restaurant_revenues",
        "franchised_revenues",
        "company_operated_sales",
        "restaurant_margin",
        "franchised_margin",
        "company_operated_margin",
        "sga",
        "operating_income",
    ),
    parts=(
        ("restaurant_revenues", ("franchised_revenues", "company_operated_sales")),
        ("restaurant_margin", ("franchised_margin", "company_operated_margin")),
    ),
    filed=("revenue", "operating_income", "franchised_revenues", "company_operated_sales", "sga"),
    complete="franchised_revenues",  # since 2019 the developmental licensed markets' company margin is blank
)

GUIDANCE_LABELS = {
    "sga_growth_cc": "SG&A growth (constant currency)",
    "sga_pct_systemwide": "SG&A as % of systemwide sales",
    "unit_growth_contribution": "Net unit growth contribution to systemwide sales growth (cc)",
}
GUIDANCE_RANGES = {
    "sga_pct_systemwide": (0.0, 0.2),
    "unit_growth_contribution": (0.0, 0.2),
    "sga_growth_cc": (-0.5, 0.5),
}


def guidance_actuals(annual: pd.DataFrame, kpis_annual: pd.DataFrame) -> dict[str, pd.Series]:
    franchised = row(kpis_annual, ("franchised_sales", "total"))
    systemwide = franchised + row(annual, "company_operated_sales").reindex(franchised.index)
    # Systemwide sales growth in constant currencies is comparable sales plus net unit expansion (and small effects
    # such as a leap day): the difference approximates what new restaurants contributed.
    unit_growth = row(kpis_annual, ("systemwide_sales_growth_cc", "total")) - row(
        kpis_annual, ("comparable_sales", "total")
    )
    return {
        "sga_growth_cc": row(kpis_annual, ("sga_growth_cc", "total")),
        "sga_pct_systemwide": row(annual, "sga").reindex(systemwide.index) / systemwide,
        "unit_growth_contribution": unit_growth.round(4),
    }


def systemwide_crosscheck(kpis: pd.DataFrame, facts: pd.DataFrame) -> list[Check]:
    """Systemwide sales = franchised sales (release) + company-operated sales (filed statements). The release
    states its growth in whole percent, so the computed growth must be within 1 point."""
    if kpis.empty or facts.empty:
        return []
    out: list[Check] = []
    co = facts[facts["concept"] == "company_operated_sales"]
    company = {(r.end, r.months): r.value for r in co.itertuples() if not pd.isna(r.months)}
    total = kpis[kpis["segment"] == "total"]
    franchised = {(r.end, r.months): r.value for r in total[total["kpi"] == "franchised_sales"].itertuples()}
    growth = total[total["kpi"] == "systemwide_sales_growth"]
    for _, g in growth.iterrows():
        now, before = (g["end"], g["months"]), (year_before(g["end"]), g["months"])
        if not all(key in d for key in (now, before) for d in (company, franchised)):
            continue
        calc = (franchised[now] + company[now]) / (franchised[before] + company[before]) - 1
        ok = abs(calc - g["value"]) <= 0.01
        out.append(
            Check(
                "systemwide sales growth = franchised + company-operated sales",
                kpi_period(g),
                "ok" if ok else "warn",
                f"{calc:.1%} computed vs {g['value']:.0%} reported",
            )
        )
    return out


# Core KPIs from 2007 (earlier statements are out of scope). Restaurant openings and employees are annual (10-K).
COVERAGE = (
    Coverage("comparable_sales", "2007-03-31"),
    Coverage("units", "2007-03-31", months=None),
    Coverage("units_opened", "2007-12-31", annual=True, months=12),
    Coverage("employees", "2007-12-31", months=None, annual=True),
    GuidanceCoverage(2007),
)
