"""
Model Management Service for SEAL Eval Platform (ADR-010)
Handles model versioning, A/B testing, comparison, registry, and health monitoring.
"""

from pydantic import BaseModel, ConfigDict, model_validator
from typing import List, Dict, Any, Optional
from core.time_utils import utc_now
import logging
import uuid

logger = logging.getLogger(__name__)

_EVAL_METRIC_KEYS = [
    "accuracy_correctness_deepeval", "answer_relevancy",
    "bias", "toxicity", "answer_semantic_similarity", "answer_correctness",
]

_HEALTH_METRIC_KEYS = [
    "accuracy_correctness_deepeval", "answer_relevancy",
    "answer_semantic_similarity", "answer_correctness",
]

# Lower scores are better for these; invert before averaging for a winner.
_LOWER_IS_BETTER_METRICS = frozenset({"bias", "toxicity"})

# Dimensions scored by the "ab_comparison_v1" LLM-judge rubric (registered in
# services/llm_judge_service.py) — kept here as a plain constant so this
# module doesn't need the judge rubric registry just to know the dim names.
_AB_RUBRIC_DIMENSIONS = ["depth", "accuracy", "context_relevance", "clarity"]

_PLACEHOLDER_RAG_RESPONSES = ("connection not found",)


def _is_placeholder_rag_response(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    return stripped in _PLACEHOLDER_RAG_RESPONSES or stripped.startswith("error occured,")


def _collect_metric_scores(docs: list, metric_keys: list) -> Dict[str, list]:
    all_scores = {k: [] for k in metric_keys}
    for doc in docs:
        for run_batch in doc.get("result", []):
            if not isinstance(run_batch, list):
                run_batch = [run_batch]
            for item in run_batch:
                _append_item_metric_scores(item, metric_keys, all_scores)
    return all_scores


def _append_item_metric_scores(
    item: Any,
    metric_keys: list,
    all_scores: Dict[str, list],
) -> None:
    if not isinstance(item, dict):
        return
    if _is_placeholder_rag_response(item.get("rag_response")):
        # Placeholder / invoke failure — not a scored answer.
        return
    for key in metric_keys:
        if key not in item:
            continue
        val = item[key]
        if isinstance(val, dict) and "score" in val:
            val = val["score"]
        parsed = _as_optional_float(val)
        if parsed is not None:
            all_scores[key].append(parsed)


def _as_optional_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = float(val)
    except (TypeError, ValueError):
        return None
    if parsed != parsed:  # NaN
        return None
    return parsed


def _has_numeric_means(means: Dict[str, Optional[float]]) -> bool:
    return any(v is not None for v in (means or {}).values())


def _means_from_scores(all_scores: Dict[str, list]) -> Dict[str, Optional[float]]:
    from statistics import mean as stat_mean
    return {
        k: round(stat_mean(v), 4) if v else None
        for k, v in all_scores.items()
    }


def _health_status_from_score(overall: float) -> str:
    if overall >= 0.7:
        return "healthy"
    if overall >= 0.5:
        return "degraded"
    return "unhealthy"


def _numeric_metric_scores(scores: Any) -> Dict[str, float]:
    if not isinstance(scores, dict):
        return {}
    out: Dict[str, float] = {}
    for key, val in scores.items():
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            continue
        out[str(key)] = float(val)
    return out


def _arm_performance(
    scores: Any,
    metrics: Optional[List[str]] = None,
) -> Optional[float]:
    """Mean performance in [0, 1] where higher is always better."""
    data = _numeric_metric_scores(scores)
    if not data:
        return None
    keys = [m for m in (metrics or []) if m in data] or list(data.keys())
    vals = []
    for key in keys:
        val = data[key]
        if key in _LOWER_IS_BETTER_METRICS:
            vals.append(1.0 - val)
        else:
            vals.append(val)
    if not vals:
        return None
    from statistics import mean as stat_mean
    return round(stat_mean(vals), 4)


def _choose_ab_winner(
    model_a: str,
    model_b: str,
    a_avg: Optional[float],
    b_avg: Optional[float],
) -> Dict[str, Any]:
    """Pick a winner only from real scores. Never default to model A."""
    if a_avg is None or b_avg is None:
        return {
            "winner": None,
            "decision": "insufficient_data",
            "error": (
                "Could not score both models on the selected question set. "
                "A/B tests compare model responses to the same questions; "
                "complete again after both arms have evaluation results."
            ),
        }
    if a_avg > b_avg:
        return {"winner": model_a, "decision": "model_a", "error": None}
    if b_avg > a_avg:
        return {"winner": model_b, "decision": "model_b", "error": None}
    return {"winner": "tie", "decision": "tie", "error": None}


def _choose_multi_winner(summary: Dict[str, Dict[str, Optional[float]]]) -> Dict[str, Any]:
    """N-way version of :func:`_choose_ab_winner` — ranks models by their
    `overall` rubric score. Never picks a winner without real scores."""
    scored = {
        model: s.get("overall")
        for model, s in (summary or {}).items()
        if isinstance((s or {}).get("overall"), (int, float))
    }
    if not scored:
        return {
            "winner": None,
            "decision": "insufficient_data",
            "ranking": [],
            "error": (
                "Could not score any model on the selected question set. "
                "A/B tests compare model responses to the same questions; "
                "complete again after the models have judged responses."
            ),
        }
    ranking = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)
    ranking_list = [{"model": m, "overall": v} for m, v in ranking]
    top_score = ranking[0][1]
    top_models = [m for m, v in ranking if v == top_score]
    if len(top_models) > 1:
        return {"winner": "tie", "decision": "tie", "ranking": ranking_list, "error": None}
    return {
        "winner": ranking[0][0],
        "decision": ranking[0][0],
        "ranking": ranking_list,
        "error": None,
    }


def _align_ab_rows(rows_by_model: Dict[str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Merge each model's per-question rows into one row per question,
    keyed by (question_number, question), preserving first-seen order."""
    order: List[tuple] = []
    seen = set()
    for rows in rows_by_model.values():
        for row in rows:
            key = (row.get("question_number"), row.get("question"))
            if key not in seen:
                seen.add(key)
                order.append(key)

    aligned = []
    for question_number, question in order:
        responses = {}
        for model_key, rows in rows_by_model.items():
            match = next(
                (r for r in rows
                 if r.get("question_number") == question_number and r.get("question") == question),
                None,
            )
            if match is not None:
                responses[model_key] = match.get("rag_response") or ""
        aligned.append({
            "question_number": question_number,
            "question": question,
            "responses": responses,
        })
    return aligned


def _score_ab_rows(
    aligned_rows: List[Dict[str, Any]],
    rubric_set: str,
    judge_fn,
    dim_keys: List[str],
    should_stop=None,
) -> tuple:
    """Judge every (question, response) pair on the rubric's dimensions and
    attach a per-model `overall` = mean of the scored dimensions.

    ``should_stop`` (optional, no-arg callable) is checked before each row —
    lets a long judge run be cooperatively cancelled between rows instead of
    only between whole-model live-invocation phases. Returns
    ``(rows_out, stopped: bool)``.
    """
    rows_out = []
    for row in aligned_rows:
        if should_stop and should_stop():
            return rows_out, True
        models_out: Dict[str, Any] = {}
        for model_key, response_text in row["responses"].items():
            if _is_placeholder_rag_response(response_text) or not response_text:
                continue
            verdict = judge_fn(row.get("question") or "", response_text, rubric_set) or {}
            scores = verdict.get("scores") or {}
            dim_vals = [scores[d] for d in dim_keys if isinstance(scores.get(d), (int, float))]
            entry = {d: scores.get(d) for d in dim_keys}
            entry["overall"] = round(sum(dim_vals) / len(dim_vals), 4) if dim_vals else None
            entry["response"] = response_text
            models_out[model_key] = entry
        rows_out.append({
            "question_number": row.get("question_number"),
            "question": row.get("question"),
            "models": models_out,
        })
    return rows_out, False


def _summarize_ab_rows(
    rows: List[Dict[str, Any]],
    model_names: List[str],
    dim_keys: List[str],
) -> Dict[str, Dict[str, Optional[float]]]:
    """Question-set-level means per model, across the row-level scores."""
    from statistics import mean as stat_mean

    summary: Dict[str, Dict[str, Optional[float]]] = {}
    for model_key in model_names:
        per_dim_vals: Dict[str, list] = {d: [] for d in dim_keys}
        overall_vals: list = []
        for row in rows:
            entry = (row.get("models") or {}).get(model_key)
            if not entry:
                continue
            for d in dim_keys:
                if isinstance(entry.get(d), (int, float)):
                    per_dim_vals[d].append(entry[d])
            if isinstance(entry.get("overall"), (int, float)):
                overall_vals.append(entry["overall"])
        model_summary = {
            d: (round(stat_mean(v), 4) if v else None) for d, v in per_dim_vals.items()
        }
        model_summary["overall"] = round(stat_mean(overall_vals), 4) if overall_vals else None
        summary[model_key] = model_summary
    return summary


class ModelVersion(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    model_name: str
    version: str
    endpoint: str
    provider: str = "databricks"  # databricks, openai, anthropic, etc.
    parameters: Dict[str, Any] = {}
    description: str = ""
    tags: List[str] = []
    status: str = "active"  # active, deprecated, testing


class ABTestConfig(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    test_name: str
    model_a: str = ""  # model_name:version — first entry of model_names when set
    model_b: str = ""  # second entry of model_names when set
    model_names: List[str] = []  # 2+ subjects for a multi-model A/B run
    traffic_split: float = 50  # percent of traffic to model A (UI uses 1–99)
    question_set_id: str = ""
    evaluation_name: str = ""
    metrics: List[str] = ["accuracy_correctness_deepeval", "answer_relevancy"]
    rubric_set: str = ""  # e.g. "ab_comparison_v1" — LLM-judge mode instead of DeepEval metrics
    status: str = "running"  # pending, running, completed, cancelled

    @model_validator(mode="after")
    def _normalize_ab_fields(self):
        if self.evaluation_name and not self.question_set_id:
            self.question_set_id = self.evaluation_name
        if self.traffic_split <= 1:
            self.traffic_split = round(self.traffic_split * 100, 2)
        if self.model_names:
            seen: List[str] = []
            for m in self.model_names:
                if m and m not in seen:
                    seen.append(m)
            self.model_names = seen
            if not self.model_a and len(self.model_names) > 0:
                self.model_a = self.model_names[0]
            if not self.model_b and len(self.model_names) > 1:
                self.model_b = self.model_names[1]
        elif self.model_a or self.model_b:
            self.model_names = [m for m in (self.model_a, self.model_b) if m]
        return self


class ModelManagementService:
    """Service for model versioning, A/B testing, and registry management."""

    def __init__(self, db, run_ab_arm=None, run_ab_arm_rows=None, judge_score_multi=None):
        """
        Args:
            db: MongoDB instance (has get_collection method)
            run_ab_arm: optional callable to evaluate one A/B arm
                ``(model_key, question_set_id, test_name) -> metric dict``.
                Tests inject this to avoid live model/metrics calls.
            run_ab_arm_rows: optional callable to evaluate one A/B arm and
                return its per-question rows (used by the multi-model
                rubric flow): ``(model_key, question_set_id, test_name) ->
                [{question_number, question, rag_response}, ...]``.
            judge_score_multi: optional callable
                ``(question, response, rubric_set) -> {"scores": {...}}``.
                Tests inject this to avoid live LLM-judge calls.
        """
        self.db = db
        self.registry = db.get_collection("model_registry")
        self.ab_tests = db.get_collection("ab_tests")
        self.eval_collection = db.get_collection("eval_collection")
        self.compare_jobs = db.get_collection("model_compare_jobs")
        self._run_ab_arm_override = run_ab_arm
        self._run_ab_arm_rows_override = run_ab_arm_rows
        self._judge_score_multi_override = judge_score_multi

    # ------------------------------------------------------------------
    # Model Registry
    # ------------------------------------------------------------------

    def register_model(self, model: ModelVersion, user_id: Optional[str] = None) -> Dict[str, Any]:
        """Register a new model version in the registry.

        ``user_id`` is recorded as ``registered_by`` (the owner) on first
        registration; re-registering an existing version keeps its owner.
        """
        doc = model.model_dump()
        doc["registered_at"] = utc_now()
        doc["updated_at"] = utc_now()

        existing = self.registry.find_one({
            "model_name": model.model_name,
            "version": model.version,
        })
        if existing:
            self.registry.update_one(
                {"_id": existing["_id"]},
                {"$set": {**doc, "updated_at": utc_now()}},
            )
            return {"status": "updated", "model": f"{model.model_name}:{model.version}"}

        if user_id:
            doc["registered_by"] = user_id
        result = self.registry.insert_one(doc)
        return {
            "status": "registered",
            "model": f"{model.model_name}:{model.version}",
            "id": str(result.inserted_id),
        }

    def list_models(self, status: str = None) -> List[Dict[str, Any]]:
        """List all registered models, optionally filtered by status."""
        query = {}
        if status:
            query["status"] = status
        models = list(self.registry.find(query, {"_id": 0}).sort("registered_at", -1))
        return models

    def get_model(self, model_name: str, version: str = None) -> Dict[str, Any]:
        """Get a specific model by name and optionally version.

        If version is None, returns the latest active version.
        """
        if version:
            doc = self.registry.find_one(
                {"model_name": model_name, "version": version}, {"_id": 0}
            )
        else:
            doc = self.registry.find_one(
                {"model_name": model_name, "status": "active"},
                {"_id": 0},
                sort=[("registered_at", -1)],
            )
        return doc or {"error": f"Model {model_name} not found"}

    def deprecate_model(self, model_name: str, version: str) -> Dict[str, Any]:
        """Mark a model version as deprecated."""
        result = self.registry.update_one(
            {"model_name": model_name, "version": version},
            {"$set": {"status": "deprecated", "updated_at": utc_now()}},
        )
        if result.modified_count == 0:
            return {"status": "not_found"}
        return {"status": "deprecated", "model": f"{model_name}:{version}"}

    @staticmethod
    def can_delete(doc: Dict[str, Any], user_id: Optional[str], is_admin: bool = False) -> bool:
        """Only the user who registered the model, or an admin, may delete it.

        Models registered before owners were recorded (no ``registered_by``)
        can be deleted by anyone, so unwanted legacy entries can be cleaned up.
        """
        if is_admin:
            return True
        owner = str(doc.get("registered_by") or "").strip().lower()
        if not owner:
            return True
        caller = str(user_id or "").strip().lower()
        return owner == caller

    def delete_model(
        self, model_name: str, version: str, user_id: Optional[str], is_admin: bool = False,
    ) -> Dict[str, Any]:
        """Remove one registry row (owner or admin only).

        Deprecate only hides a model from active use; this deletes the entry.
        Past evaluation runs are not touched. Raises LookupError if the entry
        does not exist and PermissionError if the caller may not delete it.
        """
        name = (model_name or "").strip()
        ver = (version or "").strip()
        doc = self.registry.find_one({"model_name": name, "version": ver})
        if not doc:
            raise LookupError(f"Model {name}:{ver} not found")
        if not self.can_delete(doc, user_id, is_admin):
            raise PermissionError("Only the owner or an admin can delete this model")
        self.registry.delete_one({"_id": doc["_id"]})
        return {"status": "deleted", "model": f"{name}:{ver}"}

    def get_model_versions(self, model_name: str) -> List[Dict[str, Any]]:
        """Get all versions of a specific model."""
        versions = list(
            self.registry.find(
                {"model_name": model_name}, {"_id": 0}
            ).sort("registered_at", -1)
        )
        return versions

    # ------------------------------------------------------------------
    # A/B Testing
    # ------------------------------------------------------------------

    def create_ab_test(self, config: ABTestConfig) -> Dict[str, Any]:
        """Create a new A/B test configuration."""
        doc = config.model_dump()
        doc["created_at"] = utc_now()
        doc["results"] = {}
        result = self.ab_tests.insert_one(doc)
        return {
            "status": "created",
            "test_id": str(result.inserted_id),
            "test_name": config.test_name,
        }

    def get_ab_test(self, test_name: str) -> Dict[str, Any]:
        """Get A/B test configuration and results."""
        doc = self.ab_tests.find_one({"test_name": test_name})
        if not doc:
            return {"error": f"A/B test '{test_name}' not found"}
        doc["_id"] = str(doc["_id"])
        return doc

    def list_ab_tests(self, status: str = None) -> List[Dict[str, Any]]:
        """List all A/B tests."""
        query = {}
        if status:
            query["status"] = status
        tests = list(self.ab_tests.find(query).sort("created_at", -1))
        for t in tests:
            if "_id" in t:
                t["_id"] = str(t["_id"])
        return tests

    def update_ab_test_results(
        self, test_name: str, model_key: str, results: Dict[str, float]
    ) -> Dict[str, Any]:
        """Update results for one side of an A/B test."""
        self.ab_tests.update_one(
            {"test_name": test_name},
            {
                "$set": {
                    f"results.{model_key}": results,
                    "updated_at": utc_now(),
                }
            },
        )
        return {"status": "updated", "test_name": test_name, "model_key": model_key}

    def request_cancel(self, test_name: str) -> Dict[str, Any]:
        """Cooperatively cancel a running A/B completion job.

        The job checks `cancel_requested` between models/rows and stops at
        the next checkpoint — there's no way to hard-kill a background
        thread mid-HTTP-call safely, so this is a "stop as soon as
        possible" signal rather than an instant abort. Already-computed
        partial results (rows/summary for models that finished before the
        stop) are kept, not discarded.
        """
        test = self.get_ab_test(test_name)
        if "error" in test:
            return test
        if test.get("status") != "scoring":
            return {
                "status": test.get("status"),
                "message": "No active run to cancel for this test.",
            }
        self.ab_tests.update_one(
            {"test_name": test_name},
            {"$set": {"cancel_requested": True, "updated_at": utc_now()}},
        )
        job_id = test.get("active_job_id")
        if job_id:
            self.compare_jobs.update_one(
                {"job_id": job_id}, {"$set": {"cancel_requested": True}},
            )
        return {"status": "cancelling", "test_name": test_name}

    def _cancel_requested(self, test_name: str) -> bool:
        doc = self.ab_tests.find_one(
            {"test_name": test_name}, {"cancel_requested": 1},
        ) or {}
        return bool(doc.get("cancel_requested"))

    def complete_ab_test(self, test_name: str) -> Dict[str, Any]:
        """Score all models on the question set and record the winner."""
        test = self.get_ab_test(test_name)
        if "error" in test:
            return test

        if test.get("rubric_set"):
            return self.complete_multi_model_ab_test(test_name)

        model_a_key = test["model_a"]
        model_b_key = test["model_b"]
        metrics = test.get("metrics") or []
        results = self._resolve_ab_results(test)

        if self._cancel_requested(test_name):
            self.ab_tests.update_one(
                {"test_name": test_name},
                {"$set": {
                    "status": "cancelled", "decision": "cancelled", "winner": None,
                    "results": results, "cancel_requested": False,
                    "updated_at": utc_now(),
                }},
            )
            return {"status": "cancelled", "winner": None, "decision": "cancelled"}

        a_avg = _arm_performance(results.get(model_a_key), metrics)
        b_avg = _arm_performance(results.get(model_b_key), metrics)
        decision = _choose_ab_winner(model_a_key, model_b_key, a_avg, b_avg)

        patch = {
            "results": results,
            "model_a_avg": a_avg,
            "model_b_avg": b_avg,
            "winner": decision["winner"],
            "decision": decision["decision"],
            "updated_at": utc_now(),
        }
        if decision["decision"] == "insufficient_data":
            patch["status"] = "running"
            self.ab_tests.update_one({"test_name": test_name}, {"$set": patch})
            return {
                "status": "running",
                "winner": None,
                "decision": "insufficient_data",
                "model_a_avg": a_avg,
                "model_b_avg": b_avg,
                "error": decision["error"],
            }

        patch["status"] = "completed"
        patch["completed_at"] = utc_now()
        self.ab_tests.update_one({"test_name": test_name}, {"$set": patch})
        return {
            "status": "completed",
            "winner": decision["winner"],
            "decision": decision["decision"],
            "model_a_avg": a_avg,
            "model_b_avg": b_avg,
        }

    def _default_judge_score_multi(self, question: str, response: str, rubric_set: str) -> Dict[str, Any]:
        try:
            from services.llm_judge_service import LLMJudgeService
        except Exception as exc:
            logger.warning("LLM judge unavailable: %s", exc)
            return {"scores": {}, "error": str(exc)}
        return LLMJudgeService(db=self.db).score_multi(question, response, rubric_set_name=rubric_set)

    def complete_multi_model_ab_test(self, test_name: str) -> Dict[str, Any]:
        """Live-invoke every model in `model_names` on the question set, judge
        each response on the rubric's dimensions (DEPTH/ACCURACY/CONTEXT
        RELEVANCE/CLARITY by default), and record row-level + question-set-
        level comparisons plus a final winner."""
        test = self.get_ab_test(test_name)
        if "error" in test:
            return test

        model_names = test.get("model_names") or [
            m for m in (test.get("model_a"), test.get("model_b")) if m
        ]
        rubric_set = test.get("rubric_set") or "ab_comparison_v1"
        label = (test.get("question_set_id") or test.get("evaluation_name") or "").strip()

        rows_by_model: Dict[str, List[Dict[str, Any]]] = {}
        stopped = False
        for model_key in model_names:
            if self._cancel_requested(test_name):
                stopped = True
                break
            rows_by_model[model_key] = self._run_ab_arm_rows(
                model_key=model_key, question_set_id=label, test_name=test_name,
            )

        aligned = _align_ab_rows(rows_by_model)
        judge_fn = self._judge_score_multi_override or self._default_judge_score_multi
        if stopped:
            rows: List[Dict[str, Any]] = []
        else:
            rows, stopped = _score_ab_rows(
                aligned, rubric_set, judge_fn, _AB_RUBRIC_DIMENSIONS,
                should_stop=lambda: self._cancel_requested(test_name),
            )
        summary = _summarize_ab_rows(rows, model_names, _AB_RUBRIC_DIMENSIONS)

        if stopped:
            patch = {
                "model_names": model_names,
                "rubric_set": rubric_set,
                "rows": rows,
                "summary": summary,
                "ranking": [],
                "winner": None,
                "decision": "cancelled",
                "status": "cancelled",
                "cancel_requested": False,
                "updated_at": utc_now(),
            }
            self.ab_tests.update_one({"test_name": test_name}, {"$set": patch})
            return {
                "status": "cancelled",
                "winner": None,
                "decision": "cancelled",
                "summary": summary,
                "ranking": [],
            }

        decision = _choose_multi_winner(summary)

        patch = {
            "model_names": model_names,
            "rubric_set": rubric_set,
            "rows": rows,
            "summary": summary,
            "ranking": decision["ranking"],
            "winner": decision["winner"],
            "decision": decision["decision"],
            "cancel_requested": False,
            "updated_at": utc_now(),
        }
        if decision["decision"] == "insufficient_data":
            patch["status"] = "running"
            self.ab_tests.update_one({"test_name": test_name}, {"$set": patch})
            return {
                "status": "running",
                "winner": None,
                "decision": "insufficient_data",
                "summary": summary,
                "ranking": decision["ranking"],
                "error": decision["error"],
            }

        patch["status"] = "completed"
        patch["completed_at"] = utc_now()
        self.ab_tests.update_one({"test_name": test_name}, {"$set": patch})
        return {
            "status": "completed",
            "winner": decision["winner"],
            "decision": decision["decision"],
            "summary": summary,
            "ranking": decision["ranking"],
        }

    def _resolve_ab_results(self, test: Dict[str, Any]) -> Dict[str, Any]:
        """Return per-model metric dicts from stored, existing, or freshly run evals."""
        model_a = test["model_a"]
        model_b = test["model_b"]
        results = dict(test.get("results") or {})
        if _arm_performance(results.get(model_a)) is not None and _arm_performance(
            results.get(model_b)
        ) is not None:
            return results

        label = (test.get("question_set_id") or test.get("evaluation_name") or "").strip()
        if not label:
            return results

        test_name = test.get("test_name") or ""
        if test_name and self._cancel_requested(test_name):
            return results

        comparison = self.compare_models(label, model_a, model_b)
        from_evals = self._scores_from_comparison(comparison, model_a, model_b)
        merged = {**results, **{k: v for k, v in from_evals.items() if v}}

        for model_key in (model_a, model_b):
            if test_name and self._cancel_requested(test_name):
                break
            if _arm_performance(merged.get(model_key)) is not None:
                continue
            arm_scores = self._run_ab_arm(
                model_key=model_key,
                question_set_id=label,
                test_name=test_name,
            )
            if arm_scores:
                merged[model_key] = arm_scores
        return merged

    def _scores_from_comparison(
        self,
        comparison: Dict[str, Any],
        model_a: str,
        model_b: str,
    ) -> Dict[str, Dict[str, float]]:
        a_scores, b_scores = {}, {}
        for metric, vals in (comparison.get("comparison") or {}).items():
            if not isinstance(vals, dict):
                continue
            if vals.get("model_a") is not None:
                a_scores[metric] = vals["model_a"]
            if vals.get("model_b") is not None:
                b_scores[metric] = vals["model_b"]
        return {model_a: a_scores, model_b: b_scores}

    def _run_live_arm_eval(
        self,
        *,
        model_key: str,
        question_set_id: str,
        test_name: str,
        score_metrics: bool = True,
        should_stop=None,
    ) -> List[Dict[str, Any]]:
        """Live-invoke one model on the question set; return the resulting
        eval doc(s) (usually a single doc), or [] on failure.

        ``score_metrics=True`` (used by `_run_ab_arm`, the "DeepEval metrics"
        A/B mode) runs the full DeepEval scoring pipeline and the doc's
        `result` field carries scored rows. ``score_metrics=False`` (used by
        `_run_ab_arm_rows`, the "LLM judge" rubric mode) only collects raw
        responses — no DeepEval metrics are computed at all, since that
        mode judges responses on its own rubric and never reads DeepEval
        scores; the doc's `response` field carries the raw rows instead.
        """
        try:
            from services.evaluation_service import EvaluationService
        except Exception as exc:
            logger.warning("A/B arm runner unavailable: %s", exc)
            return []

        eval_doc = {
            "connection": model_key,
            "evaluation_name": f"ab:{test_name}:{model_key}",
            "question_set_id": question_set_id,
            "creation_date": utc_now(),
            "source": "ab_test",
            "ab_test_name": test_name,
        }
        inserted = self.eval_collection.insert_one(eval_doc)
        eval_id = str(inserted.inserted_id)
        eval_params = {
            "_id": eval_id,
            "connection": model_key,
            "question_set_id": question_set_id,
            "user_name": "ab_test",
            "should_stop": should_stop,
        }
        try:
            svc = EvaluationService(db=self.db)
            outcome = (
                svc.run_evaluation(eval_params) if score_metrics
                else svc.collect_responses_only(eval_params)
            )
        except Exception as exc:
            logger.warning("A/B evaluation failed for %s: %s", model_key, exc)
            return []
        if outcome.get("status") == "error" or outcome.get("result_state") == "FAILED":
            logger.warning(
                "A/B evaluation did not succeed for %s: %s",
                model_key,
                outcome.get("error") or outcome.get("result_state"),
            )
            return []
        eval_doc = self.eval_collection.find_one({"_id": inserted.inserted_id})
        return [eval_doc] if eval_doc else self._eval_docs_for_subject(
            question_set_id, model_key
        )

    def _run_ab_arm(
        self,
        *,
        model_key: str,
        question_set_id: str,
        test_name: str,
    ) -> Dict[str, float]:
        """Evaluate one model on the question set and return mean metric scores."""
        if self._run_ab_arm_override:
            return self._run_ab_arm_override(
                model_key=model_key,
                question_set_id=question_set_id,
                test_name=test_name,
            ) or {}
        docs = self._run_live_arm_eval(
            model_key=model_key, question_set_id=question_set_id, test_name=test_name,
            score_metrics=True,
            should_stop=(lambda: self._cancel_requested(test_name)) if test_name else None,
        )
        means = _means_from_scores(
            _collect_metric_scores(docs, _EVAL_METRIC_KEYS)
        )
        return {k: v for k, v in means.items() if v is not None}

    def _run_ab_arm_rows(
        self,
        *,
        model_key: str,
        question_set_id: str,
        test_name: str,
    ) -> List[Dict[str, Any]]:
        """Evaluate one model on the question set and return its per-question
        rows (`question_number`, `question`, `rag_response`) — used by the
        multi-model LLM-judge rubric comparison, which needs the actual
        response text rather than pre-aggregated metric means. Does not run
        DeepEval metric scoring (see `_run_live_arm_eval`)."""
        if self._run_ab_arm_rows_override:
            return self._run_ab_arm_rows_override(
                model_key=model_key,
                question_set_id=question_set_id,
                test_name=test_name,
            ) or []
        docs = self._run_live_arm_eval(
            model_key=model_key, question_set_id=question_set_id, test_name=test_name,
            score_metrics=False,
            should_stop=(lambda: self._cancel_requested(test_name)) if test_name else None,
        )
        rows: List[Dict[str, Any]] = []
        seen = set()
        for doc in docs:
            for item in doc.get("response", []):
                if not isinstance(item, dict):
                    continue
                if _is_placeholder_rag_response(item.get("rag_response")):
                    continue
                key = (item.get("question_number"), item.get("question"))
                if key in seen:
                    continue
                seen.add(key)
                rows.append({
                    "question_number": item.get("question_number"),
                    "question": item.get("question"),
                    "rag_response": item.get("rag_response"),
                })
        return rows

    def _eval_docs_for_subject(self, label: str, subject: str) -> List[Dict[str, Any]]:
        if not label or not subject:
            return []
        seen = []
        seen_ids = set()
        queries = (
            {"evaluation_name": label, "connection": subject},
            {"question_set_id": label, "connection": subject},
            {"evaluation_name": label, "target_system": subject},
            {"question_set_id": label, "target_system": subject},
        )
        for query in queries:
            for doc in self.eval_collection.find(query):
                key = str(doc.get("_id") or id(doc))
                if key in seen_ids:
                    continue
                seen_ids.add(key)
                seen.append(doc)
        return seen

    # ------------------------------------------------------------------
    # Model Comparison
    # ------------------------------------------------------------------

    def _eval_docs_for_compare(self, label: str, subject: str) -> List[Dict[str, Any]]:
        docs = self._eval_docs_for_subject(label, subject)
        if docs:
            return docs
        qs = self._question_set_for_compare_label(label)
        if qs and qs != label:
            return self._eval_docs_for_subject(qs, subject)
        return []

    def _question_set_for_compare_label(self, label: str) -> str:
        """Resolve a UI label to the question_set_id used to run/score models."""
        if not label:
            return ""
        if self.eval_collection.find_one({"question_set_id": label}):
            return label
        doc = self.eval_collection.find_one({"evaluation_name": label})
        qs = ((doc or {}).get("question_set_id") or "").strip()
        return qs or label

    def _means_for_compare_arm(self, label: str, model_key: str) -> Dict[str, Optional[float]]:
        docs = self._eval_docs_for_compare(label, model_key)
        return _means_from_scores(_collect_metric_scores(docs, _EVAL_METRIC_KEYS))

    def _format_comparison(
        self,
        evaluation_name: str,
        model_a: str,
        model_b: str,
        means_a: Dict[str, Optional[float]],
        means_b: Dict[str, Optional[float]],
    ) -> Dict[str, Any]:
        comparison = {}
        for k in _EVAL_METRIC_KEYS:
            va = means_a.get(k)
            vb = means_b.get(k)
            diff = round(vb - va, 4) if va is not None and vb is not None else None
            comparison[k] = {"model_a": va, "model_b": vb, "difference": diff}
        return {
            "status": "completed",
            "model_a": model_a,
            "model_b": model_b,
            "evaluation_name": evaluation_name,
            "comparison": comparison,
            "timestamp": utc_now().isoformat(),
        }

    def compare_from_existing(
        self, evaluation_name: str, model_a: str, model_b: str
    ) -> Optional[Dict[str, Any]]:
        """Return a comparison only when both models already have scores."""
        label = (evaluation_name or "").strip()
        means_a = self._means_for_compare_arm(label, model_a)
        means_b = self._means_for_compare_arm(label, model_b)
        if not _has_numeric_means(means_a) or not _has_numeric_means(means_b):
            return None
        return self._format_comparison(evaluation_name, model_a, model_b, means_a, means_b)

    def start_compare_job(
        self, evaluation_name: str, model_a: str, model_b: str
    ) -> str:
        job_id = str(uuid.uuid4())
        self.compare_jobs.insert_one({
            "job_id": job_id,
            "status": "running",
            "evaluation_name": evaluation_name,
            "model_a": model_a,
            "model_b": model_b,
            "created_at": utc_now().isoformat(),
            "result": None,
            "error": None,
        })
        return job_id

    def run_compare_job(self, job_id: str) -> None:
        job = self.compare_jobs.find_one({"job_id": job_id})
        if not job:
            return
        try:
            result = self.compare_models(
                job["evaluation_name"], job["model_a"], job["model_b"]
            )
            self.compare_jobs.update_one(
                {"job_id": job_id},
                {"$set": {
                    "status": "completed",
                    "result": result,
                    "error": None,
                    "completed_at": utc_now().isoformat(),
                }},
            )
        except Exception as exc:
            logger.exception("Model compare job %s failed", job_id)
            self.compare_jobs.update_one(
                {"job_id": job_id},
                {"$set": {
                    "status": "failed",
                    "error": str(exc),
                    "completed_at": utc_now().isoformat(),
                }},
            )

    def get_compare_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        doc = self.compare_jobs.find_one({"job_id": job_id}, {"_id": 0})
        return doc

    def ab_complete_is_quick(self, test: Dict[str, Any]) -> bool:
        """True when complete_ab_test will not run live model evals."""
        if test.get("rubric_set"):
            # Rubric-based comparisons always live-invoke every model and
            # run an LLM judge per question — never "quick".
            return False
        results = test.get("results") or {}
        model_a = test.get("model_a")
        model_b = test.get("model_b")
        if (
            _arm_performance(results.get(model_a)) is not None
            and _arm_performance(results.get(model_b)) is not None
        ):
            return True
        label = (test.get("question_set_id") or test.get("evaluation_name") or "").strip()
        return self.compare_from_existing(label, model_a, model_b) is not None

    def start_complete_job(self, test_name: str) -> str:
        job_id = str(uuid.uuid4())
        self.compare_jobs.insert_one({
            "job_id": job_id,
            "kind": "ab_complete",
            "status": "running",
            "test_name": test_name,
            "created_at": utc_now().isoformat(),
            "result": None,
            "error": None,
        })
        # "scoring" (distinct from the initial "running" — created-but-not-run
        # — state) plus the job id let a page refresh show/resume the live
        # job instead of a static status that looks identical either way.
        self.ab_tests.update_one(
            {"test_name": test_name},
            {"$set": {
                "status": "scoring",
                "active_job_id": job_id,
                "cancel_requested": False,
                "updated_at": utc_now(),
            }},
        )
        return job_id

    def run_complete_job(self, job_id: str) -> None:
        job = self.compare_jobs.find_one({"job_id": job_id})
        if not job:
            return
        test_name = job["test_name"]
        try:
            result = self.complete_ab_test(test_name)
            job_status = "cancelled" if result.get("status") == "cancelled" else "completed"
            self.compare_jobs.update_one(
                {"job_id": job_id},
                {"$set": {
                    "status": job_status,
                    "result": result,
                    "error": result.get("error"),
                    "completed_at": utc_now().isoformat(),
                }},
            )
            # complete_ab_test already wrote the test's own status
            # ("completed", "cancelled", or, when insufficient_data, back to
            # "running"); only the in-flight job marker needs clearing here.
            self.ab_tests.update_one(
                {"test_name": test_name}, {"$set": {"active_job_id": None}},
            )
        except Exception as exc:
            logger.exception("A/B complete job %s failed", job_id)
            self.compare_jobs.update_one(
                {"job_id": job_id},
                {"$set": {
                    "status": "failed",
                    "error": str(exc),
                    "completed_at": utc_now().isoformat(),
                }},
            )
            self.ab_tests.update_one(
                {"test_name": test_name},
                {"$set": {"status": "running", "active_job_id": None}},
            )

    def compare_models(
        self, evaluation_name: str, model_a: str, model_b: str
    ) -> Dict[str, Any]:
        """Compare two models using evaluation results.

        Looks up evaluation runs that used each model and computes
        side-by-side metric comparisons. When either arm has no usable
        scores, evaluates that model on the question set (same as A/B).
        """
        label = (evaluation_name or "").strip()
        qs = self._question_set_for_compare_label(label)
        means_a = self._means_for_compare_arm(label, model_a)
        means_b = self._means_for_compare_arm(label, model_b)

        run_label = qs or label
        if run_label and not _has_numeric_means(means_a):
            for key, val in self._run_ab_arm(
                model_key=model_a, question_set_id=qs or label, test_name=f"compare:{label}"
            ).items():
                means_a[key] = val
        if run_label and not _has_numeric_means(means_b):
            for key, val in self._run_ab_arm(
                model_key=model_b, question_set_id=qs or label, test_name=f"compare:{label}"
            ).items():
                means_b[key] = val

        return self._format_comparison(
            evaluation_name, model_a, model_b, means_a, means_b
        )

    # ------------------------------------------------------------------
    # Model Health Monitoring
    # ------------------------------------------------------------------

    def _health_lookup_keys(self, model_name: str) -> List[str]:
        """Connection keys evals may have used for this registry model.

        Registry rows are clicked by ``model_name``, but evaluation runs
        often store ``connection`` as ``name:version`` (same as A/B arms).
        """
        keys: List[str] = []
        name = (model_name or "").strip()
        if not name:
            return keys
        keys.append(name)
        if ":" not in name:
            for version_doc in self.get_model_versions(name):
                version = str((version_doc or {}).get("version") or "").strip()
                if version:
                    keys.append(f"{name}:{version}")
        seen = []
        for key in keys:
            if key not in seen:
                seen.append(key)
        return seen

    def get_model_health(self, model_name: str) -> Dict[str, Any]:
        """Get health status for a model based on recent evaluation results."""
        lookup_keys = self._health_lookup_keys(model_name)
        recent_evals = []
        if lookup_keys:
            recent_evals = list(
                self.eval_collection.find(
                    {
                        "$or": [
                            {"connection": {"$in": lookup_keys}},
                            {"target_system": {"$in": lookup_keys}},
                        ]
                    }
                ).sort("creation_date", -1).limit(10)
            )

        checked_at = utc_now().isoformat()
        if not recent_evals:
            empty = {}
            return {
                "model_name": model_name,
                "status": "no_data",
                "health_status": "no_data",
                "overall_score": None,
                "metric_scores": empty,
                "metrics": empty,
                "message": "No evaluation runs found for this model",
                "recent_eval_count": 0,
                "checked_at": checked_at,
            }

        all_scores = _collect_metric_scores(recent_evals, _HEALTH_METRIC_KEYS)
        avg_scores = _means_from_scores(all_scores)

        from statistics import mean as stat_mean
        active_scores = [v for v in avg_scores.values() if v is not None]
        if not active_scores:
            empty = {}
            return {
                "model_name": model_name,
                "status": "no_data",
                "health_status": "no_data",
                "overall_score": None,
                "metric_scores": empty,
                "metrics": empty,
                "message": "No scored evaluation metrics found for this model",
                "recent_eval_count": len(recent_evals),
                "checked_at": checked_at,
            }

        overall = round(stat_mean(active_scores), 4)
        health_status = _health_status_from_score(overall)

        return {
            "model_name": model_name,
            "status": health_status,
            "health_status": health_status,
            "overall_score": overall,
            "metric_scores": avg_scores,
            "metrics": avg_scores,
            "recent_eval_count": len(recent_evals),
            "checked_at": checked_at,
        }
