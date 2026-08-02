"""The invariants that keep NOT SUPPORTED and NOT CHECKED apart.

Every assertion here has a negative control: a case that must be rejected, so a class
that accepted everything would fail rather than pass.
"""

import unittest

from claim_to_source.verdict import (
    EXIT_CLEAN, EXIT_NOT_CHECKED, EXIT_NOT_SUPPORTED, EXIT_OMISSIONS,
    Finding, Severity, Status, Summary, Verdict, exit_code,
)


def misrep(code="SPECIES_MISMATCH"):
    return Finding(code, Severity.MISREPRESENTATION, "detail", source_quote="the source says X")


def omission(code="UNDISCLOSED_SAMPLE_SIZE"):
    return Finding(code, Severity.OMISSION, "detail")


def supported():
    return Verdict(Status.SUPPORTED, "SUPPORTED_BY_SOURCE", "ok", 0.8, "basis",
                   source_quote="the source says X")


def not_checked(reason="FETCH_FAILED"):
    return Verdict(Status.NOT_CHECKED, reason, "could not read it", 0.0, "no lookup")


def not_supported():
    return Verdict(Status.NOT_SUPPORTED, "SPECIES_MISMATCH", "mice", 0.9, "basis",
                   findings=(misrep(),), source_quote="the source says X")


class TestCannotCollapse(unittest.TestCase):
    def test_verdict_has_no_truth_value(self):
        for v in (supported(), not_checked(), not_supported()):
            with self.assertRaises(TypeError):
                bool(v)

    def test_negative_control_a_plain_object_does_have_a_truth_value(self):
        # Without this the test above could pass against anything that raises for
        # unrelated reasons.
        self.assertTrue(bool(object()))

    def test_not_checked_reason_cannot_be_used_for_not_supported(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_SUPPORTED, "FETCH_FAILED", "x", 0.5, "b", findings=(misrep(),))

    def test_not_supported_reason_cannot_be_used_for_not_checked(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_CHECKED, "SPECIES_MISMATCH", "x", 0.0, "b")

    def test_not_checked_may_not_carry_a_misrepresentation(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_CHECKED, "FETCH_FAILED", "x", 0.0, "b", findings=(misrep(),))

    def test_not_checked_may_carry_no_confidence(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_CHECKED, "FETCH_FAILED", "x", 0.4, "b")
        self.assertEqual(not_checked().confidence, 0.0)

    def test_not_supported_needs_a_misrepresentation(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_SUPPORTED, "SPECIES_MISMATCH", "x", 0.9, "b", findings=())
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_SUPPORTED, "SPECIES_MISMATCH", "x", 0.9, "b",
                    findings=(omission(),))

    def test_reason_must_name_a_finding_that_was_actually_made(self):
        with self.assertRaises(ValueError):
            Verdict(Status.NOT_SUPPORTED, "NOT_IN_SOURCE", "x", 0.9, "b",
                    findings=(misrep("SPECIES_MISMATCH"),))

    def test_supported_needs_the_quote(self):
        with self.assertRaises(ValueError):
            Verdict(Status.SUPPORTED, "SUPPORTED_BY_SOURCE", "x", 0.8, "b")

    def test_every_verdict_needs_a_stated_confidence_basis(self):
        with self.assertRaises(ValueError):
            Verdict(Status.SUPPORTED, "SUPPORTED_BY_SOURCE", "x", 0.8, "  ",
                    source_quote="q")


class TestFinding(unittest.TestCase):
    def test_a_misrepresentation_must_quote_the_source(self):
        with self.assertRaises(ValueError):
            Finding("SPECIES_MISMATCH", Severity.MISREPRESENTATION, "d")

    def test_an_omission_code_cannot_be_a_misrepresentation(self):
        with self.assertRaises(ValueError):
            Finding("UNDISCLOSED_DURATION", Severity.MISREPRESENTATION, "d",
                    source_quote="q")

    def test_a_misrepresentation_code_cannot_be_an_omission(self):
        with self.assertRaises(ValueError):
            Finding("SPECIES_MISMATCH", Severity.OMISSION, "d")

    def test_negative_control_the_valid_forms_are_accepted(self):
        self.assertEqual(misrep().severity, Severity.MISREPRESENTATION)
        self.assertEqual(omission().severity, Severity.OMISSION)


class TestSummary(unittest.TestCase):
    def test_three_buckets_sum_to_the_number_of_claims(self):
        s = Summary.of([supported(), not_supported(), not_checked(), not_checked()])
        self.assertEqual((s.supported, s.not_supported, s.not_checked), (1, 1, 2))
        self.assertEqual(s.total, 4)

    def test_not_checked_never_lands_in_the_not_supported_bucket(self):
        s = Summary.of([not_checked("NO_CITATION"), not_checked("FETCH_FAILED"),
                        not_checked("NO_ABSTRACT")])
        self.assertEqual(s.not_supported, 0)
        self.assertEqual(s.not_checked, 3)

    def test_negative_control_the_bucket_can_be_nonzero(self):
        self.assertEqual(Summary.of([not_supported()]).not_supported, 1)

    def test_omissions_are_counted_but_do_not_change_status(self):
        v = Verdict(Status.SUPPORTED, "SUPPORTED_BY_SOURCE", "ok", 0.7, "b",
                    findings=(omission(), omission("UNDISCLOSED_DURATION")),
                    source_quote="q")
        s = Summary.of([v])
        self.assertEqual((s.supported, s.omissions), (1, 2))


class TestExitCodes(unittest.TestCase):
    def test_priority(self):
        self.assertEqual(exit_code(Summary(1, 0, 0, 0)), EXIT_CLEAN)
        self.assertEqual(exit_code(Summary(0, 1, 0, 0)), EXIT_NOT_SUPPORTED)
        self.assertEqual(exit_code(Summary(0, 0, 1, 0)), EXIT_NOT_CHECKED)
        self.assertEqual(exit_code(Summary(1, 0, 0, 2)), EXIT_OMISSIONS)
        # unsupported outranks unchecked, which outranks omissions
        self.assertEqual(exit_code(Summary(0, 1, 5, 5)), EXIT_NOT_SUPPORTED)
        self.assertEqual(exit_code(Summary(0, 0, 5, 5)), EXIT_NOT_CHECKED)

    def test_negative_control_an_all_unchecked_article_is_not_exit_one(self):
        self.assertNotEqual(exit_code(Summary(0, 0, 9, 0)), EXIT_NOT_SUPPORTED)


if __name__ == "__main__":
    unittest.main()
