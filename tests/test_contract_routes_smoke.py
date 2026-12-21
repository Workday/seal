"""Contract-routes runtime smoke test — ADR-028 Phase 3 iter 158.

The scripts/check_automation_contract.py guard asserts source-marker to
doc-row parity. This test adds runtime parity: every v1 (METHOD, path)
row documented in docs/automation-contract.md must resolve to a route
actually registered on the FastAPI app at runtime.

Catches drift classes the source-level guard misses:
  - Decorator exists in source but sits behind `if False:` / a feature flag
  - Router module failed to import at startup
  - Route silently shadowed by a later registration

Scope: route existence only (no response-shape assertion, no HTTP call).
One test, one pass/fail — the minimum viable smoke over the 229-endpoint
v1 surface, of which ~88 have zero pytest coverage (iter-157 forward-look).
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

# Reuse the guard script's parser for the doc side.
_SPEC = importlib.util.spec_from_file_location(
    "check_automation_contract",
    REPO_ROOT / "scripts" / "check_automation_contract.py",
)
_GUARD = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_GUARD)

# ---------------------------------------------------------------------------
# Heavy-dep mocking — mirrors tests/test_api_integration.py module setup
# so that `from app import app` succeeds without a live mongo/databricks.
# ---------------------------------------------------------------------------

for _mod in [
    "databricks_langchain",
    "databricks_langchain.chat_models",
    "databricks_langchain.utils",
    "databricks_openai",
    "databricks_mcp",
    "databricks_mcp.connector",
]:
    sys.modules.setdefault(_mod, MagicMock())
sys.modules["databricks_langchain"].ChatDatabricks = MagicMock()


def _noop_static_init(self, **kwargs):
    self.directory = None
    self.packages = None
    self.all_directories = []
    self.html = False
    self.config_checked = False
    self.follow_symlink = False


def _noop_jinja_init(self, **kwargs):
    self.directory = kwargs.get("directory", ".")


_patches = [
    patch("starlette.staticfiles.StaticFiles.__init__", _noop_static_init),
    patch("fastapi.templating.Jinja2Templates.__init__", _noop_jinja_init),
    patch("apscheduler.schedulers.background.BackgroundScheduler.start", MagicMock()),
    patch("apscheduler.schedulers.background.BackgroundScheduler.shutdown", MagicMock()),
]
for _p in _patches:
    _p.start()

from app import app  # noqa: E402


def _runtime_route_set() -> set[tuple[str, str]]:
    """Collect {(METHOD, path)} for every HTTP route registered on app."""
    found: set[tuple[str, str]] = set()
    for route in app.routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", None)
        if not path:
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            found.add((method, path))
    return found


def test_every_v1_contract_row_has_a_registered_route() -> None:
    contract = _GUARD.extract_contract_paths_from_doc(
        REPO_ROOT / "docs" / "automation-contract.md"
    )
    runtime = _runtime_route_set()
    missing = sorted(contract - runtime)
    assert not missing, (
        f"{len(missing)} v1 contract row(s) missing from runtime app.routes. "
        f"Either the decorator was deleted without removing the doc row, or "
        f"it sits behind a conditional that didn't execute. Missing:\n"
        + "\n".join(f"  - {m} {p}" for m, p in missing)
    )


def test_contract_row_count_matches_guard_expectation() -> None:
    """Regression guard against silent contract shrinkage.

    If the contract doc loses rows without a corresponding code change,
    the source-level guard catches it; this test is a second witness that
    also flags zero-row files (e.g., accidental doc truncation).
    """
    contract = _GUARD.extract_contract_paths_from_doc(
        REPO_ROOT / "docs" / "automation-contract.md"
    )
    # Lower bound: iter 158 committed at 229 v1 endpoints. Shrinkage below
    # this floor indicates accidental deletion — update the floor in the
    # same PR as any intentional contract reduction (e.g., a dead-stub sweep).
    assert len(contract) >= 229, (
        f"Contract row count {len(contract)} is below the iter-158 floor of "
        f"229. If this is an intentional reduction, bump the floor in this "
        f"test in the same iter."
    )


def test_every_v1_source_marker_has_a_registered_route() -> None:
    """Symmetric complement to the doc→runtime test (iter 159).

    iter 158 asserted docs/automation-contract.md ⊆ runtime. This asserts
    app.py @contract markers ⊆ runtime — catching drift from the source
    side. The source-level guard only compares marker text to doc text;
    this test confirms the route the marker claims actually boots.

    Catches drift classes the guard misses from the source angle:
      - Marker exists, decorator exists, but sits behind an `if False:`
      - Marker+decorator live in a router module that raised at import
      - A later @app.<method>() registration silently shadowed the marked one
    """
    stage_map = _GUARD.extract_stage_map_from_source(REPO_ROOT / "app.py")
    markers = set(stage_map.keys())
    runtime = _runtime_route_set()
    missing = sorted(markers - runtime)
    assert not missing, (
        f"{len(missing)} @contract('v1') source marker(s) missing from "
        f"runtime app.routes. Either the decorator below the marker sits "
        f"behind a conditional that didn't execute, the module failed to "
        f"import, or a later registration shadowed it. Missing:\n"
        + "\n".join(f"  - {m} {p}" for m, p in missing)
    )
