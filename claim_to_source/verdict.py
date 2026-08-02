"""The result types.

The single most important property of this module is that "we checked and the source
does not support this" and "we could not check" are different values that cannot be
collapsed into each other by accident.

A tool that prints NOT SUPPORTED because a fetch timed out is accusing a journalist of
misreporting a study the tool never read. So:

* ``Status`` has three members, not a boolean.
* ``Verdict.__bool__`` raises. ``if verdict:`` is a TypeError, not a silent truthiness test.
* The reason codes for the three statuses are disjoint sets, enforced in ``__post_init__``.
* A NOT_CHECKED verdict may not carry a misrepresentation finding.
* ``Summary`` counts three buckets and asserts they sum to the number of claims.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Iterable


class Status(enum.Enum):
    """What we are able to say about one claim."""

    SUPPORTED = "SUPPORTED"
    NOT_SUPPORTED = "NOT SUPPORTED"
    NOT_CHECKED = "NOT CHECKED"


class Severity(enum.Enum):
    """How bad a finding is.

    MISREPRESENTATION means the article says something the source does not say.
    OMISSION means the article's statement is defensible but leaves out context a
    reader needs. An omission alone never makes a claim NOT_SUPPORTED, because
    "you did not mention the sample size" is not "you made it up".
    """

    MISREPRESENTATION = "misrepresentation"
    OMISSION = "omission"


# --- reason codes -----------------------------------------------------------------
# Deliberately three disjoint tuples. Membership decides which status a reason may
# carry, so a NOT_CHECKED reason can never be attached to a NOT_SUPPORTED verdict.

SUPPORTED_REASONS = (
    "SUPPORTED_BY_SOURCE",
)

NOT_SUPPORTED_REASONS = (
    "SPECIES_MISMATCH",          # source studied animals, article says people
    "IN_VITRO_AS_HUMAN",         # source studied cells in a dish, article says people
    "CAUSAL_FROM_OBSERVATIONAL",  # source measured association, article asserts cause
    "RISK_MAGNITUDE_OVERSTATED",  # article's relative effect is bigger than the source's
    "DIRECTION_CONTRADICTED",    # source found no effect or the opposite effect
    "NOT_IN_SOURCE",             # the source does not discuss this at all
)

NOT_CHECKED_REASONS = (
    "NO_CITATION",           # the article cites nothing for this claim
    "SOURCE_NOT_FOUND",      # the citation resolved to no record
    "FETCH_FAILED",          # network or server error reaching the source
    "NO_ABSTRACT",           # record exists but has no readable abstract (paywall etc.)
    "CLAIM_TOO_VAGUE",       # the claim has no distinctive terms to match on
    "MODEL_EMPTY_RESPONSE",  # the local model returned nothing, e.g. done_reason=length
    "MODEL_UNAVAILABLE",     # the model backend could not be reached
    "MODEL_UNCERTAIN",       # the model declined to label, or its quote did not verify
)

_ALL = SUPPORTED_REASONS + NOT_SUPPORTED_REASONS + NOT_CHECKED_REASONS
assert len(set(_ALL)) == len(_ALL), "reason codes must be unique across statuses"

REASONS_FOR_STATUS = {
    Status.SUPPORTED: set(SUPPORTED_REASONS),
    Status.NOT_SUPPORTED: set(NOT_SUPPORTED_REASONS),
    Status.NOT_CHECKED: set(NOT_CHECKED_REASONS),
}

# Human-readable one-liners. Used by the report and by the web page.
REASON_TEXT = {
    "SUPPORTED_BY_SOURCE": "the cited source says this",
    "SPECIES_MISMATCH": "the source studied animals and the article does not say so",
    "IN_VITRO_AS_HUMAN": "the source studied cells in culture and the article does not say so",
    "CAUSAL_FROM_OBSERVATIONAL": "the source reports an association and the article asserts cause",
    "RISK_MAGNITUDE_OVERSTATED": "the article's effect size is larger than the source's",
    "DIRECTION_CONTRADICTED": "the source reports no effect, or the opposite effect",
    "NOT_IN_SOURCE": "the cited source does not discuss this claim",
    "NO_CITATION": "the article cites no source for this claim",
    "SOURCE_NOT_FOUND": "the citation did not resolve to any record",
    "FETCH_FAILED": "the source could not be retrieved",
    "NO_ABSTRACT": "the record has no readable abstract",
    "CLAIM_TOO_VAGUE": "the claim is too vague to match against any source sentence",
    "MODEL_EMPTY_RESPONSE": "the local model returned an empty response",
    "MODEL_UNAVAILABLE": "the model backend was unreachable",
    "MODEL_UNCERTAIN": "the model would not commit to a label",
}

OMISSION_CODES = (
    "MISSING_ABSOLUTE_RISK",     # relative change quoted, absolute risk never given
    "UNDISCLOSED_SAMPLE_SIZE",   # small study, article never says how small
    "UNDISCLOSED_DURATION",      # short study, article never says how short
)

OMISSION_TEXT = {
    "MISSING_ABSOLUTE_RISK": "a relative risk change is quoted without the absolute risk",
    "UNDISCLOSED_SAMPLE_SIZE": "the article does not mention the study's sample size",
    "UNDISCLOSED_DURATION": "the article does not mention how long the study ran",
}


@dataclass(frozen=True)
class Finding:
    """One named problem with one claim.

    ``source_quote`` is verbatim text from the source. Every MISREPRESENTATION must
    carry one, so the report can always show the reader the sentence it is relying on.
    """

    code: str
    severity: Severity
    detail: str
    source_quote: str = ""
    article_quote: str = ""
    numbers: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.severity is Severity.MISREPRESENTATION:
            if self.code not in NOT_SUPPORTED_REASONS:
                raise ValueError(f"{self.code} is not a misrepresentation code")
            if not self.source_quote.strip():
                raise ValueError(
                    f"{self.code}: a misrepresentation must quote the source it relies on"
                )
        else:
            if self.code not in OMISSION_CODES:
                raise ValueError(f"{self.code} is not an omission code")


@dataclass(frozen=True)
class Verdict:
    """What the tool concluded about one claim, and why."""

    status: Status
    reason: str
    explanation: str
    confidence: float
    confidence_basis: str
    findings: tuple = ()
    source_quote: str = ""

    def __post_init__(self) -> None:
        allowed = REASONS_FOR_STATUS[self.status]
        if self.reason not in allowed:
            raise ValueError(
                f"reason {self.reason!r} is not valid for status {self.status.name}; "
                f"valid: {sorted(allowed)}"
            )
        if not self.explanation.strip():
            raise ValueError("every verdict needs an explanation")
        if not self.confidence_basis.strip():
            raise ValueError("every confidence number needs a stated basis")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")

        misreps = [f for f in self.findings if f.severity is Severity.MISREPRESENTATION]
        if self.status is Status.NOT_SUPPORTED:
            if not misreps:
                raise ValueError("NOT_SUPPORTED requires at least one misrepresentation")
            if self.reason not in {f.code for f in misreps}:
                raise ValueError("the reason must name one of the misrepresentations found")
        if self.status is Status.NOT_CHECKED:
            if misreps:
                raise ValueError(
                    "a NOT_CHECKED verdict may not carry a misrepresentation: "
                    "we did not check, so we accuse nobody"
                )
            if self.confidence != 0.0:
                raise ValueError("NOT_CHECKED must report confidence 0.0: nothing was checked")
        if self.status is Status.SUPPORTED and not self.source_quote.strip():
            raise ValueError("SUPPORTED requires the supporting quote from the source")

    def __bool__(self):  # pragma: no cover - the raise is the behaviour under test
        raise TypeError(
            "Verdict has three states and no truth value. Compare "
            "verdict.status against Status.SUPPORTED / NOT_SUPPORTED / NOT_CHECKED. "
            "Collapsing NOT CHECKED into NOT SUPPORTED is the bug this class exists "
            "to prevent."
        )

    @property
    def omissions(self) -> tuple:
        return tuple(f for f in self.findings if f.severity is Severity.OMISSION)

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "reason": self.reason,
            "reason_text": REASON_TEXT.get(self.reason, ""),
            "explanation": self.explanation,
            "confidence": round(self.confidence, 2),
            "confidence_basis": self.confidence_basis,
            "source_quote": self.source_quote,
            "findings": [
                {
                    "code": f.code,
                    "severity": f.severity.value,
                    "detail": f.detail,
                    "source_quote": f.source_quote,
                    "article_quote": f.article_quote,
                    "numbers": f.numbers,
                }
                for f in self.findings
            ],
        }


@dataclass(frozen=True)
class Summary:
    """Three separate counters. Never two."""

    supported: int
    not_supported: int
    not_checked: int
    omissions: int

    def __post_init__(self) -> None:
        for n in (self.supported, self.not_supported, self.not_checked, self.omissions):
            if n < 0:
                raise ValueError("counts cannot be negative")

    @property
    def total(self) -> int:
        return self.supported + self.not_supported + self.not_checked

    @classmethod
    def of(cls, verdicts: Iterable[Verdict]) -> "Summary":
        vs = list(verdicts)
        counts = {s: 0 for s in Status}
        omissions = 0
        for v in vs:
            counts[v.status] += 1
            omissions += len(v.omissions)
        s = cls(
            supported=counts[Status.SUPPORTED],
            not_supported=counts[Status.NOT_SUPPORTED],
            not_checked=counts[Status.NOT_CHECKED],
            omissions=omissions,
        )
        # If this ever fires, a status went missing somewhere in the pipeline.
        assert s.total == len(vs), f"{s.total} counted, {len(vs)} claims"
        return s

    def to_dict(self) -> dict:
        return {
            "claims": self.total,
            "supported": self.supported,
            "not_supported": self.not_supported,
            "not_checked": self.not_checked,
            "omissions": self.omissions,
        }


# Exit codes. Ordered by priority in cli.exit_code().
EXIT_CLEAN = 0
EXIT_NOT_SUPPORTED = 1
EXIT_NOT_CHECKED = 2
EXIT_TOOL_ERROR = 3
EXIT_OMISSIONS = 4


def exit_code(summary: Summary) -> int:
    """A misrepresentation outranks an unchecked claim, which outranks an omission.

    Deliberately not 'nonzero means bad'. Exit 2 says "there are claims I could not
    check", which is a different thing to tell a reader than exit 1.
    """
    if summary.not_supported:
        return EXIT_NOT_SUPPORTED
    if summary.not_checked:
        return EXIT_NOT_CHECKED
    if summary.omissions:
        return EXIT_OMISSIONS
    return EXIT_CLEAN
