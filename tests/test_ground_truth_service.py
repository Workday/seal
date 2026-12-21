"""
Tests for GroundTruthService (ADR-003).
"""

import json
import pytest
from unittest.mock import patch, MagicMock, PropertyMock
from datetime import datetime

import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.ground_truth_service import GroundTruthService

_PATCH_CHAT_DATABRICKS = "services.ground_truth_service.ChatDatabricks"


@pytest.fixture
def gt_svc(fake_db):
    """GroundTruthService with mocked ChatDatabricks."""
    with patch(_PATCH_CHAT_DATABRICKS):
        svc = GroundTruthService(db=fake_db)
    return svc


@pytest.fixture
def populated_db(fake_db, sample_qa_docs):
    """Fake DB pre-populated with QA docs."""
    collection = fake_db.get_collection("generated_qna")
    for doc in sample_qa_docs:
        collection.insert_one(doc)
    return fake_db


class TestCreateVersion:

    def test_create_version(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        result = svc.create_version("qs-001", "test-user")

        assert result["question_set_id"] == "qs-001"
        assert result["user_id"] == "test-user"
        assert result["question_count"] == 3
        assert result["status"] == "draft"
        assert "version_id" in result
        assert "avg_quality" in result
        assert "avg_coverage" in result
        assert result["changes_summary"]["added"] == 3  # first version

    def test_create_version_no_qa_pairs(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        with pytest.raises(ValueError, match="No QA pairs found"):
            svc.create_version("nonexistent", "user1")


class TestGetVersions:

    def test_get_versions(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        # Create two versions
        svc.create_version("qs-001", "test-user")
        svc.create_version("qs-001", "test-user")

        versions = svc.get_versions("qs-001")
        assert len(versions) == 2

    def test_get_versions_empty(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        versions = svc.get_versions("nonexistent")
        assert versions == []


class TestRestoreVersion:

    def test_restore_version(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        # Create a version snapshot
        version = svc.create_version("qs-001", "test-user")
        version_id = version["version_id"]

        # Delete current docs (simulate changes)
        qa_coll = populated_db.get_collection("generated_qna")
        qa_coll.delete_many({"question_set_id": "qs-001"})
        assert len(list(qa_coll.find({"question_set_id": "qs-001"}))) == 0

        # Restore
        result = svc.restore_version("qs-001", version_id, "test-user")
        assert result["status"] == "restored"
        assert result["restored_count"] == 3

        # Verify docs are back
        restored_docs = list(qa_coll.find({"question_set_id": "qs-001"}))
        assert len(restored_docs) == 3

    def test_restore_version_not_found(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        with pytest.raises(ValueError, match="not found"):
            svc.restore_version("qs-001", "nonexistent-version", "user1")


class TestCompareVersions:

    def test_compare_versions(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        # Create version 1
        v1 = svc.create_version("qs-001", "test-user")

        # Add a new QA pair
        qa_coll = populated_db.get_collection("generated_qna")
        qa_coll.insert_one({
            "question_set_id": "qs-001",
            "question": "New question?",
            "groundtruth": "New answer.",
            "user_name": "test-user",
            "quality": 0.8,
            "coverage": 0.7,
        })

        # Create version 2
        v2 = svc.create_version("qs-001", "test-user")

        result = svc.compare_versions(v1["version_id"], v2["version_id"])
        assert result["version_id_1"] == v1["version_id"]
        assert result["version_id_2"] == v2["version_id"]
        assert result["added_count"] >= 1
        assert "summary" in result

    def test_compare_versions_not_found(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        with pytest.raises(ValueError, match="not found"):
            svc.compare_versions("v1", "v2")


class TestFinalizeGroundTruth:

    def test_finalize_ground_truth(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        # Create a draft version first
        svc.create_version("qs-001", "test-user")

        result = svc.finalize_ground_truth("qs-001", "test-user")
        assert result["status"] == "finalized"
        assert result["question_count"] == 3
        assert "version_id" in result

        # Check the finalized version is stored
        ver_coll = populated_db.get_collection("ground_truth_versions")
        finalized = ver_coll.find_one({"version_id": result["version_id"]})
        assert finalized is not None
        assert finalized["status"] == "finalized"

    def test_finalize_no_qa_pairs(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        with pytest.raises(ValueError, match="No QA pairs found"):
            svc.finalize_ground_truth("nonexistent", "user1")


class TestIdentifyCoverageGaps:

    def test_identify_coverage_gaps(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        result = svc.identify_coverage_gaps("qs-001")
        assert result["question_set_id"] == "qs-001"
        assert result["total_topics"] == 3  # geography, astronomy, literature
        assert "gaps" in result
        assert "gap_count" in result

        # literature topic has coverage 0.6 < 0.7 and only 1 question < 2
        gap_topics = [g["topic_name"] for g in result["gaps"]]
        assert "literature" in gap_topics

    def test_identify_coverage_gaps_empty(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        result = svc.identify_coverage_gaps("nonexistent")
        assert result["gaps"] == []


class TestGenerateTargetedQA:

    def test_generate_targeted_qa(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)

        mock_llm = MagicMock()
        mock_resp = MagicMock()
        mock_resp.content = json.dumps([
            {"question": "What is AI?", "answer": "Artificial Intelligence"},
            {"question": "What is ML?", "answer": "Machine Learning"},
        ])
        mock_llm.invoke.return_value = mock_resp
        svc._llm = mock_llm

        chunks = ["AI and ML are related fields of computer science."]
        result = svc.generate_targeted_qa(chunks, topic_name="tech")

        assert len(result) == 2
        assert result[0]["question"] == "What is AI?"
        assert result[0]["groundtruth"] == "Artificial Intelligence"
        assert result[0]["topic_name"] == "tech"
        assert result[0]["request_type"] == "refinement"

    def test_generate_targeted_qa_empty_chunks(self, fake_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=fake_db)
        svc._llm = MagicMock()
        result = svc.generate_targeted_qa([], topic_name="empty")
        assert result == []


class TestRunIterativeRefinement:

    def test_run_iterative_refinement(self, populated_db):
        with patch(_PATCH_CHAT_DATABRICKS):
            svc = GroundTruthService(db=populated_db)

        # Mock LLM for QA generation and validation
        mock_llm = MagicMock()

        # First call: generate QA
        gen_resp = MagicMock()
        gen_resp.content = json.dumps([
            {"question": "New Q?", "answer": "New A."},
        ])

        # Second call: validate QA
        val_resp = MagicMock()
        val_resp.content = json.dumps([
            {"quality": 0.9, "coverage": 0.85, "grammatical_accuracy": 0.95},
        ])

        mock_llm.invoke.side_effect = [gen_resp, val_resp, gen_resp, val_resp, gen_resp, val_resp]
        svc._llm = mock_llm

        result = svc.run_iterative_refinement(
            question_set_id="qs-001",
            user_id="test-user",
            coverage_threshold=0.99,  # high threshold to force iterations
            quality_threshold=0.99,
            max_iterations=2,
        )

        assert "refinement_id" in result
        assert result["question_set_id"] == "qs-001"
        assert result["total_iterations"] <= 2
        assert len(result["iterations"]) > 0
        assert result["final_status"] in ("improved", "no_change", "threshold_met")

        # Verify refinement stored in DB
        ref_coll = populated_db.get_collection("refinement_history")
        stored = ref_coll.find_one({"refinement_id": result["refinement_id"]})
        assert stored is not None
