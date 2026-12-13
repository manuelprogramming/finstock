"""Raw archive of downloaded publications: ``<data>/<TICKER>/raw/<sha256>.<ext>`` plus ``manifest.json``.

Downloads are incremental: a URL already in the manifest is not fetched again, and identical content is stored once.
A document a website replaced at the same URL (found by ``finstock crawl --recheck``) keeps its old version in the
manifest, marked with the date the change was found (``replaced``); ``publications`` lists the current versions.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from ..models import Publication, PublicationRef

_EXTENSIONS = {"text/html": ".htm", "application/pdf": ".pdf", "application/json": ".json", "text/xml": ".xml"}


class Archive:
    def __init__(self, data_dir: Path, ticker: str) -> None:
        self.root = Path(data_dir) / ticker.upper()
        self.raw_dir = self.root / "raw"
        self.manifest_path = self.root / "manifest.json"
        self._items: dict[str, Publication] = {}
        self._replaced: list[Publication] = []  # earlier versions of documents changed at the same URL
        if self.manifest_path.exists():
            for item in json.loads(self.manifest_path.read_text()):
                pub = Publication(**item)
                if pub.replaced:
                    self._replaced.append(pub)
                else:
                    self._items[pub.url] = pub

    def __contains__(self, url: str) -> bool:
        return url in self._items

    def __len__(self) -> int:
        return len(self._items)

    def publications(self, kinds: set[str] | None = None, replaced: bool = False) -> list[Publication]:
        """The current version of each document; with ``replaced``, the earlier versions of changed ones too."""
        items = [*self._items.values(), *(self._replaced if replaced else [])]
        items = [p for p in items if kinds is None or p.kind in kinds]
        return sorted(items, key=lambda p: (p.period_end or "", p.published or "", p.url, p.replaced or "~"))

    def get(self, url: str) -> Publication:
        return self._items[url]

    def complete(self, url: str) -> bool:
        """Whether the stored copy of ``url`` is whole (a PDF ends with its end-of-file marker)."""
        pub = self._items[url]
        if not pub.path.lower().endswith(".pdf"):
            return True
        with self.path(pub).open("rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 2048))
            return b"%%EOF" in fh.read()

    def path(self, pub: Publication) -> Path:
        return self.root / pub.path

    def read(self, pub: Publication) -> bytes:
        return self.path(pub).read_bytes()

    def add(self, ref: PublicationRef, content: bytes, content_type: str = "") -> Publication:
        sha = hashlib.sha256(content).hexdigest()
        ext = (
            Path(urlsplit(ref.url).path).suffix.lower()
            or Path(urlsplit(ref.fetch_url).path).suffix.lower()
            or _EXTENSIONS.get(content_type.split(";")[0].strip(), "")
        )
        rel = f"raw/{sha}{ext}"
        target = self.root / rel
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + ".part")
            tmp.write_bytes(content)
            tmp.replace(target)
        pub = Publication(
            url=ref.url,
            kind=ref.kind,
            source=ref.source,
            period_end=ref.period_end,
            published=ref.published,
            title=ref.title,
            sha256=sha,
            path=rel,
            content_type=content_type,
            fetch_url=ref.fetch_url,
        )
        self._items[ref.url] = pub
        self.save()
        return pub

    def relabel(self, ref: PublicationRef) -> bool:
        """Take the kind and period of ``ref`` for a document already archived from the same source, when discovery
        now reads them differently (a corrected rule); the file stays. True if anything changed."""
        pub = self._items[ref.url]
        if pub.source != ref.source or (pub.kind, pub.period_end) == (ref.kind, ref.period_end):
            return False
        self._items[ref.url] = replace(pub, kind=ref.kind, period_end=ref.period_end)
        return True

    def revise(self, ref: PublicationRef, content: bytes, content_type: str, found: str) -> Publication:
        """Store ``content`` as the new version of the archived document at ``ref.url``, published ``found`` (the
        day the change was noticed: the earliest date it is known to have been public); the old version stays,
        marked replaced on that day."""
        old = self._items[ref.url]
        self._replaced.append(replace(old, replaced=found))
        title = f"{old.title} (revised; found {found})" if old.title else f"revised; found {found}"
        revised = replace(ref, kind=old.kind, period_end=old.period_end, published=found, title=title)
        return self.add(revised, content, content_type)

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = [p.to_dict() for p in self.publications(replaced=True)]
        tmp = self.manifest_path.with_suffix(".part")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(self.manifest_path)
