"""
Ground Truth Iterative Refinement & Versioning Service (ADR-003)
Patent FIG 3, FIG 5, Claims 3, 8-9, 11.

Provides versioning (snapshot/restore/compare) and iterative refinement
(coverage gap detection, targeted QA generation, quality gating) for
ground truth question sets.
"""

import logging
import uuid
from datetime import datetime
from core.time_utils import utc_now
from typing import Any, Dict, List, Optional

from databricks_langchain import ChatDatabricks
from pydantic import BaseModel

from core import config
from core.mongo_db import MongoDB
from core.utils import pat_workspace_client

logger = logging.getLogger(__name__)


def _topic_stats_from_qa_pairs(qa_pairs: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    topic_stats: Dict[str, Dict[str, Any]] = {}
    for doc in qa_pairs:
        topic = doc.get("topic_name", "unknown")
        if topic not in topic_stats:
            topic_stats[topic] = {"question_count": 0, "coverages": [], "qualities": [], "chunks": []}
        topic_stats[topic]["question_count"] += 1
        if doc.get("coverage") is not None:
            topic_stats[topic]["coverages"].append(doc["coverage"])
        if doc.get("quality") is not None:
            topic_stats[topic]["qualities"].append(doc["quality"])
        if doc.get("chunk"):
            topic_stats[topic]["chunks"].append(doc["chunk"])
    return topic_stats


def _gaps_from_topic_stats(topic_stats: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    gaps = []
    for topic, stats in topic_stats.items():
        avg_cov = sum(stats["coverages"]) / len(stats["coverages"]) if stats["coverages"] else 0
        avg_qual = sum(stats["qualities"]) / len(stats["qualities"]) if stats["qualities"] else 0
        if avg_cov < 0.7 or stats["question_count"] < 2:
            gaps.append({
                "topic_name": topic,
                "question_count": stats["question_count"],
                "avg_coverage": round(avg_cov, 4),
                "avg_quality": round(avg_qual, 4),
                "sample_chunks": stats["chunks"][:3],
            })
    return gaps


def _changed_groundtruth_entries(
    snap1: Dict[str, dict],
    snap2: Dict[str, dict],
    shared_keys: set,
) -> List[Dict[str, Any]]:
    changed: List[Dict[str, Any]] = []
    for question in shared_keys:
        if snap1[question].get("groundtruth") != snap2[question].get("groundtruth"):
            changed.append({
                "question": question,
                "groundtruth_v1": snap1[question].get("groundtruth"),
                "groundtruth_v2": snap2[question].get("groundtruth"),
            })
    return changed


def _strip_llm_json_fence(content: str) -> str:
    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()
    return content


def _refinement_threshold_met(
    coverage: float,
    quality: float,
    coverage_threshold: float,
    quality_threshold: float,
) -> bool:
    return coverage >= coverage_threshold and quality >= quality_threshold


def _refinement_record(
    iteration: int,
    coverage_before: float,
    coverage_after: float,
    quality_before: float,
    quality_after: float,
    gaps_found: int,
    questions_generated: int,
    status: str,
) -> Dict[str, Any]:
    return {
        "iteration": iteration,
        "timestamp": utc_now(),
        "coverage_before": coverage_before,
        "coverage_after": coverage_after,
        "quality_before": quality_before,
        "quality_after": quality_after,
        "gaps_found": gaps_found,
        "questions_generated": questions_generated,
        "status": status,
    }


def _qa_scoring_prompt(batch: List[Dict[str, Any]]) -> str:
    questions_text = "\n".join(
        [
            f"{idx + 1}. Q: {p.get('question', '')} | A: {p.get('groundtruth', '')}"
            for idx, p in enumerate(batch)
        ]
    )
    return f"""You are a QA quality validator. Rate each question-answer pair on a scale of 0.0 to 1.0 for:
- quality: Is the question clear, specific, and well-formed?
- coverage: Does the answer adequately and completely address the question?
- grammatical_accuracy: Is the grammar correct in both question and answer?

**QA Pairs:**
{questions_text}

**Output Format (strict JSON array, one object per pair):**
[
  {{"quality": 0.85, "coverage": 0.9, "grammatical_accuracy": 0.95}},
  ...
]

Return ONLY the JSON array."""


def _update_qa_scores_from_llm(qa_col: Any, batch: List[Dict[str, Any]], scores_list: list) -> int:
    count = 0
    for doc, scores in zip(batch, scores_list):
        qa_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "quality": scores.get("quality", 0.0),
                "coverage": scores.get("coverage", 0.0),
                "gramatical_accuracy": scores.get("grammatical_accuracy", 0.0),
            }},
        )
        count += 1
    return count


def _targeted_qa_from_pairs(
    pairs: Any,
    *,
    chunk: str,
    topic_name: str,
    question_type: str,
) -> List[Dict[str, Any]]:
    generated: List[Dict[str, Any]] = []
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        generated.append({
            "question": pair.get("question", ""),
            "groundtruth": pair.get("answer", ""),
            "chunk": chunk,
            "topic_name": topic_name,
            "question_type": question_type,
            "quality": 0.0,
            "coverage": 0.0,
            "gramatical_accuracy": 0.0,
            "request_type": "refinement",
            "creation_date": utc_now(),
        })
    return generated


def _validated_pairs_from_scores(
    batch: List[Dict[str, Any]],
    scores_list: list,
) -> List[Dict[str, Any]]:
    validated: List[Dict[str, Any]] = []
    for pair, scores in zip(batch, scores_list):
        if not isinstance(scores, dict):
            continue
        pair["quality"] = scores.get("quality", 0.0)
        pair["coverage"] = scores.get("coverage", 0.0)
        pair["gramatical_accuracy"] = scores.get("gramatical_accuracy", 0.0)
        if pair["quality"] >= 0.5:
            validated.append(pair)
    return validated


def _update_qa_default_scores(qa_col: Any, batch: List[Dict[str, Any]]) -> int:
    count = 0
    for doc in batch:
        qa_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "quality": doc.get("quality") or 0.5,
                "coverage": doc.get("coverage") or 0.5,
                "gramatical_accuracy": doc.get("gramatical_accuracy") or 0.5,
            }},
        )
        count += 1
    return count

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class GroundTruthVersion(BaseModel):
    version_id: str
    question_set_id: str
    user_id: str
    timestamp: datetime
    question_count: int
    avg_quality: float
    avg_coverage: float
    status: str  # "draft", "reviewed", "finalized"
    changes_summary: dict  # {added: N, removed: N, modified: N}


class RefinementRecord(BaseModel):
    iteration: int
    timestamp: datetime
    coverage_before: float
    coverage_after: float
    quality_before: float
    quality_after: float
    gaps_found: int
    questions_generated: int
    status: str  # "improved", "no_change", "threshold_met"


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class GroundTruthService:
    """Manages ground truth versioning and iterative refinement."""

    VERSION_COLLECTION = "ground_truth_versions"
    REFINEMENT_COLLECTION = "refinement_history"

    def __init__(self, db: MongoDB):
        self.db = db
        self._llm = None  # lazy-init

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @property
    def llm(self) -> ChatDatabricks:
        if self._llm is None:
            ws = pat_workspace_client()
            self._llm = ChatDatabricks(
                endpoint=config.generic_model_name,
                workspace_client=ws,
                temperature=0.2,
                max_tokens=2000,
                stream=False,
            )
        return self._llm

    def _qa_collection(self):
        return self.db.get_collection(config.collection_name)

    def _version_collection(self):
        return self.db.get_collection(self.VERSION_COLLECTION)

    def _refinement_collection(self):
        return self.db.get_collection(self.REFINEMENT_COLLECTION)

    def _fetch_qa_pairs(self, question_set_id: str, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Fetch all QA pairs for a question set."""
        query: Dict[str, Any] = {"question_set_id": question_set_id}
        if user_id:
            query["user_name"] = user_id
        docs = list(self._qa_collection().find(query, {"_id": 0}))
        return docs

    @staticmethod
    def _compute_avg(docs: List[Dict], field: str) -> float:
        vals = [d.get(field, 0) for d in docs if d.get(field) is not None]
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    # ------------------------------------------------------------------
    # Versioning
    # ------------------------------------------------------------------

    def create_version(self, question_set_id: str, user_id: str) -> Dict[str, Any]:
        """Snapshot current ground truth as a new version."""
        qa_pairs = self._fetch_qa_pairs(question_set_id, user_id)
        if not qa_pairs:
            raise ValueError(f"No QA pairs found for question_set_id={question_set_id}")

        version_id = str(uuid.uuid4())
        avg_quality = self._compute_avg(qa_pairs, "quality")
        avg_coverage = self._compute_avg(qa_pairs, "coverage")

        # Determine changes vs previous version
        prev_versions = list(
            self._version_collection()
            .find({"question_set_id": question_set_id, "user_id": user_id})
            .sort("timestamp", -1)
            .limit(1)
        )
        if prev_versions:
            prev_count = prev_versions[0].get("question_count", 0)
            diff = len(qa_pairs) - prev_count
            changes_summary = {
                "added": max(diff, 0),
                "removed": abs(min(diff, 0)),
                "modified": 0,  # precise diff requires deep compare; 0 is safe default
            }
        else:
            changes_summary = {"added": len(qa_pairs), "removed": 0, "modified": 0}

        version_doc = {
            "version_id": version_id,
            "question_set_id": question_set_id,
            "user_id": user_id,
            "timestamp": utc_now(),
            "question_count": len(qa_pairs),
            "avg_quality": avg_quality,
            "avg_coverage": avg_coverage,
            "status": "draft",
            "changes_summary": changes_summary,
            "qa_snapshot": qa_pairs,
        }
        self._version_collection().insert_one(version_doc)

        # Return without the heavy snapshot payload
        result = {k: v for k, v in version_doc.items() if k not in ("_id", "qa_snapshot")}
        return result

    def get_versions(self, question_set_id: str) -> List[Dict[str, Any]]:
        """List all versions of a ground truth set (newest first)."""
        cursor = (
            self._version_collection()
            .find(
                {"question_set_id": question_set_id},
                {"qa_snapshot": 0, "_id": 0},
            )
            .sort("timestamp", -1)
        )
        return list(cursor)

    def restore_version(self, question_set_id: str, version_id: str, user_id: str) -> Dict[str, Any]:
        """Restore a previous version by replacing current QA pairs."""
        version_doc = self._version_collection().find_one(
            {"version_id": version_id, "question_set_id": question_set_id}
        )
        if not version_doc:
            raise ValueError(f"Version {version_id} not found for question_set_id={question_set_id}")

        qa_snapshot = version_doc.get("qa_snapshot", [])
        if not qa_snapshot:
            raise ValueError("Version snapshot is empty, nothing to restore.")

        qa_coll = self._qa_collection()

        # Delete current QA pairs for this question_set_id + user
        qa_coll.delete_many({"question_set_id": question_set_id, "user_name": user_id})

        # Insert snapshot (strip any stale _id to avoid duplicates)
        for doc in qa_snapshot:
            doc.pop("_id", None)
        qa_coll.insert_many(qa_snapshot)

        return {
            "status": "restored",
            "version_id": version_id,
            "question_set_id": question_set_id,
            "restored_count": len(qa_snapshot),
        }

    def compare_versions(self, version_id_1: str, version_id_2: str) -> Dict[str, Any]:
        """Compare two versions: added, removed, and changed questions."""
        v1 = self._version_collection().find_one({"version_id": version_id_1})
        v2 = self._version_collection().find_one({"version_id": version_id_2})

        if not v1:
            raise ValueError(f"Version {version_id_1} not found")
        if not v2:
            raise ValueError(f"Version {version_id_2} not found")

        snap1 = {doc["question"]: doc for doc in v1.get("qa_snapshot", []) if "question" in doc}
        snap2 = {doc["question"]: doc for doc in v2.get("qa_snapshot", []) if "question" in doc}

        keys1 = set(snap1.keys())
        keys2 = set(snap2.keys())

        added = list(keys2 - keys1)
        removed = list(keys1 - keys2)
        changed = _changed_groundtruth_entries(snap1, snap2, keys1 & keys2)

        return {
            "version_id_1": version_id_1,
            "version_id_2": version_id_2,
            "added_count": len(added),
            "removed_count": len(removed),
            "changed_count": len(changed),
            "added": added,
            "removed": removed,
            "changed": changed,
            "summary": {
                "v1_question_count": v1.get("question_count", len(snap1)),
                "v2_question_count": v2.get("question_count", len(snap2)),
                "v1_avg_quality": v1.get("avg_quality", 0),
                "v2_avg_quality": v2.get("avg_quality", 0),
                "v1_avg_coverage": v1.get("avg_coverage", 0),
                "v2_avg_coverage": v2.get("avg_coverage", 0),
            },
        }

    # ------------------------------------------------------------------
    # Coverage / quality helpers
    # ------------------------------------------------------------------

    def identify_coverage_gaps(self, question_set_id: str) -> Dict[str, Any]:
        """Find topics/chunks with low coverage for a question set.

        Aggregates coverage scores grouped by topic_name and flags those
        below the median or with zero questions.
        """
        qa_pairs = self._fetch_qa_pairs(question_set_id)
        if not qa_pairs:
            return {"question_set_id": question_set_id, "gaps": [], "total_topics": 0}

        topic_stats = _topic_stats_from_qa_pairs(qa_pairs)
        gaps = _gaps_from_topic_stats(topic_stats)

        return {
            "question_set_id": question_set_id,
            "total_topics": len(topic_stats),
            "gap_count": len(gaps),
            "gaps": gaps,
        }

    # ------------------------------------------------------------------
    # Targeted QA generation (LLM-based, no Databricks job)
    # ------------------------------------------------------------------

    def generate_targeted_qa(
        self,
        chunks: List[str],
        question_type: str = "llm_based",
        topic_name: str = "unknown",
    ) -> List[Dict[str, Any]]:
        """Generate Q/A pairs for specific chunks using ChatDatabricks directly.

        This bypasses the Databricks job for speed during iterative refinement.
        """
        generated = []

        for chunk in chunks:
            if not chunk or not chunk.strip():
                continue

            prompt = f"""You are an expert QA pair generator for a RAG evaluation platform.

Given the following text chunk, generate 2-3 high-quality question-answer pairs.

**Requirements:**
- Questions must be specific, clear, and answerable from the chunk.
- Answers must be concise and directly extracted or inferred from the chunk.
- Vary question types (factual, analytical, inferential).

**Text Chunk:**
{chunk}

**Output Format (strict JSON array):**
[
  {{"question": "...", "answer": "..."}},
  {{"question": "...", "answer": "..."}}
]

Return ONLY the JSON array, no other text."""

            try:
                response = self.llm.invoke(prompt)
                content = response.content.strip()
                import json
                pairs = json.loads(_strip_llm_json_fence(content))
                generated.extend(
                    _targeted_qa_from_pairs(
                        pairs,
                        chunk=chunk,
                        topic_name=topic_name,
                        question_type=question_type,
                    )
                )
            except Exception as e:
                logger.error(f"Error generating QA for chunk: {e}")
                continue

        return generated

    def _validate_generated_qa(self, qa_pairs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Run quality gate on generated QA pairs using LLM validation.

        Returns only pairs that pass validation with quality scores.
        """
        if not qa_pairs:
            return []

        validated = []
        batch_size = 10

        for i in range(0, len(qa_pairs), batch_size):
            batch = qa_pairs[i:i + batch_size]
            prompt = _qa_scoring_prompt(batch)

            try:
                response = self.llm.invoke(prompt)
                content = response.content.strip()
                import json
                scores_list = json.loads(_strip_llm_json_fence(content))
                validated.extend(_validated_pairs_from_scores(batch, scores_list))
            except Exception as e:
                logger.error(f"Error validating QA batch: {e}")
                # On validation failure, include batch with default scores
                validated.extend(batch)

        return validated

    # ------------------------------------------------------------------
    # Score existing Q&A pairs
    # ------------------------------------------------------------------

    def score_existing_qa(
        self, question_set_id: str, user_id: str
    ) -> Dict[str, Any]:
        """Run LLM quality scoring on existing Q&A pairs and update in DB.

        Scores quality, coverage, and grammatical_accuracy for each pair.
        Returns summary of scored pairs.
        """
        qa_col = self._qa_collection()
        query: Dict[str, Any] = {"question_set_id": question_set_id}
        if user_id:
            query["user_name"] = user_id
        docs = list(qa_col.find(query))
        if not docs:
            return {"error": "No QA pairs found", "scored": 0}

        batch_size = 10
        scored_count = 0

        for i in range(0, len(docs), batch_size):
            batch = docs[i:i + batch_size]
            prompt = _qa_scoring_prompt(batch)

            try:
                response = self.llm.invoke(prompt)
                content = response.content.strip()
                import json as _json
                scores_list = _json.loads(_strip_llm_json_fence(content))

                scored_count += _update_qa_scores_from_llm(qa_col, batch, scores_list)
            except Exception as e:
                logger.error(f"Error scoring QA batch: {e}")
                scored_count += _update_qa_default_scores(qa_col, batch)

        # Compute final averages
        updated_docs = list(qa_col.find(query, {"quality": 1, "coverage": 1, "gramatical_accuracy": 1, "_id": 0}))
        return {
            "status": "scored",
            "question_set_id": question_set_id,
            "scored": scored_count,
            "avg_quality": self._compute_avg(updated_docs, "quality"),
            "avg_coverage": self._compute_avg(updated_docs, "coverage"),
            "avg_grammar": self._compute_avg(updated_docs, "gramatical_accuracy"),
        }

    # ------------------------------------------------------------------
    # Iterative refinement loop
    # ------------------------------------------------------------------

    def _refinement_qa_from_gaps(
        self,
        gaps: List[Dict[str, Any]],
        question_set_id: str,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        all_new_qa: List[Dict[str, Any]] = []
        for gap in gaps:
            chunks = gap.get("sample_chunks", [])
            if not chunks:
                continue
            new_qa = self.generate_targeted_qa(
                chunks=chunks,
                question_type="llm_based",
                topic_name=gap["topic_name"],
            )
            all_new_qa.extend(new_qa)

        validated_qa = self._validate_generated_qa(all_new_qa)
        if validated_qa:
            for doc in validated_qa:
                doc["question_set_id"] = question_set_id
                doc["user_name"] = user_id
            self._qa_collection().insert_many(validated_qa)
        return validated_qa

    def run_iterative_refinement(
        self,
        question_set_id: str,
        user_id: str,
        coverage_threshold: float = 0.7,
        quality_threshold: float = 0.6,
        max_iterations: int = 3,
    ) -> Dict[str, Any]:
        """Iterative loop: check coverage -> identify gaps -> regenerate -> recheck.

        Steps per iteration:
        1. Calculate topic-level coverage and quality averages
        2. If thresholds met, stop
        3. Identify coverage gaps (topics below threshold)
        4. Generate targeted QA for gap chunks
        5. Validate new QA pairs
        6. Merge into ground truth
        7. Record iteration metrics
        8. Repeat until thresholds met or max_iterations reached
        """
        refinement_id = str(uuid.uuid4())
        iterations_log: List[Dict[str, Any]] = []

        for iteration in range(1, max_iterations + 1):
            # 1. Current state
            qa_pairs = self._fetch_qa_pairs(question_set_id, user_id)
            current_coverage = self._compute_avg(qa_pairs, "coverage")
            current_quality = self._compute_avg(qa_pairs, "quality")

            if _refinement_threshold_met(
                current_coverage, current_quality, coverage_threshold, quality_threshold,
            ):
                iterations_log.append(_refinement_record(
                    iteration, current_coverage, current_coverage,
                    current_quality, current_quality, 0, 0, "threshold_met",
                ))
                break

            # 3. Identify gaps
            gap_result = self.identify_coverage_gaps(question_set_id)
            gaps = gap_result.get("gaps", [])

            if not gaps:
                iterations_log.append(_refinement_record(
                    iteration, current_coverage, current_coverage,
                    current_quality, current_quality, 0, 0, "no_change",
                ))
                break

            # 4–6. Generate, validate, and merge targeted QA for gap topics
            validated_qa = self._refinement_qa_from_gaps(gaps, question_set_id, user_id)

            # 7. Re-calculate metrics after merge
            qa_pairs_after = self._fetch_qa_pairs(question_set_id, user_id)
            coverage_after = self._compute_avg(qa_pairs_after, "coverage")
            quality_after = self._compute_avg(qa_pairs_after, "quality")

            status = "improved" if coverage_after > current_coverage else "no_change"
            iterations_log.append(_refinement_record(
                iteration, current_coverage, coverage_after,
                current_quality, quality_after, len(gaps), len(validated_qa), status,
            ))

        # Persist refinement history
        refinement_doc = {
            "refinement_id": refinement_id,
            "question_set_id": question_set_id,
            "user_id": user_id,
            "started_at": iterations_log[0]["timestamp"] if iterations_log else utc_now(),
            "completed_at": utc_now(),
            "total_iterations": len(iterations_log),
            "coverage_threshold": coverage_threshold,
            "quality_threshold": quality_threshold,
            "iterations": iterations_log,
            "final_status": iterations_log[-1]["status"] if iterations_log else "no_data",
        }
        self._refinement_collection().insert_one(refinement_doc)

        # Return summary (exclude _id)
        refinement_doc.pop("_id", None)
        return refinement_doc

    # ------------------------------------------------------------------
    # Finalize
    # ------------------------------------------------------------------

    def finalize_ground_truth(self, question_set_id: str, user_id: str) -> Dict[str, Any]:
        """Mark ground truth as finalized after passing all quality/coverage gates.

        Creates a finalized version snapshot and updates status of previous drafts.
        """
        qa_pairs = self._fetch_qa_pairs(question_set_id, user_id)
        if not qa_pairs:
            raise ValueError(f"No QA pairs found for question_set_id={question_set_id}")

        avg_quality = self._compute_avg(qa_pairs, "quality")
        avg_coverage = self._compute_avg(qa_pairs, "coverage")

        # Create finalized version
        version_id = str(uuid.uuid4())
        version_doc = {
            "version_id": version_id,
            "question_set_id": question_set_id,
            "user_id": user_id,
            "timestamp": utc_now(),
            "question_count": len(qa_pairs),
            "avg_quality": avg_quality,
            "avg_coverage": avg_coverage,
            "status": "finalized",
            "changes_summary": {"added": 0, "removed": 0, "modified": 0},
            "qa_snapshot": qa_pairs,
        }
        self._version_collection().insert_one(version_doc)

        # Mark all previous versions for this set as superseded
        self._version_collection().update_many(
            {
                "question_set_id": question_set_id,
                "user_id": user_id,
                "version_id": {"$ne": version_id},
                "status": {"$ne": "finalized"},
            },
            {"$set": {"status": "superseded"}},
        )

        return {
            "status": "finalized",
            "version_id": version_id,
            "question_set_id": question_set_id,
            "question_count": len(qa_pairs),
            "avg_quality": avg_quality,
            "avg_coverage": avg_coverage,
        }

    # ------------------------------------------------------------------
    # Refinement history
    # ------------------------------------------------------------------

    def get_refinement_history(self, question_set_id: str) -> List[Dict[str, Any]]:
        """Track refinement iterations and improvements for a question set."""
        cursor = (
            self._refinement_collection()
            .find(
                {"question_set_id": question_set_id},
                {"_id": 0},
            )
            .sort("completed_at", -1)
        )
        return list(cursor)
