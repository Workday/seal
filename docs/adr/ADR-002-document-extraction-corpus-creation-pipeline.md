# ADR-002: Document Extraction & Corpus Creation Pipeline

## Status
Implemented (v2 — local stack with GridFS)

## Context
The patent describes a Document Extraction Subsystem that processes use case datasets through text extraction, table parsing, OCR, NER (Named Entity Recognition), RE (Relation Extraction), and summarization. The extracted content is then transformed into a structured corpus that serves as the foundation for ground truth generation. The corpus creation process involves chunking documents and organizing them for downstream Q/A generation.

**v1 (seal-dev):** File upload to Databricks Volumes via `WorkspaceClient`, extraction via Databricks notebook jobs.

**v2 (current):** Files stored in MongoDB GridFS via `MongoFileStore`. Text extraction runs inline in `QnAGenerationService._extract_text()` and `DocumentExtractionService.process_document()`. No Databricks Volume or notebook dependency.

## Decision
Implement a multi-stage document extraction pipeline:

1. **File Ingestion**: Upload documents to MongoDB GridFS via FastAPI (`MongoFileStore.store()`), with metadata stored in MongoDB (`input_documents` collection). The `folder_name` field stores the GridFS file ID (not a filesystem path).
2. **Text Extraction**: Process uploaded files inline via Python services:
   - `QnAGenerationService._extract_text()` — reads from GridFS, extracts text from PDF (PyPDF2), TXT, CSV, and other formats (markitdown)
   - `DocumentExtractionService.process_document()` — advanced extraction with NER, table parsing, and quality scoring
   - No Databricks notebook dependency
3. **Entity & Relation Extraction**: Apply NER and RE models to identify key entities and their relationships.
4. **Corpus Construction**: Chunk extracted text using configurable parameters (chunk_size=512, chunk_overlap=0) and store in MongoDB.
5. **Metadata Tracking**: Track file timestamps, collection membership, and processing status per document.

Document change detection is implemented by comparing `file_timestamp` against `creation_date` of existing Q/A to determine if regeneration is needed.

## Patent Reference
- Claims: 1 (obtaining use case dataset), 3 (processing to corpus), 7 (text extraction methods)
- Figures: FIG 1 (Document Extraction Subsystem), FIG 3 (corpus creation flow)

## Implementation Status
- [x] File upload endpoint (`/upload_collection`) with MongoDB GridFS storage
- [x] Bulk upload endpoint (`/bulk_upload`) with eval_collection tagging and GridFS storage
- [x] Document metadata tracking in MongoDB (`input_documents` collection, `folder_name` = GridFS file ID)
- [x] Collection management (create, edit, delete collections)
- [x] File timestamp tracking for change detection
- [x] Inline text extraction via `QnAGenerationService._extract_text()` (PDF, TXT, CSV, markitdown)
- [x] Inline bulk CSV processing via `BulkUploadService.process()` (reads from GridFS)
- [x] `DocumentExtractionService` with NER, table parsing, quality scoring
- [x] Corpus creation service (`CorpusService`)
- [x] Chunking configuration (chunk_size=512, chunk_overlap=0)
- [x] Extraction re-process endpoint reads from GridFS (replaces Databricks Volume download)
- [ ] OCR integration for scanned documents
- [ ] Relation Extraction (RE) service
- [ ] Summarization service

## Domain Model (DDD)
- **Bounded Context**: Document Processing
- **Aggregates**:
  - `DocumentCollection` (collection_id, documents[], user_name)
  - `Corpus` (corpus_id, chunks[], metadata)
- **Entities**:
  - `Document` (file_id, file_name, folder_name [GridFS ID], file_timestamp, collection_id)
  - `Chunk` (chunk_id, text, position, document_id)
  - `ExtractedEntity` (entity_id, text, type, span)
- **Value Objects**:
  - `FileMetadata` (filename, gridfs_id, timestamp, size)
  - `ChunkConfig` (chunk_size, chunk_overlap)
  - `ExtractionResult` (text, tables, entities, relations)
- **Domain Events**:
  - `DocumentUploaded`, `DocumentDeleted`
  - `ExtractionCompleted`, `ExtractionFailed`
  - `CorpusCreated`, `CorpusUpdated`
  - `DocumentChangeDetected`

## Consequences
**Benefits:**
- MongoDB GridFS provides unified storage — files and metadata in the same database, no external volume dependency
- Extraction logic is inline and testable (Python services, not opaque Databricks notebooks)
- Bulk upload runs synchronously without job polling overhead
- No Spark or Databricks cluster required for file processing
- Backward-compatible: `_extract_text()` falls back to local file paths if GridFS ID not found

**Tradeoffs:**
- GridFS adds read latency for large files compared to local filesystem
- GridFS 255KB chunk size is fixed (not related to text chunking)
- `folder_name` field now stores GridFS ObjectId string, not a human-readable path
- No retry mechanism for failed extraction (can be added to service layer)
- Chunk overlap of 0 may miss context at chunk boundaries

## Technical Details
- **File Storage**: MongoDB GridFS via `MongoFileStore` class (`mongo_db.py`). Files stored in `fs.files` + `fs.chunks` collections.
- **Upload**: FastAPI `UploadFile` → `_file_store.store(filename, bytes)` → returns GridFS file ID
- **Metadata**: MongoDB `input_documents` collection with fields: `collection_id`, `file_id` (UUID), `file_name`, `folder_name` (GridFS file ID), `file_timestamp`, `user_name`
- **Text Extraction**: `QnAGenerationService._extract_text(file_ref)` reads from GridFS via `get_to_tempfile()`, extracts with PyPDF2/pandas/markitdown, cleans up temp file
- **Bulk Processing**: `BulkUploadService.process()` reads CSV from GridFS, validates columns, inserts to MongoDB
- **Change Detection**: Compare `file_timestamp` (latest document) vs `creation_date` (latest Q/A generation) to determine if regeneration needed
- **Embedding Model**: `databricks-bge-large-en` for vector representations of corpus chunks (via Databricks serving endpoint)
