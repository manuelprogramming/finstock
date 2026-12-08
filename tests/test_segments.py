import pandas as pd
import pytest
from test_normalize import CONCEPTS, fact, pub

from finstock.companies.mcd.plugin import McDonalds
from finstock.parse.normalize import segment_facts_table, segment_wide
from finstock.validate import segment_checks

AXIS = "us-gaap:StatementBusinessSegmentsAxis"
KEYS = {"mcd:USMarketMember": "us", "mcd:EuropeMember": "europe", "mcd:InternationalLeadMarketsSegmentMember": "ilm"}


def seg(value: float, member: str, start="2013-01-01", end="2013-12-31"):
    return fact("us-gaap:Revenues", value, start, end, ((AXIS, member),))


@pytest.mark.parametrize(
    ("member", "key"),
    [
        ("mcd:USMarketMember", "us"),
        ("mcd:U.S.MarketMember", "us"),
        ("us-gaap:EuropeMember", "europe"),
        ("mcd:InternationalOperatedMarketsSegmentMember", "iom"),
        ("mcd:InternationalDevelopmentalLicensedMarketsandCorporateMember", "idl"),
        ("mcd:CorporateAndOtherMember", "occ"),
        ("mcd:McdonaldsJapanMember", None),
    ],
)
def test_mcd_segment_members(member, key):
    assert McDonalds().segment_key(member) == key


def test_segment_facts_keep_one_filing_per_period():
    # 2014 10-K: old segments for 2013. 2015 10-K: 2013 recast into new segments; the U.S. is in both.
    old = (pub("10-K", "2014-02-25"), [seg(8.9e9, "mcd:USMarketMember"), seg(11.3e9, "mcd:EuropeMember")])
    new = (
        pub("10-K", "2015-02-25"),
        [
            seg(8.9e9, "mcd:USMarketMember"),
            seg(8.5e9, "mcd:InternationalLeadMarketsSegmentMember"),
            seg(1.0e9, "mcd:JapanMember"),  # not a segment: left out
            fact("us-gaap:Revenues", 17.4e9, "2013-01-01", "2013-12-31"),  # company total: not a segment fact
            fact("us-gaap:Revenues", 1.0, "2013-01-01", "2013-12-31", ((AXIS, "mcd:USMarketMember"), ("x:A", "x:B"))),
        ],
    )
    table = segment_facts_table([old, new], CONCEPTS, KEYS.get)
    assert sorted(table["segment"]) == ["ilm", "us"]
    assert set(table["filed"]) == {"2015-02-25"}
    wide = segment_wide(table, CONCEPTS)
    assert wide.loc[("revenue", "ilm"), "FY2013"] == 8.5e9


def test_segment_checks():
    table = segment_facts_table(
        [(pub("10-K", "2015-02-25"), [seg(8.9e9, "mcd:USMarketMember"), seg(8.5e9, "mcd:EuropeMember")])],
        CONCEPTS,
        KEYS.get,
    )
    totals = table.iloc[:1].assign(value=17.4e9 + 0.5e6)
    assert [c.status for c in segment_checks(table, totals)] == ["ok"]
    assert [c.status for c in segment_checks(table, totals.assign(value=18e9))] == ["fail"]
    assert segment_checks(table.iloc[:0], totals) == []
    assert segment_checks(table, totals.iloc[:0]) == []
    assert isinstance(segment_checks(pd.DataFrame(columns=table.columns), totals), list)
