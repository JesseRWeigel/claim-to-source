"""Turning an article into paragraphs, sentences, and the citations attached to them.

Stdlib only. ``html.parser`` is enough for the shape of page we care about: a headline,
body paragraphs, and links to PubMed, Europe PMC or a DOI. Script, style and nav content
is dropped, because a claim extracted from a cookie banner is noise.

Citation attachment is proximity-based and its rule is deliberately narrow, because a
wrong attachment produces the worst possible output: a confident accusation against a
study the sentence never cited.

Order of preference:
  1. a citation inside the sentence itself,
  2. a citation in the same paragraph, the first one after the sentence,
  3. a citation in the same paragraph before the sentence,
  4. nothing, which becomes NOT CHECKED / NO_CITATION and never an accusation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import List, Optional

from .sources import Citation, parse_citation

BLOCK_TAGS = {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "figcaption", "div"}
DROP_TAGS = {"script", "style", "nav", "footer", "noscript", "head", "template"}


@dataclass
class Link:
    text: str
    href: str
    offset: int          # character offset within the paragraph


@dataclass
class Paragraph:
    index: int
    tag: str
    text: str
    links: List[Link]


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: List[Paragraph] = []
        self._buf: List[str] = []
        self._links: List[Link] = []
        self._tag_stack: List[str] = []
        self._drop_depth = 0
        self._href: Optional[str] = None
        self._link_start = 0
        self._link_text: List[str] = []
        self._cur_tag = "p"

    # -- helpers
    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        if text:
            self.paragraphs.append(
                Paragraph(len(self.paragraphs), self._cur_tag, text, list(self._links))
            )
        self._buf, self._links = [], []

    def _pos(self) -> int:
        return len(re.sub(r"\s+", " ", "".join(self._buf)))

    # -- parser callbacks
    def handle_starttag(self, tag, attrs):
        if tag in DROP_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth:
            return
        if tag in BLOCK_TAGS:
            self._flush()
            self._cur_tag = tag
        elif tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._link_start = self._pos()
            self._link_text = []
        elif tag == "br":
            self._buf.append(" ")

    def handle_endtag(self, tag):
        if tag in DROP_TAGS:
            self._drop_depth = max(0, self._drop_depth - 1)
            return
        if self._drop_depth:
            return
        if tag in BLOCK_TAGS:
            self._flush()
        elif tag == "a" and self._href is not None:
            self._links.append(
                Link("".join(self._link_text).strip(), self._href, self._link_start)
            )
            self._href = None
            self._link_text = []

    def handle_data(self, data):
        if self._drop_depth:
            return
        self._buf.append(data)
        if self._href is not None:
            self._link_text.append(data)

    def close(self):
        super().close()
        self._flush()


_ABBREVS = ("vs.", "e.g.", "i.e.", "Dr.", "Prof.", "St.", "approx.", "et al.", "U.S.", "No.")


def split_sentences(text: str) -> List[str]:
    protected = text
    for abbr in _ABBREVS:
        protected = protected.replace(abbr, abbr.replace(".", "\u2024"))
    protected = re.sub(r"(\d)\.(\d)", "\\1\u2024\\2", protected)
    parts = re.split(r"(?<=[.!?])\s+(?=[\"'(\u201c]?[A-Z0-9])", protected)
    return [p.replace("\u2024", ".").strip() for p in parts if p.strip()]


@dataclass
class Article:
    title: str
    paragraphs: List[Paragraph]
    source_path: str = ""

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.paragraphs)

    def citations(self) -> List[Citation]:
        seen, out = set(), []
        for p in self.paragraphs:
            for link in p.links:
                c = parse_citation(link.href) or parse_citation(link.text)
                if c and c.key not in seen:
                    seen.add(c.key)
                    out.append(c)
            for c in _inline_citations(p.text):
                if c.key not in seen:
                    seen.add(c.key)
                    out.append(c)
        return out


_INLINE_RE = re.compile(r"(PMID:?\s*\d{4,9}|\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", re.I)


def _inline_citations(text: str) -> List[Citation]:
    out = []
    for m in _INLINE_RE.finditer(text):
        c = parse_citation(m.group(0))
        if c:
            out.append(c)
    return out


def parse_html(html: str, source_path: str = "") -> Article:
    ex = _Extractor()
    ex.feed(html)
    ex.close()
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    if not title:
        heads = [p.text for p in ex.paragraphs if p.tag == "h1"]
        title = heads[0] if heads else "(untitled)"
    return Article(title=title, paragraphs=ex.paragraphs, source_path=source_path)


def parse_text(text: str, source_path: str = "") -> Article:
    """Plain text input: blank-line-separated paragraphs, inline identifiers only."""
    paras = []
    for chunk in re.split(r"\n\s*\n", text):
        t = re.sub(r"\s+", " ", chunk).strip()
        if t:
            paras.append(Paragraph(len(paras), "p", t, []))
    title = paras[0].text if paras else "(untitled)"
    return Article(title=title, paragraphs=paras[1:] or paras, source_path=source_path)


def load(path) -> Article:
    from pathlib import Path

    p = Path(path)
    raw = p.read_text(encoding="utf-8")
    if p.suffix.lower() in {".html", ".htm"} or "<html" in raw[:400].lower():
        return parse_html(raw, str(p))
    return parse_text(raw, str(p))


def citation_for_sentence(paragraph: Paragraph, start: int, end: int) -> Optional[Citation]:
    """Apply the proximity rule described in this module's docstring."""
    sentence = paragraph.text[start:end]
    inside = [c for c in _inline_citations(sentence)]
    for link in paragraph.links:
        if start <= link.offset < end:
            c = parse_citation(link.href) or parse_citation(link.text)
            if c:
                inside.append(c)
    if inside:
        return inside[0]

    after, before = [], []
    for link in paragraph.links:
        c = parse_citation(link.href) or parse_citation(link.text)
        if not c:
            continue
        (after if link.offset >= end else before).append((link.offset, c))
    for m in _INLINE_RE.finditer(paragraph.text):
        c = parse_citation(m.group(0))
        if not c:
            continue
        if m.start() >= end:
            after.append((m.start(), c))
        elif m.end() <= start:
            before.append((m.start(), c))
    if after:
        return min(after, key=lambda t: t[0])[1]
    if before:
        return max(before, key=lambda t: t[0])[1]
    return None
