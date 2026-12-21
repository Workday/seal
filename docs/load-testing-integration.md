# Load Testing Integration

## What this is

Load testing points a ground-truth question set at a target host and
simulates multiple concurrent users sending those questions — measuring
response timing (TTFT, inter-token latency, total time, success/failure)
— without depending on an external Databricks job.

## Why it isn't a straight copy

`feature/prompt-manager` was built on an older, incompatible code layout: a
top-level `app.py`/`config.py`/`mongo_db.py` with a separate `routes/`
package, a standalone Questions CRUD feature, and a Databricks *job*
(`jobs/run-now`) that did the actual load generation outside this repo.

`v2`'s current architecture is different: one monolithic `app.py` with thin
route handlers delegating to `services/*.py` classes, `core/config.py`
(pydantic-style per-environment settings), and a Redux Toolkit
(`createAsyncThunk` + axios) frontend — no `routes/` package, no
react-query/zustand, no existing pattern of triggering Databricks jobs.

So the feature was re-implemented to fit `v2`'s conventions rather than
copied as-is.

## Key design decisions

- **No Databricks job.** The old branch triggered a Databricks job
  (`jobs/run-now`) to actually generate load. `v2` doesn't trigger Databricks
  jobs anywhere else, and no such job's ID was available for `v2`'s
  environment. Per explicit request, load generation instead runs
  **in-process**, inside this app's own backend (a background thread per
  load test run).
- **Reused existing question sets.** The old branch had a separate Questions
  CRUD feature (its own Mongo collection) just to pick a question set for
  load testing. Instead, the picker reuses `v2`'s existing ground-truth
  question sets (`generated_qna`, grouped by `question_set_id`) — no new
  CRUD feature.
- **Real request protocol, not a generic guess.** An initial version sent a
  generic `POST {"question": ...}` over plain HTTP — this failed against
  real targets (Databricks Apps like GTM Companion), which require a
  WebSocket connection, a Databricks OAuth token, and a specific streaming
  message protocol. The real protocol and its chunk-classification rules
  (how to tell a real token apart from a "Working..." status message, the
  aggregated duplicate, and the end-of-stream signal) were taken from an
  existing local reference notebook (`chat_metrics.ipynb`, a previously
  working load-test script from another project) and ported in, using
  the same OAuth client-credentials flow `evaluation_service.py` already
  uses for GTM Companion (instead of that notebook's manually-copied browser
  cookie, which isn't viable from a server).
- **Timeouts.** A WebSocket connect timeout (20s) and an overall per-request
  timeout (180s) were added after a real test run hung indefinitely with no
  error — without them, a stuck connection blocks forever with no feedback.

## Files created

- `services/load_test_service.py` — `LoadTestService`: create/list/get/poll/cancel
  a load test; runs the load in-process via a background thread per test,
  opening one WebSocket per simulated request, authenticating with a
  Databricks OAuth token, and classifying streamed chunks into
  TTFT/inter-token/total/complete timings.
- `frontend/src/Redux/Slice/LoadTestSlice.js` — Redux Toolkit slice
  (`createAsyncThunk` + axios, matching `MonitoringSlice.js`'s convention)
  for question-sets, list, detail, create, poll, cancel.
- `frontend/src/Components/LoadTest/`
  - `LoadTest.jsx` — container (switches between list / new-test form / detail
    based on route)
  - `LoadTestList.jsx` — table of past/running tests, auto-polls running ones
  - `LoadTestForm.jsx` — new-test form (host, question set, users,
    requests/user, ramp-up)
  - `LoadTestDetail.jsx` — single test's config, summary, error, and
    per-request results table
  - `ConcurrencyChart.jsx` — TTFT vs. concurrency line chart (recharts)
  - `LifecycleGantt.jsx` — per-request waiting/streaming timeline (recharts)
  - `MetricsTable.jsx` — min/avg/p50/p95/p99/max/count for TTFT, total
    response, inter-token, tokens/sec

## Files modified

- `core/config.py` — added `load_tests_collection = "load_tests"`
- `app.py` — added 6 endpoints under `/api/load-tests/*` (list, create,
  get, poll, cancel, question-sets), imported `LoadTestService`
- `frontend/src/App.jsx` — added `/load-test`, `/load-test/new`,
  `/load-test/:loadTestId` routes
- `frontend/src/Components/Navbar.jsx` — added a "Load Test" nav entry
- `frontend/src/Redux/Store/index.js` — registered `loadTestSlice`

## Mongo collections used

- `generated_qna` (`config.collection_name`) — read-only; source of question
  sets and the actual question text sent as load.
- `load_tests` (`config.load_tests_collection`) — read/write; one document
  per test run (config, status, results). Same collection name the old
  branch used — this database already contained 19 historical records from
  when the old branch's Databricks-job approach was run previously, plus a
  separate `questions` collection (not currently used by this
  implementation) with named sets ("GTM Companion Questions", "SmolAgent")
  that those historical runs actually used.

## Known gaps / not yet done

- **Orphaned runs on server restart.** If the server restarts while a test
  is `RUNNING`, its record stays stuck at `RUNNING` forever — nothing
  resumes it or marks it failed. Not yet fixed.
- **Protocol coverage.** The WebSocket + OAuth protocol only works for
  Databricks-App-style chat agents (GTM Companion and similar). A plain
  REST target host would need different handling — not yet built.
- **Not yet merged into `v2`.** All work is on `feature/load-testing`.
- **Live verification incomplete.** Created a real test via the API against
  a configured companion app; it hung (pre-timeout-fix).
  Timeout fix has been applied but not yet re-verified end-to-end, and the
  feature has not yet been exercised from the UI.
