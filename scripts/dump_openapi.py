#!/usr/bin/env python3
"""Dump the FastAPI app's OpenAPI spec for every v1-contracted endpoint to
stdout as deterministic JSON, with `$ref` references resolved into the
inline Pydantic-model field graph so downstream diffs fail on field
rename / type change / required-flag change inside request/response
bodies — not just on app.py function-signature text.

ADR-028 Phase 3 iter 173 extends iter 172's AST-based signature guard
into the Pydantic-model field layer: iter 172 caught renames and type
changes inside the handler's function signature text, but a parameter
like `payload: BulkUpdateModel` stayed textually stable even when
`BulkUpdateModel.items` gained a new required field. This dumper
resolves those model graphs and hashes them, so that class of drift
fails the guard too.

The dumper is a subprocess deliberately — importing app.py pulls in
BERTopic / spaCy / LangChain / pymongo and costs ~8s. Running that on
every `check_automation_contract.py` invocation would be a tax on the
fast path. The main guard subprocesses this script only when
`--openapi-drift` is explicitly requested.

Usage:
    # Dump to stdout (used by check_automation_contract --openapi-drift)
    python3 scripts/dump_openapi.py

    # Write to a file
    python3 scripts/dump_openapi.py --output /tmp/current_openapi.json

The MongoDB connection is lazy in pymongo — setting MONGODB_URI to any
valid URI string is enough; no live MongoDB instance is required for
`app.openapi()` to resolve the route graph.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

CONTRACT_MARKER = re.compile(r'#\s*@contract\(\s*"v1"')
DECORATOR = re.compile(
    r'@app\.(?P<method>get|post|put|delete|patch)\(\s*["\'](?P<path>[^"\']+)["\']'
)


def extract_v1_endpoints(app_py: Path) -> set[tuple[str, str]]:
    """Return the {(METHOD, path)} set for every `# @contract("v1")` endpoint.

    Same logic as check_automation_contract.extract_contract_paths_from_source
    but duplicated here to avoid cross-importing during subprocess.
    """
    lines = app_py.read_text().splitlines()
    found: set[tuple[str, str]] = set()
    for idx, line in enumerate(lines):
        if not CONTRACT_MARKER.search(line):
            continue
        for look in range(idx + 1, min(idx + 5, len(lines))):
            dm = DECORATOR.search(lines[look])
            if dm:
                found.add((dm.group("method").upper(), dm.group("path")))
                break
    return found


def resolve_refs(
    obj: Any,
    schemas: dict[str, Any],
    _seen: set[str] | None = None,
) -> Any:
    """Deep-resolve every `$ref: "#/components/schemas/..."` inline.

    Guards against $ref cycles (Pydantic allows self-referential models)
    by tracking visited schema names and replacing recursive references
    with a sentinel `{"$recursive": "<name>"}` token.
    """
    if _seen is None:
        _seen = set()
    if isinstance(obj, dict):
        if "$ref" in obj and len(obj) == 1:
            ref = obj["$ref"]
            if ref.startswith("#/components/schemas/"):
                name = ref.removeprefix("#/components/schemas/")
                if name in _seen:
                    return {"$recursive": name}
                target = schemas.get(name, {})
                return resolve_refs(
                    copy.deepcopy(target), schemas, _seen | {name}
                )
            return obj
        return {k: resolve_refs(v, schemas, _seen) for k, v in obj.items()}
    if isinstance(obj, list):
        return [resolve_refs(v, schemas, _seen) for v in obj]
    return obj


def strip_noise(obj: Any) -> Any:
    """Drop fields that change freely without being semantic drift.

    - `description` / `summary` / `title`: docstring-derived, edited for
      clarity without affecting the contract.
    - `example` / `examples`: sample values, not shape.
    - `operationId`: FastAPI-auto-generated from function name, captured
      already by iter-172's signature baseline.

    Also drops the `responses["422"]` entry entirely. That response is
    FastAPI's auto-injected Pydantic validation-error shape
    (`HTTPValidationError` → `ValidationError[]`) and its structure
    evolves with Pydantic minor versions (e.g. `ctx` / `input` fields
    were added in newer releases). Our contract promise is about the
    200 response bodies and request bodies; the 422 shape belongs to
    the framework, not to us — comparing it against a frozen baseline
    just leaks upstream framework changes into our CI as false drift.

    iter 183 — also drops `contentMediaType` globally and `format: "binary"`
    on multipart/form-data file-upload schemas. Why: FastAPI's handling of
    `UploadFile` changed between the 0.11x and 0.13x series — older versions
    emit `"format": "binary"` (OpenAPI 3.0 convention) and newer versions
    emit `"contentMediaType": "application/octet-stream"` (JSON-Schema-2020-12
    / OpenAPI 3.1 convention) for the same binary-blob field. Both are
    framework-emitted synonyms for "this field accepts a file upload" and
    carry zero contract information beyond that — our consumers cannot
    condition on which convention the framework happens to emit today. This
    was caught during iter 183 when a CI-env proxy run (fresh Python 3.11
    venv + `pip install -r requirements.txt`) installed FastAPI 0.136.1
    and surfaced an `openapi shape drift` on `POST /extraction/process` that
    the iter-177 through iter-182 local-env runs (FastAPI 0.116.2) did not.
    Stripping both forms of the binary-marker keeps the baseline insulated
    from the framework's OpenAPI-version migration — the same drift-
    insulation discipline already applied to `title`, `operationId`, and
    the 422-validation-error shape in earlier iters.
    """
    NOISE_KEYS = {
        "description",
        "summary",
        "title",
        "example",
        "examples",
        "operationId",
        "contentMediaType",
    }
    if isinstance(obj, dict):
        return {
            k: strip_noise(v)
            for k, v in obj.items()
            if k not in NOISE_KEYS
            and k != "422"
            and not (k == "format" and v == "binary")
        }
    if isinstance(obj, list):
        return [strip_noise(v) for v in obj]
    return obj


CONVERTER = re.compile(r"\{([^}:]+):[^}]+\}")


def _normalize_path(path: str) -> str:
    """Strip Starlette converters so `{trace_id:path}` matches openapi's
    `{trace_id}` normalized output.

    FastAPI / Starlette routes can declare converters (`{id:int}`, `{p:path}`
    etc.) in the source, but OpenAPI's `paths` dictionary drops the `:conv`
    suffix. We normalize both sides to the bare `{name}` form so the v1
    source set matches the openapi path set.
    """
    return CONVERTER.sub(r"{\1}", path)


def extract_v1_shapes(
    app_py: Path,
) -> dict[str, Any]:
    """Import app.py, call `app.openapi()`, and return the v1-filtered
    shape map keyed by `"METHOD /path"` (space-joined, matching the
    iter-172 baseline key format; source-level path is preserved so
    `{trace_id:path}` routes keep their converter annotation in the key).
    """
    # Ensure lazy pymongo connection string is set (MongoDB need not be up).
    os.environ.setdefault("MONGODB_URI", "mongodb://127.0.0.1:27017")

    # Add repo root to sys.path so `import app` resolves.
    repo_root = app_py.resolve().parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    import app as app_module  # noqa: E402

    spec = app_module.app.openapi()
    schemas = spec.get("components", {}).get("schemas", {})
    v1_endpoints = extract_v1_endpoints(app_py)

    # Build {(METHOD, normalized_path): source_path} so we can recover the
    # source-level path (including `:path` converters) as the baseline key.
    source_by_normalized: dict[tuple[str, str], str] = {
        (method, _normalize_path(path)): path
        for (method, path) in v1_endpoints
    }

    out: dict[str, Any] = {}
    for path, methods in spec.get("paths", {}).items():
        for method, op in methods.items():
            key = (method.upper(), path)
            source_path = source_by_normalized.get(key)
            if source_path is None:
                continue
            resolved = resolve_refs(op, schemas)
            cleaned = strip_noise(resolved)
            out[f"{method.upper()} {source_path}"] = cleaned
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="app.py")
    parser.add_argument(
        "--output",
        default="-",
        help='Output path ("-" = stdout, default).',
    )
    args = parser.parse_args()

    app_py = Path(args.app)
    if not app_py.exists():
        print(f"ERROR: {app_py} not found", file=sys.stderr)
        return 2

    try:
        shapes = extract_v1_shapes(app_py)
    except Exception as exc:
        print(
            f"ERROR: failed to extract OpenAPI shapes: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

    payload = json.dumps(shapes, indent=2, sort_keys=True) + "\n"
    if args.output == "-":
        sys.stdout.write(payload)
    else:
        Path(args.output).write_text(payload)
        print(f"OK: wrote {len(shapes)} endpoint shapes to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
