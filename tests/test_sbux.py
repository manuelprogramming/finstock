"""Starbucks: fiscal years ending in September, the 2015 stock split, and readers for its earnings releases and
10-K text (synthetic documents modelled on Starbucks' layouts)."""

import pandas as pd
import pytest

from finstock import validate
from finstock.companies.sbux import guidance, kpis
from finstock.crawl.http import Fetcher, Response
from finstock.crawl.irsite import IrSite, fiscal_quarter_end, period_end, sitemap_pages
from finstock.models import Publication
from finstock.parse import market, notes, tables
from finstock.parse.normalize import split_factor
from finstock.plugin import Concept
from finstock.registry import get_plugin


def table(*rows: list[str]) -> str:
    return "<table>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


def doc(*parts: str) -> bytes:
    return ("<html><body>" + "".join(parts) + "</body></html>").encode()


def pub(period_end: str, kind: str = "earnings_release", published: str = "2025-10-29") -> Publication:
    return Publication(
        url=f"https://www.sec.gov/x/{kind}-{period_end}.htm",
        kind=kind,
        source="edgar-8k",
        period_end=period_end,
        published=published,
        title="8-K (items 2.02, 9.01): EX-99.1",
        sha256="0",
        path="raw/x.htm",
    )


# --- fiscal calendar, IR site names, crawl delay ---------------------------------------------------------------------


def test_fiscal_quarter_end_and_document_names():
    assert fiscal_quarter_end(2025, 4, 9) == "2025-09-30"
    assert fiscal_quarter_end(2026, 1, 9) == "2025-12-31"
    assert fiscal_quarter_end(2025, 4, 12) == "2025-12-31"
    site = IrSite(start_urls=(), follow_prefixes=(), rules=(), fiscal_year_end_month=9)
    assert period_end(site, "SBUX-Q4-2025-Earnings-Release.pdf") == "2025-09-30"
    assert period_end(site, "Q1-Fiscal-Year-2026-Earnings") == "2025-12-31"
    assert period_end(site, "Q2 FY21 Earnings Release") == "2021-03-31"
    assert period_end(site, "1Q23-Earnings-Release-Final-2-2.pdf") == "2022-12-31"
    assert period_end(site, "SBUXQ22023EarningsCall.pdf") == "2023-03-31"
    assert period_end(site, "https://s/files/doc_financials/2025/q4/x.pdf") == "2025-09-30"
    assert period_end(None, "Q4-2025-Earnings") == "2025-12-31"  # calendar year (McDonald's)


def test_sitemap_pages():
    site = IrSite(
        start_urls=(), follow_prefixes=("https://ir.example.com/",), rules=(), sitemap_pattern=r"/event-details/"
    )
    xml = (
        b'<?xml version="1.0"?><urlset><url><loc>https://ir.example.com/news/x</loc></url>'
        b"<url><loc>https://ir.example.com/events/event-details/2025/q4</loc></url></urlset>"
    )
    assert sitemap_pages(site, xml) == ["https://ir.example.com/events/event-details/2025/q4"]


def test_crawl_delay_from_robots_txt(monkeypatch):
    fetcher = Fetcher(min_interval=0.0)
    robots = b"User-agent: *\nAllow: /\nCrawl-delay: 10\n"
    monkeypatch.setattr(fetcher, "_raw", lambda url, headers=None: Response(url, 200, robots, "text/plain"))
    assert fetcher._allowed("https://investor.example.com/page")
    assert fetcher._delay["investor.example.com"] == 10.0


# --- stock split, known differences, ASC 842 ------------------------------------------------------------------------


def test_split_factor():
    splits = (("2015-04-09", 2.0),)
    shares = Concept("shares_diluted", "Diluted shares", "per_share", ())
    eps = Concept("eps_diluted", "Diluted EPS", "per_share", ())
    revenue = Concept("revenue", "Revenue", "income", ())
    assert split_factor(shares, "2014-11-14", splits) == 2.0
    assert split_factor(eps, "2014-11-14", splits) == 0.5
    assert split_factor(eps, "2015-11-13", splits) == 1.0
    assert split_factor(revenue, "2014-11-14", splits) == 1.0


def test_apply_known_differences():
    checks = [
        validate.Check("revenue - costs = operating income", "FY2023", "fail", "1 vs 2"),
        validate.Check("revenue - costs = operating income", "FY2024", "fail", "1 vs 2"),
    ]
    out = validate.apply_known(checks, {("revenue - costs = operating income", "FY2023"): "divestiture gain"})
    assert [c.status for c in out] == ["warn", "fail"]
    assert "known: divestiture gain" in out[0].detail


def test_first_asc_842_year():
    assert notes.first_asc_842_year(12) == 2019
    assert notes.first_asc_842_year(9) == 2020  # fiscal years starting after 2018-12-15


def test_hyphen_minus_is_a_sign():
    assert tables.numbers("9 % -6 %") == [9.0, -6.0]
    assert tables.numbers("27-Jun-10") == [27.0, 10.0]
    assert tables.numbers("2010-2011") == [2010.0, 2011.0]


def test_split_adjusted_prices_in_valuation():
    prices = pd.DataFrame(
        {
            "date": ["2014-09-26", "2015-04-09", "2015-09-25"],
            "source": "tiingo",
            "close": [76.0, 52.0, 57.0],
            "adj_close": [36.0, 50.0, 56.0],
            "dividend": [0.32, 0.0, 0.16],
            "split": [1.0, 2.0, 1.0],
            "volume": 1.0,
        }
    )
    wide = pd.DataFrame({"FY2014": [1.33], "FY2015": [1.82]}, index=["eps_diluted"])
    metrics = pd.DataFrame({"FY2014": [0.0], "FY2015": [0.0]}, index=["net_debt"])
    shares = pd.DataFrame({"end": ["2014-09-28", "2015-09-27"], "value": [1.5e9, 1.48e9]})
    rates = pd.DataFrame({"date": ["2015-09-25"], "series": ["eur_usd"], "value": [1.12], "source": ["ecb"]})
    v = market.valuation(wide, metrics, prices, rates, shares, "annual", 9)
    assert v.loc["price", "FY2014"] == pytest.approx(38.0)  # 76 before the 2-for-1 split, on today's basis
    assert v.loc["market_cap", "FY2014"] == pytest.approx(38.0 * 1.5e9)
    assert v.loc["price", "FY2015"] == pytest.approx(57.0)


# --- 10-K and earnings release readers -------------------------------------------------------------------------------


def test_employees():
    content = doc(
        "<p>As of September 28, 2025, Starbucks employed approximately 381,000 people worldwide. In the U.S., "
        "Starbucks employed approximately 223,000 people, with approximately 214,000 in company-operated stores. "
        "Approximately 158,000 employees were employed outside of the U.S., with approximately 153,000 in "
        "company-operated stores.</p>"
    )
    rows = kpis.employees(pub("2025-09-30", "10-K"), content)
    assert {(r["segment"], r["value"]) for r in rows} == {("total", 381000), ("us", 223000), ("outside_us", 158000)}
    assert rows[0]["end"] == "2025-09-28" and rows[0]["fy"] == 2025
    old = doc("<p>EMPLOYEES As of October 1, 2006, the Company employed approximately 145,800 people worldwide.</p>")
    assert kpis.employees(pub("2006-09-30", "10-K"), old)[0]["value"] == 145800


def test_release_segment_comps_and_store_data():
    content = doc(
        "<p>Q4 North America Segment Results</p>",
        table(
            ["", "Quarter Ended", "", "Change (%)"],
            ["($ in millions)", "Sep 28, 2025", "Sep 29, 2024", ""],
            ["Change in Comparable Store Sales (1)", "0%", "(6)%", ""],
            ["Change in Transactions", "(1)%", "(10)%", ""],
            ["Change in Ticket", "1%", "4%", ""],
        ),
        "<p>Store Data</p>",
        table(
            ["Net stores opened/(closed) and transferred during the period"],
            ["", "Quarter Ended", "Year Ended", "Stores open as of"],
            ["", "Sep 28,2025", "Sep 29,2024", "Sep 28,2025", "Sep 29,2024", "Sep 28,2025", "Sep 29,2024"],
            ["North America:"],
            ["Company-operated stores", "(435)", "221", "(143)", "533", "11,018", "11,161"],
            ["Licensed stores", "12", "5", "30", "81", "7,293", "7,263"],
            ["Total North America", "(423)", "226", "(113)", "614", "18,311", "18,424"],
            ["Total Company", "(423)", "226", "(113)", "614", "18,311", "18,424"],
        ),
    )
    rows, _ = kpis.release(pub("2025-09-30"), content)
    got = {(r["kpi"], r["segment"], r["months"]): r["value"] for r in rows}
    assert got[("comparable_sales", "north_america", 3)] == 0.0
    assert got[("comparable_transactions", "north_america", 3)] == -0.01
    assert got[("comparable_ticket", "north_america", 3)] == 0.01
    assert got[("units", "north_america", None)] == 18311
    assert got[("units_company_operated", "north_america", None)] == 11018
    assert got[("units_net_opened_company_operated", "north_america", 3)] == -435
    assert got[("units_net_opened", "total", 12)] == -113
    assert all(r["end"] == "2025-09-28" for r in rows)
    checks = validate.kpi_checks(pd.DataFrame(rows), get_plugin("SBUX").kpi_rules)
    assert {c.status for c in checks if "licensed" in c.name} == {"ok"}


def test_release_summary_table():
    content = doc(
        "<p>Fourth Quarter Fiscal 2014 Summary</p>",
        table(
            ["Quarter Ended Sep 28, 2014"],
            ["Comparable Store Sales(1)", "Sales Growth", "Change in Transactions", "Change in Ticket"],
            ["Consolidated", "5%", "1%", "4%"],
            ["CAP", "5%", "6%", "(1)%"],
        ),
    )
    rows, _ = kpis.release(pub("2014-09-30", published="2014-10-30"), content)
    got = {(r["kpi"], r["segment"]): r["value"] for r in rows}
    assert got[("comparable_sales", "total")] == 0.05
    assert got[("comparable_transactions", "cap")] == 0.06
    assert got[("comparable_ticket", "cap")] == -0.01


def test_prose_comparable_sales():
    content = doc(
        "<p>United States total net revenues increased 19 percent to $1.9 billion for the 13 weeks ended September "
        "30, 2007. United States company-operated retail revenues increased 19 percent, primarily due to the opening "
        "of 1,065 new stores and comparable store sales growth of four percent for the quarter. Comparable store "
        "sales growth was due to a five percent increase in the average value per transaction, partially offset by "
        "a one percent decrease in number of transactions.</p>",
        "<p>Consolidated net revenues were $2.6 billion for the first quarter, driven by a decline in consolidated "
        "comparable store sales of nine percent.</p>",
        "<p>Through the month of March, comparable store sales declined by 64%.</p>",
    )
    rows = kpis.prose_comparable(pub("2007-09-30", published="2007-11-15"), content)
    got = {(r["kpi"], r["segment"], r["months"]): r["value"] for r in rows}
    assert got[("comparable_sales", "us", 3)] == 0.04
    assert got[("comparable_ticket", "us", 3)] == 0.05
    assert got[("comparable_transactions", "us", 3)] == -0.01
    assert got[("comparable_sales", "total", 3)] == -0.09  # "a decline in ... of nine percent"
    assert all(r["end"] == "2007-09-30" for r in rows)
    assert len(rows) == 4  # the March figure is a month, not the quarter


# --- guidance --------------------------------------------------------------------------------------------------------


def test_guidance_sections():
    content = doc(
        "<p>Fiscal 2006 Targets</p>",
        "<p>•</p><p>Starbucks plans to open approximately 1,800 new stores on a global basis in fiscal 2006.</p>",
        "<p>•</p><p>The Company is targeting total net revenue growth of approximately 20 percent and continues to "
        "expect comparable store sales growth in the range of three percent to seven percent;</p>",
        "<p>•</p><p>The Company is targeting earnings per share of $0.63 to $0.65 for fiscal 2006;</p>",
        "<p>•</p><p>Capital expenditures are expected to be approximately $800 million, an increase from the "
        "previous target of $750 million to $775 million.</p>",
        "<p>Conference Call</p>",
        "<p>Fiscal Year 2027 Guidance</p>",
        "<p>•Global comparable store sales growth near the lower end of our current 3% to 5% range</p>",
        "<p>•Approximately 2,150 new store openings and 1,100 net new Starbucks stores globally</p>",
        "<p>•Q4 EPS in the range of $0.70 to $0.75</p>",
    )
    rows, _ = guidance.extract(pub("2005-09-30", published="2005-11-17"), content, (("2015-04-09", 2.0),))
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    assert got[("units_net_opened", 2006)] == (1800, 1800)
    assert got[("revenue_growth", 2006)] == (0.2, 0.2)
    assert got[("comparable_sales", 2006)] == (0.03, 0.07)
    assert got[("eps_diluted", 2006)] == (0.315, 0.325)  # restated for the 2015 split
    assert got[("capex", 2006)] == (8e8, 8e8)
    assert got[("comparable_sales", 2027)] == (0.03, 0.03)
    assert got[("units_net_opened", 2027)] == (1100, 1100)
    assert ("eps_diluted", 2027) not in got  # a quarter target


def test_guidance_words():
    assert "low-to-mid 0% range" in guidance.normalize("revenue growth in the low-to-mid single digits")
    assert "at least 10%" in guidance.normalize("revenue growth in the double digits")
    assert "mid 10% range" in guidance.normalize("mid-teens growth in China")


def test_plugin_registered():
    plugin = get_plugin("SBUX")
    assert plugin.fiscal_year_end_month == 9
    assert plugin.splits == (("2015-04-09", 2.0),)
    assert plugin.segment_key("sbux:NorthAmericaSegmentMember") == "north_america"


def test_cover_count_dated_after_the_period_belongs_to_the_filing():
    from finstock.models import RawFact
    from finstock.parse.normalize import facts_table

    concepts = get_plugin("SBUX").concepts()
    q2 = Publication("https://x/10q.htm", "10-Q", "edgar", "2026-03-29", "2026-04-28", "", "0", "raw/x.htm")
    cover = RawFact("dei:EntityCommonStockSharesOutstanding", 1.1397e9, "shares", None, "2026-04-22", "-5")
    rows = facts_table([(q2, [cover])], concepts, fye_month=9)
    row = rows[rows["concept"] == "shares_outstanding"].iloc[0]
    assert (row["fy"], row["fq"], row["end"]) == (2026, 2, "2026-04-22")  # Q2's filing, dated as reported


def call(text: str, published: str = "2024-04-30", period_end: str = "2024-03-31") -> tuple[Publication, bytes]:
    p = Publication("https://x/call.txt", "transcript", "ir", period_end, published, "call", "0", "x")
    return p, text.encode()


def test_guidance_from_the_call():
    header = (
        "Starbucks Corp. (SBUX) Q2 2024 Earnings Call Corrected Transcript 30-Apr-2024 1-877-FACTSET "
        "www.callstreet.com 14 Copyright © 2001-2024 FactSet CallStreet, LLC "
    )
    text = (
        "Our comps declined 4% in the quarter. "
        "Turning to our guidance for fiscal year 2024. We are revising our full year fiscal year 2024 guidance to: "
        "Global revenue growth of low- single digits from our previous range of 7% to 10%; Global and US comps of "
        "low-single digit decline to flat, both from the previous range of 4% to 6% growth; China comp of "
        "single-digit decline from the previous expectation of low-single-digit growth in Q2 through Q4; Global "
        f"net new store growth of {header}approximately 6% from our previous expectation of approximately 7%. "
        "We continue to expect our US store count to grow by approximately 4%. "
        "Finally, we expect EPS and non-GAAP EPS growth of flat to low-single digits from the previous range of "
        "15% to 20%. We continue to expect our full year effective tax rates in the mid-20% range. "
        "Our revenue growth was 1% this quarter, with foreign exchange a 1% headwind. "
        "We expect our non-GAAP effective tax rate to be 24%. In fiscal 2027, we expect net revenue growth of "
        "5% or more. We expect operating margins between 13.5% and 15% by fiscal 2027. In fiscal 2028, we expect "
        "net revenue growth of 9%. "
        "QUESTION AND ANSWER SECTION We expect comps of 10% for fiscal 2024."
    )
    rows, _ = guidance.calls(*call(text))
    got = {(r["item"], r["fy"]): (r["low"], r["high"]) for r in rows}
    assert got[("revenue_growth", 2024)] == (0.0, 0.03)
    assert got[("comparable_sales", 2024)] == got[("comparable_sales_us", 2024)] == (-0.03, 0.0)
    assert got[("comparable_sales_china", 2024)] == (-0.09, -0.01)
    assert got[("net_unit_growth", 2024)] == (0.06, 0.06)  # past the page header
    assert got[("eps_growth", 2024)] == (0.0, 0.03)
    assert got[("tax_rate", 2024)] == (0.24, 0.26)  # the first statement; the non-GAAP one is left out
    assert got[("revenue_growth", 2027)][0] == 0.05
    assert got[("operating_margin", 2027)] == (0.135, 0.15)
    assert ("revenue_growth", 2028) not in got  # more than three years ahead
    assert len(rows) == len(got) == 9  # nothing from the past quarter, the store count or the Q&A
    assert {r["filed"] for r in rows} == {"2024-04-30"} and {r["form"] for r in rows} == {"transcript"}


def test_guidance_from_an_investor_day_transcript():
    text = (
        "InComm Conferencing Page 1 of 60 Starbucks Coffee Company Investor Day January 29, 2026 CORRECTED "
        "TRANSCRIPT. For fiscal 2026, we expect 3% or better global comp sales growth. In fiscal 2026, we expect "
        "approximately 600 to 650 net new coffeehouses. In fiscal 2028, we expect to add more than 2,000 net new "
        "coffeehouses. We still expect EMEA's operating margin to be flat in fiscal 2026."
    )
    rows, _ = guidance.calls(*call(text, published="", period_end="2026-03-31"))
    got = {(r["item"], r["fy"]): (r["low"], r["high"], r["qualifier"]) for r in rows}
    assert got[("comparable_sales", 2026)][:1] == (0.03,) and got[("comparable_sales", 2026)][2] == "at least"
    assert got[("units_net_opened", 2026)] == (600, 650, "range")
    assert got[("units_net_opened", 2028)][0] == 2000
    assert ("operating_margin", 2026) not in got
    assert {r["filed"] for r in rows} == {"2026-01-29"} and {r["form"] for r in rows} == {"investor_update"}
    assert guidance.calls(*call("We expect comps of 5% for fiscal 2026.", published=""))[0] == []  # no date
