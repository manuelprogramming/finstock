"""Numeric facts from XBRL: inline XBRL (iXBRL) documents such as SEC 10-K / 10-Q filings since 2017, and the
separate XBRL instance documents filed before that (2009-2017).

In inline XBRL only ``ix:nonFraction`` facts are read, and their displayed text is converted with the ``format``,
``scale`` and ``sign`` attributes as the iXBRL 1.1 specification defines them. In an instance document every
element with a ``unitRef`` is a numeric fact whose text is already the value. Either way each fact is resolved
against its context (period, dimensions) and unit, so both give the same ``RawFact`` records.
"""

from __future__ import annotations

import re
from datetime import date

from lxml import etree

from ..models import RawFact

NS = {
    "ix": "http://www.xbrl.org/2013/inlineXBRL",
    "xbrli": "http://www.xbrl.org/2003/instance",
    "xbrldi": "http://xbrl.org/2006/xbrldi",
}
_XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

# ixt-sec:numwordsen covers words like "no", "none", "one" ... "ten" written instead of digits.
_WORDS = {
    "no": 0,
    "none": 0,
    "zero": 0,
    "nil": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
_DASHES = {"-", "—", "–", "−", ""}


class IxbrlError(ValueError):
    pass


def parse_number(text: str, fmt: str | None) -> float:
    """Convert the displayed text of a fact to a number (before ``scale`` and ``sign``)."""
    raw = " ".join(text.split())
    local = (fmt or "").split(":")[-1].lower()
    if local in {"fixed-zero", "zerodash", "fixedzero"} or raw in _DASHES:
        return 0.0
    if local in {"numwordsen", "num-word-en"}:
        word = raw.lower().strip(" .")
        if word in _WORDS:
            return float(_WORDS[word])
        raise IxbrlError(f"cannot read number word {raw!r}")
    if local in {"num-comma-decimal", "numcommadecimal", "numdotcomma"}:
        raw = raw.replace(".", "").replace(" ", "").replace(",", ".")
    else:  # num-dot-decimal, numdotdecimal, numcommadot and untransformed values
        raw = raw.replace(",", "").replace(" ", "")
    raw = raw.strip("()$€£%")
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", raw):
        raise IxbrlError(f"cannot read number {text!r} with format {fmt!r}")
    return float(raw)


def _contexts(root: etree._Element) -> dict[str, tuple[str | None, str, tuple[tuple[str, str], ...]]]:
    out = {}
    for ctx in root.iter(f"{{{NS['xbrli']}}}context"):
        period = ctx.find("xbrli:period", NS)
        if period is None:
            continue
        instant = period.findtext("xbrli:instant", namespaces=NS)
        if instant:
            start, end = None, instant.strip()
        else:
            start = (period.findtext("xbrli:startDate", namespaces=NS) or "").strip()
            end = (period.findtext("xbrli:endDate", namespaces=NS) or "").strip()
        dims = []
        for member in ctx.iter(f"{{{NS['xbrldi']}}}explicitMember", f"{{{NS['xbrldi']}}}typedMember"):
            dims.append((member.get("dimension", ""), " ".join("".join(member.itertext()).split())))
        out[ctx.get("id")] = (start, end, tuple(sorted(dims)))
    return out


def _units(root: etree._Element) -> dict[str, str]:
    out = {}
    for unit in root.iter(f"{{{NS['xbrli']}}}unit"):

        def measures(node: etree._Element | None) -> str:
            if node is None:
                return ""
            return "*".join(m.text.strip().split(":")[-1].lower() for m in node.iter(f"{{{NS['xbrli']}}}measure"))

        divide = unit.find("xbrli:divide", NS)
        if divide is not None:
            num = measures(divide.find("xbrli:unitNumerator", NS))
            den = measures(divide.find("xbrli:unitDenominator", NS))
            out[unit.get("id")] = f"{num}/{den}"
        else:
            out[unit.get("id")] = measures(unit)
    return out


def _text(el: etree._Element) -> str:
    # Nested nonFraction elements are allowed; their text is part of the outer value.
    return "".join(el.itertext())


def parse_ixbrl(content: bytes) -> list[RawFact]:
    """All numeric facts of an inline XBRL document."""
    parser = etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(content, parser=parser)
    if root is None:
        raise IxbrlError("document is not well-formed XML")
    contexts, units = _contexts(root), _units(root)
    if not contexts:
        raise IxbrlError("no XBRL contexts found: not an inline XBRL document")

    facts = []
    for el in root.iter(f"{{{NS['ix']}}}nonFraction"):
        if el.get(_XSI_NIL) == "true":
            continue
        ctx = contexts.get(el.get("contextRef", ""))
        if ctx is None:
            raise IxbrlError(f"fact {el.get('name')} refers to unknown context {el.get('contextRef')}")
        value = parse_number(_text(el), el.get("format"))
        value *= 10 ** int(el.get("scale", "0") or 0)
        if el.get("sign") == "-":
            value = -value
        start, end, dims = ctx
        facts.append(
            RawFact(
                name=el.get("name", ""),
                value=value,
                unit=units.get(el.get("unitRef", ""), el.get("unitRef", "")),
                start=start,
                end=end,
                decimals=el.get("decimals"),
                dimensions=dims,
                fact_id=el.get("id"),
            )
        )
    return facts


# Namespace -> the prefix our concept mappings use, whatever prefix the filing chose.
_STANDARD_PREFIXES = (("fasb.org/us-gaap", "us-gaap"), ("xbrl.sec.gov/dei", "dei"), ("fasb.org/srt", "srt"))


def _qualified_name(el: etree._Element) -> str:
    qname = etree.QName(el)
    for fragment, prefix in _STANDARD_PREFIXES:
        if fragment in (qname.namespace or ""):
            return f"{prefix}:{qname.localname}"
    return f"{el.prefix}:{qname.localname}" if el.prefix else qname.localname


def is_instance(content: bytes) -> bool:
    """Whether a document is an XBRL instance (root element ``xbrl``) rather than inline XBRL (root ``html``)."""
    root = re.search(rb"<(?![?!])(?:[\w.-]+:)?([\w.-]+)", content[:20000])  # first element after <?xml?> and comments
    return root is not None and root.group(1).lower() == b"xbrl"


def parse_instance(content: bytes) -> list[RawFact]:
    """All numeric facts of an XBRL instance document."""
    parser = etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(content, parser=parser)
    if root is None or etree.QName(root).localname != "xbrl":
        raise IxbrlError("not an XBRL instance document")
    contexts, units = _contexts(root), _units(root)
    if not contexts:
        raise IxbrlError("no XBRL contexts found in the instance document")
    facts = []
    for el in root:
        if not isinstance(el.tag, str) or el.get("unitRef") is None or el.get(_XSI_NIL) == "true":
            continue
        ctx = contexts.get(el.get("contextRef", ""))
        if ctx is None:
            raise IxbrlError(f"fact {el.tag} refers to unknown context {el.get('contextRef')}")
        text = (el.text or "").strip()
        try:
            value = float(text)
        except ValueError as exc:
            raise IxbrlError(f"cannot read value {text!r} of {_qualified_name(el)}") from exc
        start, end, dims = ctx
        facts.append(
            RawFact(
                name=_qualified_name(el),
                value=value,
                unit=units.get(el.get("unitRef", ""), el.get("unitRef", "")),
                start=start,
                end=end,
                decimals=el.get("decimals"),
                dimensions=dims,
                fact_id=el.get("id"),
            )
        )
    return facts


def parse_xbrl(content: bytes) -> list[RawFact]:
    """Numeric facts of an inline XBRL document or an XBRL instance document."""
    return parse_instance(content) if is_instance(content) else parse_ixbrl(content)


def document_info(content: bytes) -> dict[str, str]:
    """Cover-page facts (``dei:*``) such as DocumentType, DocumentPeriodEndDate, DocumentFiscalYearFocus."""
    parser = etree.XMLParser(huge_tree=True, recover=True, resolve_entities=False, no_network=True)
    root = etree.fromstring(content, parser=parser)
    info = {}
    for el in root.iter(f"{{{NS['ix']}}}nonNumeric"):
        name = el.get("name", "")
        if name.startswith("dei:") and name[4:] not in info:
            info[name[4:]] = " ".join("".join(el.itertext()).split())
    return info


def duration_months(start: str, end: str) -> int:
    """Length of a reporting period in whole months (a 13-week quarter counts as 3)."""
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    return round(days / 30.44)
