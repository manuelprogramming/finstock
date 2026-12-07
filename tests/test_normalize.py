import pandas as pd
import pytest

from finstock.models import Publication, RawFact
from finstock.parse.normalize import annual, facts_table, fiscal_period, quarterly
from finstock.plugin import Concept

CONCEPTS = {
    "revenue": Concept("revenue", "Revenue", "income", ("us-gaap:Revenues", "us-gaap:SalesRevenueNet")),
    "sga": Concept(
        "sga",
        "SG&A",
        "income",
        ("us-gaap:SellingGeneralAndAdministrativeExpense",),
        components=(
            "us-gaap:OtherSellingGeneralAndAdministrativeExpense",
            "us-gaap:DepreciationDepletionAndAmortization",
        ),
    ),
    "eps_diluted": Concept("eps_diluted", "EPS", "per_share", ("us-gaap:EarningsPerShareDiluted",), additive=False),
    "shares_diluted": Concept(
        "shares_diluted",
        "Shares",
        "per_share",
        ("us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",),
        additive=False,
    ),
    "total_assets": Concept("total_assets", "Assets", "balance", ("us-gaap:Assets",)),
}


def pub(kind: str, filed: str) -> Publication:
    return Publication(f"https://x/{kind}-{filed}.htm", kind, "edgar", None, filed, "", "sha", "raw/x.htm")


def fact(name: str, value: float, start: str | None, end: str, dims=()) -> RawFact:
    return RawFact(name, value, "usd", start, end, "-6", dims)


@pytest.mark.parametrize(
    ("end", "fye", "expected"),
    [
        ("2025-12-31", 12, (2025, 4)),
        ("2025-03-31", 12, (2025, 1)),
        ("2026-01-02", 12, (2025, 4)),  # 53-week year ending a few days late
        ("2025-06-30", 6, (2025, 4)),
        ("2025-09-30", 6, (2026, 1)),
    ],
)
def test_fiscal_period(end, fye, expected):
    assert fiscal_period(end, fye) == expected


def test_latest_filing_and_preferred_tag_win():
    docs = [
        (pub("10-K", "2024-02-20"), [fact("us-gaap:Revenues", 100.0, "2023-01-01", "2023-12-31")]),
        (
            pub("10-K", "2025-02-20"),
            [
                fact("us-gaap:Revenues", 110.0, "2023-01-01", "2023-12-31"),  # restated
                fact("us-gaap:SalesRevenueNet", 999.0, "2023-01-01", "2023-12-31"),  # less preferred tag
                fact("us-gaap:Revenues", 5.0, "2023-01-01", "2023-12-31", dims=(("axis", "member"),)),
            ],
        ),
    ]
    table = facts_table(docs, CONCEPTS)
    row = table[table["concept"] == "revenue"].iloc[0]
    assert len(table[table["concept"] == "revenue"]) == 1
    assert (row["value"], row["filed"], row["fy"], row["months"]) == (110.0, "2025-02-20", 2023, 12)


def test_unscaled_share_counts_are_repaired():
    docs = [
        (
            pub("10-K", "2026-02-24"),
            [
                RawFact(
                    "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
                    716.4,
                    "shares",
                    "2025-01-01",
                    "2025-12-31",
                    "1",
                ),
            ],
        )
    ]
    row = facts_table(docs, CONCEPTS).iloc[0]
    assert row["value"] == pytest.approx(716.4e6)
    assert row["note"].startswith("scaled")


def test_components_fill_missing_concept_only():
    docs = [
        (
            pub("10-K", "2024-02-20"),
            [
                fact("us-gaap:OtherSellingGeneralAndAdministrativeExpense", 2400.0, "2023-01-01", "2023-12-31"),
                fact("us-gaap:DepreciationDepletionAndAmortization", 417.0, "2023-01-01", "2023-12-31"),
                fact("us-gaap:OtherSellingGeneralAndAdministrativeExpense", 2500.0, "2024-01-01", "2024-12-31"),
                fact("us-gaap:DepreciationDepletionAndAmortization", 450.0, "2024-01-01", "2024-12-31"),
                fact("us-gaap:SellingGeneralAndAdministrativeExpense", 2999.0, "2024-01-01", "2024-12-31"),
            ],
        )
    ]
    sga = facts_table(docs, CONCEPTS).set_index("fy").query("concept == 'sga'")
    assert sga.loc[2023, "value"] == 2817.0
    assert sga.loc[2023, "note"] == "sum of components"
    assert sga.loc[2024, "value"] == 2999.0  # the reported total wins over the sum


def _year(filed_q: list[str], filed_k: str, q4_direct: tuple[float, str] | None = None):
    """Revenue for 2019: Q1..Q3 YTD chain from 10-Qs, the FY from a 10-K, optionally a direct Q4 value."""
    docs = [
        (pub("10-Q", filed_q[0]), [fact("us-gaap:Revenues", 10.0, "2019-01-01", "2019-03-31")]),
        (
            pub("10-Q", filed_q[1]),
            [
                fact("us-gaap:Revenues", 12.0, "2019-04-01", "2019-06-30"),
                fact("us-gaap:Revenues", 22.0, "2019-01-01", "2019-06-30"),
            ],
        ),
        (pub("10-Q", filed_q[2]), [fact("us-gaap:Revenues", 33.0, "2019-01-01", "2019-09-30")]),
        (
            pub("10-K", filed_k),
            [
                fact("us-gaap:Revenues", 50.0, "2019-01-01", "2019-12-31"),
                fact("us-gaap:Assets", 500.0, None, "2019-12-31"),
            ],
        ),
    ]
    if q4_direct:
        docs.append((pub("10-K", q4_direct[1]), [fact("us-gaap:Revenues", q4_direct[0], "2019-10-01", "2019-12-31")]))
    return facts_table(docs, CONCEPTS)


def test_quarterly_derives_missing_quarters_from_ytd():
    wide, derived = quarterly(_year(["2019-05-01", "2019-08-01", "2019-11-01"], "2020-02-20"), CONCEPTS)
    assert list(wide.loc["revenue"]) == [10.0, 12.0, 11.0, 17.0]
    assert list(derived.loc["revenue"]) == [False, False, True, True]
    assert wide.at["total_assets", "2019Q4"] == 500.0


def test_quarterly_prefers_newer_vintage_over_stale_direct_q4():
    # The direct Q4 comes from the original 10-K; the full year was restated in a later 10-K.
    facts = _year(["2020-05-01", "2020-08-01", "2020-11-01"], "2022-02-20", q4_direct=(15.0, "2020-02-20"))
    wide, derived = quarterly(facts, CONCEPTS)
    assert wide.at["revenue", "2019Q4"] == 17.0
    assert derived.at["revenue", "2019Q4"]


def test_quarterly_keeps_direct_value_from_same_or_newer_filing():
    facts = _year(["2019-05-01", "2019-08-01", "2019-11-01"], "2020-02-20", q4_direct=(17.5, "2020-02-20"))
    wide, derived = quarterly(facts, CONCEPTS)
    assert wide.at["revenue", "2019Q4"] == 17.5
    assert not derived.at["revenue", "2019Q4"]


def test_non_additive_concepts_are_not_derived():
    docs = [
        (
            pub("10-K", "2020-02-20"),
            [
                RawFact("us-gaap:EarningsPerShareDiluted", 2.0, "usd/shares", "2019-01-01", "2019-09-30", "2"),
                RawFact("us-gaap:EarningsPerShareDiluted", 3.0, "usd/shares", "2019-01-01", "2019-12-31", "2"),
            ],
        )
    ]
    wide, _ = quarterly(facts_table(docs, CONCEPTS), CONCEPTS)
    assert wide.empty or "eps_diluted" not in wide.index


def test_annual_table():
    wide = annual(_year(["2019-05-01", "2019-08-01", "2019-11-01"], "2020-02-20"), CONCEPTS)
    assert list(wide.columns) == ["FY2019"]
    assert wide.loc["revenue", "FY2019"] == 50.0
    assert wide.loc["total_assets", "FY2019"] == 500.0
    assert isinstance(wide, pd.DataFrame)
