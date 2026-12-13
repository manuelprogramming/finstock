"""Plain data records shared by crawlers, parsers and the store."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class PublicationRef:
    """A publication a crawler found, before it is downloaded."""

    url: str
    kind: str  # "10-K", "10-Q", "earnings_release", "annual_report", ...
    source: str  # "edgar", "edgar-8k", "ir", "wayback", "manual"
    period_end: str | None = None  # ISO date the publication reports on
    published: str | None = None  # ISO date it was published / filed
    title: str = ""
    fetch_url: str = ""  # where the bytes come from when that is not ``url`` (an archived copy, a local file)


@dataclass(frozen=True)
class Publication:
    """A downloaded publication in the raw archive."""

    url: str
    kind: str
    source: str
    period_end: str | None
    published: str | None
    title: str
    sha256: str
    path: str  # relative to the ticker's archive folder
    content_type: str = ""
    fetch_url: str = ""  # where the bytes came from, if not ``url``
    replaced: str = ""  # ISO date a changed version was found at the same URL; "" for the current version

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RawFact:
    """One numeric fact exactly as tagged in an (inline) XBRL document."""

    name: str  # qualified tag, e.g. "us-gaap:Revenues"
    value: float
    unit: str  # "usd", "usd/shares", "shares", ...
    start: str | None  # None for instant facts
    end: str  # period end (duration) or instant date
    decimals: str | None
    dimensions: tuple[tuple[str, str], ...] = field(default=())  # (axis, member) pairs; () = whole company
    fact_id: str | None = None
