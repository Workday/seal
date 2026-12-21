"""Preference Pairs service for DPO-style dataset construction.

Enables side-by-side comparison of model responses from dialog simulation runs,
evaluation runs, or manual entry.  Users annotate preferences (A / B / tie) to
build a dataset exportable as DPO-format JSONL (prompt / chosen / rejected).

Integrates with existing simulation features:
- Dialog runs (simulation_dialog_runs) — compare two runs' agent responses
- Evaluations (eval_collection) — compare two eval runs' rag_responses
- Manual entry — ad-hoc pair annotation
"""

from core.time_utils import utc_now
from typing import Dict, List, Optional, Tuple

from bson import ObjectId

from core.mongo_db import MongoDB

PREFERENCE_PAIRS_COLLECTION = "preference_pairs"
DIALOG_RUNS_COLLECTION = "simulation_dialog_runs"
EVAL_COLLECTION = "eval_collection"

DEFAULT_MODEL_A_LABEL = "Model A"
DEFAULT_MODEL_B_LABEL = "Model B"
ERR_SESSION_NOT_FOUND = "Session not found"
MONGO_PUSH = "$push"
MONGO_SET = "$set"


def _serialize_doc(doc: Optional[dict]) -> Optional[dict]:
    """Serialize MongoDB document for JSON response."""
    if doc is None:
        return None
    doc["_id"] = str(doc["_id"])
    for field in ("created_at", "updated_at"):
        if doc.get(field) and hasattr(doc[field], "isoformat"):
            doc[field] = doc[field].isoformat()
    for pair in doc.get("pairs", []):
        if pair.get("annotated_at") and hasattr(pair["annotated_at"], "isoformat"):
            pair["annotated_at"] = pair["annotated_at"].isoformat()
    return doc


def _compute_analytics(pairs: list) -> dict:
    """Compute analytics summary from a pairs array."""
    total = len(pairs)
    annotated = [p for p in pairs if p.get("preference")]
    annotated_count = len(annotated)
    dist = {"a": 0, "b": 0, "tie": 0}
    for p in annotated:
        pref = p["preference"]
        if pref in dist:
            dist[pref] += 1
    decisive = dist["a"] + dist["b"]
    return {
        "total_pairs": total,
        "annotated_count": annotated_count,
        "preference_distribution": dist,
        "win_rate_a": round(dist["a"] / decisive, 4) if decisive > 0 else 0,
        "win_rate_b": round(dist["b"] / decisive, 4) if decisive > 0 else 0,
        "completion_pct": round(annotated_count / total, 4) if total > 0 else 0,
    }


# Thresholds for pair-quality assessment (ADR-026 phase-completion).
# Tuned conservatively: near_duplicate stays low-signal for DPO even when
# the human marked a preference, length_imbalance catches 5x+ skew, and
# short_question rejects one-word prompts that are usually noise.
DUPLICATE_JACCARD_THRESHOLD = 0.85
LENGTH_IMBALANCE_THRESHOLD = 0.2
MIN_QUESTION_LEN = 10


def _tokenize_simple(text: str) -> list:
    if not isinstance(text, str):
        return []
    return [t for t in text.lower().split() if t]


def _token_jaccard(a: str, b: str) -> float:
    tok_a = set(_tokenize_simple(a))
    tok_b = set(_tokenize_simple(b))
    if not tok_a and not tok_b:
        return 1.0
    if not tok_a or not tok_b:
        return 0.0
    return len(tok_a & tok_b) / len(tok_a | tok_b)


def _length_ratio(a: str, b: str) -> float:
    la = len(a) if isinstance(a, str) else 0
    lb = len(b) if isinstance(b, str) else 0
    if la == 0 and lb == 0:
        return 1.0
    if la == 0 or lb == 0:
        return 0.0
    return min(la, lb) / max(la, lb)


def default_assess_pair_quality(
    question: str,
    response_a: str,
    response_b: str,
    preference: Optional[str] = None,
) -> dict:
    """Classify a preference pair's suitability for DPO training.

    Returns a JSON-serialisable dict with numeric signals and a
    coarse `quality_label`:
      - ``reject`` — at least one response is empty/whitespace; the
        pair has no training signal at all.
      - ``ambiguous`` — responses are near-duplicates (jaccard >=
        ``DUPLICATE_JACCARD_THRESHOLD``). A DPO trainer learns
        nothing from "pick this one" when both sides are the same.
      - ``usable`` — soft flags only (``length_imbalance`` and/or
        ``short_question``). The pair still has training signal but
        may bias the trainer toward length or repeat a low-value
        prompt; operators may want to filter.
      - ``high_quality`` — no flags.

    ``dpo_eligible`` is True iff the pair has a decisive annotation
    (``a`` or ``b``) AND ``quality_label`` is not ``reject`` or
    ``ambiguous``. Ties and unannotated pairs are never eligible,
    matching ``export_dpo`` exactly.
    """
    q = question if isinstance(question, str) else ""
    ra = response_a if isinstance(response_a, str) else ""
    rb = response_b if isinstance(response_b, str) else ""

    flags: list = []
    missing = (not ra.strip()) or (not rb.strip())
    if missing:
        flags.append("missing_response")

    jaccard = _token_jaccard(ra, rb)
    if not missing and jaccard >= DUPLICATE_JACCARD_THRESHOLD:
        flags.append("near_duplicate")

    length_ratio = _length_ratio(ra, rb)
    if not missing and length_ratio < LENGTH_IMBALANCE_THRESHOLD:
        flags.append("length_imbalance")

    if len(q.strip()) < MIN_QUESTION_LEN:
        flags.append("short_question")

    if missing:
        label = "reject"
    elif "near_duplicate" in flags:
        label = "ambiguous"
    elif flags:
        label = "usable"
    else:
        label = "high_quality"

    dpo_eligible = (
        preference in ("a", "b")
        and label not in ("reject", "ambiguous")
    )

    return {
        "token_jaccard": round(jaccard, 4),
        "length_ratio": round(length_ratio, 4),
        "response_a_length": len(ra),
        "response_b_length": len(rb),
        "question_length": len(q),
        "flags": flags,
        "quality_label": label,
        "dpo_eligible": dpo_eligible,
        "preference": preference,
    }


def _rollup_session_quality(s: dict) -> Tuple[dict, dict]:
    """Per-session DPO-readiness rollup for ``default_summarize_user_sessions``."""
    pairs = s.get("pairs") or []
    session_labels = {
        "reject": 0, "ambiguous": 0, "usable": 0, "high_quality": 0,
    }
    session_eligible = 0
    flag_totals: dict = {}
    for p in pairs:
        a = default_assess_pair_quality(
            question=p.get("question", ""),
            response_a=p.get("response_a", ""),
            response_b=p.get("response_b", ""),
            preference=p.get("preference"),
        )
        session_labels[a["quality_label"]] += 1
        if a["dpo_eligible"]:
            session_eligible += 1
        for flag in a["flags"]:
            flag_totals[flag] = flag_totals.get(flag, 0) + 1

    total = len(pairs)
    usable_sum = session_labels["usable"] + session_labels["high_quality"]
    score = round(usable_sum / total, 4) if total else None

    rollup = {
        "session_id": str(s.get("_id", "")),
        "session_name": s.get("session_name", ""),
        "total_pairs": total,
        "dpo_eligible_count": session_eligible,
        "quality_score": score,
        "label_counts": session_labels,
    }
    return rollup, flag_totals


def default_summarize_user_sessions(sessions: List[dict]) -> dict:
    """Aggregate DPO-readiness across a user's preference sessions.

    Pure function over already-fetched session docs. Each session
    should carry an ``_id``, ``session_name``, and a ``pairs`` array;
    sessions without pairs are tolerated (they contribute zero counts
    but are still tallied in ``total_sessions``).

    The per-session rollup is deliberately compact — label_counts +
    dpo_eligible_count + quality_score only, no per-pair assessments —
    so a user with dozens of sessions gets a single small payload
    instead of fanning out to ``/quality/{id}`` per session.

    Returns cross-session aggregates (``label_totals``, ``flag_totals``,
    ``sessions_export_ready``, ``best_session``) alongside the
    per-session rollups so the UI can render "N sessions, M eligible,
    start with session X" without iterating the response client-side.
    """
    per_session: List[dict] = []
    label_totals = {"reject": 0, "ambiguous": 0, "usable": 0, "high_quality": 0}
    flag_totals: dict = {}
    total_pairs = 0
    total_eligible = 0
    export_ready = 0
    best_session: Optional[dict] = None

    for s in sessions:
        rollup, session_flags = _rollup_session_quality(s)
        session_eligible = rollup["dpo_eligible_count"]
        session_labels = rollup["label_counts"]
        per_session.append(rollup)

        total_pairs += rollup["total_pairs"]
        total_eligible += session_eligible
        if session_eligible > 0:
            export_ready += 1
        for k, v in session_labels.items():
            label_totals[k] += v
        for flag, count in session_flags.items():
            flag_totals[flag] = flag_totals.get(flag, 0) + count
        if session_eligible > 0 and (
            best_session is None
            or session_eligible > best_session["dpo_eligible_count"]
        ):
            best_session = rollup

    usable_total = label_totals["usable"] + label_totals["high_quality"]
    overall_score = (
        round(usable_total / total_pairs, 4) if total_pairs else None
    )

    return {
        "total_sessions": len(sessions),
        "sessions_export_ready": export_ready,
        "total_pairs": total_pairs,
        "total_dpo_eligible": total_eligible,
        "overall_quality_score": overall_score,
        "label_totals": label_totals,
        "flag_totals": flag_totals,
        "best_session": best_session,
        "sessions": per_session,
    }


DEFAULT_PREVIEW_SAMPLE_SIZE = 3


def default_export_dpo(
    pairs: List[dict],
    session_id: str = "",
    model_a_label: str = DEFAULT_MODEL_A_LABEL,
    model_b_label: str = DEFAULT_MODEL_B_LABEL,
    apply_quality_filter: bool = False,
) -> List[dict]:
    """Build DPO-format records from a pairs array.

    Pure function. Honours the same preference rules as the original
    ``export_dpo`` (ties and unannotated pairs are always dropped) and
    optionally applies the ADR-026 quality gate — with
    ``apply_quality_filter=True`` the same ``reject`` / ``ambiguous``
    labels that the preview endpoint shows in ``drop_reasons`` are
    dropped here too, so the "Preview" and "Export" shapes stay
    perfectly aligned. There is intentionally one code path that
    decides kept-vs-dropped across both endpoints.

    Default keeps ``apply_quality_filter=False`` for back-compat with
    callers that depend on the existing ``export_dpo`` contract
    (download links, existing CI gates, third-party integrations).
    The UI's "Export (DPO-quality)" button opts in explicitly.
    """
    records: List[dict] = []
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        pref = pair.get("preference")
        if pref not in ("a", "b"):
            continue

        if apply_quality_filter:
            a = default_assess_pair_quality(
                question=pair.get("question", ""),
                response_a=pair.get("response_a", ""),
                response_b=pair.get("response_b", ""),
                preference=pref,
            )
            if a["quality_label"] in ("reject", "ambiguous"):
                continue

        if pref == "a":
            chosen = pair.get("response_a", "")
            rejected = pair.get("response_b", "")
            chosen_model, rejected_model = model_a_label, model_b_label
        else:
            chosen = pair.get("response_b", "")
            rejected = pair.get("response_a", "")
            chosen_model, rejected_model = model_b_label, model_a_label

        records.append({
            "prompt": pair.get("question", ""),
            "chosen": chosen,
            "rejected": rejected,
            "chosen_model": chosen_model,
            "rejected_model": rejected_model,
            "source": "seal_preference_pairs",
            "session_id": session_id,
            "annotator": pair.get("annotator", ""),
        })
    return records


def _preview_pair_drop_reason(
    pair: dict,
    apply_quality_filter: bool,
) -> Optional[str]:
    """Return a drop-reason key if ``pair`` should be excluded from preview export."""
    pref = pair.get("preference")
    if pref == "tie":
        return "tie"
    if pref not in ("a", "b"):
        return "unannotated"
    if apply_quality_filter:
        a = default_assess_pair_quality(
            question=pair.get("question", ""),
            response_a=pair.get("response_a", ""),
            response_b=pair.get("response_b", ""),
            preference=pref,
        )
        label = a["quality_label"]
        if label == "reject":
            return "quality_reject"
        if label == "ambiguous":
            return "quality_ambiguous"
    return None


def default_preview_dpo_export(
    pairs: List[dict],
    model_a_label: str = DEFAULT_MODEL_A_LABEL,
    model_b_label: str = DEFAULT_MODEL_B_LABEL,
    apply_quality_filter: bool = True,
    sample_size: int = DEFAULT_PREVIEW_SAMPLE_SIZE,
) -> dict:
    """Return what ``export_dpo`` *would* produce for ``pairs`` without
    actually running the export.

    Operators ask "if I click Export right now, how many rows do I get,
    and why were the rest dropped?" — answering that from the existing
    ``export_dpo`` + ``assess_session_quality`` endpoints costs two
    round-trips and a client-side join. This consolidates the answer.

    Drop bookkeeping matches ``export_dpo`` exactly when
    ``apply_quality_filter`` is False: ties and unannotated pairs are
    the only drop reasons. With the filter on, ``reject`` and
    ``ambiguous`` quality labels also drop (``missing_response`` would
    otherwise produce empty-string DPO rows; ``near_duplicate`` gives a
    trainer no signal to learn from).

    ``sample_records`` is capped at ``sample_size`` regardless of kept
    count — the whole point of a preview is to not ship the full export.
    Callers wanting everything should use ``export_dpo`` directly.
    """
    drop_reasons = {
        "unannotated": 0,
        "tie": 0,
        "quality_reject": 0,
        "quality_ambiguous": 0,
    }
    kept_records: List[dict] = []
    kept = 0
    estimated_bytes = 0

    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        drop_reason = _preview_pair_drop_reason(pair, apply_quality_filter)
        if drop_reason:
            drop_reasons[drop_reason] += 1
            continue

        pref = pair.get("preference")
        if pref == "a":
            chosen, rejected = pair.get("response_a", ""), pair.get("response_b", "")
            chosen_model, rejected_model = model_a_label, model_b_label
        else:
            chosen, rejected = pair.get("response_b", ""), pair.get("response_a", "")
            chosen_model, rejected_model = model_b_label, model_a_label

        record = {
            "prompt": pair.get("question", ""),
            "chosen": chosen,
            "rejected": rejected,
            "chosen_model": chosen_model,
            "rejected_model": rejected_model,
        }
        kept += 1
        estimated_bytes += (
            len(record["prompt"]) + len(record["chosen"]) + len(record["rejected"])
        )
        if len(kept_records) < sample_size:
            kept_records.append(record)

    total = len(pairs)
    return {
        "total_pairs": total,
        "would_export": kept,
        "dropped": total - kept,
        "drop_reasons": drop_reasons,
        "apply_quality_filter": apply_quality_filter,
        "sample_records": kept_records,
        "sample_size": sample_size,
        "estimated_size_bytes": estimated_bytes,
        "model_a_label": model_a_label,
        "model_b_label": model_b_label,
    }


class PreferenceService:
    def __init__(self, db: MongoDB = None):
        self.db = db or MongoDB()

    # ------------------------------------------------------------------
    # Session CRUD
    # ------------------------------------------------------------------

    def create_session(self, name: str, source_type: str, config: dict,
                       user_name: str) -> dict:
        if source_type not in ("dialog_runs", "evaluation", "manual"):
            return {"error": f"Invalid source_type: {source_type}"}
        doc = {
            "session_name": name,
            "source_type": source_type,
            "user_name": user_name,
            "created_at": utc_now(),
            "status": "active",
            "config": config or {},
            "model_a_label": config.get("model_a_label", DEFAULT_MODEL_A_LABEL),
            "model_b_label": config.get("model_b_label", DEFAULT_MODEL_B_LABEL),
            "pairs": [],
            "analytics": _compute_analytics([]),
        }
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        result = col.insert_one(doc)
        doc["_id"] = str(result.inserted_id)
        doc["created_at"] = doc["created_at"].isoformat()
        return {"status": "created", "session": doc}

    def list_sessions(self, user_name: str) -> list:
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        docs = list(
            col.find(
                {"user_name": user_name},
                {
                    "session_name": 1, "source_type": 1, "status": 1,
                    "created_at": 1, "analytics": 1, "model_a_label": 1,
                    "model_b_label": 1,
                },
            ).sort("created_at", -1)
        )
        for d in docs:
            d["_id"] = str(d["_id"])
            if d.get("created_at") and hasattr(d["created_at"], "isoformat"):
                d["created_at"] = d["created_at"].isoformat()
        return docs

    def get_session(self, session_id: str) -> Optional[dict]:
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        doc = col.find_one({"_id": ObjectId(session_id)})
        return _serialize_doc(doc)

    def delete_session(self, session_id: str) -> dict:
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        result = col.delete_one({"_id": ObjectId(session_id)})
        if result.deleted_count == 0:
            return {"error": ERR_SESSION_NOT_FOUND}
        return {"status": "deleted"}

    # ------------------------------------------------------------------
    # Import from Dialog Runs
    # ------------------------------------------------------------------

    def import_from_dialog_runs(self, session_id: str, run_id_a: str,
                                run_id_b: str, _user_name: str) -> dict:
        """Import response pairs from two dialog simulation runs.

        Matches scenarios by index (both runs should test the same scenario set).
        Extracts the last assistant message from each run's dialog traces.
        """
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        run_a = runs_col.find_one({"run_id": run_id_a})
        run_b = runs_col.find_one({"run_id": run_id_b})
        if not run_a or not run_b:
            return {"error": "One or both dialog runs not found"}

        results_a = run_a.get("results") or []
        results_b = run_b.get("results") or []
        traces_a = run_a.get("traces") or {}
        traces_b = run_b.get("traces") or {}

        pairs = []
        # Match by index — both runs should have same scenario ordering
        count = min(len(results_a), len(results_b))
        for i in range(count):
            scenario = results_a[i].get("scenario", f"Scenario {i + 1}")
            # Extract last assistant response from dialog traces
            tid_a = results_a[i].get("thread_id", "")
            tid_b = results_b[i].get("thread_id", "")
            resp_a = self._extract_last_agent_response(traces_a.get(tid_a, {}))
            resp_b = self._extract_last_agent_response(traces_b.get(tid_b, {}))
            if not resp_a and not resp_b:
                # Fallback: use score/reason as proxy
                resp_a = results_a[i].get("reason", "(no response captured)")
                resp_b = results_b[i].get("reason", "(no response captured)")
            pairs.append({
                "pair_index": i,
                "question": scenario,
                "response_a": resp_a or "(no response)",
                "response_b": resp_b or "(no response)",
                "preference": None,
                "annotator": "",
                "notes": "",
                "annotated_at": None,
            })

        # Update session
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        col.update_one(
            {"_id": ObjectId(session_id)},
            {
                MONGO_PUSH: {"pairs": {"$each": pairs}},
                MONGO_SET: {
                    "model_a_label": run_a.get("agent_name", "Run A"),
                    "model_b_label": run_b.get("agent_name", "Run B"),
                    "config.run_id_a": run_id_a,
                    "config.run_id_b": run_id_b,
                },
            },
        )
        # Recompute analytics
        session = col.find_one({"_id": ObjectId(session_id)})
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one(
            {"_id": ObjectId(session_id)},
            {MONGO_SET: {"analytics": analytics}},
        )
        return {"status": "imported", "pairs_count": len(pairs)}

    def _extract_last_agent_response(self, trace: dict) -> str:
        """Extract the last assistant/chatbot message from a dialog trace."""
        dialog = trace.get("dialog", [])
        for msg in reversed(dialog):
            role = (msg.get("role") or "").lower()
            if role in ("assistant", "chatbot", "ai", "agent"):
                return msg.get("message", "")
        return ""

    # ------------------------------------------------------------------
    # Import from Evaluations
    # ------------------------------------------------------------------

    def import_from_evaluations(self, session_id: str, eval_id_a: str,
                                eval_id_b: str, _user_name: str) -> dict:
        """Import response pairs from two evaluation runs.

        Matches questions by text from the latest result set of each evaluation.
        Uses `rag_response` as the model response.
        """
        eval_col = self.db.get_collection(EVAL_COLLECTION)
        eval_a = eval_col.find_one({"_id": ObjectId(eval_id_a)})
        eval_b = eval_col.find_one({"_id": ObjectId(eval_id_b)})
        if not eval_a or not eval_b:
            return {"error": "One or both evaluations not found"}

        # Get latest result set from each
        results_a = (eval_a.get("result") or [[]])[-1]
        results_b = (eval_b.get("result") or [[]])[-1]
        if not results_a or not results_b:
            return {"error": "One or both evaluations have no results"}

        # Build lookup: question text → response for eval B
        b_lookup = {}
        for r in results_b:
            q = r.get("question", "").strip()
            if q:
                b_lookup[q] = r.get("rag_response", r.get("actual_output", ""))

        pairs = []
        idx = 0
        for r in results_a:
            q = r.get("question", "").strip()
            resp_a = r.get("rag_response", r.get("actual_output", ""))
            resp_b = b_lookup.get(q)
            if resp_b is None:
                continue  # No matching question in eval B
            pairs.append({
                "pair_index": idx,
                "question": q,
                "response_a": resp_a or "",
                "response_b": resp_b or "",
                "preference": None,
                "annotator": "",
                "notes": "",
                "annotated_at": None,
            })
            idx += 1

        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        col.update_one(
            {"_id": ObjectId(session_id)},
            {
                MONGO_PUSH: {"pairs": {"$each": pairs}},
                MONGO_SET: {
                    "model_a_label": eval_a.get("connection", eval_a.get("evaluation_name", "Eval A")),
                    "model_b_label": eval_b.get("connection", eval_b.get("evaluation_name", "Eval B")),
                    "config.eval_id_a": eval_id_a,
                    "config.eval_id_b": eval_id_b,
                },
            },
        )
        session = col.find_one({"_id": ObjectId(session_id)})
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one(
            {"_id": ObjectId(session_id)},
            {MONGO_SET: {"analytics": analytics}},
        )
        return {"status": "imported", "pairs_count": len(pairs)}

    # ------------------------------------------------------------------
    # Manual Pair Entry
    # ------------------------------------------------------------------

    def add_manual_pair(self, session_id: str, question: str, response_a: str,
                        response_b: str, model_a: str = "", model_b: str = "",
                        _user_name: str = "") -> dict:
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return {"error": ERR_SESSION_NOT_FOUND}
        next_idx = len(session.get("pairs", []))
        pair = {
            "pair_index": next_idx,
            "question": question,
            "response_a": response_a,
            "response_b": response_b,
            "preference": None,
            "annotator": "",
            "notes": "",
            "annotated_at": None,
        }
        update_sets = {}
        if model_a:
            update_sets["model_a_label"] = model_a
        if model_b:
            update_sets["model_b_label"] = model_b
        update_op = {MONGO_PUSH: {"pairs": pair}}
        if update_sets:
            update_op[MONGO_SET] = update_sets
        col.update_one({"_id": ObjectId(session_id)}, update_op)
        # Recompute analytics
        session = col.find_one({"_id": ObjectId(session_id)})
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one({"_id": ObjectId(session_id)}, {MONGO_SET: {"analytics": analytics}})
        return {"status": "added", "pair_index": next_idx}

    # ------------------------------------------------------------------
    # Annotation
    # ------------------------------------------------------------------

    def annotate(self, session_id: str, pair_index: int, preference: str,
                 notes: str = "", user_name: str = "") -> dict:
        if preference not in ("a", "b", "tie"):
            return {"error": f"Invalid preference: {preference}. Must be 'a', 'b', or 'tie'."}
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        result = col.update_one(
            {"_id": ObjectId(session_id)},
            {MONGO_SET: {
                f"pairs.{pair_index}.preference": preference,
                f"pairs.{pair_index}.annotator": user_name,
                f"pairs.{pair_index}.notes": notes,
                f"pairs.{pair_index}.annotated_at": utc_now(),
            }},
        )
        if result.matched_count == 0:
            return {"error": ERR_SESSION_NOT_FOUND}
        # Recompute analytics
        session = col.find_one({"_id": ObjectId(session_id)})
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one({"_id": ObjectId(session_id)}, {MONGO_SET: {"analytics": analytics}})
        return {"status": "annotated", "analytics": analytics}

    # ------------------------------------------------------------------
    # Auto-annotate via LLM judge (ADR-020 Decision #5)
    # ------------------------------------------------------------------

    def auto_annotate(self, session_id: str, criterion: str,
                      *, model: str = None, overwrite: bool = False,
                      _user_name: str = "") -> dict:
        """Walk unannotated pairs and label them via blinded LLM-judge pairwise.

        Stamps the annotator as `llm-judge:{model}` and stores the judge's
        one-sentence reason in the notes field. Does not touch pairs already
        annotated by a human unless `overwrite=True`.
        """
        from services.llm_judge_service import LLMJudgeService

        if not criterion or not criterion.strip():
            return {"error": "criterion is required"}

        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return {"error": ERR_SESSION_NOT_FOUND}

        judge = LLMJudgeService(db=self.db, model=model)
        pairs = session.get("pairs", [])
        annotated = 0
        skipped = 0
        failed = 0
        for i, p in enumerate(pairs):
            if p.get("preference") and not overwrite:
                skipped += 1
                continue
            verdict = judge.score_pairwise(
                request=p.get("question", ""),
                response_a=p.get("response_a", ""),
                response_b=p.get("response_b", ""),
                criterion=criterion,
                blind=True,
            )
            pref = verdict.get("preference")
            if pref not in ("a", "b", "tie"):
                failed += 1
                continue
            col.update_one(
                {"_id": ObjectId(session_id)},
                {MONGO_SET: {
                    f"pairs.{i}.preference": pref,
                    f"pairs.{i}.annotator": f"llm-judge:{verdict.get('model', 'unknown')}",
                    f"pairs.{i}.notes": verdict.get("reason", ""),
                    f"pairs.{i}.annotated_at": utc_now(),
                }},
            )
            annotated += 1

        # Recompute analytics once at the end
        session = col.find_one({"_id": ObjectId(session_id)})
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one({"_id": ObjectId(session_id)}, {MONGO_SET: {"analytics": analytics}})
        return {
            "status": "done",
            "annotated": annotated,
            "skipped": skipped,
            "failed": failed,
            "criterion": criterion,
            "model": model or "default",
            "analytics": analytics,
        }

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------

    def get_analytics(self, session_id: str) -> Optional[dict]:
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return None
        analytics = _compute_analytics(session.get("pairs", []))
        col.update_one({"_id": ObjectId(session_id)}, {MONGO_SET: {"analytics": analytics}})
        analytics["model_a_label"] = session.get("model_a_label", DEFAULT_MODEL_A_LABEL)
        analytics["model_b_label"] = session.get("model_b_label", DEFAULT_MODEL_B_LABEL)
        return analytics

    # ------------------------------------------------------------------
    # Pair Quality Assessment
    # ------------------------------------------------------------------

    def assess_session_quality(self, session_id: str) -> dict:
        """Compute per-pair quality + session-level aggregate.

        Pure read; the session doc is not mutated. Used by the UI
        to warn about low-signal pairs before DPO export.
        """
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return {"error": ERR_SESSION_NOT_FOUND}

        pairs = session.get("pairs", [])
        assessments: list = []
        label_counts = {
            "reject": 0, "ambiguous": 0, "usable": 0, "high_quality": 0,
        }
        flag_counts: dict = {}
        dpo_eligible = 0
        for i, p in enumerate(pairs):
            a = default_assess_pair_quality(
                question=p.get("question", ""),
                response_a=p.get("response_a", ""),
                response_b=p.get("response_b", ""),
                preference=p.get("preference"),
            )
            a["pair_index"] = i
            assessments.append(a)
            label_counts[a["quality_label"]] += 1
            if a["dpo_eligible"]:
                dpo_eligible += 1
            for flag in a["flags"]:
                flag_counts[flag] = flag_counts.get(flag, 0) + 1

        total = len(pairs)
        usable_total = label_counts["usable"] + label_counts["high_quality"]
        quality_score = round(usable_total / total, 4) if total else None

        return {
            "session_id": session_id,
            "total_pairs": total,
            "label_counts": label_counts,
            "flag_counts": flag_counts,
            "dpo_eligible_count": dpo_eligible,
            "quality_score": quality_score,
            "assessments": assessments,
        }

    def summarize_user(self, user_name: str) -> dict:
        """Aggregate DPO-readiness across all of a user's sessions.

        Pure read; no Mongo writes. The per-session rollup stays
        compact (label_counts + eligible_count, no per-pair
        assessments) so this is cheap even for users with dozens of
        sessions and safe to poll from the UI.
        """
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        docs = list(col.find({"user_name": user_name}).sort("created_at", -1))
        return default_summarize_user_sessions(docs)

    # ------------------------------------------------------------------
    # Export DPO
    # ------------------------------------------------------------------

    def export_dpo(
        self,
        session_id: str,
        apply_quality_filter: bool = False,
    ) -> Optional[list]:
        """Export annotated pairs as DPO-format records.

        Returns list of dicts: {prompt, chosen, rejected, ...}.
        Ties and unannotated pairs are always excluded.

        ``apply_quality_filter=True`` additionally drops pairs the
        ADR-026 quality gate would label ``reject`` or ``ambiguous`` —
        the same gate the preview endpoint uses, so preview and export
        kept-counts always match for the same flag value.
        """
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return None
        return default_export_dpo(
            pairs=session.get("pairs", []),
            session_id=session_id,
            model_a_label=session.get("model_a_label", DEFAULT_MODEL_A_LABEL),
            model_b_label=session.get("model_b_label", DEFAULT_MODEL_B_LABEL),
            apply_quality_filter=apply_quality_filter,
        )

    def preview_dpo_export(
        self,
        session_id: str,
        apply_quality_filter: bool = True,
        sample_size: int = DEFAULT_PREVIEW_SAMPLE_SIZE,
    ) -> dict:
        """Dry-run ``export_dpo`` for a session.

        Pure read; no Mongo writes. Returns kept/dropped counts with
        drop-reason breakdown so an operator can decide whether to run
        the real export (or go back and fix pairs). Model labels come
        from the session doc so the preview's chosen_model/rejected_model
        match what a real export would produce.
        """
        col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        session = col.find_one({"_id": ObjectId(session_id)})
        if not session:
            return {"error": ERR_SESSION_NOT_FOUND}
        preview = default_preview_dpo_export(
            pairs=session.get("pairs", []),
            model_a_label=session.get("model_a_label", DEFAULT_MODEL_A_LABEL),
            model_b_label=session.get("model_b_label", DEFAULT_MODEL_B_LABEL),
            apply_quality_filter=apply_quality_filter,
            sample_size=sample_size,
        )
        preview["session_id"] = session_id
        return preview
