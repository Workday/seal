"""Tests for the ADR-028 Phase 2 automation-contract guard script."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_APP_PY = "app.py"
SCRIPT = REPO_ROOT / "scripts" / "check_automation_contract.py"

spec = importlib.util.spec_from_file_location("check_automation_contract", SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(mod)


def _write(tmp_path: Path, name: str, text: str) -> Path:
    p = tmp_path / name
    p.write_text(text)
    return p


def test_extract_from_source_pairs_marker_with_next_decorator(tmp_path: Path) -> None:
    app = _write(
        tmp_path,
        _APP_PY,
        '\n'.join(
            [
                '# @contract("v1")',
                '@app.post("/foo")',
                'def foo(): ...',
                '',
                '# @contract("v1")  # comment',
                '@app.get("/bar/{id}")',
                'def bar(id): ...',
            ]
        ),
    )
    paths = mod.extract_contract_paths_from_source(app)
    assert paths == {("POST", "/foo"), ("GET", "/bar/{id}")}


def test_extract_from_doc_parses_method_path_rows(tmp_path: Path) -> None:
    doc = _write(
        tmp_path,
        "contract.md",
        '\n'.join(
            [
                "| Method | Path | Purpose |",
                "|---|---|---|",
                "| `POST` | `/foo` | Create foo |",
                "| `GET`  | `/bar/{id}` | Fetch bar |",
                "irrelevant prose",
            ]
        ),
    )
    paths = mod.extract_contract_paths_from_doc(doc)
    assert paths == {("POST", "/foo"), ("GET", "/bar/{id}")}


def test_live_repo_matches() -> None:
    """The in-tree app.py markers must match the in-tree contract doc."""
    source = mod.extract_contract_paths_from_source(REPO_ROOT / _APP_PY)
    doc = mod.extract_contract_paths_from_doc(REPO_ROOT / "docs" / "automation-contract.md")
    assert source == doc, (
        f"only in source: {sorted(source - doc)}; "
        f"only in doc: {sorted(doc - source)}"
    )


def test_missing_decorator_after_marker_raises(tmp_path: Path) -> None:
    app = _write(
        tmp_path,
        _APP_PY,
        '\n'.join(
            [
                '# @contract("v1")',
                'def orphan(): ...',
                'def still_orphan(): ...',
                'def still_still_orphan(): ...',
            ]
        ),
    )
    with pytest.raises(SystemExit, match="no @app"):
        mod.extract_contract_paths_from_source(app)


# --- ADR-029 §Governance rule 1: stage-tag enforcement ---


def test_stage_map_captures_single_stage(tmp_path: Path) -> None:
    app = _write(
        tmp_path,
        _APP_PY,
        '\n'.join(
            [
                '# @contract("v1", stages="BUILD")',
                '@app.post("/traces/import")',
                'def imp(): ...',
            ]
        ),
    )
    stage_map = mod.extract_stage_map_from_source(app)
    assert stage_map == {("POST", "/traces/import"): frozenset({"BUILD"})}


def test_stage_map_captures_multi_stage_comma_separated(tmp_path: Path) -> None:
    app = _write(
        tmp_path,
        _APP_PY,
        '\n'.join(
            [
                '# @contract("v1", stages="VALIDATE,MONITOR")',
                '@app.post("/simulation/regression-comparisons/run")',
                'def run(): ...',
            ]
        ),
    )
    stage_map = mod.extract_stage_map_from_source(app)
    assert stage_map == {
        ("POST", "/simulation/regression-comparisons/run"): frozenset({"VALIDATE", "MONITOR"})
    }


def test_validate_stages_rejects_missing_tag(tmp_path: Path) -> None:
    stage_map = {("POST", "/foo"): frozenset()}
    errors = mod.validate_stages(stage_map)
    assert len(errors) == 1
    assert "no stages= tag" in errors[0]
    assert "POST /foo" in errors[0]


def test_validate_stages_rejects_unknown_stage(tmp_path: Path) -> None:
    stage_map = {("POST", "/foo"): frozenset({"BUILD", "NONSENSE"})}
    errors = mod.validate_stages(stage_map)
    assert len(errors) == 1
    assert "invalid stage" in errors[0]
    assert "NONSENSE" in errors[0]


def test_validate_stages_accepts_stage_free(tmp_path: Path) -> None:
    stage_map = {
        ("GET", "/agent-definitions/x/optimization-runs"): frozenset({"stage-free"}),
        ("POST", "/traces/import"): frozenset({"BUILD"}),
    }
    assert mod.validate_stages(stage_map) == []


def test_live_repo_all_markers_have_valid_stages() -> None:
    """Every v1 marker in the tree must carry a valid stage tag (ADR-029 §Gov rule 1)."""
    stage_map = mod.extract_stage_map_from_source(REPO_ROOT / _APP_PY)
    errors = mod.validate_stages(stage_map)
    assert errors == [], "live markers violate ADR-029 stage-tag rule: " + "; ".join(errors)
