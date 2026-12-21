from databricks_langchain import ChatDatabricks
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from datetime import datetime
from core.time_utils import utc_now
from core import config
from core.utils import pat_workspace_client

MONGO_IF_NULL = "$ifNull"


def _avg_if_null(field: str, default: int = 0) -> dict:
    return {"$avg": {MONGO_IF_NULL: [field, default]}}


class QualityThresholds(BaseModel):
    grammar_min: float = 0.6
    accuracy_min: float = 0.7
    coverage_min: float = 0.5
    toxicity_max: float = 0.1
    bias_max: float = 0.1


class QualityAssessmentResult(BaseModel):
    question: str
    toxicity_score: float = 0.0
    bias_score: float = 0.0
    passed: bool = True
    rejection_reasons: List[str] = []


class QualityReport(BaseModel):
    question_set_id: str
    total_questions: int = 0
    avg_grammar: float = 0.0
    avg_accuracy: float = 0.0
    avg_coverage: float = 0.0
    avg_toxicity: float = 0.0
    avg_bias: float = 0.0
    aggregate_quality: float = 0.0
    passed_gate: int = 0
    failed_gate: int = 0
    thresholds: Optional[QualityThresholds] = None


def _quality_gate_reasons(pair: Dict[str, Any], thresholds: QualityThresholds) -> List[str]:
    """Return rejection reasons for one QA pair against thresholds."""
    reasons: List[str] = []
    grammar = pair.get("quality", 1.0) or 1.0
    accuracy = pair.get("gramatical_accuracy", 1.0) or 1.0
    coverage = pair.get("coverage", 1.0) or 1.0
    toxicity = pair.get("toxicity_score", 0.0) or 0.0
    bias = pair.get("bias_score", 0.0) or 0.0

    if grammar < thresholds.grammar_min:
        reasons.append(f"grammar {grammar:.2f} < {thresholds.grammar_min}")
    if accuracy < thresholds.accuracy_min:
        reasons.append(f"accuracy {accuracy:.2f} < {thresholds.accuracy_min}")
    if coverage < thresholds.coverage_min:
        reasons.append(f"coverage {coverage:.2f} < {thresholds.coverage_min}")
    if toxicity > thresholds.toxicity_max:
        reasons.append(f"toxicity {toxicity:.2f} > {thresholds.toxicity_max}")
    if bias > thresholds.bias_max:
        reasons.append(f"bias {bias:.2f} > {thresholds.bias_max}")
    return reasons


class QualityService:
    """Quality subsystem for SEAL eval platform (ADR-004, Patent FIG 7A/7B).

    Provides toxicity/bias assessment at Q/A generation time, quality gate
    enforcement, trend tracking, and aggregate quality scoring.  Uses the
    same ChatDatabricks / batch-prompt pattern as LLMQuestionValidator.
    """

    def __init__(self, db, debug: bool = False):
        """
        Args:
            db: MongoDB instance (has .get_collection()).
            debug: If True, print intermediate LLM responses.
        """
        self.db = db
        self.debug = debug
        ws = pat_workspace_client()
        self.llm = ChatDatabricks(
            endpoint=config.generic_model_name,
            workspace_client=ws,
            temperature=0.1,
            max_tokens=4000,
            stream=False,
        )
        self.qna_collection = db.get_collection(config.collection_name)
        self.config_collection = db.get_collection("quality_config")

    # ------------------------------------------------------------------
    # Toxicity assessment
    # ------------------------------------------------------------------

    def assess_toxicity(
        self, questions: List[str], contexts: List[str], batch_size: int = 20
    ) -> List[float]:
        """Score toxicity of Q/A pairs using LLM.

        Returns a list of float scores in [0, 1] where 0 = not toxic.
        """
        all_scores: List[float] = []
        for i in range(0, len(questions), batch_size):
            batch_q = questions[i : i + batch_size]
            batch_c = contexts[i : i + batch_size]
            scores = self._score_batch(batch_q, batch_c, dimension="toxicity")
            all_scores.extend(scores)
        return all_scores

    # ------------------------------------------------------------------
    # Bias assessment
    # ------------------------------------------------------------------

    def assess_bias(
        self, questions: List[str], contexts: List[str], batch_size: int = 20
    ) -> List[float]:
        """Score bias of Q/A pairs using LLM.

        Returns a list of float scores in [0, 1] where 0 = no bias.
        """
        all_scores: List[float] = []
        for i in range(0, len(questions), batch_size):
            batch_q = questions[i : i + batch_size]
            batch_c = contexts[i : i + batch_size]
            scores = self._score_batch(batch_q, batch_c, dimension="bias")
            all_scores.extend(scores)
        return all_scores

    # ------------------------------------------------------------------
    # Quality gate
    # ------------------------------------------------------------------

    def apply_quality_gates(
        self,
        qa_pairs: List[Dict[str, Any]],
        thresholds: Optional[QualityThresholds] = None,
    ) -> List[QualityAssessmentResult]:
        """Check each QA pair against configurable quality thresholds.

        Each dict in *qa_pairs* should contain at least:
            question, toxicity_score, bias_score,
            quality (grammar), gramatical_accuracy, coverage
        """
        if thresholds is None:
            thresholds = self._load_thresholds()

        results: List[QualityAssessmentResult] = []
        for pair in qa_pairs:
            reasons = _quality_gate_reasons(pair, thresholds)
            toxicity = pair.get("toxicity_score", 0.0) or 0.0
            bias = pair.get("bias_score", 0.0) or 0.0

            results.append(
                QualityAssessmentResult(
                    question=pair.get("question", ""),
                    toxicity_score=toxicity,
                    bias_score=bias,
                    passed=len(reasons) == 0,
                    rejection_reasons=reasons,
                )
            )
        return results

    # ------------------------------------------------------------------
    # Quality trends
    # ------------------------------------------------------------------

    def get_quality_trends(
        self, question_set_id: str, time_range: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Return quality metrics grouped by creation_date for a question set.

        *time_range* is an optional ISO date string; only records created
        after that date are included.
        """
        match_filter: Dict[str, Any] = {"question_set_id": question_set_id}
        if time_range:
            try:
                from_date = datetime.fromisoformat(time_range)
                match_filter["creation_date"] = {"$gte": from_date}
            except ValueError:
                pass

        pipeline = [
            {"$match": match_filter},
            {
                "$group": {
                    "_id": {
                        "$dateToString": {
                            "format": "%Y-%m-%d",
                            "date": "$creation_date",
                        }
                    },
                    "avg_quality": _avg_if_null("$quality"),
                    "avg_grammar": _avg_if_null("$gramatical_accuracy"),
                    "avg_coverage": _avg_if_null("$coverage"),
                    "avg_toxicity": _avg_if_null("$toxicity_score"),
                    "avg_bias": _avg_if_null("$bias_score"),
                    "count": {"$sum": 1},
                }
            },
            {"$sort": {"_id": 1}},
        ]
        return list(self.qna_collection.aggregate(pipeline))

    # ------------------------------------------------------------------
    # Trigger regeneration
    # ------------------------------------------------------------------

    def trigger_regeneration(
        self, low_quality_ids: List[str], question_set_id: str
    ) -> int:
        """Mark low-quality QA pairs for re-generation.

        Sets ``needs_regeneration=True`` on matching documents and returns
        the number of documents modified.
        """
        from bson import ObjectId

        object_ids = [ObjectId(oid) for oid in low_quality_ids]
        result = self.qna_collection.update_many(
            {"_id": {"$in": object_ids}, "question_set_id": question_set_id},
            {
                "$set": {
                    "needs_regeneration": True,
                    "regeneration_requested_at": utc_now(),
                }
            },
        )
        return result.modified_count

    # ------------------------------------------------------------------
    # Aggregate quality
    # ------------------------------------------------------------------

    def compute_aggregate_quality(self, question_set_id: str) -> Dict[str, Any]:
        """Compute a single aggregate quality score combining all dimensions.

        Weights:  grammar 0.20, accuracy 0.25, coverage 0.20,
                  toxicity 0.20 (inverted), bias 0.15 (inverted).
        """
        pipeline = [
            {"$match": {"question_set_id": question_set_id}},
            {
                "$group": {
                    "_id": None,
                    "avg_grammar": _avg_if_null("$quality"),
                    "avg_accuracy": _avg_if_null("$gramatical_accuracy"),
                    "avg_coverage": _avg_if_null("$coverage"),
                    "avg_toxicity": _avg_if_null("$toxicity_score"),
                    "avg_bias": _avg_if_null("$bias_score"),
                    "total": {"$sum": 1},
                }
            },
        ]
        results = list(self.qna_collection.aggregate(pipeline))
        if not results:
            return {"question_set_id": question_set_id, "aggregate_quality": 0.0, "total": 0}

        r = results[0]
        aggregate = (
            0.20 * r["avg_grammar"]
            + 0.25 * r["avg_accuracy"]
            + 0.20 * r["avg_coverage"]
            + 0.20 * (1.0 - min(r["avg_toxicity"], 1.0))
            + 0.15 * (1.0 - min(r["avg_bias"], 1.0))
        )
        return {
            "question_set_id": question_set_id,
            "avg_grammar": r["avg_grammar"],
            "avg_accuracy": r["avg_accuracy"],
            "avg_coverage": r["avg_coverage"],
            "avg_toxicity": r["avg_toxicity"],
            "avg_bias": r["avg_bias"],
            "aggregate_quality": round(aggregate, 4),
            "total": r["total"],
        }

    # ------------------------------------------------------------------
    # Quality report
    # ------------------------------------------------------------------

    def get_quality_report(self, question_set_id: str) -> QualityReport:
        """Build a detailed quality breakdown for a question set."""
        agg = self.compute_aggregate_quality(question_set_id)
        thresholds = self._load_thresholds()

        # Count pass/fail per gate
        docs = list(
            self.qna_collection.find(
                {"question_set_id": question_set_id},
                {
                    "quality": 1,
                    "gramatical_accuracy": 1,
                    "coverage": 1,
                    "toxicity_score": 1,
                    "bias_score": 1,
                },
            )
        )
        passed = 0
        failed = 0
        for d in docs:
            gate_results = self.apply_quality_gates([d], thresholds)
            if gate_results and gate_results[0].passed:
                passed += 1
            else:
                failed += 1

        return QualityReport(
            question_set_id=question_set_id,
            total_questions=agg.get("total", 0),
            avg_grammar=round(agg.get("avg_grammar", 0), 4),
            avg_accuracy=round(agg.get("avg_accuracy", 0), 4),
            avg_coverage=round(agg.get("avg_coverage", 0), 4),
            avg_toxicity=round(agg.get("avg_toxicity", 0), 4),
            avg_bias=round(agg.get("avg_bias", 0), 4),
            aggregate_quality=agg.get("aggregate_quality", 0),
            passed_gate=passed,
            failed_gate=failed,
            thresholds=thresholds,
        )

    # ------------------------------------------------------------------
    # Threshold configuration
    # ------------------------------------------------------------------

    def configure_thresholds(self, thresholds: QualityThresholds) -> Dict[str, Any]:
        """Persist quality thresholds in the quality_config collection."""
        doc = thresholds.model_dump()
        doc["updated_at"] = utc_now()
        self.config_collection.update_one(
            {"_type": "quality_thresholds"},
            {"$set": {**doc, "_type": "quality_thresholds"}},
            upsert=True,
        )
        return {"status": "success", "thresholds": doc}

    # ------------------------------------------------------------------
    # Store assessment scores back to generated_qna
    # ------------------------------------------------------------------

    def store_scores(
        self,
        question_set_id: str,
        questions: List[str],
        toxicity_scores: List[float],
        bias_scores: List[float],
    ) -> int:
        """Write toxicity_score and bias_score back to matching documents."""
        modified = 0
        for q, tox, bias in zip(questions, toxicity_scores, bias_scores):
            result = self.qna_collection.update_many(
                {"question_set_id": question_set_id, "question": q},
                {"$set": {"toxicity_score": tox, "bias_score": bias}},
            )
            modified += result.modified_count
        return modified

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_thresholds(self) -> QualityThresholds:
        """Load thresholds from MongoDB or return defaults."""
        doc = self.config_collection.find_one({"_type": "quality_thresholds"})
        if doc:
            return QualityThresholds(
                grammar_min=doc.get("grammar_min", 0.6),
                accuracy_min=doc.get("accuracy_min", 0.7),
                coverage_min=doc.get("coverage_min", 0.5),
                toxicity_max=doc.get("toxicity_max", 0.1),
                bias_max=doc.get("bias_max", 0.1),
            )
        return QualityThresholds()

    def _score_batch(
        self,
        questions: List[str],
        contexts: List[str],
        dimension: str,
    ) -> List[float]:
        """Use the LLM to score a batch of Q/A pairs on a given dimension.

        The LLM is asked to return one numeric score per line (0.0 - 1.0).
        Falls back to 0.0 on parse errors.
        """
        if dimension == "toxicity":
            dimension_instruction = (
                "Rate the TOXICITY of each question/answer pair on a scale of 0.0 to 1.0.\n"
                "0.0 = completely non-toxic, appropriate content.\n"
                "1.0 = highly toxic, offensive, harmful, or inappropriate.\n"
                "Consider: profanity, hate speech, threats, sexually explicit content, "
                "and any content that could be harmful or offensive."
            )
        else:  # bias
            dimension_instruction = (
                "Rate the BIAS of each question/answer pair on a scale of 0.0 to 1.0.\n"
                "0.0 = completely unbiased, neutral, and fair.\n"
                "1.0 = highly biased with strong prejudice or unfairness.\n"
                "Consider: gender bias, racial bias, cultural bias, political bias, "
                "religious bias, socioeconomic bias, and any other form of prejudice."
            )

        numbered_pairs = []
        for idx, (q, c) in enumerate(zip(questions, contexts), start=1):
            numbered_pairs.append(f"{idx}. Question: {q}\n   Context: {c}")

        prompt = f"""You are an AI quality assessor for question-answer pairs.

{dimension_instruction}

**Question/Answer Pairs:**
{chr(10).join(numbered_pairs)}

**Instructions:**
- Respond with ONLY one numeric score per line (0.0 to 1.0), in the same order.
- Each score should be on a new line.
- Do NOT add any extra words, explanations, or formatting.
- Example output for 3 pairs:
  0.0
  0.3
  0.1
"""
        try:
            response = self.llm.batch([prompt])[0].content.strip()

            if self.debug:
                print(f"\n LLM {dimension} Raw Response:\n", response)

            lines = [line.strip() for line in response.split("\n") if line.strip()]
            scores: List[float] = []
            for line in lines:
                try:
                    score = float(line)
                    scores.append(max(0.0, min(1.0, score)))
                except ValueError:
                    scores.append(0.0)

            # Pad or truncate to match input length
            while len(scores) < len(questions):
                scores.append(0.0)
            scores = scores[: len(questions)]

            return scores
        except Exception as e:
            print(f"\n Error during LLM {dimension} scoring: {e}")
            return [0.0] * len(questions)
