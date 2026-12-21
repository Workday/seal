#!/usr/bin/env python3
"""Retire the pre-iter-189 GTM dev baselines (task #240).

The 50-trace and 35-trace dev imports anchored the 2026-04-24
project_gtm_agent_health.md memo with N=50 cherry-picked samples that
overstated pass rate by ~30-100x once iter-187/188/189 measured the
real distribution at random N=1500-3000. Keeping them in Mongo +
visible in the Judge UI is actively misleading; the only honest move
is to retire them once the prod-trajectory data is in hand (which it
now is — iter-189 + iter-190).

Targets:
  imported_traces:
    - imp-20260416133341  (50 traces, "gtm-baseline")
    - imp-20260427184228  (35 traces, "gtm-baseline-refresh")
  llm_judge_results:
    - judge-2782e4d5a6  (baseline judge run)
    - judge-abc3142c05  (refresh judge run)
  scenarios (50 GTM scenarios converted from baseline traces):
    - filtered by created_from_import in the above two import_ids

Behaviour:
  --dry-run   (default) prints counts, makes no changes
  --confirm   actually deletes
  --keep-traces / --keep-judges / --keep-scenarios  selective
"""
from __future__ import annotations

import argparse
import sys
from pymongo import MongoClient

DEV_BASELINE_IMPORT_IDS = [
    "imp-20260416133341",
    "imp-20260427184228",
]
DEV_BASELINE_JUDGE_RUN_IDS = [
    "judge-2782e4d5a6",
    "judge-abc3142c05",
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mongo-uri", default="mongodb://localhost:27017")
    parser.add_argument("--db", default="seal_dev")
    parser.add_argument("--confirm", action="store_true",
                        help="Actually delete (default is dry-run).")
    parser.add_argument("--keep-traces", action="store_true",
                        help="Don't delete the imported_traces docs.")
    parser.add_argument("--keep-judges", action="store_true",
                        help="Don't delete the llm_judge_results docs.")
    parser.add_argument("--keep-scenarios", action="store_true",
                        help="Don't delete the scenarios docs.")
    args = parser.parse_args()

    client = MongoClient(args.mongo_uri)
    db = client[args.db]

    # 1. Pre-flight counts
    traces_q = {"import_id": {"$in": DEV_BASELINE_IMPORT_IDS}}
    judges_q = {"run_id": {"$in": DEV_BASELINE_JUDGE_RUN_IDS}}
    scenarios_q = {"created_from_import": {"$in": DEV_BASELINE_IMPORT_IDS}}

    n_traces = db.imported_traces.count_documents(traces_q)
    n_judges = db.llm_judge_results.count_documents(judges_q)
    n_scenarios = 0
    if "scenarios" in db.list_collection_names():
        n_scenarios = db.scenarios.count_documents(scenarios_q)

    print(f"=== Dev-baseline cleanup target counts ===")
    print(f"  imported_traces:    {n_traces:>5d}  (import_ids: {DEV_BASELINE_IMPORT_IDS})")
    print(f"  llm_judge_results:  {n_judges:>5d}  (run_ids:    {DEV_BASELINE_JUDGE_RUN_IDS})")
    print(f"  scenarios:          {n_scenarios:>5d}  (created_from_import in baselines)")
    print()

    if not args.confirm:
        print("DRY-RUN — pass --confirm to actually delete.")
        return

    # 2. Delete (selectively)
    print("=== Deleting ===")
    if not args.keep_traces:
        r = db.imported_traces.delete_many(traces_q)
        print(f"  imported_traces:    {r.deleted_count} deleted")
    if not args.keep_judges:
        r = db.llm_judge_results.delete_many(judges_q)
        print(f"  llm_judge_results:  {r.deleted_count} deleted")
    if not args.keep_scenarios and "scenarios" in db.list_collection_names():
        r = db.scenarios.delete_many(scenarios_q)
        print(f"  scenarios:          {r.deleted_count} deleted")

    print()
    print("=== Verification ===")
    print(f"  remaining baseline traces:   {db.imported_traces.count_documents(traces_q)}")
    print(f"  remaining baseline judges:   {db.llm_judge_results.count_documents(judges_q)}")
    if "scenarios" in db.list_collection_names():
        print(f"  remaining baseline scenarios:{db.scenarios.count_documents(scenarios_q)}")
    print("  Run gh user message:")
    print("    Update project memory project_gtm_agent_health.md to point")
    print("    at iter-189/190 prod-trajectory numbers as the new anchor.")


if __name__ == "__main__":
    main()
    sys.exit(0)
