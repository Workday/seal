"""Tests for the import→Eval-Studio bridge: convert_to_ground_truth
extensions + the blank-groundtruth eval guard.

Uses a fake DB so no Mongo/Databricks needed. Mirrors the doc shapes the
real collections use.
"""
from __future__ import annotations

import unittest


class _Col:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
    def find(self, q=None, proj=None):
        # minimal matcher: supports {"key": val} and {"key": {"$in":[...]}}
        q = q or {}
        out = []
        for d in self.docs:
            ok = True
            for k, v in q.items():
                if isinstance(v, dict) and "$in" in v:
                    if d.get(k) not in v["$in"]:
                        ok = False; break
                elif d.get(k) != v:
                    ok = False; break
            if ok:
                out.append(d)
        return out
    def insert_many(self, docs):
        self.docs.extend(docs)
    def update_one(self, flt, update, upsert=False):
        for d in self.docs:
            if all(d.get(k) == v for k, v in flt.items()):
                d.update(update.get("$set", {}))
                return
        if upsert:
            nd = dict(flt); nd.update(update.get("$set", {}))
            self.docs.append(nd)


class _DB:
    def __init__(self, traces):
        self.cols = {
            "imported_traces": _Col(traces),
            "generated_qna": _Col(),
            "input_documents": _Col(),
        }
    def get_collection(self, name):
        return self.cols[name]


def _svc(db):
    from services.trace_import_service import TraceImportService
    svc = TraceImportService.__new__(TraceImportService)  # bypass __init__/Mongo
    svc.db = db
    svc._client = None
    # topic modeling stub — avoid BERTopic in unit tests
    svc._run_topic_modeling_on_texts = lambda texts: {i: "general" for i in range(len(texts))}
    return svc


TRACES = [
    {"trace_id": "t1", "import_id": "imp-x", "extracted_input": "what is HCM?",
     "extracted_response": "The HR platform is a cloud HR system."},
    {"trace_id": "t2", "import_id": "imp-x", "extracted_input": "pricing?",
     "extracted_response": "Per employee per month."},
]


class TestConvertToQuestionSet(unittest.TestCase):
    def test_agent_response_mode_fills_groundtruth(self):
        db = _DB(TRACES)
        res = _svc(db).convert_to_ground_truth(
            {"import_id": "imp-x", "groundtruth_mode": "agent_response", "user_name": 1})
        self.assertEqual(res["status"], "converted")
        self.assertEqual(res["qa_pairs_created"], 2)
        qa = db.get_collection("generated_qna").docs
        self.assertTrue(all(q["groundtruth"] for q in qa))  # non-blank
        self.assertTrue(all(q["groundtruth_mode"] == "agent_response" for q in qa))

    def test_blank_mode_leaves_groundtruth_empty(self):
        db = _DB(TRACES)
        _svc(db).convert_to_ground_truth(
            {"import_id": "imp-x", "groundtruth_mode": "blank", "user_name": 1})
        qa = db.get_collection("generated_qna").docs
        self.assertTrue(all(q["groundtruth"] == "" for q in qa))
        self.assertTrue(all(q["needs_review"] for q in qa))

    def test_auto_question_set_and_collection_ids(self):
        db = _DB(TRACES)
        res = _svc(db).convert_to_ground_truth({"import_id": "imp-x", "user_name": 1})
        self.assertEqual(res["question_set_id"], "qs-imp-x")
        self.assertEqual(res["collection_id"], "imp-x")

    def test_collection_marker_registered(self):
        db = _DB(TRACES)
        _svc(db).convert_to_ground_truth({"import_id": "imp-x", "user_name": 1})
        markers = [d for d in db.get_collection("input_documents").docs
                   if d.get("source") == "trace_import"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0]["collection_id"], "imp-x")
        self.assertIn("(traces)", markers[0]["file_name"])

    def test_user_name_stamped_for_picker_visibility(self):
        db = _DB(TRACES)
        _svc(db).convert_to_ground_truth({"import_id": "imp-x", "user_name": 42})
        qa = db.get_collection("generated_qna").docs
        self.assertTrue(all(q["user_name"] == 42 for q in qa))

    def test_explicit_ids_override_auto(self):
        db = _DB(TRACES)
        res = _svc(db).convert_to_ground_truth(
            {"import_id": "imp-x", "question_set_id": "my-qs",
             "collection_id": "my-coll", "user_name": 1})
        self.assertEqual(res["question_set_id"], "my-qs")
        self.assertEqual(res["collection_id"], "my-coll")


class TestBlankGroundtruthEvalGuard(unittest.TestCase):
    def test_is_blank_value(self):
        from services.evaluation_service import _is_blank_value
        self.assertTrue(_is_blank_value(""))
        self.assertTrue(_is_blank_value("   "))
        self.assertTrue(_is_blank_value(None))
        self.assertFalse(_is_blank_value("answer"))


if __name__ == "__main__":
    unittest.main()
