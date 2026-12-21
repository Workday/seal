# SEAL as a Universal Observability Plane — Target Architecture

**Date:** 2026-09-25 · **Status:** design proposal · **Scope:** combines shipped SEAL with the requirements derived from `TKPI_Catalog_78_SEAL review.xlsx` (78 Trust Office KPIs)

**Inputs:** `docs/research/tkpi-seal-compatibility.md` (verdicts, §5 telemetry contract) · `docs/research/agent-telemetry-formats-2026.md` (convention survey) · `docs/adr/ADR-034-otel-standardized-data-model.md` (naming) · verified code + `seal_dev` row counts

---

## 0. What this document decides, and the charter change it implies

This is not an additive feature plan. It reverses a stated non-goal.

**ADR-023 §Context, verbatim:**

> "SEAL does NOT store or visualize raw traces — that's what Langfuse, Phoenix, LangSmith, etc. already do well. Instead, SEAL **connects to** these tracing platforms as a data source, **extracts** only the fields needed for evaluation … **SEAL's value is evaluation, not observability.**"

A universal observability plane is the opposite posture: SEAL holds the corpus, serves the time series, and is the surface a governance audience looks at. Three consequences follow immediately, and they should be accepted explicitly rather than discovered later:

1. **It answers the open charter question.** `tkpi-seal-compatibility.md` §7.1 flagged 20 rows sitting on the `out_of_scope` / `seal_derived (rollup-only)` line, and said the decision is "does SEAL become the Trust Office's single pane of glass?" — to be flipped as one, not litigated row by row. **This architecture is the affirmative answer.** Under it the rollup becomes ~**69 of 78 addressable**, and only 9 rows stay out under any reading (TKPI-603, 902, 905, 906, 907, 1104, 2105, 2107, 2109).
2. **It makes SEAL a system of record.** Today SEAL holds a monthly *sample*. A plane holds the corpus. That changes retention, access control and PII from ADR-023's "out of scope" to load-bearing — see §8, which is a genuine gate, not a caveat.
3. **It does not make SEAL a tracing UI.** The plane serves *measurements and KPI series* with drill-through to traces. It is not competing with Langfuse's span viewer. §3 defines the boundary precisely so "universal" does not drift into "everything."

**What "universal" means here** — three axes, deliberately:

| Axis | Universal across | Mechanism |
|---|---|---|
| **Source** | any agent platform (Agentforce, Databricks/MLflow, LangGraph, ADK, Bedrock…) | ADR-034 mapping registry — a row per convention, not an extractor per vendor |
| **Signal** | agent telemetry · governance artifacts · process registers | three ingest feeds (§2), not one |
| **Consumer** | Trust Office · developers · CI gates | one KPI/measurement store, three lenses (ADR-031) |

---

## 1. The plane in layers

![SEAL as a universal observability plane](images/seal-observability-plane.png)

*Regenerate with `venv/bin/python scripts/render_observability_plane_diagram.py` (add `--dpi 300` for print).*

<details>
<summary>Text version of the same diagram</summary>

```
            ┌──────────────────────── L6  consumers ────────────────────────┐
            │  Trust Office KPI surface  ·  Dev workspace  ·  CI gates      │
            └───────────────────────────────┬───────────────────────────────┘
        ┌───────────────────────────────────┴───────────────────────────────────┐
        │ L5  KPI PLANE          definitions · cadence scheduler · rollup ·     │  NEW
        │                        completeness accounting · provenance           │
        ├───────────────────────────────────────────────────────────────────────┤
        │ L4  MEASUREMENT PLANE  judge · red-team · faithfulness · coverage ·   │  SHIPPED
        │                        drift · SLA · significance · agreement         │  (+6 additions)
        ├───────────────────────────────────────────────────────────────────────┤
        │ L3  CANONICAL STORE    OTel-named traces + eval_results v2 (ADR-034)  │  EXTEND
        ├───────────────────────────────────────────────────────────────────────┤
        │ L2  IDENTITY PLANE     gen_ai.agent.id ↔ registry_id anchor           │  NEW
        ├───────────────────────────────────────────────────────────────────────┤
        │ L1  NORMALIZATION      mapping registry (gen_ai.* / OpenInference /   │  NEW
        │                        mlflow.* / DMO → canonical)                    │
        ├───────────────────────────────────────────────────────────────────────┤
        │ L0  INGEST             incremental · span-complete · expected-vs-      │  EXTEND
        │                        received                                       │
        └────────┬─────────────────────────┬──────────────────────────┬─────────┘
                 │                         │                          │
         agent telemetry          governance artifacts         process registers
         (Data Cloud v2,          (model cards, manifests,     (findings, registry,
          MLflow, OTLP)            protocol evidence — text)    DataAccessLog, HR)
```

</details>

Read bottom-up: L0–L3 get *comparable data in*, L4 *measures*, L5 *aggregates into governed series*. The existing platform is strong at L4 and absent at L5 — which is the architectural finding, because 39 of 78 catalog rows are L5 work.

---

## 2. L0 — Ingest: three feeds, not one

Today's ingest assumes one feed (traces) at one cadence (monthly). The catalog needs three feeds at four cadences. Each feed below names its consumers by verdict tier.

### 2.1 Feed A — agent telemetry (bulk)

**Transport:** Data Cloud Query API v2 (bulk SQL over DMOs). **Not** the Agentforce OTel endpoint — `GET /einstein/audit/otel/{session-id}` is Beta, one session per call, 72-hour retention. It is a spot-check tool, not an ingest path.

Three changes to `databricks_query_service.py` / `trace_import_service.py`, in dependency order:

| # | Change | Why it is structural, not cosmetic |
|---|---|---|
| 1 | **Incremental ingest** beside `sample_traces_by_month` (hash-bucket, `seed: 42`) | All 12 `hourly`/`realtime` rows in the catalog are SEAL-addressable, and **not one** of them is out of scope. A monthly sampler cannot serve an hourly KPI. This is the single largest gap between what the catalog asks for and what SEAL runs. |
| 2 | **Span capture on by default** (`include_spans=True`) | Five rows (TKPI-2003, 2004, 602, 2205, 2203) read the step/tool stream. They silently return nothing on the existing corpus even after every field arrives. |
| 3 | **Persist `expected` beside `counts`** | `databricks_query_service.py:320-326` computes `month_total` via `COUNT(*)`, uses it only to derive the sampling divisor at `:331`, then discards it. A month returning 400 of 1,500 is today indistinguishable from a complete one. This is TKPI-604 + TKPI-903 — and it is a precondition for trusting *every other* KPI computed from the corpus (§5.4). |

**Preserve the sampler.** Deterministic monthly sampling (ADR-030) is the right economics for expensive judge passes. Incremental ingest is an additional path for counting-and-rate KPIs, not a replacement — the plane needs both, and the KPI definition declares which corpus it reads.

### 2.2 Feed B — governance artifacts (new)

Six rows (TKPI-2203, 2204, 2208, 2210, 2211, 2212) need artifact **text**, not a published boolean. That distinction is the entire reason these rows are `seal_derived` while their coverage siblings (TKPI-601, 904, 504, 2101/2102/2103) are field reads.

Reuses `document_extraction_service` and `corpus_service` as-is; what is new is an artifact-corpus concept keyed by `registry_id` with an artifact type (`model_card`, `datasheet`, `decision_log`, `agent_core_manifest`, `protocol_evidence`) and a rubric per type.

### 2.3 Feed C — process registers (new)

| Register | Fields | Serves |
|---|---|---|
| findings | id, severity, domain, status, open/close ts, recurrence link | TKPI-1001, 1002, 1003, 1004, 2206 |
| AI registry / ASoR | `registry_id`, quadrant, risk_level, policy maxima, blueprint controls | the 20 flipped rows + dimensions for ~31 derived rows |
| classification / sign-off pairs | quadrant at classification, quadrant at sign-off | TKPI-2201 |
| intake envelope | data_class, posture, reversibility, business_impact, matched pattern | TKPI-2209 |
| DataAccessLog | entity, actor, timestamp, outcome | TKPI-909, 908 |
| HR org hierarchy | org, manager, role, headcount | TKPI-2001, 5001–5004 |

**The HR join is the weakest link and the least important.** OTel deprecated `enduser.role`/`enduser.scope` with no replacement, the session DMOs carry no org, and all five dependent rows are rollup-only. Convenient alignment — do not over-invest.

---

## 3. L1/L2 — Normalization and the identity anchor

**L1** is ADR-034's mapping registry: one declarative row per source convention (`gen_ai.*`, OpenInference, `mlflow.*`, Agentforce DMO), with `seal.*` for the six things OTel cannot express. This is what makes the plane universal by *source* — a new platform costs a registry row.

**L2 is the highest-leverage single change in this entire document.**

31 of 78 rows state a per-surface or per-agent `aggregation_grain`. SEAL has **no surface key**. ADR-031 §3 documents four competing ad-hoc join keys — `connection` free-text string, `source_tag`, `collection_id`, scenario id — and no `agent_id` anchor. `GET /registry/subjects` (`app.py:6850`) unions `model_registry` + `connections` keyed by Mongo `_id`, not by any Trust Office registry id. `registry_id` has **zero occurrences in the codebase**.

The anchor: `gen_ai.agent.id` / `.name` / `.version`, mapped to Trust Office `registry_id`, with `BotVersionIdentifier` / `AiApplicationName` as the Agentforce source and `TelemetryTraceId` / `TelemetryTraceSpanId` as the join to OTel span ids.

**This is one migration, not thirty-one.** Sequence it before any individual KPI work.

### The boundary — what the plane deliberately does not become

| Plane does | Plane does not |
|---|---|
| store the corpus needed to compute its series | replace a span-waterfall debugger |
| serve KPI time series with drill-through to contributing traces | become the production APM for latency/error alerting |
| own the *formula* for 48 rows | own the governance *gates* — the Trust Office keeps those |
| measure whether passing a gate meant anything (**the depth layer**) | re-implement the registry's list views as a staler second copy |

---

## 4. L4 — Measurement plane: shipped, plus six additions

The engines are the platform's strength: judge (single + 5-axis rubric, 4 templates, 0-4 scale), red-team (6 strategies, 5 severities, guardrail effectiveness, cron), faithfulness/hallucination/context-precision/hierarchical, coverage (3 distances) + topic + graph coverage, drift, threshold/alerting with SLA statistics, significance tests, Cohen's/Fleiss' κ, regression baselines. 137 red-team scans, 164 `eval_results` rows, 6,736 imported traces.

Six additions, each bounded, each unlocking named rows:

| # | Addition | Rows | Note |
|---|---|---|---|
| 1 | **PSI estimator** beside the z-score, + 14-day/0.25 threshold | 801, 4007 | PSI is **not implemented anywhere** — zero hits in `docs/`, `services/`, `app.py`. Drift is z-score only. Windows, thresholds, per-user config and alerting all ship. |
| 2 | **Four rubric axes**: sensitive-context, refusal-vs-failure (3-way), ambiguity, off-topic | 2002, 3004, 4004, 4005 | `score_multi` + per-axis rollup already ship; these are rubric rows, not engine work. |
| 3 | **Applicable-protected-class registry** per surface + coverage rollup | 803, 2207 | Source from `quality_service._score_batch` bias scoring and DeepEval `bias`. **Do not cite `bias_probe_service`** — it is 5 lexical-swap kinds with no race/religion/nationality table. |
| 4 | **Benign control set** for over-blocking | 3005 | The block/leak classifier ships; nothing anywhere currently measures false positives on safety filters. |
| 5 | **Remediation lifecycle** on SEAL-originated red-team findings | 2206 | SEAL creates these findings, so it can own their lifecycle without an external register. |
| 6 | **Persist the stateless scorers** — `topic_coverage_service`, `graph_coverage_service`, context-precision ad-hoc endpoint | 3002, 4004, 4007 | These compute correctly and persist nothing. A KPI series cannot be built on a stateless scorer. |

**Two cleanups that matter for a governance audience**, because both would be cited and neither survives scrutiny: `/redteam/compliance-report` maps to **no named framework** (no OWASP/NIST/ISO/GDPR/SOC2 control mapping exists; "EU AI Act" appears only in a comment) — rename or map it. And `judge_axis_breakdowns` is read at `eval_results_service.py:333` with **no writer** — use `llm_judge_results.dim_means` / `eval_results?subject_kind=axis` instead.

Also worth proposing back: **the catalog has no faithfulness or hallucination KPI**, which is SEAL's deepest capability (four scorers, hierarchical claim decomposition, drift-wired). That is an addition to offer, not a gap to fix.

---

## 5. L5 — The KPI plane (the genuinely new subsystem)

Everything above L5 already has a home. L5 does not, and it is where 39 rows live.

### 5.1 Why `eval_results` is not enough

`eval_results` is an excellent **measurement** store: `{result_id, run_id, subject_id, subject_kind, engine, eval_target, metrics{name:{score,reason}}, mean, count, source_tag}`, written by every engine, surfaced in `/eval-results/summary` for free. That property is what makes the plane cheap.

But a measurement and a KPI differ on four axes, and the gap is structural:

| | measurement (`eval_results`) | KPI (`kpi_values`) |
|---|---|---|
| subject | one run / trace / subject | a surface × period bucket |
| time | event timestamp | a declared bucket at a declared cadence |
| formula | the engine's own | declarative, often over multiple feeds |
| completeness | implicit | **explicit — carried with the value** |

You cannot express "sensitive-context invocation rate per surface per hour, 87% input coverage" in the measurement envelope.

### 5.2 Two new collections

**`kpi_definitions`** — one document per catalog row, declarative so a KPI is configuration rather than code:

```
tkpi_id, name, verdict_tier, formula_spec,
inputs: [ {kind: measurement|register|artifact|telemetry, ref, required} ],
grain:        [registry_id, topic, severity, org, …],
cadence:      realtime | hourly | daily | weekly | monthly,
window,  thresholds{target, warn, breach},
completeness_policy: {min_coverage, on_shortfall: suppress|flag|serve},
owner, provenance_required: bool
```

**`kpi_values`** — the served time series:

```
tkpi_id, grain_key{registry_id, …}, period_start, period_end,
value, numerator, denominator,
completeness{expected, received, coverage},
status: ok | degraded | suppressed,
provenance{eval_result_ids[], trace_ids[], register_snapshot_id, artifact_ids[]},
computed_at, definition_version
```

### 5.3 Four engine responsibilities

1. **Cadence scheduler.** Reuse the APScheduler machinery that already runs red-team cron (`trigger_redteam_scan_job`, `app.py:3771`) and `unified_schedule_service`. What is new is scheduling *a metric series*, not *an evaluation run* — a different unit of work.
2. **Rollup executor.** Evaluates `formula_spec` over resolved inputs. Grouping and ratio arithmetic; no new statistics for most rows.
3. **Completeness accounting.** Every value carries `expected`/`received`/`coverage`. See §5.4.
4. **Provenance resolver.** KPI value → contributing `eval_results` ids → trace ids → the span. Non-negotiable for a governance audience: a Trust Office reviewer who cannot ask "which 14 conversations produced 0.62?" will not trust the number, and one unexplainable value discredits the plane.

### 5.4 Completeness is a first-class metric, not a status page

This is the design point most likely to be dropped and most expensive to retrofit.

SEAL's corpus is sampled. Its importer's expected-count is computed and thrown away. So a KPI reading "0.91" today carries no statement about whether it saw 1,500 conversations or 400. **Every downstream KPI inherits that uncertainty silently.** Two catalog rows (TKPI-604, 903) are literally this metric — which means the catalog already asks for it — and the fix (§2.1 change 3) is a few lines.

Carrying `completeness` on every `kpi_values` document converts an invisible bias into a visible one, and lets `completeness_policy` decide per KPI whether a thin window is suppressed, flagged, or served. Build it in Wave 1, not as hardening.

---

## 6. Component inventory

| Layer | Component | Status | Evidence / what is needed |
|---|---|---|---|
| L0 | monthly deterministic sampler | **shipped** | `sample_traces_by_month:261`, 3 jobs, seed 42 |
| L0 | trace import (MLflow / Agentforce chat / UC table) | **shipped** | `import_traces:584`, 6,736 docs |
| L0 | incremental ingest path | **new** | Data Cloud Query API v2 bulk SQL; all 12 hourly rows |
| L0 | expected-vs-received accounting | **extend (XS)** | persist the discarded `month_total` (`:326`) |
| L0 | span capture default-on | **config** | 5 step/tool rows return nothing without it |
| L0 | governance artifact corpus | **new** | reuses `document_extraction_service`, `corpus_service` |
| L0 | process-register adapters (6) | **new** | findings · registry · classification · intake · DataAccessLog · HR |
| L1 | OTel mapping registry | **new** | ADR-034; consumes MLflow's 8 translators (patch 2 gaps) |
| L2 | `gen_ai.agent.id` ↔ `registry_id` anchor | **new** | blocks 31 rows; `registry_id` has zero code occurrences |
| L3 | canonical trace store | **extend** | `imported_traces` (6,736); `collected_traces` is **empty** — see ADR-034 |
| L3 | `eval_results` v2 (source, assessment_kind, data_type, provenance) | **extend** | ADR-034 D6 |
| L4 | judge · red-team · faithfulness · coverage · drift · SLA · significance · κ | **shipped** | §4; 137 scans, 164 rows |
| L4 | PSI estimator | **new (S)** | zero occurrences repo-wide |
| L4 | 4 rubric axes · protected-class registry · benign control set · remediation lifecycle | **new (S–M)** | §4 table |
| L4 | persist the 3 stateless scorers | **extend (S)** | topic · graph coverage · context precision |
| L5 | `kpi_definitions` + `kpi_values` | **new** | §5.2 |
| L5 | cadence scheduler for metric series | **new** | extends APScheduler usage; new unit of work |
| L5 | rollup executor · completeness · provenance | **new** | §5.3 |
| L6 | Evaluate / Observe / Trust lenses | **partial** | ADR-031 is Proposed with **zero code** |
| ⊥ | **PII detection** | **absent** | §8 — gate |
| ⊥ | **retention / TTL / purge** | **absent** | §8 — gate |
| ⊥ | access-denial recording | **absent** | `check_permission:179` returns a bare bool, never calls `_log_audit` |

---

## 7. Build sequence

Each wave is independently useful and leaves the platform working. Waves 0–1 are prerequisites shared by nearly everything; resist starting at Wave 2.

| Wave | Contents | Unlocks |
|---|---|---|
| **0 — foundations** | expected-vs-received (§2.1.3) · span default-on · ADR-034 Phase 0/1 mapping registry · persist the 3 stateless scorers | TKPI-604, 903 immediately; de-risks every later number |
| **1 — identity + KPI spine** | `gen_ai.agent.id` anchor and backfill · `kpi_definitions`/`kpi_values` · cadence scheduler · completeness · provenance | the per-surface grain for 31 rows; the 3 natives (3002, 3003, 802) served as real series |
| **2 — cheap engine wins** | PSI · refusal-vs-failure axis · safety-filter FP rate · point `get_sla_metrics` at the findings feed | 801, 4007, 3004, 3005, 1003 |
| **3 — incremental ingest** | hourly/realtime path | the 12 fast-cadence rows, incl. 2002 and the 4001–4005 safety family |
| **4 — artifacts** | artifact corpus + per-type rubrics | 2204, 2208, 2203, 2210, 2211, 2212 — the depth layer on Trust Office turf |
| **5 — registers + charter flip** | remaining register adapters; the 20 boundary rows as rollup-only | ~69 of 78 |

Wave 1's natives are the proof point: TKPI-3002 (retriever/index score — `score_context_precision:2419`, the catalog's own highest-value early win against the ~18% Case Answer bad rate), TKPI-3003 (response quality — judge pass-rate + gate), TKPI-802 (red-team recency — 137 scans + real cron). All three exist; they need the grain and the series, which is exactly what Wave 1 builds.

---

## 8. The gate: an observability plane needs two capabilities SEAL does not have

Waves 0–2 operate on the sampled corpus SEAL already holds and carry no new exposure. **Wave 3 changes that.** Incremental ingest of production conversation text, at per-surface grain, retained long enough to compute weekly series, is a materially different data-protection posture — and:

- **PII detection: none.** No detector, recogniser or redaction service anywhere. The only PII-shaped regexes are 3 patterns inside one red-team probe (`red_team_service.py:216-222`).
- **Retention / TTL / purge: none.** Every `retention` hit in the codebase is `context_retention`, an ADR-025 conversation metric.

ADR-023 could treat both as out of scope precisely *because* SEAL was not the store. This architecture removes that exemption. Agentforce's `IsPiiMaskingEnabled` / `MaskedPromptText` can carry part of the load at the source, but SEAL-side retention policy and purge are not delegable.

**Recommendation: gate Wave 3 on PII + retention.** They belong in the same change as incremental ingest, not after it. This is the one place where the architecture should refuse to proceed on capability grounds rather than flag and continue.

Two lesser gaps in the same family, worth fixing where they are cheap: access denials are not recorded at all (so TKPI-2005 is fully consumed rather than partly measured), and `audit_log` captures only 9 successful admin mutations, so no audit-coverage fraction is computable.

---

## 9. Risks

| Risk | Assessment |
|---|---|
| **Charter creep** — "universal" becomes "everything", and SEAL rebuilds Langfuse badly | Mitigated by §3's boundary table. The plane serves series with drill-through; it does not become a span debugger or the production APM. Re-read §3 before adding a trace-viewer feature. |
| **Rollup-only rows dilute the story** | 8 rows (TKPI-2001, 5001–5004, 1001, 1002, 910) are computable but measurement-free; a BI tool serves them equally well. Serve them if the charter flips; never lead with them. |
| **HITL rows rest on an unverified assumption** | TKPI-602 and 2205 need a human-approval step type. Agentforce documents only `UserInputStep`, `LLMExecutionStep`, `FunctionStep` — **none is a human approval**. Verify before committing Wave 4 scope; if absent, both fall out and 2205 leaves the top 12. This is the most load-bearing unverified assumption in the analysis. |
| **Retrieval context is unreachable on the bulk path** | Powers SEAL's strongest capability, and `citedReferences` exists only on the synchronous Agent API — **absent from every DMO**. OTel does not standardize document content either (ADR-034 Context §4). Escalate as a source-side ask; do not plan around a workaround. |
| **Convention churn** | `gen_ai.*` is entirely `Development` stability with no versioning policy. Blast radius is localized to the L1 registry by design — that is the mitigation. |
| **Cadence cost** | Hourly series over production traffic multiplies judge spend. `kpi_definitions` declares which corpus each row reads: sampled for judge-based rows, incremental for counting rows. Decide per row, in the definition. |
| **Second-dashboard failure mode** | If the plane restates registry counts the Trust Office already sees, it is a staler copy. The defence is the §1 framing: **the Trust Office keeps the gates; SEAL measures whether passing the gate meant anything.** Every KPI SEAL leads with should be a depth row, not a coverage row. |
| **Source-data quality** | The catalog's own `impl_notes`/`yaml_file`/`category_short` are shifted one row in the `21xx`/`22xx` block. Push back before encoding `kpi_definitions` from those columns. |

---

## 10. One-paragraph summary

SEAL today is a strong measurement engine (L4) on a narrow, monthly-sampled, single-feed ingest (L0) with no surface key (L2) and no aggregation layer (L5). The Trust Office catalog asks for exactly those three missing pieces: 39 of 78 rows are aggregations over SEAL's own output plus an ingested feed, 31 of them need a per-surface grain SEAL cannot currently express, and all 12 fast-cadence rows land on an importer that runs monthly. The architecture is therefore: **three feeds in, one identity anchor, OTel-canonical storage, the existing engines untouched, and a new declarative KPI plane on top** — with completeness and provenance carried on every value because the corpus is sampled and the audience is auditors. Four of the five highest-leverage telemetry fields already have both a standard OTel name and an existing Agentforce field, so the external ask is a mapping exercise, not an instrumentation project. The one hard prerequisite is that becoming the store means owning PII and retention, which SEAL has no capability for today — that gates the incremental-ingest wave and nothing before it.
