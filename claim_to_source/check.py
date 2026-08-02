"""The pipeline: article in, one verdict per claim out.

The order of decisions here is the part worth reading.

1. No citation? NOT CHECKED. Not "unsupported". An article can be right about something
   it did not cite.
2. Citation that will not resolve, will not fetch, or has no abstract? NOT CHECKED, with
   the three cases kept apart, because "the server was down" and "this paper is behind a
   paywall" and "this DOI does not exist" are three different messages to a reader.
3. Source in hand: run the named detectors, then ask the entailment backend.
4. Only a misrepresentation, backed by a quote from the source, produces NOT SUPPORTED.

Every claim also carries a list of which checks ran and which could not, so "no findings"
is never mistaken for "everything was checked".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, List, Optional

from . import detect
from .article import Article
from .claims import Claim, extract, paragraph_text
from .entail import Entailment, lexical_entailment
from .evidence import SourceProfile, profile_source
from .sources import CachedSourceStore, Resolution
from .verdict import Severity, Status, Summary, Verdict, exit_code

Entailer = Callable[[str, str], Entailment]

_NOT_CHECKED_FOR_OUTCOME = {
    "not_found": "SOURCE_NOT_FOUND",
    "fetch_failed": "FETCH_FAILED",
    "no_abstract": "NO_ABSTRACT",
}

# Confidence floors per misrepresentation code, and the reason each one deserves it.
CONFIDENCE = {
    "SPECIES_MISMATCH": (0.90, "the abstract names the animal and never names human participants"),
    "IN_VITRO_AS_HUMAN": (0.90, "the abstract names cell lines or in vitro work and no participants"),
    "CAUSAL_FROM_OBSERVATIONAL": (0.75, "study design read from the abstract's own wording"),
    "RISK_MAGNITUDE_OVERSTATED": (0.85, "arithmetic on two numbers, both quoted above"),
    "DIRECTION_CONTRADICTED": (0.80, "the source's own negative statement is quoted above"),
    "NOT_IN_SOURCE": (0.70, "no distinctive term from the claim appears anywhere in the source"),
}


@dataclass
class CheckCoverage:
    """Which checks ran for one claim, and why the others did not."""

    ran: List[str] = field(default_factory=list)
    skipped: List[tuple] = field(default_factory=list)   # (check, why)

    def to_dict(self) -> dict:
        return {"ran": self.ran, "skipped": [{"check": c, "why": w} for c, w in self.skipped]}


def coverage_for(profile: SourceProfile) -> CheckCoverage:
    cov = CheckCoverage()
    cov.ran.append("species")
    cov.ran.append("in-vitro")
    if profile.design == "unclear":
        cov.skipped.append(("causal-vs-associational",
                            "the abstract does not state a recognisable study design"))
    else:
        cov.ran.append("causal-vs-associational")
    if profile.ratios:
        cov.ran.append("effect-size")
    else:
        cov.skipped.append(("effect-size",
                            "the abstract reports no hazard, risk or odds ratio"))
    if profile.absolute_rates:
        cov.ran.append("absolute-risk")
    else:
        cov.skipped.append(("absolute-risk",
                            "the abstract reports no absolute event rates, so the "
                            "absolute risk cannot be computed"))
    if profile.sample_size is not None:
        cov.ran.append("sample-size")
    else:
        cov.skipped.append(("sample-size", "the abstract does not state a sample size"))
    if profile.duration_value is not None:
        cov.ran.append("duration")
    else:
        cov.skipped.append(("duration", "the abstract does not state a study duration"))
    if profile.null_result:
        cov.ran.append("contradiction")
    else:
        cov.skipped.append(("contradiction",
                            "the abstract states no negative result to contradict"))
    return cov


@dataclass
class ClaimResult:
    claim: Claim
    verdict: Verdict
    resolution: Optional[Resolution] = None
    profile: Optional[SourceProfile] = None
    coverage: Optional[CheckCoverage] = None
    entailment: Optional[Entailment] = None

    def to_dict(self) -> dict:
        return {
            "claim": self.claim.to_dict(),
            "verdict": self.verdict.to_dict(),
            "source": self.profile.to_dict() if self.profile else None,
            "resolution": (self.resolution.outcome if self.resolution else None),
            "resolution_error": (self.resolution.error if self.resolution else ""),
            "coverage": self.coverage.to_dict() if self.coverage else None,
            "entailment": (
                {"backend": self.entailment.backend, "label": self.entailment.label,
                 "detail": self.entailment.detail}
                if self.entailment else None
            ),
        }


@dataclass
class ArticleReport:
    article: Article
    results: List[ClaimResult]
    backend: str

    @property
    def summary(self) -> Summary:
        return Summary.of(r.verdict for r in self.results)

    @property
    def exit_code(self) -> int:
        return exit_code(self.summary)

    def to_dict(self) -> dict:
        return {
            "article": {
                "title": self.article.title,
                "path": self.article.source_path,
                "paragraphs": len(self.article.paragraphs),
                "citations": [
                    {"kind": c.kind, "value": c.value, "url": c.url}
                    for c in self.article.citations()
                ],
            },
            "backend": self.backend,
            "summary": self.summary.to_dict(),
            "exit_code": self.exit_code,
            "claims": [r.to_dict() for r in self.results],
        }


def _not_checked(reason: str, explanation: str, basis: str) -> Verdict:
    return Verdict(
        status=Status.NOT_CHECKED,
        reason=reason,
        explanation=explanation,
        confidence=0.0,
        confidence_basis=basis,
    )


def check_claim(
    claim: Claim,
    context: str,
    article_text: str,
    store: CachedSourceStore,
    entailer: Entailer,
) -> ClaimResult:
    if claim.citation is None:
        return ClaimResult(
            claim,
            _not_checked(
                "NO_CITATION",
                "this sentence cites no study, so there is nothing to check it against. "
                "That is not the same as the claim being wrong",
                "no source was identified, so no check was performed",
            ),
        )

    res = store.lookup(claim.citation)
    if res.outcome != "found":
        reason = _NOT_CHECKED_FOR_OUTCOME[res.outcome]
        wording = {
            "SOURCE_NOT_FOUND": (
                f"the citation {claim.citation.value} did not resolve to any record in "
                f"Europe PMC, so the claim was never compared against anything"
            ),
            "FETCH_FAILED": (
                f"the source {claim.citation.key} could not be retrieved: "
                f"{res.error.split(': refused ')[0]}. The claim is unexamined, "
                f"not disproved"
            ),
            "NO_ABSTRACT": (
                f"the record for {claim.citation.value} exists but carries no abstract "
                f"text, which is normal for paywalled and editorial content; only the "
                f"full text could answer this"
            ),
        }[reason]
        return ClaimResult(
            claim,
            _not_checked(reason, wording, f"lookup outcome was {res.outcome!r}"),
            resolution=res,
        )

    profile = profile_source(res.record)
    cov = coverage_for(profile)
    findings = detect.run_all(claim, context, article_text, profile)
    misreps = [f for f in findings if f.severity is Severity.MISREPRESENTATION]
    ent = entailer(claim.text, profile.record.text)

    if ent.label == "NOT_IN_SOURCE" and not misreps:
        from .verdict import Finding

        finding = Finding(
            code="NOT_IN_SOURCE",
            severity=Severity.MISREPRESENTATION,
            detail=ent.detail,
            # The evidence for "this is not in the source" is what the source is about.
            source_quote=profile.record.title,
            article_quote=claim.text,
        )
        conf, basis = CONFIDENCE["NOT_IN_SOURCE"]
        if ent.backend == "model":
            conf, basis = 0.85, basis + ", and the local model agreed independently"
        return ClaimResult(
            claim,
            Verdict(
                status=Status.NOT_SUPPORTED,
                reason="NOT_IN_SOURCE",
                explanation=(
                    "the cited paper is about something else; nothing in it addresses "
                    "this sentence"
                ),
                confidence=conf,
                confidence_basis=basis,
                findings=(finding,) + tuple(f for f in findings),
            ),
            resolution=res, profile=profile, coverage=cov, entailment=ent,
        )

    if misreps:
        top = misreps[0]
        conf, basis = CONFIDENCE[top.code]
        return ClaimResult(
            claim,
            Verdict(
                status=Status.NOT_SUPPORTED,
                reason=top.code,
                explanation=top.detail,
                confidence=conf,
                confidence_basis=basis,
                findings=tuple(findings),
                source_quote=top.source_quote,
            ),
            resolution=res, profile=profile, coverage=cov, entailment=ent,
        )

    if ent.label == "UNCLEAR":
        return ClaimResult(
            claim,
            _not_checked(
                ent.not_checked_reason,
                f"the support check could not reach a conclusion: {ent.detail}",
                f"{ent.backend} backend returned UNCLEAR",
            ),
            resolution=res, profile=profile, coverage=cov, entailment=ent,
        )

    conf = min(0.9, 0.5 + 0.4 * ent.overlap) if ent.backend == "lexical" else 0.8
    return ClaimResult(
        claim,
        Verdict(
            status=Status.SUPPORTED,
            reason="SUPPORTED_BY_SOURCE",
            explanation=(
                "the cited source states this, and none of the named failure modes fired"
            ),
            confidence=conf,
            confidence_basis=f"{ent.backend} support check: {ent.detail}",
            findings=tuple(findings),
            source_quote=ent.quote,
        ),
        resolution=res, profile=profile, coverage=cov, entailment=ent,
    )


def check_article(
    article: Article,
    store: CachedSourceStore,
    entailer: Entailer = lexical_entailment,
    backend: str = "lexical",
) -> ArticleReport:
    article_text = article.text
    results = []
    for claim in extract(article):
        context = paragraph_text(article, claim)
        if claim.tag in {"h1", "h2"}:
            # A headline is judged with the first body paragraph as context, because a
            # standfirst that says "in mice" does qualify the headline above it.
            body = [p.text for p in article.paragraphs if p.tag == "p"]
            context = context + " " + (body[0] if body else "")
        results.append(check_claim(claim, context, article_text, store, entailer))
    return ArticleReport(article=article, results=results, backend=backend)
