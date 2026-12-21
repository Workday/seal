"""GTM Companion model selection stays off the default evaluation path."""

import pandas as pd
import pytest

from services.evaluation_service import (
    build_gtm_companion_payload,
    compare_gtm_model_runs,
    gtm_result_fields,
    metrics_frame_without_gtm_fields,
    resolve_gtm_model,
)


def test_payload_matches_today_when_no_model_is_chosen():
    payload = build_gtm_companion_payload("What is GTM?")
    assert "model" not in payload
    assert payload["temperature"] == 0.0
    assert payload["agentic_flag"] is False
    assert payload["isWorkflow"] is False
    assert payload["stream"] is True
    assert payload["messages"] == [{"role": "user", "content": "What is GTM?"}]


def test_payload_includes_model_only_when_selected():
    payload = build_gtm_companion_payload("What is GTM?", "databricks-claude-sonnet-5")
    assert payload["model"] == "databricks-claude-sonnet-5"


def test_blank_model_is_ignored():
    assert resolve_gtm_model(None) is None
    assert resolve_gtm_model("  ") is None


def test_unknown_model_is_rejected():
    with pytest.raises(ValueError, match="Unknown GTM Companion model"):
        resolve_gtm_model("not-a-real-model")


def test_known_model_is_accepted():
    assert resolve_gtm_model(" databricks-claude-sonnet-5 ") == "databricks-claude-sonnet-5"


def test_default_run_stores_measured_time_without_a_model_name():
    fields = gtm_result_fields(None, 1523.46)
    assert fields == {"response_time_ms": 1523.5}
    assert "gtm_model" not in fields


def test_named_model_still_stores_model_and_time():
    fields = gtm_result_fields("databricks-claude-sonnet-5", 800)
    assert fields["gtm_model"] == "databricks-claude-sonnet-5"
    assert fields["response_time_ms"] == 800.0


def test_missing_time_adds_nothing():
    assert gtm_result_fields(None, None) == {}


def test_scoring_frame_drops_comparison_columns():
    frame = pd.DataFrame(
        [{"question": "Q", "gtm_model": "m", "response_time_ms": 12.0, "_row_id": 0}]
    )
    scored = metrics_frame_without_gtm_fields(frame)
    assert list(scored.columns) == ["question", "_row_id"]
    assert "gtm_model" in frame.columns


def test_compare_lines_up_answers_time_and_quality():
    batches = [
        [
            {
                "question_number": 1,
                "question": "What is GTM?",
                "rag_response": "answer from sonnet",
                "gtm_model": "databricks-claude-sonnet-5",
                "response_time_ms": 1200,
                "answer_relevancy": 0.4,
            }
        ],
        [
            {
                "question_number": 1,
                "question": "What is GTM?",
                "rag_response": "answer from haiku",
                "gtm_model": "databricks-claude-3-7-sonnet",
                "response_time_ms": 800,
                "answer_relevancy": 0.9,
            }
        ],
    ]
    compared = compare_gtm_model_runs(batches)
    assert compared["model_a"] == "databricks-claude-sonnet-5"
    assert compared["model_b"] == "databricks-claude-3-7-sonnet"
    row = compared["rows"][0]
    assert row["answer_a"] == "answer from sonnet"
    assert row["answer_b"] == "answer from haiku"
    assert row["time_ms_a"] == 1200
    assert row["time_ms_b"] == 800
    assert row["quality_a"]["answer_relevancy"] == 0.4
    assert row["quality_b"]["answer_relevancy"] == 0.9


def test_default_runs_are_left_out_of_comparison():
    batches = [
        [{"question_number": 1, "question": "Q", "rag_response": "today"}],
        [
            {
                "question_number": 1,
                "question": "Q",
                "rag_response": "with model",
                "gtm_model": "databricks-claude-sonnet-5",
                "response_time_ms": 10,
                "answer_relevancy": 0.5,
            }
        ],
    ]
    compared = compare_gtm_model_runs(batches)
    assert compared["rows"] == []
    assert compared["model_b"] is None
