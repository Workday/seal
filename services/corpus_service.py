"""
Corpus Service (ADR-002)
Manages corpus creation, chunking, and retrieval for collections.

Aggregates extracted text from documents into a structured corpus,
chunks it for embedding, and stores results in MongoDB.
"""

import logging
import hashlib
from core.time_utils import utc_now
from typing import Optional

from core import config

logger = logging.getLogger(__name__)


class CorpusService:
    """
    Service for creating, chunking, and managing document corpora.
    Stores corpus data in MongoDB collection 'corpus'.
    """

    CORPUS_COLLECTION = "corpus"

    def __init__(self, db):
        """
        Args:
            db: MongoDB instance (from mongo_db.MongoDB).
        """
        self._db = db
        self._collection = db.get_collection(self.CORPUS_COLLECTION)

    # ------------------------------------------------------------------
    # Corpus creation
    # ------------------------------------------------------------------

    def create_corpus(
        self,
        collection_id: str,
        extraction_results: list[dict],
        user_name: Optional[str] = None,
    ) -> dict:
        """
        Aggregate extracted text from multiple documents into a structured corpus.

        Args:
            collection_id: The document collection identifier.
            extraction_results: List of extraction result dicts (from ExtractionResult.model_dump()).
            user_name: Optional user identifier.

        Returns:
            dict with corpus_id, status, chunk_count, etc.
        """
        # Concatenate all extracted text
        full_text_parts = []
        total_entities = []
        total_tables = []
        total_word_count = 0

        for result in extraction_results:
            text = result.get("text", "")
            if text.strip():
                full_text_parts.append(text)
            total_entities.extend(result.get("entities", []))
            total_tables.extend(result.get("tables", []))
            total_word_count += result.get("metadata", {}).get("word_count", 0)

        full_text = "\n\n".join(full_text_parts)

        # Chunk the corpus
        chunk_size = getattr(config, "chunk_size", 512)
        chunk_overlap = getattr(config, "chunk_overlap", 0)
        chunks = self.chunk_corpus(full_text, chunk_size=chunk_size, overlap=chunk_overlap)

        # Compute a content hash to detect future changes
        content_hash = hashlib.sha256(full_text.encode("utf-8")).hexdigest()

        corpus_doc = {
            "collection_id": collection_id,
            "full_text": full_text,
            "chunks": chunks,
            "chunk_count": len(chunks),
            "chunk_size": chunk_size,
            "chunk_overlap": chunk_overlap,
            "total_word_count": total_word_count,
            "total_entities": len(total_entities),
            "total_tables": len(total_tables),
            "document_count": len(extraction_results),
            "content_hash": content_hash,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        if user_name:
            corpus_doc["user_name"] = user_name

        # Upsert: replace existing corpus for this collection
        self._collection.update_one(
            {"collection_id": collection_id},
            {"$set": corpus_doc},
            upsert=True,
        )

        return {
            "collection_id": collection_id,
            "status": "created",
            "chunk_count": len(chunks),
            "total_word_count": total_word_count,
            "document_count": len(extraction_results),
            "content_hash": content_hash,
        }

    # ------------------------------------------------------------------
    # Chunking
    # ------------------------------------------------------------------

    @staticmethod
    def chunk_corpus(text: str, chunk_size: int = 512, overlap: int = 0) -> list[dict]:
        """
        Split text into chunks for embedding.

        Args:
            text: Full corpus text.
            chunk_size: Number of characters per chunk.
            overlap: Number of overlapping characters between chunks.

        Returns:
            List of dicts: [{index, text, char_start, char_end}]
        """
        if not text.strip():
            return []

        chunks = []
        start = 0
        idx = 0
        text_len = len(text)

        while start < text_len:
            end = min(start + chunk_size, text_len)

            # Try to break at a word boundary if not at end of text
            if end < text_len:
                # Look back for the last space within the chunk
                space_pos = text.rfind(" ", start, end)
                if space_pos > start:
                    end = space_pos + 1  # include the space in current chunk

            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append({
                    "index": idx,
                    "text": chunk_text,
                    "char_start": start,
                    "char_end": end,
                })
                idx += 1

            # Move start forward by chunk_size minus overlap
            step = max(chunk_size - overlap, 1)
            start += step

        return chunks

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def get_corpus(self, collection_id: str) -> Optional[dict]:
        """
        Retrieve the stored corpus for a collection.

        Args:
            collection_id: The document collection identifier.

        Returns:
            Corpus document dict or None if not found.
        """
        doc = self._collection.find_one(
            {"collection_id": collection_id},
            {"_id": 0},
        )
        return doc

    # ------------------------------------------------------------------
    # Change detection
    # ------------------------------------------------------------------

    def detect_corpus_changes(self, collection_id: str) -> dict:
        """
        Detect if the underlying documents have changed since the last
        corpus was created by comparing the stored content hash with
        the latest extraction results.

        Args:
            collection_id: The document collection identifier.

        Returns:
            dict with keys: has_changes (bool), current_hash, stored_hash, last_updated
        """
        existing_corpus = self._collection.find_one(
            {"collection_id": collection_id},
            {"content_hash": 1, "updated_at": 1, "_id": 0},
        )

        if not existing_corpus:
            return {
                "has_changes": True,
                "current_hash": None,
                "stored_hash": None,
                "last_updated": None,
                "message": "No corpus exists for this collection.",
            }

        # Check extraction_results collection for latest documents
        extraction_collection = self._db.get_collection("extraction_results")
        latest_results = list(
            extraction_collection.find(
                {"collection_id": collection_id},
                {"text": 1, "_id": 0},
            )
        )

        if not latest_results:
            return {
                "has_changes": False,
                "current_hash": None,
                "stored_hash": existing_corpus.get("content_hash"),
                "last_updated": existing_corpus.get("updated_at"),
                "message": "No extraction results found for comparison.",
            }

        # Recompute hash from current extraction results
        combined_text = "\n\n".join(
            r.get("text", "") for r in latest_results if r.get("text")
        )
        current_hash = hashlib.sha256(combined_text.encode("utf-8")).hexdigest()
        stored_hash = existing_corpus.get("content_hash")

        return {
            "has_changes": current_hash != stored_hash,
            "current_hash": current_hash,
            "stored_hash": stored_hash,
            "last_updated": existing_corpus.get("updated_at"),
        }
