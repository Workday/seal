# ADR-018: Merge Target System into Connection & Model Registry

## Status
Implemented

## Context
"Target System" and "Models" represented two halves of the same concept — one configured the API connection (endpoint URL, auth, channel ID), the other tracked model identity/lifecycle (version, health, A/B testing) — but they were completely disconnected in the UI and data model.

- `EvalTargetSystem.jsx` was a standalone page for testing API connections
- `ModelRegistry.jsx` managed model metadata with 3 tabs (Registry, A/B Testing, Comparison)
- Evaluations stored a `target_system` field in MongoDB documents
- Reports had a "Target System" pivot option
- The term "target system" appeared inconsistently across backend, frontend, and documentation

## Decision

### 1. Rename `target_system` → `connection`
Rename the field and all references throughout the codebase to use the more intuitive term "connection."

**Backend (4 files):**
- `app.py` — Renamed endpoints: `get_target_system` → `get_connections`, `test_target_system` → `test_connection`. Deprecated aliases kept via stacked decorators.
- `services/evaluation_service.py` — All `target_system` params/vars → `connection`. Backward compat: `params.get("connection") or params.get("target_system", "")`.
- `services/suite_service.py` — Field mapping updated with fallback.
- `services/model_management_service.py` — Query fields updated.

**Frontend (10+ files):**
- `EvalStudioSlice.js` — `fetchTargetSystem` → `fetchConnections`, `testTargetsystem` → `testConnection`, state `targetSystem` → `connections`
- `WorkflowSlice.js` — `activeTargetSystem` → `activeConnection`
- `EvalTargetSystem.jsx` — Component renamed to `ConnectionTest`, all internal state and handlers renamed
- `EvalStudio.jsx` — All refs updated, display uses `evalItem.connection || evalItem.target_system` fallback
- `EvaluationList.jsx` — Form data and payload fields renamed
- `EditSuite.jsx` — Field mapping and table header renamed
- `Report.jsx` — "Target System" pivot → "Connection", report intent → `connection`
- `EvalStudio.test.jsx` — Mock data and store state updated

### 2. Merge ConnectionTest into ModelRegistry
- `ModelRegistry.jsx` gained a 4th "Connections" tab rendering `<ConnectionTest />`
- Supports `?tab=3` query param for direct navigation
- Standalone route `/evaluation/target-systems` kept as legacy route
- Navbar: "Target Systems" removed from Evaluation group, "Connections" added to Models dropdown

### 3. Backward Compatibility
- Backend accepts both `connection` and `target_system` field names during transition
- Deprecated endpoint aliases (`/evaluation/get_target_system`, `/evaluation/test_target_system`) remain functional
- Frontend display uses `evalItem.connection || evalItem.target_system` fallback for existing MongoDB documents
- Report intent accepts both `"connection"` and `"target_system"` values

### 4. Documentation
All 13 markdown files updated (3 DDD docs, 8 ADRs, implementation audit, patent inventory). Zero remaining `target_system` references in documentation.

## Patent Reference
No patent claims affected — "target system" was an implementation term, not a patent-defined concept.

## Domain Model Impact

**BC4: Evaluation Context**
- `Evaluation` aggregate: `target_system` field → `connection`
- `EvaluationRun` entity: `target_system` field → `connection`

**BC5: Reporting & Monitoring Context**
- `ReportIntent` enum: `target_system` value → `connection`

**BC7: Connection Integration Context** (renamed from "Target System Integration")
- `TargetSystem` aggregate → `Connection`
- `TargetSystemType` → `ConnectionType`
- `TargetSystemGateway` → `ConnectionGateway`
- Domain events: `TargetSystemRegistered` → `ConnectionRegistered`, `TargetSystemTested` → `ConnectionTested`, `TargetSystemError` → `ConnectionError`

## Consequences

### Positive
- Unified concept: connection config and model management live in one place
- Intuitive naming: "connection" is clearer than "target system" for API endpoint configuration
- Cleaner navigation: one fewer top-level menu item under Evaluation

### Negative
- MongoDB documents with `target_system` field still exist; migration script needed for clean cutover: `db.evaluation.update_many({}, {"$rename": {"target_system": "connection"}})`
- Backward compat code adds minor complexity (fallback reads, deprecated aliases)

### Migration
```python
# One-time MongoDB migration (run when ready to remove backward compat)
db.evaluation.update_many({}, {"$rename": {"target_system": "connection"}})
```

## Files Changed

| File | Change |
|------|--------|
| `app.py` | Renamed endpoints, updated report queries, scheduler params |
| `services/evaluation_service.py` | Renamed params, vars, output fields |
| `services/suite_service.py` | Renamed field mapping with fallback |
| `services/model_management_service.py` | Renamed query fields |
| `frontend/src/Redux/Slice/EvalStudioSlice.js` | Renamed thunks, state field |
| `frontend/src/Redux/Slice/WorkflowSlice.js` | Renamed `activeConnection` |
| `frontend/src/Components/EvalStudio/EvalTargetSystem.jsx` | Renamed component → ConnectionTest |
| `frontend/src/Components/EvalStudio/EvalStudio.jsx` | Updated all refs, save payload, display |
| `frontend/src/Components/EvalStudio/EvaluationList.jsx` | Renamed form data, run payload |
| `frontend/src/Components/Modal/EditSuite.jsx` | Renamed field mapping, table header |
| `frontend/src/Components/Report.jsx` | Renamed pivot, Redux selector, payload |
| `frontend/src/Components/Models/ModelRegistry.jsx` | Added Connections tab |
| `frontend/src/Components/Navbar.jsx` | Moved Connections to Models group |
| `frontend/src/App.jsx` | Updated imports, legacy routes |
| `frontend/src/Components/EvalStudio/EvalStudio.test.jsx` | Updated mock data |
| 13 markdown files | Bulk rename in docs |
