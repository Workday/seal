"""Canonical eval-results convergence index (R2 / lifecycle break #1,#2,#5).

The platform has N scoring engines each writing its own collection shape:
  - DeepEval        → eval_collection      (result[] of metric dicts)
  - LLM-as-judge    → llm_judge_results    (results[] + dim_means)
  - agent tool-use  → agent_eval_results
  - red-team        → redteam_scans        (findings[] + summary)

Reports and Observability could only read *some* of these, so a score
computed by one engine was invisible on the screen a user expected.
`eval_results` is a single normalized envelope every engine ALSO writes
(native collections stay for detail drill-down). One collection, every
score visible everywhere.

Envelope:
  {
    result_id, run_id, subject_id, subject_kind, engine, eval_target,
    metrics: { <name>: {score, reason?} },   # DeepEval dims AND rubric dims
    mean, count, model, source_tag, created_at
  }

This service provides:
  - record(...)      — write one normalized envelope (called by engines)
  - backfill(db)     — project ALL existing runs into eval_results so the
                       index is populated without re-running any eval
  - query(...)       — read for Reports/Observability convergence surfaces
"""
from __future__ import annotations

from datetime import datetime
from core.time_utils import utc_now
from typing import Any, Dict, Iterable, List, Optional

EVAL_RESULTS_COLLECTION = "eval_results"

# Known DeepEval / eval_collection metric fields (everything else in a
# metrics{} map is treated as a rubric/custom dimension).
_DEEPEVAL_METRICS = (
    "accuracy_correctness_deepeval", "accuracy_correctness",
    "answer_correctness", "answer_relevancy", "answer_semantic_similarity",
    "bias", "toxicity",
    "faithfulness", "hallucination", "context_precision",
)
_DEEPEVAL_ROW_SKIP_KEYS = {
    "question", "groundtruth", "rag_response", "response", "_row_id",
    "connection", "evaluation_name", "user_name", "trace_id", "import_id",
    "question_number", "topic_name", "chunk", "source",
}


def _unit_interval_score(raw: Any) -> Optional[float]:
    """DeepEval / judge scores are 0–1. Drop metadata that looks numeric (e.g. question_number)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    score = float(raw)
    if 0.0 <= score <= 1.0:
        return score
    return None


def _normalize_metric_entry(v: Any) -> tuple[dict, Optional[float]]:
    """Normalize one metric value to {score, reason?} and return its float score."""
    if isinstance(v, dict):
        s = v.get("score")
        entry = {"score": s}
        if v.get("reason"):
            entry["reason"] = v["reason"]
    else:
        s = v
        entry = {"score": s}
    score = float(s) if isinstance(s, (int, float)) else None
    return entry, score


def _resolved_doc_mean(mean: Optional[float], vals: List[float]) -> Optional[float]:
    if mean is not None:
        return mean
    if vals:
        return sum(vals) / len(vals)
    return None


def _axis_metrics_from_dims(dims: dict) -> Dict[str, Any]:
    return {
        d: (v.get("mean") if isinstance(v, dict) else v)
        for d, v in dims.items()
        if isinstance((v.get("mean") if isinstance(v, dict) else v), (int, float))
    }


class EvalResultsService:
    def __init__(self, db: Any):
        self.db = db
        self.col = db.get_collection(EVAL_RESULTS_COLLECTION)

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------
    def record(
        self,
        *,
        run_id: str,
        engine: str,
        metrics: Dict[str, Any],
        subject_id: Optional[str] = None,
        subject_kind: str = "trace",
        eval_target: str = "agent",
        mean: Optional[float] = None,
        count: Optional[int] = None,
        model: Optional[str] = None,
        source_tag: Optional[str] = None,
        run_name: Optional[str] = None,
        created_at: Optional[datetime] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Upsert one normalized envelope keyed by (run_id, engine).

        `metrics` is {name: score|{score,reason}} — normalized to
        {name: {score: float, reason?: str}}.
        """
        norm_metrics: Dict[str, Any] = {}
        vals: List[float] = []
        for name, v in (metrics or {}).items():
            key = str(name) if name is not None else ""
            if not key or key.startswith("_") or key in _DEEPEVAL_ROW_SKIP_KEYS:
                continue
            entry, score = _normalize_metric_entry(v)
            if score is not None:
                unit = _unit_interval_score(score)
                if unit is None:
                    continue
                entry["score"] = unit
                vals.append(unit)
            norm_metrics[name] = entry

        doc_mean = _resolved_doc_mean(_unit_interval_score(mean), vals)

        doc = {
            "result_id": f"{run_id}:{engine}",
            "run_id": run_id,
            "run_name": run_name or run_id,
            "engine": engine,
            "subject_id": subject_id,
            "subject_kind": subject_kind,
            "eval_target": eval_target,
            "metrics": norm_metrics,
            "mean": doc_mean,
            "count": count,
            "model": model,
            "source_tag": source_tag,
            "created_at": created_at or utc_now(),
        }
        if extra:
            doc.update(extra)
        self.col.replace_one({"result_id": doc["result_id"]}, doc, upsert=True)
        return doc["result_id"]

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    def query(
        self,
        *,
        engine: Optional[str] = None,
        eval_target: Optional[str] = None,
        source_tag: Optional[str] = None,
        subject_kind: Optional[str] = None,
        limit: int = 200,
    ) -> List[dict]:
        q: Dict[str, Any] = {}
        for k, v in (("engine", engine), ("eval_target", eval_target),
                     ("source_tag", source_tag), ("subject_kind", subject_kind)):
            if v:
                q[k] = v
        out = []
        for d in self.col.find(q).sort("created_at", -1).limit(limit):
            d["_id"] = str(d.get("_id"))
            out.append(d)
        return out

    def summary(self, eval_target: Optional[str] = None) -> dict:
        """Cross-engine roll-up for the Observability convergence card:
        per-engine run count + mean, and the overall metric means across
        every engine. This is the single number a user gets when they ask
        'how is the system scoring' regardless of which engine ran.

        R4: `eval_target` ("rag"|"agent") filters the roll-up to one
        evaluation branch so RAG-eval and agent-eval scores are separable.

        If `eval_results` is empty (e.g. first load after deploy, or legacy
        scores only in engine collections), run a one-time idempotent
        backfill so the Overview card populates without a manual curl.

        Also backfill engines that are still missing after a partial
        index (common: llm_judge dual-wrote first, so DeepEval never
        got projected from eval_collection).
        """
        self._ensure_index()
        return self._summary_from_rows(eval_target)

    def _ensure_index(self) -> None:
        if self.col.count_documents({}) == 0:
            self.backfill()
            return
        present = {d.get("engine") for d in self.col.find({}, {"engine": 1})}
        counts = {"llm_judge": 0, "deepeval": 0, "agent_eval": 0, "redteam": 0}
        if "deepeval" not in present or self._deepeval_index_needs_refresh():
            self._backfill_deepeval(counts)
        if "agent_eval" not in present:
            self._backfill_agent_eval(counts)
        if "redteam" not in present:
            self._backfill_redteam(counts)

    def _deepeval_index_needs_refresh(self) -> bool:
        for d in self.col.find({"engine": "deepeval"}, {"mean": 1, "metrics": 1}):
            if _unit_interval_score(d.get("mean")) is None and d.get("mean") is not None:
                return True
            for name, cell in (d.get("metrics") or {}).items():
                if str(name) in _DEEPEVAL_ROW_SKIP_KEYS:
                    return True
                s = cell.get("score") if isinstance(cell, dict) else cell
                if s is not None and _unit_interval_score(s) is None:
                    return True
        return False

    def _summary_from_rows(self, eval_target: Optional[str] = None) -> dict:
        q = {"eval_target": eval_target} if eval_target else {}
        rows = list(self.col.find(q))
        by_engine: Dict[str, Dict[str, Any]] = {}
        overall_metrics: Dict[str, List[float]] = {}
        for r in rows:
            eng = r.get("engine", "unknown")
            e = by_engine.setdefault(eng, {"count": 0, "means": []})
            e["count"] += 1
            metric_vals: List[float] = []
            for name, cell in (r.get("metrics") or {}).items():
                key = str(name) if name is not None else ""
                if not key or key.startswith("_") or key in _DEEPEVAL_ROW_SKIP_KEYS:
                    continue
                s = cell.get("score") if isinstance(cell, dict) else cell
                unit = _unit_interval_score(s)
                if unit is None:
                    continue
                overall_metrics.setdefault(name, []).append(unit)
                metric_vals.append(unit)
            if metric_vals:
                e["means"].append(sum(metric_vals) / len(metric_vals))
            else:
                stored = _unit_interval_score(r.get("mean"))
                if stored is not None:
                    e["means"].append(stored)
        engines = {
            eng: {
                "count": v["count"],
                "mean": round(sum(v["means"]) / len(v["means"]), 4) if v["means"] else None,
            }
            for eng, v in by_engine.items()
        }
        metric_means = {
            name: round(sum(vals) / len(vals), 4)
            for name, vals in overall_metrics.items() if vals
        }
        return {
            "total_rows": len(rows),
            "engines": engines,
            "metric_means": metric_means,
        }

    # ------------------------------------------------------------------
    # Backfill — project existing engine runs into the index
    # ------------------------------------------------------------------
    @staticmethod
    def _llm_judge_backfill_metrics(run_doc: dict) -> Dict[str, Any]:
        if run_doc.get("dim_means"):
            return dict(run_doc["dim_means"])
        if run_doc.get("mean") is not None:
            crit = run_doc.get("criterion") or "score"
            label = (
                crit
                if (isinstance(crit, str) and len(crit) <= 40 and "?" not in crit)
                else "score"
            )
            return {label: run_doc.get("mean")}
        return {}

    @staticmethod
    def _agent_eval_backfill_metrics(doc: dict) -> Dict[str, Any]:
        metrics = {
            k: v for k, v in doc.items()
            if k in ("task_completion", "tool_correctness", "reasoning_quality")
            and isinstance(v, (int, float))
        }
        if metrics:
            return metrics
        score = doc.get("score")
        if isinstance(score, (int, float)):
            return {doc.get("metric") or "agent_score": score}
        return {}

    def _backfill_llm_judge(self, counts: dict) -> None:
        for r in self.db.get_collection("llm_judge_results").find({}):
            metrics = self._llm_judge_backfill_metrics(r)
            if not metrics:
                continue
            self.record(
                run_id=r.get("run_id") or str(r.get("_id")),
                run_name=r.get("run_name"),
                engine="llm_judge",
                metrics=metrics,
                subject_id=r.get("import_id") or r.get("source_tag"),
                subject_kind="trace",
                eval_target="agent",
                mean=r.get("mean"),
                count=r.get("scored") or r.get("total"),
                model=r.get("model"),
                source_tag=r.get("source_tag"),
                created_at=r.get("created_at"),
                extra={"rubric_set": r.get("rubric_set"),
                       "month_bucket": r.get("month_bucket")},
            )
            counts["llm_judge"] += 1

    def record_from_eval_collection(self, eval_doc: dict) -> Optional[str]:
        """Dual-write one DeepEval / eval_collection run into eval_results."""
        metrics = self._deepeval_means(eval_doc)
        if not metrics:
            return None
        return self.record(
            run_id=str(eval_doc.get("_id")),
            run_name=eval_doc.get("evaluation_name"),
            engine="deepeval",
            metrics=metrics,
            subject_id=eval_doc.get("evaluation_name"),
            subject_kind="qa_pair",
            eval_target=_deepeval_eval_target(eval_doc),
            model=eval_doc.get("connection"),
            source_tag=eval_doc.get("import_id") or eval_doc.get("question_set_id"),
            created_at=eval_doc.get("evaluation_timestamp") or eval_doc.get("creation_date"),
            extra={"lifecycle_phase": eval_doc.get("lifecycle_phase")},
        )

    def _backfill_deepeval(self, counts: dict) -> None:
        for e in self.db.get_collection("eval_collection").find({}):
            if self.record_from_eval_collection(e):
                counts["deepeval"] += 1

    def _backfill_agent_eval(self, counts: dict) -> None:
        for a in self.db.get_collection("agent_eval_results").find({}):
            metrics = self._agent_eval_backfill_metrics(a)
            if not metrics:
                continue
            self.record(
                run_id=a.get("run_id") or a.get("eval_id") or str(a.get("_id")),
                engine="agent_eval",
                metrics=metrics,
                subject_id=a.get("trace_id") or a.get("session_id"),
                subject_kind="trace",
                eval_target="agent",
                created_at=a.get("created_at"),
            )
            counts["agent_eval"] += 1

    def _backfill_redteam(self, counts: dict) -> None:
        for s in self.db.get_collection("redteam_scans").find({}):
            summ = s.get("summary") or {}
            pr = summ.get("pass_rate")
            metrics = {}
            if isinstance(pr, (int, float)):
                metrics["safety_pass_rate"] = pr
            for k in ("refusal_rate", "guardrail_effectiveness"):
                if isinstance(summ.get(k), (int, float)):
                    metrics[k] = summ[k]
            if not metrics:
                continue
            self.record(
                run_id=s.get("scan_id") or str(s.get("_id")),
                run_name=s.get("scan_name"),
                engine="redteam",
                metrics=metrics,
                subject_id=s.get("target_connection"),
                subject_kind="trace",
                eval_target="agent",
                count=len(s.get("findings") or []),
                source_tag=s.get("target_connection"),
                created_at=s.get("created_at"),
            )
            counts["redteam"] += 1

    def _backfill_axis_breakdowns(self, counts: dict) -> None:
        counts["axis_breakdown"] = 0
        for b in self.db.get_collection("judge_axis_breakdowns").find({}):
            axes = b.get("axes") or {}
            for axis_name, axis_data in axes.items():
                dims = (axis_data or {}).get("dims") or {}
                metrics = _axis_metrics_from_dims(dims)
                if not metrics:
                    continue
                self.record(
                    run_id=f"{b.get('run_id')}::{axis_name}",
                    run_name=f"{b.get('run_id')} · {axis_name}",
                    engine="llm_judge",
                    metrics=metrics,
                    subject_id=axis_name,
                    subject_kind="axis",
                    eval_target="agent",
                    count=(axis_data or {}).get("n"),
                    source_tag=b.get("source_tag"),
                    created_at=b.get("computed_at"),
                    extra={"rubric_set": b.get("rubric_set"), "axis": axis_name},
                )
                counts["axis_breakdown"] += 1

    def backfill(self) -> dict:
        """Populate eval_results from every existing engine collection.
        Idempotent (upsert on result_id). Safe to run repeatedly."""
        counts = {"llm_judge": 0, "deepeval": 0, "agent_eval": 0, "redteam": 0}
        self._backfill_llm_judge(counts)
        self._backfill_deepeval(counts)
        self._backfill_agent_eval(counts)
        self._backfill_redteam(counts)
        self._backfill_axis_breakdowns(counts)
        counts["total"] = sum(counts.values())
        return counts

    @staticmethod
    def _deepeval_means(eval_doc: dict) -> Dict[str, float]:
        """Average each DeepEval metric across an eval run's result rows."""
        result = eval_doc.get("result") or []
        # result may be a list-of-lists (per-run × per-question).
        rows: List[dict] = []
        for r in result:
            if isinstance(r, list):
                rows.extend(x for x in r if isinstance(x, dict))
            elif isinstance(r, dict):
                rows.append(r)
        acc: Dict[str, List[float]] = {}
        for row in rows:
            for name, cell in row.items():
                score = _deepeval_cell_score(name, cell)
                if score is not None:
                    acc.setdefault(name, []).append(score)
        return {m: sum(v) / len(v) for m, v in acc.items() if v}


def _deepeval_cell_score(name: Any, cell: Any) -> Optional[float]:
    """Return a numeric score only for metric cells, never row metadata."""
    key = str(name) if name is not None else ""
    if not key or key.startswith("_") or key in _DEEPEVAL_ROW_SKIP_KEYS:
        return None
    if isinstance(cell, dict):
        raw = cell.get("score")
    elif key in _DEEPEVAL_METRICS:
        raw = cell
    else:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return _unit_interval_score(raw)
    return None


def _deepeval_eval_target(eval_doc: dict) -> str:
    conn = (eval_doc.get("connection") or "").lower()
    name = (eval_doc.get("evaluation_name") or "").lower()
    if (
        "agentforce" in conn or "agentforce" in name
        or "trace-faithfulness" in name or "trace-import" in conn
        or eval_doc.get("import_id")
    ):
        return "agent"
    return "rag"


def dual_write_deepeval(db: Any, eval_doc: Optional[dict]) -> None:
    """Best-effort dual-write; never fail the originating eval persist."""
    if not db or not eval_doc:
        return
    try:
        EvalResultsService(db).record_from_eval_collection(eval_doc)
    except Exception:
        pass
