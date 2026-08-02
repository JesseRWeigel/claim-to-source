"""Does the source discuss this claim at all, and which sentence supports it.

Two backends with one interface.

``lexical`` is the default and is deterministic. It asks a narrow question: after
stemming and a small hand-written synonym table, does the source share any distinctive
vocabulary with the claim? Only when the answer is a flat no does it return NOT_IN_SOURCE.
That threshold is deliberately conservative. Missing a real fabrication is a smaller
failure than telling a reader an honest sentence was invented.

``model`` asks a local Ollama model the same question. Its answer is constrained twice:
its supporting quote must appear verbatim in the abstract, and it may not return
NOT_IN_SOURCE unless the lexical backend independently agrees. A model may never create an
accusation on its own say-so; it may only confirm one or downgrade the result to
NOT CHECKED.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

STOPWORDS = {
    "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at", "be",
    "been", "before", "but", "by", "can", "could", "did", "do", "does", "for", "from",
    "had", "has", "have", "how", "if", "in", "into", "is", "it", "its", "just", "may",
    "might", "more", "most", "much", "new", "no", "not", "of", "on", "one", "only", "or",
    "other", "our", "out", "over", "own", "per", "said", "same", "say", "says", "she",
    "should", "so", "some", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "those", "to", "up", "use", "very", "was", "we", "were",
    "what", "when", "which", "while", "who", "will", "with", "would", "you", "your",
}

# Words that appear in every health article and therefore anchor nothing. If the only
# overlap between a claim and a source is "risk" and "study", there is no overlap.
GENERIC = {
    "risk", "risks", "health", "healthy", "study", "studies", "research", "researcher",
    "researchers", "scientist", "scientists", "people", "person", "adult", "adults",
    "result", "results", "finding", "findings", "effect", "effects", "benefit",
    "benefits", "help", "helps", "show", "shows", "showed", "found", "find", "report",
    "reports", "reported", "team", "trial", "paper", "published", "journal", "author",
    "authors", "percent", "day", "days", "year", "years", "week", "weeks", "time",
    "times", "level", "levels", "group", "groups", "high", "higher", "low", "lower",
    "increase", "increased", "reduce", "reduced", "improve", "improved", "cut", "cuts",
    "human", "humans", "body", "diet", "dietary",
}

# The vocabulary gap between journalism and a paper's abstract. Each row is a set of
# terms that mean the same thing for the purpose of "is this the same topic".
SYNONYM_ROWS = [
    {"heart attack", "myocardial", "infarction", "coronary", "cardiovascular"},
    {"stroke", "cerebrovascular"},
    {"death", "dying", "died", "mortality", "survival", "fatal"},
    {"blood pressure", "hypertension", "systolic", "diastolic"},
    {"cancer", "tumour", "tumor", "carcinoma", "oncology", "malignant", "neoplas"},
    {"gut", "microbiome", "microbiota", "intestinal", "bowel"},
    {"red wine", "resveratrol", "trihydroxystilbene", "grape"},
    {"broccoli", "cruciferous", "sulforaphane", "isothiocyanate"},
    {"beetroot", "beet", "nitrate", "juice"},
    {"coffee", "caffeine", "espresso"},
    {"sprint", "sprinting", "sprinter", "sprinters", "running", "runner"},
    {"ageing", "aging", "longevity", "lifespan", "senescent", "senescence"},
    {"blood sugar", "glucose", "insulin", "glycaemic", "glycemic", "diabetes"},
    {"memory", "cognition", "cognitive", "dementia", "alzheimer"},
    {"weight", "obesity", "obese", "adiposity", "body mass"},
]

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{2,}")


def stem(word: str) -> str:
    w = word.lower().strip("'-")
    for suffix in ("ising", "izing", "ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suffix):
            return w[: -len(suffix)]
    return w


def content_terms(text: str) -> set:
    out = set()
    for m in _WORD_RE.finditer(text):
        w = m.group(0).lower()
        if w in STOPWORDS:
            continue
        out.add(stem(w))
    return out


def anchor_terms(text: str) -> set:
    """The terms that actually identify the topic of a sentence."""
    return {t for t in content_terms(text) if t not in {stem(g) for g in GENERIC}}


def _expanded(terms: set, blob: str) -> set:
    """Add synonym-row members that the given text implies."""
    out = set(terms)
    low = blob.lower()
    for row in SYNONYM_ROWS:
        if any(item in low for item in row) or any(stem(item.split()[-1]) in terms for item in row):
            for item in row:
                out.add(stem(item.split()[-1]))
    return out


@dataclass(frozen=True)
class Entailment:
    """One backend's answer about one claim."""

    label: str            # SUPPORTED | NOT_IN_SOURCE | UNCLEAR
    quote: str
    detail: str
    backend: str
    overlap: float = 0.0
    # Which NOT CHECKED reason an UNCLEAR result should be reported as. Carrying it here
    # keeps "the model died" and "the sentence says nothing specific" distinguishable
    # all the way to the printed report.
    not_checked_reason: str = "CLAIM_TOO_VAGUE"

    def __post_init__(self) -> None:
        if self.label not in {"SUPPORTED", "NOT_IN_SOURCE", "UNCLEAR"}:
            raise ValueError(f"unknown entailment label {self.label!r}")
        if self.label == "SUPPORTED" and not self.quote.strip():
            raise ValueError("SUPPORTED entailment must carry the source sentence it relies on")


def _sentences(text: str) -> list:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) > 20]


def best_sentence(claim_text: str, source_text: str) -> tuple:
    """The source sentence sharing the most content with the claim."""
    claim = _expanded(content_terms(claim_text), claim_text)
    best, best_score = "", 0.0
    for s in _sentences(source_text):
        terms = _expanded(content_terms(s), s)
        if not terms:
            continue
        score = len(claim & terms) / max(4.0, len(claim))
        if score > best_score:
            best, best_score = s, score
    return best, best_score


def lexical_entailment(claim_text: str, source_text: str) -> Entailment:
    anchors = _expanded(anchor_terms(claim_text), claim_text)
    source = _expanded(content_terms(source_text), source_text)
    if not anchors:
        return Entailment(
            "UNCLEAR", "", "the claim has no distinctive terms to match against",
            "lexical", 0.0,
        )
    shared = anchors & source
    overlap = len(shared) / len(anchors)
    quote, _ = best_sentence(claim_text, source_text)
    if not shared:
        return Entailment(
            "NOT_IN_SOURCE", "",
            "none of the claim's distinctive terms appear in the source: "
            + ", ".join(sorted(anchors)[:8]),
            "lexical", 0.0,
        )
    if not quote:
        return Entailment(
            "UNCLEAR", "", "terms overlap but no source sentence could be quoted",
            "lexical", overlap,
        )
    return Entailment(
        "SUPPORTED", quote,
        f"{len(shared)} of {len(anchors)} distinctive terms appear in the source: "
        + ", ".join(sorted(shared)[:8]),
        "lexical", overlap,
    )


def model_entailment(claim_text: str, source_text: str, client) -> Entailment:
    """Ask the local model, then refuse to let it accuse anybody by itself."""
    from .llm import ModelEmptyResponse, ModelUnavailable  # local import keeps llm optional

    lex = lexical_entailment(claim_text, source_text)
    try:
        raw = client.judge(claim_text, source_text)
    except ModelEmptyResponse as exc:
        return Entailment("UNCLEAR", "", f"model returned an empty response: {exc}",
                          "model", not_checked_reason="MODEL_EMPTY_RESPONSE")
    except ModelUnavailable as exc:
        return Entailment("UNCLEAR", "", f"model backend unavailable: {exc}", "model",
                          not_checked_reason="MODEL_UNAVAILABLE")

    label = raw.get("label", "")
    quote = (raw.get("quote") or "").strip()
    if label not in {"SUPPORTED", "NOT_IN_SOURCE", "UNCLEAR"}:
        return Entailment("UNCLEAR", "", f"model returned an unusable label {label!r}",
                          "model", not_checked_reason="MODEL_UNCERTAIN")

    if label == "SUPPORTED":
        if not quote or not _quote_is_verbatim(quote, source_text):
            return Entailment(
                "UNCLEAR", "",
                "the model's supporting quote does not appear verbatim in the abstract",
                "model", not_checked_reason="MODEL_UNCERTAIN",
            )
        return Entailment("SUPPORTED", quote, "the model found this sentence supporting", "model")

    if label == "NOT_IN_SOURCE":
        if lex.label != "NOT_IN_SOURCE":
            return Entailment(
                "UNCLEAR", "",
                "the model said the claim is absent but the source shares vocabulary with "
                "it, so the tool will not make that accusation on the model's word alone",
                "model", not_checked_reason="MODEL_UNCERTAIN",
            )
        return Entailment("NOT_IN_SOURCE", "", "model and lexical check agree", "model")

    return Entailment("UNCLEAR", "", "the model declined to label this claim", "model",
                      not_checked_reason="MODEL_UNCERTAIN")


def _quote_is_verbatim(quote: str, source_text: str) -> bool:
    norm = lambda s: re.sub(r"\s+", " ", s).strip().lower()
    return norm(quote)[:200] in norm(source_text)
