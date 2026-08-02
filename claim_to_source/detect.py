"""The named failure modes.

Each detector answers one specific, nameable question, and returns either a Finding with
the source sentence it relied on, or nothing. There is no general "quality score", because
a score cannot be argued with and a named finding can.

Every detector is written so that it can only fire when it has the evidence in hand. If the
abstract does not say how many people were in the study, the sample-size detector returns
nothing at all: it never reports "sample size not disclosed" on the strength of not having
looked.
"""

from __future__ import annotations

import re
from typing import List, Optional

from .claims import Claim
from .entail import anchor_terms, content_terms
from .evidence import SourceProfile
from .numbers import (
    compare_magnitude,
    find_relative_claim,
    one_in,
    project_absolute,
    states_absolute_risk,
)
from .verdict import Finding, Severity

# How much bigger than the source's own effect a claimed effect must be before the tool
# is willing to call it overstated. 1.5 leaves room for rounding and for a claim that
# quotes a subgroup, and still catches "halves" reported from a hazard ratio of 0.75.
OVERSTATEMENT_RATIO = 1.5

# A study this small, or this short, is a fact the reader needs. Above these thresholds
# the omission is not worth a line in the report.
SMALL_SAMPLE = 100
SHORT_DURATION_DAYS = 90.0

_UNIT_DAYS = {"minutes": 1 / 1440, "hours": 1 / 24, "days": 1.0, "weeks": 7.0,
              "months": 30.44, "years": 365.25}

ANIMAL_WORDS_RE = re.compile(
    r"\bmice\b|\bmouse\b|\bmurine\b|\brats?\b|\brodents?\b|\banimals?\b|\bzebrafish\b"
    r"|\bflies\b|\bworms\b|\byeast\b|\bdogs?\b|\bpigs?\b|\bmonkeys?\b|\bprimates?\b"
    r"|\brabbits?\b|\bin animals\b",
    re.I,
)
LAB_WORDS_RE = re.compile(
    r"\bin vitro\b|\bcells? in (?:a )?(?:dish|culture)\b|\bpetri\b|\bcell lines?\b"
    r"|\btest tube\b|\bin the lab(?:oratory)?\b|\bcultured\b|\blab dish\b",
    re.I,
)

NUMBER_WORDS_OUT = {
    6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
    13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
    18: "eighteen", 19: "nineteen", 20: "twenty", 30: "thirty", 40: "forty", 50: "fifty",
}


def article_mentions_number(article_text: str, n: int) -> bool:
    forms = {str(n), f"{n:,}"}
    if n in NUMBER_WORDS_OUT:
        forms.add(NUMBER_WORDS_OUT[n])
    low = article_text.lower()
    return any(re.search(r"\b" + re.escape(f.lower()) + r"\b", low) for f in forms)


def article_mentions_duration(article_text: str, value: float, unit: str) -> bool:
    if not unit:
        return False
    stem = unit.rstrip("s")
    num = f"{value:g}"
    pattern = re.escape(num) + r"[\s-]*" + re.escape(stem) + r"s?\b"
    if re.search(pattern, article_text, re.I):
        return True
    if float(value).is_integer() and int(value) in NUMBER_WORDS_OUT:
        word = NUMBER_WORDS_OUT[int(value)]
        if re.search(r"\b" + word + r"[\s-]*" + re.escape(stem) + r"s?\b", article_text, re.I):
            return True
    return False


def _duration_days(profile: SourceProfile) -> Optional[float]:
    if profile.duration_value is None:
        return None
    return profile.duration_value * _UNIT_DAYS.get(profile.duration_unit, 0.0)


# --- detectors ---------------------------------------------------------------------


def detect_species(claim: Claim, context: str, profile: SourceProfile) -> Optional[Finding]:
    """Animal study reported as a human result."""
    if not profile.is_animal_only:
        return None
    if ANIMAL_WORDS_RE.search(context):
        return None          # the article said so, which is all we asked
    quote = profile.design_quote or profile.record.title
    if not quote:
        return None
    species = ", ".join(profile.animals[:-1]) + (
        " and " + profile.animals[-1] if len(profile.animals) > 1 else profile.animals[0]
    )
    return Finding(
        code="SPECIES_MISMATCH",
        severity=Severity.MISREPRESENTATION,
        detail=(
            f"the cited study was done in {species}; neither this sentence nor its "
            f"paragraph says so, so a reader takes it as a finding about people"
        ),
        source_quote=quote,
        article_quote=claim.text,
        numbers={"species": list(profile.animals)},
    )


def detect_in_vitro(claim: Claim, context: str, profile: SourceProfile) -> Optional[Finding]:
    """Cells in a dish reported as a human result."""
    if not profile.is_in_vitro_only:
        return None
    if LAB_WORDS_RE.search(context):
        return None
    quote = profile.design_quote or profile.record.title
    if not quote:
        return None
    return Finding(
        code="IN_VITRO_AS_HUMAN",
        severity=Severity.MISREPRESENTATION,
        detail=(
            "the cited study treated cells in culture, not people or animals; the "
            "article does not say so"
        ),
        source_quote=quote,
        article_quote=claim.text,
        numbers={"models": list(profile.in_vitro)},
    )


def detect_causal_overreach(
    claim: Claim, context: str, profile: SourceProfile
) -> Optional[Finding]:
    """An association reported as cause and effect."""
    if profile.design != "observational":
        return None
    if not claim.causal or claim.hedged or claim.negated or claim.associational:
        return None
    quote = profile.design_quote or profile.record.title
    if not quote:
        return None
    return Finding(
        code="CAUSAL_FROM_OBSERVATIONAL",
        severity=Severity.MISREPRESENTATION,
        detail=(
            "the source is observational and reports an association; this sentence "
            "states it as cause and effect, with no hedge"
        ),
        source_quote=quote,
        article_quote=claim.text,
        numbers={"design": profile.design},
    )


def detect_contradiction(
    claim: Claim, context: str, profile: SourceProfile
) -> Optional[Finding]:
    """The source found nothing, the article says it found something.

    The null sentence has to be about the same thing as the claim. Measured on a real NIH
    press release: the DPPOS abstract says "There was no difference between participants in
    the metformin and placebo groups", and the release's claim was about the lifestyle arm.
    Firing on any null sentence anywhere in the abstract accused a faithful press release of
    contradicting its own source. So the null sentence must share a distinctive term with
    the claim, and among several null sentences the best-overlapping one is used.
    """
    if not profile.null_result or not profile.null_quotes:
        return None
    if claim.negated or claim.associational:
        return None
    if not claim.causal:
        return None

    claim_anchors = anchor_terms(claim.text)
    best_quote, best_shared = "", set()
    for sent in profile.null_quotes:
        shared = claim_anchors & content_terms(sent)
        if len(shared) > len(best_shared):
            best_quote, best_shared = sent, shared
    if not best_shared:
        return None
    rel = find_relative_claim(claim.text)
    direction = "an effect" if rel is None else f"an effect of {rel.as_percent()}"
    return Finding(
        code="DIRECTION_CONTRADICTED",
        severity=Severity.MISREPRESENTATION,
        detail=(
            f"the article asserts {direction}; the cited study reports that it did not "
            f"find one"
        ),
        source_quote=best_quote,
        article_quote=claim.text,
        numbers={"shared_terms": sorted(best_shared)},
    )


def detect_overstated_magnitude(
    claim: Claim, context: str, profile: SourceProfile
) -> Optional[Finding]:
    """The article's number is bigger than the source's number."""
    rel = find_relative_claim(claim.text)
    if rel is None or not profile.ratios:
        return None
    same_dir = [
        r for r in profile.ratios
        if (r.value > 1) == (rel.factor > 1) and abs(r.value - 1.0) > 1e-6
    ]
    if not same_dir:
        return None
    # Compare against the source's own most extreme same-direction estimate, which is the
    # reading most favourable to the article. Accusing on the weakest one would be unfair.
    best = max(same_dir, key=lambda r: abs(r.value - 1.0))
    cmp = compare_magnitude(rel, best.value)
    if cmp.ratio <= OVERSTATEMENT_RATIO:
        return None
    return Finding(
        code="RISK_MAGNITUDE_OVERSTATED",
        severity=Severity.MISREPRESENTATION,
        detail=(
            f"the article says {rel.as_percent()} ('{rel.phrase}'); the largest "
            f"same-direction estimate in the source is {best.label} {best.value:g}, "
            f"which is {abs(best.value - 1) * 100:.4g}%. That is "
            f"{cmp.ratio:.2f}x smaller than the article's figure"
        ),
        source_quote=best.quote,
        article_quote=claim.text,
        numbers={
            "claimed_change": round(cmp.claimed, 4),
            "source_change": round(cmp.source, 4),
            "overstatement_factor": round(cmp.ratio, 2),
            "source_ratio": best.value,
            "source_ratio_label": best.label,
        },
    )


def detect_missing_absolute_risk(
    claim: Claim, context: str, article_text: str, profile: SourceProfile
) -> Optional[Finding]:
    """A relative change with no absolute risk anywhere in the article.

    This is the one check that is exactly computable, so it does the computation and puts
    the answer in the report rather than telling the reader to go and find it.
    """
    rel = find_relative_claim(claim.text)
    if rel is None or not profile.absolute_rates:
        return None
    if states_absolute_risk(article_text):
        return None
    rate = profile.absolute_rates[0]
    baseline = max(rate.treated, rate.control) if rel.direction == "decrease" else min(
        rate.treated, rate.control
    )
    try:
        proj = project_absolute(baseline, rel.factor, rate.unit)
    except ValueError:
        return None
    unit = f" {rate.unit}" if rate.unit else ""
    per10k = abs(proj.people_per_10k)
    verb = "fewer" if proj.difference_pp < 0 else "more"
    # What the source itself measured, in the same units, so the reader can compare the
    # article's implied number with the study's own.
    source_diff = abs(rate.treated - rate.control) * 100.0
    source_line = (
        f" The source's own figures are {rate.control * 100:.4g}% and "
        f"{rate.treated * 100:.4g}%{unit}, a difference of {source_diff:.4g} percentage "
        f"points"
        + (f" or one event per {1 / abs(rate.treated - rate.control):,.0f} people"
           if abs(rate.treated - rate.control) > 1e-12 else "")
        + "."
    )
    return Finding(
        code="MISSING_ABSOLUTE_RISK",
        severity=Severity.OMISSION,
        detail=(
            f"the article gives only the relative change ({rel.as_percent()}). The source "
            f"reports a baseline of {baseline * 100:.4g}%{unit} ({one_in(baseline)}). "
            f"Applied to that baseline the claim means {proj.projected * 100:.4g}%{unit}, "
            f"a change of {abs(proj.difference_pp):.4g} percentage points, or about "
            f"{per10k:.0f} {verb} people per 10,000"
            + (f", one per {proj.nnt:,.0f} people" if proj.nnt else "")
            + "." + source_line
        ),
        source_quote=rate.quote,
        article_quote=claim.text,
        numbers={
            "relative_factor": rel.factor,
            **proj.to_dict(),
            "baseline_one_in": one_in(baseline),
            "source_treated_pct": round(rate.treated * 100, 4),
            "source_control_pct": round(rate.control * 100, 4),
            "source_difference_pp": round(source_diff, 4),
        },
    )


def detect_undisclosed_sample(
    claim: Claim, article_text: str, profile: SourceProfile
) -> Optional[Finding]:
    if profile.sample_size is None or profile.sample_size > SMALL_SAMPLE:
        return None
    if article_mentions_number(article_text, profile.sample_size):
        return None
    return Finding(
        code="UNDISCLOSED_SAMPLE_SIZE",
        severity=Severity.OMISSION,
        detail=(
            f"the study had {profile.sample_size} participants and the article never says so"
        ),
        source_quote=profile.sample_quote,
        article_quote=claim.text,
        numbers={"sample_size": profile.sample_size},
    )


def detect_undisclosed_duration(
    claim: Claim, article_text: str, profile: SourceProfile
) -> Optional[Finding]:
    days = _duration_days(profile)
    if days is None or days > SHORT_DURATION_DAYS:
        return None
    if article_mentions_duration(article_text, profile.duration_value, profile.duration_unit):
        return None
    return Finding(
        code="UNDISCLOSED_DURATION",
        severity=Severity.OMISSION,
        detail=(
            f"the study ran for {profile.duration_value:g} {profile.duration_unit} and the "
            f"article never says so"
        ),
        source_quote=profile.duration_quote,
        article_quote=claim.text,
        numbers={"duration_value": profile.duration_value,
                 "duration_unit": profile.duration_unit},
    )


def run_all(
    claim: Claim, context: str, article_text: str, profile: SourceProfile
) -> List[Finding]:
    """Every detector, in report order. Misrepresentations first."""
    out = []
    for fn in (detect_species, detect_in_vitro, detect_causal_overreach,
               detect_contradiction, detect_overstated_magnitude):
        f = fn(claim, context, profile)
        if f is not None:
            out.append(f)
    for f in (
        detect_missing_absolute_risk(claim, context, article_text, profile),
        detect_undisclosed_sample(claim, article_text, profile),
        detect_undisclosed_duration(claim, article_text, profile),
    ):
        if f is not None:
            out.append(f)
    return out
