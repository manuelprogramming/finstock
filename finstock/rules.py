"""Relations between a company's release KPIs that ``validate`` checks (pure, no imports).

A company plugin lists the relations its releases obey (``CompanyPlugin.kpi_rules``, ``result_checks``); the checks
themselves are the same for every company. McDonald's franchised plus company-operated restaurants add up to all
restaurants, Starbucks' company-operated plus licensed stores to all stores: both are a ``PartsAddUp`` on ``units``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SegmentsAddUp:
    """The segments of a KPI add up to its total, within one report."""

    kpi: str
    abs_tol: float = 0.5
    rel_tol: float = 0.0


@dataclass(frozen=True)
class PartsAddUp:
    """KPIs that add up to another, within one report and segment (company-operated + licensed = units).

    ``all_parts``: check only reports that give every part; otherwise any two or more (a segment without one of the
    franchise types leaves it out)."""

    total: str
    parts: tuple[str, ...]
    name: str = ""
    abs_tol: float = 0.5
    rel_tol: float = 0.0
    all_parts: bool = True

    @property
    def label(self) -> str:
        return self.name or f"{' + '.join(p.replace('_', ' ') for p in self.parts)} = {self.total.replace('_', ' ')}"


@dataclass(frozen=True)
class CountChange:
    """A fiscal year's flows explain the change in a year-end count (units opened less closed = change in units),
    for the company total. Where the flows are also reported per quarter, the four quarters add up to the year. The
    count can move for other reasons too (acquired or divested markets), so a difference is a warning."""

    count: str
    inflows: tuple[str, ...]
    outflows: tuple[str, ...] = ()
    name: str = ""

    @property
    def label(self) -> str:
        flows = " + ".join(self.inflows) + "".join(f" - {f}" for f in self.outflows)
        return self.name or f"{flows.replace('_', ' ')} = change in {self.count.replace('_', ' ')}"


KpiRule = SegmentsAddUp | PartsAddUp | CountChange


@dataclass(frozen=True)
class ResultChecks:
    """Segment results read from the releases (revenues, margins, operating income).

    ``money``: KPIs in currency whose segments add up to the total; ``parts``: (total, parts) within a segment;
    ``filed``: KPIs that the 10-K/10-Q report too (statement concept or business segment of the same key);
    ``complete``: a KPI whose segments a complete report gives; a KPI with fewer segments in that report (a blank
    cell) is not summed."""

    money: tuple[str, ...]
    parts: tuple[tuple[str, tuple[str, ...]], ...] = ()
    filed: tuple[str, ...] = ()
    complete: str = ""


@dataclass(frozen=True)
class Coverage:
    """A KPI every report should give from ``since`` (ISO date of the first period end) to the latest filed quarter:
    ``validate`` warns for each fiscal quarter without it (``months`` 3 for a flow, ``None`` for a count at the period
    end), or each fiscal year with ``annual`` (a 12-month flow, or a year-end count such as employees). A period that
    no report covers is listed in ``CompanyPlugin.known_gaps``."""

    kpi: str
    since: str
    segment: str = "total"
    months: int | None = 3
    annual: bool = False


@dataclass(frozen=True)
class GuidanceCoverage:
    """Guidance for every fiscal year from ``since`` (a fiscal year) to the year after the latest filed one."""

    since: int
