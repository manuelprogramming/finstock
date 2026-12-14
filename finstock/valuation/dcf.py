"""Discounted cash flow arithmetic (pure): the growth path, present value, terminal value, discount rate and a
bisection solver (no SciPy)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

YEARS = 10  # explicit forecast years
HIGH_GROWTH_YEARS = 5  # years at the solved growth rate; the rest fade in a straight line to the terminal rate


def growth_path(growth: float, terminal: float, years: int = YEARS, high: int = HIGH_GROWTH_YEARS) -> list[float]:
    """Growth rate for each forecast year: ``growth`` for ``high`` years, then a straight line to ``terminal`` in
    the last year."""
    fade = years - high
    return [growth] * high + [growth + (terminal - growth) * j / fade for j in range(1, fade + 1)]


def cash_flows(base: float, rates: Sequence[float]) -> list[float]:
    out, flow = [], base
    for rate in rates:
        flow *= 1 + rate
        out.append(flow)
    return out


def present_value(
    base: float, growth: float, discount: float, terminal: float, times: Sequence[float]
) -> tuple[float, float]:
    """Present value of the forecast cash flows and of the terminal value (Gordon growth on the last year), each
    flow discounted over ``times`` (years from the valuation day to the end of each forecast year)."""
    flows = cash_flows(base, growth_path(growth, terminal, len(times)))
    explicit = sum(f / (1 + discount) ** t for f, t in zip(flows, times, strict=True))
    tail = flows[-1] * (1 + terminal) / (discount - terminal) / (1 + discount) ** times[-1]
    return explicit, tail


def bisect(f: Callable[[float], float], low: float, high: float, tol: float = 1e-9, steps: int = 200) -> float:
    """Root of an increasing ``f`` in [low, high]; NaN if it has none there."""
    f_low, f_high = f(low), f(high)
    if math.isnan(f_low) or math.isnan(f_high) or f_low > 0 or f_high < 0:
        return math.nan
    for _ in range(steps):
        mid = (low + high) / 2
        if f(mid) < 0:
            low = mid
        else:
            high = mid
        if high - low < tol:
            break
    return (low + high) / 2


def wacc(equity: float, debt: float, cost_of_equity: float, cost_of_debt: float, tax: float) -> float:
    """Weighted average cost of capital at market weights (debt at book value); no debt: the cost of equity."""
    debt = max(debt, 0.0) if not math.isnan(debt) else 0.0
    if debt == 0:
        return cost_of_equity
    total = equity + debt
    return equity / total * cost_of_equity + debt / total * cost_of_debt * (1 - tax)
