"""Risk arithmetic. Every case has a control that must come out the other way."""

import math
import unittest

from claim_to_source.numbers import (
    compare_magnitude, find_relative_claim, one_in, project_absolute, states_absolute_risk,
)


class TestRelativePhrases(unittest.TestCase):
    def test_words(self):
        cases = {
            "it doubles your risk of stroke": 2.0,
            "tripling the chance of a fall": 3.0,
            "halves your risk of a heart attack": 0.5,
            "twice as likely to develop diabetes": 2.0,
            "raises the risk by 18%": 1.18,
            "cuts the risk by 25%": 0.75,
            "a 40% lower risk of death": 0.6,
            "30% more likely to be hospitalised": 1.3,
            "a 3-fold increase in mortality": 3.0,
        }
        for text, want in cases.items():
            got = find_relative_claim(text)
            self.assertIsNotNone(got, text)
            self.assertAlmostEqual(got.factor, want, places=6, msg=text)

    def test_negative_control_sentences_with_no_relative_effect(self):
        for text in [
            "the trial enrolled 9361 adults with hypertension",
            "researchers measured blood pressure at one year",
            "coffee is one of the most widely consumed beverages",
        ]:
            self.assertIsNone(find_relative_claim(text), text)

    def test_percent_direction_is_not_confused(self):
        up = find_relative_claim("a 50% higher risk of dementia")
        down = find_relative_claim("a 50% lower risk of dementia")
        self.assertEqual((up.direction, down.direction), ("increase", "decrease"))
        self.assertNotEqual(up.factor, down.factor)


class TestAbsoluteDetection(unittest.TestCase):
    def test_positive(self):
        for text in ["risk rose from 1 in 10,000 to 2 in 10,000",
                     "it went from 0.4% to 0.8%",
                     "an absolute risk of 3%",
                     "2 percentage points"]:
            self.assertTrue(states_absolute_risk(text), text)

    def test_negative_control_relative_only_prose(self):
        for text in ["doubles your risk", "a 12% lower risk of death",
                     "twice as likely to die"]:
            self.assertFalse(states_absolute_risk(text), text)


class TestProjection(unittest.TestCase):
    def test_the_classic_doubling_of_a_tiny_baseline(self):
        p = project_absolute(1 / 10000, 2.0)
        self.assertAlmostEqual(p.projected, 2 / 10000)
        self.assertAlmostEqual(p.people_per_10k, 1.0)
        self.assertAlmostEqual(p.nnt, 10000.0)
        self.assertAlmostEqual(p.difference_pp, 0.01)

    def test_sprint_numbers(self):
        # 2.19% per year, hazard ratio 0.75 -> 1.6425%, 0.5475 points, one per 183.
        p = project_absolute(0.0219, 0.75, "per year")
        self.assertAlmostEqual(p.projected * 100, 1.6425, places=6)
        self.assertAlmostEqual(p.difference_pp, -0.5475, places=6)
        self.assertAlmostEqual(p.nnt, 182.6484, places=3)

    def test_negative_control_impossible_inputs_raise(self):
        for baseline in (0.0, 1.0, -0.2, 3.0):
            with self.assertRaises(ValueError):
                project_absolute(baseline, 2.0)
        with self.assertRaises(ValueError):
            project_absolute(0.02, 0.0)

    def test_one_in(self):
        self.assertEqual(one_in(0.0001), "1 in 10,000")
        self.assertEqual(one_in(0.5), "1 in 2")
        with self.assertRaises(ValueError):
            one_in(0.0)


class TestMagnitudeComparison(unittest.TestCase):
    def test_halves_against_a_hazard_ratio_of_0_75(self):
        claim = find_relative_claim("halves your risk")
        cmp = compare_magnitude(claim, 0.75)
        self.assertAlmostEqual(cmp.claimed, 0.5)
        self.assertAlmostEqual(cmp.source, 0.25)
        self.assertAlmostEqual(cmp.ratio, 2.0)
        self.assertTrue(cmp.same_direction)

    def test_negative_control_an_accurate_claim_is_close_to_one(self):
        claim = find_relative_claim("a 12% lower risk of death")
        cmp = compare_magnitude(claim, 0.88)
        self.assertAlmostEqual(cmp.ratio, 1.0, places=6)

    def test_direction_disagreement_is_visible(self):
        claim = find_relative_claim("doubles your risk")
        self.assertFalse(compare_magnitude(claim, 0.75).same_direction)

    def test_a_source_with_no_effect_gives_infinite_overstatement(self):
        claim = find_relative_claim("doubles your risk")
        self.assertEqual(compare_magnitude(claim, 1.0).ratio, math.inf)


if __name__ == "__main__":
    unittest.main()
