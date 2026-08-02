"""Risk arithmetic.

"Doubles your risk" is a statement about a ratio. Whether it matters depends entirely on
the baseline, and when the source reports the baseline the useful number is exactly
computable. This module does that computation and nothing else. It has no opinion about
whether an article is good; it turns a phrase and a baseline into numbers a reader can act
on, and it refuses to produce a number when an input is missing.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

WORD_FACTORS = [
    (r"\bdoubl(?:e|es|ed|ing)\b", 2.0, "increase"),
    (r"\btripl(?:e|es|ed|ing)\b", 3.0, "increase"),
    (r"\bquadrupl(?:e|es|ed|ing)\b", 4.0, "increase"),
    (r"\bhal(?:f|ve|ves|ved|ving)\b", 0.5, "decrease"),
    (r"\btwice as likely\b", 2.0, "increase"),
    (r"\bthree times as likely\b", 3.0, "increase"),
]

_TIMES_RE = re.compile(
    r"\b(\d+(?:\.\d+)?)[- ](?:times|fold)\s*(?:more|higher|greater|increased)?", re.I
)
_PCT_UP_RE = re.compile(
    r"\b(?:by\s+)?(\d+(?:\.\d+)?)\s*(?:%|per ?cent)\s*"
    r"(?:more likely|higher|greater|increase|increased|rise|jump)"
    r"|(?:increas\w+|rais\w+|boost\w+|elevat\w+)[^.]{0,40}?\bby\s+(\d+(?:\.\d+)?)\s*(?:%|per ?cent)",
    re.I,
)
_PCT_DOWN_RE = re.compile(
    r"\b(?:by\s+)?(\d+(?:\.\d+)?)\s*(?:%|per ?cent)\s*"
    r"(?:less likely|lower|reduction|decrease|drop|fall)"
    r"|(?:reduc\w+|lower\w*|cut\w*|slash\w*|drop\w*)[^.]{0,40}?\bby\s+(\d+(?:\.\d+)?)\s*(?:%|per ?cent)",
    re.I,
)

# Signals that an article did give its reader an absolute risk somewhere.
ABSOLUTE_IN_ARTICLE_RE = re.compile(
    r"\b\d[\d,.]*\s*(?:in|out of|per)\s*[\d,]{2,}\b"        # 1 in 10,000
    r"|\bfrom\s+\d+(?:\.\d+)?\s*%\s*to\s+\d+(?:\.\d+)?\s*%"  # from 0.4% to 0.8%
    r"|\bpercentage points?\b"
    r"|\babsolute (?:risk|difference|terms)\b"
    r"|\bnumber needed to treat\b",
    re.I,
)


@dataclass(frozen=True)
class RelativeClaim:
    """A relative effect stated in article prose."""

    factor: float          # multiply baseline risk by this
    direction: str         # "increase" | "decrease"
    phrase: str            # the words it came from

    @property
    def magnitude(self) -> float:
        """How large the claimed change is, as a proportion of baseline."""
        return abs(self.factor - 1.0)

    def as_percent(self) -> str:
        pct = self.magnitude * 100.0
        word = "higher" if self.direction == "increase" else "lower"
        return f"{pct:.4g}% {word}"


def find_relative_claim(text: str) -> Optional[RelativeClaim]:
    """The first relative effect expressed in a sentence, or None."""
    for rx, factor, direction in WORD_FACTORS:
        m = re.search(rx, text, re.I)
        if m:
            return RelativeClaim(factor, direction, m.group(0))

    m = _PCT_DOWN_RE.search(text)
    if m:
        raw = m.group(1) or m.group(2)
        pct = float(raw)
        if 0 < pct <= 100:
            return RelativeClaim(1.0 - pct / 100.0, "decrease", m.group(0).strip())

    m = _PCT_UP_RE.search(text)
    if m:
        raw = m.group(1) or m.group(2)
        pct = float(raw)
        if pct > 0:
            return RelativeClaim(1.0 + pct / 100.0, "increase", m.group(0).strip())

    m = _TIMES_RE.search(text)
    if m:
        n = float(m.group(1))
        if n > 1:
            return RelativeClaim(n, "increase", m.group(0).strip())
    return None


def states_absolute_risk(text: str) -> bool:
    return bool(ABSOLUTE_IN_ARTICLE_RE.search(text))


@dataclass(frozen=True)
class AbsoluteProjection:
    """What a relative change means against a stated baseline."""

    baseline: float        # proportion 0..1
    projected: float
    unit: str
    difference_pp: float   # percentage points, signed
    people_per_10k: float  # signed change in events per 10,000
    nnt: Optional[float]   # people treated/exposed per one extra or avoided event

    def to_dict(self) -> dict:
        return {
            "baseline_pct": round(self.baseline * 100, 4),
            "projected_pct": round(self.projected * 100, 4),
            "unit": self.unit,
            "difference_pp": round(self.difference_pp, 4),
            "per_10000": round(self.people_per_10k, 2),
            "nnt": (round(self.nnt, 1) if self.nnt is not None else None),
        }


def project_absolute(baseline: float, factor: float, unit: str = "") -> AbsoluteProjection:
    """Apply a relative factor to a baseline risk.

    ``baseline`` is a proportion. Raises on nonsense input rather than returning a
    plausible-looking number, because every consumer of this result prints it to a reader
    as a fact about their own risk.
    """
    if not 0.0 < baseline < 1.0:
        raise ValueError(f"baseline risk must be a proportion strictly in (0,1), got {baseline}")
    if factor <= 0:
        raise ValueError(f"relative factor must be positive, got {factor}")
    projected = baseline * factor
    diff = projected - baseline
    nnt = (1.0 / abs(diff)) if abs(diff) > 1e-12 else None
    return AbsoluteProjection(
        baseline=baseline,
        projected=projected,
        unit=unit,
        difference_pp=diff * 100.0,
        people_per_10k=diff * 10000.0,
        nnt=nnt,
    )


def one_in(proportion: float) -> str:
    """Render a proportion as '1 in N', which is how people actually think about risk."""
    if proportion <= 0:
        raise ValueError("proportion must be positive")
    n = 1.0 / proportion
    if n >= 100:
        n = round(n / 10) * 10
    return f"1 in {n:,.0f}"


@dataclass(frozen=True)
class MagnitudeComparison:
    claimed: float
    source: float
    ratio: float           # claimed magnitude / source magnitude
    same_direction: bool


def compare_magnitude(claim: RelativeClaim, source_factor: float) -> MagnitudeComparison:
    """Compare a claimed relative effect with one the source actually reports."""
    claimed_mag = claim.magnitude
    source_mag = abs(source_factor - 1.0)
    claimed_dir = "increase" if claim.factor > 1 else "decrease"
    source_dir = "increase" if source_factor > 1 else "decrease"
    ratio = claimed_mag / source_mag if source_mag > 1e-9 else math.inf
    return MagnitudeComparison(
        claimed=claimed_mag,
        source=source_mag,
        ratio=ratio,
        same_direction=(claimed_dir == source_dir),
    )
