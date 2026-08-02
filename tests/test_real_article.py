"""A real published article, kept because it found a defect the written fixtures missed.

See fixtures/real/PROVENANCE.md. Everything here runs offline against the committed cache.
"""

import pathlib
import unittest

from claim_to_source.article import load
from claim_to_source.check import check_article
from claim_to_source.claims import looks_like_claim
from claim_to_source.detect import detect_contradiction
from claim_to_source.evidence import profile_source
from claim_to_source.sources import CachedSourceStore, Citation, RefusingFetcher
from claim_to_source.verdict import Status

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "fixtures" / "real" / "nih-prediabetes-multimorbidity.html"
DOI = "10.1001/jama.2026.8492"


def store():
    return CachedSourceStore(ROOT / "fixtures" / "cache" / "europepmc", RefusingFetcher())


class TestRealArticle(unittest.TestCase):
    def setUp(self):
        self.report = check_article(load(PAGE), store())
        self.profile = profile_source(store().lookup(Citation("doi", DOI)).record)

    def test_the_release_is_not_accused_of_contradicting_its_own_source(self):
        for r in self.report.results:
            self.assertNotEqual(
                r.verdict.reason, "DIRECTION_CONTRADICTED",
                f"false positive on a faithful press release: {r.claim.text[:80]}",
            )

    def test_the_lifestyle_claim_is_supported(self):
        hits = [r for r in self.report.results
                if "lifestyle intervention lowered risk" in r.claim.text]
        self.assertTrue(hits, "the headline claim was not extracted")
        self.assertEqual(hits[0].verdict.status, Status.SUPPORTED)

    def test_negative_control_the_null_sentence_really_is_in_that_abstract(self):
        # Without this, the test above would also pass if null-result detection were
        # simply broken, which is the failure it was written to rule out.
        self.assertTrue(self.profile.null_result)
        joined = " ".join(self.profile.null_quotes)
        self.assertIn("no difference between participants in the metformin", joined)

    def test_negative_control_the_detector_still_fires_on_a_matching_claim(self):
        # Same source, same null sentence, but a claim that IS about the metformin arm.
        claims = [r.claim for r in self.report.results if r.claim.causal]
        self.assertTrue(claims)
        template = claims[0]
        metformin = type(template)(
            id="x", text="Metformin lowered the risk of multimorbidity in these participants.",
            paragraph_index=0, tag="p", start=0, end=0,
            citation=template.citation, causal=True, associational=False,
            hedged=False, negated=False,
        )
        finding = detect_contradiction(metformin, metformin.text, self.profile)
        self.assertIsNotNone(finding, "the detector no longer fires on a matching claim")
        self.assertEqual(finding.code, "DIRECTION_CONTRADICTED")
        self.assertIn("metformin", finding.source_quote.lower())

    def test_boilerplate_is_not_treated_as_a_health_claim(self):
        self.assertFalse(looks_like_claim(
            "About the National Institute on Aging (NIA): NIA seeks to understand the "
            "nature of aging and diseases and conditions associated with growing older."
        ))
        # and the filter must not swallow a real claim that happens to start similarly
        self.assertTrue(looks_like_claim(
            "About half of participants in the lifestyle group lowered their risk of diabetes."
        ))

    def test_most_claims_in_a_real_release_are_not_checkable_and_that_is_reported(self):
        # A press release puts its reference at the foot, not beside each sentence. The
        # honest result is a pile of NOT CHECKED, not a pile of accusations.
        s = self.report.summary
        self.assertEqual(s.not_supported, 0)
        self.assertGreaterEqual(s.not_checked, 5)
        self.assertEqual(s.supported + s.not_supported + s.not_checked, s.total)


if __name__ == "__main__":
    unittest.main()
