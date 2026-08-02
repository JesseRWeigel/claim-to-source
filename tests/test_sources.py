"""Citation parsing, cache-first lookup, and the four resolution outcomes."""

import json
import pathlib
import tempfile
import unittest

from claim_to_source.sources import (
    CachedSourceStore, Citation, RefusingFetcher, clean_abstract, parse_citation,
)

CACHE = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "cache" / "europepmc"


class TestCitationParsing(unittest.TestCase):
    def test_urls_and_text(self):
        cases = {
            "https://pubmed.ncbi.nlm.nih.gov/26551272/": ("pmid", "26551272"),
            "https://europepmc.org/article/MED/22591295": ("pmid", "22591295"),
            "PMID: 17086191": ("pmid", "17086191"),
            "https://doi.org/10.1056/NEJMoa1511939": ("doi", "10.1056/NEJMoa1511939"),
            "see PMC4990206 for the full text": ("pmcid", "4990206"),
        }
        for text, (kind, value) in cases.items():
            c = parse_citation(text)
            self.assertIsNotNone(c, text)
            self.assertEqual((c.kind, c.value), (kind, value), text)

    def test_negative_control_ordinary_links_are_not_citations(self):
        for text in ["https://example.com/health/coffee",
                     "https://www.nhs.uk/live-well/",
                     "read more", ""]:
            self.assertIsNone(parse_citation(text), text)

    def test_a_trailing_full_stop_is_not_part_of_a_doi(self):
        self.assertEqual(parse_citation("doi:10.1056/NEJMoa1511939.").value,
                         "10.1056/NEJMoa1511939")


class TestCleanAbstract(unittest.TestCase):
    def test_structured_headings_survive_as_text(self):
        got = clean_abstract("<h4>Methods</h4>We randomly assigned 9361 persons.")
        self.assertIn("Methods:", got)
        self.assertIn("9361", got)
        self.assertNotIn("<", got)

    def test_negative_control_plain_text_is_unchanged(self):
        self.assertEqual(clean_abstract("Coffee is a beverage."), "Coffee is a beverage.")


class TestStore(unittest.TestCase):
    def setUp(self):
        self.fetcher = RefusingFetcher()
        self.store = CachedSourceStore(CACHE, self.fetcher)

    def test_cache_hit_never_touches_the_network(self):
        res = self.store.lookup(Citation("pmid", "26551272"))
        self.assertEqual(res.outcome, "found")
        self.assertEqual(self.fetcher.calls, 0)
        self.assertIn("9361", res.record.abstract)

    def test_a_doi_resolves_to_the_same_paper(self):
        res = self.store.lookup(Citation("doi", "10.1056/NEJMoa1511939"))
        self.assertEqual(res.outcome, "found")
        self.assertEqual(res.record.pmid, "26551272")

    def test_a_record_without_an_abstract_is_not_found_and_not_missing(self):
        res = self.store.lookup(Citation("pmid", "31124288"))
        self.assertEqual(res.outcome, "no_abstract")
        self.assertIsNotNone(res.record)          # we did get the record
        self.assertEqual(res.record.title, "Vitamin D")

    def test_a_citation_that_resolves_to_nothing(self):
        res = self.store.lookup(
            Citation("doi", "10.9999/journal-of-invented-results.2024.00777"))
        self.assertEqual(res.outcome, "not_found")

    def test_a_cache_miss_with_no_network_is_fetch_failed_not_not_found(self):
        # This is the distinction the whole tool rests on. A miss must not look like
        # "Europe PMC has no such paper".
        res = self.store.lookup(Citation("pmid", "99999998"))
        self.assertEqual(res.outcome, "fetch_failed")
        self.assertEqual(self.fetcher.calls, 1)
        self.assertIn("refused", res.error)

    def test_negative_control_the_refusing_fetcher_really_refuses(self):
        with self.assertRaises(ConnectionError):
            RefusingFetcher()("https://example.org")

    def test_no_citation_at_all(self):
        self.assertEqual(self.store.lookup(None).outcome, "not_found")

    def test_a_found_resolution_must_carry_an_abstract(self):
        from claim_to_source.sources import Resolution
        with self.assertRaises(ValueError):
            Resolution("found", Citation("pmid", "1"), record=None)

    def test_write_then_read_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            payload = json.loads((CACHE / "pmid-26551272.json").read_text())
            store = CachedSourceStore(d, RefusingFetcher(), write=True)
            store._write_cache("pmid:26551272", payload)
            res = store.lookup(Citation("pmid", "26551272"))
            self.assertEqual(res.outcome, "found")


if __name__ == "__main__":
    unittest.main()
