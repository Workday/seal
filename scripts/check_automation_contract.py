#!/usr/bin/env python3
"""Guard: the v1 endpoint set declared in app.py (via `# @contract("v1")`
markers) must match the v1 endpoint tables in docs/automation-contract.md,
every marker must declare at least one ADR-029 lifecycle stage tag, and
every v1 endpoint's function signature must match the frozen baseline in
scripts/contract_signatures.json.

ADR-028 Phase 2 established the path-match guard.
ADR-029 §Governance rule 1 extends it: every v1 endpoint must declare a
lifecycle stage (BUILD / VALIDATE / DEPLOY / MONITOR), or the literal
`stage-free` for cross-stage optimization rollups.
ADR-028 Phase 3 iter 172 extends it further: every v1 endpoint's function
signature is frozen against scripts/contract_signatures.json — parameter
renames, type changes, or the addition / removal of a required param fails
the guard, closing the "additive-only within v1" promise that previously
relied on manual review.

Marker grammar:
    # @contract("v1", stages="BUILD")
    # @contract("v1", stages="VALIDATE,MONITOR")   # multi-stage allowed
    # @contract("v1", stages="stage-free")         # reporting / read-only

Usage:
    python3 scripts/check_automation_contract.py
    python3 scripts/check_automation_contract.py --app app.py --doc docs/automation-contract.md
    python3 scripts/check_automation_contract.py --generate-baseline   # refresh snapshot
    python3 scripts/check_automation_contract.py --skip-shape-drift    # legacy mode
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

# stages="..." kwarg is optional at the regex level so that markers missing
# the tag are captured (and then reported) rather than silently skipped.
CONTRACT_MARKER = re.compile(
    r'#\s*@contract\(\s*"v1"(?:\s*,\s*stages\s*=\s*"(?P<stages>[^"]*)")?\s*\)'
)
DECORATOR = re.compile(
    r'@app\.(?P<method>get|post|put|delete|patch)\(\s*["\'](?P<path>[^"\']+)["\']'
)
DOC_ROW = re.compile(
    r'^\|\s*`(?P<method>GET|POST|PUT|DELETE|PATCH)`\s*\|\s*`(?P<path>/[^`]*)`'
)

VALID_STAGES = {"BUILD", "VALIDATE", "DEPLOY", "MONITOR", "stage-free"}

# ADR-028 Phase 3 iter 176 — minimum number of v1 endpoints that must declare
# an explicit `response_model=` kwarg on their `@app.<method>(…)` decorator.
# Floor is bumped in lockstep with batch-remediation iters that add Pydantic
# response models to un-annotated handler namespaces; decreasing it would
# require an ADR note explaining the regression. The iter-175 baseline was
# 2/229 (the pair `GET /evaluation/get_connections` and
# `GET /evaluation/get_target_system`, both `response_model=List[str]`),
# and iter 176 froze that as the floor so accidental removal of the
# kwarg from either endpoint fails CI directly — a more specific signal
# than iter-173's "opaque shape drift against a synthetic anonymous model".
# Iter 177 bumped the floor 2→4 by typing the two `/llm-judge/*` DELETE ack
# handlers with `LLMJudgeTemplateDeletedResponse` and
# `LLMJudgePromptVersionDeletedResponse` — Category A (handler-local dict
# literal) remediation. Category B (service-owned return shapes) deferred
# to later iters because reading the service-layer return shapes is more
# invasive than fits a single self-paced iter.
# Iter 179 bumped the floor 4→7 by typing 3 `/redteam/*` handlers —
# `GET /redteam/strategies` (RedTeamStrategiesResponse wrapping
# List[RedTeamAttackStrategy]) and both `DELETE /redteam/scans/{id}` +
# `DELETE /redteam/schedules/{id}` (shared RedTeamDeletedCountResponse for
# the `{"deleted": int}` service-layer ack). This is the second remediation
# iter under the iter-176 ratchet and begins the `/redteam/*` namespace
# closeout forward-looked by iter 177.
# Iter 180 bumped the floor 7→9 after pivoting from wave 2 of the
# `/redteam/*` closeout (list_scans / list_schedules surfaced ~15
# variable-optional schedule fields + a redacted target_connection dict,
# more complex than iter 179's forward-look estimated). Per that
# forward-look's own option-(3) fallback, typed two cross-namespace
# DELETE acks instead: `DELETE /evaluation/conversations/{id}` reuses
# the renamed `DeletedCountResponse` (was `RedTeamDeletedCountResponse`
# — the shape is now shared by three services, so the namespace prefix
# became misleading), and `DELETE /agent-definitions/{id}` got a
# dedicated `AgentDefinitionDeleteResponse` for its polymorphic
# {"status": "deleted"} | {"error": "..."} ack (both branches return
# HTTP 200 today; changing the miss path to 404 would appropriately
# break this baseline in a separate review).
# Iter 181 bumped the floor 9→12 continuing the cross-namespace DELETE-ack
# wave per iter 180's option-(1) forward-look. Three `/simulation/*`
# DELETE handlers typed: `DELETE /simulation/regression/baseline/{id}`
# (`RegressionService.delete_baseline` has the same polymorphic
# HTTP-200 shape as `delete_agent_definition`, so
# `AgentDefinitionDeleteResponse` was renamed `StatusOrErrorResponse`
# and reused for both — shape-named per the iter-179 one-class-per-shape
# rule now that two handlers share the ack). `DELETE /simulation/scenarios/{id}`
# and `DELETE /simulation/preference/session/{id}` got a new
# `DeletedStatusResponse(status: str)` — tighter than
# `StatusOrErrorResponse` because both handlers raise
# HTTPException(404) on miss, so the 200 branch is guaranteed to be
# the single-field status shape (required, not Optional). The two
# shared-ack classes were moved to an early module location (~line 3445)
# to sidestep the iter-180 decorator-ordering gotcha (handler at
# 4445 < iter-180 placement at 4517 would have re-raised NameError).
# Iter 182 bumped the floor 12→16, opening the PUT-ack subtype. Four
# `@app.put(...)` handlers typed: `PUT /groundtruth_generation/update_question`
# got a new `BulkUpdateAckResponse` (local, not shared — the
# {message, modified_count, errors[]} shape is specific to this one
# handler's per-item error-collection pattern). `PUT /evaluation/add_schedule`
# and `PUT /suite/add_schedule` reuse the renamed
# `StatusAckResponse` (iter-181's `DeletedStatusResponse` was
# renamed to drop the DELETE-only connotation — both PUTs return
# `{"status": "schedule is updated successfully"}` with miss-raises-404,
# matching the existing iter-181 scenario / preference-session DELETEs).
# `PUT /models/{model_name}/{version}/deprecate` got a new
# `ModelDeprecateResponse(status, model?)` — structurally distinct
# from `StatusOrErrorResponse` because both branches carry a `status`
# field (the miss branch is `{"status": "not_found"}`, not `{"error": ...}`).
# Skipped intentionally this iter: `PUT /llm-judge/templates/{id}` and
# `PUT /llm-judge/prompt-versions/{id}` return full document shapes
# (name/description/criterion/rubric/_id/timestamps) that belong with
# the llm-judge subsystem closeout, and `PUT /redteam/schedules` has
# the same ~15-field + nested-target_connection complexity that
# iter-180 pivoted away from. The rename `DeletedStatusResponse` →
# `StatusAckResponse` is the 4th consecutive proof that
# `strip_noise(title)` in dump_openapi.py keeps class-name edits
# zero-baseline-drift (iter 180 RedTeamDeletedCountResponse,
# iter 180 AgentDefinitionDeleteResponse, iter 181 none this iter,
# iter 182 DeletedStatusResponse).
# Iter 183 did NOT type any new handlers — floor stays at 16. The iter
# pivoted from further typing to remediating a CI-env drift source that
# the iter-177→182 local runs (FastAPI 0.116.2 on Python 3.10.14) never
# surfaced: a fresh Python 3.11 venv + `pip install -r requirements.txt`
# CI-env proxy (mimicking the `actions/setup-python@v5 python-version:
# "3.11"` + `pip install -r requirements.txt` workflow steps verbatim)
# installed FastAPI 0.136.1 and surfaced an openapi-drift failure on
# `POST /extraction/process`: the multipart/form-data file-upload schema
# emits `contentMediaType: application/octet-stream` in 0.13x but
# `format: binary` in 0.11x — both are framework-emitted synonyms for
# "this is a binary-blob upload" (JSON-Schema-2020-12 vs OpenAPI-3.0
# conventions), carrying zero contract information beyond that. Iter
# 183 extends `dump_openapi.py::strip_noise` to absorb both forms of
# the binary-marker: `contentMediaType` joins the NOISE_KEYS set, and
# `format` is dropped specifically when its value is "binary" (general
# `format` values like `date-time`, `uuid`, `int64` are preserved
# because those DO carry contract information). The baseline was
# regenerated under the py3.11/fastapi-0.136.1 env (a one-line `-1`
# diff — only the stripped `format: binary` entry disappeared),
# guaranteeing the baseline now represents what CI will see regardless
# of where the FastAPI `>=0.100.0` pin resolves. Five local verification
# paths all green: py3.11 openapi-drift, py3.10 openapi-drift, fast-path
# (stdlib), signature baseline, endpoint-set delta. The Actions-enable
# blocker remains — iter-183 discovered the repo-level `{"enabled": false}`
# is a *manifestation* of an organization-level Actions disablement
# policy (PUT /repos/.../actions/permissions returns HTTP 409 "GitHub
# Actions is disabled on this repository by the organization"), not a
# separately-settable toggle, so enablement requires an organization
# admin action outside this token's scope (the token owner has
# repo+workflow+read:org, lacks admin:org to even view org policy).
RESPONSE_MODEL_FLOOR = 16


def _parse_stages(raw: str | None) -> frozenset[str]:
    """Split the comma-separated stages= value into a normalized set.

    Empty / missing tag returns an empty set; the caller decides whether
    that is an error.
    """
    if not raw:
        return frozenset()
    return frozenset(piece.strip() for piece in raw.split(",") if piece.strip())


def extract_contract_paths_from_source(app_py: Path) -> set[tuple[str, str]]:
    """Backwards-compatible path-only extractor (ADR-028 Phase 2)."""
    return {key for key in extract_stage_map_from_source(app_py).keys()}


def extract_stage_map_from_source(
    app_py: Path,
) -> dict[tuple[str, str], frozenset[str]]:
    """Return {(METHOD, path): {stages}} for every @contract("v1") marker.

    An empty stage-set means the marker exists but has no stages= kwarg —
    that is surfaced by validate_stages() as a governance failure.
    """
    lines = app_py.read_text().splitlines()
    found: dict[tuple[str, str], frozenset[str]] = {}
    for idx, line in enumerate(lines):
        m = CONTRACT_MARKER.search(line)
        if not m:
            continue
        stages = _parse_stages(m.group("stages"))
        # Look at the next few lines for the decorator.
        for look in range(idx + 1, min(idx + 5, len(lines))):
            dm = DECORATOR.search(lines[look])
            if dm:
                key = (dm.group("method").upper(), dm.group("path"))
                # If a path is marked twice, union stages (additive).
                found[key] = found.get(key, frozenset()) | stages
                break
        else:
            raise SystemExit(
                f"{app_py}:{idx + 1}: @contract marker has no @app.<method>() "
                "decorator on the next few lines"
            )
    return found


def extract_contract_paths_from_doc(md: Path) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for line in md.read_text().splitlines():
        m = DOC_ROW.match(line)
        if m:
            found.add((m.group("method").upper(), m.group("path")))
    return found


_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "DELETE", "PATCH"})


def _endpoint_key_from_decorator(dec: ast.Call) -> tuple[str, str] | None:
    func = dec.func
    if not isinstance(func, ast.Attribute):
        return None
    method = func.attr.upper()
    if method not in _HTTP_METHODS:
        return None
    if not dec.args or not isinstance(dec.args[0], ast.Constant):
        return None
    path = dec.args[0].value
    if not isinstance(path, str):
        return None
    return (method, path)


def _iter_v1_endpoint_handlers(
    tree: ast.AST, v1_keys: set[tuple[str, str]],
):
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not isinstance(dec, ast.Call):
                continue
            key = _endpoint_key_from_decorator(dec)
            if key is None or key not in v1_keys:
                continue
            yield node, dec, key


def extract_endpoint_signatures(app_py: Path) -> dict[tuple[str, str], str]:
    """Return {(METHOD, path): signature_text} for every v1-contracted endpoint.

    Signature text is the `ast.unparse(node.args)` output for the function
    immediately decorated by `@app.<method>("<path>")`, normalized by the
    ast module — whitespace-stable, import-order-independent. Only endpoints
    whose decorator line is preceded (within 5 lines) by a `# @contract("v1")`
    marker are included, mirroring extract_stage_map_from_source()'s scope.

    Shape-drift examples this function catches:
      • param rename:  (x: int) -> (y: int)                — hash differs
      • type change:   (x: int) -> (x: str)                 — hash differs
      • required add:  (x: int) -> (x: int, y: int)         — hash differs
      • optional add:  (x: int) -> (x: int, y: int = 0)     — hash differs

    Drift this function does NOT catch (deferred to future iters):
      • Pydantic model field additions/removals (model def lives elsewhere)
      • Response-shape changes inside handler return statements
    """
    source = app_py.read_text()
    # First collect the set of v1-contracted (method, path) keys.
    v1_keys = set(extract_stage_map_from_source(app_py).keys())
    tree = ast.parse(source)
    sigs: dict[tuple[str, str], str] = {}
    for node, _dec, key in _iter_v1_endpoint_handlers(tree, v1_keys):
        try:
            sig = ast.unparse(node.args)
        except Exception:
            sig = "<unparseable>"
        sigs.setdefault(key, sig)
    return sigs


def count_response_model_kwargs(
    app_py: Path,
) -> tuple[int, int, list[tuple[str, str]]]:
    """Return `(annotated, total, un_annotated_keys)` for every v1 handler.

    `annotated` = count of v1 decorators that carry an explicit
    `response_model=…` kwarg; `total` = total v1 endpoints; `un_annotated_keys`
    = the sorted `(METHOD, path)` tuples whose decorator lacks the kwarg.

    ADR-028 Phase 3 iter 175 introduces this metric to surface a gap the
    iter-173 OpenAPI shape baseline cannot close on its own: handlers without
    `response_model=` get a synthetic anonymous model in the openapi spec,
    so changing `return {…}` can silently reshape the contract. The baseline
    captures the synthetic shape, but makes the drift invisible at
    PR-review time because reviewers see a stable function signature.

    This iter is **count-only** — the metric is printed in the success tail
    for visibility. A later iter can escalate to a hard fail once the
    baseline ratio is known and a remediation plan exists.
    """
    source = app_py.read_text()
    v1_keys = set(extract_stage_map_from_source(app_py).keys())
    tree = ast.parse(source)
    annotated: set[tuple[str, str]] = set()
    seen: set[tuple[str, str]] = set()
    for _node, dec, key in _iter_v1_endpoint_handlers(tree, v1_keys):
        seen.add(key)
        for kw in dec.keywords:
            if kw.arg == "response_model":
                annotated.add(key)
                break
    un_annotated = sorted(seen - annotated)
    return len(annotated), len(seen), un_annotated


def validate_shape_drift(
    current: dict[tuple[str, str], str],
    baseline_path: Path,
) -> list[str]:
    """Compare current signatures to the frozen baseline JSON.

    Returns a list of human-readable drift errors. Missing baseline file
    returns a single error prompting the caller to run --generate-baseline.
    New endpoints (in current, not in baseline) are NOT reported here —
    they're handled by the existing endpoint-set match check.
    """
    if not baseline_path.exists():
        return [
            f"  • baseline {baseline_path} not found — run with "
            "--generate-baseline to snapshot the current signatures"
        ]
    try:
        raw = json.loads(baseline_path.read_text())
    except json.JSONDecodeError as exc:
        return [f"  • baseline {baseline_path} is not valid JSON: {exc}"]
    # Baseline shape: { "METHOD /path": "signature_text", ... }
    baseline: dict[tuple[str, str], str] = {}
    for joined, sig in raw.items():
        if " " not in joined:
            continue
        method, _, path = joined.partition(" ")
        baseline[(method, path)] = sig
    errors: list[str] = []
    for key in sorted(current.keys() & baseline.keys()):
        if current[key] != baseline[key]:
            method, path = key
            errors.append(
                f"  • {method} {path}: signature drift\n"
                f"      baseline: {baseline[key]}\n"
                f"      current:  {current[key]}"
            )
    return errors


def write_baseline(
    current: dict[tuple[str, str], str],
    baseline_path: Path,
) -> None:
    """Serialize the current signature map to the baseline JSON.

    Key format: `"METHOD /path"` (space-joined) for human-readable diffs
    when the snapshot is reviewed in PRs.
    """
    payload = {
        f"{method} {path}": sig
        for (method, path), sig in sorted(current.items())
    }
    baseline_path.write_text(json.dumps(payload, indent=2) + "\n")


def invoke_openapi_dump(
    app_py: Path,
    output_path: Path,
    dumper_script: Path | None = None,
) -> tuple[int, str]:
    """Subprocess `scripts/dump_openapi.py` to produce a fresh shape JSON.

    Runs in a separate Python process because importing `app.py` pulls in
    BERTopic / spaCy / LangChain / pymongo (~8s) — too expensive for the
    fast-path AST guard. Returns (returncode, stderr_text).
    """
    if dumper_script is None:
        dumper_script = Path(__file__).parent / "dump_openapi.py"
    env = os.environ.copy()
    env.setdefault("MONGODB_URI", "mongodb://127.0.0.1:27017")
    proc = subprocess.run(
        [
            sys.executable,
            str(dumper_script),
            "--app",
            str(app_py),
            "--output",
            str(output_path),
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stderr


def _shape_diff_type_mismatch(
    baseline: dict, current: dict, path: str,
) -> list[str]:
    return [
        f"    {path or '<root>'}: baseline type={type(baseline).__name__} "
        f"current type={type(current).__name__}"
    ]


def _shape_diff_dict_keys(
    baseline: dict,
    current: dict,
    path: str,
    limit: int,
) -> list[str]:
    out: list[str] = []
    all_keys = sorted(set(baseline.keys()) | set(current.keys()))
    for key in all_keys:
        if len(out) >= limit:
            break
        sub_path = f"{path}.{key}" if path else key
        if key not in baseline:
            out.append(f"    {sub_path}: added in current = {current[key]!r}")
        elif key not in current:
            out.append(f"    {sub_path}: removed from baseline = {baseline[key]!r}")
        elif baseline[key] != current[key]:
            out.extend(_shape_diff_snippets(baseline[key], current[key], sub_path, limit - len(out)))
    return out


def _shape_diff_list_items(
    baseline: list,
    current: list,
    path: str,
    limit: int,
) -> list[str]:
    out: list[str] = []
    if len(baseline) != len(current):
        out.append(
            f"    {path}: list length differs "
            f"(baseline={len(baseline)} current={len(current)})"
        )
    for index, (left, right) in enumerate(zip(baseline, current)):
        if len(out) >= limit:
            break
        if left != right:
            out.extend(_shape_diff_snippets(left, right, f"{path}[{index}]", limit - len(out)))
    return out


def _shape_diff_snippets(
    baseline: dict, current: dict, path: str = "", limit: int = 3
) -> list[str]:
    """Walk two dicts/lists and surface the first few leaf-level diffs.

    Returns human-readable `"<path>: baseline=<x> current=<y>"` lines.
    Capped at `limit` to keep failure messages scannable.
    """
    if type(baseline) is not type(current):
        return _shape_diff_type_mismatch(baseline, current, path)[:limit]
    if isinstance(baseline, dict):
        return _shape_diff_dict_keys(baseline, current, path, limit)[:limit]
    if isinstance(baseline, list):
        return _shape_diff_list_items(baseline, current, path, limit)[:limit]
    if baseline != current:
        return [f"    {path or '<root>'}: baseline={baseline!r} current={current!r}"]
    return []


def validate_openapi_drift(
    current_path: Path,
    baseline_path: Path,
) -> list[str]:
    """Compare current openapi shapes to the frozen baseline JSON.

    Returns a list of human-readable drift errors. Unlike the iter-172
    signature check, this one surfaces the first few differing leaf-level
    fields inside each endpoint shape so Pydantic-model drift
    (e.g. a new required field inside `BulkUpdateModel.items`) is visible
    in the failure message without the reviewer hand-diffing the
    14000-line baseline JSON.
    """
    if not baseline_path.exists():
        return [
            f"  • baseline {baseline_path} not found — run with "
            "--generate-openapi-baseline to snapshot the current schema"
        ]
    try:
        baseline = json.loads(baseline_path.read_text())
    except json.JSONDecodeError as exc:
        return [f"  • baseline {baseline_path} is not valid JSON: {exc}"]
    try:
        current = json.loads(current_path.read_text())
    except json.JSONDecodeError as exc:
        return [f"  • current openapi dump {current_path} is not valid JSON: {exc}"]
    errors: list[str] = []
    for key in sorted(set(baseline.keys()) & set(current.keys())):
        if baseline[key] != current[key]:
            snippets = _shape_diff_snippets(baseline[key], current[key])
            errors.append(
                f"  • {key}: openapi shape drift\n" + "\n".join(snippets)
            )
    return errors


def validate_stages(
    stage_map: dict[tuple[str, str], frozenset[str]],
) -> list[str]:
    """Return a list of human-readable governance errors.

    Empty list = clean. Non-empty = fail the guard.
    """
    errors: list[str] = []
    for (method, path), stages in sorted(stage_map.items()):
        if not stages:
            errors.append(
                f"  • {method} {path}: marker has no stages= tag "
                "(ADR-029 §Governance rule 1)"
            )
            continue
        invalid = stages - VALID_STAGES
        if invalid:
            errors.append(
                f"  • {method} {path}: invalid stage(s) {sorted(invalid)} — "
                f"must be one or more of {sorted(VALID_STAGES)}"
            )
    return errors


def _run_openapi_drift_check(
    app_path: Path, openapi_baseline_path: Path,
) -> tuple[list[str], int]:
    openapi_errors: list[str] = []
    openapi_count = 0
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tmp:
        current_openapi = Path(tmp.name)
    try:
        rc, stderr = invoke_openapi_dump(app_path, current_openapi)
        if rc != 0:
            openapi_errors = [
                "  • scripts/dump_openapi.py subprocess failed:\n"
                + "\n".join(f"    {line}" for line in stderr.splitlines())
            ]
        else:
            openapi_count = len(json.loads(current_openapi.read_text()))
            openapi_errors = validate_openapi_drift(
                current_openapi, openapi_baseline_path,
            )
    finally:
        current_openapi.unlink(missing_ok=True)
    return openapi_errors, openapi_count


def _stage_summary_text(stage_map: dict[tuple[str, str], frozenset[str]]) -> str:
    stage_summary: dict[str, int] = {}
    for stages in stage_map.values():
        for s in stages:
            stage_summary[s] = stage_summary.get(s, 0) + 1
    return ", ".join(f"{k}={v}" for k, v in sorted(stage_summary.items()))


def _print_contract_section(title: str, lines: list, *, footer: str | None = None) -> None:
    if not lines:
        return
    print(title, file=sys.stderr)
    for line in lines:
        print(line, file=sys.stderr)
    if footer:
        print(footer, file=sys.stderr)
    print("", file=sys.stderr)


def _print_contract_failure_footer(baseline_path: Path, openapi_baseline_path: Path) -> None:
    print(
        "Per ADR-028 Phase 2, every v1-stable endpoint in app.py must have a "
        "matching row in docs/automation-contract.md and vice versa. Per "
        "ADR-029 §Governance, every marker must declare at least one of "
        f"{sorted(VALID_STAGES)}. Per ADR-028 Phase 3 iter 172, every v1 "
        f"endpoint's signature must match {baseline_path}. Per ADR-028 Phase "
        f"3 iter 173, every v1 endpoint's OpenAPI shape must match "
        f"{openapi_baseline_path} (when --openapi-drift is passed). Per "
        f"ADR-028 Phase 3 iter 176, at least {RESPONSE_MODEL_FLOOR} v1 "
        "endpoints must declare response_model=. Update in the same PR.",
        file=sys.stderr,
    )


def _print_contract_failure(
    *,
    only_in_source: list,
    only_in_doc: list,
    stage_errors: list[str],
    shape_errors: list[str],
    openapi_errors: list[str],
    response_model_floor_errors: list[str],
    baseline_path: Path,
    openapi_baseline_path: Path,
) -> None:
    print("FAIL: automation contract drift detected.", file=sys.stderr)
    print("", file=sys.stderr)
    _print_contract_section(
        "Marked in app.py but NOT listed in the contract doc:",
        [f"  + {method} {path}" for method, path in only_in_source],
    )
    _print_contract_section(
        "Listed in the contract doc but NOT marked in app.py:",
        [f"  - {method} {path}" for method, path in only_in_doc],
    )
    _print_contract_section(
        "Stage-tag governance errors (ADR-029 §Governance):",
        stage_errors,
    )
    _print_contract_section(
        "Shape-drift errors (ADR-028 Phase 3 iter 172):",
        shape_errors,
        footer=(
            "  (if the drift is intentional, regenerate the baseline with "
            "--generate-baseline and commit the updated "
            "scripts/contract_signatures.json in the same PR)"
        ),
    )
    _print_contract_section(
        "OpenAPI shape-drift errors (ADR-028 Phase 3 iter 173):",
        openapi_errors,
        footer=(
            "  (if the drift is intentional, regenerate the baseline with "
            "--generate-openapi-baseline and commit the updated "
            f"{openapi_baseline_path} in the same PR)"
        ),
    )
    _print_contract_section(
        "response_model= floor errors (ADR-028 Phase 3 iter 176):",
        response_model_floor_errors,
        footer=(
            "  (an endpoint that was previously typed has had its "
            "response_model= kwarg removed — restore the annotation, or if "
            "the removal is intentional, lower RESPONSE_MODEL_FLOOR in "
            "scripts/check_automation_contract.py with an ADR note "
            "explaining the regression)"
        ),
    )
    _print_contract_failure_footer(baseline_path, openapi_baseline_path)


def _contract_checks_passed(
    *,
    only_in_source: list,
    only_in_doc: list,
    stage_errors: list[str],
    shape_errors: list[str],
    openapi_errors: list[str],
    response_model_floor_errors: list[str],
) -> bool:
    return not (
        only_in_source
        or only_in_doc
        or stage_errors
        or shape_errors
        or openapi_errors
        or response_model_floor_errors
    )


def _handle_generate_baseline_modes(args, app_path: Path, baseline_path: Path, openapi_baseline_path: Path) -> Optional[int]:
    if args.generate_baseline:
        sigs = extract_endpoint_signatures(app_path)
        write_baseline(sigs, baseline_path)
        print(f"OK: wrote {len(sigs)} endpoint signatures to {baseline_path}")
        return 0
    if args.generate_openapi_baseline:
        rc, stderr = invoke_openapi_dump(app_path, openapi_baseline_path)
        if rc != 0:
            print(f"ERROR: dump_openapi.py failed (rc={rc}):\n{stderr}", file=sys.stderr)
            return 1
        count = len(json.loads(openapi_baseline_path.read_text()))
        print(f"OK: wrote {count} endpoint openapi shapes to {openapi_baseline_path}")
        return 0
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="app.py")
    parser.add_argument("--doc", default="docs/automation-contract.md")
    parser.add_argument(
        "--baseline",
        default="scripts/contract_signatures.json",
        help="Frozen signature baseline (ADR-028 Phase 3 iter 172).",
    )
    parser.add_argument(
        "--generate-baseline",
        action="store_true",
        help="Regenerate the signature baseline from app.py and exit.",
    )
    parser.add_argument(
        "--skip-shape-drift",
        action="store_true",
        help="Skip the iter-172 shape-drift check (legacy mode).",
    )
    parser.add_argument(
        "--openapi-baseline",
        default="scripts/contract_openapi_baseline.json",
        help="Frozen OpenAPI shape baseline (ADR-028 Phase 3 iter 173).",
    )
    parser.add_argument(
        "--generate-openapi-baseline",
        action="store_true",
        help=(
            "Regenerate the OpenAPI shape baseline by subprocessing "
            "scripts/dump_openapi.py and exit."
        ),
    )
    parser.add_argument(
        "--openapi-drift",
        action="store_true",
        help=(
            "Opt-in: subprocess scripts/dump_openapi.py and compare the "
            "resulting shapes to --openapi-baseline. Adds ~8s to the guard "
            "(vs. the fast-path AST check) so it's off by default; intended "
            "for CI invocation."
        ),
    )
    parser.add_argument(
        "--list-missing-response-model",
        action="store_true",
        help=(
            "List the (METHOD, path) tuples for v1 handlers whose decorator "
            "has no explicit response_model= kwarg. ADR-028 Phase 3 iter 175 "
            "visibility report — handlers missing the kwarg get a synthetic "
            "anonymous model in openapi, so return-value drift becomes "
            "invisible at PR-review time."
        ),
    )
    args = parser.parse_args()

    app_path = Path(args.app)
    doc_path = Path(args.doc)
    baseline_path = Path(args.baseline)
    openapi_baseline_path = Path(args.openapi_baseline)

    if not app_path.exists():
        print(f"ERROR: {app_path} not found", file=sys.stderr)
        return 2
    if not doc_path.exists():
        print(f"ERROR: {doc_path} not found", file=sys.stderr)
        return 2

    stage_map = extract_stage_map_from_source(app_path)
    source = set(stage_map.keys())
    doc = extract_contract_paths_from_doc(doc_path)

    generate_exit = _handle_generate_baseline_modes(
        args, app_path, baseline_path, openapi_baseline_path,
    )
    if generate_exit is not None:
        return generate_exit

    only_in_source = sorted(source - doc)
    only_in_doc = sorted(doc - source)
    stage_errors = validate_stages(stage_map)
    shape_errors: list[str] = []
    if not args.skip_shape_drift:
        sigs = extract_endpoint_signatures(app_path)
        shape_errors = validate_shape_drift(sigs, baseline_path)

    rm_annotated, rm_total, rm_missing = count_response_model_kwargs(app_path)

    if args.list_missing_response_model:
        print(
            f"{len(rm_missing)} of {rm_total} v1 endpoints have no "
            f"response_model= kwarg (ADR-028 Phase 3 iter 175):"
        )
        for method, path in rm_missing:
            print(f"  - {method} {path}")
        return 0

    response_model_floor_errors: list[str] = []
    if rm_annotated < RESPONSE_MODEL_FLOOR:
        response_model_floor_errors.append(
            f"  • only {rm_annotated} of {rm_total} v1 endpoints declare "
            f"response_model=, below the iter-176 floor of {RESPONSE_MODEL_FLOOR}"
        )

    openapi_errors: list[str] = []
    openapi_count = 0
    if args.openapi_drift:
        openapi_errors, openapi_count = _run_openapi_drift_check(
            app_path, openapi_baseline_path,
        )

    if (
        _contract_checks_passed(
            only_in_source=only_in_source,
            only_in_doc=only_in_doc,
            stage_errors=stage_errors,
            shape_errors=shape_errors,
            openapi_errors=openapi_errors,
            response_model_floor_errors=response_model_floor_errors,
        )
    ):
        shape_tail = (
            ""
            if args.skip_shape_drift
            else f"; {len(sigs)} signatures match frozen baseline"
        )
        openapi_tail = (
            f"; {openapi_count} openapi shapes match frozen baseline"
            if args.openapi_drift
            else ""
        )
        rm_tail = (
            f"; {rm_annotated}/{rm_total} v1 endpoints declare response_model="
        )
        print(
            f"OK: {len(source)} v1 endpoints match in {app_path} and "
            f"{doc_path}; stage tags present ({_stage_summary_text(stage_map)})"
            f"{shape_tail}{openapi_tail}{rm_tail}"
        )
        return 0

    _print_contract_failure(
        only_in_source=only_in_source,
        only_in_doc=only_in_doc,
        stage_errors=stage_errors,
        shape_errors=shape_errors,
        openapi_errors=openapi_errors,
        response_model_floor_errors=response_model_floor_errors,
        baseline_path=baseline_path,
        openapi_baseline_path=openapi_baseline_path,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
