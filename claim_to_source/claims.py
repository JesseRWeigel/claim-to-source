"""Finding the sentences that assert something about health, and what kind of assertion.

This is deliberately a rule engine and not a model. Extraction decides which sentences get
judged, so a nondeterministic extractor makes the whole report irreproducible, and a model
that silently drops a sentence produces a clean report by omission. Rules are auditable and
their misses are visible in the fixtures.

The grammar we care about is small:

* causal predicates: "cuts your risk", "reverses", "burns fat"
* associational predicates: "is linked to", "was associated with"
* hedges: "may", "could", "appears to"

An unhedged causal predicate over an observational source is the classic overreach.
A hedged one is not flagged. "Coffee may lower your risk" is weaker English than the study
warrants but it is not the tool's business to police it, and a checker that flags every
"may" trains its reader to ignore it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

from .article import Article, Paragraph, citation_for_sentence, split_sentences
from .sources import Citation

CAUSAL_VERBS = (
    r"caus(?:e|es|ed|ing)|prevent(?:s|ed|ing)?|reduc(?:e|es|ed|ing)|lower(?:s|ed|ing)?"
    r"|boost(?:s|ed|ing)?|improv(?:e|es|ed|ing)|increas(?:e|es|ed|ing)|rais(?:e|es|ed|ing)"
    r"|trigger(?:s|ed|ing)?|protect(?:s|ed|ing)?|cur(?:e|es|ed|ing)|kill(?:s|ed|ing)?"
    r"|shrink(?:s|ing)?|burn(?:s|ed|ing)?|fight(?:s|ing)?|block(?:s|ed|ing)?"
    r"|revers(?:e|es|ed|ing)|slow(?:s|ed|ing)?|doubl(?:e|es|ed)|tripl(?:e|es|ed)"
    r"|halv(?:e|es|ed)|melt(?:s|ing)?|worsen(?:s|ed)?|enhanc(?:e|es|ed)|eliminat(?:e|es|ed)"
    r"|cut(?:s|ting)?|drop(?:s|ped)?|leads? to|led to|results? in|resulted in|helps? (?:you )?\w+"
)
ASSOCIATIONAL = (
    r"associat(?:ed|ion)\s+with|linked (?:to|with)|correlat(?:ed|ion)\s+with|tied to"
    r"|no (?:significant )?association"
)
HEDGES = (
    r"\bmay\b|\bmight\b|\bcould\b|\bappears? to\b|\bseems? to\b|\bsuggests?\b"
    r"|\bpotentially\b|\bpossibly\b|\bis thought to\b|\bmay help\b|\bcan help\b"
)
# A sentence is only a health claim if it is about health, not about, say, share prices.
HEALTH_TERMS = (
    r"risk|cancer|heart|cardiovascular|stroke|mortality|death|deaths|diabetes|blood pressure"
    r"|cholesterol|weight|fat|inflammation|immune|brain|memory|dementia|alzheimer|sleep"
    r"|longevity|lifespan|ag(?:e|ing)|metabolism|insulin|gut|microbiome|anxiety|depression"
    r"|performance|muscle|strength|sprint|energy|tumou?r|cells?|arteries|liver|kidney"
    r"|bone|blood sugar|blood-sugar|survival|health"
)

_CAUSAL_RE = re.compile(r"\b(?:" + CAUSAL_VERBS + r")\b", re.I)
_ASSOC_RE = re.compile(ASSOCIATIONAL, re.I)
_HEDGE_RE = re.compile(HEDGES, re.I)
_HEALTH_RE = re.compile(r"\b(?:" + HEALTH_TERMS + r")\b", re.I)
# "did not improve" is the opposite assertion to "improved", and a checker that misses
# the negation reports a faithful article as contradicting its own source.
_NEGATION_RE = re.compile(
    r"\b(?:did not|does not|do not|didn't|doesn't|don't|failed to|fails to|"
    r"was not|were not|is not|are not|no (?:significant )?(?:effect|benefit|difference|"
    r"improvement|change))\b",
    re.I,
)

# Sentences that are about the study rather than about the reader's body. These are
# reporting, not claiming, and treating them as claims doubles the report for no gain.
_METHOD_ONLY_RE = re.compile(
    r"^(?:the (?:study|trial|researchers|authors|team)|researchers|scientists|"
    r"participants were|the paper) [^.]*?(?:recruited|enrolled|randomi[sz]ed|measured|"
    r"followed|analy[sz]ed|published|reported)\b",
    re.I,
)

# Press-release boilerplate. Not exhaustive, and deliberately narrow: an over-eager filter
# would silently drop real claims, which is worse than reporting an institutional blurb.
# Found by running the tool against real NIH news releases, where "About the National
# Institute on Aging (NIA): NIA seeks to understand the nature of aging..." was extracted
# and judged as a health claim.
_BOILERPLATE_RE = re.compile(
    r"^About (?:the )?[A-Z][^:]{0,80}:"
    r"|^For more information"
    r"|is the nation's medical research agency"
    r"|Turning Discovery Into Health"
    r"|^NIH\.\.\.",
    re.I,
)

SKIP_TAGS = {"figcaption"}

# Two narrow inheritance rules, both of which can attribute a claim to a source, so both
# are written to fail closed. Getting this wrong produces the worst output the tool can
# produce: a confident accusation against a study the sentence never cited.
#
#  * A sentence that explicitly points back ("the same trial", "the authors") inherits
#    the most recent citation from an earlier paragraph.
#  * A headline inherits the body's citation only when the whole body cites exactly one
#    source, so there is nothing to be wrong about.
_BACKREF_RE = re.compile(
    r"\bthe same (?:study|trial|paper|work|team|research(?:ers)?|analysis)\b"
    r"|\bthe (?:study|trial|paper)'?s? authors?\b|\bthe authors?\b"
    r"|\bthe researchers\b|\bthat (?:study|trial|paper)\b",
    re.I,
)


@dataclass(frozen=True)
class Claim:
    """One health assertion, located, classified, and tied to a citation or to nothing."""

    id: str
    text: str
    paragraph_index: int
    tag: str
    start: int
    end: int
    citation: Optional[Citation]
    causal: bool
    associational: bool
    hedged: bool
    negated: bool

    @property
    def is_headline(self) -> bool:
        return self.tag in {"h1", "h2"}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "paragraph": self.paragraph_index,
            "tag": self.tag,
            "causal": self.causal,
            "associational": self.associational,
            "hedged": self.hedged,
            "negated": self.negated,
            "citation": (
                {"kind": self.citation.kind, "value": self.citation.value,
                 "url": self.citation.url}
                if self.citation else None
            ),
        }


def looks_like_claim(sentence: str) -> bool:
    if sentence.endswith("?"):
        return False
    if len(sentence.split()) < 4:
        return False
    if _METHOD_ONLY_RE.search(sentence):
        return False
    if _BOILERPLATE_RE.search(sentence):
        return False
    if not _HEALTH_RE.search(sentence):
        return False
    return bool(_CAUSAL_RE.search(sentence) or _ASSOC_RE.search(sentence))


def _spans(paragraph: Paragraph):
    """Sentence spans within a paragraph, as (start, end, sentence)."""
    cursor = 0
    for s in split_sentences(paragraph.text):
        idx = paragraph.text.find(s, cursor)
        if idx < 0:
            idx = cursor
        yield idx, idx + len(s), s
        cursor = idx + len(s)


def _body_citations(article: Article):
    from .article import _INLINE_RE
    from .sources import parse_citation

    out = []
    for para in article.paragraphs:
        if para.tag in {"h1", "h2"}:
            continue
        for link in para.links:
            c = parse_citation(link.href) or parse_citation(link.text)
            if c:
                out.append((para.index, c))
        for m in _INLINE_RE.finditer(para.text):
            c = parse_citation(m.group(0))
            if c:
                out.append((para.index, c))
    return out


def extract(article: Article) -> List[Claim]:
    body_cites = _body_citations(article)
    distinct = {c.key: c for _, c in body_cites}
    sole = next(iter(distinct.values())) if len(distinct) == 1 else None

    claims: List[Claim] = []
    for para in article.paragraphs:
        if para.tag in SKIP_TAGS:
            continue
        for start, end, sentence in _spans(para):
            if not looks_like_claim(sentence):
                continue
            citation = citation_for_sentence(para, start, end)
            if citation is None and para.tag in {"h1", "h2"} and sole is not None:
                citation = sole
            if citation is None and _BACKREF_RE.search(sentence):
                earlier = [c for idx, c in body_cites if idx < para.index]
                if earlier:
                    citation = earlier[-1]
            assoc = bool(_ASSOC_RE.search(sentence))
            hedged = bool(_HEDGE_RE.search(sentence))
            causal = bool(_CAUSAL_RE.search(sentence)) and not assoc
            claims.append(
                Claim(
                    id=f"c{len(claims) + 1}",
                    text=sentence,
                    paragraph_index=para.index,
                    tag=para.tag,
                    start=start,
                    end=end,
                    citation=citation,
                    causal=causal,
                    associational=assoc,
                    hedged=hedged,
                    negated=bool(_NEGATION_RE.search(sentence)),
                )
            )
    return claims


def paragraph_text(article: Article, claim: Claim) -> str:
    for p in article.paragraphs:
        if p.index == claim.paragraph_index:
            return p.text
    return claim.text
