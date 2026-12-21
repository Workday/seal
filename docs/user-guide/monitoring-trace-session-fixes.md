# Monitoring & Trace Import Fixes — July 2026 Session

Short reference for errors seen while testing **Monitoring → Trace Browser**,
**LLM Judge**, and **UC-table import** locally and the code changes that fixed
them. Use this when explaining what broke and what was changed.

**Environment:** macOS, MongoDB Atlas (via `MONGO_URI` in `.env`), FastAPI on
`http://localhost:8004`

---

## Quick summary (for colleagues)

> I was testing Monitoring locally — importing MLflow traces, UC-table
> Agentforce chats, and running LLM Judge evaluations. Several things broke:
> MLflow trace search failed when both PAT and GTM OAuth creds were in `.env`,
> the Judge import dropdown showed blank labels, trace cost cells crashed the
> table (`cost.toFixed is not a function`), UC column preview had no loading
> feedback, and the Cross-Engine Scores card stayed empty after judge runs.
>
> Fixes: force PAT auth for MLflow/Agentforce SQL when `DATABRICKS_API_KEY` is
> set, normalize MLflow cost objects, align Judge UI with the import-list API
> shape, add UC preview loading state, auto-backfill `eval_results` + dual-write
> from single-criterion judge runs, and make the Agentforce UC table
> configurable via `AGENTFORCE_UC_TABLE`.

---

## Fix 1 — MLflow trace import: PAT vs OAuth conflict

### Symptom

- **UI:** Monitoring → Trace Browser → **Import from MLflow** → search/list fails
- **Terminal:** Auth errors from `WorkspaceClient` or MLflow `search_traces`
  when both `DATABRICKS_API_KEY` (PAT) and `DATABRICKS_CLIENT_ID` /
  `DATABRICKS_CLIENT_SECRET` (GTM OAuth) are present in `.env`
- A stale shell-level `DATABRICKS_TOKEN` can also shadow the `.env` PAT

### Cause

`mlflow.search_traces()` internally creates a `WorkspaceClient()` to verify the
SQL warehouse. When OAuth env vars are set alongside PAT, the SDK may pick OAuth
(which Ground Truth / trace import do not use). `setdefault` on
`DATABRICKS_TOKEN` also left an old shell token in place.

### Fix

**File:** `services/trace_import_service.py` — `client` property

- When `config.api_key` is set, **always** set `os.environ["DATABRICKS_TOKEN"]`
  from it (not `setdefault`)
- Set `os.environ["DATABRICKS_AUTH_TYPE"] = "pat"` so MLflow's internal
  `WorkspaceClient` uses PAT even when OAuth creds are also in `.env`

### After fix

MLflow trace search/import works with the same PAT used for Ground Truth, even
when GTM OAuth vars are present for Eval Studio.

---

## Fix 2 — Agentforce UC-table import: PAT from `.env` (no CLI login)

### Symptom

- **UI:** Trace Browser → **Import from UC table** (Agentforce format) → fails
  to connect to SQL warehouse
- **Terminal:** Token/auth errors unless `databricks auth login` was run on the
  laptop, even though `DATABRICKS_API_KEY` is valid in `.env`

### Cause

`AgentforceChatImportService._token()` fell straight through to CLI OAuth
(`mint_cli_token`) and ignored the PAT in config. `_host()` only read
`~/.databrickscfg`, not `DATABRICKS_HOST` from `.env`.

### Fix

**File:** `services/agentforce_chat_import_service.py`

- `_token()`: use `config.api_key` (PAT) first; CLI mint only as fallback
- `_host()`: when PAT is set, read `config.databricks_host`; fall back to
  `~/.databrickscfg`, then `config.databricks_host` as last resort

### After fix

UC-table import works in local dev with only `.env` PAT + host — no CLI login
required.

---

## Fix 3 — Configurable Agentforce UC table + SQL http path

### Symptom

- Dev needs to point at `lkh_dev.ml.parent_messaging_session` but the UI
  defaulted to prod `<catalog>.salesforce.parent_messaging_session`
- `UCTableImportService` hardcoded a prod SQL warehouse http path

### Cause

Default table and http path were baked into the service layer with no env
override for local/dev workspaces.

### Fix

**File:** `core/config.py`

```python
agentforce_uc_table = os.getenv(
    "AGENTFORCE_UC_TABLE",
    "<catalog>.salesforce.parent_messaging_session",
)
```

**File:** `services/uc_table_import_service.py`

- `FORMAT_REGISTRY["agentforce"]["default_table"]` reads `config.agentforce_uc_table`
- Pass `http_path=None` to `AgentforceChatImportService` so it resolves
  `DATABRICKS_SQL_HTTP_PATH` from config (not a hardcoded prod default)

### Required `.env` for dev (example)

```bash
AGENTFORCE_UC_TABLE=lkh_dev.ml.parent_messaging_session
DATABRICKS_SQL_HTTP_PATH=/sql/1.0/warehouses/<your-warehouse-id>
```

### After fix

Agentforce UC import defaults are overridable per environment without code
changes.

---

## Fix 4 — Trace cost column crash (`cost.toFixed is not a function`)

### Symptom

- **UI:** Trace Browser table renders, then React error / blank cost column
- **Browser console:**
  ```
  TypeError: trace.cost.toFixed is not a function
  ```

### Cause

MLflow may return `cost` as a **dict**
(`{ input_cost, output_cost, total_cost }`) instead of a plain number. The UI
called `.toFixed(4)` directly on the raw value.

### Fix

**File:** `services/trace_import_service.py`

- New `_normalize_cost()` — flattens dict or number to `Optional[float]`
- Applied in `_trace_info_to_dict()` and both full-trace builders

**File:** `frontend/src/Components/Monitoring/mlflowTraceAdapter.js`

- New `formatTraceCost(cost)` — handles number or dict on the client as a
  safety net for already-imported traces

**File:** `frontend/src/Components/Monitoring/TraceBrowser.jsx`

- Cost cells use `formatTraceCost(trace.cost)` instead of inline `.toFixed()`

### After fix

Cost column shows `$0.0012` style values or `-` when missing; no table crash.

---

## Fix 5 — Judge Dashboard import dropdown blank / wrong fields

### Symptom

- **UI:** Monitoring → LLM Judge → **Run evaluation** or **Compare versions**
  → import dropdown shows `undefined (?)` or empty labels
- Selecting an import may not match any traces

### Cause

`list_imports()` aggregation returns:

- `_id` (the import_id), `import_name`, `count`

The UI expected the older shape:

- `import_id`, `batch_name`, `trace_count`

### Fix

**File:** `frontend/src/Components/Monitoring/JudgeDashboard.jsx`

Normalize both shapes when rendering import `<MenuItem>` entries:

```jsx
const importId = imp._id ?? imp.import_id;
const importName = imp.import_name ?? imp.batch_name ?? importId;
const traceCount = imp.count ?? imp.trace_count;
```

Applied in both the compare-form and run-form import selectors.

### After fix

Import dropdown shows the correct name and trace count for every batch.

---

## Fix 6 — UC column preview: loading state + error surfacing

### Symptom

- **UI:** Trace Browser → UC import → **Preview columns** → button appears
  dead for 1–2 minutes while the SQL warehouse cold-starts
- On failure, no useful message in the panel

### Cause

`ucDescribe` async thunk had no `pending` / `rejected` handling in Redux;
users could click repeatedly with no feedback.

### Fix

**File:** `frontend/src/Redux/Slice/TraceSlice.js`

- Added `ucDescribing` flag
- `ucDescribe.pending` → `ucDescribing = true`, clear prior result
- `ucDescribe.rejected` → set `{ ok: false, detail: "..." }` from API payload

**File:** `frontend/src/Components/Monitoring/TraceBrowser.jsx`

- Disable preview button while `ucDescribing`
- Button label: `"Previewing… (warehouse may take 1–2 min)"`
- Caption explaining SQL warehouse cold-start delay

### After fix

Users see in-progress state during slow warehouse connects and a readable error
when preview fails.

---

## Fix 7 — Cross-Engine Scores empty after LLM Judge runs

### Symptom

- **UI:** Monitoring → Overview → **Cross-Engine Scores** card shows no data
  after running LLM Judge on imported traces
- Manual `curl` backfill was previously required to populate `eval_results`

### Cause

Two gaps in the eval-results lifecycle:

1. `EvalResultsService.summary()` read `eval_results` as-is — empty collection
   after first deploy / legacy data meant an empty card
2. Single-criterion judge runs wrote to `llm_judge_results` but did **not**
   dual-write to the canonical `eval_results` index (multi-criterion runs
   already did)

`summary()` also treated `NaN` / non-finite floats as valid numbers when
averaging.

### Fix

**File:** `services/eval_results_service.py`

- `summary()`: if `eval_results` is empty, run a one-time idempotent
  `backfill()` before building the roll-up
- Extracted `_summary_from_rows()` with `_is_num()` — only finite int/float
  values contribute to means

**File:** `services/llm_judge_service.py`

- After persisting a single-criterion run, dual-write normalized envelope to
  `eval_results` via `EvalResultsService.record()` (same pattern as
  multi-criterion path)

### After fix

Cross-Engine Scores populates automatically after judge runs; legacy scores
backfill on first summary load without a manual curl.

---

## Fix 8 — LLM Judge model default updated

### Symptom

- Judge runs may fail or use a deprecated model endpoint if
  `ANTHROPIC_LLM` is not set in `.env`

### Fix

**File:** `core/config.py`

```python
antropic_llm = os.getenv("ANTHROPIC_LLM", "databricks-claude-sonnet-4-6")
```

Previously defaulted to `us-anthropic-claude-3-5-sonnet-20241022-v2-0`.

### After fix

New installs pick up the current Databricks-hosted Claude Sonnet 4.6 model;
override with `ANTHROPIC_LLM` in `.env` if needed.

---

## Fix 9 — Track `frontend/dist/` in git (local static serving)

### Symptom

- After `npm run build`, `dist/` was gitignored so teammates couldn't pull a
  pre-built bundle without rebuilding locally

### Fix

**File:** `frontend/.gitignore`

- Stop ignoring `dist/` (use `!dist/` / `!dist/**` negation patterns)
- Keep ignoring `.env.production`

### After fix

Built frontend assets can be committed and served directly by FastAPI on port
8004 without a local npm build step.

---

## Issues observed but not fixed in this session

| Issue | Symptom | Likely cause |
|-------|---------|--------------|
| SQL warehouse cold start | UC preview/import takes 1–2 min first time | Warehouse auto-stop; wait or keep warehouse running |
| Expired PAT | `Invalid access token` on MLflow / SQL | Refresh `DATABRICKS_API_KEY` in `.env` |
| Wrong UC table in dev | Import returns 0 rows or permission error | Set `AGENTFORCE_UC_TABLE` + `DATABRICKS_SQL_HTTP_PATH` for your workspace |
| GTM OAuth still in `.env` | Other services unaffected after Fix 1 | Trace import now forces PAT; Ground Truth uses `pat_workspace_client()` separately |

---

## Local dev setup

MongoDB runs on **Atlas** (not local Docker). Set `MONGO_URI` in `.env` to your
Atlas connection string before starting the app.

### Start the app

From the **repo root**, after any frontend change build the static bundle first:

```bash
cd frontend
npm run build
cd ..
```

Kill any stale server on port 8004, then start FastAPI (serves API + `frontend/dist/`):

```bash
lsof -ti :8004 | xargs kill -9
uvicorn app:app --host 0.0.0.0 --port 8004 --reload
```

Open `http://localhost:8004`.

**Backend-only changes** — skip the frontend build; just kill and restart uvicorn.

**Frontend changes** (`JudgeDashboard.jsx`, `TraceBrowser.jsx`, `TraceSlice.js`,
`mlflowTraceAdapter.js`) — always `npm run build` in `frontend/` before restarting.

---

## How to verify fixes

With the app running at `http://localhost:8004`:

1. **MLflow import:** Monitoring → Trace Browser → Import from MLflow → list
   experiments/traces (no OAuth conflict with GTM creds in `.env`)
2. **UC import:** Set `AGENTFORCE_UC_TABLE` for dev → Preview columns shows
   loading state → columns appear or readable error
3. **Cost column:** Imported traces table renders cost as `$X.XXXX` or `-`
4. **Judge dropdown:** LLM Judge → Run → import list shows name + count
5. **Cross-Engine Scores:** Run a judge evaluation → Monitoring Overview card
   shows `llm_judge` engine scores without manual backfill

---

## Files changed

| File | Type | What changed |
|------|------|--------------|
| `core/config.py` | Backend | `agentforce_uc_table` env var; `antropic_llm` default → `databricks-claude-sonnet-4-6` |
| `services/trace_import_service.py` | Backend | Force PAT for MLflow (`DATABRICKS_TOKEN` + `DATABRICKS_AUTH_TYPE`); `_normalize_cost()` |
| `services/agentforce_chat_import_service.py` | Backend | PAT-from-config before CLI mint; host from `databricks_host` when PAT set |
| `services/uc_table_import_service.py` | Backend | Configurable Agentforce default table; `http_path` from config not hardcoded |
| `services/eval_results_service.py` | Backend | Auto `backfill()` on empty collection; `_is_num()` finite check in summary |
| `services/llm_judge_service.py` | Backend | Dual-write single-criterion runs to `eval_results` |
| `frontend/src/Components/Monitoring/JudgeDashboard.jsx` | Frontend | Import dropdown handles `_id`/`import_id`, `import_name`/`batch_name`, `count`/`trace_count` |
| `frontend/src/Components/Monitoring/TraceBrowser.jsx` | Frontend | `formatTraceCost()`; UC preview loading UX |
| `frontend/src/Components/Monitoring/mlflowTraceAdapter.js` | Frontend | `formatTraceCost()` helper |
| `frontend/src/Redux/Slice/TraceSlice.js` | Frontend | `ucDescribing` state; `ucDescribe` rejected error handling |
| `frontend/.gitignore` | Dev tooling | Track `dist/` for FastAPI static serving |

---

## Related docs

- [Local dev session fixes (Ground Truth / Eval Studio)](./local-dev-session-fixes.md)
- [Developer setup](../developer-setup.md)
- [Troubleshooting](./troubleshooting.md)
