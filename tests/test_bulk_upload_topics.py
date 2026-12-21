"""Bulk CSV topic assignment keeps the uploaded question and ground truth."""

import pandas as pd

from services.bulk_upload_service import BulkUploadService
from services.evaluation_service import overlay_topics_from_questions


def _service(fake_db, assigner):
    return BulkUploadService(db=fake_db, file_store=object(), topic_assigner=assigner)


def _seed_csv(fake_db, path, text):
    path.write_text(text)
    fake_db.get_collection("input_documents").insert_one({
        "collection_id": "c1",
        "folder_name": str(path),
        "file_id": "f1",
        "eval_collection": "Accuracy",
        "user_name": "u",
    })


def test_process_adds_topics_without_changing_question_or_groundtruth(fake_db, tmp_path):
    _seed_csv(
        fake_db,
        tmp_path / "qa.csv",
        "question,groundtruth\nWhat is leave?,Ten days\nHow do I reset a password?,Use the portal\n",
    )
    seen = {}

    def assigner(texts):
        seen["texts"] = list(texts)
        return {0: "leave", 1: "password"}

    result = _service(fake_db, assigner).process("c1")
    assert result["result_state"] == "SUCCESS"

    rows = list(fake_db.get_collection("generated_qna").find({"collection_id": "c1"}))
    rows.sort(key=lambda row: row["question_number"])
    assert [(row["question"], row["groundtruth"], row["topic_name"]) for row in rows] == [
        ("What is leave?", "Ten days", "leave"),
        ("How do I reset a password?", "Use the portal", "password"),
    ]
    assert "What is leave?" in seen["texts"][0]
    assert "Ten days" in seen["texts"][0]


def test_process_keeps_topic_already_present_in_the_csv(fake_db, tmp_path):
    _seed_csv(
        fake_db,
        tmp_path / "qa.csv",
        "question,groundtruth,topic_name\nWhat is leave?,Ten days,billing\n",
    )

    def assigner(texts):
        raise AssertionError("existing topics must not be remodeled")

    result = _service(fake_db, assigner).process("c1")
    assert result["result_state"] == "SUCCESS"
    row = fake_db.get_collection("generated_qna").find_one({"collection_id": "c1"})
    assert row["question"] == "What is leave?"
    assert row["groundtruth"] == "Ten days"
    assert row["topic_name"] == "billing"


def test_process_saves_rows_when_topic_modeling_fails(fake_db, tmp_path):
    _seed_csv(
        fake_db,
        tmp_path / "qa.csv",
        "question,groundtruth\nWhat is leave?,Ten days\n",
    )

    def assigner(texts):
        raise RuntimeError("embeddings down")

    result = _service(fake_db, assigner).process("c1")
    assert result["result_state"] == "SUCCESS"
    row = fake_db.get_collection("generated_qna").find_one({"collection_id": "c1"})
    assert row["question"] == "What is leave?"
    assert row["groundtruth"] == "Ten days"
    assert "topic_name" not in row


def test_backfill_fills_only_blank_bulk_topics(fake_db):
    questions = fake_db.get_collection("generated_qna")
    questions.insert_many([
        {
            "collection_id": "c1",
            "flag": "bulk",
            "question": "What is leave?",
            "groundtruth": "Ten days",
            "question_number": 1,
        },
        {
            "collection_id": "c1",
            "flag": "bulk",
            "question": "Already labeled",
            "groundtruth": "Keep me",
            "topic_name": "billing",
            "question_number": 2,
        },
        {
            "collection_id": "c1",
            "flag": "document",
            "question": "Document question",
            "groundtruth": "Document answer",
            "question_number": 3,
        },
    ])

    def assigner(texts):
        assert texts == ["What is leave?\nTen days"]
        return {0: "leave"}

    updated = _service(fake_db, assigner).backfill_missing_topics("c1")
    assert updated == {"updated": 1}

    blank = questions.find_one({"question": "What is leave?"})
    labeled = questions.find_one({"question": "Already labeled"})
    document = questions.find_one({"question": "Document question"})
    assert blank["topic_name"] == "leave"
    assert blank["groundtruth"] == "Ten days"
    assert labeled["topic_name"] == "billing"
    assert labeled["groundtruth"] == "Keep me"
    assert "topic_name" not in document
    assert document["question"] == "Document question"


def test_backfill_second_pass_does_not_call_the_model(fake_db):
    fake_db.get_collection("generated_qna").insert_one({
        "collection_id": "c1",
        "flag": "bulk",
        "question": "What is leave?",
        "groundtruth": "Ten days",
        "topic_name": "leave",
    })

    def assigner(texts):
        raise AssertionError("topics already stored")

    updated = _service(fake_db, assigner).backfill_missing_topics("c1")
    assert updated == {"updated": 0}


def test_overlay_fills_blank_eval_topic_from_question_set(fake_db):
    fake_db.get_collection("generated_qna").insert_many([
        {
            "question_set_id": "qs-1",
            "question_number": 1,
            "question": "What is leave?",
            "topic_name": "leave",
        },
        {
            "question_set_id": "qs-1",
            "question_number": 2,
            "question": "What is billing?",
            "topic_name": "billing",
        },
    ])
    rows = [
        {
            "question_number": 1,
            "question": "What is leave?",
            "groundtruth": "Ten days",
            "topic_name": None,
            "answer_correctness": {"score": 0.5},
        },
        {
            "question_number": 2.0,
            "question": "What is billing?",
            "groundtruth": "Invoice",
            "topic_name": "already-stored",
            "answer_correctness": {"score": 0.9},
        },
    ]

    overlay_topics_from_questions(fake_db, "qs-1", rows)

    assert rows[0]["topic_name"] == "leave"
    assert rows[0]["groundtruth"] == "Ten days"
    assert rows[0]["answer_correctness"]["score"] == 0.5
    assert rows[1]["topic_name"] == "already-stored"
    assert rows[1]["answer_correctness"]["score"] == 0.9


def test_nan_topic_cell_is_treated_as_missing():
    from services.bulk_upload_service import _blank_topic

    assert _blank_topic(pd.NA)
    assert _blank_topic(float("nan"))
    assert not _blank_topic("billing")
