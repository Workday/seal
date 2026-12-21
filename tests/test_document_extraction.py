"""
Tests for DocumentExtractionService (ADR-002).
"""

import os
import tempfile
import pytest
from unittest.mock import patch, MagicMock

import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_PATCH_SPACY = "services.document_extraction_service.SPACY_AVAILABLE"
_PATCH_LLM = "services.document_extraction_service.LLM_AVAILABLE"
_SOME_TEXT = "Some text"

from services.document_extraction_service import (
    DocumentExtractionService,
    ExtractionResult,
)


@pytest.fixture
def extraction_svc():
    """DocumentExtractionService with NLP and LLM disabled."""
    with patch(_PATCH_SPACY, False), \
         patch(_PATCH_LLM, False):
        svc = DocumentExtractionService(llm_endpoint=None)
    return svc


@pytest.fixture
def txt_file():
    """Create a temporary .txt file with sample content."""
    content = (
        "This is a sample document about artificial intelligence. "
        "AI is transforming many industries including healthcare, finance, and education. "
        "Machine learning is a subset of AI that enables systems to learn from data."
    )
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(content)
        path = f.name
    yield path
    os.unlink(path)


@pytest.fixture
def csv_file():
    """Create a temporary .csv file."""
    content = "Name,Age,City\nAlice,30,New York\nBob,25,London\n"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, encoding="utf-8") as f:
        f.write(content)
        path = f.name
    yield path
    os.unlink(path)


class TestExtractText:

    def test_extract_text_from_txt(self, extraction_svc, txt_file):
        text = extraction_svc.extract_text(txt_file, "txt")
        assert "artificial intelligence" in text
        assert "Machine learning" in text
        assert len(text) > 50

    def test_extract_text_from_csv(self, extraction_svc, csv_file):
        text = extraction_svc.extract_text(csv_file, "csv")
        assert "Alice" in text
        assert "Bob" in text
        assert "|" in text  # CSV is joined with " | "

    def test_extract_text_unsupported_type(self, extraction_svc):
        text = extraction_svc.extract_text("/fake/path.xyz", "xyz")
        assert text == ""


class TestExtractEntities:

    def test_extract_entities_no_nlp(self, extraction_svc):
        """Without spaCy loaded, entities should be empty list."""
        entities = extraction_svc.extract_entities("Some text about Paris")
        assert entities == []

    def test_extract_entities_with_mock_nlp(self):
        """Test entity extraction with a mocked spaCy model."""
        with patch(_PATCH_SPACY, True), \
             patch(_PATCH_LLM, False):
            svc = DocumentExtractionService(llm_endpoint=None)

            # Mock the NLP model
            mock_ent = MagicMock()
            mock_ent.text = "Paris"
            mock_ent.label_ = "GPE"
            mock_ent.start_char = 20
            mock_ent.end_char = 25

            mock_doc = MagicMock()
            mock_doc.ents = [mock_ent]

            svc._nlp = MagicMock(return_value=mock_doc)

            entities = svc.extract_entities("I went to Paris last summer")
            assert len(entities) == 1
            assert entities[0]["text"] == "Paris"
            assert entities[0]["label"] == "GPE"


class TestExtractRelations:

    def test_extract_relations_no_nlp(self, extraction_svc):
        relations = extraction_svc.extract_relations(_SOME_TEXT, [])
        assert relations == []

    def test_extract_relations_with_mock_nlp(self):
        with patch(_PATCH_SPACY, True), \
             patch(_PATCH_LLM, False):
            svc = DocumentExtractionService(llm_endpoint=None)

            # Build mock tokens for "Einstein proposed relativity"
            subj_token = MagicMock()
            subj_token.dep_ = "nsubj"
            subj_token.text = "Einstein"
            subj_token.pos_ = "PROPN"

            verb_token = MagicMock()
            verb_token.dep_ = "ROOT"
            verb_token.pos_ = "VERB"
            verb_token.text = "proposed"
            verb_token.lemma_ = "propose"

            obj_token = MagicMock()
            obj_token.dep_ = "dobj"
            obj_token.text = "relativity"
            obj_token.pos_ = "NOUN"

            mock_sent = MagicMock()
            mock_sent.__iter__ = MagicMock(return_value=iter([subj_token, verb_token, obj_token]))

            mock_doc = MagicMock()
            mock_doc.sents = [mock_sent]

            svc._nlp = MagicMock(return_value=mock_doc)

            entities = [{"text": "Einstein", "label": "PERSON", "start": 0, "end": 8}]
            relations = svc.extract_relations("Einstein proposed relativity", entities)

            assert len(relations) == 1
            assert relations[0]["subject"] == "Einstein"
            assert relations[0]["predicate"] == "propose"
            assert relations[0]["object"] == "relativity"


class TestIdentifyComponents:

    def test_identify_components_txt(self, extraction_svc, txt_file):
        components = extraction_svc.identify_components(txt_file)
        assert "text" in components

    def test_identify_components_csv(self, extraction_svc, csv_file):
        components = extraction_svc.identify_components(csv_file)
        assert "tables" in components


class TestProcessDocument:

    def test_process_document_full_pipeline(self, extraction_svc, txt_file):
        result = extraction_svc.process_document(txt_file, "txt")

        assert isinstance(result, ExtractionResult)
        assert len(result.text) > 0
        assert result.metadata["file_type"] == "txt"
        assert result.metadata["word_count"] > 0
        assert "text" in result.components

    def test_process_document_csv(self, extraction_svc, csv_file):
        result = extraction_svc.process_document(csv_file, "csv")
        assert isinstance(result, ExtractionResult)
        assert "Alice" in result.text


class TestExtractionQualityMetrics:

    def test_extraction_quality_metrics(self):
        # Full result with all components
        full_result = ExtractionResult(
            text="This is a sample document with enough words to pass the word count threshold. " * 5,
            entities=[{"text": "X", "label": "ORG", "start": 0, "end": 1}],
            tables=[{"headers": ["A"], "rows": [["B"]]}],
            summary="A summary of the document",
            relations=[{"subject": "X", "predicate": "is", "object": "Y"}],
            metadata={"word_count": 120},
        )
        score = DocumentExtractionService.get_extraction_quality_metrics(full_result)
        assert score == pytest.approx(1.0, abs=0.01)

    def test_extraction_quality_metrics_minimal(self):
        # Only text, no other components
        minimal_result = ExtractionResult(
            text="Short text",
            metadata={"word_count": 2},
        )
        score = DocumentExtractionService.get_extraction_quality_metrics(minimal_result)
        # text only = 0.4
        assert score == pytest.approx(0.4, abs=0.01)

    def test_extraction_quality_metrics_empty(self):
        empty_result = ExtractionResult()
        score = DocumentExtractionService.get_extraction_quality_metrics(empty_result)
        assert score == 0.0


class TestGracefulDegradation:

    def test_graceful_degradation_without_optional_deps(self):
        """Service should initialize even when optional deps are missing."""
        with patch(_PATCH_SPACY, False), \
             patch(_PATCH_LLM, False), \
             patch("services.document_extraction_service.PDF_AVAILABLE", False), \
             patch("services.document_extraction_service.PYPDF2_AVAILABLE", False), \
             patch("services.document_extraction_service.DOCX_AVAILABLE", False), \
             patch("services.document_extraction_service.OCR_AVAILABLE", False):

            svc = DocumentExtractionService(llm_endpoint=None)
            assert svc._nlp is None
            assert svc._llm is None

            # Should return empty without crashing
            entities = svc.extract_entities(_SOME_TEXT)
            assert entities == []

            relations = svc.extract_relations(_SOME_TEXT, [])
            assert relations == []

            summary = svc.summarize_text("Short text that is under max length")
            assert summary == "Short text that is under max length"
