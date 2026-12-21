"""User-triggered judge across two or more selected evaluation runs."""

from bson import ObjectId

from services.run_judge_service import (
    RunJudgeError,
    judge_selected_runs,
    parse_run_judge_verdict,
)
from tests.conftest import FakeMongoDB


def test_parse_run_judge_verdict_matches_label_case_insensitively():
    verdict = parse_run_judge_verdict(
        '{"winner": "run 2", "reason": "More complete answer."}', ["Run 1", "Run 2"]
    )
    assert verdict["winner"] == "Run 2"
    assert "complete" in verdict["reason"]


def test_parse_run_judge_verdict_rejects_unknown_winner():
    try:
        parse_run_judge_verdict('{"winner": "Run 9", "reason": "?"}', ["Run 1", "Run 2"])
    except ValueError as exc:
        assert "not recognized" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_judge_selected_runs_writes_nothing_and_judges_each_question():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    eval_id = ObjectId()
    batch_a = [
        {"question_number": 1, "question": "Q1", "rag_response": "answer a1"},
        {"question_number": 2, "question": "Q2", "rag_response": "answer a2"},
    ]
    batch_b = [
        {"question_number": 1, "question": "Q1", "rag_response": "answer b1"},
        {"question_number": 2, "question": "Q2", "rag_response": "answer b2"},
    ]
    collection.insert_one({"_id": eval_id, "result": [batch_a, batch_b]})

    def judge(question, answers):
        if question == "Q1":
            raise RuntimeError("judge timeout")
        labels = [label for label, _ in answers]
        return {"winner": labels[-1], "reason": "Clearer answer."}

    result = judge_selected_runs(
        collection,
        eval_id,
        [
            {"result_index": 0, "label": "Run 1"},
            {"result_index": 1, "label": "Run 2"},
        ],
        judge=judge,
    )

    assert result["rows"][0]["winner"] is None
    assert "timeout" in result["rows"][0]["reason"]
    assert result["rows"][1]["winner"] == "Run 2"
    assert result["rows"][1]["reason"] == "Clearer answer."
    stored = collection.find_one({"_id": eval_id})
    assert stored["result"] == [batch_a, batch_b]


def test_judge_selected_runs_skips_question_with_fewer_than_two_answers():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    eval_id = ObjectId()
    batch_a = [{"question_number": 1, "question": "Q1", "rag_response": "answer a1"}]
    batch_b = [{"question_number": 1, "question": "Q1", "rag_response": ""}]
    collection.insert_one({"_id": eval_id, "result": [batch_a, batch_b]})

    result = judge_selected_runs(
        collection,
        eval_id,
        [
            {"result_index": 0, "label": "Run 1"},
            {"result_index": 1, "label": "Run 2"},
        ],
        judge=lambda *a: {},
    )

    assert result["rows"][0]["winner"] is None
    assert "Fewer than two" in result["rows"][0]["reason"]


def test_judge_selected_runs_requires_at_least_two_runs():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    try:
        judge_selected_runs(collection, ObjectId(), [{"result_index": 0, "label": "Run 1"}], judge=lambda *a: {})
    except RunJudgeError as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("expected RunJudgeError")


def test_judge_selected_runs_missing_evaluation_is_not_found():
    db = FakeMongoDB()
    collection = db.get_collection("eval_collection")
    try:
        judge_selected_runs(
            collection,
            ObjectId(),
            [{"result_index": 0, "label": "Run 1"}, {"result_index": 1, "label": "Run 2"}],
            judge=lambda *a: {},
        )
    except RunJudgeError as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("expected RunJudgeError")
