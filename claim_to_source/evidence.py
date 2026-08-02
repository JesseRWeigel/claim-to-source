"""Reading a source record: what was studied, in whom, for how long, and how big.

Everything here is deterministic text analysis over the title, the abstract and the
Europe PMC publication-type list. No model is involved, because these are the facts the
later checks do arithmetic on and a hallucinated sample size is worse than none.

Where a fact cannot be established the field is None. None means "not found in the
abstract", never zero and never a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .sources import SourceRecord

# --- subjects ---------------------------------------------------------------------
# Ordered most specific first. Each entry is (label, regex).

ANIMAL_PATTERNS = [
    ("mice", r"\bmice\b|\bmouse\b|\bmurine\b|\bC57BL\b"),
    ("rats", r"\brats?\b|\bSprague[- ]Dawley\b|\bWistar\b"),
    ("zebrafish", r"\bzebrafish\b|\bDanio rerio\b"),
    ("flies", r"\bDrosophila\b|\bfruit fl(?:y|ies)\b"),
    ("worms", r"\bCaenorhabditis elegans\b|\bC\. elegans\b"),
    ("yeast", r"\bSaccharomyces\b|\byeast\b"),
    ("dogs", r"\bdogs?\b|\bcanine\b|\bbeagles?\b"),
    ("pigs", r"\bpigs?\b|\bporcine\b|\bswine\b"),
    ("monkeys", r"\bmacaques?\b|\brhesus\b|\bnon-?human primates?\b"),
    ("rabbits", r"\brabbits?\b|\blagomorph\b"),
]

IN_VITRO_PATTERNS = [
    ("cell lines", r"\bcell lines?\b|\bMCF-?\d|\bHeLa\b|\bHEK ?293\b|\bBT-?549\b"
                   r"|\bHCC\d{2,4}\b|\bMDA-MB-\d+\b|\bA549\b|\bCaco-?2\b"),
    ("in vitro", r"\bin vitro\b|\bcell culture\b|\bcultured cells\b"),
    ("in silico", r"\bin silico\b|\bmolecular docking\b"),
]

# Words that mean the study had human participants, as participants and not as an aside.
HUMAN_SUBJECT_PATTERNS = [
    ("participants", r"\bparticipants?\b"),
    ("patients", r"\bpatients?\b"),
    ("volunteers", r"\bvolunteers?\b"),
    ("adults", r"\badults?\b|\bmen\b|\bwomen\b|\bpersons\b|\bindividuals\b"),
    ("subjects", r"\bhuman subjects?\b|\bsubjects were\b"),
    ("children", r"\bchildren\b|\binfants\b|\badolescents\b"),
    ("randomly assigned", r"\brandomly assigned \d|\brandomi[sz]ed \d"),
]

# --- design -----------------------------------------------------------------------

RCT_TEXT = r"\brandomi[sz]ed\b|\brandomly assigned\b|\bplacebo-controlled\b|\bdouble-blind\b|\bcrossover trial\b"
OBSERVATIONAL_TEXT = (
    r"\bcohort\b|\bprospective study\b|\bobservational\b|\bcross-sectional\b"
    r"|\bcase-control\b|\bassociation (?:of|between)\b|\bwere associated with\b"
    r"|\bwas associated with\b|\bself-reported\b|\bfood frequency questionnaire\b"
)
REVIEW_TEXT = r"\bsystematic review\b|\bmeta-analys[ei]s\b|\bnarrative review\b"

# --- numbers ----------------------------------------------------------------------

NUMBER_WORDS = {
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
}

SUBJECT_NOUNS = (
    r"(?:participants?|patients?|adults?|men|women|persons?|subjects?|volunteers?|"
    r"children|individuals|sprinters?|athletes?|smokers?|runners?)"
)

_N_EQ_RE = re.compile(r"\b[nN]\s*=\s*([\d,]{1,12})")
# "person-years" is a unit of exposure and not a count of people. Matching it gave the
# coffee cohort a sample size of 5,148,760, which is five million years of follow-up
# rather than five million participants.
_NOT_PERSON_YEARS = r"(?!\s*(?:person|patient)[- ]years)"
_NUM_NOUN_RE = re.compile(
    r"\b([\d,]{2,12})" + _NOT_PERSON_YEARS + r"\s+(?:\w+\s+){0,2}?" + SUBJECT_NOUNS, re.I
)
_WORD_NOUN_RE = re.compile(
    r"\b(" + "|".join(NUMBER_WORDS) + r")\s+(?:\w+\s+){0,2}?" + SUBJECT_NOUNS, re.I
)

# Durations must be framed as a study duration. A bare "N years" also matches "50 to 71
# years of age" and "24.3 +/- 4.8 years", which turned a 150-minute crossover trial into
# a 4.8-year one.
_UNITS = r"(years?|months?|weeks?|days?|hours?|min(?:ute)?s?)"
_DURATION_PATTERNS = [
    re.compile(r"(?:median|mean|average)?\s*follow-?up\s*(?:period\s*)?(?:of|was|:)?\s*"
               r"(\d+(?:\.\d+)?)\s*" + _UNITS, re.I),
    re.compile(r"\b(?:for|over|during|lasting|throughout)\s+(\d+(?:\.\d+)?)\s*" + _UNITS
               + r"\b(?!\s*of age)", re.I),
    re.compile(r"\b(\d+(?:\.\d+)?)[- ]" + _UNITS
               + r"[- ](?:trial|study|intervention|period|program|programme|follow-?up)", re.I),
    re.compile(r"\bat\s+(\d+(?:\.\d+)?)\s*" + _UNITS + r"\s+(?:after|post|following)", re.I),
]

# HR/RR/OR only in uppercase, because "4 or 5 cups per day" is not an odds ratio. That
# false positive assigned the coffee cohort an odds ratio of 0.88.
_RATIO_RE = re.compile(
    r"(?:(?i:hazard ratio|risk ratio|relative risk|odds ratio|incidence rate ratio)|"
    r"\b(?:HR|RR|OR|aHR)\b)"
    r"[^.;]{0,60}?[,:=  ]\s*(\d+\.\d+)"
)

# "1.65% per year vs. 2.19% per year", "12% versus 24%"
_PCT_VS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*%([^.;]{0,25}?)\s*(?:vs\.?|versus|compared with|compared to)\s*"
    r"(\d+(?:\.\d+)?)\s*%",
    re.I,
)
# "1 in 10,000", "2 per 10,000", "3.4 per 100,000 person-years"
_PER_N_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:in|per)\s*([\d,]{3,12})(\s*person-years)?", re.I
)
_ABS_WORDS_RE = re.compile(
    r"\babsolute risk\b|\babsolute difference\b|\brisk difference\b|\bnumber needed to treat\b",
    re.I,
)


def _find_all(text: str, patterns) -> list:
    out = []
    for label, rx in patterns:
        if re.search(rx, text, re.I):
            out.append(label)
    return out


def _to_int(token: str) -> Optional[int]:
    token = token.strip().lower()
    if token in NUMBER_WORDS:
        return NUMBER_WORDS[token]
    try:
        return int(token.replace(",", ""))
    except ValueError:
        return None


def sentences(text: str) -> list:
    """Split into sentences without breaking on decimals or common abbreviations."""
    protected = text
    for abbr in ("vs.", "e.g.", "i.e.", "approx.", "Dr.", "et al.", "No.", "Fig."):
        protected = protected.replace(abbr, abbr.replace(".", "․"))
    protected = re.sub(r"(\d)\.(\d)", r"\1․\2", protected)
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(])|\n+", protected)
    return [p.replace("․", ".").strip() for p in parts if p.strip()]


def quote_for(text: str, pattern: str) -> str:
    """The first sentence matching ``pattern``, so a finding can always cite the source."""
    for s in sentences(text):
        if re.search(pattern, s, re.I):
            return s
    return ""


@dataclass(frozen=True)
class RatioEffect:
    label: str
    value: float
    quote: str


@dataclass(frozen=True)
class AbsoluteRate:
    """A pair of absolute event rates found verbatim in the abstract."""

    treated: float        # proportion, 0..1
    control: float        # proportion, 0..1
    unit: str             # e.g. "per year", "" for plain risk
    quote: str


@dataclass(frozen=True)
class SourceProfile:
    """Everything the checks are allowed to rely on about a source."""

    record: SourceRecord
    animals: tuple = ()
    in_vitro: tuple = ()
    human_markers: tuple = ()
    design: str = "unclear"          # rct | observational | review | lab | unclear
    design_quote: str = ""
    sample_size: Optional[int] = None
    sample_quote: str = ""
    duration_value: Optional[float] = None
    duration_unit: str = ""
    duration_quote: str = ""
    ratios: tuple = ()
    absolute_rates: tuple = ()
    reports_absolute: bool = False
    null_result: bool = False
    null_quote: str = ""
    # Every sentence that reports a null finding, not only the first. An abstract can
    # report a null result for one arm and a positive result for another, and picking the
    # first one made the tool accuse an NIH press release of contradicting its own source
    # when the null sentence was about the arm the release never mentioned.
    null_quotes: tuple = ()
    notes: tuple = field(default_factory=tuple)

    @property
    def is_human(self) -> bool:
        return bool(self.human_markers)

    @property
    def is_animal_only(self) -> bool:
        return bool(self.animals) and not self.human_markers

    @property
    def is_in_vitro_only(self) -> bool:
        return bool(self.in_vitro) and not self.human_markers and not self.animals

    def species_phrase(self) -> str:
        if self.in_vitro and not self.animals:
            return " and ".join(self.in_vitro)
        return " and ".join(self.animals) if self.animals else "humans"

    def to_dict(self) -> dict:
        return {
            "pmid": self.record.pmid,
            "title": self.record.title,
            "journal": self.record.journal,
            "year": self.record.year,
            "url": self.record.url,
            "design": self.design,
            "animals": list(self.animals),
            "in_vitro": list(self.in_vitro),
            "human": self.is_human,
            "sample_size": self.sample_size,
            "duration": (
                f"{self.duration_value:g} {self.duration_unit}"
                if self.duration_value is not None
                else None
            ),
            "ratios": [{"label": r.label, "value": r.value} for r in self.ratios],
            "absolute_rates": [
                {"treated": a.treated, "control": a.control, "unit": a.unit}
                for a in self.absolute_rates
            ],
            "reports_absolute": self.reports_absolute,
            "null_result": self.null_result,
        }


NULL_RESULT_RE = re.compile(
    r"\b(?:did not (?:affect|improve|enhance|reduce|change|differ)|fail(?:s|ed)? to "
    r"(?:improve|show|affect|reduce)|no (?:significant )?(?:effect|difference|benefit|"
    r"association|improvement)|was not (?:associated|significant)|were not "
    r"(?:significantly )?different)\b",
    re.I,
)


def profile_source(record: SourceRecord) -> SourceProfile:
    text = record.text
    pub_types = tuple(t.lower() for t in record.pub_types)

    animals = tuple(_find_all(text, ANIMAL_PATTERNS))
    in_vitro = tuple(_find_all(text, IN_VITRO_PATTERNS))
    human = tuple(_find_all(text, HUMAN_SUBJECT_PATTERNS))

    # Publication type is metadata rather than prose and is trusted over regexes.
    if "randomized controlled trial" in pub_types or "clinical trial" in pub_types:
        design, dq = "rct", "publication type: Randomized Controlled Trial"
        if not human:
            human = ("randomised participants (publication type)",)
    elif re.search(REVIEW_TEXT, text, re.I):
        design, dq = "review", quote_for(text, REVIEW_TEXT)
    elif re.search(RCT_TEXT, text, re.I) and human:
        design, dq = "rct", quote_for(text, RCT_TEXT)
    elif in_vitro and not human:
        design, dq = "lab", quote_for(text, "|".join(p[1] for p in IN_VITRO_PATTERNS))
    elif animals and not human:
        design, dq = "lab", quote_for(text, "|".join(p[1] for p in ANIMAL_PATTERNS))
    elif re.search(OBSERVATIONAL_TEXT, text, re.I):
        design, dq = "observational", quote_for(text, OBSERVATIONAL_TEXT)
    else:
        design, dq = "unclear", ""

    # sample size: the largest credible participant count in the abstract
    candidates = []
    for m in _N_EQ_RE.finditer(text):
        v = _to_int(m.group(1))
        if v:
            candidates.append((v, m.group(0)))
    for m in _NUM_NOUN_RE.finditer(text):
        v = _to_int(m.group(1))
        if v:
            candidates.append((v, m.group(0)))
    for m in _WORD_NOUN_RE.finditer(text):
        v = _to_int(m.group(1))
        if v:
            candidates.append((v, m.group(0)))
    sample_size, sample_quote = (None, "")
    if candidates:
        # Several cohorts are reported as two numbers ("229,119 men and 173,141 women").
        # Summing arbitrary numbers would be a guess, so report the largest single one
        # and say so, rather than inventing a total.
        sample_size, snippet = max(candidates, key=lambda c: c[0])
        sample_quote = quote_for(text, re.escape(snippet)) or snippet

    duration_value, duration_unit, duration_quote = (None, "", "")
    for rx in _DURATION_PATTERNS:
        m = rx.search(text)
        if m:
            duration_value = float(m.group(1))
            unit = m.group(2).lower().rstrip("s")
            duration_unit = ("minutes" if unit in ("min", "minute") else unit + "s")
            duration_quote = quote_for(text, re.escape(m.group(0))) or m.group(0)
            break

    ratios = []
    # Abstracts often give one label and then a list: "hazard ratios ... were as follows:
    # 0.99 (95% CI, 0.95 to 1.04) ..., 0.94 ..., 0.90 ...". Capturing only the first
    # estimate makes the tool compare an article against a number the source did not
    # emphasise, so every "N.NN (95% CI" in a sentence that names a ratio is collected.
    for sent in sentences(text):
        if not _RATIO_RE.search(sent):
            continue
        label_m = re.search(
            r"(?i:hazard ratios?|risk ratios?|relative risks?|odds ratios?|"
            r"incidence rate ratios?)|\b(?:HR|RR|OR|aHR)\b",
            sent,
        )
        label = (label_m.group(0).lower() if label_m else "ratio")
        for cm in re.finditer(r"(\d+\.\d{1,3})\s*\((?:95\s*%|95% confidence)", sent):
            v = float(cm.group(1))
            if 0.01 <= v <= 100:
                ratios.append(RatioEffect(label, v, sent))
    for m in _RATIO_RE.finditer(text):
        try:
            value = float(m.group(1))
        except ValueError:
            continue
        if 0.01 <= value <= 100:
            label = re.sub(r"[^A-Za-z ]", " ", m.group(0)).split(",")[0].strip().lower()
            label = re.sub(r"\s+", " ", label)[:40] or "ratio"
            ratios.append(
                RatioEffect(label, value, quote_for(text, re.escape(m.group(0))) or m.group(0))
            )

    seen_r = set()
    deduped = []
    for r in ratios:
        if (r.label, r.value) in seen_r:
            continue
        seen_r.add((r.label, r.value))
        deduped.append(r)
    ratios = deduped

    absolutes = []
    for m in _PCT_VS_RE.finditer(text):
        a, mid, b = float(m.group(1)) / 100.0, m.group(2), float(m.group(3)) / 100.0
        unit = "per year" if "year" in mid.lower() else ""
        absolutes.append(AbsoluteRate(a, b, unit, quote_for(text, re.escape(m.group(0))) or m.group(0)))
    reports_absolute = bool(absolutes) or bool(_ABS_WORDS_RE.search(text)) or bool(
        _PER_N_RE.search(text)
    )

    null_qs = tuple(
        sent for sent in sentences(text) if NULL_RESULT_RE.search(sent)
    )
    null_q = null_qs[0] if null_qs else ""

    return SourceProfile(
        record=record,
        animals=animals,
        in_vitro=in_vitro,
        human_markers=human,
        design=design,
        design_quote=dq,
        sample_size=sample_size,
        sample_quote=sample_quote,
        duration_value=duration_value,
        duration_unit=duration_unit,
        duration_quote=duration_quote,
        ratios=tuple(ratios),
        absolute_rates=tuple(absolutes),
        reports_absolute=reports_absolute,
        null_result=bool(null_q),
        null_quote=null_q,
        null_quotes=null_qs,
    )
