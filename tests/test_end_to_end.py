"""Archive -> extract -> API / CLI on synthetic MCD filings (no network)."""

import pytest

from finstock import api, cli, pipeline
from finstock.companies.mcd import McDonalds
from finstock.registry import get_plugin


def test_registry():
    assert isinstance(get_plugin("mcd"), McDonalds)
    assert {c["ticker"] for c in api.list_companies()} == {"CMG", "MCD", "SBUX"}
    with pytest.raises(KeyError, match="no crawler"):
        get_plugin("XXXX")


def test_mcd_mapping_has_no_duplicate_tags():
    tags = [t for c in McDonalds().concepts().values() for t in c.tags]
    assert len(tags) == len(set(tags))


def test_extract_and_api(mcd_archive):
    table, report = pipeline.extract("MCD", mcd_archive)
    assert report.documents == 3 and not report.skipped
    assert (table["note"].str.startswith("scaled")).sum() == 3

    fin = api.get_financials("MCD", root=mcd_archive)
    assert list(fin.columns) == ["FY2023", "FY2024", "FY2025"]
    assert fin.loc["revenue", "FY2025"] == 27_000e6
    assert fin.loc["shares_diluted", "FY2025"] == pytest.approx(700e6)

    m = api.get_metrics("MCD", root=mcd_archive)
    assert m.loc["revenue_growth", "FY2025"] == pytest.approx(27 / 26 - 1)
    assert m.loc["free_cash_flow", "FY2025"] == pytest.approx(8600e6 * 1.2 - 2700e6)
    assert m.loc["net_debt", "FY2025"] == pytest.approx(29_000e6)

    facts = api.get_facts("MCD", root=mcd_archive)
    assert facts["url"].str.startswith("https://www.sec.gov/").all()


def test_cli(mcd_archive, capsys):
    assert cli.main(["--data", str(mcd_archive), "extract", "MCD"]) == 0
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", "--metrics"]) == 0
    out = capsys.readouterr().out
    assert "Total revenues" in out and "27,000" in out and "Free cash flow" in out
    assert cli.main(["--data", str(mcd_archive), "validate", "MCD", "--no-edgar"]) == 0
    assert "0 failed" in capsys.readouterr().out


def test_cli_without_data(tmp_path, capsys):
    assert cli.main(["--data", str(tmp_path), "show", "MCD"]) == 2
    assert "run `finstock extract`" in capsys.readouterr().err


def test_mcd_extra_metrics():
    import pandas as pd

    wide = pd.DataFrame(
        {"FY2025": [26885e6, 9690e6, 8268e6, 16548e6, 2618e6]},
        index=[
            "revenue",
            "company_operated_sales",
            "company_operated_expenses",
            "franchised_revenues",
            "franchised_occupancy",
        ],
    )
    extra = McDonalds().extra_metrics(wide)
    assert extra.loc["franchised_margin", "FY2025"] == pytest.approx(13930e6)
    assert extra.loc["company_operated_margin_pct", "FY2025"] == pytest.approx(1422 / 9690)


@pytest.mark.parametrize(
    "flags",
    [
        ["--quarterly"],
        ["--kpis"],
        ["--quarterly", "--kpis", "--countries"],
        ["--segments"],
        ["--results"],
        ["--guidance"],
        ["--notes"],
        ["--valuation"],
        ["--last", "0"],
    ],
)
def test_cli_show_views(mcd_archive, capsys, flags):
    """Every view of `show` runs on a data folder that has statements but no releases, prices or notes."""
    assert cli.main(["--data", str(mcd_archive), "extract", "MCD"]) == 0
    capsys.readouterr()
    assert cli.main(["--data", str(mcd_archive), "show", "MCD", *flags]) == 0
    assert "McDonald's Corporation (MCD)" in capsys.readouterr().out


def test_cli_search_list_and_changes(mcd_archive, capsys):
    data = ["--data", str(mcd_archive)]
    assert cli.main([*data, "extract", "MCD"]) == 0
    assert cli.main([*data, "extract", "MCD", "--changes"]) == 0
    assert "no changes since the last extract" in capsys.readouterr().out
    assert cli.main([*data, "search", "MCD", "revenue", "--limit", "1"]) == 0
    assert cli.main([*data, "list"]) == 0
    out = capsys.readouterr().out
    assert "MCD" in out and "SBUX" in out
