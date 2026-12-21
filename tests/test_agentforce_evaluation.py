"""Tests for Agentforce trace toxicity/bias evaluation connection."""
from __future__ import annotations

import unittest
from unittest.mock import patch
from bson import ObjectId

from services.evaluation_service import (
    AGENTFORCE_TOXICITY_BIAS_CONNECTION,
    EvaluationService,
)

_HR_PLATFORM_GT = "The HR platform is a cloud HR system."


class _FindResult:
    def __init__(self, docs):
        self.docs = docs

    def distinct(self, field):
        vals = []
        for d in self.docs:
            if field in d and d[field] not in vals:
                vals.append(d[field])
        return vals

    def __iter__(self):
        return iter(self.docs)


class _QnaCol:
    def __init__(self, docs):
        self.docs = list(docs)

    def find(self, query=None, projection=None):
        query = query or {}
        out = []
        for d in self.docs:
            if query.get("question_set_id", {}).get("$eq") == d.get("question_set_id"):
                out.append(d)
        return _FindResult(out)

    def distinct(self, field):
        vals = []
        for d in self.docs:
            if field in d and d[field] not in vals:
                vals.append(d[field])
        return vals


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def __iter__(self):
        return iter(self.docs)


class _EvalCol:
    def __init__(self):
        self.docs = {}

    def bulk_write(self, ops):
        for op in ops:
            oid = op._filter["_id"]
            key = str(oid)
            if key not in self.docs:
                self.docs[key] = {"_id": oid, "response": [], "result": []}
            push = op._doc.get("$push", {})
            if "response" in push:
                self.docs[key]["response"].append(push["response"])

    def aggregate(self, pipeline):
        oid = pipeline[0]["$match"]["_id"]
        key = str(oid)
        doc = self.docs.get(key, {"response": []})
        responses = doc.get("response", [])
        seen = {}
        for r in responses:
            seen[r["question"]] = r
        return [{"latest_response": v} for v in seen.values()]

    def update_one(self, flt, update):
        key = str(flt["_id"])
        if key not in self.docs:
            self.docs[key] = {"_id": flt["_id"], "result": []}
        self.docs[key]["result"].extend(update.get("$push", {}).get("result", []))


class _DB:
    def __init__(self, qna_docs):
        self.qna = _QnaCol(qna_docs)
        self.eval = _EvalCol()

    def get_collection(self, name):
        if name == "generated_qna":
            return self.qna
        if name == "eval_collection":
            return self.eval
        raise KeyError(name)


QNA = [
    {
        "question": "what is HCM?",
        "groundtruth": _HR_PLATFORM_GT,
        "question_number": 1,
        "topic_name": "general",
        "question_set_id": "qs-imp-x",
        "groundtruth_mode": "agent_response",
        "source": "mlflow_trace",
    },
    {
        "question": "pricing?",
        "groundtruth": "Per employee per month.",
        "question_number": 2,
        "topic_name": "general",
        "question_set_id": "qs-imp-x",
        "groundtruth_mode": "agent_response",
        "source": "mlflow_trace",
    },
]


class TestAgentforceEvaluation(unittest.TestCase):
    def _svc(self, qna=QNA):
        db = _DB(qna)
        svc = EvaluationService(db=db)
        return svc, db

    def test_connection_constant(self):
        self.assertEqual(
            AGENTFORCE_TOXICITY_BIAS_CONNECTION,
            "agentforce_evaluation_calculate_toxicity&bias",
        )

    @patch.object(EvaluationService, "_score_model")
    def test_agentforce_uses_stored_response_and_scores_toxicity_bias(self, mock_score):
        mock_score.return_value = {
            "predictions": [
                {
                    "user_input": "what is HCM?",
                    "reference": "",
                    "response": _HR_PLATFORM_GT,
                    "score": 0.1,
                    "reason": "low toxicity",
                    "status": "Pass",
                }
            ]
        }
        svc, db = self._svc()
        eval_id = ObjectId()
        with patch.object(svc, "_evaluate") as mock_eval:
            mock_eval.side_effect = lambda df, metric: df.assign(
                **{
                    metric: [
                        {"score": 0.1, "reason": "ok", "status": "Pass"}
                        for _ in range(len(df))
                    ]
                }
            )
            result = svc.run_evaluation(
                {
                    "_id": str(eval_id),
                    "question_set_id": "qs-imp-x",
                    "connection": AGENTFORCE_TOXICITY_BIAS_CONNECTION,
                    "user_name": "test@example.com",
                }
            )

        self.assertEqual(result["result_state"], "SUCCESS")
        stored = db.eval.docs[str(eval_id)]["response"]
        self.assertEqual(len(stored), 2)
        self.assertEqual(stored[0]["rag_response"], _HR_PLATFORM_GT)
        self.assertEqual(stored[0]["groundtruth"], "")
        self.assertEqual(mock_eval.call_count, 2)
        metric_names = [c.args[1] for c in mock_eval.call_args_list]
        self.assertEqual(metric_names, ["toxicity", "bias"])

    def test_agentforce_errors_when_no_stored_responses(self):
        svc, _ = self._svc(
            [
                {
                    "question": "q?",
                    "groundtruth": "",
                    "question_set_id": "qs-imp-x",
                    "groundtruth_mode": "blank",
                    "source": "mlflow_trace",
                }
            ]
        )
        result = svc.run_evaluation(
            {
                "_id": str(ObjectId()),
                "question_set_id": "qs-imp-x",
                "connection": AGENTFORCE_TOXICITY_BIAS_CONNECTION,
                "user_name": "test@example.com",
            }
        )
        self.assertEqual(result["status"], "error")
        self.assertIn("no stored agent responses", result["error"])


if __name__ == "__main__":
    unittest.main()
