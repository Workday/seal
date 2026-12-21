#!/usr/bin/env python3
"""Backfill collection_id onto pre-existing trace + judge data.

The two-level dataset model (Collection → Dataset) adds a `collection_id`
"folder" field to imported_traces and llm_judge_results. Imports/sweeps
written before that change have no collection_id. This backfill sets
`collection_id = source_tag` on both collections so existing datasets keep
grouping under the new model — and, because collection_id defaults to
source_tag everywhere in the code, this is a no-op semantically, just makes
the field explicit for querying.

Idempotent: every update is guarded by {"collection_id": {"$exists": False}},
so re-runs modify 0 docs. Also registers an input_documents marker per
trace collection so it appears in the Collections screen.

Behaviour:
  --dry-run  (default) prints what would change, makes no writes
  --confirm  actually writes
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

from pymongo import MongoClient

FIELD_TAGS_SOURCE_TAG = "tags.source_tag"
MONGO_EXISTS = "$exists"


def _count_missing_collection_id(collection, tag_field: str, source_tag: str) -> int:
    return collection.count_documents({
        tag_field: source_tag,
        "collection_id": {MONGO_EXISTS: False},
    })


def _plan_backfill_rows(collection, tag_field: str, distinct_tags: list) -> list:
    plan = []
    for st in sorted(distinct_tags):
        n = _count_missing_collection_id(collection, tag_field, st)
        if n:
            plan.append((st, n))
            print(f"  {st:35} {n:5d} traces missing collection_id")
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mongo-uri", default="mongodb://localhost:27017")
    parser.add_argument("--db", default="seal_dev")
    parser.add_argument("--confirm", action="store_true",
                        help="Actually write (default is dry-run).")
    parser.add_argument("--no-markers", action="store_true",
                        help="Skip registering input_documents collection markers.")
    parser.add_argument("--user", default="1",
                        help="user_name to stamp on collection markers so "
                             "/get_collection lists them (default '1' = app "
                             "DEFAULT_USER_ID). Existing markers keep this value.")
    args = parser.parse_args()

    client = MongoClient(args.mongo_uri)
    db = client[args.db]

    traces = db.imported_traces
    judges = db.llm_judge_results
    docs = db.input_documents

    # --- 1. imported_traces: collection_id = tags.source_tag ---------
    trace_tags = [t for t in traces.distinct(FIELD_TAGS_SOURCE_TAG) if t]
    print("=== imported_traces backfill (collection_id = source_tag) ===")
    trace_plan = _plan_backfill_rows(traces, FIELD_TAGS_SOURCE_TAG, trace_tags)
    if not trace_plan:
        print("  (nothing to backfill)")

    # --- 2. llm_judge_results: collection_id = source_tag ------------
    judge_tags = [t for t in judges.distinct("source_tag") if t]
    print("=== llm_judge_results backfill (collection_id = source_tag) ===")
    judge_plan = _plan_backfill_rows(judges, "source_tag", judge_tags)
    if not judge_plan:
        print("  (nothing to backfill)")

    if not args.confirm:
        print("\n[dry-run] no changes written. Re-run with --confirm to apply.")
        return

    # --- apply -------------------------------------------------------
    t_mod = j_mod = 0
    for st, _ in trace_plan:
        r = traces.update_many(
            {FIELD_TAGS_SOURCE_TAG: st, "collection_id": {MONGO_EXISTS: False}},
            {"$set": {"collection_id": st, "tags.collection_id": st}},
        )
        t_mod += r.modified_count
    for st, _ in judge_plan:
        r = judges.update_many(
            {"source_tag": st, "collection_id": {MONGO_EXISTS: False}},
            {"$set": {"collection_id": st}},
        )
        j_mod += r.modified_count

    # --- 3. register a Collections marker per trace collection -------
    # Coerce a numeric --user to int so it matches how DEFAULT_USER_ID (1)
    # is stored on existing markers; /get_collection filters by user_name.
    marker_user = int(args.user) if str(args.user).isdigit() else args.user
    m_mod = 0
    if not args.no_markers:
        for st in sorted(trace_tags):
            import_id = f"backfill:{st}"
            marker_id = f"trace:{import_id}"
            r = docs.update_one(
                {"collection_id": st, "file_id": marker_id},
                {"$set": {
                    "collection_id": st,
                    "file_id": marker_id,
                    "file_name": f"{st} (traces)",
                    "folder_name": marker_id,
                    "source": "trace_import",
                    "source_tag": st,
                    "user_name": marker_user,
                    "file_timestamp": datetime.utcnow().isoformat(),
                }},
                upsert=True,
            )
            if r.upserted_id or r.modified_count:
                m_mod += 1

    print(f"\n[confirm] imported_traces modified: {t_mod}")
    print(f"[confirm] llm_judge_results modified: {j_mod}")
    print(f"[confirm] collection markers upserted/updated: {m_mod}")


if __name__ == "__main__":
    main()
    sys.exit(0)
