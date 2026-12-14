"""Valuation models: DCF arithmetic, the reverse DCF, the point-in-time bundle, the registry and the API."""

import math

import numpy as np
import pandas as pd
import pytest
from test_behaviour import market

from finstock import api, cli, pipeline, store, valuation
from finstock.analysis import leases
from finstock.valuation import dcf
from finstock.valuation.inputs import Inputs, bundle
from finstock.valuation.reverse_dcf import ReverseDCF


def test_growth_path_and_present_value():
    path = dcf.growth_path(0.10, 0.02)
    assert path[:5] == [0.10] * 5 and path[-1] == pytest.approx(0.02) and path[5] == pytest.approx(0.084)
    # Constant growth at the terminal rate, flows at the end of years 1..10: a growing perpetuity.
    explicit, tail = dcf.present_value(100.0, 0.03, 0.08, 0.03, [float(i) for i in range(1, 11)])
    assert explicit + tail == pytest.approx(100 * 1.03 / (0.08 - 0.03))
    assert dcf.cash_flows(100.0, [0.1, 0.1]) == pytest.approx([110.0, 121.0])


def test_bisect_and_wacc():
    assert dcf.bisect(lambda x: x - 0.3, -1, 1) == pytest.approx(0.3)
    assert math.isnan(dcf.bisect(lambda x: x + 5, -1, 1))  # no root in the range
    assert dcf.wacc(80.0, 20.0, 0.10, 0.05, 0.25) == pytest.approx(0.8 * 0.10 + 0.2 * 0.05 * 0.75)
    assert dcf.wacc(80.0, -5.0, 0.10, 0.05, 0.25) == 0.10 and dcf.wacc(80.0, math.nan, 0.09, 0.05, 0.2) == 0.09


def inputs(**changes) -> Inputs:
    years = ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025"]
    base = dict(
        ticker="MCD",
        date="2026-03-02",
        fy="FY2025",
        fy_end="2025-12-31",
        anchor="2025-12-31",
        anchor_period="FY2025",
        revenue_ttm=24e9,
        fcf_ttm=4.8e9,
        price=100.0,
        shares=1e9,
        market_cap=100e9,
        debt=20e9,
        cash=2e9,
        net_debt=18e9,
        lease_debt=10e9,
        lease_debt_estimated=False,
        lease_rate=0.04,
        cost_of_debt=0.05,
        tax_rate=0.2,
        risk_free=0.04,
        beta=0.8,
        beta_measured=0.7,
        units=40000.0,
        revenue=dict(zip(years, [20e9, 21e9, 22e9, 23e9, 24e9], strict=True)),
        fcf=dict(zip(years, [4e9, 4.2e9, 4.4e9, 4.6e9, 4.8e9], strict=True)),
        lease_interest=dict.fromkeys(years, 0.4e9),
        unit_sales=dict(zip(years, [100e9, 105e9, 110e9, 115e9, 120e9], strict=True)),
    )
    return Inputs(**(base | changes))


def test_reverse_dcf_reproduces_the_market():
    model = ReverseDCF()
    rent = model.run(inputs())
    growth = rent.implied["implied_growth"]
    assert -0.5 < growth < 1.0
    assert {name: status for name, status, _ in rent.checks} == {
        "discount rate above terminal growth": "ok",
        "base cash flow positive": "ok",
        "model reproduces the market value": "ok",
        "solution unique (value rises with growth)": "ok",
        "terminal value under 85% of the total": "ok",
    }
    a = rent.assumptions
    assert a["enterprise_value"] == 118e9 and a["base_fcf"] == pytest.approx(0.2 * 24e9)  # 3-year margin 20%
    assert a["cost_of_equity"] == pytest.approx(0.04 + 0.8 * 0.05)
    assert a["terminal_growth"] == 0.025  # below the 10-year yield
    # The same model valued by hand at the solved growth gives the enterprise value.
    start = (pd.Timestamp("2025-12-31") - pd.Timestamp("2026-03-02")).days / 365.25
    times = [start + i for i in range(1, 11)]
    assert sum(dcf.present_value(a["base_fcf"], growth, a["wacc"], 0.025, times)) == pytest.approx(118e9)

    lease = model.run(inputs(), "lease")
    assert lease.assumptions["enterprise_value"] == 128e9
    margin = np.mean([(f + 0.4e9 * 0.8) / r for f, r in [(4.4e9, 22e9), (4.6e9, 23e9), (4.8e9, 24e9)]])
    assert lease.assumptions["base_fcf"] == pytest.approx(margin * 24e9)
    assert lease.assumptions["cost_of_debt"] == pytest.approx((20 * 0.05 + 10 * 0.04) / 30)
    higher = model.run(inputs(), erp=0.06).implied["implied_growth"]
    assert higher > growth  # a higher discount rate needs more growth for the same price
    assert model.run(inputs(), base="last").assumptions["base_fcf"] == 4.8e9
    assert model.run(inputs(), "lease", base="last").assumptions["base_fcf"] == pytest.approx(4.8e9 + 0.32e9)
    row = rent.row()
    assert row["model"] == "reverse_dcf" and row["view"] == "rent" and row["flags"] == ""
    # Units scale with systemwide sales: FCF is 4% of them throughout, as revenue is 20%: the same ratio here.
    assert rent.implied["implied_units_10y"] == pytest.approx(
        40000 * rent.implied["implied_fcf_10y"] / 0.04 / 120e9 / 1.025**10
    )
    # A later anchor (cash flow to the third quarter): the forecast starts there, with that year's revenue.
    later = model.run(inputs(anchor="2026-09-30", anchor_period="2026Q3", revenue_ttm=26e9, fcf_ttm=5.3e9))
    assert later.assumptions["anchor"] == "2026Q3" and later.assumptions["base_fcf"] == pytest.approx(0.2 * 26e9)
    assert later.implied["implied_growth"] < growth  # a larger base for the same price
    assert model.run(inputs(fcf_ttm=5.3e9), base="last").assumptions["base_fcf"] == 5.3e9


def test_reverse_dcf_flags():
    model = ReverseDCF()
    low_rates = model.run(inputs(risk_free=0.015))
    assert low_rates.assumptions["terminal_growth"] == 0.015  # capped at the 10-year yield
    negative = model.run(inputs(fcf=dict.fromkeys(inputs().fcf, -1e9)))
    assert math.isnan(negative.implied["implied_growth"]) and "base cash flow positive" in negative.row()["flags"]
    assert "no negative cash flow years" in negative.row()["flags"]
    no_lease = model.run(inputs(lease_debt=math.nan), "lease")
    assert math.isnan(no_lease.implied["implied_growth"]) and "lease debt known" in no_lease.row()["flags"]
    estimated = model.run(inputs(lease_debt_estimated=True, notes=["lease debt from FY2024"]), "lease")
    assert "estimated from the payment schedule" in estimated.row()["flags"] and "FY2024" in estimated.row()["flags"]
    cheap = model.run(
        inputs(price=1.0, market_cap=1e9, net_debt=-0.5e9)
    )  # worth far more than the price even shrinking 50% a year
    assert "solution in range" in cheap.row()["flags"]
    tail = model.run(inputs(risk_free=0.03, beta=0.1, market_cap=400e9))  # discount rate near terminal growth
    assert "terminal value under 85%" in tail.row()["flags"]


def test_registry():
    assert {"name": "reverse_dcf", "label": "Reverse DCF (implied growth)"} in valuation.list_models()
    assert isinstance(valuation.get_model("reverse_dcf"), ReverseDCF)
    with pytest.raises(KeyError, match="no valuation model"):
        valuation.get_model("nope")
    with pytest.raises(ValueError, match="no name"):
        valuation.register_model(type("Nameless", (), {}))


def test_lease_fallback_rate():
    schedules = pd.DataFrame(
        {"FY2017": [100.0, 100, 100, 100, 100, 200]},
        index=pd.MultiIndex.from_product([["lease"], ["year 1", "year 2", "year 3", "year 4", "year 5", "after 5"]]),
    )
    notes = pd.DataFrame(columns=["FY2017"])
    assert leases.lease_debt(notes, schedules).loc["lease_debt"].isna().all()  # no rate reported yet
    estimated = leases.lease_debt(notes, schedules, fallback_rate=0.05)
    expected = leases.present_value(schedules.loc["lease", "FY2017"], 0.05)
    assert estimated.loc["lease_debt", "FY2017"] == pytest.approx(expected) and expected > 500


def test_bundle():
    annual = pd.DataFrame(
        {
            "FY2024": [20e9, 5e9, 1.5e9, 1e9, 4e9, 1e9, 30e9, 0.0, 0.6e9, 1e9],
            "FY2025": [22e9, 6e9, 1.8e9, 1.2e9, 5e9, 2e9, 32e9, 0.0, 0.66e9, 1.5e9],
        },
        index=[
            "revenue",
            "pretax_income",
            "income_tax",
            "capex",
            "operating_cash_flow",
            "cash",
            "long_term_debt",
            "short_term_debt",
            "interest_expense",
            "short_term_investments",
        ],
    )
    quarterly = pd.DataFrame({"2025Q4": [2e9, 32e9], "2026Q1": [3e9, 33e9]}, index=["cash", "long_term_debt"])
    notes = pd.DataFrame({"FY2025": [0.1e9]}, index=["sbc_expense"])
    kpis = pd.DataFrame({"FY2025": [41000.0]}, index=pd.MultiIndex.from_tuples([("units", "total")]))
    shares = pd.DataFrame({"end": ["2025-01-31", "2026-01-31", "2026-04-30"], "value": [720e6, 714e6, 700e6]})
    days = pd.bdate_range("2021-01-01", "2026-03-31").strftime("%Y-%m-%d")
    stock, spy = market(len(days))
    stock.index = spy.index = days
    prices = stock.assign(split=1.0)
    prices.loc[days[-1], "split"] = 2.0  # a 2-for-1 split after the valuation day
    rates = pd.DataFrame({"treasury_10y": [0.045, 0.046]}, index=["2026-02-27", "2026-04-01"])
    got = bundle("MCD", "2026-03-02", annual, quarterly, notes, pd.DataFrame(), kpis, shares, prices, spy, rates)
    assert got.fy == "FY2025" and got.fy_end == "2025-12-31"
    assert got.price == pytest.approx(prices.loc["2026-03-02", "close"] / 2)  # on today's share basis
    assert got.shares == 714e6 and got.market_cap == pytest.approx(got.price * 714e6)
    assert (got.debt, got.cash) == (33e9, 3e9)  # the latest quarter (no investments reported there)
    assert got.risk_free == 0.045
    assert got.cost_of_debt == 0.045  # interest over average debt (2.1%), raised to the 10-year yield
    assert got.tax_rate == pytest.approx(np.median([0.3, 0.3]))
    assert got.fcf == {"FY2024": 3e9, "FY2025": pytest.approx(3.7e9)}
    assert "no share-based pay for FY2024" in got.notes[0]
    assert math.isnan(got.lease_debt) and got.units == 41000.0
    assert 0.7 < got.beta_measured < 2.5 and got.beta == pytest.approx(0.67 * got.beta_measured + 0.33)
    rest = (quarterly, notes, pd.DataFrame(), kpis, shares, prices, spy, rates)
    assert bundle("MCD", "2019-01-02", annual, *rest) is None  # no price that day
    assert bundle("MCD", "2026-03-02", annual.drop(columns=annual.columns), *rest) is None


def test_bundle_trailing_quarters():
    years = ["FY2024", "FY2025"]
    annual = pd.DataFrame(
        {"FY2024": [20e9, 5e9, 1.5e9, 4e9, 1e9, 1e9, 30e9], "FY2025": [22e9, 6e9, 1.8e9, 5e9, 1.2e9, 2e9, 32e9]},
        index=["revenue", "pretax_income", "income_tax", "operating_cash_flow", "capex", "cash", "long_term_debt"],
    )
    quarters = ["2025Q4", "2026Q1", "2026Q2", "2026Q3"]
    quarterly = pd.DataFrame(
        {q: [6e9, 1.4e9, 0.3e9, 2e9, 31e9] for q in quarters},
        index=["revenue", "operating_cash_flow", "capex", "cash", "long_term_debt"],
    )
    notes_q = pd.DataFrame(
        {q: [25e6, 9e9 if q == "2026Q3" else np.nan] for q in quarters}, index=["sbc_expense", "lease_liabilities"]
    )
    notes = pd.DataFrame(
        {y: [0.1e9, 8e9, 0.04] for y in years}, index=["sbc_expense", "lease_liabilities", "lease_discount_rate"]
    )
    days = pd.bdate_range("2021-01-01", "2026-12-31").strftime("%Y-%m-%d")
    stock, spy = market(len(days))
    stock.index = spy.index = days
    shares = pd.DataFrame({"end": ["2026-10-31"], "value": [700e6]})
    system = pd.Series({"FY2024": 90e9, "FY2025": 100e9})
    got = bundle(
        "MCD", "2026-12-01", annual, quarterly, notes, pd.DataFrame(), pd.DataFrame(), shares,
        stock.assign(split=1.0), spy, pd.DataFrame(), 12, notes_q, system,
    )  # fmt: skip
    assert (got.anchor_period, got.anchor) == ("2026Q3", "2026-09-30")
    assert got.revenue_ttm == 24e9 and got.fcf_ttm == pytest.approx(4 * (1.4e9 - 0.3e9 - 25e6))
    assert got.lease_debt == 9e9 and not got.lease_debt_estimated  # the quarter's liability
    assert got.unit_sales == {"FY2024": 90e9, "FY2025": 100e9}
    assert math.isnan(got.risk_free)
    # A quarter missing: the fiscal year instead.
    gap = bundle(
        "MCD", "2026-12-01", annual, quarterly.drop(columns="2026Q1"), notes, pd.DataFrame(), pd.DataFrame(), shares,
        stock.assign(split=1.0), spy, pd.DataFrame(), 12, notes_q,
    )  # fmt: skip
    assert gap.anchor_period == "FY2025" and gap.fcf_ttm == 5e9 - 1.2e9 - 0.1e9 and gap.unit_sales["FY2025"] == 22e9
    # No pretax income tagged: net income + tax; none at all: 25%.
    early = annual.drop(index="pretax_income")
    early.loc["net_income"] = [3.5e9, 4.2e9]
    rest = (quarterly, notes, pd.DataFrame(), pd.DataFrame(), shares, stock.assign(split=1.0), spy, pd.DataFrame())
    assert bundle("MCD", "2026-12-01", early, *rest).tax_rate == pytest.approx(np.median([1.5 / 5, 1.8 / 6]))
    none = bundle("MCD", "2026-12-01", early.drop(index=["income_tax", "net_income"]), *rest)
    assert none.tax_rate == 0.25 and "no tax rate reported (assumed 25%)" in none.notes


def test_realized_growth():
    annual = pd.DataFrame(
        {
            f"FY{y}": [100.0 * 1.1 ** (y - 2015), 20.0 * 1.1 ** (y - 2015), 5.0 * 1.1 ** (y - 2015)]
            for y in range(2015, 2022)
        },
        index=["revenue", "operating_cash_flow", "capex"],
    )
    notes = pd.DataFrame(index=["sbc_expense"], columns=annual.columns, dtype=float)
    from finstock.valuation import reverse_dcf

    series = reverse_dcf.base_series(annual, notes, pd.DataFrame(), "rent")
    assert series["FY2016"] == pytest.approx(15 * 1.1)  # margin 15% every year
    assert reverse_dcf.realized(series, "FY2015") == (pytest.approx(0.1), 5)
    assert reverse_dcf.realized(series, "FY2017") == (pytest.approx(0.1), 4)  # FY2021 is the last year reported
    assert math.isnan(reverse_dcf.realized(series, "FY2019")[0])  # 2 years: too few
    assert math.isnan(reverse_dcf.realized(-series, "FY2015")[0])
    leases = pd.DataFrame({"FY2018": [10.0]}, index=["lease_interest"])
    annual.loc["income_tax"], annual.loc["pretax_income"] = 2.0, 10.0
    lease = reverse_dcf.base_series(annual, notes, leases, "lease")
    assert lease["FY2015"] == pytest.approx(15 + 10 * 0.8)  # the nearest year's lease interest


def test_api_and_cli(mcd_archive, capsys):
    pipeline.extract("MCD", mcd_archive)
    days = pd.bdate_range("2020-06-01", "2025-06-30").strftime("%Y-%m-%d")
    stock, spy = market(len(days))
    stock.index = spy.index = days
    rows = lambda df: df.rename_axis("date").reset_index().assign(source="tiingo", dividend=0.0, split=1.0, volume=1)  # noqa: E731
    store.save_prices("MCD", rows(stock * 2), mcd_archive)
    store.save_benchmarks(rows(spy).assign(symbol="SPY"), mcd_archive)
    store.save_rates(
        pd.DataFrame({"date": days, "series": "treasury_10y", "value": 0.04, "source": "treasury"}), mcd_archive
    )

    now = api.get_implied("MCD", root=mcd_archive)
    assert list(now["view"]) == ["rent", "lease"] and now["date"].iloc[0] == days[-1]
    assert now["fy"].iloc[0] == "FY2024"  # the FY2025 10-K is filed in 2026
    history = api.get_implied_history("MCD", root=mcd_archive)
    assert sorted(history["date"].unique()) == ["2024-02-20", "2025-02-20"]  # no price on the 2026 filing day
    assert {"realized_growth_5y", "realized_years"} <= set(history.columns)
    grid = api.get_implied_sensitivity("MCD", root=mcd_archive)
    assert grid.shape == (3, 3) and grid.index.name == "erp"
    assert api.get_implied("SBUX", root=mcd_archive).empty and api.get_valuation_inputs("SBUX", mcd_archive) is None
    assert api.get_implied_sensitivity("SBUX", root=mcd_archive).empty
    assert api.list_valuation_models()[0]["name"] == "reverse_dcf"
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", "--implied"]) in (0, 1)
    out = capsys.readouterr().out
    assert "What the price implies" in out and "Implied growth on each 10-K filing day" in out
