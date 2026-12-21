"""Canonical eval_results index — DeepEval must surface in Observability."""
from __future__ import annotations

from tests.conftest import FakeMongoDB
from services.eval_results_service import EvalResultsService


def _deepeval_eval_doc(**overrides):
    doc = {
        "_id": "eval-1",
        "evaluation_name": "rag-accuracy-run",
        "connection": "gtm_companion",
        "evaluation_timestamp": "2026-09-01",
        "result": [[
            {
                "question_number": 1,
                "accuracy_correctness_deepeval": {"score": 0.8},
                "answer_relevancy": {"score": 0.6},
            },
            {
                "question_number": 2,
                "accuracy_correctness_deepeval": {"score": 0.4},
                "answer_relevancy": {"score": 0.2},
            },
        ]],
    }
    doc.update(overrides)
    return doc


def test_summary_backfills_deepeval_when_only_llm_judge_is_indexed():
    db = FakeMongoDB()
    svc = EvalResultsService(db)
    svc.record(
        run_id="judge-1",
        engine="llm_judge",
        metrics={"faithfulness": 0.9},
        eval_target="agent",
        mean=0.9,
    )
    db.get_collection("eval_collection").insert_one(_deepeval_eval_doc())

    summary = svc.summary()

    assert "deepeval" in summary["engines"]
    assert "llm_judge" in summary["engines"]
    assert summary["engines"]["deepeval"]["count"] == 1
    assert summary["engines"]["deepeval"]["mean"] == 0.5  # (0.8+0.4+0.6+0.2)/4
    assert summary["total_rows"] == 2


def test_deepeval_faithfulness_rows_are_indexed():
    db = FakeMongoDB()
    svc = EvalResultsService(db)
    db.get_collection("eval_collection").insert_one({
        "_id": "faith-1",
        "evaluation_name": "trace-faithfulness-imp-1",
        "connection": "trace-import",
        "import_id": "imp-1",
        "result": [[{
            "faithfulness": {"score": 0.9},
            "hallucination": {"score": 0.1},
        }]],
    })

    summary = svc.summary()
    assert summary["engines"]["deepeval"]["count"] == 1
    assert summary["metric_means"]["faithfulness"] == 0.9
    indexed = svc.query(engine="deepeval")
    assert indexed[0]["eval_target"] == "agent"


def test_eval_target_filter_separates_rag_deepeval_from_agent_judge():
    db = FakeMongoDB()
    svc = EvalResultsService(db)
    svc.record(
        run_id="judge-1", engine="llm_judge",
        metrics={"score": 0.3}, eval_target="agent", mean=0.3,
    )
    db.get_collection("eval_collection").insert_one(_deepeval_eval_doc())

    rag = svc.summary(eval_target="rag")
    agent = svc.summary(eval_target="agent")

    assert "deepeval" in rag["engines"]
    assert "llm_judge" not in rag["engines"]
    assert "llm_judge" in agent["engines"]
    assert "deepeval" not in agent["engines"]


def test_deepeval_roll_up_ignores_question_number():
    db = FakeMongoDB()
    svc = EvalResultsService(db)
    db.get_collection("eval_collection").insert_one(_deepeval_eval_doc())

    summary = svc.summary()
    indexed = svc.query(engine="deepeval")

    assert "question_number" not in summary["metric_means"]
    assert set(summary["metric_means"]) == {
        "accuracy_correctness_deepeval", "answer_relevancy",
    }
    assert "question_number" not in (indexed[0].get("metrics") or {})


def test_deepeval_engine_mean_stays_in_unit_interval():
    db = FakeMongoDB()
    svc = EvalResultsService(db)
    db.get_collection("eval_results").insert_one({
        "engine": "deepeval",
        "eval_target": "rag",
        "mean": 15.494,
        "metrics": {
            "question_number": {"score": 30},
            "accuracy_correctness_deepeval": {"score": 0.8},
        },
    })

    summary = svc.summary()
    mean = summary["engines"]["deepeval"]["mean"]
    assert mean is not None
    assert 0.0 <= mean <= 1.0
    assert mean == 0.8
    assert "question_number" not in summary["metric_means"]
