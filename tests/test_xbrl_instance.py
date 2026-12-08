"""XBRL instance documents: the numbers of SEC filings from 2009 to mid-2017 (no network)."""

import json

import pandas as pd
from conftest import year_doc

from finstock import pipeline, validate
from finstock.crawl import edgar, http
from finstock.crawl.archive import Archive
from finstock.models import PublicationRef
from finstock.parse.ixbrl import is_instance, parse_instance, parse_xbrl

# A 2010-style instance: the filer chose its own prefix for US GAAP ("gaap"), values are plain numbers already
# scaled, and some facts are text or nil.
INSTANCE = b"""<?xml version="1.0" encoding="us-ascii"?>
<!-- EDGAR Online I-Metrix Xcelerate Instance Document -->
<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:xbrli="http://www.xbrl.org/2003/instance"
 xmlns:gaap="http://fasb.org/us-gaap/2009-01-31" xmlns:dei="http://xbrl.sec.gov/dei/2009-01-31"
 xmlns:mcd="http://www.mcdonalds.com/20091231" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
 <context id="FY2009"><entity><identifier scheme="http://www.sec.gov/CIK">0000063908</identifier></entity>
  <period><startDate>2009-01-01</startDate><endDate>2009-12-31</endDate></period></context>
 <context id="I2009"><entity><identifier scheme="http://www.sec.gov/CIK">0000063908</identifier></entity>
  <period><instant>2009-12-31</instant></period></context>
 <context id="FY2009_US"><entity><identifier scheme="http://www.sec.gov/CIK">0000063908</identifier>
  <segment><xbrldi:explicitMember dimension="us-gaap:StatementGeographicalAxis">mcd:USMember</xbrldi:explicitMember>
  </segment></entity><period><startDate>2009-01-01</startDate><endDate>2009-12-31</endDate></period></context>
 <unit id="USD"><measure>iso4217:USD</measure></unit>
 <unit id="Shares"><measure>shares</measure></unit>
 <unit id="USDPerShare"><divide><unitNumerator><measure>iso4217:USD</measure></unitNumerator>
  <unitDenominator><measure>shares</measure></unitDenominator></divide></unit>
 <dei:DocumentType contextRef="FY2009">10-K</dei:DocumentType>
 <gaap:Revenues contextRef="FY2009" unitRef="USD" decimals="-5">22744700000</gaap:Revenues>
 <gaap:Revenues contextRef="FY2009_US" unitRef="USD" decimals="-5">7943800000</gaap:Revenues>
 <gaap:NetIncomeLoss contextRef="FY2009" unitRef="USD" decimals="-5" id="ni">4551000000</gaap:NetIncomeLoss>
 <gaap:EarningsPerShareDiluted contextRef="FY2009" unitRef="USDPerShare" decimals="2">4.11
 </gaap:EarningsPerShareDiluted>
 <gaap:WeightedAverageNumberOfDilutedSharesOutstanding contextRef="FY2009" unitRef="Shares" decimals="-5">1107400000
 </gaap:WeightedAverageNumberOfDilutedSharesOutstanding>
 <gaap:Assets contextRef="I2009" unitRef="USD" decimals="-5">30224900000</gaap:Assets>
 <gaap:Goodwill contextRef="I2009" unitRef="USD" xsi:nil="true"/>
 <mcd:FranchisedRevenues contextRef="FY2009" unitRef="USD" decimals="-5">7286200000</mcd:FranchisedRevenues>
 <gaap:IncomeTaxesPaid contextRef="FY2009" unitRef="USD" decimals="-5">-1683500000</gaap:IncomeTaxesPaid>
</xbrl>
"""


def test_is_instance():
    assert is_instance(INSTANCE)
    assert is_instance(b'<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance">')
    # An inline XBRL document mentions xbrli elements early too, but its root is html.
    assert not is_instance(b'<?xml version="1.0"?><html><body><xbrli:context id="c"/>')
    assert not is_instance(year_doc(2025, 27000, 8600, 59000))


def test_parse_instance():
    facts = {(f.name, f.dimensions): f for f in parse_instance(INSTANCE)}
    revenue = facts[("us-gaap:Revenues", ())]  # the filer's "gaap" prefix becomes "us-gaap"
    assert (revenue.value, revenue.unit, revenue.start, revenue.end) == (
        22_744_700_000,
        "usd",
        "2009-01-01",
        "2009-12-31",
    )
    us = facts[("us-gaap:Revenues", (("us-gaap:StatementGeographicalAxis", "mcd:USMember"),))]
    assert us.value == 7_943_800_000
    assert facts[("us-gaap:NetIncomeLoss", ())].fact_id == "ni"
    assert facts[("us-gaap:EarningsPerShareDiluted", ())].unit == "usd/shares"
    assert facts[("us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding", ())].value == 1_107_400_000
    assert facts[("us-gaap:Assets", ())].start is None
    assert facts[("mcd:FranchisedRevenues", ())].value == 7_286_200_000
    assert facts[("us-gaap:IncomeTaxesPaid", ())].value == -1_683_500_000
    assert ("us-gaap:Goodwill", ()) not in facts  # nil
    assert not any(name.startswith("dei:") for name, _ in facts)  # text facts have no unit
    assert len(parse_xbrl(INSTANCE)) == len(facts)


INDEX = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>FORM 10-K</td><td><a href="/Archives/edgar/data/63908/000119312510042025/d10k.htm">d10k.htm</a></td>
<td>10-K</td><td>1708129</td></tr></table>
<table class="tableFile" summary="Data Files">
<tr><td>10</td><td>XBRL INSTANCE DOCUMENT</td>
<td><a href="/Archives/edgar/data/63908/000119312510042025/mcd-20091231.xml">mcd-20091231.xml</a></td>
<td>EX-101.INS</td><td>725496</td></tr>
<tr><td>11</td><td>XBRL TAXONOMY EXTENSION SCHEMA</td>
<td><a href="/Archives/edgar/data/63908/000119312510042025/mcd-20091231.xsd">mcd-20091231.xsd</a></td>
<td>EX-101.SCH</td><td>19991</td></tr></table></body></html>"""
SUBMISSIONS = {
    "filings": {
        "recent": {
            "accessionNumber": ["0000063908-26-000035", "0001193125-10-042025", "0001193125-09-001234"],
            "filingDate": ["2026-02-24", "2010-02-25", "2009-02-25"],
            "reportDate": ["2025-12-31", "2009-12-31", "2008-12-31"],
            "form": ["10-K", "10-K", "10-K"],
            "primaryDocument": ["mcd-20251231.htm", "d10k.htm", "d10k.htm"],
            "isXBRL": [1, 1, 0],
            "isInlineXBRL": [1, 0, 0],
        },
        "files": [],
    }
}


def test_instance_link_and_xbrl_only_filings():
    base = "https://www.sec.gov/Archives/edgar/data/63908/000119312510042025/0001193125-10-042025-index.htm"
    assert edgar.parse_instance_link(INDEX, base) == (
        "https://www.sec.gov/Archives/edgar/data/63908/000119312510042025/mcd-20091231.xml"
    )
    assert edgar.parse_instance_link(b"<html></html>", base) is None
    only = edgar.parse_xbrl_only(SUBMISSIONS, ("10-K",))
    assert [f["accessionNumber"] for f in only] == ["0001193125-10-042025"]


def test_filings_add_the_instance_of_filings_without_inline_xbrl():
    index_url = edgar.FILING_INDEX_URL.format(
        cik=63908, accession="000119312510042025", accession_dashed="0001193125-10-042025"
    )
    pages = {edgar.SUBMISSIONS_URL.format(cik=63908): json.dumps(SUBMISSIONS).encode(), index_url: INDEX}

    class Fetch:
        def get(self, url):
            return http.Response(url, 200, pages[url], "text/html")

    refs = edgar.filings(Fetch(), 63908)
    urls = [r.url.rsplit("/", 1)[-1] for r in refs]
    assert urls == ["d10k.htm", "d10k.htm", "mcd-20091231.xml", "mcd-20251231.htm"]
    instance = refs[2]
    assert (instance.kind, instance.period_end, instance.published) == ("10-K", "2009-12-31", "2010-02-25")
    assert instance.title.endswith("(XBRL instance)")


def test_extract_reads_the_instance_instead_of_the_html_document(mcd_archive):
    archive = Archive(mcd_archive, "MCD")
    folder = "https://www.sec.gov/Archives/edgar/data/63908/000119312510042025"
    archive.add(PublicationRef(f"{folder}/d10k.htm", "10-K", "edgar", "2009-12-31", "2010-02-25"), b"<html>", "")
    archive.add(PublicationRef(f"{folder}/mcd-20091231.xml", "10-K", "edgar", "2009-12-31", "2010-02-25"), INSTANCE)
    archive.add(PublicationRef(f"{folder}x/d10k.htm", "10-K", "edgar", "2008-12-31", "2009-02-25"), b"<html>", "")
    table, report = pipeline.extract("MCD", mcd_archive)
    assert report.documents == 4  # three inline 10-Ks from the fixture and the instance
    assert [s.split(":")[0] for s in report.skipped] == ["10-K 2008-12-31"]  # no instance for that one
    fy2009 = table[(table["fy"] == 2009) & (table["months"] == 12)].set_index("concept")
    assert fy2009.loc["revenue", "value"] == 22_744_700_000
    assert fy2009.loc["revenue", "url"].endswith("mcd-20091231.xml")


def test_net_income_check_includes_discontinued_operations():
    wide = pd.DataFrame(
        {"FY2007": [3_572.1e6, 1_237.1e6, 60.1e6, 2_395.1e6]},
        index=["pretax_income", "income_tax", "discontinued_operations", "net_income"],
    )
    check = next(c for c in validate.statement_checks(wide) if "net income" in c.name)
    assert check.status == "ok" and check.name == "pretax - tax + discontinued = net income"
    wide = wide.drop("discontinued_operations")
    assert next(c for c in validate.statement_checks(wide) if "net income" in c.name).status == "fail"
