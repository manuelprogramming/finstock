import pytest
from conftest import flow, instant, ixbrl_document

from finstock.parse.ixbrl import IxbrlError, document_info, duration_months, parse_ixbrl, parse_number


@pytest.mark.parametrize(
    ("text", "fmt", "expected"),
    [
        ("1,234.5", "ixt:num-dot-decimal", 1234.5),
        ("1.234,5", "ixt:num-comma-decimal", 1234.5),
        ("—", "ixt:fixed-zero", 0.0),
        ("-", "ixt:num-dot-decimal", 0.0),
        ("none", "ixt-sec:numwordsen", 0.0),
        ("three", "ixt-sec:numwordsen", 3.0),
        ("(12.0)", "ixt:num-dot-decimal", 12.0),
        (" 7 ", None, 7.0),
    ],
)
def test_parse_number(text, fmt, expected):
    assert parse_number(text, fmt) == expected


def test_parse_number_rejects_garbage():
    with pytest.raises(IxbrlError):
        parse_number("n/a", "ixt:num-dot-decimal")


def test_parse_facts_scale_sign_units_dimensions():
    doc = ixbrl_document(
        [
            flow("us-gaap:Revenues", 26885.0, "2025-01-01", "2025-12-31"),
            flow("us-gaap:NetCashProvidedByUsedInInvestingActivities", -3822.0, "2025-01-01", "2025-12-31"),
            instant("us-gaap:Assets", 59515.0, "2025-12-31"),
            {
                "name": "us-gaap:EarningsPerShareDiluted",
                "text": "11.95",
                "start": "2025-01-01",
                "end": "2025-12-31",
                "unit": "usdPerShare",
                "scale": 0,
            },
            flow(
                "us-gaap:Revenues",
                9588.4,
                "2025-01-01",
                "2025-12-31",
                dims={"us-gaap:StatementBusinessSegmentsAxis": "mcd:USMarketMember"},
            ),
            {"name": "us-gaap:Goodwill", "text": "", "end": "2025-12-31", "nil": True},
        ]
    )
    facts = parse_ixbrl(doc)
    by_name = {(f.name, f.dimensions): f for f in facts}
    rev = by_name[("us-gaap:Revenues", ())]
    assert rev.value == 26_885_000_000
    assert (rev.start, rev.end, rev.unit) == ("2025-01-01", "2025-12-31", "usd")
    assert by_name[("us-gaap:NetCashProvidedByUsedInInvestingActivities", ())].value == -3_822_000_000
    assert by_name[("us-gaap:Assets", ())].start is None
    assert by_name[("us-gaap:EarningsPerShareDiluted", ())].unit == "usd/shares"
    seg = [f for f in facts if f.dimensions]
    assert seg[0].dimensions == (("us-gaap:StatementBusinessSegmentsAxis", "mcd:USMarketMember"),)
    assert "us-gaap:Goodwill" not in {f.name for f in facts}  # nil facts are skipped


def test_document_info():
    doc = ixbrl_document([flow("us-gaap:Revenues", 1.0, "2025-01-01", "2025-12-31")], form="10-Q")
    assert document_info(doc)["DocumentType"] == "10-Q"


def test_plain_html_is_rejected():
    with pytest.raises(IxbrlError):
        parse_ixbrl(b"<html><body><p>Annual report</p></body></html>")


@pytest.mark.parametrize(
    ("start", "end", "months"),
    [("2025-01-01", "2025-03-31", 3), ("2025-01-01", "2025-12-31", 12), ("2024-09-29", "2025-09-27", 12)],
)
def test_duration_months(start, end, months):
    assert duration_months(start, end) == months
