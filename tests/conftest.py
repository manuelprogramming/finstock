"""Builders for small synthetic inline XBRL documents, so tests run offline and the repo stays small."""

from __future__ import annotations

import pytest

from finstock.crawl.archive import Archive
from finstock.models import PublicationRef

HEAD = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12"
 xmlns:ixt-sec="http://www.sec.gov/inlineXBRL/transformation/2015-08-31"
 xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:dei="http://xbrl.sec.gov/dei/2025" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
 xmlns:mcd="http://www.mcdonalds.com/2025"><head><title>test</title></head><body>
<div style="display:none"><ix:header><ix:hidden>
<ix:nonNumeric name="dei:DocumentType" contextRef="{first}">{form}</ix:nonNumeric>
</ix:hidden><ix:resources>
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>
<xbrli:unit id="usdPerShare"><xbrli:divide><xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure>
</xbrli:unitNumerator><xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator>
</xbrli:divide></xbrli:unit>
{contexts}
</ix:resources></ix:header></div>
"""


def context(cid: str, start: str | None, end: str, dims: dict[str, str] | None = None) -> str:
    period = (
        f"<xbrli:instant>{end}</xbrli:instant>"
        if start is None
        else (f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>")
    )
    segment = ""
    if dims:
        members = "".join(
            f'<xbrldi:explicitMember dimension="{a}">{m}</xbrldi:explicitMember>' for a, m in dims.items()
        )
        segment = f"<xbrli:segment>{members}</xbrli:segment>"
    return (
        f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000063908'
        f"</xbrli:identifier>{segment}</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>"
    )


def ixbrl_document(facts: list[dict], form: str = "10-K") -> bytes:
    """facts: dicts with name, text, start, end and optional unit, scale, sign, format, dims, nil, decimals."""
    contexts, cids, body = [], {}, []
    for f in facts:
        key = (f.get("start"), f["end"], tuple(sorted((f.get("dims") or {}).items())))
        if key not in cids:
            cids[key] = f"c-{len(cids) + 1}"
            contexts.append(context(cids[key], f.get("start"), f["end"], f.get("dims")))
        attrs = {
            "name": f["name"],
            "contextRef": cids[key],
            "unitRef": f.get("unit", "usd"),
            "decimals": f.get("decimals", "-6"),
            "format": f.get("format", "ixt:num-dot-decimal"),
            "scale": str(f.get("scale", 6)),
        }
        if f.get("sign"):
            attrs["sign"] = f["sign"]
        if f.get("nil"):
            attrs["xsi:nil"] = "true"
        attr = " ".join(f'{k}="{v}"' for k, v in attrs.items())
        body.append(f"<p><ix:nonFraction {attr}>{f.get('text', '')}</ix:nonFraction></p>")
    head = HEAD.format(first="c-1", form=form, contexts="\n".join(contexts))
    return (head + "\n".join(body) + "</body></html>").encode()


def flow(name: str, value: float, start: str, end: str, **kw) -> dict:
    """A fact given in millions (scale 6)."""
    return {
        "name": name,
        "text": f"{abs(value):,.1f}",
        "start": start,
        "end": end,
        "sign": "-" if value < 0 else None,
        **kw,
    }


def instant(name: str, value: float, end: str, **kw) -> dict:
    return flow(name, value, None, end, **kw)


def year_doc(fy: int, revenue: float, net_income: float, assets: float, shares: float = 700.0) -> bytes:
    """A minimal 10-K for one fiscal year (calendar year), all values in millions."""
    s, e = f"{fy}-01-01", f"{fy}-12-31"
    costs = revenue * 0.55
    op = revenue - costs
    return ixbrl_document(
        [
            flow("us-gaap:Revenues", revenue, s, e),
            flow("us-gaap:CostsAndExpenses", costs, s, e),
            flow("us-gaap:OperatingIncomeLoss", op, s, e),
            flow("us-gaap:NetIncomeLoss", net_income, s, e),
            # McDonald's style: share count in millions without a scale attribute.
            {
                "name": "us-gaap:WeightedAverageNumberOfDilutedSharesOutstanding",
                "text": f"{shares:.1f}",
                "start": s,
                "end": e,
                "unit": "shares",
                "scale": 0,
                "decimals": "1",
            },
            {
                "name": "us-gaap:EarningsPerShareDiluted",
                "text": f"{net_income / shares:.2f}",
                "start": s,
                "end": e,
                "unit": "usdPerShare",
                "scale": 0,
                "decimals": "2",
            },
            flow("us-gaap:NetCashProvidedByUsedInOperatingActivities", net_income * 1.2, s, e),
            flow("us-gaap:PaymentsToAcquirePropertyPlantAndEquipment", revenue * 0.1, s, e),
            instant("us-gaap:Assets", assets, e),
            instant("us-gaap:LiabilitiesAndStockholdersEquity", assets, e),
            instant("us-gaap:CashAndCashEquivalentsAtCarryingValue", 1000, e),
            instant("us-gaap:LongTermDebtNoncurrent", 30000, e),
        ]
    )


@pytest.fixture
def mcd_archive(tmp_path):
    """A data folder with three synthetic MCD 10-Ks."""
    archive = Archive(tmp_path, "MCD")
    for fy, rev, ni, assets in [(2023, 25000, 8000, 56000), (2024, 26000, 8200, 55000), (2025, 27000, 8600, 59000)]:
        ref = PublicationRef(
            url=f"https://www.sec.gov/Archives/edgar/data/63908/{fy}/mcd-{fy}1231.htm",
            kind="10-K",
            source="edgar",
            period_end=f"{fy}-12-31",
            published=f"{fy + 1}-02-20",
        )
        archive.add(ref, year_doc(fy, rev, ni, assets), "text/html")
    return tmp_path
