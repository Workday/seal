"""
Tests for CoverageService (ADR-005).
"""

import numpy as np
import pytest
from unittest.mock import patch, MagicMock

import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.coverage_service import CoverageService


class TestGetEmbeddings:
    """Tests for CoverageService.get_embeddings."""

    def test_get_embeddings_calls_endpoint(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2, 0.3], "index": 0},
                {"embedding": [0.4, 0.5, 0.6], "index": 1},
            ]
        }
        mock_response.raise_for_status = MagicMock()

        with patch("services.coverage_service.requests.post", return_value=mock_response) as mock_post:
            result = svc.get_embeddings(["hello", "world"])

            mock_post.assert_called_once()
            call_args = mock_post.call_args
            assert "Bearer test-token" in call_args.kwargs.get("headers", {}).get("Authorization", "")
            assert call_args.kwargs["json"] == {"input": ["hello", "world"]}

        assert isinstance(result, np.ndarray)
        assert result.shape == (2, 3)
        np.testing.assert_array_almost_equal(result[0], [0.1, 0.2, 0.3])

    def test_get_embeddings_empty_input(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        result = svc.get_embeddings([])
        assert isinstance(result, np.ndarray)
        assert result.size == 0


class TestComputeDistanceMatrix:
    """Tests for CoverageService.compute_distance_matrix."""

    def test_compute_distance_matrix_cosine(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa = np.array([[1.0, 0.0], [0.0, 1.0]])
        corpus = np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]])

        result = svc.compute_distance_matrix(qa, corpus, metric="cosine")
        assert result.shape == (2, 3)
        # Distance of identical vectors should be ~0
        assert result[0, 0] == pytest.approx(0.0, abs=1e-6)
        assert result[1, 1] == pytest.approx(0.0, abs=1e-6)
        # Distance of orthogonal vectors should be ~1
        assert result[0, 1] == pytest.approx(1.0, abs=1e-6)

    def test_compute_distance_matrix_euclidean(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa = np.array([[0.0, 0.0]])
        corpus = np.array([[3.0, 4.0]])

        result = svc.compute_distance_matrix(qa, corpus, metric="euclidean")
        assert result.shape == (1, 1)
        assert result[0, 0] == pytest.approx(5.0, abs=1e-6)

    def test_compute_distance_matrix_manhattan(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa = np.array([[0.0, 0.0]])
        corpus = np.array([[3.0, 4.0]])

        result = svc.compute_distance_matrix(qa, corpus, metric="manhattan")
        assert result.shape == (1, 1)
        assert result[0, 0] == pytest.approx(7.0, abs=1e-6)

    def test_compute_distance_matrix_invalid_metric(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa = np.array([[1.0, 0.0]])
        corpus = np.array([[0.0, 1.0]])
        with pytest.raises(ValueError, match="Unsupported metric"):
            svc.compute_distance_matrix(qa, corpus, metric="hamming")


class TestCalculateCoverage:
    """Tests for CoverageService.calculate_coverage."""

    def test_calculate_coverage_stores_results(self, fake_db, token_provider, sample_qa_docs):
        svc = CoverageService(db=fake_db, token_provider=token_provider)

        # Populate the QA collection
        collection = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            collection.insert_one(doc)

        # Mock embeddings
        qa_emb = np.array([[1.0, 0.0, 0.0]] * 3)
        corpus_emb = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

        with patch.object(svc, "get_embeddings", side_effect=[qa_emb, corpus_emb]):
            result = svc.calculate_coverage("qs-001", ["chunk1", "chunk2"], metric="cosine")

        assert result["question_set_id"] == "qs-001"
        assert result["metric"] == "cosine"
        assert result["num_qa_pairs"] == 3
        assert result["num_corpus_chunks"] == 2
        assert len(result["per_chunk_scores"]) == 2
        assert "overall_coverage" in result
        assert "calculated_at" in result

        # Verify persisted to coverage_results
        cov_coll = fake_db.get_collection("coverage_results")
        stored = cov_coll.find_one({"question_set_id": "qs-001", "metric": "cosine"})
        assert stored is not None

    def test_calculate_coverage_no_qa_pairs(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        with pytest.raises(ValueError, match="No Q/A pairs found"):
            svc.calculate_coverage("nonexistent", ["chunk"])


class TestDetectMissedContext:
    """Tests for CoverageService.detect_missed_context."""

    def test_detect_missed_context_with_low_threshold(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        scores = [0.9, 0.8, 0.3, 0.6, 0.95]

        missed = svc.detect_missed_context(scores, threshold=0.5)
        assert len(missed) == 1
        assert missed[0]["chunk_index"] == 2
        assert missed[0]["score"] == 0.3

    def test_detect_missed_context_with_high_threshold(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        scores = [0.9, 0.8, 0.3, 0.6, 0.95]

        missed = svc.detect_missed_context(scores, threshold=0.85)
        # Chunks with score < 0.85: indices 1 (0.8), 2 (0.3), 3 (0.6)
        assert len(missed) == 3
        indices = [m["chunk_index"] for m in missed]
        assert 1 in indices
        assert 2 in indices
        assert 3 in indices


class TestCheckCoverageThreshold:
    """Tests for CoverageService.check_coverage_threshold."""

    def test_check_coverage_threshold_pass(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        scores = [0.9, 0.85, 0.95, 0.88]

        result = svc.check_coverage_threshold(scores, threshold=0.8)
        assert result["passed"] is True
        assert result["num_failing"] == 0

    def test_check_coverage_threshold_fail(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        scores = [0.9, 0.3, 0.95, 0.4]

        result = svc.check_coverage_threshold(scores, threshold=0.7)
        assert result["passed"] is False
        assert result["num_failing"] == 2
        assert result["threshold"] == 0.7


class TestReports:
    """Tests for coverage report and heatmap."""

    def test_resolve_corpus_chunks_from_qa_fallback(self, fake_db, token_provider, sample_qa_docs):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa_col = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            qa_col.insert_one(doc)

        chunks, qs_id = svc.resolve_corpus_chunks("qs-001")
        assert qs_id == "qs-001"
        assert len(chunks) == 3

    def test_resolve_corpus_chunks_from_groundtruth_fallback(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa_col = fake_db.get_collection("generated_qna")
        qa_col.insert_one({
            "question_set_id": "qs-trace-1",
            "collection_id": "col-trace",
            "question": "What is X?",
            "groundtruth": "X is a trace answer.",
        })

        chunks, qs_id = svc.resolve_corpus_chunks("qs-trace-1")
        assert qs_id == "qs-trace-1"
        assert chunks == ["X is a trace answer."]

    def test_resolve_corpus_chunks_falls_back_to_collection_id(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa_col = fake_db.get_collection("generated_qna")
        qa_col.insert_one({
            "question_set_id": "qs-real",
            "collection_id": "col-trace",
            "groundtruth": "Answer from trace import.",
        })

        chunks, qs_id = svc.resolve_corpus_chunks("wrong-qs-id", collection_id="col-trace")
        assert qs_id == "qs-real"
        assert chunks == ["Answer from trace import."]

    def test_resolve_corpus_chunks_prefers_corpus_collection(self, fake_db, token_provider, sample_qa_docs):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa_col = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            doc = dict(doc)
            doc["collection_id"] = "col-abc"
            qa_col.insert_one(doc)

        corpus_col = fake_db.get_collection("corpus")
        corpus_col.insert_one({
            "collection_id": "col-abc",
            "chunks": [
                {"index": 0, "text": "Full corpus chunk one"},
                {"index": 1, "text": "Full corpus chunk two"},
            ],
        })

        chunks, qs_id = svc.resolve_corpus_chunks("qs-001", collection_id="col-abc")
        assert qs_id == "qs-001"
        assert chunks == ["Full corpus chunk one", "Full corpus chunk two"]

    def test_manhattan_metric_round_trip(self, fake_db, token_provider, sample_qa_docs):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        qa_col = fake_db.get_collection("generated_qna")
        for doc in sample_qa_docs:
            qa_col.insert_one(doc)

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {"embedding": [0.1, 0.2, 0.3], "index": 0},
                {"embedding": [0.4, 0.5, 0.6], "index": 1},
            ]
        }
        mock_response.raise_for_status = MagicMock()

        with patch("services.coverage_service.requests.post", return_value=mock_response):
            svc.calculate_coverage("qs-001", ["chunk one", "chunk two"], metric="manhattan")

        cov_coll = fake_db.get_collection("coverage_results")
        stored = cov_coll.find_one({"question_set_id": "qs-001"})
        assert stored["metric"] == "cityblock"

        report = svc.generate_coverage_report("qs-001", metric="manhattan")
        assert "error" not in report
        assert report["metric"] == "manhattan"

    def test_generate_coverage_report(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)

        # Pre-populate coverage_results
        cov_coll = fake_db.get_collection("coverage_results")
        cov_coll.insert_one({
            "question_set_id": "qs-001",
            "metric": "cosine",
            "overall_coverage": 0.85,
            "per_chunk_scores": [0.9, 0.8, 0.85],
        })

        report = svc.generate_coverage_report("qs-001")
        assert report["overall_coverage"] == 0.85
        assert "error" not in report

    def test_generate_coverage_report_not_found(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        report = svc.generate_coverage_report("nonexistent")
        assert "error" in report

    def test_get_coverage_heatmap(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)

        cov_coll = fake_db.get_collection("coverage_results")
        cov_coll.insert_one({
            "question_set_id": "qs-002",
            "overall_coverage": 0.65,
            "per_chunk_scores": [0.9, 0.6, 0.3],
        })

        result = svc.get_coverage_heatmap("qs-002")
        assert result["question_set_id"] == "qs-002"
        assert len(result["heatmap"]) == 3
        assert result["heatmap"][0]["band"] == "high"
        assert result["heatmap"][1]["band"] == "medium"
        assert result["heatmap"][2]["band"] == "low"


class TestTriggerRegeneration:
    """Tests for CoverageService.trigger_regeneration."""

    def test_trigger_regeneration(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        missed = [
            {"chunk_index": 2, "score": 0.3},
            {"chunk_index": 4, "score": 0.4},
        ]
        result = svc.trigger_regeneration(missed, "qs-001")
        assert result["status"] == "regeneration_requested"
        assert result["num_chunks_flagged"] == 2

        # Check persisted
        cov_coll = fake_db.get_collection("coverage_results")
        regen = cov_coll.find_one({"type": "regeneration_request", "question_set_id": "qs-001"})
        assert regen is not None
        assert regen["num_missed"] == 2

    def test_trigger_regeneration_empty(self, fake_db, token_provider):
        svc = CoverageService(db=fake_db, token_provider=token_provider)
        result = svc.trigger_regeneration([], "qs-001")
        assert result["status"] == "no_action"
