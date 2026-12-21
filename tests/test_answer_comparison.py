"""User-triggered ground truth vs RAG answer comparison."""

from bson import ObjectId

from services.answer_comparison_service import (
    ANSWER_JUDGE_MODEL,
    AnswerComparisonError,
    compare_evaluation_answers,
    judge_prompt,
    parse_judge_verdict,
    readable_judge_reason,
)
from tests.conftest import FakeMongoDB


def test_parse_judge_verdict_reads_json():
    verdict = parse_judge_verdict(
        '{"winner": "rag_response", "reason": "Current answer is more complete."}'
    )
    assert verdict["winner"] == "rag_response"
    assert "complete" in verdict["reason"]


def test_parse_judge_verdict_reads_fenced_json_and_aliases():
    verdict = parse_judge_verdict(
        '```json\n{"winner": "Answer A", "reason": "Answer A is clearer than Answer B."}\n```'
    )
    assert verdict["winner"] == "groundtruth"
    assert verdict["reason"] == "Ground truth is clearer than RAG response."


def test_readable_judge_reason_uses_table_names():
    reason = readable_judge_reason(
        "Answer A is more comprehensive. Answer B has formatting issues."
    )
    assert reason == (
        "Ground truth is more comprehensive. RAG response has formatting issues."
    )
    assert "Answer A" not in reason
    assert "Answer B" not in reason


def test_judge_prompt_names_ground_truth_and_rag_response():
    prompt = judge_prompt("What is GTM?", "previous", "current")
    assert "Ground truth is the previous deployment's answer" in prompt
    assert "RAG response is the current deployment's answer" in prompt
    assert "Do not call them Answer A or Answer B." in prompt


def test_parse_judge_verdict_rejects_unknown_winner():
    try:
        parse_judge_verdict('{"winner": "maybe", "reason": "unsure"}')
    except ValueError as exc:
        assert "not recognized" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_compare_writes_winner_onto_the_selected_run():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    eval_id = ObjectId()
    older = [{
        "question_number": 1,
        "question": "What is GTM?",
        "groundtruth": "old answer",
        "rag_response": "also old",
    }]
    latest = [{
        "question_number": 1,
        "question": "What is GTM?",
        "groundtruth": "previous deployment answer",
        "rag_response": "<p>current deployment answer</p>",
        "answer_relevancy": {"score": 0.8},
    }]
    collection.insert_one({"_id": eval_id, "result": [older, latest]})

    def judge(question, groundtruth, rag_response):
        assert "previous deployment" in groundtruth
        assert "current deployment" in rag_response
        assert "<p>" not in rag_response
        return {
            "winner": "rag_response",
            "reason": "Answer B is better than Answer A.",
        }

    result = compare_evaluation_answers(collection, eval_id, judge=judge)

    assert result["result_index"] == 1
    assert result["judge_model"] == ANSWER_JUDGE_MODEL
    assert result["summary"] == {
        "groundtruth": 0,
        "rag_response": 1,
        "tie": 0,
        "failed": 0,
    }
    stored = collection.find_one({"_id": eval_id})
    compared = stored["result"][1][0]["answer_comparison"]
    assert compared["winner"] == "rag_response"
    assert compared["reason"] == "RAG response is better than Ground truth."
    assert compared["judge_model"] == ANSWER_JUDGE_MODEL
    assert stored["result"][1][0]["answer_relevancy"]["score"] == 0.8
    assert "answer_comparison" not in stored["result"][0][0]


def test_compare_keeps_going_when_one_row_fails():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    eval_id = ObjectId()
    collection.insert_one({
        "_id": eval_id,
        "result": [[
            {"question": "Q1", "groundtruth": "A", "rag_response": "B"},
            {"question": "Q2", "groundtruth": "", "rag_response": "B"},
            {"question": "Q3", "groundtruth": "A", "rag_response": "A"},
        ]],
    })

    def judge(question, groundtruth, rag_response):
        if question == "Q1":
            raise RuntimeError("judge timeout")
        return {"winner": "tie", "reason": "same"}

    result = compare_evaluation_answers(collection, str(eval_id), result_index=0, judge=judge)

    assert result["summary"]["failed"] == 2
    assert result["summary"]["tie"] == 1
    rows = result["rows"]
    assert rows[0]["answer_comparison"]["winner"] is None
    assert "timeout" in rows[0]["answer_comparison"]["reason"]
    assert rows[1]["answer_comparison"]["winner"] is None
    assert rows[2]["answer_comparison"]["winner"] == "tie"


def test_missing_evaluation_is_not_found():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    try:
        compare_evaluation_answers(collection, ObjectId(), judge=lambda *args: {})
    except AnswerComparisonError as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("expected AnswerComparisonError")
