"""Resolving a citation to a source record, through Europe PMC.

Europe PMC's REST search endpoint is free, needs no key, and covers PubMed. We ask for
one record by external id (PMID), by PMCID, or by DOI, and keep the raw JSON on disk.

Three things this module is careful about.

1. The cache is the unit of reproducibility. ``CachedSourceStore`` reads the cache first
   and only then calls the fetcher. Tests pass ``RefusingFetcher``, which raises on every
   call, so a test that passes because the network answered is impossible: a cache miss
   in the test suite is a hard error, not a slow success.

2. Failure is not absence. ``lookup`` returns a ``Resolution`` whose ``outcome`` is one
   of found / not_found / fetch_failed / no_abstract. Returning ``None`` for all four
   would erase exactly the distinction this project exists to preserve.

3. Nothing here decides whether a claim is supported. It only says what the source is.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
USER_AGENT = "claim-to-source/0.1 (+https://github.com/JesseRWeigel)"


# --- citation identifiers ----------------------------------------------------------

_DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", re.I)
_PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{4,9})", re.I)
_PMID_TEXT_RE = re.compile(r"\bPMID:?\s*(\d{4,9})\b", re.I)
_PMC_RE = re.compile(r"\bPMC(\d{5,9})\b", re.I)
_EPMC_URL_RE = re.compile(r"europepmc\.org/(?:article|abstract)/[A-Z]+/(\d{4,9})", re.I)


@dataclass(frozen=True)
class Citation:
    """A pointer to a source, as it appeared in the article."""

    kind: str   # "pmid" | "pmcid" | "doi"
    value: str
    raw: str = ""

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.value.lower()}"

    @property
    def url(self) -> str:
        if self.kind == "pmid":
            return f"https://pubmed.ncbi.nlm.nih.gov/{self.value}/"
        if self.kind == "pmcid":
            return f"https://europepmc.org/article/PMC/PMC{self.value}"
        return f"https://doi.org/{self.value}"


def parse_citation(text: str) -> Optional[Citation]:
    """Pull one identifier out of a URL or a bit of text. Most specific wins."""
    if not text:
        return None
    for rx, kind in ((_PMID_URL_RE, "pmid"), (_EPMC_URL_RE, "pmid"), (_PMID_TEXT_RE, "pmid")):
        m = rx.search(text)
        if m:
            return Citation(kind, m.group(1), text.strip())
    m = _PMC_RE.search(text)
    if m:
        return Citation("pmcid", m.group(1), text.strip())
    m = _DOI_RE.search(text)
    if m:
        doi = m.group(0).rstrip(".,;)]}'\"")
        return Citation("doi", doi, text.strip())
    return None


# --- the source record -------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"<h4>(.*?)</h4>", re.I | re.S)


def clean_abstract(raw: str) -> str:
    """Europe PMC embeds structured-abstract headings as <h4> and italics as tags."""
    if not raw:
        return ""
    text = _HEADING_RE.sub(lambda m: f"\n{m.group(1).strip()}: ", raw)
    text = text.replace("<sub>", "").replace("</sub>", "")
    text = text.replace("<sup>", "^").replace("</sup>", "")
    text = _TAG_RE.sub("", text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"[ \t]+", " ", text).strip()


@dataclass(frozen=True)
class SourceRecord:
    key: str
    pmid: str
    doi: str
    title: str
    abstract: str
    journal: str
    year: str
    pub_types: tuple
    url: str

    @classmethod
    def from_epmc(cls, key: str, raw: dict) -> "SourceRecord":
        types = raw.get("pubTypeList", {}).get("pubType", []) or []
        if isinstance(types, str):
            types = [types]
        pmid = str(raw.get("pmid", "") or "")
        return cls(
            key=key,
            pmid=pmid,
            doi=str(raw.get("doi", "") or ""),
            title=clean_abstract(str(raw.get("title", "") or "")).rstrip("."),
            abstract=clean_abstract(str(raw.get("abstractText", "") or "")),
            journal=str(
                raw.get("journalInfo", {}).get("journal", {}).get("title", "") or ""
            ),
            year=str(raw.get("pubYear", "") or ""),
            pub_types=tuple(types),
            url=(
                f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                if pmid
                else f"https://europepmc.org/search?query={urllib.parse.quote(key)}"
            ),
        )

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.abstract}"


@dataclass(frozen=True)
class Resolution:
    """The outcome of trying to turn a citation into a readable source.

    ``outcome`` is the whole point. "found" and "not_found" and "fetch_failed" and
    "no_abstract" are four different things and the caller must be able to tell them
    apart, because three of them mean "we could not check" and only one of them lets
    the tool say anything about the claim at all.
    """

    outcome: str            # found | not_found | fetch_failed | no_abstract
    citation: Optional[Citation]
    record: Optional[SourceRecord] = None
    error: str = ""

    def __post_init__(self) -> None:
        if self.outcome not in {"found", "not_found", "fetch_failed", "no_abstract"}:
            raise ValueError(f"unknown outcome {self.outcome!r}")
        if self.outcome == "found" and (self.record is None or not self.record.abstract):
            raise ValueError("outcome 'found' requires a record with an abstract")
        if self.outcome == "no_abstract" and self.record is None:
            raise ValueError("outcome 'no_abstract' still requires the record we did get")


# --- fetchers ----------------------------------------------------------------------


class Fetcher(Protocol):
    def __call__(self, url: str) -> bytes:  # pragma: no cover - protocol
        ...


class HttpFetcher:
    def __init__(self, timeout: float = 25.0) -> None:
        self.timeout = timeout
        self.calls = 0

    def __call__(self, url: str) -> bytes:
        self.calls += 1
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read()


class RefusingFetcher:
    """Raises on every call.

    The test suite injects this. If any test needs the network, it fails loudly instead
    of passing quietly on a live connection, which would make the whole suite's green a
    property of the network rather than of the code.
    """

    def __init__(self, note: str = "network access is disabled in this run") -> None:
        self.note = note
        self.calls = 0

    def __call__(self, url: str) -> bytes:
        self.calls += 1
        raise ConnectionError(f"{self.note}: refused {url}")


# --- the store ---------------------------------------------------------------------


def _cache_name(key: str) -> str:
    safe = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")
    if len(safe) > 60:
        safe = safe[:40] + "-" + hashlib.sha256(key.encode()).hexdigest()[:12]
    return safe + ".json"


class CachedSourceStore:
    """Cache-first lookup of source records."""

    def __init__(self, cache_dir, fetcher: Optional[Fetcher] = None, write: bool = False):
        self.cache_dir = Path(cache_dir)
        self.fetcher: Fetcher = fetcher if fetcher is not None else RefusingFetcher()
        self.write = write
        self.hits = 0
        self.misses = 0

    def _read_cache(self, key: str):
        path = self.cache_dir / _cache_name(key)
        if not path.exists():
            return None
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)

    def _write_cache(self, key: str, payload: dict) -> None:
        if not self.write:
            return
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / _cache_name(key)
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, sort_keys=True, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)

    @staticmethod
    def query_for(citation: Citation) -> str:
        if citation.kind == "pmid":
            return f"EXT_ID:{citation.value} AND SRC:MED"
        if citation.kind == "pmcid":
            return f"PMCID:PMC{citation.value}"
        return f'DOI:"{citation.value}"'

    def lookup(self, citation: Optional[Citation]) -> Resolution:
        if citation is None:
            return Resolution("not_found", None, error="no citation given")

        payload = self._read_cache(citation.key)
        if payload is not None:
            self.hits += 1
        else:
            self.misses += 1
            url = EPMC_SEARCH + "?" + urllib.parse.urlencode(
                {
                    "query": self.query_for(citation),
                    "resultType": "core",
                    "format": "json",
                    "pageSize": "1",
                }
            )
            try:
                body = self.fetcher(url)
                data = json.loads(body.decode("utf-8"))
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
                return Resolution("fetch_failed", citation, error=f"{type(exc).__name__}: {exc}")
            except (ValueError, UnicodeDecodeError) as exc:
                return Resolution(
                    "fetch_failed", citation, error=f"unreadable response: {exc}"
                )
            results = data.get("resultList", {}).get("result", []) or []
            payload = {"query": self.query_for(citation), "result": results[0] if results else None}
            self._write_cache(citation.key, payload)

        raw = payload.get("result")
        if not raw:
            return Resolution("not_found", citation, error="Europe PMC returned no record")
        record = SourceRecord.from_epmc(citation.key, raw)
        if not record.abstract:
            return Resolution("no_abstract", citation, record=record,
                              error="record has no abstract text")
        return Resolution("found", citation, record=record)
