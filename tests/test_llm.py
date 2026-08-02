"""The empty-response gate, and the rule that a model may not accuse anyone alone.

No network. The transport is replaced with recorded Ollama response bodies, including the
one that matters: content "" with done_reason "length", which is what a reasoning model
returns when it spends the whole budget thinking.
"""

import unittest

from claim_to_source.entail import lexical_entailment, model_entailment
from claim_to_source.llm import (
    ModelEmptyResponse, ModelUnavailable, OllamaClient, extract_json,
)

SOURCE = ("A Randomized Trial of Intensive versus Standard Blood-Pressure Control. "
          "We randomly assigned 9361 persons with a systolic blood pressure of 130 mm Hg "
          "or higher to a target of less than 120 mm Hg or less than 140 mm Hg.")
CLAIM = "A tighter blood pressure target lowered cardiovascular events."


def empty(done_reason="length"):
    return {"message": {"content": "", "thinking": "hmm " * 50}, "done_reason": done_reason,
            "eval_count": 320}


def answer(label="SUPPORTED", quote=None):
    q = SOURCE.split(". ")[1] if quote is None else quote
    return {"message": {"content": '{"label": "%s", "quote": "%s"}' % (label, q)},
            "done_reason": "stop", "eval_count": 40}


class Scripted(OllamaClient):
    """An OllamaClient whose only difference is where the bytes come from."""

    def __init__(self, responses, **kw):
        super().__init__(host="http://scripted.invalid", allow_network=True, **kw)
        self.responses = list(responses)
        self.posts = []

    def _post(self, think, num_predict, claim, source):
        self.posts.append({"think": think, "num_predict": num_predict})
        if not self.responses:
            raise AssertionError("the client made more calls than the script allows")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class TestEmptyResponseGate(unittest.TestCase):
    def test_an_empty_response_is_never_a_label(self):
        c = Scripted([empty(), empty(), empty()])
        with self.assertRaises(ModelEmptyResponse) as ctx:
            c.judge(CLAIM, SOURCE)
        self.assertIn("done_reason='length'", str(ctx.exception))
        self.assertEqual(c.stats.empty_responses, 3)
        self.assertEqual(len(c.posts), 3)

    def test_the_retry_ladder_changes_something_each_time(self):
        c = Scripted([empty(), empty(), empty()])
        with self.assertRaises(ModelEmptyResponse):
            c.judge(CLAIM, SOURCE)
        self.assertEqual([p["think"] for p in c.posts], [False, False, "low"])
        self.assertEqual([p["num_predict"] for p in c.posts], [400, 1200, 1200])
        # every rung must differ from the one before it, or a "retry" is a repeat
        self.assertEqual(len({(p["think"], p["num_predict"]) for p in c.posts}), 3)

    def test_a_retry_that_answers_is_used(self):
        c = Scripted([empty(), answer("SUPPORTED")])
        got = c.judge(CLAIM, SOURCE)
        self.assertEqual(got["label"], "SUPPORTED")
        self.assertEqual(c.stats.empty_responses, 1)
        self.assertEqual(c.stats.retries, 1)

    def test_negative_control_a_first_try_answer_causes_no_retries(self):
        c = Scripted([answer("SUPPORTED")])
        c.judge(CLAIM, SOURCE)
        self.assertEqual((c.stats.empty_responses, c.stats.retries), (0, 0))

    def test_whitespace_only_content_counts_as_empty(self):
        blank = {"message": {"content": "   \n  "}, "done_reason": "stop"}
        c = Scripted([blank, blank, blank])
        with self.assertRaises(ModelEmptyResponse):
            c.judge(CLAIM, SOURCE)
        self.assertEqual(c.stats.empty_responses, 3)

    def test_an_empty_response_becomes_not_checked_and_not_unsupported(self):
        c = Scripted([empty(), empty(), empty()])
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual(ent.label, "UNCLEAR")
        self.assertEqual(ent.not_checked_reason, "MODEL_EMPTY_RESPONSE")
        self.assertNotEqual(ent.label, "NOT_IN_SOURCE")

    def test_an_unreachable_backend_becomes_not_checked(self):
        c = Scripted([ConnectionError("connection refused")])
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual((ent.label, ent.not_checked_reason), ("UNCLEAR", "MODEL_UNAVAILABLE"))

    def test_cache_only_mode_refuses_to_invent_an_answer(self):
        c = OllamaClient(cache_dir=None, allow_network=False)
        with self.assertRaises(ModelUnavailable):
            c.judge(CLAIM, SOURCE)


class TestJsonExtraction(unittest.TestCase):
    def test_forms(self):
        for raw in ['{"label":"SUPPORTED","quote":"x"}',
                    'Sure!\n```json\n{"label": "UNCLEAR", "quote": ""}\n```',
                    'text before {"label": "NOT_IN_SOURCE", "quote": ""} text after']:
            self.assertIsNotNone(extract_json(raw), raw)

    def test_negative_control_prose_and_empty_strings_yield_nothing(self):
        for raw in ["", "I think it is supported.", "{}", '{"verdict": "yes"}']:
            self.assertIsNone(extract_json(raw), repr(raw))


class TestModelCannotAccuseAlone(unittest.TestCase):
    def test_not_in_source_needs_the_lexical_check_to_agree(self):
        # The claim is plainly on topic, so lexical says the vocabulary overlaps. The
        # model claiming otherwise must not become an accusation.
        c = Scripted([answer("NOT_IN_SOURCE", quote="")])
        self.assertEqual(lexical_entailment(CLAIM, SOURCE).label, "SUPPORTED")
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual(ent.label, "UNCLEAR")
        self.assertEqual(ent.not_checked_reason, "MODEL_UNCERTAIN")

    def test_negative_control_agreement_is_allowed_through(self):
        off_topic = "Kimchi and kefir increase gut microbiome diversity."
        self.assertEqual(lexical_entailment(off_topic, SOURCE).label, "NOT_IN_SOURCE")
        c = Scripted([answer("NOT_IN_SOURCE", quote="")])
        self.assertEqual(model_entailment(off_topic, SOURCE, c).label, "NOT_IN_SOURCE")

    def test_a_fabricated_supporting_quote_is_rejected(self):
        c = Scripted([answer("SUPPORTED", quote="The trial proved coffee cures cancer.")])
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual(ent.label, "UNCLEAR")
        self.assertIn("verbatim", ent.detail)

    def test_negative_control_a_real_quote_is_accepted(self):
        real = SOURCE.split(". ")[1]
        c = Scripted([answer("SUPPORTED", quote=real)])
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual(ent.label, "SUPPORTED")
        self.assertIn("9361", ent.quote)

    def test_an_unusable_label_is_not_silently_treated_as_unclear_data(self):
        c = Scripted([{"message": {"content": '{"label": "MAYBE", "quote": ""}'},
                       "done_reason": "stop"}])
        ent = model_entailment(CLAIM, SOURCE, c)
        self.assertEqual((ent.label, ent.not_checked_reason), ("UNCLEAR", "MODEL_UNCERTAIN"))


if __name__ == "__main__":
    unittest.main()
