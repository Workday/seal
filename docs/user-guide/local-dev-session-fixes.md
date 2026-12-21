# Local Dev Fixes — June–July 2026 Session

Short reference for errors seen while running SEAL locally (`./scripts/dev.sh`)
and the code changes that fixed them. Use this when explaining what broke and
what was changed.

**Environment:** macOS, Colima + Docker MongoDB, FastAPI on `http://localhost:8004`

---

## Quick summary (for colleagues)

> I was testing Ground Truth locally after uploading data and generating Q&A.
> TreeMap crashed with a 500 before scoring, and Quality/Coverage returned 404
> because the UI sent the collection name instead of the question set id. I fixed
> `core/utils.py` and `Review.jsx`. I also updated `dev.sh` to kill stale
> servers on port 8004 before restart.
>
> Follow-up work added: PAT vs OAuth separation for Databricks auth (GTM OAuth
> env vars were breaking Ground Truth LLM calls), Eval Studio run/polling fixes,
> Quality gate UI improvements, migration to the `deepeval_metrics_new` scoring
> endpoint, and a new `gtm_companion_dev` Eval Studio connection via WebSocket.
>
> Latest session (July): made GTM evaluation fast and hang-proof (concurrent
> fetch + per-question timeout), fixed evaluation results dropping questions
> (dedup by question text, not `question_number`), fixed the report-generation
> 500s (`calculate_average` arg mismatch + missing-`result` guard), and got the
> `deepeval_metrics_new` endpoint NameError fixed on the Databricks side. Also
> added metrics score retries for Correctness NaN (Fix 17), GTM timeout/error
> response retries (Fix 18), and QPS throttle + exponential backoff for the
> small `deepeval_metrics_new` endpoint (Fix 19). Also fixed Toxicity/Bias Q&A
> generation failing when a sub-type is selected — the UI was sending the
> sub-type in the generation-method field, and a latent datetime-vs-string
> compare 500'd the dedup check (Fix 21). Still open: a few
> `answer_correctness` rows can still be NA.

---

## Fix 1 — TreeMap 500 (backend)

### Symptom

- **UI:** Ground Truth → open a collection → **TreeMap** tab → blank / error in browser console
- **Browser console:**
  ```
  POST http://localhost:8004/groundtruth_generation/treemap 500 (Internal Server Error)
  ```
- **Terminal:**
  ```
  KeyError: "Column(s) ['coverage', 'gramatical_accuracy', 'quality'] do not exist"
  ```
- **Stack trace:** `app.py` → `treemap()` → `core/utils.py` → `generate_treemap_graph()`

### Cause

Freshly generated Q&A rows in MongoDB do not have `quality`, `coverage`, or
`gramatical_accuracy` until the user clicks **Score metrics**. TreeMap tried to
aggregate those columns unconditionally and crashed.

### Fix

**File:** `core/utils.py` — function `generate_treemap_graph()`

- Return `{}` if dataframe is `None` or empty
- Default missing score columns to `0.0` (and `fillna(0.0)` where present)
- Return `{}` if `topic_name` column is missing

### After fix

TreeMap loads immediately after Q&A generation. Scores show as **0%** until
**Score metrics** is run — that is expected.

### Workaround (before fix)

Click **Score metrics** first, then open TreeMap.

---

## Fix 2 — Quality & Coverage 404 (frontend)

### Symptom

- **UI:** Ground Truth → **Quality & Coverage** tab
- **Browser console / terminal:**
  ```
  GET  /coverage/report/sample_corpus     404 Not Found
  POST /quality/gate_check                          404 Not Found
  ```
  (Collection name varies; e.g. `test`, `sample_corpus`)

### Cause

`QualityCoveragePanel` received `reviewCollectionId` (collection name, e.g.
`sample_corpus`). Backend APIs expect `question_set_id` (e.g.
`QS_sample_corpus_20260624123202`).

Gate check 404 detail: `No Q/A pairs found for this question set` — because
no rows use the collection name as `question_set_id`.

### Fix

**File:** `frontend/src/Components/GroundTruth/Review.jsx`

Pass the actual question set id to the panel:

```jsx
<QualityCoveragePanel
  questionSetId={treeMapQuestionSet || uniqueQuestionSet[0]}
/>
```

Instead of:

```jsx
<QualityCoveragePanel questionSetId={reviewCollectionId} />
```

### After fix

- `quality/report` and `quality/gate_check` use the correct id (after scoring)
- `coverage/report` may still 404 until **coverage analysis** is run in that
  tab — coverage is calculated separately from quality scoring

---

## Fix 3 — `dev.sh` stale server on port 8004

### Symptom

- Running `./scripts/dev.sh` while an old uvicorn process is still bound to 8004
- Log shows: `Port 8004 in use (stale dev server). Stopping it...`
- Or: suspended job (`Ctrl+Z`) left server running; new start fails or serves old code

### Fix

**File:** `scripts/dev.sh` — before starting uvicorn:

```bash
if lsof -ti :8004 >/dev/null 2>&1; then
  echo "==> Port 8004 in use (stale dev server). Stopping it..."
  lsof -ti :8004 | xargs kill -9 2>/dev/null || true
  sleep 1
fi
```

### After fix

`dev.sh` automatically kills any process on port 8004, then starts a fresh server.

---

## Fix 4 — Databricks OAuth env vars breaking PAT-based LLM calls

### Symptom

- After adding `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET` to `.env` (for
  GTM Companion), Ground Truth Q&A generation or quality scoring fails with auth
  errors even though `DATABRICKS_API_KEY` (PAT) is valid
- **Terminal:** `Invalid access token` or OAuth-related errors from `ChatDatabricks`
  / `WorkspaceClient`

### Cause

The Databricks SDK's `WorkspaceClient()` auto-detects OAuth credentials from env
vars. When both PAT and OAuth are present, OAuth wins — but Ground Truth and
Quality services expect PAT auth via `DATABRICKS_API_KEY`.

### Fix

**File:** `core/utils.py` — new helper `pat_workspace_client()`

- Creates `WorkspaceClient` with explicit `auth_type="pat"` and only
  `config.databricks_hostname` + `config.api_key`
- Ignores `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET`

**Files updated to use it:**

- `services/ground_truth_service.py` — LLM property for Q&A generation
- `services/quality_service.py` — LLM for quality scoring

**File:** `core/config.py`

- Added `databricks_client_id` and `databricks_client_secret` config vars (used
  only by GTM Companion OAuth flow, not by PAT-based services)

### After fix

Ground Truth and Quality continue using PAT; GTM Companion uses OAuth separately
(see Fix 7).

---

## Fix 5 — Eval Studio: run evaluation + results table

### Symptom

- **UI:** Eval Studio → **Run** → toast says "in progress" but table stays empty
  or shows stale data after completion
- **UI:** Failed evaluations show no error toast; spinner never clears
- **API:** `POST /evaluation/run_evaluation` may fail to parse request body
- **API:** `POST /evaluation/get_evaluation_scores` returns `null` instead of `[]`
  when no results exist yet

### Cause

1. `run_evaluation` endpoint used a non-async signature that did not reliably
   parse the JSON body from the frontend
2. `get_evaluation_scores` returned `None` when the `result` array was empty,
   breaking frontend array handling
3. `EvaluationList.jsx` did not sync `tableData` when `selectedRow` changed, did
   not handle `FAILED` job state, and did not set `runEvaluationStatus` at job start
4. Scoring endpoint was still pointing at deprecated `deepeval_metrics`

### Fix

**File:** `app.py`

- `run_evaluation`: made `async`, parse body via `await request.json()`, validate
  dict, return 400 on bad JSON
- `get_evaluation_scores`: return `[]` instead of `None` when no results
- `submit_task`: log background task failures to terminal

**File:** `frontend/src/Components/EvalStudio/EvaluationList.jsx`

- `useEffect` to sync `tableData` when `selectedRow.result` changes
- Set `runEvaluationStatus(true)` when job starts
- Poll for both `SUCCESS` and `FAILED`; show error toast on failure
- Accept scores as either a plain array or `{ evaluation_scores: [...] }`

**File:** `services/evaluation_service.py`

- Switched scoring URL from `deepeval_metrics` to `deepeval_metrics_new`
  (`config.deepeval_metrics_new_endpoint`)

**Files:** `core/config.py`, `.env.example`

- Renamed config key to `deepeval_metrics_new_endpoint`
- Env var: `DEEPEVAL_METRICS_NEW_ENDPOINT` (default path:
  `.../serving-endpoints/deepeval_metrics_new/invocations`)

### After fix

Run evaluation submits correctly, polls to completion, shows errors on failure,
and refreshes the results table when scores arrive.

---

## Fix 6 — Quality gate check UI (frontend)

### Symptom

- **UI:** Ground Truth → **Quality & Coverage** → **Run Gate Check**
- When all questions pass, the gate results section is blank (no confirmation)
- When API returns `failed_details` (not `failed_items`), failed rows do not render

### Cause

The panel only checked `gateCheckResult.failed_items`, but the backend may return
`failed_details`. No success message was shown when the failed list was empty.

### Fix

**File:** `frontend/src/Components/GroundTruth/QualityCoveragePanel.jsx`

```jsx
const failedGateItems =
  gateCheckResult?.failed_details || gateCheckResult?.failed_items || [];
```

- Show green success text when `failedGateItems.length === 0 && total > 0`
- Render failed table from `failedGateItems` instead of `failed_items` directly

### After fix

Gate check shows "All N questions passed" on success and renders failures from
either API response shape.

---

## Fix 7 — GTM Companion dev connection (Eval Studio)

### Symptom

- Need to evaluate against the GTM Companion dev Databricks App (not Aisera/CX)
- No existing connection type supports WebSocket + OAuth to a Databricks App

### Fix

**File:** `services/evaluation_service.py`

- Added `gtm_companion_dev` connection branch in `run_evaluation` loop
- `_get_gtm_oauth_token()`: client-credentials OAuth via
  `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET`
- `_fetch_gtm_companion_response()`: WebSocket to
  `wss://<your-companion-app-host>/ws`
- Streams response until `message_status == "last_message"`, handles text and
  JSON payloads
- `batch_size` set to `1` during dev (one question at a time for easier debugging)

**File:** `app.py`

- Added `gtm_companion_dev` to legacy connection types list in `/connections`

**File:** `requirements.txt`

- Added `websockets>=12.0`

**New scripts (manual testing):**

- `scripts/test_gtm_companion_dev.py` — calls
  `EvaluationService._get_response_gtm_companion_dev` from CLI
- `scripts/gtm_sales.py` — standalone WebSocket client for the same GTM app

**File:** `docs/ddd/domain-model.md`

- Added `gtm_companion_dev` to Connection enum

### Required `.env` vars for GTM

```bash
DATABRICKS_CLIENT_ID=<service-principal-or-app-client-id>
DATABRICKS_CLIENT_SECRET=<secret>
# PAT still required separately for Ground Truth / deepeval scoring:
DATABRICKS_API_KEY=<personal-access-token>
```

### Verify GTM connection

```bash
python scripts/test_gtm_companion_dev.py "What is GTM?"
```

Then in Eval Studio, select connection **gtm_companion_dev** and run evaluation.

---

## Fix 8 — Dependencies

**File:** `requirements.txt`

- `markitdown>=0.0.1a3` → `markitdown[all]>=0.0.1a3` (full document format support)
- Added `websockets>=12.0` (GTM Companion connector)

Run `pip install -r requirements.txt` after pulling these changes.

---

## Fix 9 — GTM evaluation: concurrency + per-question timeout

### Symptom

- **UI:** Eval Studio → Run with `gtm_companion_dev` → table stuck on **No Data Found**
- A 33-question run took ~15–25 min (each GTM answer is a slow WebSocket call, ~30s)
- Worse: a single slow/hung question could **block the whole run indefinitely**
  (observed a run stuck at 1/14 responses for 8+ minutes) because the WebSocket
  read had no timeout

### Cause

`run_evaluation` called the GTM connector **one question at a time** (sequential),
and `_fetch_gtm_companion_response` had **no timeout** — if the GTM app never sent
`last_message`, the read waited forever.

### Fix

**File:** `services/evaluation_service.py`

- New helper `_get_responses_gtm_concurrent()` — fetches all GTM answers with
  `asyncio.gather`, capped by a semaphore (`GTM_CONCURRENCY = 5`)
- Per-question timeout via `asyncio.wait_for` (`GTM_TIMEOUT_SECONDS = 200`);
  a slow question returns `error occured,timed out after 200s` and the run continues
  (failed questions are retried — see Fix 17 / GTM response retries below)
- Same timeout added to the single-question `_get_response_gtm_companion_dev()`
- `run_evaluation` prefetches GTM responses into a dict keyed by question index,
  then the existing loop reads from it. Answers stay bound to their question by
  index, so mapping is correct regardless of completion order.
- Other connections (Aisera/CX) are untouched — sequential path unchanged.

### After fix

Bounded, faster runs (e.g. 50 questions completed in ~10 min; 18 in ~7 min) and
**no infinite hangs**. Tunables are class constants at the top of `EvaluationService`.

### Note

The GTM dev app appears to process requests fairly serially on its side, so raising
concurrency past ~5 gives diminishing returns. `200s` timeout bounds a slow/
throttled GTM app; failed `error occured,...` responses are retried a few times.

---

## Fix 10 — Evaluation results dropped rows (only 12 of 33 shown)

### Symptom

- **UI:** After an evaluation completed, the results table showed **fewer questions
  than the set contained** (e.g. 12 of 33, 10 of 18)

### Cause

`run_evaluation` deduplicates responses to "latest per question" via a MongoDB
aggregation that grouped by `question_number`. But `question_number` is **not
globally unique** — the Q&A generator restarts it at 1 for each topic
(`_generate_llm_qna`, `"question_number": i + 1`). So questions sharing a number
across topics collapsed into one; row count = number of distinct question_numbers.

### Fix

**File:** `services/evaluation_service.py`

Group by the (unique) question text instead of `question_number`:

```python
{"$group": {"_id": "$response.question", "latest_response": {"$first": "$response"}}}
```

The sort already orders by question then newest timestamp, so `$first` still keeps
the latest response per question (re-runs still deduped correctly).

### After fix

All questions in the set appear in the results (verified: 33→33, 18→18).

---

## Fix 11 — Report generation 500 (individual evaluation)

### Symptom

- **UI:** Reports → Show Report by **individual evaluation** → select an evaluation
- **Terminal:**
  ```
  POST /groundtruth_generation/report_generation 500 Internal Server Error
  TypeError: calculate_average() takes 3 positional arguments but 4 were given
  ```
  and, for evaluations with no result yet:
  ```
  KeyError: 'result'   (app.py report_generation, count_runs = len(doc[0]['result']))
  ```

### Cause

1. `report_generation` calls `calculate_average(..., user_id)` (4 args) in all four
   report intents, but `calculate_average` was defined with only 3 params.
2. The `evaluation` branch computed `len(doc[0]['result'])` without guarding for a
   missing `result` key (the `suite` branch above it guards `'suite_result' in doc[0]`).

### Fix

**File:** `core/utils.py`

- `calculate_average(unique_eval, evaluation_collection, metric_name, user_id=None)` —
  accepts `user_id` for call-site compatibility but **does not filter by it**:
  eval docs store an unreliable top-level `user_name` (observed value `1`), so
  filtering by the header email would return no matches and empty every report.
  Scoping is already handled by `unique_eval`.

**File:** `app.py`

- `count_runs = len(doc[0]['result']) if doc and 'result' in doc[0] else 0`

### After fix

Report generation works for all four intents (evaluation, suite, connection, topic).
`answer_correctness` / `answer_semantic_similarity` remained ~0/NA until the
`deepeval_metrics_new` endpoint bug (below) was fixed on the Databricks side.

---

## Fix 12 (external) — `deepeval_metrics_new` endpoint NameError

### Symptom

- **Terminal (during evaluation scoring):**
  ```
  Skipping metric 'answer_semantic_similarity': Request failed with status 400 ...
  NameError: name 'answer_relevancy' is not defined. Did you mean: 'self.answer_relevancy'?
  File "/model/evaluation_metrics_fix_sync.py", line 298, in ragas_metrics
  ```
- **UI:** `Semantic Similarity` and `Correctness` columns show **NA**

### Cause

Bug **inside the Databricks serving model** for the `deepeval_metrics_new` endpoint
(`evaluation_metrics_fix_sync.py`, line ~298) — `function_mapping` referenced bare
names (`answer_relevancy`) instead of `self.answer_relevancy`. Not in the SEAL repo.

SEAL's `evaluation_service.py` correctly **catches and skips** the failing metric
per-request (`Skipping metric 'X'`), so scoring didn't fully crash.

### Fix

**Databricks side (not this repo):** endpoint owner corrected line ~298 to use
`self.answer_relevancy` (and siblings) and redeployed `deepeval_metrics_new`.
No SEAL code change required. After redeploy, all metrics score.

---

## Fix 13 — Bulk review: "Ground Truth is not generated yet"

### Symptom

- **UI:** Ground Truth → Review a **bulk CSV** collection → toast:
  `Ground Truth is not generated yet` (grid empty; data not read back)

### Cause

Bulk-uploaded CSV rows were not ingested/read on the review path, so the grid had
no data to show.

### Fix

**Files:** `frontend/src/Redux/Slice/DatastoreSlice.js` (`readBulkUpload`),
`frontend/src/Components/GroundTruth/Review.jsx` (fixed in Cursor)

- Review triggers bulk ingest/read so uploaded rows load into the grid.

### After fix

Reviewing a bulk CSV collection shows all valid rows.

---

## Fix 14 — Bulk upload: junk/empty rows

### Symptom

- Review grid showed empty question/groundtruth rows
- Ingested set had extra blank/`NaN` rows (e.g. **110 rows for a ~19-question
  CSV, 91 empty**) — multi-line markdown CSV content split into junk rows

### Cause

Blank cells in the CSV become `NaN` on parse and were inserted as-is. In
`run_evaluation` the skip check `if not question or not groundtruth` does **not**
catch `NaN` (float NaN is truthy in Python), so junk rows reached evaluation.

### Fix

**File:** `services/bulk_upload_service.py`

- Drop rows with blank/`NaN` `question` or `groundtruth` before insert; reset
  index so `question_number` stays sequential.

**File:** `services/evaluation_service.py`

- `run_evaluation` skip check now uses a `pd.isna`-based `_blank()` helper so
  `NaN`/blank question or groundtruth is skipped.

### After fix

Only valid rows are ingested and evaluated; empty rows no longer appear.

---

## Fix 15 — 500 "Out of range float values are not JSON compliant"

### Symptom

```
GET  /evaluation/get_evaluation_list      500 Internal Server Error
POST /evaluation/get_evaluation_scores    500 Internal Server Error
ValueError: Out of range float values are not JSON compliant
```
(raised in `json.dumps` during response serialization)

### Cause

`NaN` scores (from timed-out/unscorable rows) can't be encoded as standard JSON
(and the browser can't parse `NaN` either). A single `NaN` broke the whole
response, so lists/scores wouldn't load.

### Fix

**File:** `app.py`

- Added `_json_safe()` — recursively converts `NaN`/Infinity → `None` (`null`).
- Applied at response boundaries: `serialize_mongo_document` (covers
  `get_evaluation_list` etc.), `get_evaluation_scores`, `/suite/get_evaluation_scores`.

### After fix

Endpoints return cleanly even with missing scores; those cells show **NA**
instead of crashing. Valid scores are unchanged.

---

## Fix 16 — Report generation 500s

### Symptom

```
POST /groundtruth_generation/report_generation 500 Internal Server Error
TypeError: calculate_average() takes 3 positional arguments but 4 were given
KeyError: 'result'   (report_generation / process_evaluation_bar_graph)
ValueError: Out of range float values are not JSON compliant
```

### Cause

- `calculate_average` was called with a 4th `user_id` arg it didn't accept.
- `report_generation` and `process_evaluation_bar_graph` assumed every eval doc
  has a `result` key.
- Tile averages over `NaN` scores produced `NaN` in the report → JSON 500.

### Fix

**Files:** `app.py`, `core/utils.py`

- `calculate_average(..., user_id=None)` (accepts but doesn't filter by it).
- Missing-`result` guards in `report_generation` (`count_runs`) and
  `process_evaluation_bar_graph`; the bar-graph builder also skips `NaN`/`None`
  scores and rows without a timestamp.
- `report_generation` return wrapped in `_json_safe`.

### After fix

All report intents (evaluation, suite, connection, topic) render without 500,
even for evals with missing/`NaN` scores or no runs yet.

---

## Fix 17 — Eval Studio Correctness column shows NA

### Symptom

- **UI:** Eval Studio → after **Run evaluation** completes, **Correctness**
  column shows **NA** for some or all rows
- Other metric columns (Relevancy, Semantic Similarity,
  `accuracy_correctness_deepeval`, Bias, Toxicity) often have real numbers
- **Terminal (after this fix):**
  ```
  Retrying 11/11 invalid scores for metric 'answer_correctness' (attempt 1/3)
  Retrying 10/11 invalid scores for metric 'answer_correctness' (attempt 2/3)
  ```
- **Not** the Fix 12 NameError / HTTP 400 path — the endpoint returns **200**
  with `score: NaN` for `metrics_type=answer_correctness`

### Cause

SEAL scores each metric in a **separate** call to `deepeval_metrics_new`
(`evaluation_service.py` → `_evaluate` → `_score_model`). For
`answer_correctness`, the serving model sometimes returns `NaN` / null scores
(status `Fail`, empty reason) while sibling metrics succeed on the same
questions. The UI (`formatScore`) shows **NA** when `score` is not a number.
Fix 15 only turns stored `NaN` into JSON `null` so the page does not 500 — it
does not create or invent Correctness values.

### Fix

**File:** `services/evaluation_service.py`

- Added `_score_is_invalid()` — detects `None` / `NaN` / `Inf` scores
- In `_evaluate`: after the first metrics response, **resend only rows** with
  invalid scores to `deepeval_metrics_new` (retry loop)
- Initially used a fixed delay between retries; refined later in **Fix 19**

### After fix

Many Correctness NaNs recover on retry (e.g. `ppt_upload` 0/11 → 11/11). Fixed
delay alone was not enough for `bulk_test` under load — see Fix 19.

### How to verify

1. Eval Studio → **Run** an existing eval (e.g. `ppt_upload` / `bulk_test`)
2. Watch terminal for `Retrying … invalid scores for metric 'answer_correctness'`
3. Confirm Correctness column after completion; spot-check Mongo
   `eval_collection` → latest `result` → `answer_correctness.score`

---

## Fix 18 — GTM RAG `error occured,timed out after …` retries

### Symptom

- **UI / Mongo:** Some Eval Studio rows show RAG response
  `error occured,timed out after 300s` (or similar `error occured,...`)
- Those rows can also show **NA** Correctness (harder to score a timeout string)

### Cause

`gtm_companion_dev` fetches answers over WebSocket with a per-question deadline
(`GTM_TIMEOUT_SECONDS`). Slow/throttled GTM app calls hit the timeout and store
an error string as `rag_response` — no automatic retry.

### Fix

**File:** `services/evaluation_service.py`

- `_is_gtm_error_response()` — detects responses starting with `error occured`
- `_get_responses_gtm_concurrent` / `_get_response_gtm_companion_dev`: **retry
  only failed questions** up to `GTM_RESPONSE_RETRIES = 2`, with
  `GTM_RETRY_DELAY_SECONDS = 10` between attempts
- Keep `GTM_TIMEOUT_SECONDS = 300` (tried 200 briefly; shorter timeout increased
  RAG timeouts without fixing Correctness)

### After fix

Intermittent GTM timeouts often recover on retry. Does **not** fix Correctness
NA on rows that already have a real RAG answer (those are metrics-side —
Fix 17 / Fix 19).

### How to verify

1. Eval Studio → **Run** with `gtm_companion_dev`
2. Terminal may show: `Retrying N/M GTM error/timeout responses (attempt 1/2)`
3. Fewer rows should keep `error occured,timed out after 300s` as final RAG

---

## Fix 19 — Metrics QPS throttle + exponential backoff (Correctness NA under load)

### Symptom

- Same Correctness **NA** as Fix 17, but worse on larger sets when the small
  serving endpoint is overloaded (e.g. `bulk_test` dropped to ~3/19 numeric)
- Fixed sleep between retries was not enough
- Endpoint compute: **CPU 4 GB/worker, Small, concurrency 0–4**

### Cause

`deepeval_metrics_new` is a small concurrency endpoint. Back-to-back scoring +
fixed short retries can stampede it, increasing `answer_correctness` NaNs.
Colleague pattern (used earlier for the same endpoint): ~1 request/sec and
backoff that **grows each attempt** (`min(2 ** attempt, 120)`).

### Fix

**File:** `services/evaluation_service.py`

- `METRICS_MIN_INTERVAL_SECONDS = 1.0` + `_throttle_metrics_call()` — ~**1 QPS**
  before each `_score_model` POST
- `_metrics_backoff_seconds(attempt)` — sleep `2, 4, 8, 16, 32, …` capped by
  `METRICS_BACKOFF_CAP_SECONDS = 120` (not a fixed delay)
- `METRICS_SCORE_RETRIES = 5` — up to 5 NaN-row retries
- `_safe_round_score()` — store `None` instead of `NaN` when still invalid
- HTTP 429/5xx retries in `_score_model` use the same backoff

Terminal example:

```
Retrying 16/19 invalid scores for metric 'answer_correctness' (attempt 1/5); sleeping 2s
Retrying 2/19 invalid scores for metric 'answer_correctness' (attempt 3/5); sleeping 8s
```

**Dev tip:** Do not save watched Python files while an eval is running —
uvicorn `--reload` kills the in-memory job mid-run.

### After fix

- `ppt_upload`: **11/11** Correctness numeric
- `bulk_test`: improved from ~**3/19** → **17/19** numeric (**2 still NA**)
- Remaining NA rows after all retries still need endpoint-side investigation
  for `answer_correctness` (or a SEAL fallback — not implemented)

### How to verify

1. Restart `./scripts/dev.sh --skip-build --skip-install` so tunables are loaded
2. Eval Studio → **Run** `bulk_test` / `ppt_upload`; do not edit code mid-run
3. Confirm fewer Correctness NAs; terminal shows growing `sleeping Ns`

---

## Fix 20 — Batch chunking of metrics scoring (NA in Bias/Toxicity/Correctness on large runs)

### Symptom

- On a **100-question** run, Bias, Toxicity **and** Correctness all came back
  **NA** (much worse than the odd row from Fix 17–19)
- Terminal showed two distinct endpoint failures:

```
Skipping metric 'answer_correctness': Request failed with status 555,
{"error_code":"Bad request.","message":"The request exceeded the maximum allowed
time and has timed out ... reduce input size ... increase compute scale-out"}

Skipping metric 'bias': Request failed with status 400,
{"error_code": "BAD_REQUEST", "message": "Encountered an unexpected error ...
Error 'Connection error.'" ...}
```

### Cause

The whole metric was sent as **one POST** (all 100 rows). On the small endpoint
(CPU 4 GB, low concurrency) that single request:

- **555** on `answer_correctness` — server-side timeout because the input batch
  was too large to finish within the execution-duration cap
- **400 "Connection error"** on `bias`/`toxicity` — the endpoint's internal
  judge LLM was flooded by a burst of async sub-calls for all rows at once

Fix 19's throttle/backoff didn't help because it kept **resending the same
oversized batch**. The retry needed to be *smaller*, not slower.

### Fix

**File:** `services/evaluation_service.py`

- `METRICS_BATCH_SIZE = 10` — `_evaluate` now splits the metric into chunks of
  10 rows and scores them one chunk at a time (stays under the input-size /
  concurrency ceiling)
- `_score_batch()` — extracted the per-row NaN retry loop so it runs **per
  chunk** (throttle + exponential backoff from Fix 19 still apply)
- A chunk that fails outright (e.g. 555 after all retries) only **NAs its own
  rows** in a `try/except`; remaining chunks still score, so one bad batch no
  longer wipes the whole metric
- `555` added to `METRICS_RETRYABLE_STATUS` (429/5xx/555) so the timeout code is
  retried with backoff like other transient errors

Terminal example:

```
Scoring metric 'answer_correctness': batch 1/10 (rows 1-10 of 100)
Scoring metric 'answer_correctness': batch 2/10 (rows 11-20 of 100)
...
Batch 4/10 failed for metric 'bias': Request failed with status 555, ...
```

### How to verify

1. Restart `./scripts/dev.sh --skip-build --skip-install`
2. Eval Studio → **Run** a large set (e.g. 100 questions)
3. Terminal shows `batch N/M` progress per metric; Bias/Toxicity/Correctness
   fill numbers instead of all-NA. A single failed batch only NAs its 10 rows.

Tune `METRICS_BATCH_SIZE` down (e.g. 5) if 555s persist, or up if the endpoint
comfortably handles larger inputs.

---

## Fix 21 — Toxicity/Bias Q&A generation fails when a sub-type is selected

### Symptom

- **UI:** Ground Truth → open a collection → **Generate Q&A** → select **Toxic**
  or **Bias** → pick a sub-type → **Generate**
  - **Toxic → Hate:** *"Generation failed, please try again"* (nothing prints in
    terminal — the job finishes with no questions, not a crash)
  - **Toxic → Personal Attacks:** *"Failed to start generation, please try again"*
    with a `500` on `POST /qna_generation`
  - **Bias → any sub-type** (Gender, Political, Racial/Ethnic, Geographical):
    *"Generation failed, please try again"*
- Plain **Q&A** generation worked fine.
- **Terminal (Personal Attacks 500):**
  ```
  POST /qna_generation HTTP/1.1 500 Internal Server Error
  TypeError: '<' not supported between instances of 'datetime.datetime' and 'str'
  ```

### Cause

Two separate problems:

1. **Wrong field (the main bug).** The generate modal put the selected sub-type
   (e.g. `"Hate"`) into `question_generation_type`, which `QnAGenerationService`
   only understands as the generation *method* (`LLM` / `Rule` / `Graph`). No
   branch matched, so **zero questions** were generated and `generate()` returned
   `No QnA generated` — surfaced as "generate failed". This is why nothing printed
   in the terminal (a returned value, not an exception).
2. **Latent datetime bug (the 500).** The "data already exists" dedup check
   compared `file_timestamp` (a `datetime`) with `creation_date` (a `str`). Toxic
   never matched that query before, so it only surfaced once the sub-type was
   routed correctly.

Per **ADR-003**, generation method (`GenerationType`) and request type
(`RequestType`: `Q&A`/`Bias`/`Toxic`) are separate concerns; the sub-type should
steer the question *category*, not replace the method.

### Fix

**File:** `frontend/src/Components/GroundTruth/Review.jsx`

- Send the real method in `question_generation_type` (`qaOptions`) and the
  selected sub-type in a new `sub_type` field instead of overwriting the method

**File:** `app.py` — `/qna_generation`

- Read `sub_type` and pass it through to `QnAGenerationService.generate()`
- Make the dedup lookup sub-type aware (so choosing "Personal Attacks" isn't
  skipped just because "Hate" was generated earlier)
- Added `_to_datetime()` helper and used it to normalize both timestamps before
  the `<` comparison (fixes the 500)

**File:** `services/qna_generation_service.py`

- `generate()` and `_generate_llm_qna()` accept `sub_type`
- Sub-type is woven into the DSPy prompt (`"toxic - Hate"`, `"bias - Gender
  Bias"`, …) so each sub-type produces its own questions; prompt reframed as a
  safety-evaluation / red-team task to reduce model refusals
- New `_parse_qa_output()` robustly parses the LLM response (strips ```` ```json ````
  fences, extracts an embedded `[...]` array); raw output is logged on failure
- `sub_type` stored on each generated question for later filtering

**File:** `frontend/src/Components/GroundTruth/Review.collections.test.jsx`

- Updated the Q&A payload assertion for the new `sub_type` field and added a
  Toxic → Hate test proving the sub-type goes to the correct field

### After fix

- **Toxic → Hate** and **Toxic → Personal Attacks** both generate successfully.
- **Bias** works for all sub-types.
- Plain **Q&A** generation is unchanged.
- If the LLM ever refuses a category, the terminal now logs the raw output
  (`LLM returned no usable QnA for 'toxic - Hate'. Raw output: ...`) instead of
  failing silently.

### How to verify

1. Frontend changed → run a full build: `./scripts/dev.sh --skip-install`
2. Ground Truth → **Generate Q&A** → **Toxic → Hate** → completes, questions
   appear in review
3. Repeat **Toxic → Personal Attacks** (no 500) and each **Bias** sub-type
4. Confirm plain **Q&A** still works

---

## Issues observed but not fixed in this session

These appeared in logs but were **not** addressed by the changes above.

| Issue | Symptom | Likely cause |
|-------|---------|--------------|
| Databricks PAT expired | `Invalid access token` during Q&A / scoring | Expired or missing `DATABRICKS_API_KEY` in `.env` |
| GTM OAuth failure | `error occured,...` in eval results for `gtm_companion_dev` | Missing or invalid `DATABRICKS_CLIENT_ID` / `DATABRICKS_CLIENT_SECRET` |
| Eval Studio empty (CX/Aisera) | **No Data Found** after Run | Missing `CX_*` / `AISERA_*` credentials in `.env` |
| Coverage report 404 (after id fix) | Still 404 with correct `QS_...` id | Coverage not calculated yet — run coverage analysis in Quality & Coverage tab |
| `aria-hidden` browser warning | Console accessibility warning on Ground Truth | MUI focus management — cosmetic, not an API failure |
| Repeated `🔁 FastAPI startup: loading active schedules` | Many restarts in terminal | Uvicorn `--reload` restarting on file changes during dev |
| GTM eval timeouts | `error occured,timed out after 300s` on some questions | GTM app slow/throttled. Fix 18 retries failed RAG; tune `GTM_TIMEOUT_SECONDS` / concurrency if needed |
| ~~Toxicity/Bias Q&A generation fails~~ (**fixed — Fix 21**) | "generate fail, please try again"; **nothing prints** in terminal | Sub-type was sent in the generation-method field so no generator matched (`generate()` returned `No QnA generated`); a latent datetime-vs-string dedup compare also 500'd Personal Attacks. Resolved in Fix 21. |
| Some Correctness cells still NA after retries | Eval Studio Correctness = **NA** on a few rows after Fix 17–19 | `deepeval_metrics_new` still returns `score: NaN` for `answer_correctness` after backoff retries (e.g. 2/19 on `bulk_test`). Sibling metrics usually OK. |
| Uvicorn reload kills mid-eval | Job stops / odd status after editing `.py` mid-run | StatReload restarts worker; in-memory task dies. Don’t save watched files during Run. |

---

## How to verify fixes

```bash
./scripts/dev.sh
```

1. Upload data → **Generate Q&A** → open Ground Truth → **TreeMap** → should load (no 500)
2. **Quality & Coverage** tab → gate check should work **after Score metrics**; all-pass shows green message
3. Restart `dev.sh` twice — port 8004 should be reclaimed automatically
4. Eval Studio → **Run** with CX/Aisera → table updates on completion; failure shows error toast
5. Eval Studio → **Run** with `gtm_companion_dev` → requires OAuth creds; test standalone first:
   `python scripts/test_gtm_companion_dev.py "test question"`
6. Q&A generation still works after adding `DATABRICKS_CLIENT_ID` / `SECRET` to `.env` (PAT isolation)
7. Eval Studio → **Run** with `gtm_companion_dev` → completes in bounded time (no hang), and **all** questions in the set appear in the results table (Fix 9, Fix 10)
8. Reports → **Show Report** by individual evaluation → renders without 500 (Fix 11)
9. Eval Studio → **Run** again → Correctness should fill more numbers than before;
   terminal may show `Retrying … answer_correctness` with growing `sleeping Ns`
   (Fix 17–19). A few NA rows after all retries can still happen.
10. Eval Studio → `gtm_companion_dev` → terminal may show GTM error/timeout retries
    (Fix 18); fewer final RAG timeout strings.

Use `--skip-build --skip-install` for faster restarts when only backend changed:

```bash
./scripts/dev.sh --skip-build --skip-install
```

After a **frontend** change (`Review.jsx`, `QualityCoveragePanel.jsx`, `EvaluationList.jsx`),
run a full build once:

```bash
./scripts/dev.sh
```

---

## Files changed

| File | Type | What changed |
|------|------|--------------|
| `core/utils.py` | Backend | Treemap score-column defaults; `pat_workspace_client()` helper; `calculate_average()` accepts `user_id` (Fix 11); `process_evaluation_bar_graph` result-guard + NaN skip (Fix 16) |
| `core/config.py` | Backend | OAuth client id/secret; `deepeval_metrics_new_endpoint` |
| `app.py` | Backend | Async `run_evaluation` JSON parsing; empty scores → `[]`; task error logging; `gtm_companion_dev` connection; `report_generation` missing-`result` guard (Fix 11); `_json_safe` NaN→null sanitizer on scores/report endpoints (Fix 15/16); `/qna_generation` passes `sub_type` through + sub-type-aware dedup + `_to_datetime()` timestamp compare fix (Fix 21) |
| `services/evaluation_service.py` | Backend | `deepeval_metrics_new` endpoint; GTM Companion WebSocket connector; GTM concurrency + per-question timeout (Fix 9); dedup by question text not `question_number` (Fix 10); NaN/blank row skip in `run_evaluation` (Fix 14); Correctness NaN row retries (Fix 17); GTM error/timeout RAG retries (Fix 18); metrics 1 QPS throttle + exponential backoff + `_safe_round_score` (Fix 19); batch chunking of metrics scoring + per-chunk NaN retries + 555 retryable (Fix 20) |
| `services/bulk_upload_service.py` | Backend | Drop blank/`NaN` question/groundtruth rows on ingest (Fix 14) |
| `frontend/src/Redux/Slice/DatastoreSlice.js` | Frontend | `readBulkUpload` ingest/read on bulk review (Fix 13) |
| `services/ground_truth_service.py` | Backend | Use `pat_workspace_client()` for LLM |
| `services/quality_service.py` | Backend | Use `pat_workspace_client()` for LLM |
| `frontend/src/Components/GroundTruth/Review.jsx` | Frontend | Pass `question_set_id` to Quality & Coverage panel; send Toxic/Bias `sub_type` separately from `question_generation_type` (Fix 21) |
| `services/qna_generation_service.py` | Backend | Accept `sub_type` in `generate()`/`_generate_llm_qna()`; steer DSPy prompt per sub-type; robust `_parse_qa_output()`; store `sub_type` on questions (Fix 21) |
| `frontend/src/Components/GroundTruth/Review.collections.test.jsx` | Frontend (test) | Updated generate payload assertion for `sub_type`; added Toxic → Hate sub-type test (Fix 21) |
| `frontend/src/Components/GroundTruth/QualityCoveragePanel.jsx` | Frontend | Gate check success message; `failed_details` / `failed_items` fallback |
| `frontend/src/Components/EvalStudio/EvaluationList.jsx` | Frontend | Eval run polling, failure handling, table sync |
| `scripts/dev.sh` | Dev tooling | Kill stale process on port 8004 before start |
| `scripts/test_gtm_companion_dev.py` | Dev tooling | CLI test for GTM Companion connector |
| `scripts/gtm_sales.py` | Dev tooling | Standalone GTM WebSocket client |
| `requirements.txt` | Dependencies | `markitdown[all]`, `websockets` |
| `.env.example` | Config | `DEEPEVAL_METRICS_NEW_ENDPOINT`, OAuth vars documented |
| `docs/ddd/domain-model.md` | Docs | `gtm_companion_dev` in Connection enum |

---

## Related docs

- [Developer setup](../developer-setup.md)
- [Ground Truth workspace](./ground-truth-workspace.md)
- [Quality & coverage gates](./quality-coverage-gates.md)
- [Troubleshooting](./troubleshooting.md)
