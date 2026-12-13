"""Analysis of the extracted data (pure): ``metrics`` (margins, cash flow, net debt), ``leases`` (lease debt for the
lease-adjusted view, estimated before ASC 842), ``quality`` (returns on capital, growth split, unit economics,
guidance track record). ``from finstock import analysis`` keeps the names of the former ``analysis.py``."""

from .metrics import COUNTS, METRIC_LABELS, PERCENT, RATIOS, is_percent, metrics
from .quality import QUALITY_PERCENT

PERCENT |= QUALITY_PERCENT
RATIOS |= {"lease_debt_estimated", "growth_comps_from_quarters"}  # flags, 1 = yes
THOUSANDS = {"sales_per_unit", "average_unit_sales_reported", "operating_income_per_unit", "capex_per_opening"}

__all__ = ["COUNTS", "METRIC_LABELS", "PERCENT", "RATIOS", "THOUSANDS", "is_percent", "metrics"]
