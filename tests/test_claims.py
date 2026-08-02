"""Claim extraction and, more importantly, citation attachment."""

import unittest

from claim_to_source.article import parse_html, parse_text
from claim_to_source.claims import extract, looks_like_claim

HTML = """<!doctype html><html><head><title>T</title></head><body>
<h1>Coffee cuts your risk of death</h1>
<p>Drinking coffee lowers mortality, a study found
(<a href="https://pubmed.ncbi.nlm.nih.gov/22591295/">Freedman 2012</a>).</p>
<p>The same team reported that coffee also lowers the risk of stroke.</p>
<p>Nobody knows the right dose.</p>
</body></html>"""


class TestLooksLikeClaim(unittest.TestCase):
    def test_positives(self):
        for s in ["Coffee lowers your risk of death.",
                  "Vitamin D is linked to lower rates of depression.",
                  "Beetroot juice improves sprint performance in athletes."]:
            self.assertTrue(looks_like_claim(s), s)

    def test_negative_control_non_claims(self):
        for s in ["Does coffee cut your risk of death?",     # a question
                  "The researchers enrolled 9361 adults.",   # method, not claim
                  "Coffee is a beverage.",                   # no predicate
                  "Shares rose 12% on the news.",            # no health term
                  "Read more."]:                             # too short
            self.assertFalse(looks_like_claim(s), s)


class TestExtraction(unittest.TestCase):
    def setUp(self):
        self.claims = extract(parse_html(HTML))

    def test_the_headline_and_the_body_claim_are_both_found(self):
        texts = [c.text for c in self.claims]
        self.assertTrue(any("Coffee cuts your risk" in t for t in texts))
        self.assertTrue(any("Drinking coffee lowers mortality" in t for t in texts))

    def test_the_non_claim_paragraph_is_not_extracted(self):
        self.assertFalse(any("right dose" in c.text for c in self.claims))

    def test_the_headline_inherits_the_body_citation_when_there_is_only_one(self):
        head = [c for c in self.claims if c.tag == "h1"][0]
        self.assertIsNotNone(head.citation)
        self.assertEqual(head.citation.value, "22591295")

    def test_a_back_reference_inherits_the_previous_citation(self):
        same = [c for c in self.claims if "The same team" in c.text]
        self.assertTrue(same)
        self.assertIsNotNone(same[0].citation)
        self.assertEqual(same[0].citation.value, "22591295")

    def test_negative_control_two_sources_means_the_headline_inherits_nothing(self):
        html = HTML.replace(
            "<p>Nobody knows the right dose.</p>",
            '<p>Another paper disagrees '
            '(<a href="https://pubmed.ncbi.nlm.nih.gov/26551272/">SPRINT</a>).</p>',
        )
        head = [c for c in extract(parse_html(html)) if c.tag == "h1"][0]
        self.assertIsNone(head.citation)

    def test_negative_control_a_claim_with_no_citation_anywhere_gets_none(self):
        art = parse_text("Title\n\nMagnesium improves sleep quality within a week.")
        claims = extract(art)
        self.assertEqual(len(claims), 1)
        self.assertIsNone(claims[0].citation)


class TestClassification(unittest.TestCase):
    def _one(self, sentence):
        return extract(parse_text(f"T\n\n{sentence}"))[0]

    def test_causal_vs_associational(self):
        self.assertTrue(self._one("Coffee lowers your risk of death.").causal)
        c = self._one("Coffee was associated with a lower risk of death.")
        self.assertTrue(c.associational)
        self.assertFalse(c.causal)

    def test_hedges(self):
        self.assertTrue(self._one("Coffee may lower your risk of death.").hedged)
        self.assertFalse(self._one("Coffee lowers your risk of death.").hedged)

    def test_negation(self):
        self.assertTrue(self._one("Beetroot juice did not improve sprint performance.").negated)
        self.assertFalse(self._one("Beetroot juice improved sprint performance.").negated)


if __name__ == "__main__":
    unittest.main()
