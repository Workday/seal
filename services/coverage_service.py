"""
Coverage Check Service (ADR-005)
Calculates Q/A coverage against corpus using embeddings and distance metrics.
Patent FIG 6, Claims 6-10.
"""

import logging
import numpy as np
import requests
from collections import Counter
from typing import List, Dict, Any, Optional, Tuple
from scipy.spatial.distance import cdist
from core.time_utils import utc_now

from core import config
from core.mongo_db import MongoDB

logger = logging.getLogger(__name__)


class CoverageService:
    """Service for computing Q/A coverage against a document corpus."""

    SUPPORTED_METRICS = ("cosine", "euclidean", "cityblock")  # cityblock is the manhattan alias
    UI_METRICS = ("cosine", "euclidean", "manhattan")

    @staticmethod
    def _normalize_metric(metric: str) -> str:
        """Map UI metric names to scipy / storage names."""
        if metric == "manhattan":
            return "cityblock"
        return metric

    @staticmethod
    def _metric_storage_filter(metric: str) -> Any:
        """Mongo filter for a metric, including legacy manhattan/cityblock aliases."""
        normalized = CoverageService._normalize_metric(metric)
        if normalized == "cityblock":
            return {"$in": ["cityblock", "manhattan"]}
        return normalized

    @staticmethod
    def _metric_for_ui(metric: str) -> str:
        return "manhattan" if metric == "cityblock" else metric

    def __init__(self, db: MongoDB, token_provider):
        """
        Args:
            db: MongoDB instance for data access.
            token_provider: Callable that returns a valid Databricks OAuth token.
        """
        self.db = db
        self._get_token = token_provider

    # ------------------------------------------------------------------
    # Embedding helpers
    # ------------------------------------------------------------------

    def get_embeddings(self, texts: List[str]) -> np.ndarray:
        """Get embeddings from the Databricks serving endpoint (databricks-bge-large-en).

        Args:
            texts: List of text strings to embed.

        Returns:
            numpy array of shape (len(texts), embedding_dim).
        """
        if not texts:
            return np.array([])

        url = f"{config.api_base_serving_endpoint}{config.embedding_model}/invocations"
        token = self._get_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        # Databricks embedding endpoint expects {"input": [...]}
        payload = {"input": texts}
        response = requests.post(url, headers=headers, json=payload, timeout=120)
        response.raise_for_status()

        data = response.json()
        # Response format: {"data": [{"embedding": [...], "index": 0}, ...]}
        embeddings = [item["embedding"] for item in sorted(data["data"], key=lambda x: x["index"])]
        return np.array(embeddings)

    # ------------------------------------------------------------------
    # Distance / similarity computation
    # ------------------------------------------------------------------

    def compute_distance_matrix(
        self,
        qa_embeddings: np.ndarray,
        corpus_embeddings: np.ndarray,
        metric: str = "cosine",
    ) -> np.ndarray:
        """Compute pairwise distance matrix between Q/A and corpus embeddings.

        Args:
            qa_embeddings: (N, D) array of Q/A embeddings.
            corpus_embeddings: (M, D) array of corpus chunk embeddings.
            metric: Distance metric – 'cosine', 'euclidean', or 'manhattan'.

        Returns:
            (N, M) distance matrix.
        """
        if metric == "manhattan":
            metric = "cityblock"
        if metric not in self.SUPPORTED_METRICS:
            raise ValueError(
                f"Unsupported metric '{metric}'. Choose from cosine, euclidean, manhattan."
            )
        return cdist(qa_embeddings, corpus_embeddings, metric=metric)

    # ------------------------------------------------------------------
    # Core coverage calculation
    # ------------------------------------------------------------------

    @staticmethod
    def _per_chunk_scores(dist_matrix: np.ndarray, metric: str) -> List[float]:
        """Convert distance matrix rows into per-corpus-chunk coverage scores."""
        if metric in ("cosine",):
            similarity_matrix = 1.0 - dist_matrix
            return similarity_matrix.max(axis=0).tolist()
        min_distances = dist_matrix.min(axis=0)
        max_dist = min_distances.max() if min_distances.max() > 0 else 1.0
        return (1.0 - min_distances / max_dist).tolist()

    def calculate_coverage(
        self,
        question_set_id: str,
        corpus_chunks: List[str],
        metric: str = "cosine",
    ) -> Dict[str, Any]:
        """Calculate Q/A coverage against the supplied corpus chunks.

        For each corpus chunk the *best* (minimum distance / maximum similarity)
        match across all Q/A pairs is recorded.  A cosine distance of 0 means
        perfect alignment; 1 means orthogonal.

        Args:
            question_set_id: Identifier for the question set in MongoDB.
            corpus_chunks: List of raw-text corpus chunks.
            metric: Distance metric to use.

        Returns:
            Dictionary with per-chunk scores, overall coverage, and metadata.
        """
        metric = self._normalize_metric(metric)
        if metric not in self.SUPPORTED_METRICS:
            raise ValueError(
                f"Unsupported metric '{metric}'. Choose from cosine, euclidean, manhattan."
            )

        # 1. Fetch Q/A pairs from MongoDB
        collection = self.db.get_collection(config.collection_name)
        qa_docs = list(collection.find(
            {"question_set_id": question_set_id},
            {"question": 1, "groundtruth": 1, "chunk": 1, "_id": 0},
        ))
        if not qa_docs:
            raise ValueError(f"No Q/A pairs found for question_set_id={question_set_id}")

        # Combine question + groundtruth for richer semantic representation
        qa_texts = [
            f"{doc.get('question', '')} {doc.get('groundtruth', '')}"
            for doc in qa_docs
        ]

        # 2. Get embeddings
        qa_embeddings = self.get_embeddings(qa_texts)
        corpus_embeddings = self.get_embeddings(corpus_chunks)

        # 3. Compute distance matrix (Q/A x Corpus)
        dist_matrix = self.compute_distance_matrix(qa_embeddings, corpus_embeddings, metric)
        per_chunk_scores = self._per_chunk_scores(dist_matrix, metric)

        overall_coverage = float(np.mean(per_chunk_scores))

        result = {
            "question_set_id": question_set_id,
            "metric": metric,
            "overall_coverage": round(overall_coverage, 4),
            "num_qa_pairs": len(qa_texts),
            "num_corpus_chunks": len(corpus_chunks),
            "per_chunk_scores": [round(s, 4) for s in per_chunk_scores],
            "calculated_at": utc_now().isoformat(),
        }

        # 5. Persist to MongoDB
        coverage_collection = self.db.get_collection("coverage_results")
        coverage_collection.update_one(
            {"question_set_id": question_set_id, "metric": metric},
            {"$set": result},
            upsert=True,
        )

        return result

    _QA_PROJECTION = {
        "chunk": 1,
        "collection_id": 1,
        "question_set_id": 1,
        "question": 1,
        "groundtruth": 1,
        "_id": 0,
    }

    def _fetch_qa_docs(
        self,
        question_set_id: str,
        collection_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Load Q/A rows by question_set_id, falling back to collection_id."""
        qa_col = self.db.get_collection(config.collection_name)
        docs = list(
            qa_col.find(
                {"question_set_id": question_set_id},
                self._QA_PROJECTION,
            )
        )
        if not docs and collection_id:
            docs = list(
                qa_col.find(
                    {"collection_id": collection_id},
                    self._QA_PROJECTION,
                )
            )
        return docs

    @staticmethod
    def _effective_question_set_id(
        question_set_id: str,
        qa_docs: List[Dict[str, Any]],
    ) -> str:
        ids = [d.get("question_set_id") for d in qa_docs if d.get("question_set_id")]
        if not ids:
            return question_set_id
        if question_set_id in ids:
            return question_set_id
        return Counter(ids).most_common(1)[0][0]

    @staticmethod
    def _chunks_from_qa_docs(qa_docs: List[Dict[str, Any]]) -> List[str]:
        """Build corpus chunk texts from Q/A rows (trace imports often lack chunk)."""
        seen: set[str] = set()
        chunks: List[str] = []

        def _add(text: Any) -> bool:
            value = (text or "").strip()
            if value and value not in seen:
                seen.add(value)
                chunks.append(value)
                return True
            return False

        for field in ("chunk", "groundtruth", "question"):
            for doc in qa_docs:
                _add(doc.get(field))
            if chunks:
                break
        return chunks

    @staticmethod
    def _collection_id_from_qa_docs(qa_docs: List[Dict[str, Any]]) -> Optional[str]:
        for doc in qa_docs:
            cid = doc.get("collection_id")
            if cid:
                return cid
        return None

    def _corpus_texts_for_collection(self, collection_id: str) -> List[str]:
        from services.corpus_service import CorpusService

        corpus = CorpusService(self.db).get_corpus(collection_id)
        if not corpus or not corpus.get("chunks"):
            return []
        return [
            c.get("text", "").strip()
            for c in corpus["chunks"]
            if c.get("text", "").strip()
        ]

    def resolve_corpus_chunks(
        self,
        question_set_id: str,
        collection_id: Optional[str] = None,
    ) -> Tuple[List[str], str]:
        """Resolve corpus chunk texts and the canonical question_set_id.

        Prefers the persisted corpus for the collection (full document chunks).
        Falls back to Q/A ``chunk``, then ``groundtruth``, then ``question`` text.
        """
        qa_docs = self._fetch_qa_docs(question_set_id, collection_id)
        if not qa_docs:
            hint = (
                f"question_set_id={question_set_id}"
                + (f", collection_id={collection_id}" if collection_id else "")
            )
            raise ValueError(f"No Q/A pairs found for {hint}")

        effective_qs_id = self._effective_question_set_id(question_set_id, qa_docs)
        collection_id = collection_id or self._collection_id_from_qa_docs(qa_docs)

        if collection_id:
            texts = self._corpus_texts_for_collection(collection_id)
            if texts:
                return texts, effective_qs_id

        chunks = self._chunks_from_qa_docs(qa_docs)
        if not chunks:
            raise ValueError(
                f"No corpus chunks found for question_set_id={effective_qs_id}. "
                "Create a corpus (POST /corpus/create) or ensure Q/A rows include text."
            )
        return chunks, effective_qs_id

    def analyze_question_set(
        self,
        question_set_id: str,
        collection_id: Optional[str] = None,
        metric: str = "cosine",
    ) -> Dict[str, Any]:
        """Run embedding-based coverage analysis and persist results."""
        corpus_chunks, effective_qs_id = self.resolve_corpus_chunks(
            question_set_id,
            collection_id,
        )
        result = self.calculate_coverage(
            question_set_id=effective_qs_id,
            corpus_chunks=corpus_chunks,
            metric=metric,
        )
        if effective_qs_id != question_set_id:
            result["requested_question_set_id"] = question_set_id
            result["resolved_question_set_id"] = effective_qs_id
        return result

    # ------------------------------------------------------------------
    # Gap / missed-context detection
    # ------------------------------------------------------------------

    def detect_missed_context(
        self,
        coverage_scores: List[float],
        threshold: float = 0.7,
    ) -> List[Dict[str, Any]]:
        """Identify corpus chunks whose coverage score falls below *threshold*.

        Args:
            coverage_scores: Per-chunk coverage scores (0-1).
            threshold: Minimum acceptable score.

        Returns:
            List of dicts with chunk_index and score for under-covered chunks.
        """
        missed = []
        for idx, score in enumerate(coverage_scores):
            if score < threshold:
                missed.append({"chunk_index": idx, "score": round(score, 4)})
        return missed

    def check_coverage_threshold(
        self,
        coverage_scores: List[float],
        threshold: float = 0.7,
    ) -> Dict[str, Any]:
        """Check whether overall and per-chunk coverage meets *threshold*.

        Returns:
            Dict with pass/fail status, overall score, and failing chunks.
        """
        overall = float(np.mean(coverage_scores)) if coverage_scores else 0.0
        missed = self.detect_missed_context(coverage_scores, threshold)
        return {
            "passed": overall >= threshold and len(missed) == 0,
            "overall_coverage": round(overall, 4),
            "threshold": threshold,
            "failing_chunks": missed,
            "num_failing": len(missed),
            "num_total": len(coverage_scores),
        }

    # ------------------------------------------------------------------
    # Reports & heatmap
    # ------------------------------------------------------------------

    def generate_coverage_report(
        self,
        question_set_id: str,
        metric: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return the full persisted coverage report for a question set.

        When `metric` is specified, the report for that metric is returned;
        otherwise the most recently calculated report (any metric) is returned.

        If no report exists yet, returns a descriptive error dict.
        """
        coverage_collection = self.db.get_collection("coverage_results")
        query: Dict[str, Any] = {
            "question_set_id": question_set_id,
            "type": {"$ne": "regeneration_request"},
        }
        if metric:
            query["metric"] = self._metric_storage_filter(metric)

        # Prefer most recent report when multiple metrics are stored.
        cursor = coverage_collection.find(query, {"_id": 0}).sort("calculated_at", -1)
        report = next(cursor, None)
        if not report:
            return {
                "error": (
                    f"No coverage report found for question_set_id={question_set_id}"
                    + (f" metric={self._metric_for_ui(metric)}" if metric else "")
                )
            }
        if report.get("metric"):
            report["metric"] = self._metric_for_ui(report["metric"])
        # Surface available metrics so UI can offer choices without a second round-trip.
        available_metrics = sorted(
            {
                self._metric_for_ui(r.get("metric"))
                for r in coverage_collection.find(
                    {"question_set_id": question_set_id, "type": {"$ne": "regeneration_request"}},
                    {"metric": 1},
                )
                if r.get("metric")
            }
        )
        report["available_metrics"] = available_metrics
        return report

    def get_threshold_config(self, user_id: str) -> Dict[str, Any]:
        """Return persisted per-user threshold + metric config (or defaults)."""
        coverage_collection = self.db.get_collection("coverage_results")
        doc = coverage_collection.find_one(
            {"type": "threshold_config", "user_id": user_id},
            {"_id": 0},
        )
        if not doc:
            return {
                "user_id": user_id,
                "threshold": 0.7,
                "metric": "cosine",
                "is_default": True,
            }
        return {
            "user_id": user_id,
            "threshold": float(doc.get("threshold", 0.7)),
            "metric": self._metric_for_ui(doc.get("metric", "cosine")),
            "updated_at": doc.get("updated_at"),
            "is_default": False,
        }

    def save_threshold_config(
        self,
        user_id: str,
        threshold: float,
        metric: str = "cosine",
    ) -> Dict[str, Any]:
        """Persist threshold + metric config for a user."""
        if metric == "manhattan":
            metric = "cityblock"
        if metric not in self.SUPPORTED_METRICS:
            raise ValueError(
                f"Unsupported metric '{metric}'. Choose from cosine, euclidean, manhattan."
            )
        coverage_collection = self.db.get_collection("coverage_results")
        coverage_collection.update_one(
            {"type": "threshold_config", "user_id": user_id},
            {
                "$set": {
                    "threshold": float(threshold),
                    "metric": metric,
                    "updated_at": utc_now().isoformat(),
                }
            },
            upsert=True,
        )
        return {
            "status": "configured",
            "user_id": user_id,
            "threshold": float(threshold),
            "metric": self._metric_for_ui(metric),
        }

    def get_coverage_heatmap(
        self,
        question_set_id: str,
        metric: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return per-chunk coverage data formatted for heatmap visualisation.

        Each entry includes chunk_index, score, and a human-readable band
        (high / medium / low).
        """
        report = self.generate_coverage_report(question_set_id, metric=metric)
        if "error" in report:
            return report

        scores = report.get("per_chunk_scores", [])
        heatmap_data = []
        for idx, score in enumerate(scores):
            if score >= 0.8:
                band = "high"
            elif score >= 0.5:
                band = "medium"
            else:
                band = "low"
            heatmap_data.append({
                "chunk_index": idx,
                "score": score,
                "band": band,
            })

        return {
            "question_set_id": question_set_id,
            "metric": report.get("metric"),
            "overall_coverage": report.get("overall_coverage"),
            "heatmap": heatmap_data,
        }

    # ------------------------------------------------------------------
    # Regeneration trigger
    # ------------------------------------------------------------------

    def trigger_regeneration(
        self,
        missed_chunks: List[Dict[str, Any]],
        question_set_id: str,
    ) -> Dict[str, Any]:
        """Record a regeneration request for under-covered corpus chunks.

        Persists the request in the ``coverage_results`` collection so that
        downstream jobs (e.g. Q/A generation pipeline) can pick it up.

        Args:
            missed_chunks: Output of :meth:`detect_missed_context`.
            question_set_id: Target question set.

        Returns:
            Confirmation dict with the number of chunks flagged.
        """
        if not missed_chunks:
            return {"status": "no_action", "message": "No missed chunks to regenerate."}

        coverage_collection = self.db.get_collection("coverage_results")
        regeneration_record = {
            "question_set_id": question_set_id,
            "type": "regeneration_request",
            "missed_chunk_indices": [c["chunk_index"] for c in missed_chunks],
            "num_missed": len(missed_chunks),
            "requested_at": utc_now().isoformat(),
            "status": "pending",
        }
        coverage_collection.insert_one(regeneration_record)

        return {
            "status": "regeneration_requested",
            "question_set_id": question_set_id,
            "num_chunks_flagged": len(missed_chunks),
        }
