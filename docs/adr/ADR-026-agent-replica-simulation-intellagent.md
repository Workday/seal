# ADR-026: Agent-Replica Simulation via IntellAgent Delegation

## Status
Implemented (2026-04-06). Preference-pair quality assessment for DPO export readiness delivered 2026-04-29 (19 new service unit tests). User-level preference-session summary — tenant-wide DPO-readiness rollup across all of a user's sessions — delivered 2026-04-29 (18 additional service unit tests, 223 combined). DPO export dry-run preview — pre-export "what would I get?" with drop-reason breakdown and quality-filter toggle — delivered 2026-04-29 (20 additional service unit tests, 243 combined). `export_dpo` quality-filter parity — `apply_quality_filter` kwarg on the export itself, sharing the same pure function as preview so preview↔export can never drift — delivered 2026-04-29 (18 additional service unit tests, 261 combined).

## Context

SEAL's current evaluation model treats target systems as **black boxes**: the connection screen (ADR-018) captures an HTTP endpoint, auth credentials, and request/response mapping. Evaluations send questions to this endpoint and score the responses via DeepEval metrics. This works well for single-turn accuracy testing but cannot exercise the **behavioral complexity** of agentic systems — multi-turn conversations, tool use, policy adherence, escalation paths, and edge-case handling.

Simulation-based testing (ADR-015) was proposed but the dialog simulation capabilities remain unimplemented. Meanwhile, **IntellAgent** (an open-source framework) already provides:
- Policy graph decomposition from system prompts
- Scenario generation at configurable challenge levels (1-10)
- Multi-turn dialog simulation (simulated user ↔ chatbot ↔ LLM critique)
- Pass/fail scoring with policy violation detection
- Cost-limited, batched execution

The key architectural question is: **how do we bridge SEAL's black-box connection model with IntellAgent's requirement for agent internals (system prompt, tools, data)?**

## Decision

### 1. Two Testing Paradigms

Introduce two simulation modes that coexist alongside existing evaluation:

#### Black-box Mode
IntellAgent's simulated user and critique agents interact with the **live deployed connection** (Aisera, CX, etc.) via SEAL's existing connection API wrappers. The connection's system prompt is provided separately for policy graph generation, but the actual chatbot responses come from the production system.

```
IntellAgent (user sim + critique) ←→ SEAL Connection API (Aisera/CX)
                                           ↑
                              system prompt provided for
                              policy graph generation only
```

**Use case**: Production validation — does the deployed system follow its policies?

#### White-box (Replica) Mode
SEAL reconstructs the agent from its definition (system prompt + tool schemas + sample data) using **DSPy** as the abstraction layer. IntellAgent tests this replica, which behaves identically to the real agent but runs locally and is fully observable.

```
IntellAgent (user sim + critique) ←→ DSPy Agent Replica
                                           ↑
                              built from agent definition
                              (prompt + tools + data)
```

**Use case**: Pre-deployment testing, policy refinement, prompt engineering iteration.

### 2. Agent Definitions as First-Class Entities

Introduce a new `agent_definitions` collection in MongoDB, separate from connections:

```json
{
    "name": "HR Assistant v2",
    "system_prompt": "You are an HR assistant that helps employees...",
    "tools": [
        {
            "name": "lookup_policy",
            "description": "Look up HR policy by topic",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Policy topic"}
                },
                "required": ["topic"]
            }
        }
    ],
    "sample_data": {
        "policies": "path_or_inline_data",
        "faqs": "path_or_inline_data"
    },
    "connection_ref": "aisera",
    "created_by": "user.example.invalid",
    "created_at": "2026-04-06T..."
}
```

**Relationship to connections**: An agent definition *may* reference an existing connection for black-box mode. A connection is a deployment target (URL + auth); an agent definition is the specification (prompt + tools + data) that describes what the agent *should* do.

**Evolution path**: The connection screen gains an optional "Agent Definition" section where users can attach/create an agent definition. Over time, agent definitions become the primary entity and connections become one of its deployment targets.

### 3. DSPy as Agent Abstraction Layer

DSPy is already a SEAL dependency (used in QnA generation). We extend its use to agent reconstruction:

```python
class AgentReplicaService:
    def build_replica(self, agent_definition: dict) -> callable:
        """Compile an agent definition into a DSPy module."""
        # 1. Create DSPy signature from system prompt
        # 2. Register tool schemas as DSPy tools (ReAct pattern)
        # 3. Load sample data as retrievable context
        # 4. Return a callable that accepts messages and returns responses
        # 5. Wrap in LangChain-compatible interface for IntellAgent
```

**Why DSPy over raw LangChain?**
- SEAL already uses DSPy for QnA generation — consistent abstraction
- DSPy's compile/optimize loop enables future prompt optimization based on simulation results
- DSPy modules are serializable and testable in isolation
- Decouples agent logic from any specific LLM provider

### 4. IntellAgent Delegation Pattern

Same orchestration pattern as DeepEval:

| Aspect | DeepEval (existing) | IntellAgent (new) |
|--------|-------------------|-------------------|
| SEAL provides | Questions + responses DataFrame | Agent definition (prompt/tools/data) |
| Delegation | `_score_model()` → Databricks endpoint | `SimulatorExecutor()` → programmatic call |
| Returns | Per-question metric scores | Per-scenario pass/fail + violated policies |
| Storage | `evaluation` collection results | `simulation_dialog_runs` collection |
| Execution | Sync in eval pipeline | Async via task_executor (long-running) |

**Integration flow**:
1. SEAL fetches agent definition from MongoDB
2. Writes temp workspace (prompt file, tools module, data CSVs)
3. Builds IntellAgent config dict from agent definition + user preferences
4. Injects chatbot: connection API wrapper (black-box) or DSPy replica (white-box)
5. Calls `SimulatorExecutor(config, output_path).load_dataset().run_simulation()`
6. Parses `results.csv` from output directory
7. Stores structured results in MongoDB
8. Cleans up temp workspace

### 5. Connection Screen Evolution

Current state (ADR-018):
```
Connection = { name, apiEndpoint, headers, body, auth }
```

New state:
```
Connection = { name, apiEndpoint, headers, body, auth }
    └── optional: AgentDefinition = { system_prompt, tools[], sample_data{}, policies }
```

The connection screen adds an expandable "Agent Definition" section:
- System prompt (multiline editor)
- Tool definitions (structured form: name, description, parameters JSON schema)
- Sample data (file upload or inline JSON)
- This data is stored in the `agent_definitions` collection and linked via `connection_ref`

For connections without an agent definition, only black-box evaluation (existing) is available. With an agent definition, both black-box and replica simulation modes unlock.

## Implementation Status (April 2026)

### Backend Services
- [x] `IntellAgentService` in `services/simulation/intellagent_service.py` — orchestrates dialog simulation via IntellAgent
- [x] `AgentReplicaService` in `services/simulation/agent_replica_service.py` — builds DSPy replicas (`AgentReplicaSignature`, `AgentReplicaModule` using `dspy.ChainOfThought`)
- [x] `RegressionService` in `services/simulation/regression_service.py` — captures baselines, runs drift checks, compares metrics
- [x] Databricks OpenAI-compatible LLM config for all IntellAgent LLM slots
- [x] `ChatOpenAI.bind_tools` patched to strip `parallel_tool_calls` (Databricks rejects it)

### MongoDB Collections
| Collection | Purpose |
|-----------|---------|
| `agent_definitions` | Agent behavior specifications (prompt, tools, data) |
| `simulation_dialog_runs` | Dialog simulation execution results |
| `regression_baselines` | Suite run snapshots for drift comparison |
| `simulation_runs` | Regression run results with per-metric comparison |
| `simulation_scenarios` | Test scenarios imported from traces |

### API Endpoints (17)
| Group | Method | Path | Description |
|-------|--------|------|-------------|
| Agent Defs | POST | `/agent-definitions/save` | Save definition |
| Agent Defs | GET | `/agent-definitions/list` | List definitions |
| Agent Defs | GET | `/agent-definitions/{id}` | Get definition |
| Agent Defs | PUT | `/agent-definitions/{id}` | Update definition |
| Agent Defs | DELETE | `/agent-definitions/{id}` | Delete definition |
| Dialog | POST | `/simulation/dialog/run` | Start dialog simulation |
| Dialog | GET | `/simulation/dialog/run/{run_id}` | Get run details |
| Dialog | GET | `/simulation/dialog/runs` | List dialog runs |
| Regression | POST | `/simulation/regression/capture_baseline` | Capture baseline |
| Regression | GET | `/simulation/regression/baselines` | List baselines |
| Regression | GET | `/simulation/regression/baseline/{id}` | Get baseline |
| Regression | DELETE | `/simulation/regression/baseline/{id}` | Delete baseline |
| Regression | POST | `/simulation/regression/run` | Run drift check |
| Regression | GET | `/simulation/regression/compare/{id}` | Compare metrics |
| Regression | GET | `/simulation/regression/runs` | List regression runs |
| Scenarios | GET | `/simulation/scenarios` | List imported scenarios |
| Scenarios | DELETE | `/simulation/scenarios/{id}` | Delete scenario set |

### Frontend
- `SimulationDashboard.jsx` with 4 tabs: Preferred Baselines, Drift Checks, Dialog Simulation, Preference Pairs (coming soon)
- `AgentDefinitionForm.jsx` for creating/editing agent definitions
- Redux slice: `frontend/src/Redux/Slice/SimulationSlice.js`

## Consequences

### Positive
- Enables comprehensive dialog simulation testing without building it from scratch
- Reuses IntellAgent's proven policy graph decomposition and critique scoring
- DSPy abstraction allows future prompt optimization from simulation results
- Agent definitions create a reusable, versionable specification of agent behavior
- Both paradigms (black-box + replica) serve different stages of the development lifecycle

### Negative
- Adds IntellAgent + LangChain/LangGraph as dependencies (significant dependency tree)
- IntellAgent's LLM calls add cost (mitigated by configurable cost limits)
- Agent definitions require more upfront investment from users than simple connection config
- Two testing paradigms increase conceptual complexity

### Risks
- IntellAgent is research-grade software — may need patches for production stability
- LangChain Hub prompt dependencies require network access (can be cached/vendored)
- DSPy ↔ LangChain bridge for the chatbot interface needs careful testing

## Patent Reference
- Extends Claims 33 (continuous monitoring), 34 (policy violation detection), 15 (ground truth generation)
- New coverage: agent-replica reconstruction for simulation testing, policy graph-based scenario generation

## Implementation Plan (COMPLETE)
1. ~~Backend: `IntellAgentService` + `AgentReplicaService` in `services/simulation/`~~ — Done. Also added `RegressionService`.
2. ~~API: `/simulation/dialog/*` + `/agent-definitions/*` endpoints~~ — Done. 17 total endpoints including regression and scenarios.
3. ~~Frontend: Dialog Simulation tab in SimulationDashboard + AgentDefinitionForm~~ — Done. Full dashboard with baselines, drift checks, dialog sim, imported scenarios.
4. ~~Dependencies: intellagent package + transitive deps~~ — Done. IntellAgent conditionally imported, DSPy for replica mode.

## References
- ADR-015: Simulation-based Testing for Agentic Systems (parent ADR)
- ADR-018: Target System Connection Merge
- IntellAgent: https://github.com/plurai-ai/intellagent
- DSPy: https://github.com/stanfordnlp/dspy

## Delivery — 2026-04-29 (Preference-pair quality assessment for DPO export)

### What shipped
- **`default_assess_pair_quality(question, response_a, response_b, preference)`** (`services/simulation/preference_service.py`) — pure function that classifies a single preference pair against four flags (`missing_response`, `near_duplicate`, `length_imbalance`, `short_question`) and collapses them into a coarse `quality_label` (`reject` / `ambiguous` / `usable` / `high_quality`). Returns numeric signals the UI can render verbatim: `token_jaccard` (whitespace-lowercased set Jaccard), `length_ratio` (`min / max` character length), `response_a_length`, `response_b_length`, `question_length`, plus the `flags` list and `dpo_eligible` boolean. `dpo_eligible` is True iff the pair has a decisive annotation (`a` or `b`) AND `quality_label` is not `reject` or `ambiguous` — matches `export_dpo` filtering exactly so "what the UI says is eligible" equals "what the export actually emits."
- **Module-level threshold constants** (`DUPLICATE_JACCARD_THRESHOLD = 0.85`, `LENGTH_IMBALANCE_THRESHOLD = 0.2`, `MIN_QUESTION_LEN = 10`) so tenants who want to re-tune can fork with one-line changes, and tests assert on the constants so re-binding can't silently widen what's shipped.
- **Private helpers** `_tokenize_simple`, `_token_jaccard`, `_length_ratio` — same whitespace-tokenize-lowercase shape as ADR-025's turn scorer so the "what does similar mean" answer is consistent across the two places that ask it.
- **`PreferenceService.assess_session_quality(session_id)`** — pure read (no Mongo writes) that walks the session's `pairs` array, runs the pure function against each, and emits `{session_id, total_pairs, label_counts, flag_counts, dpo_eligible_count, quality_score, assessments}`. `quality_score` is `(usable + high_quality) / total`, or `None` when the session has zero pairs (mathematically honest — 0/0 is undefined). Returns `{"error": "Session not found"}` for unknown IDs so the REST layer can map cleanly to 404.
- **`GET /simulation/preference/quality/{session_id}`** — REST surface; 404 on unknown session, 200 with the aggregate payload otherwise.
- **`tests/test_preference_service.py`** — 19 new unit tests (13 pure-function cases covering all four flags individually, combinations, missing-suppresses-others, dpo_eligible semantics across all four preference values, non-string tolerance + 6 service-level cases covering missing session, empty session, all-high-quality, mixed counts with correct flag aggregation, assessments ordering, and a no-mutation guard). Combined suite: 205 passed (ADR-025's 105 + ADR-027's 81 + this ADR's 19).

### Design rationale
- **Why a quality assessor rather than just gating `export_dpo` silently:** hiding low-quality pairs at export time would leave tenants guessing why their exported dataset is half the size of their annotated session. Surfacing the assessment as a read-only endpoint means the UI can show "2 rejected, 1 ambiguous, 3 eligible" *before* export, so operators can decide whether to re-annotate, split the session, or export as-is. Same "explain first, act second" pattern as ADR-022's red-team severity breakdown vs the raw blocking decision.
- **Why four flags that map to three severity tiers (reject / ambiguous / usable / high_quality) rather than a continuous score:** a continuous score invites "I'll set my threshold at 0.73" tuning games that don't correspond to the training-signal-lost or training-signal-present distinction that actually matters for DPO. `reject` (no training signal at all — response was empty) and `ambiguous` (training signal is near-zero — chosen and rejected are the same) are categorically different from `usable` (still has signal, just with a soft warning). Tenants who need a number get `quality_score` and per-flag counts; tenants who need a decision get the label.
- **Why `missing_response` suppresses `near_duplicate` and `length_imbalance` instead of running all three checks independently:** when one response is empty the Jaccard is either 0.0 (one-empty) or 1.0 (both-empty), and the length ratio collapses to 0.0 or 1.0 — both are degenerate values that would spuriously trigger the "soft" flags. Surfacing them alongside `missing_response` would paint a pair with three problems when the pair actually has one problem (it's missing). The UI already shows "reject" as the worst label so losing the soft flags here costs no information.
- **Why Jaccard over whitespace-tokens rather than a proper similarity (sequence matcher, embeddings, BLEU):** the near-duplicate check is a coarse "is this signal worth training on" filter, not a quality evaluator. Whitespace-Jaccard catches the two cases that actually happen in practice — the annotator ran the same model twice, or a dialog simulation produced identical traces — without any of the infrastructure cost of embeddings (a Databricks dep on a pure-CPU code path) or `difflib.SequenceMatcher` (`O(n*m)` and overkill for "are these 90%+ the same"). When real semantic near-duplicate detection lands, it's a one-line swap behind `_token_jaccard` — same injection-seam shape as Phase 1's `scorer` and ADR-027's `optimizer`.
- **Why `dpo_eligible` is computed at the pair level and duplicated in the session aggregate:** the per-pair flag lets the UI render "this pair will be skipped during export" inline in the pair list without cross-referencing the aggregate; the `dpo_eligible_count` in the aggregate lets the export button render "Export 3 of 4 pairs" without iterating the assessments array client-side. Two read paths, computed once on the server. Same "ship the derived count alongside the raw data" pattern as ADR-012's `ack_met`/`ack_considered` compliance denominator.
- **Why `quality_score = None` on empty sessions rather than 0 or 1:** 0 implies "all pairs failed quality"; 1 implies "all pairs passed." Neither is true when there are no pairs — the score is structurally undefined. Returning `None` lets the UI render "—" or "no data" instead of misrepresenting an empty session as catastrophically bad (0.0) or perfectly clean (1.0). Same mathematically-honest-null pattern as ADR-025's drift `status: "insufficient"`, ADR-027's `improved=None` for unknown metrics, and the rest of SEAL's "don't-paint-the-wrong-colour-green" discipline.
- **Why the assessor doesn't persist the report back to the session doc:** the assessment is a pure function of the pair contents — re-annotating a pair changes the assessment, and caching it would create a stale-read window between "user marked preference" and "user re-runs assessment." The cost of recomputing is tiny (Jaccard + len on a few strings per pair) and the alternative — persist-then-invalidate-on-update — adds a race condition and a cache-consistency bug surface for zero user-visible benefit. `assess_session_quality` stays a pure-read sibling to `get_analytics` (which does persist, but because analytics are a write-amplifying aggregate that the session list also needs to show without refetching pairs — different tradeoff).
- **Why this is phase-completion for ADR-026 rather than a Phase 4:** the ADR's scope is agent-replica simulation via IntellAgent, with preference pairs as the DPO-dataset-construction tail. The quality assessor closes that tail — operators can now see which pairs will survive export before they export. Real Phase 4 work (actually running DPO training via MLflow, pushing datasets to Unity Catalog, measuring post-training uplift) is a separate sprint that crosses into ADR-027's prompt-optimization territory; flagging it as "phase-completion" here avoids a fake Phase 4 bullet that drifts apart from the real work.

## Delivery — 2026-04-29 (User-level preference-session summary for tenant-wide DPO-readiness)

### What shipped
- **`default_summarize_user_sessions(sessions)`** (`services/simulation/preference_service.py`) — pure function over a list of already-fetched session docs that returns per-session rollups (`session_id`, `session_name`, `total_pairs`, `dpo_eligible_count`, `quality_score`, `label_counts`) plus cross-session aggregates (`total_sessions`, `total_pairs`, `total_dpo_eligible`, `overall_quality_score`, `sessions_export_ready`, `label_totals`, `flag_totals`, `best_session`). Per-session rollup is deliberately compact — no per-pair `assessments` array — so a user with dozens of sessions gets a small single payload instead of fanning out to `/quality/{id}` per session. `overall_quality_score` is pair-weighted (`sum(usable + high_quality pairs) / sum(pairs)`) not the mean of per-session scores; `None` when the user has zero total pairs. `best_session` points at the rollup with the highest `dpo_eligible_count` (first-seen tiebreaker via stable iteration) and is `None` when no session has any eligible pair — so the UI never surfaces a "start with session X" suggestion for a user with nothing export-ready. `ObjectId` `_id` is coerced to `str` for JSON serialisability; missing `_id` or missing `pairs` field is tolerated (stubs contribute zero counts).
- **`PreferenceService.summarize_user(user_name)`** — pure read (no Mongo writes) that filters `preference_pairs` by `user_name`, sorts `created_at desc` (match the `list_sessions` ordering so rollup ordering is stable), and routes through the pure function.
- **`GET /simulation/preference/user-summary`** — REST surface; reads `x-forwarded-preferred-username` header → `DEFAULT_USER_ID` fallback, returns the full payload.
- **`tests/test_preference_service.py`** — 18 additional unit tests. 12 pure-function cases covering: empty list → None overall score + None best_session + zero-initialised label_totals, zero-pair session still counted, all-high-quality single session, all-reject → no best_session (even with only one session), best-session picks highest eligible count, best-session first-wins-on-tie (stability guard), flag_totals aggregate across sessions, sessions_export_ready counts only sessions with ≥1 eligible pair, overall_quality_score is pair-weighted not session-mean (the specific bug a "just average the scores" shortcut would introduce), ObjectId coerced to str, missing `_id` produces empty string, missing `pairs` field tolerated. 6 service-level cases covering: empty user, single session, multiple sessions aggregated, **user isolation (explicit regression test)**, no Mongo mutation (re-fetch check), session-without-pairs-field tolerated. Combined ADR suite: 223 passed (ADR-025 105 + ADR-027 81 + ADR-026 37).

### Design rationale
- **Why a user-level rollup rather than iterating `/quality/{id}` client-side:** operators routinely run 5-10 preference sessions in parallel (one per model pair, or one per criterion) and the dashboard-level question they ask before DPO export is "which session do I start with?" Answering that client-side means N round trips + N payloads each carrying a full `assessments` array, which is roughly 1-2 KB per pair at ~50 pairs per session — a 500+ KB fan-out for one UI render. The rollup returns the same "start here" answer in a single ~2 KB payload by summarising per-session instead of returning per-pair. Same "compute the derived count on the server, don't ship raw data to the UI to re-compute" pattern as ADR-022's compliance report vs raw scans endpoint.
- **Why `best_session` as a pointer rather than forcing the UI to sort:** the UI's action is singular — "pick one session to start with" — so returning one chosen rollup encodes that intent directly. If the UI later wants a ranked list it can still sort the `sessions` array; meanwhile 95% of renders want the single answer and we save a sort + truthiness check. Return `None` rather than `sessions[0]` when no session has any eligible pair because `best_session=sessions[0]` would let the UI render "start with session X" when X has zero eligible pairs — actively misleading. Same "mathematically-honest-null" pattern as ADR-025 drift `status: "insufficient"` and ADR-026's `quality_score=None` on empty session.
- **Why `overall_quality_score` is pair-weighted rather than the mean of session scores:** if session A has one high-quality pair and session B has 100 reject pairs, mean-of-session-scores says `(1.0 + 0.0) / 2 = 0.5`, painting the user as 50% DPO-ready when reality is 1/101 ≈ 0.01. Pair-weighting tells the right story. The regression test `test_overall_quality_score_is_pair_weighted_not_session_mean` asserts the specific bug a "just average the scores" shortcut would introduce, so a future "simplify this" refactor trips the test instead of silently widening the shortcut.
- **Why per-session rollup omits `assessments`:** the rollup is the "dashboard view"; the operator wants per-pair detail for exactly one session at a time (whichever one they click into) and that's what `/quality/{id}` already returns. Keeping per-pair detail out of the rollup also keeps the payload O(sessions) instead of O(sessions × pairs), which matters for users with large annotation backlogs. The UI contract is "show rollup → click → fetch `/quality/{id}` → show detail" — a two-tier drill-down, not one monolithic response. Same pattern as ADR-022's compliance-report → scans drill-down and ADR-007's monitoring-dashboard → per-evaluation drill-down.
- **Why `sessions_export_ready` counts sessions with ≥1 eligible pair rather than a quality-threshold gate:** the ADR-026 export contract is that `export_dpo` emits exactly one row per eligible pair (decisive annotation + non-reject/non-ambiguous label); a session with one eligible pair and 99 reject pairs will still produce a non-empty DPO JSONL. "Export-ready" therefore means "will produce at least one row," not "has a quality floor." Adding a threshold here would diverge from the export contract and re-introduce the UI-says-X-but-export-does-Y drift we explicitly designed against in the DPO-quality assessor. If tenants want a stricter threshold, they can filter `sessions` client-side by `quality_score >= 0.8`; the ADR-layer contract stays aligned with the actual export behaviour.
- **Why `summarize_user` is a pure read rather than persisting a user-aggregate doc:** the aggregate is a pure function of the underlying sessions; annotating a new pair or merging a session invalidates it. Caching would create a race window where "refresh the rollup" lags behind "annotate the pair" and the operator sees "0 eligible" after just marking a preference. The alternative — aggregate + invalidate-on-write — adds a cache-consistency surface that has no upside for recompute cost this small (a Jaccard + len on every pair across a user's sessions is still microseconds for realistic annotation volumes). Same "recompute is cheaper than coherence" tradeoff as `assess_session_quality`.
- **Why the test file grows 18 more rather than a sibling file:** the pure function and service method under test share 100% of the assessment machinery with the existing `default_assess_pair_quality` / `assess_session_quality` they're built on — splitting them into `test_preference_summary.py` would mean two test files importing the same fixtures and the same module, with no independence benefit. Keeping them together makes the review surface "ADR-026 preference-service unit suite" singular. A future refactor that fully separates pair-assessment from session-summary would be a reasonable trigger to split the test file; today it would be churn.

## Delivery — 2026-04-29 (DPO export dry-run preview)

**What shipped**

- `services/simulation/preference_service.py :: default_preview_dpo_export(pairs, model_a_label, model_b_label, apply_quality_filter=True, sample_size=3) -> dict` — pure function that walks a pairs array, bucketing each row into `unannotated` / `tie` / `quality_reject` / `quality_ambiguous` / kept, and returns `would_export`, `dropped`, `drop_reasons`, a capped `sample_records`, and `estimated_size_bytes`.
- `services/simulation/preference_service.py :: PreferenceService.preview_dpo_export(session_id, apply_quality_filter=True, sample_size=3) -> dict` — service wrapper that reads the session doc (pure read, no Mongo writes) and feeds its `pairs` + `model_a_label` + `model_b_label` into the pure function. Missing session returns `{"error": "Session not found"}` matching the `assess_session_quality` + `summarize_user` shape.
- `app.py :: GET /simulation/preference/export/{session_id}/preview?apply_quality_filter={bool}&sample_size={int}` — REST surface for the preview. Nests under the existing export route namespace so the UI can render "Preview" → "Export" next to each other without hitting a separate namespace.
- 20 unit tests (15 pure + 5 service) appended to `tests/test_preference_service.py`, covering empty input, all-unannotated, all-tie, decisive keep, b-preference chosen/rejected swap, quality-filter dropping `missing_response` and `near_duplicate`, filter-off matching `export_dpo` exactly, sample-size cap with uncapped `would_export`, sample-size=0, mixed bucket counting across five drop categories, estimated-bytes arithmetic, non-dict defensive handling, model-label echoing, default sample-size constant, plus service-level missing-session, label passthrough, session_id echo, no-mutate, and `apply_quality_filter` round-trip. 57 tests in file, 243 combined (ADR-025 + ADR-026 + ADR-027 suites).

**Design rationale**

- **Why a dedicated preview rather than extending `export_dpo` with a `dry_run` flag:** `export_dpo` returns DPO records (`{prompt, chosen, rejected, ...}`), the preview returns a *summary* (`{would_export, drop_reasons, sample_records, ...}`). Overloading one endpoint to return two fundamentally different shapes based on a flag forces every consumer to branch on the flag to know what they got back, and makes the OpenAPI response schema a union type that's either "records" or "preview". Separate endpoints means each contract is unambiguous and the preview can grow bucket columns (e.g. future `quality_usable` filter) without touching `export_dpo`'s contract.
- **Why `apply_quality_filter` defaults to True even though today's `export_dpo` applies no filter:** the ADR-026 quality work is *about* giving operators a DPO-training-grade output; defaulting the preview to "what you'd ship if you cared about DPO quality" makes the feature discoverable without a flag flip. Callers wanting byte-for-byte parity with current `export_dpo` behaviour pass `apply_quality_filter=false` explicitly — the test `test_filter_off_matches_export_dpo_contract` pins that contract. This also anticipates the next obvious follow-up (wiring quality filter into `export_dpo` itself) without blocking on it: operators can see what a filtered export looks like *before* we flip the export default.
- **Why `sample_records` is capped at `sample_size=3` instead of returning all kept rows:** the preview is a decision-support payload, not the actual export. Returning all N kept records for a 10,000-pair session would be "call export_dpo with extra steps" — it would be the same bytes and the same latency, and we'd lose the "cheap to poll from the UI" property the summary endpoint already relies on. 3 is enough to confirm the rows look right (right prompt, right model labels, right chosen/rejected orientation); anything more is waste. `sample_size=0` is explicitly supported for callers who only want the counts (e.g. a dashboard tile).
- **Why track `dropped` *and* `drop_reasons`:** `dropped == sum(drop_reasons.values())` in the common case, but the `test_non_dict_entries_skipped_not_counted_as_drops` guard lets malformed rows inflate `dropped` without populating any reason bucket — a malformed row *is* dropped, just not for a meaningful reason. Keeping both numbers means the UI can assert `would_export + dropped == total_pairs` (arithmetic always balances) while still rendering "we dropped X for Y reasons" without the operator wondering where the missing row went.
- **Why `quality_reject` and `quality_ambiguous` are separate buckets rather than a single `quality_filtered`:** they're semantically distinct failure modes. `reject` is "this pair has no content to train on" (empty response) — the fix is in the import pipeline or the annotator. `ambiguous` is "both responses are the same" — the fix is in the scenario set (more diverse prompts) or the model itself (model drift produced identical outputs). An operator looking at "80% dropped for `quality_reject`" goes hunting for a broken importer; one looking at "80% dropped for `quality_ambiguous`" goes hunting for a model that stopped diverging. Collapsing them would hide which lever to pull.
- **Why the preview does not compute DPO JSONL bytes exactly:** `estimated_size_bytes` sums `len(prompt) + len(chosen) + len(rejected)` — close to the real JSONL size but missing the JSON wrapping overhead (field names, quotes, commas, newlines). Making it exact means building the full JSON for every kept row, which is exactly what we're *avoiding* in a preview endpoint. The estimate is a useful "fits in memory? roughly how many MB?" signal, not a commitment to exact byte count, and the field name (`estimated_`) reflects that honestly.
- **Why the preview is a pure read and does not persist:** same reasoning as `summarize_user` — the preview is a pure function of the session's current `pairs` array, and any persisted preview would be invalidated by the very next `annotate` call. Caching it would introduce a "UI shows 50 kept, user annotates one more, UI still shows 50" inconsistency, and the recompute cost (Jaccard + length ratio per pair) is microseconds for realistic session sizes. Recompute is cheaper than coherence at this volume.

## Delivery — 2026-04-29 (export_dpo quality-filter parity)

**What shipped**

- `services/simulation/preference_service.py :: default_export_dpo(pairs, session_id="", model_a_label="Model A", model_b_label="Model B", apply_quality_filter=False) -> list[dict]` — pure function extracting the DPO-record construction previously inlined in `PreferenceService.export_dpo`. When `apply_quality_filter=True` it runs the same `default_assess_pair_quality` check the preview uses and drops `reject`/`ambiguous` rows before emission.
- `services/simulation/preference_service.py :: PreferenceService.export_dpo(session_id, apply_quality_filter=False)` — refactored to delegate to `default_export_dpo`. Back-compat preserved: default `apply_quality_filter=False` keeps current callers byte-for-byte identical; missing-session still returns `None` (not an error dict) so the existing REST 404 branch is unchanged.
- `app.py :: GET /simulation/preference/export/{session_id}?apply_quality_filter={bool}` — existing export endpoint gained the optional query param, echoed in the response payload alongside `records` and `count`. `apply_quality_filter=false` is the default to preserve existing integrations.
- 18 unit tests (13 pure + 5 service) appended to `tests/test_preference_service.py`, covering empty-pairs, unannotated+tie dropped under both filter modes, decisive-a produces record, b-preference chosen/rejected swap guard, filter-off preserving empty-response rows (current back-compat contract), filter-on dropping missing-response and near-duplicate, filter-on keeping usable pair with soft flags, annotator propagation, session_id default of empty string, non-dict defensive skip, **parity with `default_preview_dpo_export` on the same inputs** (`len(export) == preview.would_export`), plus service-level missing-session-None, filter-off default, filter-on drops quality-rejected, session_id echo, and labels propagating from the session doc. 75 tests in file, 261 combined.

**Design rationale**

- **Why extract a shared pure function rather than call the preview from export (or vice versa):** the preview returns a *summary* shape (`would_export`, `drop_reasons`, `sample_records`, `estimated_size_bytes`), the export returns a *records list*. Calling preview from export would mean building the summary just to throw it away; calling export from preview would mean building full records just to count them. The shared pure function is `default_export_dpo` producing records, which the preview can `len(...)` for `would_export` and consume directly for `sample_records`. One place where "what counts as a keepable pair" is defined — preview and export cannot diverge.
- **Why `apply_quality_filter` defaults to False on `export_dpo` even though the preview defaults it True:** the preview is new and greenfield — defaulting to True makes it discoverable as "the DPO-quality preview." The export has existing callers and a stable REST contract; silently dropping rows that were previously kept would break tenants whose DPO training pipelines expect the current volume. The default-False gives parity with today's behaviour while making the filter one query param away for callers who want it. A future ADR can consider flipping the default once enough operators have opted in to observe the new filter, but that's a separate decision with separate evidence.
- **Why the parity test is a single assertion rather than a property-based sweep:** `test_parity_with_preview_on_same_inputs` runs both functions over a fixed mix covering every bucket (unannotated, tie, decisive-clean, decisive-reject, decisive-ambiguous) under both filter modes and asserts `len(export_records) == preview["would_export"]`. That's enough to catch regressions like "export forgets a bucket" or "preview double-counts" without pulling in Hypothesis. If a future filter adds a new bucket, extending the mix is one line; the assertion mechanic stays identical. Property-based testing would be the right call when the input space grows unbounded, not for today's five-bucket case.
- **Why missing-session still returns `None` rather than the preview's `{"error": ...}` shape:** the REST handler has returned `404 "Session not found"` since the export endpoint was born; the caller contract is "None → 404." Changing that to an error dict would force every integration to handle two failure shapes depending on whether they hit export or preview. The preview is new and chose the error-dict shape deliberately (pure read, same shape as `assess_session_quality`), but the export's contract pre-dates both. Back-compat trumps symmetry at the REST layer.
- **Why the back-compat test `test_default_is_filter_off` is worth its own case:** it pins the invariant at the *service* level so a future edit that flips the default in the pure function (harmless in isolation) gets flagged immediately by a failing service test. Without this test, the break would only surface at the REST layer, where the error would be "tenant's DPO training pipeline dropped 30% of records" — the kind of silent regression that wins a production-incident lottery.
- **Why the empty-response filter-off test keeps empty rows rather than treating them as malformed:** `default_export_dpo(filter_off)` is advertised as "exact current behaviour" — and current `export_dpo` emits a row whenever `preference in ("a", "b")`, regardless of whether the chosen/rejected strings are empty. The empty rows will produce a "weird but valid" DPO record (`{"prompt": "...", "chosen": "", "rejected": "B"}`), which trainers typically discard but SEAL does not pre-filter. Preserving this is load-bearing for callers who've built their own downstream filters around the current output. `apply_quality_filter=True` is the escape hatch — the `quality_reject` bucket catches exactly these rows.
- **Why the three-layer extraction (`default_export_dpo` + service + REST) was worth doing on a pre-existing endpoint rather than being skipped:** every ADR delivery in this loop has followed "pure function + service wrapper + REST surface," and every time the pure-function extraction was what enabled the next ADR delivery (preview reused `default_assess_pair_quality`; this delivery reuses `default_export_dpo`). Keeping `export_dpo` as an inline service method would mean the next time "what should ship to DPO" needs a shared contract — e.g. an `export_dpo_jsonl_stream` that chunks for large sessions — we'd either re-inline or refactor under duress. The extraction pays for itself the first time something else wants the function.
