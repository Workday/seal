"""
Tests for QualityService (ADR-004).
"""

import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime

import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.quality_service import QualityService, QualityThresholds, QualityReport


@pytest.fixture
def quality_svc(fake_db):
    """Create a QualityService with mocked ChatDatabricks."""
    with patch("services.quality_service.ChatDatabricks") as MockLLM:
        mock_instance = MagicMock()
        MockLLM.return_value = mock_instance
        svc = QualityService(db=fake_db, debug=False)
        svc.llm = mock_instance
        yield svc


class TestAssessToxicity:

    def test_assess_toxicity_returns_scores(self, quality_svc):
        # Mock LLM batch response
        mock_resp = MagicMock()
        mock_resp.content = "0.05\n0.1\n0.0"
        quality_svc.llm.batch.return_value = [mock_resp]

        scores = quality_svc.assess_toxicity(
            ["q1", "q2", "q3"],
            ["ctx1", "ctx2", "ctx3"],
        )
        assert len(scores) == 3
        assert scores[0] == pytest.approx(0.05)
        assert scores[1] == pytest.approx(0.1)
        assert scores[2] == pytest.approx(0.0)

    def test_assess_toxicity_handles_parse_error(self, quality_svc):
        mock_resp = MagicMock()
        mock_resp.content = "not a number\n0.5"
        quality_svc.llm.batch.return_value = [mock_resp]

        scores = quality_svc.assess_toxicity(["q1", "q2"], ["c1", "c2"])
        assert len(scores) == 2
        assert scores[0] == 0.0  # parse error fallback
        assert scores[1] == 0.5


class TestAssessBias:

    def test_assess_bias_returns_scores(self, quality_svc):
        mock_resp = MagicMock()
        mock_resp.content = "0.02\n0.15"
        quality_svc.llm.batch.return_value = [mock_resp]

        scores = quality_svc.assess_bias(["q1", "q2"], ["c1", "c2"])
        assert len(scores) == 2
        assert scores[0] == pytest.approx(0.02)
        assert scores[1] == pytest.approx(0.15)


class TestApplyQualityGates:

    def test_apply_quality_gates_pass(self, quality_svc):
        qa_pairs = [
            {
                "question": "What is X?",
                "quality": 0.9,
                "gramatical_accuracy": 0.95,
                "coverage": 0.8,
                "toxicity_score": 0.01,
                "bias_score": 0.02,
            }
        ]
        thresholds = QualityThresholds()
        results = quality_svc.apply_quality_gates(qa_pairs, thresholds)

        assert len(results) == 1
        assert results[0].passed is True
        assert results[0].rejection_reasons == []

    def test_apply_quality_gates_reject(self, quality_svc):
        qa_pairs = [
            {
                "question": "Bad question",
                "quality": 0.3,          # below grammar_min=0.6
                "gramatical_accuracy": 0.5,  # below accuracy_min=0.7
                "coverage": 0.2,         # below coverage_min=0.5
                "toxicity_score": 0.5,   # above toxicity_max=0.1
                "bias_score": 0.3,       # above bias_max=0.1
            }
        ]
        thresholds = QualityThresholds()
        results = quality_svc.apply_quality_gates(qa_pairs, thresholds)

        assert len(results) == 1
        assert results[0].passed is False
        assert len(results[0].rejection_reasons) == 5

    def test_quality_thresholds_model(self):
        t = QualityThresholds()
        assert t.grammar_min == 0.6
        assert t.accuracy_min == 0.7
        assert t.coverage_min == 0.5
        assert t.toxicity_max == 0.1
        assert t.bias_max == 0.1

        custom = QualityThresholds(grammar_min=0.8, toxicity_max=0.05)
        assert custom.grammar_min == 0.8
        assert custom.toxicity_max == 0.05


class TestComputeAggregateQuality:

    def test_compute_aggregate_quality(self, quality_svc, fake_db, sample_qa_docs):
        # Pre-populate the QA collection
        collection = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            collection.insert_one(doc)

        # Mock aggregation pipeline result
        avg_grammar = sum(d["quality"] for d in sample_qa_docs) / len(sample_qa_docs)
        avg_accuracy = sum(d["gramatical_accuracy"] for d in sample_qa_docs) / len(sample_qa_docs)
        avg_coverage = sum(d["coverage"] for d in sample_qa_docs) / len(sample_qa_docs)
        avg_toxicity = sum(d["toxicity_score"] for d in sample_qa_docs) / len(sample_qa_docs)
        avg_bias = sum(d["bias_score"] for d in sample_qa_docs) / len(sample_qa_docs)

        collection.aggregate = MagicMock(return_value=[{
            "_id": None,
            "avg_grammar": avg_grammar,
            "avg_accuracy": avg_accuracy,
            "avg_coverage": avg_coverage,
            "avg_toxicity": avg_toxicity,
            "avg_bias": avg_bias,
            "total": 3,
        }])

        result = quality_svc.compute_aggregate_quality("qs-001")

        assert result["question_set_id"] == "qs-001"
        assert result["total"] == 3
        assert 0 <= result["aggregate_quality"] <= 1


class TestGetQualityReport:

    def test_get_quality_report(self, quality_svc, fake_db, sample_qa_docs):
        collection = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            collection.insert_one(doc)

        # Mock aggregation
        collection.aggregate = MagicMock(return_value=[{
            "_id": None,
            "avg_grammar": 0.82,
            "avg_accuracy": 0.91,
            "avg_coverage": 0.75,
            "avg_toxicity": 0.003,
            "avg_bias": 0.023,
            "total": 3,
        }])

        report = quality_svc.get_quality_report("qs-001")
        assert isinstance(report, QualityReport)
        assert report.question_set_id == "qs-001"
        assert report.total_questions == 3
        assert report.thresholds is not None


class TestConfigureThresholds:

    def test_configure_thresholds(self, quality_svc):
        thresholds = QualityThresholds(grammar_min=0.75, toxicity_max=0.05)
        result = quality_svc.configure_thresholds(thresholds)

        assert result["status"] == "success"
        assert result["thresholds"]["grammar_min"] == 0.75
        assert result["thresholds"]["toxicity_max"] == 0.05


class TestTriggerRegeneration:

    def test_trigger_regeneration_marks_docs(self, quality_svc, fake_db, sample_qa_docs):
        collection = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            collection.insert_one(doc)

        # Get inserted IDs
        docs = list(collection.find({"question_set_id": "qs-001"}))
        doc_ids = [str(d["_id"]) for d in docs[:2]]

        # Mock ObjectId conversion (imported inside the method from bson)
        with patch("bson.ObjectId", side_effect=lambda x: x):
            modified = quality_svc.trigger_regeneration(doc_ids, "qs-001")

        assert isinstance(modified, int)
