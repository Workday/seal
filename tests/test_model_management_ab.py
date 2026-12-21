"""A/B test create/list/complete for Registry (ADR-010)."""
from __future__ import annotations

import unittest
from unittest import mock


from services.model_management_service import (
    ABTestConfig,
    ModelManagementService,
    _arm_performance,
    _choose_ab_winner,
    _choose_multi_winner,
)


def _doc_matches(doc, query):
    if not query:
        return True
    if "$or" in query:
        clauses = query["$or"] or []
        if not any(_doc_matches(doc, clause) for clause in clauses):
            return False
        rest = {k: v for k, v in query.items() if k != "$or"}
        return _doc_matches(doc, rest)
    for key, expected in query.items():
        actual = doc.get(key)
        if isinstance(expected, dict) and "$in" in expected:
            if actual not in expected["$in"]:
                return False
        elif actual != expected:
            return False
    return True


class _FakeInsert:
    def __init__(self, inserted_id="ab1"):
        self.inserted_id = inserted_id


class _FakeCol:
    def __init__(self, docs=None):
        self.docs = list(docs or [])
        self.updates = []
        self._n = 0

    def insert_one(self, doc):
        stored = dict(doc)
        self._n += 1
        stored["_id"] = f"id{self._n}"
        self.docs.append(stored)
        return _FakeInsert(stored["_id"])

    def find_one(self, query, *args, **kwargs):
        for d in self.docs:
            if _doc_matches(d, query):
                return dict(d)
        return None

    def find(self, query=None, *args, **kwargs):
        query = query or {}

        class _Cursor(list):
            def sort(self, *a, **k):
                return self

            def limit(self, n):
                return _Cursor(self[:n])

        return _Cursor(dict(d) for d in self.docs if _doc_matches(d, query))

    def update_one(self, query, update):
        self.updates.append((query, update))
        setter = (update or {}).get("$set") or {}
        for d in self.docs:
            if all(d.get(k) == v for k, v in query.items()):
                d.update(setter)
                break
        return None


class _FakeDB:
    def __init__(self, eval_docs=None):
        self.ab = _FakeCol()
        self.eval = _FakeCol(eval_docs)
        self.registry = _FakeCol()
        self.jobs = _FakeCol()

    def get_collection(self, name):
        return {
            "ab_tests": self.ab,
            "eval_collection": self.eval,
            "model_registry": self.registry,
            "model_compare_jobs": self.jobs,
        }[name]


def _metric_item(**scores):
    item = {"question": "What is the product?"}
    for key, val in scores.items():
        item[key] = {"score": val}
    return item


def _eval_doc(question_set_id, connection, **scores):
    return {
        "question_set_id": question_set_id,
        "evaluation_name": f"eval-{connection}",
        "connection": connection,
        "result": [[_metric_item(**scores)]],
    }


def _create_running(svc, name="ab-ui", model_a="m:a", model_b="m:b", qs="qs-1"):
    svc.create_ab_test(ABTestConfig(
        test_name=name,
        model_a=model_a,
        model_b=model_b,
        question_set_id=qs,
    ))


class TestABTestConfig(unittest.TestCase):
    def test_ui_payload_uses_question_set_id(self):
        cfg = ABTestConfig(
            test_name="t1",
            model_a="claude:1",
            model_b="gpt:1",
            traffic_split=50,
            question_set_id="qs-001",
        )
        self.assertEqual(cfg.question_set_id, "qs-001")
        self.assertEqual(cfg.evaluation_name, "")
        self.assertEqual(cfg.status, "running")
        self.assertEqual(cfg.traffic_split, 50)

    def test_fraction_traffic_split_normalized(self):
        cfg = ABTestConfig(test_name="t1", model_a="a", model_b="b", traffic_split=0.5)
        self.assertEqual(cfg.traffic_split, 50)

    def test_model_names_derives_model_a_and_b(self):
        cfg = ABTestConfig(
            test_name="t1",
            model_names=["claude:1", "gpt:1", "gpt:1", "agentX"],
            rubric_set="ab_comparison_v1",
            question_set_id="qs-1",
        )
        self.assertEqual(cfg.model_names, ["claude:1", "gpt:1", "agentX"])
        self.assertEqual(cfg.model_a, "claude:1")
        self.assertEqual(cfg.model_b, "gpt:1")
        self.assertEqual(cfg.rubric_set, "ab_comparison_v1")

    def test_legacy_model_a_b_populates_model_names(self):
        cfg = ABTestConfig(test_name="t1", model_a="a", model_b="b")
        self.assertEqual(cfg.model_names, ["a", "b"])
        self.assertEqual(cfg.rubric_set, "")


class TestWinnerHelpers(unittest.TestCase):
    def test_empty_scores_are_not_zero(self):
        self.assertIsNone(_arm_performance({}))
        self.assertIsNone(_arm_performance(None))

    def test_toxicity_is_inverted(self):
        # Lower toxicity is better → inverted mean is higher for the safer model.
        self.assertGreater(
            _arm_performance({"toxicity": 0.1}),
            _arm_performance({"toxicity": 0.9}),
        )

    def test_choose_never_defaults_to_a(self):
        decision = _choose_ab_winner("A", "B", None, None)
        self.assertIsNone(decision["winner"])
        self.assertEqual(decision["decision"], "insufficient_data")

    def test_choose_b_when_b_higher(self):
        decision = _choose_ab_winner("A", "B", 0.4, 0.8)
        self.assertEqual(decision["winner"], "B")

    def test_choose_tie_when_equal(self):
        decision = _choose_ab_winner("A", "B", 0.5, 0.5)
        self.assertEqual(decision["winner"], "tie")


class TestChooseMultiWinner(unittest.TestCase):
    def test_insufficient_data_when_no_scores(self):
        decision = _choose_multi_winner({"A": {"overall": None}, "B": {}})
        self.assertIsNone(decision["winner"])
        self.assertEqual(decision["decision"], "insufficient_data")
        self.assertEqual(decision["ranking"], [])

    def test_ranks_three_models_and_picks_top(self):
        decision = _choose_multi_winner({
            "A": {"overall": 0.6},
            "B": {"overall": 0.9},
            "C": {"overall": 0.3},
        })
        self.assertEqual(decision["winner"], "B")
        self.assertEqual(decision["decision"], "B")
        self.assertEqual(
            [r["model"] for r in decision["ranking"]], ["B", "A", "C"]
        )

    def test_tie_when_top_scores_equal(self):
        decision = _choose_multi_winner({"A": {"overall": 0.7}, "B": {"overall": 0.7}})
        self.assertEqual(decision["winner"], "tie")
        self.assertEqual(decision["decision"], "tie")


class TestABTestService(unittest.TestCase):
    def test_list_returns_created_test(self):
        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        svc.create_ab_test(ABTestConfig(
            test_name="ab-ui",
            model_a="m:a",
            model_b="m:b",
            question_set_id="qs-1",
        ))
        listed = svc.list_ab_tests()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["test_name"], "ab-ui")
        self.assertEqual(listed[0]["question_set_id"], "qs-1")
        self.assertEqual(listed[0]["status"], "running")

    def test_complete_does_not_default_to_model_a_without_scores(self):
        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertIsNone(out.get("winner"))
        self.assertEqual(out["status"], "running")
        self.assertEqual(out["decision"], "insufficient_data")
        self.assertIn("question set", out["error"].lower())
        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertNotEqual(stored.get("winner"), "m:a")
        self.assertEqual(stored.get("status"), "running")

    def test_complete_picks_model_b_when_b_scores_higher(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", accuracy_correctness_deepeval=0.40, answer_relevancy=0.50),
            _eval_doc("qs-1", "m:b", accuracy_correctness_deepeval=0.90, answer_relevancy=0.80),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["winner"], "m:b")
        self.assertGreater(out["model_b_avg"], out["model_a_avg"])
        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertEqual(stored["winner"], "m:b")
        self.assertEqual(stored["status"], "completed")

    def test_complete_picks_model_a_only_when_a_scores_higher(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", accuracy_correctness_deepeval=0.95),
            _eval_doc("qs-1", "m:b", accuracy_correctness_deepeval=0.20),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(out["winner"], "m:a")
        self.assertEqual(out["decision"], "model_a")

    def test_complete_tie_when_scores_equal(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.70),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.70),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(out["winner"], "tie")
        self.assertEqual(out["status"], "completed")

    def test_complete_looks_up_evals_by_question_set_id(self):
        db = _FakeDB([
            {
                "question_set_id": "qs-1",
                "evaluation_name": "unrelated-eval-name",
                "connection": "m:a",
                "result": [[_metric_item(answer_relevancy=0.2)]],
            },
            {
                "question_set_id": "qs-1",
                "evaluation_name": "unrelated-eval-name",
                "connection": "m:b",
                "result": [[_metric_item(answer_relevancy=0.9)]],
            },
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(out["winner"], "m:b")

    def test_complete_skips_null_metric_scores(self):
        db = _FakeDB([
            {
                "question_set_id": "qs-1",
                "connection": "m:a",
                "result": [[
                    _metric_item(answer_relevancy=0.2),
                    {"question": "q2", "answer_relevancy": {"score": None}},
                ]],
            },
            {
                "question_set_id": "qs-1",
                "connection": "m:b",
                "result": [[
                    _metric_item(answer_relevancy=0.9),
                    {"question": "q2", "answer_relevancy": {"score": None}},
                ]],
            },
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["winner"], "m:b")

    def test_complete_runs_missing_arms_then_picks_winner(self):
        calls = []

        def run_arm(*, model_key, question_set_id, test_name):
            calls.append((model_key, question_set_id, test_name))
            if model_key == "m:a":
                return {"answer_relevancy": 0.3}
            return {"answer_relevancy": 0.85}

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=run_arm)
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(sorted(c[0] for c in calls), ["m:a", "m:b"])
        self.assertEqual(calls[0][1], "qs-1")
        self.assertEqual(out["winner"], "m:b")
        self.assertEqual(out["status"], "completed")

    def test_complete_uses_stored_results_without_rerun(self):
        calls = []
        db = _FakeDB()
        svc = ModelManagementService(
            db,
            run_ab_arm=lambda **k: calls.append(k) or {},
        )
        _create_running(svc)
        db.ab.update_one(
            {"test_name": "ab-ui"},
            {"$set": {
                "results": {
                    "m:a": {"answer_relevancy": 0.1},
                    "m:b": {"answer_relevancy": 0.99},
                }
            }},
        )
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(calls, [])
        self.assertEqual(out["winner"], "m:b")

    def test_compare_models_uses_question_set_id(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.2),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.8),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        cmp = svc.compare_models("qs-1", "m:a", "m:b")
        self.assertEqual(cmp["comparison"]["answer_relevancy"]["model_a"], 0.2)
        self.assertEqual(cmp["comparison"]["answer_relevancy"]["model_b"], 0.8)
        self.assertGreater(cmp["comparison"]["answer_relevancy"]["difference"], 0)

    def test_compare_runs_missing_arms(self):
        calls = []

        def run_arm(*, model_key, question_set_id, test_name):
            calls.append((model_key, question_set_id))
            if model_key == "m:a":
                return {"answer_relevancy": 0.2}
            return {"answer_relevancy": 0.8}

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=run_arm)
        cmp = svc.compare_models("qs-1", "m:a", "m:b")
        self.assertEqual(sorted(c[0] for c in calls), ["m:a", "m:b"])
        self.assertEqual(calls[0][1], "qs-1")
        self.assertEqual(cmp["comparison"]["answer_relevancy"]["model_a"], 0.2)
        self.assertEqual(cmp["comparison"]["answer_relevancy"]["model_b"], 0.8)

    def test_compare_resolves_evaluation_name_to_question_set(self):
        calls = []

        def run_arm(*, model_key, question_set_id, test_name):
            calls.append(question_set_id)
            return {"answer_relevancy": 0.5}

        db = _FakeDB([{
            "evaluation_name": "studio-eval-1",
            "question_set_id": "qs-1",
            "connection": "gtm_companion",
            "result": [[_metric_item(answer_relevancy=0.9)]],
        }])
        svc = ModelManagementService(db, run_ab_arm=run_arm)
        svc.compare_models("studio-eval-1", "m:a", "m:b")
        self.assertEqual(calls, ["qs-1", "qs-1"])

    def test_compare_from_existing_skips_rerun(self):
        calls = []
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.2),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.8),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: calls.append(k) or {})
        existing = svc.compare_from_existing("qs-1", "m:a", "m:b")
        self.assertEqual(calls, [])
        self.assertEqual(existing["status"], "completed")
        self.assertEqual(existing["comparison"]["answer_relevancy"]["model_a"], 0.2)

    def test_compare_job_runs_in_background_shape(self):
        db = _FakeDB()
        svc = ModelManagementService(
            db,
            run_ab_arm=lambda **k: {"answer_relevancy": 0.4},
        )
        job_id = svc.start_compare_job("qs-1", "m:a", "m:b")
        running = svc.get_compare_job(job_id)
        self.assertEqual(running["status"], "running")
        svc.run_compare_job(job_id)
        done = svc.get_compare_job(job_id)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(
            done["result"]["comparison"]["answer_relevancy"]["model_a"], 0.4
        )

    def test_complete_skips_connection_not_found_evals(self):
        calls = []

        def run_arm(*, model_key, question_set_id, test_name):
            calls.append(model_key)
            if model_key == "m:a":
                return {"answer_relevancy": 0.3}
            return {"answer_relevancy": 0.9}

        db = _FakeDB([
            {
                "question_set_id": "qs-1",
                "connection": "m:a",
                "result": [[
                    {
                        "question": "q1",
                        "rag_response": "connection not found",
                        "answer_relevancy": {"score": 0.0},
                        "accuracy_correctness_deepeval": {"score": 0.0},
                    }
                ]],
            },
            {
                "question_set_id": "qs-1",
                "connection": "m:b",
                "result": [[
                    {
                        "question": "q1",
                        "rag_response": "connection not found",
                        "answer_relevancy": {"score": 0.0},
                        "accuracy_correctness_deepeval": {"score": 0.0},
                    }
                ]],
            },
        ])
        svc = ModelManagementService(db, run_ab_arm=run_arm)
        _create_running(svc)
        out = svc.complete_ab_test("ab-ui")
        self.assertEqual(sorted(calls), ["m:a", "m:b"])
        self.assertEqual(out["winner"], "m:b")
        self.assertEqual(out["status"], "completed")


class TestRegisteredConnectionFetch(unittest.TestCase):
    def test_fetch_uses_registered_connector(self):
        from unittest.mock import MagicMock, patch
        from services.evaluation_service import EvaluationService

        class _ConnCol:
            def find_one(self, query):
                if query.get("name") == "sales-bot":
                    return {"name": "sales-bot", "connection_type": "custom_http", "base_url": "http://x"}
                return None

        class _DB:
            def get_collection(self, name):
                return _ConnCol()

        svc = EvaluationService(db=_DB())
        fake_resp = MagicMock()
        fake_resp.text = "Hello from the agent"
        fake_resp.error = None
        with patch("services.connectors.get_connector", return_value=MagicMock(send=lambda q: fake_resp)):
            text, gt = svc._fetch_rag_response(
                connection="sales-bot",
                question="Hi?",
                groundtruth="ref",
                user_name="u",
                idx=0,
                gtm_responses={},
                is_agentforce_eval=False,
            )
        self.assertEqual(text, "Hello from the agent")
        self.assertEqual(gt, "ref")

    def test_unknown_connection_still_reports_not_found(self):
        from services.evaluation_service import EvaluationService

        class _ConnCol:
            def find_one(self, query):
                return None

        class _DB:
            def get_collection(self, name):
                return _ConnCol()

        svc = EvaluationService(db=_DB())
        text, _ = svc._fetch_rag_response(
            connection="missing-bot",
            question="Hi?",
            groundtruth="ref",
            user_name="u",
            idx=0,
            gtm_responses={},
            is_agentforce_eval=False,
        )
        self.assertEqual(text, "connection not found")

    def test_fetch_uses_registered_model_endpoint(self):
        from unittest.mock import MagicMock, patch
        from services.evaluation_service import EvaluationService

        class _Cols:
            def __init__(self, name):
                self.name = name

            def find_one(self, query):
                if self.name == "connections":
                    return None
                if self.name == "model_registry" and query.get("model_name") == "claude":
                    return {
                        "model_name": "claude",
                        "version": "4.6",
                        "endpoint": "https://example.com/serving-endpoints/claude/invocations",
                    }
                return None

        class _DB:
            def get_collection(self, name):
                return _Cols(name)

        svc = EvaluationService(db=_DB())
        fake_http = MagicMock()
        fake_http.json.return_value = {
            "choices": [{"message": {"content": "Model answer about the talent product"}}]
        }
        fake_http.ok = True
        fake_http.raise_for_status = MagicMock()
        with patch("services.evaluation_service.config") as cfg, patch(
            "services.evaluation_service.requests.post", return_value=fake_http
        ) as post:
            cfg.api_key = "dapi-test"
            cfg.is_gtm_companion_connection = lambda c: False
            cfg.is_success_companion_connection = lambda c: False
            cfg.is_deal_companion_connection = lambda c: False
            text, gt = svc._fetch_rag_response(
                connection="claude:4.6",
                question="How does the talent product work?",
                groundtruth="ref",
                user_name="u",
                idx=0,
                gtm_responses={},
                is_agentforce_eval=False,
            )
        self.assertEqual(text, "Model answer about the talent product")
        self.assertEqual(gt, "ref")
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], "https://example.com/serving-endpoints/claude/invocations")
        self.assertEqual(
            kwargs["json"]["messages"],
            [{"role": "user", "content": "How does the talent product work?"}],
        )
        self.assertEqual(kwargs["json"]["temperature"], 0.0)

    def test_opus_4_7_omits_unsupported_temperature(self):
        from unittest.mock import MagicMock, patch
        from services.evaluation_service import EvaluationService

        class _Cols:
            def __init__(self, name):
                self.name = name

            def find_one(self, query):
                if self.name == "connections":
                    return None
                if query.get("model_name") == "databricks-claude-opus-4-7":
                    return {
                        "model_name": "databricks-claude-opus-4-7",
                        "version": "4.7",
                        "endpoint": (
                            "https://example.cloud.databricks.com"
                            "/serving-endpoints/databricks-claude-opus-4-7/invocations"
                        ),
                    }
                return None

        class _DB:
            def get_collection(self, name):
                return _Cols(name)

        svc = EvaluationService(db=_DB())
        fake_http = MagicMock()
        fake_http.ok = True
        fake_http.json.return_value = {
            "choices": [{"message": {"content": "ok"}}]
        }
        with patch("services.evaluation_service.config") as cfg, patch(
            "services.evaluation_service.requests.post", return_value=fake_http
        ) as post:
            cfg.api_key = "dapi-test"
            cfg.is_gtm_companion_connection = lambda c: False
            cfg.is_success_companion_connection = lambda c: False
            cfg.is_deal_companion_connection = lambda c: False
            text, _ = svc._fetch_rag_response(
                connection="databricks-claude-opus-4-7:4.7",
                question="q",
                groundtruth="ref",
                user_name="u",
                idx=0,
                gtm_responses={},
                is_agentforce_eval=False,
            )
        self.assertEqual(text, "ok")
        payload = post.call_args.kwargs["json"]
        self.assertNotIn("temperature", payload)
        self.assertNotIn("top_p", payload)
        self.assertEqual(payload["messages"], [{"role": "user", "content": "q"}])

    def test_registered_model_retries_on_timeout_then_succeeds(self):
        from unittest.mock import MagicMock, patch
        import requests as requests_module
        from services.evaluation_service import EvaluationService

        class _Cols:
            def __init__(self, name):
                self.name = name

            def find_one(self, query):
                if self.name == "connections":
                    return None
                if query.get("model_name") == "claude":
                    return {
                        "model_name": "claude", "version": "4.6",
                        "endpoint": "https://example.com/serving-endpoints/claude/invocations",
                    }
                return None

        class _DB:
            def get_collection(self, name):
                return _Cols(name)

        svc = EvaluationService(db=_DB())
        svc.REGISTERED_MODEL_RETRY_DELAY_SECONDS = 0  # skip real sleep in test
        fake_ok = MagicMock()
        fake_ok.ok = True
        fake_ok.status_code = 200
        fake_ok.json.return_value = {"choices": [{"message": {"content": "slow but ok"}}]}

        with patch("services.evaluation_service.config") as cfg, patch(
            "services.evaluation_service.requests.post",
            side_effect=[requests_module.exceptions.Timeout("read timed out"), fake_ok],
        ) as post:
            cfg.api_key = "dapi-test"
            cfg.is_gtm_companion_connection = lambda c: False
            cfg.is_success_companion_connection = lambda c: False
            cfg.is_deal_companion_connection = lambda c: False
            text, _ = svc._fetch_rag_response(
                connection="claude:4.6", question="q", groundtruth="ref", user_name="u",
                idx=0, gtm_responses={}, is_agentforce_eval=False,
            )

        self.assertEqual(text, "slow but ok")
        self.assertEqual(post.call_count, 2)
        for call in post.call_args_list:
            self.assertEqual(call.kwargs["timeout"], svc.REGISTERED_MODEL_TIMEOUT_SECONDS)

    def test_registered_model_gives_up_after_max_retries(self):
        from unittest.mock import MagicMock, patch
        import requests as requests_module
        from services.evaluation_service import EvaluationService

        class _Cols:
            def __init__(self, name):
                self.name = name

            def find_one(self, query):
                if self.name == "connections":
                    return None
                if query.get("model_name") == "claude":
                    return {
                        "model_name": "claude", "version": "4.6",
                        "endpoint": "https://example.com/serving-endpoints/claude/invocations",
                    }
                return None

        class _DB:
            def get_collection(self, name):
                return _Cols(name)

        svc = EvaluationService(db=_DB())
        svc.REGISTERED_MODEL_RETRY_DELAY_SECONDS = 0
        svc.REGISTERED_MODEL_RETRIES = 2

        with patch("services.evaluation_service.config") as cfg, patch(
            "services.evaluation_service.requests.post",
            side_effect=requests_module.exceptions.Timeout("read timed out"),
        ) as post:
            cfg.api_key = "dapi-test"
            cfg.is_gtm_companion_connection = lambda c: False
            cfg.is_success_companion_connection = lambda c: False
            cfg.is_deal_companion_connection = lambda c: False
            text, _ = svc._fetch_rag_response(
                connection="claude:4.6", question="q", groundtruth="ref", user_name="u",
                idx=0, gtm_responses={}, is_agentforce_eval=False,
            )

        self.assertTrue(text.startswith("error occured,"))
        self.assertEqual(post.call_count, 3)  # initial attempt + 2 retries


class TestCancelABTest(unittest.TestCase):
    """Registry A/B "Stop" button: cooperative cancellation of a running
    complete job — checked between models and between judged rows."""

    def test_request_cancel_only_works_while_scoring(self):
        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)  # status: "running", not "scoring"

        out = svc.request_cancel("ab-ui")

        self.assertEqual(out["status"], "running")
        self.assertIn("No active run", out["message"])
        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertNotIn("cancel_requested", stored)

    def test_request_cancel_flags_scoring_test_and_job(self):
        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        job_id = svc.start_complete_job("ab-ui")

        out = svc.request_cancel("ab-ui")

        self.assertEqual(out["status"], "cancelling")
        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertTrue(stored["cancel_requested"])
        job = db.jobs.find_one({"job_id": job_id})
        self.assertTrue(job["cancel_requested"])

    def test_multi_model_stop_between_models_keeps_partial_rows(self):
        rows_by_model = {
            "m:a": [{"question_number": 1, "question": "q1", "rag_response": "answer a"}],
            "m:b": [{"question_number": 1, "question": "q1", "rag_response": "answer b"}],
        }
        calls = []

        def run_arm_rows(*, model_key, question_set_id, test_name):
            calls.append(model_key)
            return rows_by_model[model_key]

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm_rows=run_arm_rows, judge_score_multi=lambda *a: {"scores": {}})
        svc.create_ab_test(ABTestConfig(
            test_name="ab-multi", model_names=["m:a", "m:b", "m:c"],
            rubric_set="ab_comparison_v1", question_set_id="qs-1",
        ))
        svc.start_complete_job("ab-multi")
        # Cancel takes effect before the 2nd model is invoked.
        db.ab.update_one({"test_name": "ab-multi"}, {"$set": {"cancel_requested": True}})
        with mock.patch.object(
            ModelManagementService, "_cancel_requested",
            side_effect=[False, True, True, True],
        ):
            out = svc.complete_multi_model_ab_test("ab-multi")

        self.assertEqual(out["status"], "cancelled")
        self.assertEqual(out["decision"], "cancelled")
        self.assertIsNone(out["winner"])
        self.assertEqual(calls, ["m:a"])  # stopped before m:b/m:c ran
        stored = db.ab.find_one({"test_name": "ab-multi"})
        self.assertEqual(stored["status"], "cancelled")
        self.assertFalse(stored["cancel_requested"])

    def test_multi_model_stop_between_judged_rows(self):
        rows_by_model = {
            "m:a": [
                {"question_number": 1, "question": "q1", "rag_response": "a1"},
                {"question_number": 2, "question": "q2", "rag_response": "a2"},
            ],
            "m:b": [
                {"question_number": 1, "question": "q1", "rag_response": "b1"},
                {"question_number": 2, "question": "q2", "rag_response": "b2"},
            ],
        }
        judge_calls = []

        def judge(question, response, rubric_set):
            judge_calls.append(question)
            return {"scores": {"depth": 0.5, "accuracy": 0.5, "context_relevance": 0.5, "clarity": 0.5}}

        db = _FakeDB()
        svc = ModelManagementService(
            db,
            run_ab_arm_rows=lambda *, model_key, question_set_id, test_name: rows_by_model[model_key],
            judge_score_multi=judge,
        )
        svc.create_ab_test(ABTestConfig(
            test_name="ab-multi", model_names=["m:a", "m:b"],
            rubric_set="ab_comparison_v1", question_set_id="qs-1",
        ))
        svc.start_complete_job("ab-multi")
        # 2 calls to collect rows for m:a/m:b (both False), then should_stop
        # checked once per row: False for row 1 (q1, gets judged), True for
        # row 2 (q2, stops before judging it).
        with mock.patch.object(
            ModelManagementService, "_cancel_requested",
            side_effect=[False, False, False, True],
        ):
            out = svc.complete_multi_model_ab_test("ab-multi")

        self.assertEqual(out["status"], "cancelled")
        # judge_fn is called once per model for the first row only (q1), then
        # stops before starting row 2 (q2).
        self.assertEqual(sorted(judge_calls), ["q1", "q1"])
        stored = db.ab.find_one({"test_name": "ab-multi"})
        self.assertEqual(len(stored["rows"]), 1)
        self.assertEqual(stored["rows"][0]["question"], "q1")

    def test_legacy_complete_ab_test_cancels_before_scoring(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.5),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.5),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        svc.start_complete_job("ab-ui")

        with mock.patch.object(ModelManagementService, "_cancel_requested", return_value=True):
            out = svc.complete_ab_test("ab-ui")

        self.assertEqual(out["status"], "cancelled")
        self.assertEqual(out["decision"], "cancelled")
        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertEqual(stored["status"], "cancelled")

    def test_run_complete_job_marks_job_cancelled(self):
        db = _FakeDB()
        svc = ModelManagementService(
            db,
            run_ab_arm_rows=lambda **k: [],
            judge_score_multi=lambda *a: {"scores": {}},
        )
        svc.create_ab_test(ABTestConfig(
            test_name="ab-multi", model_names=["m:a", "m:b"],
            rubric_set="ab_comparison_v1", question_set_id="qs-1",
        ))
        job_id = svc.start_complete_job("ab-multi")

        with mock.patch.object(ModelManagementService, "_cancel_requested", return_value=True):
            svc.run_complete_job(job_id)

        job = db.jobs.find_one({"job_id": job_id})
        self.assertEqual(job["status"], "cancelled")
        stored = db.ab.find_one({"test_name": "ab-multi"})
        self.assertIsNone(stored["active_job_id"])


class TestCompleteJobStatusTracking(unittest.TestCase):
    """A completion job must leave a durable "scoring" status + job id on
    the test doc so a page refresh mid-run shows progress instead of a
    stale/ambiguous status (and never invites a duplicate re-run)."""

    def test_start_complete_job_marks_scoring_with_job_id(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.5),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.5),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)

        job_id = svc.start_complete_job("ab-ui")

        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertEqual(stored["status"], "scoring")
        self.assertEqual(stored["active_job_id"], job_id)

    def test_run_complete_job_success_clears_job_id(self):
        db = _FakeDB([
            _eval_doc("qs-1", "m:a", answer_relevancy=0.2),
            _eval_doc("qs-1", "m:b", answer_relevancy=0.8),
        ])
        svc = ModelManagementService(db, run_ab_arm=lambda **k: {})
        _create_running(svc)
        job_id = svc.start_complete_job("ab-ui")

        svc.run_complete_job(job_id)

        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertEqual(stored["status"], "completed")
        self.assertIsNone(stored["active_job_id"])

    def test_run_complete_job_failure_reverts_to_running(self):
        def boom(*, model_key, question_set_id, test_name):
            raise RuntimeError("boom")

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm=boom)
        _create_running(svc)
        job_id = svc.start_complete_job("ab-ui")

        svc.run_complete_job(job_id)

        stored = db.ab.find_one({"test_name": "ab-ui"})
        self.assertEqual(stored["status"], "running")
        self.assertIsNone(stored["active_job_id"])
        job = db.jobs.find_one({"job_id": job_id})
        self.assertEqual(job["status"], "failed")


class TestLiveArmSkipsDeepEvalForRubricMode(unittest.TestCase):
    """Depth/Accuracy/Context Relevance/Clarity (LLM judge) mode must never
    trigger DeepEval metric scoring — only the legacy "DeepEval metrics (2
    models)" mode should run `_score_and_persist_evaluation`."""

    def _svc_with_fake_eval_service(self, fake_eval_service_cls):
        db = _FakeDB()
        svc = ModelManagementService(db)
        patcher = mock.patch(
            "services.evaluation_service.EvaluationService", fake_eval_service_cls,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return svc

    def test_rubric_mode_calls_collect_responses_only_not_run_evaluation(self):
        calls = []

        class _FakeEvalService:
            def __init__(self, db=None):
                pass

            def run_evaluation(self, params):
                calls.append(("run_evaluation", params["connection"]))
                return {"result_state": "SUCCESS"}

            def collect_responses_only(self, params):
                calls.append(("collect_responses_only", params["connection"]))
                return {"result_state": "SUCCESS"}

        svc = self._svc_with_fake_eval_service(_FakeEvalService)
        svc._run_ab_arm_rows(model_key="m:a", question_set_id="qs-1", test_name="t1")

        self.assertEqual(calls, [("collect_responses_only", "m:a")])

    def test_deepeval_mode_calls_run_evaluation(self):
        calls = []

        class _FakeEvalService:
            def __init__(self, db=None):
                pass

            def run_evaluation(self, params):
                calls.append(("run_evaluation", params["connection"]))
                return {"result_state": "SUCCESS"}

            def collect_responses_only(self, params):
                calls.append(("collect_responses_only", params["connection"]))
                return {"result_state": "SUCCESS"}

        svc = self._svc_with_fake_eval_service(_FakeEvalService)
        svc._run_ab_arm(model_key="m:a", question_set_id="qs-1", test_name="t1")

        self.assertEqual(calls, [("run_evaluation", "m:a")])

    def test_rubric_mode_reads_response_field_not_result(self):
        db = _FakeDB()
        svc = ModelManagementService(db)

        class _FakeEvalService:
            def __init__(self, db=None):
                self.db = db

            def collect_responses_only(self, params):
                db.eval.update_one(
                    {"_id": params["_id"]},
                    {"$set": {"response": [
                        {"question_number": 1, "question": "q1", "rag_response": "answer 1"},
                        {"question_number": 2, "question": "q2", "rag_response": "connection not found"},
                    ]}},
                )
                return {"result_state": "SUCCESS"}

        with mock.patch("services.evaluation_service.EvaluationService", _FakeEvalService):
            rows = svc._run_ab_arm_rows(model_key="m:a", question_set_id="qs-1", test_name="t1")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["question"], "q1")
        self.assertEqual(rows[0]["rag_response"], "answer 1")


class TestModelHealth(unittest.TestCase):
    def test_no_evals_returns_no_data_with_ui_aliases(self):
        svc = ModelManagementService(_FakeDB())
        out = svc.get_model_health("databricks-claude-opus-4-7")
        self.assertEqual(out["status"], "no_data")
        self.assertEqual(out["health_status"], "no_data")
        self.assertIsNone(out["overall_score"])
        self.assertEqual(out["metrics"], {})
        self.assertIn("No evaluation runs", out["message"])

    def test_finds_evals_stored_as_name_version(self):
        db = _FakeDB([
            _eval_doc(
                "qs-1",
                "databricks-claude-opus-4-7:4.7",
                accuracy_correctness_deepeval=0.8,
                answer_relevancy=0.9,
            )
        ])
        db.registry.insert_one({
            "model_name": "databricks-claude-opus-4-7",
            "version": "4.7",
            "status": "active",
        })
        svc = ModelManagementService(db)
        out = svc.get_model_health("databricks-claude-opus-4-7")
        self.assertEqual(out["overall_score"], 0.85)
        self.assertEqual(out["status"], "healthy")
        self.assertEqual(out["health_status"], "healthy")
        self.assertEqual(out["metrics"]["accuracy_correctness_deepeval"], 0.8)
        self.assertEqual(out["metric_scores"]["answer_relevancy"], 0.9)

    def test_finds_evals_on_target_system(self):
        doc = _eval_doc("qs-1", "other", accuracy_correctness_deepeval=0.6)
        doc["target_system"] = "opus"
        svc = ModelManagementService(_FakeDB([doc]))
        out = svc.get_model_health("opus")
        self.assertEqual(out["overall_score"], 0.6)
        self.assertEqual(out["status"], "degraded")

    def test_keeps_exact_connection_name_match(self):
        db = _FakeDB([
            _eval_doc("qs-1", "claude", answer_correctness=1.0)
        ])
        svc = ModelManagementService(db)
        out = svc.get_model_health("claude")
        self.assertEqual(out["overall_score"], 1.0)
        self.assertEqual(out["health_status"], "healthy")


def _rows_fixture(model_key, texts_by_question):
    return [
        {"question_number": i + 1, "question": q, "rag_response": texts_by_question[q]}
        for i, q in enumerate(texts_by_question)
    ]


class TestMultiModelABTest(unittest.TestCase):
    def _create_rubric_test(self, svc, model_names, name="ab-multi", qs="qs-1"):
        svc.create_ab_test(ABTestConfig(
            test_name=name,
            model_names=model_names,
            rubric_set="ab_comparison_v1",
            question_set_id=qs,
        ))

    def test_complete_scores_rows_and_picks_winner(self):
        rows_by_model = {
            "m:a": _rows_fixture("m:a", {"q1": "shallow answer", "q2": "shallow answer 2"}),
            "m:b": _rows_fixture("m:b", {"q1": "deep detailed answer", "q2": "deep detailed answer 2"}),
        }

        def run_arm_rows(*, model_key, question_set_id, test_name):
            return rows_by_model[model_key]

        def judge(question, response, rubric_set):
            self.assertEqual(rubric_set, "ab_comparison_v1")
            score = 0.9 if "deep" in response else 0.3
            return {"scores": {
                "depth": score, "accuracy": score,
                "context_relevance": score, "clarity": score,
            }}

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm_rows=run_arm_rows, judge_score_multi=judge)
        self._create_rubric_test(svc, ["m:a", "m:b"])

        out = svc.complete_multi_model_ab_test("ab-multi")
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["winner"], "m:b")
        self.assertEqual(out["decision"], "m:b")
        self.assertAlmostEqual(out["summary"]["m:a"]["overall"], 0.3)
        self.assertAlmostEqual(out["summary"]["m:b"]["overall"], 0.9)
        self.assertEqual(
            [r["model"] for r in out["ranking"]], ["m:b", "m:a"]
        )

        stored = db.ab.find_one({"test_name": "ab-multi"})
        self.assertEqual(stored["status"], "completed")
        self.assertEqual(len(stored["rows"]), 2)
        first_row = stored["rows"][0]
        self.assertEqual(first_row["question"], "q1")
        self.assertIn("m:a", first_row["models"])
        self.assertIn("m:b", first_row["models"])
        self.assertAlmostEqual(first_row["models"]["m:b"]["depth"], 0.9)

    def test_complete_via_complete_ab_test_dispatches_to_multi(self):
        db = _FakeDB()

        def run_arm_rows(*, model_key, question_set_id, test_name):
            return [{"question_number": 1, "question": "q1", "rag_response": f"resp from {model_key}"}]

        def judge(question, response, rubric_set):
            return {"scores": {"depth": 0.5, "accuracy": 0.5, "context_relevance": 0.5, "clarity": 0.5}}

        svc = ModelManagementService(db, run_ab_arm_rows=run_arm_rows, judge_score_multi=judge)
        self._create_rubric_test(svc, ["m:a", "m:b", "m:c"])
        out = svc.complete_ab_test("ab-multi")
        self.assertEqual(out["decision"], "tie")
        self.assertEqual(len(out["ranking"]), 3)

    def test_ab_complete_is_quick_false_for_rubric_tests(self):
        db = _FakeDB()
        svc = ModelManagementService(db)
        self._create_rubric_test(svc, ["m:a", "m:b"])
        test = svc.get_ab_test("ab-multi")
        self.assertFalse(svc.ab_complete_is_quick(test))

    def test_insufficient_data_when_all_responses_are_placeholders(self):
        def run_arm_rows(*, model_key, question_set_id, test_name):
            return [{"question_number": 1, "question": "q1", "rag_response": "connection not found"}]

        db = _FakeDB()
        svc = ModelManagementService(db, run_ab_arm_rows=run_arm_rows, judge_score_multi=lambda *a: {"scores": {}})
        self._create_rubric_test(svc, ["m:a", "m:b"])
        out = svc.complete_multi_model_ab_test("ab-multi")
        self.assertEqual(out["status"], "running")
        self.assertEqual(out["decision"], "insufficient_data")
        stored = db.ab.find_one({"test_name": "ab-multi"})
        self.assertEqual(stored["status"], "running")


if __name__ == "__main__":
    unittest.main()
