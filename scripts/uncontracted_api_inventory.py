#!/usr/bin/env python3
"""Emit the uncontracted-API inventory as markdown.

Categorizes every `@app.<method>(...)` decorator in `app.py` into four buckets:

* **Bucket A — Adjacent to existing v1 groups.** Paths whose first segment
  matches a v1 group (`/traces`, `/evaluation`, `/llm-judge`, `/monitoring`,
  `/redteam`, `/simulation`, `/agent-definitions`, `/trace-imports`).
  Candidates for v1 promotion when a UI consumer ships.
* **Bucket B — Internal / UI-coupled subsystems.** `/admin`, `/tenant`,
  `/reviews`, `/knowledge-graph`, `/agent-sessions`. Bound to UI lifecycle;
  not contract candidates.
* **Bucket C — Other subsystems not yet in v1.** Stage-taggable surfaces that
  could join v1 in a future ADR-028 phase (`/quality`, `/coverage`,
  `/agent-eval`, …).
* **Bucket D — Pre-contract root-path endpoints.** The FastAPI SPA
  catch-all (`/` and `/{full_path:path}` — must stay; they serve
  the React bundle) plus a handful of pre-contract API endpoints
  (the ground-truth data-prep flow: `/get_collection`,
  `/upload_collection`, `/bulk_upload`, `/qna_generation`,
  `/get_job_run_staus`, `/get_question_groundtruth`). These
  API endpoints still carry live UI traffic; they are not shims
  to delete — they are candidates for a future ground-truth v1
  namespace promotion when a successor ADR scopes that subsystem.

Regenerate `docs/research/uncontracted-api-inventory.md` with:

    python3 scripts/uncontracted_api_inventory.py > docs/research/uncontracted-api-inventory.md
"""
from __future__ import annotations

import importlib.util
import re
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

DECORATOR = re.compile(
    r'@app\.(?P<method>get|post|put|delete|patch)\(\s*["\'](?P<path>[^"\']+)["\']'
)

ADJACENT_TO_V1 = {
    "traces", "evaluation", "llm-judge", "monitoring",
    "redteam", "simulation", "agent-definitions", "trace-imports",
    "suite", "quality", "coverage", "groundtruth", "groundtruth_generation",
    "models", "agent-eval", "corpus", "extraction", "topics",
}
INTERNAL_SUBSYS = {"admin", "tenant", "reviews", "knowledge-graph", "agent-sessions"}
LEGACY_PATHS = {
    "/", "/bulk_upload", "/qna_generation", "/get_collection",
    "/get_job_run_staus", "/upload_collection", "/get_question_groundtruth",
}


def _load_guard():
    spec = importlib.util.spec_from_file_location(
        "guard", REPO / "scripts" / "check_automation_contract.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _first_segment(path: str) -> str:
    stripped = path.strip("/")
    return stripped.split("/")[0] if stripped else ""


def _collect_decorators() -> list[tuple[str, str]]:
    out = set()
    for line in (REPO / "app.py").read_text().splitlines():
        m = DECORATOR.search(line)
        if m:
            out.add((m.group("method").upper(), m.group("path")))
    return sorted(out)


def _table(rows: list[tuple[str, str]]) -> list[str]:
    out = ["| Method | Path |", "|---|---|"]
    for method, path in sorted(rows):
        out.append(f"| `{method}` | `{path}` |")
    return out


def main() -> None:
    guard = _load_guard()
    all_eps = _collect_decorators()
    v1 = set(guard.extract_contract_paths_from_source(REPO / "app.py"))
    uncontracted = [ep for ep in all_eps if ep not in v1]

    adjacent: dict[str, list[tuple[str, str]]] = defaultdict(list)
    internal: dict[str, list[tuple[str, str]]] = defaultdict(list)
    other: dict[str, list[tuple[str, str]]] = defaultdict(list)
    legacy: list[tuple[str, str]] = []

    for method, path in uncontracted:
        if "{full_path" in path or path in LEGACY_PATHS:
            legacy.append((method, path))
            continue
        seg = _first_segment(path)
        if seg in ADJACENT_TO_V1:
            adjacent[seg].append((method, path))
        elif seg in INTERNAL_SUBSYS:
            internal[seg].append((method, path))
        else:
            other[seg].append((method, path))

    lines: list[str] = [
        "# Uncontracted API Inventory",
        "",
        "**Companion to:** `docs/automation-contract.md` · **Purpose:** "
        "snapshot of every backend endpoint NOT tagged `@contract(\"v1\")`.",
        "",
        "This document exists because the user's production-readiness review "
        "asked to *\"map all the exposed UI screens and unexposed APIs\"*. "
        f"The v1 automation contract covers the stable subset ({len(v1)} "
        "endpoints). This inventory covers the remaining surface so PR "
        "reviewers and future ADR authors can see at a glance which "
        "endpoints might deserve v1 promotion, which are intentionally "
        "internal, and which pre-contract root-path endpoints are "
        "awaiting a successor-ADR namespace decision.",
        "",
        "**Regenerate with:** `python3 scripts/uncontracted_api_inventory.py "
        "> docs/research/uncontracted-api-inventory.md`",
        "",
        "## Headline numbers",
        "",
        f"- Total `@app.<method>` decorators: **{len(all_eps)}**",
        f"- v1-tracked (stable contract): **{len(v1)}**",
        f"- Uncontracted: **{len(uncontracted)}** "
        f"({len(uncontracted) * 100 // max(len(all_eps), 1)}%)",
        "",
        "Breakdown of the uncontracted surface:",
        "",
        f"- Bucket A (adjacent to v1 groups, promotion candidates): "
        f"**{sum(len(v) for v in adjacent.values())}**",
        f"- Bucket B (internal / UI-coupled subsystems): "
        f"**{sum(len(v) for v in internal.values())}**",
        f"- Bucket C (other subsystems, stage-taggable): "
        f"**{sum(len(v) for v in other.values())}**",
        f"- Bucket D (pre-contract root-path endpoints — SPA catch-all "
        f"+ ground-truth shims awaiting namespace): **{len(legacy)}**",
        "",
        "## Bucket A — Adjacent to existing v1 groups",
        "",
        "These endpoints live under a path prefix that already has v1 "
        "coverage. Each one is a legitimate v1-promotion candidate IF a UI "
        "consumer ships that depends on its shape staying stable. Per "
        "ADR-028 Phase 3 iters 88–91 precedent, the promotion pattern is: "
        "ship the UI, then add the `@contract(\"v1\", stages=\"…\")` "
        "marker + automation-contract row in the same PR.",
        "",
    ]

    for prefix in sorted(adjacent):
        group = adjacent[prefix]
        lines.append(f"### `/{prefix}` — {len(group)} uncontracted")
        lines.append("")
        lines.extend(_table(group))
        lines.append("")

    lines += [
        "## Bucket B — Internal / UI-coupled subsystems",
        "",
        "Tenancy, admin, review workflow, session annotation, knowledge-"
        "graph editing. These are bound to the UI's interactive lifecycle "
        "— they have no use case as a frozen automation target. Governed "
        "by ADR-013 (tenant/auth) rather than the automation contract.",
        "",
    ]
    for prefix in sorted(internal):
        group = internal[prefix]
        lines.append(f"### `/{prefix}` — {len(group)} endpoints")
        lines.append("")
        lines.extend(_table(group))
        lines.append("")

    lines += [
        "## Bucket C — Other subsystems not yet in v1",
        "",
        "These subsystems are not adjacent to any v1 group yet are not "
        "purely UI-coupled. Each represents a future-contract opportunity: "
        "when a developer use case materializes (CI gate, scheduled "
        "consumer, operator runbook), the relevant endpoints here should "
        "be stage-tagged and promoted via a successor ADR to 028.",
        "",
    ]
    for prefix in sorted(other):
        group = other[prefix]
        lines.append(f"### `/{prefix}` — {len(group)} endpoints")
        lines.append("")
        lines.extend(_table(group))
        lines.append("")

    lines += [
        "## Bucket D — Pre-contract root-path endpoints",
        "",
        "Two of these entries are the FastAPI SPA catch-all (`GET /` "
        "and `GET /{full_path:path}`) — they serve the React bundle "
        "and **must stay**. The remaining entries are pre-contract "
        "API endpoints from the ground-truth data-prep flow "
        "(collection upload, bulk upload, Q&A generation, job-status "
        "polling) that still carry live UI traffic — grep confirms "
        "`DatastoreSlice`, `TraceSlice`, and `ExcelsheetSlice` still "
        "bind to them. They are **not removable shims**; they are "
        "candidates for a future ground-truth v1 namespace (e.g. "
        "`/ground-truth/collections/…`) when a successor ADR scopes "
        "that subsystem. Until then, they stay uncontracted.",
        "",
    ]
    lines.extend(_table(legacy))
    lines.append("")

    lines += [
        "## How this maps to ADR-029 stages",
        "",
        "For a Bucket A or Bucket C candidate to join the v1 contract, it "
        "must declare one of the ADR-029 stages at promotion time:",
        "",
        "- **BUILD** — capture what an agent is (import/baseline creation)",
        "- **VALIDATE** — prove the agent passes gates (scoring, regression)",
        "- **DEPLOY** — promote evaluation lifecycle state",
        "- **MONITOR** — drift / red-team / alert coverage in production",
        "- **stage-free** — read-only rollup any stage can consume",
        "",
        "The CI guard (`scripts/check_automation_contract.py`) rejects "
        "any new v1 marker that omits this tag.",
        "",
        "## Related",
        "",
        "- `docs/automation-contract.md` — the 36 v1-stable endpoints",
        "- `docs/adr/ADR-028-developer-workspace-consolidation.md` — phase-"
        "by-phase promotion record",
        "- `docs/adr/ADR-029-agent-automation-lifecycle.md` — stage taxonomy",
        "- `scripts/check_automation_contract.py` — CI guard",
        "- `scripts/uncontracted_api_inventory.py` — generator for this doc",
        "",
    ]

    print("\n".join(lines))


if __name__ == "__main__":
    main()
