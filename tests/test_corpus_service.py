"""
Tests for CorpusService (ADR-002).
"""

import hashlib
import pytest

_TS_2025_01_01 = "2025-01-01T00:00:00"

import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.corpus_service import CorpusService


@pytest.fixture
def corpus_svc(fake_db):
    return CorpusService(db=fake_db)


class TestCreateCorpus:

    def test_create_corpus(self, corpus_svc, fake_db, sample_extraction_results):
        result = corpus_svc.create_corpus(
            collection_id="col-001",
            extraction_results=sample_extraction_results,
            user_name="test-user",
        )

        assert result["collection_id"] == "col-001"
        assert result["status"] == "created"
        assert result["chunk_count"] > 0
        assert result["document_count"] == 2
        assert result["total_word_count"] == 31  # 18 + 13
        assert result["content_hash"] is not None

        # Verify stored in MongoDB
        stored = fake_db.get_collection("corpus").find_one({"collection_id": "col-001"})
        assert stored is not None
        assert stored["chunk_count"] == result["chunk_count"]
        assert stored["user_name"] == "test-user"

    def test_create_corpus_empty_extraction(self, corpus_svc):
        result = corpus_svc.create_corpus(
            collection_id="col-empty",
            extraction_results=[{"text": "", "entities": [], "tables": [], "metadata": {"word_count": 0}}],
        )
        assert result["chunk_count"] == 0


class TestChunkCorpus:

    def test_chunk_corpus_basic(self):
        text = "A" * 100
        chunks = CorpusService.chunk_corpus(text, chunk_size=30, overlap=0)
        assert len(chunks) >= 3
        for chunk in chunks:
            assert "index" in chunk
            assert "text" in chunk
            assert "char_start" in chunk
            assert "char_end" in chunk
            assert len(chunk["text"]) <= 30

    def test_chunk_corpus_with_overlap(self):
        text = "word " * 100  # 500 characters
        chunks_no_overlap = CorpusService.chunk_corpus(text, chunk_size=50, overlap=0)
        chunks_with_overlap = CorpusService.chunk_corpus(text, chunk_size=50, overlap=20)

        # Overlapping chunks should produce more chunks
        assert len(chunks_with_overlap) > len(chunks_no_overlap)

    def test_chunk_corpus_empty(self):
        chunks = CorpusService.chunk_corpus("", chunk_size=100)
        assert chunks == []

    def test_chunk_corpus_whitespace_only(self):
        chunks = CorpusService.chunk_corpus("   \n\t  ", chunk_size=100)
        assert chunks == []

    def test_chunk_corpus_small_text(self):
        text = "Hello world"
        chunks = CorpusService.chunk_corpus(text, chunk_size=100, overlap=0)
        assert len(chunks) == 1
        assert chunks[0]["text"] == "Hello world"


class TestGetCorpus:

    def test_get_corpus(self, corpus_svc, fake_db):
        corpus_coll = fake_db.get_collection("corpus")
        corpus_coll.insert_one({
            "collection_id": "col-001",
            "chunks": [{"index": 0, "text": "chunk 0"}],
            "chunk_count": 1,
        })

        result = corpus_svc.get_corpus("col-001")
        assert result is not None
        assert result["collection_id"] == "col-001"
        assert result["chunk_count"] == 1

    def test_get_corpus_not_found(self, corpus_svc):
        result = corpus_svc.get_corpus("nonexistent")
        assert result is None


class TestDetectCorpusChanges:

    def test_detect_corpus_changes_no_change(self, corpus_svc, fake_db):
        text = "Hello world document text"
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

        # Store corpus with hash
        corpus_coll = fake_db.get_collection("corpus")
        corpus_coll.insert_one({
            "collection_id": "col-001",
            "content_hash": content_hash,
            "updated_at": _TS_2025_01_01,
        })

        # Store matching extraction results
        ext_coll = fake_db.get_collection("extraction_results")
        ext_coll.insert_one({
            "collection_id": "col-001",
            "text": text,
        })

        result = corpus_svc.detect_corpus_changes("col-001")
        assert result["has_changes"] is False
        assert result["current_hash"] == result["stored_hash"]

    def test_detect_corpus_changes_with_change(self, corpus_svc, fake_db):
        old_hash = hashlib.sha256(b"old text").hexdigest()

        corpus_coll = fake_db.get_collection("corpus")
        corpus_coll.insert_one({
            "collection_id": "col-002",
            "content_hash": old_hash,
            "updated_at": _TS_2025_01_01,
        })

        ext_coll = fake_db.get_collection("extraction_results")
        ext_coll.insert_one({
            "collection_id": "col-002",
            "text": "completely new and different text",
        })

        result = corpus_svc.detect_corpus_changes("col-002")
        assert result["has_changes"] is True
        assert result["current_hash"] != result["stored_hash"]

    def test_detect_corpus_changes_no_corpus(self, corpus_svc):
        result = corpus_svc.detect_corpus_changes("nonexistent")
        assert result["has_changes"] is True
        assert "No corpus exists" in result.get("message", "")

    def test_detect_corpus_changes_no_extraction_results(self, corpus_svc, fake_db):
        corpus_coll = fake_db.get_collection("corpus")
        corpus_coll.insert_one({
            "collection_id": "col-003",
            "content_hash": "abc123",
            "updated_at": _TS_2025_01_01,
        })

        result = corpus_svc.detect_corpus_changes("col-003")
        assert result["has_changes"] is False
        assert "No extraction results" in result.get("message", "")
