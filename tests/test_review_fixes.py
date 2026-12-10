"""The plugin rules and hooks, extract's change report, and the smaller fixes that came with them."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pandas as pd
import pytest

from finstock import api, pipeline, validate
from finstock.crawl.archive import Archive
from finstock.crawl.http import retry_after
from finstock.models import PublicationRef
from finstock.parse import changes
from finstock.parse import guidance as g
from finstock.parse.text import paragraphs
from finstock.parse.words import first_date, number
from finstock.plugin import CompanyPlugin
from finstock.registry import get_plugin
from finstock.rules import CountChange, PartsAddUp, SegmentsAddUp


def kpi(name: str, value: float, end: str, months: float | None, segment: str = "total", url: str = "u") -> dict:
    return {
        "kpi": name,
        "segment": segment,
        "value": value,
        "end": end,
        "months": months,
        "filed": end,
        "url": url,
        "note": "",
        "fy": int(end[:4]),
        "fq": 4,
    }


STORES = [
    kpi("units", 1000, "2023-10-01", None),
    kpi("units", 1100, "2024-09-29", None),
    kpi("units_net_opened", 100, "2024-09-29", 12),
    *(kpi("units_net_opened", 25, end, 3) for end in ("2023-12-31", "2024-03-31", "2024-06-30", "2024-09-29")),
]
NET_OPENED = (CountChange("units", ("units_net_opened",), name="net opened = change in units"),)


def test_count_change_and_quarters():
    by = {c.name: c for c in validate.kpi_checks(pd.DataFrame(STORES), NET_OPENED)}
    assert by["net opened = change in units"].status == "ok"
    assert by["net opened = change in units"].period == "FY2024"  # 52/53 weeks: the prior count is 364 days back
    assert by["quarters add up (units net opened)"].status == "ok"


def test_count_change_warns_when_flows_do_not_explain_the_count():
    rows = pd.DataFrame(STORES)
    rows.loc[1, "value"] = 1130  # 30 more stores than opened: acquired, or a restated count
    rows.loc[4, "value"] = 20  # the quarters no longer add up to the year
    by = {c.name: c for c in validate.kpi_checks(rows, NET_OPENED)}
    assert by["net opened = change in units"].status == "warn"
    assert "+130" in by["net opened = change in units"].detail
    assert by["quarters add up (units net opened)"].status == "warn"


def test_openings_less_closings():
    rows = [
        kpi("units", 100, "2023-12-31", None),
        kpi("units", 108, "2024-12-31", None),
        kpi("units_opened", 10, "2024-12-31", 12),
        kpi("units_closed", 2, "2024-12-31", 12),
    ]
    rule = CountChange("units", ("units_opened",), ("units_closed",))
    (check,) = validate.kpi_checks(pd.DataFrame(rows), [rule])
    assert check.status == "ok" and check.name == "units opened - units closed = change in units"


def test_parts_and_segments_rules():
    rows = [
        kpi("units", 10, "2024-09-29", None),
        kpi("units_company_operated", 6, "2024-09-29", None),
        kpi("units_licensed", 4, "2024-09-29", None),
        kpi("units", 7, "2024-09-29", None, "us"),
        kpi("units", 3, "2024-09-29", None, "china"),
        kpi("units", 3, "2024-09-29", None, "china/Shanghai"),  # a country inside a segment is not summed
    ]
    rules = [SegmentsAddUp("units"), PartsAddUp("units", ("units_company_operated", "units_licensed"))]
    by = {c.name: c.status for c in validate.kpi_checks(pd.DataFrame(rows), rules)}
    assert by == {"segments add up (units)": "ok", "units company operated + units licensed = units (total)": "ok"}
    rows[2]["value"] = 5
    by = {c.name: c.status for c in validate.kpi_checks(pd.DataFrame(rows), rules)}
    assert by["units company operated + units licensed = units (total)"] == "fail"
    # A report without one of the parts is not checked unless the rule allows it.
    partial = pd.DataFrame(rows[:2])
    assert validate.kpi_checks(partial, rules[1:]) == []


def test_plugin_without_rules_only_reports_restatements():
    rows = pd.DataFrame([kpi("units", 10, "2024-09-29", None), kpi("units", 3, "2024-09-29", None, "us")])
    rows.loc[1, "note"] = "restated: was 4 in the report filed 2024-01-01"
    assert [c.name for c in validate.kpi_checks(rows, CompanyPlugin.kpi_rules)] == ["restated (units, us)"]


def test_dividends_declared_a_quarter_before_the_ex_date():
    days = pd.date_range("2019-10-01", "2021-01-31", freq="D").strftime("%Y-%m-%d").tolist()
    ex_dates = {"2020-02-10", "2020-05-10", "2020-08-10", "2020-11-10"}  # FY ends in September
    prices = pd.DataFrame(
        {
            "date": days,
            "source": "tiingo",
            "close": 1.0,
            "adj_close": 1.0,
            "dividend": [0.5 if d in ex_dates else 0.0 for d in days],
            "split": 1.0,
            "volume": 1.0,
        }
    )

    def facts(value: float) -> pd.DataFrame:
        row = {"concept": "dividends_per_share", "fy": 2020, "months": 12.0, "value": value}
        return pd.DataFrame([row | {"start": "2019-10-01", "end": "2020-09-30"}])

    rates = pd.DataFrame(columns=["date", "series", "value", "source"])
    (shifted,) = [c for c in validate.market_checks(prices, rates, facts(2.0)) if c.name.startswith("dividends")]
    # Ex-dates in the fiscal year sum to 1.50; the window a quarter later (Jan-Dec 2020) holds all four.
    assert shifted.status == "ok" and "one quarter after declaration" in shifted.detail
    (wrong,) = [c for c in validate.market_checks(prices, rates, facts(3.0)) if c.name.startswith("dividends")]
    assert wrong.status == "warn" and wrong.detail.startswith("1.50 vs 3.00")


def test_retry_after_seconds_or_date():
    assert retry_after("30", default=2) == 30
    assert retry_after(None, default=2) == 2
    assert retry_after("soon", default=4) == 4
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=90), usegmt=True)
    assert 80 <= retry_after(later, default=2) <= 90
    assert retry_after("Wed, 21 Oct 2015 07:28:00 GMT", default=2) == 0  # in the past: no wait


def test_paragraphs_are_parsed_once_and_returned_as_copies():
    content = (
        b"<html><body><p>Fiscal 2025 Guidance</p><div>Capital expenditures of about $1 billion.</div></body></html>"
    )
    first = paragraphs(content)
    first.append("changed by a caller")
    assert paragraphs(content) == ["Fiscal 2025 Guidance", "Capital expenditures of about $1 billion."]


def test_number_and_date_words():
    assert number("eight") == 8 and number("twenty-five") == 25 and number("3.5") == 3.5
    assert first_date("for the quarter ended Sep 28, 2025") == "2025-09-28"
    assert first_date("as of September 28, 2025") == "2025-09-28"
    assert first_date("27-Dec-09") == "2009-12-27"
    assert first_date("no date here") is None


def test_changes_between_extracts():
    old = pd.DataFrame(
        {"kpi": ["units", "units", "comparable_sales"], "segment": "total", "start": [None, None, "2024-07-01"]}
        | {"end": ["2024-09-29", "2024-06-30", "2024-09-29"], "value": [100.0, 90.0, 0.03]}
    )
    new = old.copy()
    new.loc[0, "value"] = 101.0  # moved
    new = new.drop(index=1)  # lost
    new.loc[3] = ["units", "us", None, "2024-09-29", 60.0]  # new
    c = changes.compare("kpis", old.astype(str), new.astype(str))
    assert (len(c.added), len(c.removed), len(c.changed)) == (1, 1, 1)
    assert c.changed == ["units | total |  | 2024-09-29: 100 -> 101"]
    assert c.summary() == "kpis: 1 added, 1 removed, 1 changed"
    assert not changes.compare("kpis", old, old)


def test_extract_reports_changes_and_skips_pdf_copies(mcd_archive):
    archive = Archive(mcd_archive, "MCD")
    copy = PublicationRef("https://ir.example.com/10-K-2025.pdf", "10-K", "wayback", "2025-12-31", "2026-02-21")
    archive.add(copy, b"%PDF-1.7 a copy of the 10-K", "application/pdf")
    _, first = pipeline.extract("MCD", mcd_archive)
    assert first.documents == 3 and not first.skipped  # the PDF copy is not an XBRL candidate
    assert first.changes == []  # nothing to compare with yet
    _, again = pipeline.extract("MCD", mcd_archive)
    assert [c.table for c in again.changes] == ["facts", "segments", "kpis", "guidance"] and not any(again.changes)


def test_guidance_labels_and_actuals_from_the_plugin():
    mcd, sbux = get_plugin("MCD"), get_plugin("SBUX")
    assert g.guidance_labels(mcd.unit_name)["units"] == "Units (restaurants) at year end"
    assert g.guidance_labels(sbux.unit_name, sbux.guidance_labels)["units_net_opened"] == "Net units (stores) opened"
    assert "comparable_sales_china" in api.guidance_labels("SBUX")
    assert "comparable_sales_china" not in api.guidance_labels("MCD")
    # Shared keys keep their KPI label in the general labels.
    assert api.labels("SBUX")["units"] == "Units (stores) open at period end"
    kpis = pd.DataFrame(
        {"FY2023": [0.05, 1000.0], "FY2024": [0.02, 1100.0]},
        index=pd.MultiIndex.from_tuples([("comparable_sales", "china"), ("units", "total")]),
    )
    extra = sbux.guidance_actuals(pd.DataFrame(), pd.DataFrame(), kpis)
    out = g.actuals(pd.DataFrame(), pd.DataFrame(), kpis, extra)
    assert out.loc["comparable_sales_china", 2024] == 0.02
    assert out.loc["units_net_opened", 2024] == 100  # no net figure reported: the change in the count
    assert out.loc["net_unit_growth", 2024] == pytest.approx(0.1)
    assert math.isnan(out.loc["units_net_opened", 2023])
