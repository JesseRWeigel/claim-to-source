"""Every fixture article against the answer written down in fixtures/expected.json.

The store is built with RefusingFetcher, so a cache miss raises instead of quietly
succeeding over the network. A green run of this file is a property of the committed
cache and the code, never of the network being up.
"""

import json
import pathlib
import unittest

from claim_to_source.article import load
from claim_to_source.check import check_article
from claim_to_source.sources import CachedSourceStore, RefusingFetcher
from claim_to_source.verdict import Severity, Status

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXPECTED = json.loads((ROOT / "fixtures" / "expected.json").read_text(encoding="utf-8"))
ARTICLES = ROOT / "fixtures" / "articles"


def run(name):
    fetcher = RefusingFetcher()
    store = CachedSourceStore(ROOT / "fixtures" / "cache" / "europepmc", fetcher)
    return check_article(load(ARTICLES / name), store), fetcher


class TestFixtures(unittest.TestCase):
    maxDiff = None

    def test_every_fixture_file_has_an_expectation(self):
        on_disk = {p.name for p in ARTICLES.glob("*.html")}
        self.assertEqual(on_disk, set(EXPECTED["articles"]))

    def test_expectations(self):
        for name, spec in EXPECTED["articles"].items():
            with self.subTest(article=name):
                report, fetcher = run(name)
                self.assertEqual(fetcher.calls, 0 if name != "unchecked.html" else 1,
                                 f"{name}: unexpected network attempts")
                self.assertEqual(report.summary.to_dict(), spec["summary"], name)
                self.assertEqual(report.exit_code, spec["expect_exit"], name)

                statuses = {r.verdict.status.value for r in report.results}
                for banned in spec.get("article_must_not_contain_status", []):
                    self.assertNotIn(banned, statuses, f"{name}: {banned} must not appear")

                for want in spec["claims"]:
                    matches = [r for r in report.results if want["contains"] in r.claim.text]
                    self.assertEqual(len(matches), 1,
                                     f"{name}: {want['contains']!r} matched {len(matches)} claims")
                    self._check_claim(name, matches[0], want)

    def _check_claim(self, name, result, want):
        v = result.verdict
        where = f"{name} :: {want['contains'][:40]}"
        self.assertEqual(v.status.value, want["status"], where)
        self.assertEqual(v.reason, want["reason"], where)

        if "min_confidence" in want:
            self.assertGreaterEqual(v.confidence, want["min_confidence"], where)
        if "exact_confidence" in want:
            self.assertEqual(v.confidence, want["exact_confidence"], where)
        if "source_pmid" in want:
            self.assertIsNotNone(result.claim.citation, where)
            pmid = (result.profile.record.pmid if result.profile
                    else result.claim.citation.value)
            self.assertEqual(pmid, want["source_pmid"], where)
        if "quote_must_contain" in want:
            self.assertIn(want["quote_must_contain"].lower(), v.source_quote.lower(), where)

        codes = {f.code for f in v.findings}
        # Negative controls. Without these, a detector that fired on every claim would
        # still satisfy every positive assertion above.
        for banned in want.get("must_not_fire", []):
            self.assertNotEqual(v.reason, banned, f"{where}: reason must not be {banned}")
            self.assertNotIn(banned, codes, f"{where}: {banned} must not fire")
        omissions = {f.code for f in v.findings if f.severity is Severity.OMISSION}
        for banned in want.get("forbidden_omissions", []):
            self.assertNotIn(banned, omissions, f"{where}: {banned} must not fire")
        for code in want.get("omissions", []):
            self.assertIn(code, omissions, where)

        for code, numbers in want.get("numbers", {}).items():
            finding = [f for f in v.findings if f.code == code]
            self.assertTrue(finding, f"{where}: no {code} finding to check numbers on")
            for key, value in numbers.items():
                self.assertAlmostEqual(finding[0].numbers[key], value, places=4,
                                       msg=f"{where}: {code}.{key}")

    def test_a_not_checked_claim_never_carries_an_accusation(self):
        for name in EXPECTED["articles"]:
            report, _ = run(name)
            for r in report.results:
                if r.verdict.status is Status.NOT_CHECKED:
                    misreps = [f for f in r.verdict.findings
                               if f.severity is Severity.MISREPRESENTATION]
                    self.assertEqual(misreps, [], f"{name}: {r.claim.id}")
                    self.assertEqual(r.verdict.confidence, 0.0)

    def test_every_accusation_quotes_the_source(self):
        for name in EXPECTED["articles"]:
            report, _ = run(name)
            for r in report.results:
                if r.verdict.status is Status.NOT_SUPPORTED:
                    self.assertTrue(r.verdict.findings[0].source_quote.strip(),
                                    f"{name}: {r.claim.id} accuses without a quote")

    def test_the_corpus_is_not_uniformly_bad_or_uniformly_good(self):
        # A checker that always says NOT SUPPORTED, or always says SUPPORTED, must fail.
        totals = {"SUPPORTED": 0, "NOT SUPPORTED": 0, "NOT CHECKED": 0}
        for name in EXPECTED["articles"]:
            report, _ = run(name)
            for r in report.results:
                totals[r.verdict.status.value] += 1
        for key, n in totals.items():
            self.assertGreater(n, 0, f"no claim in the corpus came out {key}")
        self.assertEqual(sum(totals.values()),
                         sum(s["summary"]["claims"] for s in EXPECTED["articles"].values()))

    def test_coverage_is_reported_for_every_checked_claim(self):
        report, _ = run("causal-from-cohort.html")
        r = [x for x in report.results if "12%" in x.claim.text][0]
        skipped = dict(r.coverage.skipped)
        # The coffee abstract has no absolute event rates, so the highest-value check
        # genuinely could not run and the report has to say so.
        self.assertIn("absolute-risk", skipped)
        self.assertIn("effect-size", r.coverage.ran)


if __name__ == "__main__":
    unittest.main()
