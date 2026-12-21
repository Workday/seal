"""Evaluation lifecycle_phase field (ADR-028 Decision §4, iter 81).

Introduces a single metadata field on evaluation records:
``lifecycle_phase ∈ {"development", "production"}`` with default
``"development"``. This is a UX lever (Observability filters to
``production``; Evaluation Studio filters to ``development``) — not
a permissions model and not a new collection.

Design constraints:
  - No migration script. Backfill is idempotent: default-fill any
    record missing the field; leave records with a valid phase alone.
  - Non-breaking on reads: the list helper tolerates records without
    the field by treating them as ``development``.
  - Pure helpers are stdlib-only and testable without a database.

Three-layer shape (matches iter 76 / iter 78):
  1. Pure helpers (``default_normalize_phase``, ``default_filter_evaluations_by_phase``)
  2. Service class (``EvaluationLifecycleService``) wrapping a collection
  3. REST endpoints in ``app.py`` that thin-wrap the service
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "LIFECYCLE_PHASES",
    "DEFAULT_LIFECYCLE_PHASE",
    "env_default_phase",
    "default_normalize_phase",
    "default_filter_evaluations_by_phase",
    "EvaluationLifecycleService",
]


LIFECYCLE_PHASES: Tuple[str, ...] = ("development", "production")
DEFAULT_LIFECYCLE_PHASE: str = "development"


def env_default_phase() -> str:
    """Phase to stamp on new evaluations, derived from the deployment ENV.

    Only affects writes. Reads keep using ``DEFAULT_LIFECYCLE_PHASE`` so
    legacy records without the field are not reclassified when the prod
    app reads them.
    """
    try:
        from core import config
    except Exception:
        return DEFAULT_LIFECYCLE_PHASE
    return "production" if getattr(config, "ENV", "dev") == "prod" else "development"


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def default_normalize_phase(value: Any) -> Optional[str]:
    """Normalize a phase value. Returns one of LIFECYCLE_PHASES or None.

    Accepts case-insensitive strings; trims whitespace. Non-strings and
    unknown values return ``None`` so callers can decide whether to
    substitute a default or reject the input.
    """
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    if text in LIFECYCLE_PHASES:
        return text
    return None


def default_filter_evaluations_by_phase(
    records: Iterable[Dict[str, Any]],
    phase: Any,
) -> List[Dict[str, Any]]:
    """Filter evaluation records by ``lifecycle_phase``.

    - ``phase`` of ``None``, ``""``, or ``"all"`` returns the list unchanged.
    - Records missing the field are treated as ``development`` so legacy
      rows are never silently dropped before backfill runs.
    - Unknown ``phase`` values return an empty list (caller asked for a
      phase that does not exist).
    """
    if phase is None:
        return [dict(r) for r in records if isinstance(r, dict)]
    if isinstance(phase, str):
        text = phase.strip().lower()
        if text == "" or text == "all":
            return [dict(r) for r in records if isinstance(r, dict)]
        normalized = default_normalize_phase(text)
        if normalized is None:
            return []
    else:
        return []

    out: List[Dict[str, Any]] = []
    for r in records:
        if not isinstance(r, dict):
            continue
        # iter-194 back-compat: legacy callers stored the phase under the
        # short key `phase`; the canonical field is `lifecycle_phase`.
        # Read either so docs written by older code paths still filter
        # correctly without requiring a one-shot migration in every env.
        existing = (
            default_normalize_phase(r.get("lifecycle_phase"))
            or default_normalize_phase(r.get("phase"))
            or DEFAULT_LIFECYCLE_PHASE
        )
        if existing == normalized:
            out.append(dict(r))
    return out


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class EvaluationLifecycleService:
    """Read/write lifecycle_phase on the evaluations collection."""

    def __init__(self, collection: Any):
        if collection is None:
            raise ValueError("collection is required")
        self._collection = collection

    # -- writes ----------------------------------------------------------

    def ensure_phase_on_payload(self, payload: Any) -> Dict[str, Any]:
        """Return ``payload`` with a valid ``lifecycle_phase``.

        Used by ``save_evaluation`` to default-fill incoming writes
        without breaking existing callers that do not supply the field.
        """
        out: Dict[str, Any] = dict(payload) if isinstance(payload, dict) else {}
        normalized = default_normalize_phase(out.get("lifecycle_phase"))
        out["lifecycle_phase"] = normalized or env_default_phase()
        return out

    def set_phase(
        self,
        evaluation_name: str,
        phase: Any,
        *,
        user_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Set the lifecycle_phase on a named evaluation.

        Returns ``{"matched": int, "modified": int, "phase": str}``.
        Raises ``ValueError`` on an unknown phase (guards the API from
        storing arbitrary strings).
        """
        normalized = default_normalize_phase(phase)
        if normalized is None:
            raise ValueError(
                f"Unknown lifecycle_phase {phase!r}; must be one of {LIFECYCLE_PHASES}"
            )
        if not isinstance(evaluation_name, str) or not evaluation_name.strip():
            raise ValueError("evaluation_name is required")

        query: Dict[str, Any] = {"eval_name": evaluation_name.strip()}
        if user_name:
            query["user_name"] = user_name

        result = self._collection.update_many(
            query, {"$set": {"lifecycle_phase": normalized}}
        )
        matched = getattr(result, "matched_count", None)
        modified = getattr(result, "modified_count", 0) or 0
        if matched is None:
            matched = modified
        return {
            "matched": int(matched),
            "modified": int(modified),
            "phase": normalized,
        }

    def backfill_default_phases(
        self,
        *,
        default_phase: str = DEFAULT_LIFECYCLE_PHASE,
    ) -> Dict[str, Any]:
        """Idempotently set ``lifecycle_phase`` on records missing the field.

        Returns ``{"modified": int, "default": str}``. Safe to run
        multiple times — no-op once every record has a phase.
        """
        normalized = default_normalize_phase(default_phase)
        if normalized is None:
            raise ValueError(
                f"Unknown default_phase {default_phase!r}; must be one of {LIFECYCLE_PHASES}"
            )
        result = self._collection.update_many(
            {"lifecycle_phase": {"$exists": False}},
            {"$set": {"lifecycle_phase": normalized}},
        )
        modified = getattr(result, "modified_count", 0) or 0
        return {"modified": int(modified), "default": normalized}

    # -- reads -----------------------------------------------------------

    def list_with_phase(
        self,
        *,
        user_name: Optional[str] = None,
        phase: Any = None,
        include_shared: bool = False,
        team_names: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """List evaluations, optionally scoped by user and/or phase.

        Phase filtering is applied in-process via
        :func:`default_filter_evaluations_by_phase` so legacy rows
        (missing the field) are treated as ``development``.
        """
        query: Dict[str, Any] = {}
        if user_name and include_shared:
            # Own evaluations + those shared with this user or one of their teams.
            clauses: List[Dict[str, Any]] = [
                {"user_name": user_name},
                {"shared_with_users": user_name.strip().lower()},
            ]
            if team_names:
                clauses.append({"shared_with_teams": {"$in": list(team_names)}})
            query["$or"] = clauses
        elif user_name:
            query["user_name"] = user_name
        records = list(self._collection.find(query))
        return default_filter_evaluations_by_phase(records, phase)
