"""Unified schedules service — iter-191.7.

Consolidates the three legacy scheduling stores into a single
`schedules` Mongo collection while keeping the legacy stores in sync
(no breaking change to the existing /evaluation/add_schedule,
/suite/add_schedule, /redteam/schedules endpoints).

Why
---
Before this iter, scheduling lived in three places:
  - eval_collection.{schedule, timezone, is_schedule_active}
  - suite_collection.{schedule, timezone, is_schedule_active}
  - redteam_schedules_collection (its own collection with cron + active)

The APScheduler refresh loop (`refresh_schedules_loop` in app.py)
queried each of these separately. Conflict-detection lived in a
separate `schedule_service.py`. There was no single audit trail and
no way to ask "show me all active schedules across the platform."

This module introduces a unified `schedules` collection with the
discriminator `doc_type`. Existing endpoints can mirror writes here
via `upsert_from_legacy()`. The refresh loop reads only from this
collection. Migration of pre-existing schedules is handled via
`migrate_existing()`, which can be run idempotently on startup.

Document shape
--------------
{
  "schedule_id": str,              # primary key (UUID for redteam,
                                   # str(_id) for eval/suite to match
                                   # APScheduler job identifiers)
  "doc_type": "eval" | "suite" | "redteam",
  "doc_id": str,                   # legacy doc identifier (Mongo _id
                                   # for eval/suite; schedule_id for
                                   # redteam — kept for join queries)
  "user_name": str,
  "cron": str,                     # 5- or 6-field cron
  "timezone": str,
  "is_active": bool,
  "name": str | None,              # display name (eval name etc.)
  "created_at": datetime,
  "updated_at": datetime,
  "metadata": dict                 # legacy fields for round-trip
}
"""
from __future__ import annotations

from core.time_utils import utc_now
from typing import Any, Optional

from core.mongo_db import MongoDB
from core import config

SCHEDULES_COLLECTION = "schedules"

DOC_TYPES = ("eval", "suite", "redteam")


class UnifiedScheduleService:
    """Mirror-and-read facade over the legacy 3-collection layout."""

    def __init__(self, db: Optional[MongoDB] = None):
        self.db = db or MongoDB()
        self.col = self.db.get_collection(SCHEDULES_COLLECTION)

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def list_active(self) -> list[dict]:
        """Return all active schedules across all doc_types — single
        query the refresh loop iterates."""
        return list(self.col.find({"is_active": True}))

    def list_by_type(self, doc_type: str, active_only: bool = True) -> list[dict]:
        if doc_type not in DOC_TYPES:
            raise ValueError(f"unknown doc_type {doc_type!r}; expected one of {DOC_TYPES}")
        q: dict[str, Any] = {"doc_type": doc_type}
        if active_only:
            q["is_active"] = True
        return list(self.col.find(q))

    def get_by_schedule_id(self, schedule_id: str) -> Optional[dict]:
        return self.col.find_one({"schedule_id": schedule_id})

    # ------------------------------------------------------------------
    # Write — mirror from legacy endpoints
    # ------------------------------------------------------------------

    def upsert_from_legacy(
        self,
        doc_type: str,
        doc_id: str,
        cron: Optional[str],
        timezone: Optional[str],
        is_active: bool,
        user_name: Optional[str] = None,
        name: Optional[str] = None,
        schedule_id: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> dict:
        """Idempotent upsert keyed by (doc_type, doc_id). Called from
        the legacy endpoints (PUT /evaluation/add_schedule etc.) so the
        unified collection stays in sync without touching existing
        client integrations."""
        if doc_type not in DOC_TYPES:
            raise ValueError(f"unknown doc_type {doc_type!r}")
        sched_id = schedule_id or doc_id
        now = utc_now()
        doc = {
            "schedule_id": sched_id,
            "doc_type": doc_type,
            "doc_id": doc_id,
            "user_name": user_name,
            "cron": cron,
            "timezone": timezone,
            "is_active": bool(is_active),
            "name": name,
            "metadata": metadata or {},
            "updated_at": now,
        }
        existing = self.col.find_one({"schedule_id": sched_id, "doc_type": doc_type})
        if existing:
            self.col.update_one(
                {"_id": existing["_id"]},
                {"$set": doc},
            )
            return {**existing, **doc}
        doc["created_at"] = now
        self.col.insert_one(doc)
        return doc

    def deactivate(self, schedule_id: str, doc_type: Optional[str] = None) -> int:
        q: dict[str, Any] = {"schedule_id": schedule_id}
        if doc_type:
            q["doc_type"] = doc_type
        res = self.col.update_one(q, {"$set": {"is_active": False, "updated_at": utc_now()}})
        return res.modified_count

    def delete(self, schedule_id: str, doc_type: Optional[str] = None) -> int:
        q: dict[str, Any] = {"schedule_id": schedule_id}
        if doc_type:
            q["doc_type"] = doc_type
        res = self.col.delete_one(q)
        return res.deleted_count

    # ------------------------------------------------------------------
    # One-shot migration from legacy stores
    # ------------------------------------------------------------------

    def migrate_existing(self) -> dict[str, int]:
        """Idempotently copy schedules from the 3 legacy stores into the
        unified collection. Safe to run on every startup — existing
        rows are upserted by (doc_type, doc_id) key."""
        eval_col = self.db.get_collection(config.evaluation_collection)
        suite_col = self.db.get_collection(config.suite_collection)
        try:
            from services.red_team_service import REDTEAM_SCHEDULES_COLLECTION
            redteam_col = self.db.get_collection(REDTEAM_SCHEDULES_COLLECTION)
        except Exception:
            redteam_col = None

        n_eval = 0
        for d in eval_col.find({"$or": [{"is_schedule_active": True}, {"schedule": {"$ne": None}}]}):
            self.upsert_from_legacy(
                doc_type="eval",
                doc_id=str(d["_id"]),
                cron=d.get("schedule"),
                timezone=d.get("timezone"),
                is_active=bool(d.get("is_schedule_active")),
                user_name=d.get("user_name"),
                name=d.get("evaluation_name"),
                metadata={"legacy_collection": config.evaluation_collection},
            )
            n_eval += 1

        n_suite = 0
        for d in suite_col.find({"$or": [{"is_schedule_active": True}, {"schedule": {"$ne": None}}]}):
            self.upsert_from_legacy(
                doc_type="suite",
                doc_id=str(d["_id"]),
                cron=d.get("schedule"),
                timezone=d.get("timezone"),
                is_active=bool(d.get("is_schedule_active")),
                user_name=d.get("user_name"),
                name=d.get("suite_name"),
                metadata={"legacy_collection": config.suite_collection},
            )
            n_suite += 1

        n_rt = 0
        if redteam_col is not None:
            for d in redteam_col.find({}):
                sched_id = d.get("schedule_id") or str(d["_id"])
                self.upsert_from_legacy(
                    doc_type="redteam",
                    doc_id=sched_id,
                    cron=d.get("cron"),
                    timezone=d.get("timezone"),
                    is_active=bool(d.get("is_schedule_active")),
                    user_name=d.get("user_name"),
                    name=d.get("name"),
                    schedule_id=sched_id,
                    metadata={"legacy_collection": REDTEAM_SCHEDULES_COLLECTION},
                )
                n_rt += 1

        return {"eval": n_eval, "suite": n_suite, "redteam": n_rt, "total": n_eval + n_suite + n_rt}
