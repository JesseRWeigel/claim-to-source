"""Reading real abstracts. Every fact asserted here is checkable by eye in the cache."""

import pathlib
import unittest

from claim_to_source.evidence import profile_source
from claim_to_source.sources import CachedSourceStore, Citation, RefusingFetcher

CACHE = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "cache" / "europepmc"
STORE = CachedSourceStore(CACHE, RefusingFetcher())


def prof(pmid):
    res = STORE.lookup(Citation("pmid", pmid))
    assert res.outcome == "found", (pmid, res.outcome)
    return profile_source(res.record)


class TestSpecies(unittest.TestCase):
    def test_the_resveratrol_paper_is_animal_only(self):
        p = prof("17086191")
        self.assertIn("mice", p.animals)
        self.assertTrue(p.is_animal_only)
        self.assertFalse(p.is_human)

    def test_the_sulforaphane_paper_is_in_vitro_only(self):
        p = prof("41819438")
        self.assertTrue(p.is_in_vitro_only)
        self.assertFalse(p.is_animal_only)
        self.assertIn("cell lines", p.in_vitro)

    def test_negative_control_two_human_studies_are_not_flagged_as_animal(self):
        for pmid in ("26551272", "22591295", "42148901"):
            p = prof(pmid)
            self.assertTrue(p.is_human, pmid)
            self.assertFalse(p.is_animal_only, pmid)
            self.assertFalse(p.is_in_vitro_only, pmid)


class TestDesign(unittest.TestCase):
    def test_designs(self):
        self.assertEqual(prof("26551272").design, "rct")
        self.assertEqual(prof("42148901").design, "rct")
        self.assertEqual(prof("22591295").design, "observational")
        self.assertEqual(prof("17086191").design, "lab")
        self.assertEqual(prof("41819438").design, "lab")

    def test_negative_control_a_trial_is_never_read_as_observational(self):
        self.assertNotEqual(prof("26551272").design, "observational")


class TestNumbers(unittest.TestCase):
    def test_sample_sizes(self):
        self.assertEqual(prof("26551272").sample_size, 9361)
        self.assertEqual(prof("42148901").sample_size, 12)     # "Twelve male sprinters"
        self.assertEqual(prof("22591295").sample_size, 229119)

    def test_person_years_are_not_mistaken_for_people(self):
        # The coffee abstract contains "5,148,760 person-years of follow-up". Counting
        # that as a sample size was a real bug here.
        self.assertLess(prof("22591295").sample_size, 1_000_000)

    def test_durations(self):
        sprint = prof("26551272")
        self.assertEqual((sprint.duration_value, sprint.duration_unit), (3.26, "years"))
        beet = prof("42148901")
        self.assertEqual((beet.duration_value, beet.duration_unit), (150.0, "minutes"))

    def test_an_age_range_is_not_a_duration(self):
        # "50 to 71 years of age" and "24.3 +/- 4.8 years" both used to become durations.
        coffee = prof("22591295")
        self.assertNotEqual(coffee.duration_value, 71.0)
        self.assertNotEqual(prof("42148901").duration_value, 4.8)

    def test_sources_without_a_stated_size_report_none_not_zero(self):
        p = prof("17086191")
        self.assertIsNone(p.sample_size)
        self.assertIsNone(p.duration_value)


class TestEffects(unittest.TestCase):
    def test_sprint_ratios_and_absolute_rates(self):
        p = prof("26551272")
        values = {r.value for r in p.ratios}
        self.assertIn(0.75, values)
        self.assertIn(0.73, values)
        self.assertTrue(p.reports_absolute)
        self.assertEqual(len(p.absolute_rates), 1)
        rate = p.absolute_rates[0]
        self.assertAlmostEqual(rate.treated, 0.0165)
        self.assertAlmostEqual(rate.control, 0.0219)
        self.assertEqual(rate.unit, "per year")

    def test_coffee_hazard_ratio_list_is_read_in_full(self):
        values = {r.value for r in prof("22591295").ratios}
        self.assertIn(0.88, values)
        self.assertIn(0.84, values)

    def test_the_word_or_is_not_an_odds_ratio(self):
        # "4 or 5 cups per day" produced an odds ratio of 0.88 out of nowhere.
        for r in prof("42148901").ratios:
            self.assertNotAlmostEqual(r.value, 0.04, places=3)

    def test_negative_control_a_source_with_no_ratios_reports_none(self):
        self.assertEqual(prof("17086191").ratios, ())
        self.assertFalse(prof("17086191").reports_absolute)


class TestNullResult(unittest.TestCase):
    def test_the_beetroot_trial_is_recognised_as_null(self):
        p = prof("42148901")
        self.assertTrue(p.null_result)
        self.assertTrue(p.null_quote)

    def test_negative_control_a_positive_trial_is_not(self):
        self.assertFalse(prof("26551272").null_result)
        self.assertFalse(prof("22591295").null_result)


if __name__ == "__main__":
    unittest.main()
