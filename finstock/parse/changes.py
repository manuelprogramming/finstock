"""What changed between two extracts of the same table (pure).

A change to a shared parser can move figures of every company. ``extract`` compares each table it writes with the
one it replaces and reports rows added, removed and changed, so a regression shows on the next run (the data
itself cannot be committed, so the test suite cannot check it).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

# table -> (columns that identify a row, columns compared)
TABLES = {
    "facts": (["concept", "start", "end"], ["value"]),
    "segments": (["segment", "concept", "start", "end"], ["value"]),
    "kpis": (["kpi", "segment", "start", "end"], ["value"]),
    "guidance": (["item", "fy", "report_end", "url", "text"], ["low", "high"]),
}


@dataclass
class Changes:
    table: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def summary(self) -> str:
        return f"{self.table}: {len(self.added)} added, {len(self.removed)} removed, {len(self.changed)} changed"

    def lines(self) -> list[str]:
        return [f"+ {r}" for r in self.added] + [f"- {r}" for r in self.removed] + [f"~ {r}" for r in self.changed]


def compare(table: str, old: pd.DataFrame, new: pd.DataFrame) -> Changes:
    """Rows of ``new`` that ``old`` did not have, rows it lost, and rows whose values moved (more than rounding)."""
    key, values = TABLES[table]
    out = Changes(table)
    before, after = _indexed(old, key, values), _indexed(new, key, values)
    for k in after.keys() - before.keys():
        out.added.append(_describe(k, after[k]))
    for k in before.keys() - after.keys():
        out.removed.append(_describe(k, before[k]))
    for k in after.keys() & before.keys():
        if not all(_same(a, b) for a, b in zip(before[k], after[k], strict=True)):
            out.changed.append(f"{' | '.join(k)}: {_values(before[k])} -> {_values(after[k])}")
    for rows in (out.added, out.removed, out.changed):
        rows.sort()
    return out


def _indexed(df: pd.DataFrame, key: list[str], values: list[str]) -> dict[tuple[str, ...], tuple[float, ...]]:
    if df.empty:
        return {}
    keys = df[key].astype(object).where(df[key].notna(), "").astype(str)
    vals = df[values].apply(pd.to_numeric, errors="coerce")
    return {tuple(k): tuple(v) for k, v in zip(keys.itertuples(index=False), vals.itertuples(index=False), strict=True)}


def _same(a: float, b: float) -> bool:
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _values(v: tuple[float, ...]) -> str:
    return " .. ".join(f"{x:g}" for x in v)


def _describe(key: tuple[str, ...], values: tuple[float, ...]) -> str:
    return f"{' | '.join(key)}: {_values(values)}"
