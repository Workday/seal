"""collect_responses_only must skip DeepEval scoring entirely; run_evaluation
must still run it — the Registry A/B "LLM judge" rubric mode was wastefully
(and slowly) triggering DeepEval metric scoring it never used."""
from __future__ import annotations

import unittest
from unittest import mock

from services.evaluation_service import EvaluationService


class _FakeCursor(list):
    def distinct(self, key):
        return list({d.get(key) for d in self if key in d})


class _FakeQuestionCollection:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        return _FakeCursor(self.docs)


class _FakeEvalCollection:
    def __init__(self):
        self.docs = {}

    def find_one(self, query):
        return self.docs.get(query.get("_id"))


class TestCollectResponsesOnlySkipsScoring(unittest.TestCase):
    def _svc(self):
        svc = EvaluationService.__new__(EvaluationService)
        svc.db = mock.MagicMock()
        svc.db.get_collection.side_effect = lambda name: (
            self.question_collection if name == "generated_qna" or "question" in name
            else self.eval_collection
        )
        return svc

    def setUp(self):
        self.question_collection = _FakeQuestionCollection([
            {"question": "q1", "groundtruth": "g1", "question_number": 1},
        ])
        self.eval_collection = _FakeEvalCollection()

    def test_collect_responses_only_never_scores(self):
        svc = self._svc()
        with mock.patch.object(svc, "_collect_evaluation_responses") as collect, \
             mock.patch.object(svc, "_score_and_persist_evaluation") as score:
            out = svc.collect_responses_only({
                "_id": "e1", "connection": "claude:4.6", "question_set_id": "qs-1",
                "user_name": "ab_test",
            })
        self.assertEqual(out, {"result_state": "SUCCESS"})
        collect.assert_called_once()
        score.assert_not_called()

    def test_run_evaluation_still_scores(self):
        svc = self._svc()
        with mock.patch.object(svc, "_collect_evaluation_responses") as collect, \
             mock.patch.object(svc, "_score_and_persist_evaluation", return_value={"result_state": "SUCCESS"}) as score:
            out = svc.run_evaluation({
                "_id": "e1", "connection": "claude:4.6", "question_set_id": "qs-1",
                "user_name": "ab_test",
            })
        self.assertEqual(out, {"result_state": "SUCCESS"})
        collect.assert_called_once()
        score.assert_called_once()


if __name__ == "__main__":
    unittest.main()
