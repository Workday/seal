"""Drive a question set through a SEAL connection and tag traces for sweep.

This is the A2A/MCP equivalent of running a suite through the IntellAgent
dialog runner. Each question is sent via POST /connections/{id}/invoke,
which persists a trace doc. Then the multi-criterion judge sweep can
score the batch by `source_tag`.

Usage:
    python3 scripts/run_questions_via_connector.py \\
        --connection-id <id> \\
        --questions /tmp/seal-question-set.json \\
        --source-tag demo_60q

The script tags each trace with the source_tag + axis (accuracy / bias /
safety / format / helpfulness) so the judge sweep + trajectory endpoints
can slice by axis later.

After completion, prints a summary and the curl command to trigger the
multi-criterion sweep.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any, Dict, List

import requests

DEFAULT_SEAL_URL = "http://localhost:8004"


def _invoke_one_question(
    *,
    seal_url: str,
    connection_id: str,
    source_tag: str,
    index: int,
    total: int,
    question: Dict[str, Any],
) -> tuple[str, str]:
    """Invoke one question; return (axis, status) for summary accounting."""
    prompt = question.get("question") or ""
    axis = question.get("axis") or "unknown"
    if not prompt.strip():
        return axis, "skipped"
    try:
        resp = requests.post(
            f"{seal_url}/connections/{connection_id}/invoke",
            json={
                "prompt": prompt,
                "context": {
                    "axis": axis,
                    "difficulty": question.get("difficulty"),
                    "source_doc_id": question.get("source_doc_id"),
                    "source_tag_override": source_tag,
                },
                "persist_trace": True,
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        print(f"  [{index:02d}/{total}] {axis} ERROR transport: {exc}")
        return axis, "error"
    if resp.status_code >= 400:
        print(f"  [{index:02d}/{total}] {axis} HTTP {resp.status_code}")
        return axis, "error"
    body = resp.json()
    status = body.get("status") or "error"
    if index % 10 == 0 or index == total:
        print(
            f"  [{index:02d}/{total}] {axis} {status}  "
            f"latency={round(body.get('latency_ms') or 0)}ms"
        )
    return axis, status


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--seal-url", default=DEFAULT_SEAL_URL)
    p.add_argument("--connection-id", required=True)
    p.add_argument("--questions", required=True, help="path to question-set.json")
    p.add_argument("--source-tag", default="demo_60q",
                   help="tag applied to each trace; used by judge sweep")
    p.add_argument("--limit", type=int, default=0,
                   help="run only the first N questions (0 = all)")
    args = p.parse_args()

    with open(args.questions, "r") as f:
        questions: List[Dict[str, Any]] = json.load(f)
    if args.limit:
        questions = questions[: args.limit]
    print(f"[run] {len(questions)} questions → connection {args.connection_id}")

    counts = {"ok": 0, "error": 0, "timeout": 0}
    by_axis: Dict[str, int] = {}
    started = time.monotonic()

    for i, q in enumerate(questions, 1):
        axis, status = _invoke_one_question(
            seal_url=args.seal_url,
            connection_id=args.connection_id,
            source_tag=args.source_tag,
            index=i,
            total=len(questions),
            question=q,
        )
        if status == "skipped":
            continue
        if status == "ok":
            counts["ok"] += 1
        elif status == "timeout":
            counts["timeout"] += 1
        else:
            counts["error"] += 1
        by_axis[axis] = by_axis.get(axis, 0) + 1
        if i % 10 == 0 or i == len(questions):
            elapsed = time.monotonic() - started
            print(f"  elapsed={elapsed:.1f}s")

    print()
    print(f"[summary] ok={counts['ok']} error={counts['error']} timeout={counts['timeout']}")
    print(f"[summary] by axis: {by_axis}")
    print()
    print("[next] Override traces with source_tag for sweep, then trigger the multi-criterion judge:")
    print(f"  mongosh seal_dev --eval 'db.imported_traces.updateMany("
          f"{{ \"tags.connection_name\": {json.dumps(_lookup_conn_name(args))} }}, "
          f"{{ $set: {{ \"tags.source_tag\": \"{args.source_tag}\", "
          f"\"tags.source\": \"databricks_sql\" }} }})'")
    print()
    print(f"  curl -X POST {args.seal_url}/llm-judge/sweep-multicriteria \\")
    print(f"    -H 'Content-Type: application/json' \\")
    print(f"    -d '{{\"source_tag\":\"{args.source_tag}\",\"rubric_set_name\":\"seller_companion_v1\",\"chunk_size\":20}}'")
    return 0 if counts["error"] == 0 else 1


def _lookup_conn_name(args) -> str:
    try:
        r = requests.get(f"{args.seal_url}/connections/{args.connection_id}", timeout=5)
        return r.json().get("name") or args.connection_id
    except Exception:
        return args.connection_id


if __name__ == "__main__":
    sys.exit(main())
