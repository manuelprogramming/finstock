"""10-K notes: debt maturities and employees from the text, schedules, lease balances, note checks and metrics."""

from dataclasses import replace

import numpy as np
import pandas as pd
from test_kpis import doc, pub

from finstock import validate
from finstock.companies.mcd import kpis
from finstock.models import RawFact
from finstock.parse import notes
from finstock.parse.normalize import is_total


def utf8(*parts: str) -> bytes:
    """A 10-K page as filed: UTF-8 declared (the en dashes and curly apostrophes matter)."""
    return doc('<meta charset="utf-8">', *parts)


def ten_k(year: int):
    return replace(pub(f"{year}-12-31"), kind="10-K", title="10-K", published=f"{year + 1}-02-24")


DEBT_2023 = (
    "<p>The Company has incurred debt obligations principally through public and private offerings. The principal "
    "maturities for 2023 debt balances, before fair value adjustments and deferred debt costs, are as follows "
    "(in millions): 2024–$2,192.4; 2025–$3,092.7; 2026–$2,436.3; 2027–$3,113.0; 2028–$4,293.4; "
    "Thereafter-$24,439.3. These amounts include a reclassification of short-term obligations totaling $1.1 billion "
    "to long-term obligations.</p>"
)


def test_debt_maturities_from_text():
    rows = kpis.debt_maturities(ten_k(2023), utf8(DEBT_2023))
    got = {r["kpi"]: r["value"] for r in rows}
    assert {r["end"] for r in rows} == {"2023-12-31"} and {r["fy"] for r in rows} == {2023}
    assert got["debt_due_y1"] == 2192.4e6 and got["debt_due_y5"] == 4293.4e6
    assert got["debt_due_after5"] == 24439.3e6
    assert all(r["months"] is None and r["source_table"] == "10-K text" for r in rows)


def test_debt_maturities_need_five_consecutive_years():
    broken = DEBT_2023.replace("2026–$2,436.3; ", "")
    assert kpis.debt_maturities(ten_k(2023), utf8(broken)) == []


def test_employees_year_end_and_average():
    recent = (
        "<p>People Company employees, which include those in the Company's corporate and other offices as well as "
        "in Company-owned and operated restaurants, totaled over 150,000 worldwide as of year-end 2025, of which "
        "approximately 70% were based outside of the U.S.</p>"
    )
    rows = kpis.employees(ten_k(2025), utf8(recent))
    assert [(r["kpi"], r["end"], r["value"]) for r in rows] == [("employees", "2025-12-31", 150000.0)]

    older = (
        "<p>Number of employees The Company's number of employees worldwide, including Company-operated restaurant "
        "employees, was approximately 465,000 as of year end. This includes employees at ...</p>"
    )
    assert kpis.employees(ten_k(2006), utf8(older))[0]["end"] == "2006-12-31"

    average = (
        "<p>Number of employees During 2004, the Company’s average number of employees worldwide, including "
        "Company-operated restaurant employees, was approximately 438,000.</p>"
    )
    (row,) = kpis.employees(ten_k(2004), utf8(average))
    assert row["value"] == 438000.0 and row["note"].startswith("average for the year")


def wide(rows: dict[str, list[float]], cols=("FY2022", "FY2023")) -> pd.DataFrame:
    return pd.DataFrame(rows, index=list(cols)).T


def test_schedules_total_and_text_override():
    tagged = wide(
        {
            "debt_due_y1": [0, np.nan],
            "debt_due_y2": [5473e6, 2192e6],
            "debt_due_after5": [22703e6, 4293e6],
            "lease_due_y1": [1162e6, 1126e6],
            "lease_due_total": [18237e6, 17398e6],
        }
    )
    text = wide({"debt_due_y1": [2192e6], "debt_due_y2": [3093e6], "debt_due_after5": [24439e6]}, ("FY2023",))
    s = notes.schedules(tagged, text)
    assert s.at[("debt", "total"), "FY2022"] == 5473e6 + 22703e6  # no filed total: the sum
    assert s.at[("debt", "year 1"), "FY2023"] == 2192e6  # the text replaces the whole year
    assert s.at[("debt", "after 5"), "FY2023"] == 24439e6
    assert s.at[("debt", "total"), "FY2023"] == 2192e6 + 3093e6 + 24439e6
    assert s.at[("lease", "total"), "FY2023"] == 17398e6  # the filed total


def test_lease_balances_start_with_asc_842():
    table = wide({"right_of_use_assets": [0, 13261e6], "sbc_expense": [125e6, 110e6]}, ("FY2018", "FY2019"))
    out = notes.clean_notes(table)
    assert np.isnan(out.at["right_of_use_assets", "FY2018"]) and out.at["right_of_use_assets", "FY2019"] == 13261e6
    assert out.at["sbc_expense", "FY2018"] == 125e6


def test_standard_domain_member_is_the_total():
    fact = RawFact("us-gaap:LessorOperatingLeasePaymentsToBeReceived", 1.0, "usd", None, "2021-12-31", "-5")
    axis = "us-gaap:MajorPropertyClassAxis"
    assert is_total(fact)
    assert is_total(replace(fact, dimensions=((axis, "us-gaap:PropertySubjectToOrAvailableForOperatingLeaseDomain"),)))
    assert not is_total(replace(fact, dimensions=((axis, "mcd:OwnedSitesMember"),)))
    assert not is_total(
        replace(fact, dimensions=(("us-gaap:BalanceSheetLocationAxis", "mcd:LongtermincometaxesDomain"),))
    )


def test_note_checks():
    annual = wide(
        {"income_tax": [1648e6, 2053e6], "pretax_income": [7826e6, 10522e6], "long_term_debt": [35904e6, 37153e6]}
    )
    table = wide(
        {
            "current_tax": [1994e6, 2740e6],
            "deferred_tax": [-346e6, -600e6],  # FY2023 does not add up (2,740 - 686 = 2,053)
            "pretax_income_us": [1846e6, 3665e6],
            "pretax_income_foreign": [5980e6, 6857e6],
        }
    )
    schedule = wide({"debt_due_y2": [5473e6, 2192e6]})
    text = wide(
        {
            "debt_due_y1": [0, 2192e6],
            "debt_due_y2": [5473e6, 3093e6],
            "debt_due_y3": [3061e6, 2436e6],
            "debt_due_y4": [2419e6, 3113e6],
            "debt_due_y5": [2487e6, 4293e6],
            "debt_due_after5": [22703e6, 24439e6],
        }
    )
    checks = {(c.name, c.period): c.status for c in validate.note_checks(annual, table, schedule, text)}
    assert checks[("current + deferred tax = income tax", "FY2022")] == "ok"
    assert checks[("current + deferred tax = income tax", "FY2023")] == "fail"
    assert checks[("pretax income: U.S. + foreign = total", "FY2023")] == "ok"
    assert checks[("debt maturities: XBRL = 10-K text", "FY2022")] == "ok"
    assert checks[("debt maturities: XBRL = 10-K text", "FY2023")] == "warn"
    assert checks[("debt maturities ~ balance sheet debt", "FY2022")] == "ok"


def test_note_metrics():
    fin = wide({"revenue": [23000e6], "pretax_income": [10000e6], "income_tax": [2000e6]}, ("FY2025",))
    table = wide({"lease_liabilities": [15000e6], "sbc_expense": [165e6], "taxes_paid": [2500e6]}, ("FY2025",))
    sched = pd.DataFrame(
        {"FY2025": [0.0, 3000e6, 40000e6]},
        index=pd.MultiIndex.from_tuples([("debt", "year 1"), ("debt", "year 2"), ("debt", "total")]),
    )
    metrics = wide({"free_cash_flow": [7000e6], "ebitda": [14000e6], "net_debt": [40000e6]}, ("FY2025",))
    m = notes.note_metrics(fin, table, sched, metrics)["FY2025"]
    assert m["lease_adjusted_net_debt"] == 55000e6
    assert round(m["lease_adjusted_leverage"], 4) == round(55000 / 14000, 4)
    assert m["debt_due_2y_pct"] == 3000 / 40000
    assert m["fcf_after_sbc"] == 7000e6 - 165e6
    assert m["cash_tax_rate"] == 0.25
