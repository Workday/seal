"""Faithfulness scoring of imported traces without RETRIEVER spans."""
from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from services.trace_adapters.base import AgentOutput
from services.trace_import_service import TraceImportService, _adapter_retrieval_fallback


def _magneto_response(question: str, answer: str, tool_content: str) -> str:
    return json.dumps({
        "smol_agent_results": [],
        "smol_agent_collections": [],
        "messages": [
            {"type": "human", "content": question},
            {
                "type": "ai",
                "name": "deep_agent_v2_sales",
                "content": "",
                "tool_calls": [{"name": "task", "id": "c1", "args": {}}],
            },
            {"type": "tool", "name": "task", "content": tool_content},
            {"type": "ai", "name": "deep_agent_v2_sales", "content": answer},
        ],
    })


class TestAgentOutputRetrievalContext(unittest.TestCase):
    def test_retrieval_context_excludes_final_answer(self):
        out = AgentOutput(
            final_answer="The pitch is ready.",
            tool_outputs=[{"name": "task", "content": "Acme ACV is $2M."}],
            user_context="seller: jane",
        )
        ctx = out.render_retrieval_context()
        self.assertIn("Acme ACV is $2M.", ctx)
        self.assertIn("seller: jane", ctx)
        self.assertNotIn("The pitch is ready.", ctx)


class TestAdapterRetrievalFallback(unittest.TestCase):
    def test_magneto_trace_without_spans_yields_tool_context(self):
        doc = {
            "trace_id": "t1",
            "spans": [],
            "request": json.dumps({
                "messages": [{"role": "user", "content": "pitch Acme"}],
            }),
            "response": _magneto_response(
                "pitch Acme",
                "Here is your Acme pitch.",
                "Retrieved: Acme is a healthcare account with $2M ACV.",
            ),
        }
        ctx, final = _adapter_retrieval_fallback(doc, 8000)
        self.assertIn("Acme is a healthcare account", ctx)
        self.assertEqual(final, "Here is your Acme pitch.")
        self.assertNotIn("Here is your Acme pitch.", ctx)


class _FakeCol:
    def __init__(self, docs):
        self.docs = docs

    def find_one(self, query, *a, **k):
        for d in self.docs:
            if d.get("trace_id") == query.get("trace_id"):
                return dict(d)
        return None


class _FakeDB:
    def __init__(self, docs):
        self.docs = docs

    def get_collection(self, name):
        return _FakeCol(self.docs)


class TestExtractRetrievalContextFallback(unittest.TestCase):
    def test_empty_spans_use_adapter_context(self):
        doc = {
            "trace_id": "t1",
            "spans": [],
            "request": json.dumps({
                "messages": [{"role": "user", "content": "pitch Acme"}],
            }),
            "response": _magneto_response(
                "pitch Acme",
                "Here is your Acme pitch.",
                "Retrieved: Acme is a healthcare account.",
            ),
        }
        svc = TraceImportService()
        svc.db = _FakeDB([doc])
        out = svc.extract_retrieval_context("t1")
        self.assertIn("Acme is a healthcare account", out["context"])
        self.assertEqual(out["final_answer"], "Here is your Acme pitch.")
        self.assertEqual(out["sources"][0]["span_type"], "ADAPTER")

    def test_retriever_spans_still_win(self):
        doc = {
            "trace_id": "t2",
            "spans": [{
                "name": "retriever",
                "span_type": "RETRIEVER",
                "outputs": [{"page_content": "span-doc-alpha"}],
            }],
            "request": "{}",
            "response": _magneto_response("q", "answer", "tool-should-not-win"),
        }
        svc = TraceImportService()
        svc.db = _FakeDB([doc])
        out = svc.extract_retrieval_context("t2")
        self.assertIn("span-doc-alpha", out["context"])
        self.assertNotIn("tool-should-not-win", out["context"])
        self.assertEqual(out["final_answer"], "")


class TestFaithfulnessTraceRecordUsesContext(unittest.TestCase):
    def test_scores_when_adapter_context_present(self):
        from services.llm_judge_service import _faithfulness_trace_record

        class _Judge:
            def score_faithfulness(self, request, response, context, model=None):
                self.saw = (request, response, context)
                return {"score": 0.9, "reason": "grounded"}

            def score_hallucination(self, request, response, context, model=None, mode=None):
                return {"score": 0.8, "reason": "few hallucinations"}

            def score_context_precision(self, request, context, model=None):
                return {"score": 0.7, "relevant_chunks": 1, "total_chunks": 1}

            def _metric_cell(self, score, reason=""):
                from services.llm_judge_service import LLMJudgeService
                return LLMJudgeService._metric_cell(score, reason)

        trace_svc = MagicMock()
        trace_svc.extract_retrieval_context.return_value = {
            "context": "Retrieved: Acme ACV $2M",
            "final_answer": "Here is the pitch.",
        }
        judge = _Judge()
        record, skipped = _faithfulness_trace_record(
            judge,
            {
                "trace_id": "t1",
                "extracted_input": "pitch Acme",
                "request_preview": "pitch Acme",
            },
            trace_svc,
            None,
            "contradictions",
            True,
        )
        self.assertEqual(skipped, 0)
        self.assertEqual(record["faithfulness"]["score"], 0.9)
        self.assertEqual(record["hallucination"]["score"], 0.8)
        self.assertEqual(record["context_precision"]["score"], 0.7)
        self.assertEqual(judge.saw[0], "pitch Acme")
        self.assertEqual(judge.saw[1], "Here is the pitch.")
        self.assertIn("Acme ACV", judge.saw[2])

    def test_skips_when_no_retrieval_context(self):
        from services.llm_judge_service import _faithfulness_trace_record

        class _Judge:
            def score_faithfulness(self, *a, **k):
                raise AssertionError("should not score without context")

            def _metric_cell(self, score, reason=""):
                from services.llm_judge_service import LLMJudgeService
                return LLMJudgeService._metric_cell(score, reason)

        trace_svc = MagicMock()
        trace_svc.extract_retrieval_context.return_value = {
            "context": "",
            "final_answer": "Here is the pitch.",
        }
        record, skipped = _faithfulness_trace_record(
            _Judge(),
            {"trace_id": "t1", "extracted_input": "q", "extracted_response": "a"},
            trace_svc,
            None,
            "contradictions",
            True,
        )
        self.assertIsNone(record)
        self.assertEqual(skipped, 1)

    def test_skips_when_judge_returns_no_numeric_scores(self):
        from services.llm_judge_service import _faithfulness_trace_record

        class _Judge:
            def score_faithfulness(self, request, response, context, model=None):
                return {"score": None, "reason": "judge error: Connection error."}

            def score_hallucination(self, request, response, context, model=None, mode=None):
                return {"score": None, "reason": "judge error: Connection error."}

            def score_context_precision(self, request, context, model=None):
                return {"score": None, "relevant_chunks": 0, "total_chunks": 1}

            def _metric_cell(self, score, reason=""):
                from services.llm_judge_service import LLMJudgeService
                return LLMJudgeService._metric_cell(score, reason)

        trace_svc = MagicMock()
        trace_svc.extract_retrieval_context.return_value = {
            "context": "Retrieved: Acme ACV $2M",
            "final_answer": "Here is the pitch.",
        }
        record, skipped = _faithfulness_trace_record(
            _Judge(),
            {"trace_id": "t1", "extracted_input": "pitch Acme"},
            trace_svc,
            None,
            "contradictions",
            True,
        )
        self.assertIsNone(record)
        self.assertEqual(skipped, 1)


class TestParseCompleteMessages(unittest.TestCase):
    def test_salvages_truncated_json_messages(self):
        from services.trace_import_service import _parse_complete_messages

        raw = (
            '{"messages": ['
            '{"type": "human", "content": "pitch Acme", "name": "u"},'
            '{"type": "ai", "name": "deep_agent_v2_sales", "content": "calling tools",'
            ' "tool_calls": [{"name": "task", "id": "c1", "args": {}}]},'
            '{"type": "tool", "name": "task", "content": "Acme ACV is $2M."},'
            '{"type": "ai", "name": "deep_agent_v2_sales", "content": "Here is the pit'
            " [trace-size guard: original 112490 chars]"
        )
        msgs = _parse_complete_messages(raw)
        self.assertGreaterEqual(len(msgs), 3)
        self.assertEqual(msgs[2]["type"], "tool")
        self.assertIn("Acme ACV", msgs[2]["content"])

    def test_truncated_trace_yields_adapter_context(self):
        from services.trace_import_service import _adapter_retrieval_fallback

        raw = (
            '{"messages": ['
            '{"type": "human", "content": "pitch Acme", "name": "u"},'
            '{"type": "ai", "name": "deep_agent_v2_sales", "content": "calling",'
            ' "tool_calls": [{"name": "task", "id": "c1", "args": {}}]},'
            '{"type": "tool", "name": "task", "content": "Retrieved: Acme ACV is $2M."},'
            '{"type": "ai", "name": "deep_agent_v2_sales", "content": "Here is the pit'
            " [trace-size guard: original 99999 chars]"
        )
        ctx, final = _adapter_retrieval_fallback(
            {"request": "{}", "response": raw}, 8000,
        )
        self.assertIn("Acme ACV", ctx)
        self.assertTrue(final)


class TestSynthesizeSpansFromMessages(unittest.TestCase):
    def test_magneto_tools_become_span_tree(self):
        from services.trace_import_service import synthesize_spans_from_messages

        doc = {
            "trace_id": "t1",
            "spans": [],
            "extracted_input": "pitch Acme",
            "extracted_response": "Here is your Acme pitch.",
            "request": json.dumps({"messages": [{"role": "user", "content": "pitch Acme"}]}),
            "response": _magneto_response(
                "pitch Acme",
                "Here is your Acme pitch.",
                "Retrieved: Acme is a healthcare account with $2M ACV.",
            ),
        }
        spans = synthesize_spans_from_messages(doc)
        types = [s["span_type"] for s in spans]
        names = [s["name"] for s in spans]
        self.assertIn("AGENT", types)
        self.assertIn("TOOL", types)
        self.assertIn("task", names)
        tool = next(s for s in spans if s["span_type"] == "TOOL")
        self.assertIn("Acme is a healthcare account", tool["outputs"])
        self.assertTrue(tool.get("parent_id"))

    def test_ensure_trace_spans_leaves_existing_spans(self):
        from services.trace_import_service import ensure_trace_spans

        doc = {"spans": [{"span_id": "real", "span_type": "RETRIEVER", "name": "retriever"}]}
        out = ensure_trace_spans(doc)
        self.assertEqual(len(out["spans"]), 1)
        self.assertEqual(out["spans"][0]["span_id"], "real")


class _EvalCol:
    def __init__(self):
        self.docs = []

    def find(self, query=None, *a, **k):
        query = query or {}
        return [
            dict(d) for d in self.docs
            if all(d.get(k) == v for k, v in query.items() if k != "_id")
        ]

    def find_one(self, query, *a, **k):
        for d in self.find(query):
            return dict(d)
        return None

    def insert_one(self, doc):
        stored = dict(doc)
        stored["_id"] = "eval-1"
        self.docs.append(stored)

        class _R:
            inserted_id = "eval-1"

        return _R()

    def update_one(self, query, update):
        for d in self.docs:
            if d.get("_id") == query.get("_id"):
                if "$set" in update:
                    d.update(update["$set"])
                pushed = (update.get("$push") or {}).get("result")
                if pushed is not None:
                    d.setdefault("result", []).append(pushed)
                return


class _EvalDB:
    def __init__(self, traces, eval_col):
        self.traces = traces
        self.eval_col = eval_col

    def get_collection(self, name):
        if name == "eval_collection":
            return self.eval_col
        return _CursorCol(self.traces)


class _CursorCol:
    def __init__(self, docs):
        self.docs = docs

    def find(self, query, projection=None):
        matched = [d for d in self.docs if d.get("import_id") == query.get("import_id")]
        return _Sortable(matched)

    def find_one(self, query, *a, **k):
        for d in self.docs:
            if d.get("trace_id") == query.get("trace_id"):
                return dict(d)
        return None


class _Sortable:
    def __init__(self, docs):
        self.docs = list(docs)

    def sort(self, *a, **k):
        return self

    def limit(self, n):
        self.docs = self.docs[:n]
        return self

    def __iter__(self):
        return iter(self.docs)


class TestEvaluateImportWritesEvalCollection(unittest.TestCase):
    def test_writes_eval_visible_in_studio_and_monitoring(self):
        from services.llm_judge_service import LLMJudgeService
        from services.evaluation_lifecycle_service import (
            EvaluationLifecycleService,
            env_default_phase,
        )

        traces = [{
            "import_id": "imp-1",
            "trace_id": "t1",
            "extracted_input": "pitch Acme",
            "extracted_response": "Here is the pitch.",
            "request_preview": "pitch Acme",
            "timestamp": 1,
        }]
        eval_col = _EvalCol()
        svc = LLMJudgeService(_EvalDB(traces, eval_col))

        def _record(self, row, trace_svc, model, hallucination_mode, include_precision):
            return ({
                "trace_id": row["trace_id"],
                "faithfulness": {"score": 0.9, "reason": "ok", "status": "pass"},
                "hallucination": {"score": 1.0, "reason": "ok", "status": "pass"},
                "context_precision": {"score": 0.8, "reason": "1/1", "status": "pass"},
            }, 0)

        with patch(
            "services.llm_judge_service._faithfulness_trace_record", _record,
        ):
            out = svc.evaluate_import_faithfulness("imp-1", user_name="alice@example.com")

        self.assertEqual(out["evaluation_name"], "trace-faithfulness-imp-1")
        self.assertEqual(out["num_scored"], 1)
        stored = eval_col.docs[0]
        self.assertEqual(stored["user_name"], "alice@example.com")
        self.assertEqual(stored["lifecycle_phase"], env_default_phase())
        self.assertEqual(stored["question_set_id"], "imp-1")
        listed = EvaluationLifecycleService(eval_col).list_with_phase(
            user_name="alice@example.com", phase=env_default_phase(),
        )
        self.assertEqual(listed[0]["evaluation_name"], "trace-faithfulness-imp-1")


if __name__ == "__main__":
    unittest.main()
