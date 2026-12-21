# ADR-034 — Standardize the SEAL Data Model on OpenTelemetry

**Status:** Proposed (rev 2, rewritten after implementation review, 2026-10-15) · **Date:** 2026-10-15 · **Related:** ADR-023 (supersedes its `collected_traces` schema), ADR-031 (this ADR absorbs its `agent_id`), ADR-033 (shares the `eval_results` key change), ADR-020, ADR-021 · **Owner:** platform team

**Research basis:** `docs/research/agent-telemetry-formats-2026.md` (§7 convergence table, §9.2 eval models, §10 watchlist), `docs/research/tkpi-seal-compatibility.md` (§5 telemetry contract)

**What changed from rev 1.** The implementation review ("ADR-034 Implementation Notes", 2026-10-15) found that rev 1 started from the wrong data shape. This revision:

- **Starts from the data that is actually stored.** Rev 1 described the collection as "accidental MLflow". In fact two importers already write an `otel` block, and that block is the real common ground.
- **Adds the field-by-field mapping** that rev 1 left implicit.
- **Moves agent identity before any rename.** The Trust Office payoff depends on identity, not on renaming fields.
- **Turns rev 1's storage rename into a later decision gate** instead of a committed phase.
- **Aligns `result_id` with ADR-033.**
- **Adds an execution-safety rule** for the shared Atlas database.

## Context

### 1. What is actually stored (verified 2026-10-15)

`imported_traces` has four write paths:

| Write path | Code | `otel` block | `tags` shape | Share of Atlas `seal_dev`* |
|---|---|---|---|---:|
| **Agentforce chat** (direct, or UC-table `fmt=agentforce`) | `AgentforceChatImportService.row_to_trace_doc` (`agentforce_chat_import_service.py:274-312`) | ✅ | `{source, source_tag, collection_id, sfdc_session_id}`. **No `mlflow.*` keys.** | 92% (`_adapter=agentforce_chat` 6,452) |
| **Databricks SQL** (monthly sampler, or UC-table `fmt=mlflow_unified`) | `DatabricksQueryService._sql_row_to_trace_doc` (`databricks_query_service.py:440-474`) | ✅ | MLflow tags verbatim (`mlflow.traceInputs`, `mlflow.trace.session`, …) | magneto_companion 93, fallback 192 |
| **MLflow API** | `TraceImportService._trace_to_dict_raw` (`trace_import_service.py:2350`) | ❌ | MLflow tags | part of the 262 with no `_adapter` |
| **File upload** (LangChain / LangSmith / OTLP) | `TraceImportService.import_uploaded_traces` (`:1219`) | ❌ | whatever the file had | langchain_generic 15, plus part of the 262 |

\* Atlas counts come from the implementation review: 7,014 traces, of which 6,752 have an `otel` block and ~224 carry `mlflow.*` tag keys. A local snapshot of the same database (6,736 traces) shows the opposite mix: 6,560 have `otel` and 6,103 have `mlflow.*` tags, because it predates the bulk Agentforce imports.

**Counting caveat.** Tag keys contain literal dots, so a path query such as `{"tags.mlflow.user": ...}` silently matches nothing. Counts must use `$objectToArray`.

**Rev 1's "accidental MLflow" premise held only for the local snapshot.** The shape that both databases actually share is the `otel` block.

### 2. The `otel` block is OTel-structured but not OTel-named

Both blocks carry OTel's structural fields: `trace_id`, `span_id`, `status` (OK / ERROR / UNSET), `start_time_ns`, `end_time_ns`, `resource`, and `attributes`. Their **attribute names, however, come from the vendors, not from the GenAI conventions**:

- **Agentforce:** `salesforce.messaging_session_id`, `agentforce.source_tag`, with `service.name=agentforce-service-agent`.
- **Databricks:** `magneto.conversation_id`, `magneto.unified_message_id`, `magneto.record_id`, `mlflow.trace_id`, with `service.name=magneto-companion` and an un-namespaced `experiment.id`.

Every document also repeats these values as **top-level mirrors**: `trace_id`, `status`, `timestamp`, `record_id`, `unified_message_id`. The code says they are there "for direct querying". So **SEAL already writes the same data twice.** Rev 1 rejected writing data twice as if it were a future risk. It is the current state, and any design has to start from it.

There are no `gen_ai.*` names anywhere, and no agent identity: `service.name` identifies the platform, not the agent.

### 3. Who reads the stored fields

The implementation review counted the code that would break if fields were renamed:

- **12 Python files** read `imported_traces`, including the judge, the monthly trajectory and the scheduled runs.
- **7 frontend files** read the fields directly, about 43 occurrences: `response_preview`, `request_preview`, `token_usage`, `execution_duration_ms`, `spans`.
- **The API contract** (`scripts/contract_openapi_baseline.json`, `docs/automation-contract.md`) describes some of these response shapes.
- **No code creates indexes** on `imported_traces`. Any indexes are managed outside the repo.

Renaming stored fields therefore means a coordinated release across backend, frontend and contract. Adding fields does not.

### 4. `gen_ai.*` cannot express everything, and it is unstable

The GenAI conventions have **no attribute** for:
- cost;
- total tokens;
- retrieved-document *content* (`gen-ai-retrieval-documents.json` defines only `id` and `score`);
- ground truth (`gen_ai.dataset.*` is deferred, issue #79);
- reasoning;
- the eval-result envelope.

They moved repositories on 2026-05-05 (a breaking change in semconv v1.42.0). The new repository has no tags and no versioning policy, and every attribute is at `Development` stability. *These external facts come from the research document and were not re-verified here.*

### 5. Identity is the payoff

The Trust Office catalog needs a per-surface grain: 31 of 78 rows require it, and so do **9 of the 12 strongest fits**. SEAL has no agent identity today. ADR-031's `agent_id` is still only proposed: it has no code, and ADR-031 lists four competing ad-hoc join keys. **The payoff comes from identity, not from renaming fields.**

### 6. MLflow is a normalizer we can reuse, and it has known gaps

Installed MLflow is now **3.16.1**, with about 13 OTel translators (rev 1 counted 8, on 3.10.1). The two gaps rev 1 found still look present, based on a text search that must be re-verified before Phase 1:
- there is no `retrieval` → `RETRIEVER` span-kind mapping;
- MLflow still reads the removed event names `gen_ai.user.message` and `gen_ai.choice`.

`mlflow/tracing/constant.py:4` states its keys are "placeholders and subject to change".

## Decision

**The `otel` block becomes SEAL's canonical trace record.**
- Its attributes follow one naming rule.
- Every writer builds the block through one registry.
- Agent identity comes first.
- Whether the top-level mirrors are ever retired is decided later, on evidence. It is not committed now.

### D1 — `otel` is canonical; top-level fields split into two kinds

| Kind | Fields | Rule |
|---|---|---|
| **Telemetry** (what the trace says) | everything inside `otel`, including child `spans[]` | **Canonical.** New telemetry fields are added **only** inside `otel`. |
| **Telemetry mirrors** (top level) | `trace_id`, `status`, `timestamp`, `execution_duration_ms`, `request_preview`, `response_preview`, `extracted_input`, `extracted_response`, `token_usage`, `cost`, `record_id`, `unified_message_id` | **Frozen read projection.** They are derived from `otel` at write time, never written independently, and no new mirrors are added. Whether they are retired is decided at the Phase 4 gate. |
| **SEAL record-keeping** (about the document, not the trace) | `_id`, `import_id`, `import_name`, `imported_at`, `imported_by`, `collection_id`, `_adapter`, `schema_version`, `human_feedback`, `_assessments_count` | Stays at the top level, outside `otel`. It is not telemetry and does not follow OTel naming. |

Child spans follow the OTel span model: `span_id`, `parent_span_id`, `name`, `kind`, `start_time_ns`, `end_time_ns`, `status` and `attributes`. MLflow's `span_type` maps to `kind` in the registry.

### D2 — Naming rule inside `otel.attributes`

Every attribute takes the first name that applies:

1. **`gen_ai.*`**, where the GenAI conventions define the attribute.
2. **A general OTel name** (`session.id`, `user.id`, `service.name`), where one exists.
3. **The source system's namespace** for provenance identifiers the source owns: `salesforce.*`, `magneto.*`, `mlflow.*`. These are legitimate OTel attribute names under their owner's prefix. They are kept, not renamed into `seal.*`.
4. **`seal.*`** for concepts SEAL itself originates: cost, total tokens, ground truth, retrieved-chunk content, source tags, evaluation provenance.

This refines rev 1. Rev 1 put everything non-standard under `seal.*`, which would have relabelled Salesforce's own identifiers as SEAL's.

### D3 — One registry builds `otel`; all four writers use it

`services/trace_adapters/otel_registry.py` holds declarative maps from each source shape to canonical attributes:
- Agentforce row → canonical;
- MLflow SQL row → canonical;
- MLflow `Trace` → canonical;
- LangChain / LangSmith / OTLP upload → canonical.

It also exposes one builder, `build_otel(source_kind, raw) -> dict`, and one function, `mirrors_from_otel(otel) -> dict`.
- **All four writers** call these, so the MLflow API and upload paths gain an `otel` block for the first time.
- **Accepted input names:** `gen_ai.*`, OpenInference and `mlflow.*`, including deprecated spellings (`gen_ai.system` and `gen_ai.provider.name`; `gen_ai.thread.id` and `gen_ai.conversation.id`).
- **Tests:** every map is tested against a fixture captured from a real document of each `_adapter` kind.
- **No hard-coding:** no code outside the registry spells a `gen_ai.*` or `mlflow.*` key.

### D4 — Field mapping (the Phase 0–1 target)

| Concept | Canonical location | Agentforce source | Databricks SQL source | MLflow API source | Top-level mirror |
|---|---|---|---|---|---|
| Trace id | `otel.trace_id` | `af:` + sha256(source_tag:session) | `row.trace_id` | `trace.info.trace_id` | `trace_id` |
| Root span id | `otel.span_id` | `trace_id[3:19]` | `trace_id[:16]` | root span id | — |
| Status | `otel.status` (OK / ERROR / UNSET) | `"OK"` | `row.state` mapped | `info.state` mapped | `status` |
| Start / end | `otel.start_time_ns` / `end_time_ns` | `CreatedDate`; end unknown | `request_time` (+ duration) | `info.request_time` (+ duration) | `timestamp` (ms), `execution_duration_ms` |
| **Platform** | `otel.resource["service.name"]` | `agentforce-service-agent` | `magneto-companion` | from experiment config | — |
| **Agent identity** | `gen_ai.agent.id` / `.name` / `.version` | **not in the messaging-session row**; needs `BotVersionIdentifier` / `AiApplicationName` (DMO) | `magneto-companion:<companion>` from the `deep_agent_v2_<companion>` node name (sales | success | deal) | same as SQL | — |
| Conversation | `gen_ai.conversation.id` | `salesforce.messaging_session_id` | `magneto.conversation_id` | `mlflow.trace.session` tag | — |
| User | `user.id` (hashed) | participant id, if present | `mlflow.user` tag | `mlflow.user` tag | — |
| Model | `gen_ai.request.model` / `gen_ai.response.model` | — | span attributes | span attributes | — |
| Input / output tokens | `gen_ai.usage.input_tokens` / `output_tokens` | `None` | `mlflow.trace.tokenUsage` JSON | `info.token_usage` | `token_usage` |
| Total tokens | `seal.tokens.total` | `None` | `tokenUsage.total_tokens` | same | (in `token_usage`) |
| Cost | `seal.cost_usd` | `None` | `None` today | computed | `cost` |
| Input / output text (extracted) | `seal.input.text` / `seal.output.text` | user question / rendered transcript | adapter-extracted | adapter-extracted | `extracted_input` / `extracted_response`, previews = first 500 chars |
| Structured messages | `gen_ai.input.messages` / `gen_ai.output.messages` (opt-in) | envelope, when parseable | when the messages array parses | span inputs/outputs | — |
| Raw payloads | `seal.request.raw` / `seal.response.raw` | `request` / `response` | same | same | `request`, `response` (legacy) |
| Retrieved chunks | `seal.retrieval.documents[]` `{id, score, content}` | absent (`citedReferences` exists only on the Agent API) | retriever spans | retriever spans | — |
| Source provenance | `seal.source_tag`, `seal.source_platform` | `agentforce.source_tag` → **renamed** `seal.source_tag` | `tags.source_tag` | same | `tags.source_tag` |
| Experiment | `mlflow.experiment_id` | `agentforce:<source_tag>` (synthetic; **drop**) | `experiment.id` → **renamed** | `info.experiment_id` | `experiment_id` |
| Cross-store join keys | `magneto.unified_message_id`, `magneto.record_id`, `salesforce.messaging_session_id` | session id | as today | — | `record_id`, `unified_message_id` |

**Renames inside `otel` (the only renames in Phases 0–2):**
- `agentforce.source_tag` → `seal.source_tag`;
- `experiment.id` → `mlflow.experiment_id`;
- `magneto.conversation_id` and `salesforce.messaging_session_id` are copied to `gen_ai.conversation.id`; the vendor keys are kept as provenance.

**Gaps that are source-side requests, not mapping work:**
- Agentforce agent identity and retrieved chunks;
- Agentforce end time and tokens.

### D5 — Agent identity comes first, and this ADR absorbs ADR-031's `agent_id`

**`gen_ai.agent.id` *is* the `agent_id` that ADR-031 proposed**, so this ADR implements it rather than waiting for ADR-031.

- **Grain.** The id names an agent version on a platform:
  - `magneto-companion:<companion>`;
  - `agentforce:<AiApplicationName>`, once the DMO field is ingested.
  - Until then, Agentforce traces get a provisional `agentforce:<source_tag>` marked `seal.agent.id_provisional = true`, so any KPI built on it shows its weaker grain.
- **Backfill.** Existing documents are backfilled from the four ad-hoc join keys ADR-031 lists.
- **Trust Office link.** A Trust Office `registry_id` maps to `gen_ai.agent.id` through a small lookup collection (`agent_registry`). It is not stamped onto every trace, so re-assigning a registry id doesn't require rewriting history.

### D6 — `eval_results` v2, with the key shared with ADR-033

- **Envelope.** As in rev 1: mirror MLflow's `Assessment` and borrow Langfuse's value typing. The new fields are `source {type: HUMAN | LLM_JUDGE | CODE, id}`, `assessment_kind: feedback | expectation`, per-metric `data_type`, `span_id`, `overrides` / `valid`, `judge_cost_usd` / `judge_tokens`, `error`, and envelope-level `rationale`. On export it emits `gen_ai.evaluation.result`.
- **Key.** `result_id` becomes **`{run_id}:{engine}:{subject_id}:{arm}`**. `arm` defaults to `full`, and `subject_id` to the run's own subject. This is the key ADR-033 D1 needs. Rev 1 relied on the current key `{run_id}:{engine}` (`eval_results_service.py:138`) staying fixed, which conflicts with ADR-033, so **both ADRs adopt the new key**.
- **Re-keying existing rows.** A one-time, idempotent re-key computes the new id, upserts the row under it, and deletes the old row only after the upsert is confirmed. Re-projecting results stays idempotent under the new key.
- **Human feedback.** `human_feedback` on traces becomes a `source.type = HUMAN` assessment in `eval_results`. The trace field is then frozen as legacy.

### D7 — `schema_version` on every document

- Every new write carries `schema_version` (integer, starting at `2`).
- Documents without it are treated as version 1.
- Readers branch on it during any transition. Backfills set it, and their guards depend on it.

### D8 — Execution safety: no write to a shared database without sign-off

The implementation review found that the normal setup (`./scripts/dev-local.sh`) connects to **Atlas `seal_dev`**, so rev 1's "run against local `seal_dev` first" step does not exist there. Therefore:

- **Where to run.** Every backfill or re-key runs first against **a database seeded from a sample**: either `./scripts/dev.sh` (local Mongo container) with `mongodump --query` / `mongorestore`, or a scratch Atlas database selected with `SEAL_MONGODB_DATABASE_NAME`.
- **Script safeguards.** Scripts follow `scripts/backfill_collection_id.py`:
  - dry run by default;
  - `--confirm` to write;
  - they **refuse to run without an explicit `--db`**;
  - they refuse to run against `seal_dev` or a prod database unless `--i-have-signoff <ticket>` is given;
  - they are guarded by `schema_version` and `$exists`.
- **Who signs off.** Writing to Atlas `seal_dev` or any shared database needs named sign-off from the platform owner. This ADR does not grant it.

## Implementation phases

| Phase | Scope | Stored data changes | Depends on |
|---|---|---|---|
| **0 — Contract** | `otel_registry.py` with D4 maps and fixture tests per `_adapter` kind; `schema_version` on new writes; re-verify the MLflow 3.16.1 gaps; delete `collected_traces` from ADR-023 | none | — |
| **1 — One builder** | All four writers call `build_otel` / `mirrors_from_otel`, so MLflow API and upload traces gain `otel`. The D4 renames inside `otel` apply to new writes. A backfill adds `otel` where it is missing and applies the renames (additive, guarded per D8). | additive inside `otel` | Phase 0 |
| **2 — Identity** | `gen_ai.agent.*` on writes and backfill; `agent_registry` lookup; Agentforce DMO identity requested from the source side | additive | Phase 1 |
| **3 — `eval_results` v2** | D6 envelope; re-key shared with ADR-033; human feedback becomes assessments | re-key (guarded per D8) | — (can run alongside Phases 1–2) |
| **4 — Mirror decision gate** | Decide, from data: **(a)** retire the telemetry mirrors (rename the readers to `otel.*` in one coordinated release across 12 Python files, 7 frontend files and the API contract), or **(b)** keep them as a documented, derived projection | none until decided | Phases 1–2 in production |
| **5 — Egress (optional)** | OTLP export; `gen_ai.evaluation.result` for scores; write-back as MLflow assessments | none | Phase 3 |

**Recommended first delivery: Phases 0–3.** They are additive or guarded, they unlock the Trust Office per-surface grain, and they don't depend on the contested rename. Phase 4 is where rev 1's design bet gets settled, and it should be settled on evidence: reader complexity, document size, and drift between the mirrors and `otel`.

## Answers to the implementation review's questions

| # | Question | Answer |
|---|---|---|
| 1 / 6 | What is in scope first? | Phases 0–3 (above). There is no hard deadline. The Trust Office unlock comes from Phase 2. |
| 2 | Is overriding the research recommendation final? | **Partly.** Using OTel *structure* as canonical is final; the importers already do it (D1). Renaming the top-level fields is **not** final; it is the Phase 4 gate. |
| 3 / 4 | Where is Phase 1 or 3 tested? Is Atlas `seal_dev` shared? | Per D8: on a sample-seeded local or scratch database first. Treat Atlas `seal_dev` as shared and **not** disposable; writing to it needs sign-off. |
| 5 | Does Phase 2 wait for ADR-031? | No. This ADR absorbs `agent_id` (D5). |
| 7 | Can the context be refreshed? | Done in this revision (Context §1–§3, §6). |
| 8 | Is there a field-by-field table? | D4. |
| 9 | Is the monthly sampler / `include_spans` limit in scope? | **Out of scope.** It's a separate ingest ticket (see `seal-observability-plane-architecture.md` Wave 0/3). Without spans, `gen_ai.*` model and token attributes on child spans stay empty on the sampled corpus. |

## Consequences

**Good.**
- The work builds on structure the importers already write, instead of replacing it.
- Phases 0–3 change no field that any reader uses, so nothing in the frontend, the judge or the API contract breaks.
- The Trust Office's per-surface grain arrives in Phase 2.
- The MLflow API and upload paths stop being second-class (no `otel` today).
- The `result_id` conflict with ADR-033 is resolved once, for both ADRs.

**Bad.**
- Writing data twice (mirrors plus `otel`) continues until the Phase 4 gate. That is a deliberate, bounded transition, made safer because the mirrors are derived from `otel` rather than written independently.
- Agentforce agent identity is provisional until the source system provides `AiApplicationName` / `BotVersionIdentifier`.
- Retrieved-chunk content and Agentforce token counts remain gaps on the source side.

**Accepted risks.**
- **`gen_ai.*` may be renamed again.** The registry (D3) limits the impact to one file.
- **The research's objection still stands.** No surveyed platform stores `gen_ai.*` as its native schema. This ADR limits that bet to attribute names inside `otel` and defers the larger bet (Phase 4).

## Alternatives considered

**A. Keep SEAL's own names and map at the edge** (the research recommendation). This is now partly adopted: the top-level mirrors stay, and their retirement is a later decision. It is rejected for the *structure*, because the importers already write OTel structure, so the choice has effectively been made.

**B. Rename everything to `gen_ai.*`.** Rejected. It cannot express cost, total tokens, retrieved content, ground truth or the eval envelope.

**C. Write both vocabularies independently.** Rejected. The current mirrors are written independently of `otel`, which risks the two drifting apart. Rev 2 derives the mirrors from `otel` instead (D1). They stay as a read projection, not a second source of truth.

**D. Adopt OpenInference as the canonical schema.** Rejected as canonical, because it is one vendor's convention. It is kept as an accepted input name (D3), and as the precedent for `seal.retrieval.documents[].content`.

**E. Defer until `gen_ai.*` stabilizes.** Rejected. There are no releases or versioning policy, so "stable" has no date. Identity (D5) is needed now.

**F. Rename the stored fields as a committed phase** (rev 1, Phase 3). Changed to a decision gate (Phase 4). It touches 12 Python files, 7 frontend files and the API contract, and it buys nothing the Trust Office needs. It should be decided once the additive phases have run and there is evidence.
