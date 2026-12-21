"""
Document Extraction Pipeline Service (ADR-002)
Implements Patent FIG 4, Claims 14, 17-18.

Extracts text, tables, entities, relations, and summaries from uploaded documents.
Supports PDF, DOCX, TXT, CSV with graceful degradation for optional dependencies.
"""

import logging
import os
import csv
import io
from typing import Optional
from core.time_utils import utc_now

from pydantic import BaseModel

logger = logging.getLogger(__name__)


def _collect_svo_roles(sent) -> tuple:
    subjects: list = []
    verbs: list = []
    objects: list = []
    for token in sent:
        if token.dep_ in ("nsubj", "nsubjpass"):
            subjects.append(token)
        elif token.pos_ == "VERB" and token.dep_ == "ROOT":
            verbs.append(token)
        elif token.dep_ in ("dobj", "attr", "pobj"):
            objects.append(token)
    return subjects, verbs, objects


def _relations_from_svo_triples(
    subjects: list,
    verbs: list,
    objects: list,
    entity_texts: set,
) -> list[dict]:
    relations: list[dict] = []
    for subj in subjects:
        for verb in verbs:
            for obj in objects:
                subj_match = subj.text.lower() in entity_texts
                obj_match = obj.text.lower() in entity_texts
                if subj_match or obj_match:
                    relations.append({
                        "subject": subj.text,
                        "predicate": verb.lemma_,
                        "object": obj.text,
                    })
    return relations


# ---------------------------------------------------------------------------
# Optional dependency imports with graceful fallback
# ---------------------------------------------------------------------------

try:
    import pdfplumber
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False
    logger.warning("pdfplumber not installed. PDF text/table extraction will be unavailable.")

try:
    from PyPDF2 import PdfReader
    PYPDF2_AVAILABLE = True
except ImportError:
    PYPDF2_AVAILABLE = False
    logger.warning("PyPDF2 not installed. Fallback PDF text extraction will be unavailable.")

try:
    import docx as python_docx
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False
    logger.warning("python-docx not installed. DOCX extraction will be unavailable.")

try:
    import pytesseract
    from PIL import Image
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False
    logger.warning("pytesseract/Pillow not installed. OCR will be unavailable.")

try:
    import spacy
    SPACY_AVAILABLE = True
except ImportError:
    SPACY_AVAILABLE = False
    logger.warning("spaCy not installed. NER/relation extraction will be unavailable.")

try:
    from databricks_langchain import ChatDatabricks
    LLM_AVAILABLE = True
except ImportError:
    LLM_AVAILABLE = False
    logger.warning("databricks_langchain not installed. LLM summarization will be unavailable.")


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class ExtractionResult(BaseModel):
    """Result of full document extraction pipeline."""
    text: str = ""
    tables: list[dict] = []          # [{headers: [], rows: [[]]}]
    entities: list[dict] = []        # [{text, label, start, end}]
    relations: list[dict] = []       # [{subject, predicate, object}]
    summary: str = ""
    metadata: dict = {}              # {page_count, word_count, table_count, image_count}
    quality_score: float = 0.0
    components: list[str] = []       # identified component types: text, tables, images


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class DocumentExtractionService:
    """
    Orchestrates document extraction: text, tables, OCR, NER, relation
    extraction, and summarization.
    """

    def __init__(self, llm_endpoint: Optional[str] = None):
        # Load spaCy model (lightweight)
        self._nlp = None
        if SPACY_AVAILABLE:
            try:
                self._nlp = spacy.load("en_core_web_sm")
            except OSError:
                logger.warning(
                    "spaCy model 'en_core_web_sm' not found. "
                    "Run: python -m spacy download en_core_web_sm"
                )

        # LLM client for summarization
        self._llm = None
        if LLM_AVAILABLE and llm_endpoint:
            try:
                self._llm = ChatDatabricks(
                    endpoint=llm_endpoint,
                    temperature=0.1,
                    max_tokens=1000,
                    stream=False,
                )
            except Exception as exc:
                logger.warning("Failed to initialize ChatDatabricks for summarization: %s", exc)

    # ------------------------------------------------------------------
    # Text extraction
    # ------------------------------------------------------------------

    def extract_text(self, file_path: str, file_type: str) -> str:
        """Extract clean text from PDF, DOCX, TXT, or CSV."""
        file_type = file_type.lower().lstrip(".")
        try:
            if file_type == "pdf":
                return self._extract_text_pdf(file_path)
            elif file_type in ("docx", "doc"):
                return self._extract_text_docx(file_path)
            elif file_type == "txt":
                return self._extract_text_txt(file_path)
            elif file_type == "csv":
                return self._extract_text_csv(file_path)
            else:
                logger.warning("Unsupported file type for text extraction: %s", file_type)
                return ""
        except Exception as exc:
            logger.error("Text extraction failed for %s: %s", file_path, exc)
            return ""

    def _extract_text_pdf(self, file_path: str) -> str:
        """Extract text from PDF using pdfplumber, falling back to PyPDF2."""
        if PDF_AVAILABLE:
            pages_text = []
            with pdfplumber.open(file_path) as pdf:
                for page in pdf.pages:
                    text = page.extract_text()
                    if text:
                        pages_text.append(text)
            if pages_text:
                return "\n\n".join(pages_text)

        # Fallback to PyPDF2
        if PYPDF2_AVAILABLE:
            reader = PdfReader(file_path)
            pages_text = []
            for page in reader.pages:
                text = page.extract_text()
                if text:
                    pages_text.append(text)
            return "\n\n".join(pages_text)

        logger.warning("No PDF library available. Install pdfplumber or PyPDF2.")
        return ""

    def _extract_text_docx(self, file_path: str) -> str:
        """Extract text from DOCX using python-docx."""
        if not DOCX_AVAILABLE:
            logger.warning("python-docx not installed. Cannot extract DOCX.")
            return ""
        doc = python_docx.Document(file_path)
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n\n".join(paragraphs)

    @staticmethod
    def _extract_text_txt(file_path: str) -> str:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()

    @staticmethod
    def _extract_text_csv(file_path: str) -> str:
        """Convert CSV rows to readable text."""
        rows = []
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            reader = csv.reader(f)
            for row in reader:
                rows.append(" | ".join(row))
        return "\n".join(rows)

    # ------------------------------------------------------------------
    # Table extraction
    # ------------------------------------------------------------------

    def extract_tables(self, file_path: str) -> list[dict]:
        """
        Extract tables with headers and rows from PDFs and DOCX.
        Returns list of dicts: [{headers: [...], rows: [[...], ...]}]
        """
        file_type = os.path.splitext(file_path)[1].lower().lstrip(".")
        try:
            if file_type == "pdf":
                return self._extract_tables_pdf(file_path)
            elif file_type in ("docx", "doc"):
                return self._extract_tables_docx(file_path)
            else:
                return []
        except Exception as exc:
            logger.error("Table extraction failed for %s: %s", file_path, exc)
            return []

    def _extract_tables_pdf(self, file_path: str) -> list[dict]:
        if not PDF_AVAILABLE:
            logger.warning("pdfplumber not available for table extraction.")
            return []
        tables = []
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                page_tables = page.extract_tables()
                if page_tables:
                    tables.extend(self._parse_pdf_page_tables(page_tables))
        return tables

    def _parse_pdf_page_tables(self, page_tables: list) -> list[dict]:
        parsed: list[dict] = []
        for table in page_tables:
            if not table or len(table) < 2:
                continue
            headers = [str(h) if h else "" for h in table[0]]
            rows = [[str(cell) if cell else "" for cell in row] for row in table[1:]]
            parsed.append({"headers": headers, "rows": rows})
        return parsed

    def _extract_tables_docx(self, file_path: str) -> list[dict]:
        if not DOCX_AVAILABLE:
            return []
        doc = python_docx.Document(file_path)
        tables = []
        for table in doc.tables:
            rows_data = []
            for row in table.rows:
                rows_data.append([cell.text.strip() for cell in row.cells])
            if len(rows_data) >= 2:
                tables.append({"headers": rows_data[0], "rows": rows_data[1:]})
            elif len(rows_data) == 1:
                tables.append({"headers": rows_data[0], "rows": []})
        return tables

    # ------------------------------------------------------------------
    # OCR
    # ------------------------------------------------------------------

    def perform_ocr(self, file_path: str) -> str:
        """
        OCR for scanned documents/images using pytesseract.
        Supports image files (PNG, JPG, TIFF) and scanned PDFs (first page as fallback).
        """
        if not OCR_AVAILABLE:
            logger.warning("pytesseract/Pillow not installed. OCR skipped.")
            return ""
        try:
            file_ext = os.path.splitext(file_path)[1].lower()
            if file_ext in (".png", ".jpg", ".jpeg", ".tiff", ".bmp"):
                image = Image.open(file_path)
                return pytesseract.image_to_string(image)
            elif file_ext == ".pdf":
                # Attempt OCR on PDF pages by converting to images
                try:
                    from pdf2image import convert_from_path
                    images = convert_from_path(file_path, first_page=1, last_page=5)
                    texts = [pytesseract.image_to_string(img) for img in images]
                    return "\n\n".join(texts)
                except ImportError:
                    logger.warning("pdf2image not installed. Cannot OCR PDF pages.")
                    return ""
            else:
                logger.warning("OCR not supported for file type: %s", file_ext)
                return ""
        except Exception as exc:
            logger.error("OCR failed for %s: %s", file_path, exc)
            return ""

    # ------------------------------------------------------------------
    # NER
    # ------------------------------------------------------------------

    def extract_entities(self, text: str) -> list[dict]:
        """
        Named Entity Recognition using spaCy.
        Extracts PERSON, ORG, GPE (location), DATE, MONEY, etc.
        """
        if not self._nlp:
            logger.warning("spaCy model not loaded. Entity extraction skipped.")
            return []
        try:
            # Process in chunks if text is very long (spaCy has memory limits)
            max_chars = 100_000
            if len(text) > max_chars:
                text = text[:max_chars]
                logger.info("Text truncated to %d chars for NER.", max_chars)

            doc = self._nlp(text)
            entities = []
            seen = set()
            for ent in doc.ents:
                key = (ent.text, ent.label_, ent.start_char, ent.end_char)
                if key not in seen:
                    seen.add(key)
                    entities.append({
                        "text": ent.text,
                        "label": ent.label_,
                        "start": ent.start_char,
                        "end": ent.end_char,
                    })
            return entities
        except Exception as exc:
            logger.error("Entity extraction failed: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Relation extraction
    # ------------------------------------------------------------------

    def _relations_from_sentence(self, sent, entity_texts: set) -> list[dict]:
        subjects, verbs, objects = _collect_svo_roles(sent)
        return _relations_from_svo_triples(subjects, verbs, objects, entity_texts)

    def extract_relations(self, text: str, entities: list[dict]) -> list[dict]:
        """
        Simple relation extraction using spaCy dependency parsing.
        Extracts subject-verb-object triples from sentences that contain
        recognized entities.
        """
        if not self._nlp:
            logger.warning("spaCy model not loaded. Relation extraction skipped.")
            return []
        try:
            max_chars = 100_000
            if len(text) > max_chars:
                text = text[:max_chars]
            doc = self._nlp(text)
            entity_texts = {e["text"].lower() for e in entities}
            relations = []
            for sent in doc.sents:
                relations.extend(self._relations_from_sentence(sent, entity_texts))
            return relations
        except Exception as exc:
            logger.error("Relation extraction failed: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Summarization
    # ------------------------------------------------------------------

    def summarize_text(self, text: str, max_length: int = 500) -> str:
        """
        Summarize text using the Databricks LLM endpoint (ChatDatabricks).
        Falls back to simple truncation if LLM is unavailable.
        """
        if not text.strip():
            return ""

        if self._llm:
            try:
                prompt = (
                    f"Summarize the following document text in no more than {max_length} characters. "
                    "Be concise and capture the key points.\n\n"
                    f"Text:\n{text[:10000]}\n\n"
                    "Summary:"
                )
                response = self._llm.invoke(prompt)
                summary = response.content.strip()
                return summary[:max_length] if len(summary) > max_length else summary
            except Exception as exc:
                logger.warning("LLM summarization failed, falling back to truncation: %s", exc)

        # Fallback: first N characters as a naive summary
        if len(text) <= max_length:
            return text
        return text[:max_length].rsplit(" ", 1)[0] + "..."

    # ------------------------------------------------------------------
    # Component identification
    # ------------------------------------------------------------------

    def _pdf_component_flags(self, pdf) -> dict[str, bool]:
        flags = {"text": False, "tables": False, "images": False}
        for page in pdf.pages:
            if page.extract_text():
                flags["text"] = True
            if page.extract_tables():
                flags["tables"] = True
            if page.images:
                flags["images"] = True
        return flags

    def _components_from_pdf_flags(self, flags: dict[str, bool]) -> list[str]:
        components: list[str] = []
        if flags["text"]:
            components.append("text")
        if flags["tables"]:
            components.append("tables")
        if flags["images"]:
            components.append("images")
        return components

    def _components_from_docx(self, file_path: str) -> list[str]:
        doc = python_docx.Document(file_path)
        components: list[str] = []
        if any(p.text.strip() for p in doc.paragraphs):
            components.append("text")
        if doc.tables:
            components.append("tables")
        for rel in doc.part.rels.values():
            if "image" in rel.reltype:
                components.append("images")
                break
        return components

    def identify_components(self, file_path: str) -> list[str]:
        """
        Identify document components: text, tables, images.
        """
        components = []
        file_type = os.path.splitext(file_path)[1].lower().lstrip(".")

        try:
            if file_type == "pdf" and PDF_AVAILABLE:
                with pdfplumber.open(file_path) as pdf:
                    return self._components_from_pdf_flags(self._pdf_component_flags(pdf))

            elif file_type in ("docx", "doc") and DOCX_AVAILABLE:
                return self._components_from_docx(file_path)

            elif file_type == "txt":
                return ["text"]

            elif file_type == "csv":
                return ["tables"]

        except Exception as exc:
            logger.error("Component identification failed for %s: %s", file_path, exc)

        return components

    # ------------------------------------------------------------------
    # Full pipeline
    # ------------------------------------------------------------------

    def process_document(self, file_path: str, file_type: str) -> ExtractionResult:
        """
        Full extraction pipeline combining all steps:
        1. Identify components
        2. Extract text (with OCR fallback)
        3. Extract tables
        4. Extract entities (NER)
        5. Extract relations
        6. Summarize
        7. Compute quality metrics
        """
        file_type = file_type.lower().lstrip(".")

        # 1. Identify components
        components = self.identify_components(file_path)

        # 2. Extract text
        text = self.extract_text(file_path, file_type)

        # 2b. If text extraction yielded little content, try OCR
        if len(text.strip()) < 50:
            ocr_text = self.perform_ocr(file_path)
            if ocr_text.strip():
                text = ocr_text
                if "images" not in components:
                    components.append("images")

        # 3. Extract tables
        tables = self.extract_tables(file_path)

        # 4. NER
        entities = self.extract_entities(text)

        # 5. Relations
        relations = self.extract_relations(text, entities)

        # 6. Summarize
        summary = self.summarize_text(text)

        # 7. Metadata
        page_count = self._count_pages(file_path, file_type)
        word_count = len(text.split()) if text else 0
        metadata = {
            "page_count": page_count,
            "word_count": word_count,
            "table_count": len(tables),
            "image_count": 0,  # populated below if available
            "file_type": file_type,
            "file_name": os.path.basename(file_path),
            "extraction_timestamp": utc_now().isoformat(),
        }

        # Try to count images
        if file_type == "pdf" and PDF_AVAILABLE:
            try:
                with pdfplumber.open(file_path) as pdf:
                    img_count = sum(len(page.images) for page in pdf.pages)
                    metadata["image_count"] = img_count
            except Exception:
                pass

        result = ExtractionResult(
            text=text,
            tables=tables,
            entities=entities,
            relations=relations,
            summary=summary,
            metadata=metadata,
            components=components,
        )

        # 8. Quality score
        result.quality_score = self.get_extraction_quality_metrics(result)

        return result

    # ------------------------------------------------------------------
    # Quality metrics
    # ------------------------------------------------------------------

    @staticmethod
    def get_extraction_quality_metrics(extraction_result: ExtractionResult) -> float:
        """
        Compute a quality score (0.0 to 1.0) based on extraction completeness.
        Factors:
          - Has text (0.4 weight)
          - Has entities (0.2 weight)
          - Has tables (0.1 weight)
          - Has summary (0.15 weight)
          - Has relations (0.1 weight)
          - Sufficient word count (0.05 weight)
        """
        score = 0.0

        # Text presence and length
        if extraction_result.text.strip():
            score += 0.4
        # Entities
        if extraction_result.entities:
            score += 0.2
        # Tables
        if extraction_result.tables:
            score += 0.1
        # Summary
        if extraction_result.summary.strip():
            score += 0.15
        # Relations
        if extraction_result.relations:
            score += 0.1
        # Word count adequacy (at least 100 words)
        word_count = extraction_result.metadata.get("word_count", 0)
        if word_count >= 100:
            score += 0.05
        elif word_count >= 20:
            score += 0.025

        return round(min(score, 1.0), 3)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _count_pages(file_path: str, file_type: str) -> int:
        """Count number of pages in the document."""
        try:
            if file_type == "pdf":
                if PDF_AVAILABLE:
                    with pdfplumber.open(file_path) as pdf:
                        return len(pdf.pages)
                elif PYPDF2_AVAILABLE:
                    reader = PdfReader(file_path)
                    return len(reader.pages)
            elif file_type in ("docx", "doc"):
                # python-docx doesn't directly expose page count
                return 0
            elif file_type == "txt":
                return 1
            elif file_type == "csv":
                return 1
        except Exception:
            pass
        return 0
