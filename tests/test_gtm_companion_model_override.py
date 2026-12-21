"""ADR-032: model-override plumbing for GTM Companion — confirmed working
against the dev app; these tests cover the payload/threading on our side."""
from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from core import config

# Placeholder caller identity (deliberately not an email address).
_TEST_USER = "test-user"


class TestGtmCompanionConnectionHelpers(unittest.TestCase):
    def test_plain_and_legacy_ids_match(self):
        self.assertTrue(config.is_gtm_companion_connection("gtm_companion"))
        self.assertTrue(config.is_gtm_companion_connection("gtm_companion_dev"))
        self.assertFalse(config.is_gtm_companion_connection("claude:4.6"))
        self.assertFalse(config.is_gtm_companion_connection(""))
        self.assertFalse(config.is_gtm_companion_connection(None))

    def test_model_suffix_still_matches_gtm_companion(self):
        self.assertTrue(config.is_gtm_companion_connection("gtm_companion:claude-sonnet-4-6"))
        self.assertTrue(config.is_gtm_companion_connection("gtm_companion_dev:gpt-4o"))

    def test_model_override_extracted_only_for_gtm_companion(self):
        self.assertEqual(
            config.gtm_companion_model_override("gtm_companion:claude-sonnet-4-6"),
            "claude-sonnet-4-6",
        )
        self.assertIsNone(config.gtm_companion_model_override("gtm_companion"))
        self.assertIsNone(config.gtm_companion_model_override("claude:4.6"))
        self.assertIsNone(config.gtm_companion_model_override(""))


class _FakeWsMessage:
    def __init__(self, payload: dict):
        self._payload = payload

    def __str__(self):
        return json.dumps(self._payload)


class _FakeWebsocket:
    """Minimal async context manager/iterator mimicking `websockets.connect`."""

    def __init__(self, final_text: str):
        self.sent = []
        self._final_text = final_text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, data):
        self.sent.append(json.loads(data))

    def __aiter__(self):
        async def gen():
            yield json.dumps({
                "custom_outputs": {"message_status": "last_message", "message_type": "text"},
                "delta": {"content": self._final_text},
            })
        return gen()


class TestFetchGtmCompanionResponsePayload(unittest.TestCase):
    def _run(self, model):
        from services.evaluation_service import EvaluationService

        svc = EvaluationService.__new__(EvaluationService)  # skip __init__ (no Mongo)
        fake_ws = _FakeWebsocket("the answer")

        with patch.object(svc, "_get_gtm_oauth_token", return_value="tok"), \
             patch("services.evaluation_service.websockets.connect", return_value=fake_ws):
            result = asyncio.run(
                svc._fetch_gtm_companion_response("a question", _TEST_USER, model=model)
            )
        return result, fake_ws.sent[0]

    def test_no_model_omits_field(self):
        result, sent_payload = self._run(model=None)
        self.assertEqual(result, "the answer")
        self.assertNotIn("model", sent_payload)

    def test_model_override_included_in_payload(self):
        result, sent_payload = self._run(model="claude-sonnet-4-6")
        self.assertEqual(result, "the answer")
        self.assertEqual(sent_payload["model"], "claude-sonnet-4-6")


class TestRunEvaluationThreadsModelOverride(unittest.TestCase):
    def test_gtm_concurrent_receives_model_override(self):
        from services.evaluation_service import EvaluationService

        svc = EvaluationService.__new__(EvaluationService)
        svc.GTM_CONCURRENCY = 5

        with patch("services.evaluation_service._gather_gtm_responses", new=AsyncMock(return_value=({0: "ok"}, {}))) as gather:
            out = svc._get_responses_gtm_concurrent(
                [{"question": "q1", "groundtruth": "g1"}], _TEST_USER, model="claude-sonnet-4-6",
            )
        self.assertEqual(out, ({0: "ok"}, {}))
        gather.assert_called_once()
        _, _, called_user, called_model = gather.call_args.args[:4]
        self.assertEqual(called_user, _TEST_USER)
        self.assertEqual(called_model, "claude-sonnet-4-6")


class TestShouldStopChecksInsideLiveInvocation(unittest.TestCase):
    """Stop must take effect *inside* a single model's live invocation
    (between individual questions), not only between whole models —
    otherwise a slow model's in-flight questions make "Stop" appear to do
    nothing until the whole model finishes."""

    def test_fetch_one_gtm_response_short_circuits_when_stopped(self):
        import asyncio as _asyncio
        from services.evaluation_service import _fetch_one_gtm_response

        called = []

        class _Service:
            GTM_TIMEOUT_SECONDS = 10

            async def _fetch_gtm_companion_response(self, *a, **k):
                called.append(1)
                return "should not get here"

        sem = _asyncio.Semaphore(5)
        idx, answer, _elapsed = _asyncio.run(
            _fetch_one_gtm_response(
                _Service(), sem, 0, "q1", _TEST_USER, should_stop=lambda: True,
            )
        )
        self.assertEqual(answer, "error occured,cancelled")
        self.assertEqual(called, [])  # never made the actual network call

    def test_get_responses_gtm_concurrent_stops_between_questions(self):
        from services.evaluation_service import EvaluationService

        svc = EvaluationService.__new__(EvaluationService)
        svc.GTM_CONCURRENCY = 1  # force strictly sequential so should_stop is deterministic
        svc.GTM_TIMEOUT_SECONDS = 10
        svc.GTM_RESPONSE_RETRIES = 0
        svc.GTM_RETRY_DELAY_SECONDS = 0

        call_count = [0]

        async def fake_fetch(question, user_name, model=None):
            call_count[0] += 1
            return f"answer to {question}"

        svc._fetch_gtm_companion_response = fake_fetch

        docs = [
            {"question": f"q{i}", "groundtruth": "g"} for i in range(5)
        ]
        # Stop after the 2nd question has already started.
        out, _times = svc._get_responses_gtm_concurrent(
            docs, _TEST_USER, should_stop=lambda: call_count[0] >= 2,
        )
        self.assertLess(call_count[0], 5)
        cancelled = [v for v in out.values() if v == "error occured,cancelled"]
        self.assertTrue(cancelled)

    def test_collect_evaluation_responses_stops_mid_loop_for_sequential_path(self):
        from services.evaluation_service import EvaluationService

        svc = EvaluationService.__new__(EvaluationService)
        fetch_calls = []
        svc._fetch_rag_response = lambda **kwargs: (fetch_calls.append(kwargs["idx"]) or ("resp", "gt"))

        class _EvalCol:
            def __init__(self):
                self.pushed = []

            def bulk_write(self, updates):
                self.pushed.extend(updates)

        cursor = [
            {"question": f"q{i}", "groundtruth": "g", "question_number": i}
            for i in range(5)
        ]
        eval_col = _EvalCol()
        svc._collect_evaluation_responses(
            cursor=cursor, eval_id="507f1f77bcf86cd799439011", question_set_id="qs-1", connection="claude:4.6",
            user_name="u", gtm_responses={}, is_agentforce_eval=False,
            evaluation_collection=eval_col,
            should_stop=lambda: len(fetch_calls) >= 2,
        )
        self.assertLess(len(fetch_calls), 5)
        self.assertLess(len(eval_col.pushed), 5)


if __name__ == "__main__":
    unittest.main()
