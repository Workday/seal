# SEAL Compatibility Assessment — Trust Office TKPI Catalog (78 rows)

**Date:** 2026-08-31 · **Scope:** fills the `SEAL Compatability` column of `TKPI_Catalog_78_SEAL review.xlsx` (sheet `TKPI Catalog`)
**Writer script:** `scripts/fill_tkpi_seal_compatibility.py` (dry-run by default; writes a copy only)

This assessment was built from code, not from ADR status lines. Every `seal_native` claim below is
backed by a named function and, where possible, by rows that have actually landed in MongoDB.
Where an ADR asserts a capability the code does not deliver, that is called out explicitly — those
gaps are the reason several rows landed one tier lower than the ADRs would suggest.

**The most actionable section is not the verdict table — it is §5, the required telemetry contract.**
Five fields — `registry_id`, turn timestamps, `session_id`, `trace_id`, `topic_label` — appear in 34 of
the 39 `seal_derived` rows. Four of the five already have a standard OTel name *and* an existing
Agentforce field, so the ask is "emit the convention", not "emit our bespoke shape". The five rows
needing none of them depend on Trust Office process feeds rather than agent telemetry.

---

## 1. Taxonomy

Five values, ordered from most to least SEAL ownership so the column sorts meaningfully.

The decisive question is **not** "can SEAL own this KPI end to end" — almost nothing in a governance
catalog passes that test, and applying it collapses the catalog into a wall of `out_of_scope` that
understates SEAL badly. The decisive question is: **is there any feed — SEAL's own eval output,
and/or ingested usage/registry telemetry — from which SEAL could compute this KPI?** Only rows where
the answer is no to both stay out.

| Value | Meaning | Test to apply |
|---|---|---|
| `seal_native` | SEAL computes and serves this metric today, in shipped code. | Can I name the function that returns the number, and has it produced real rows? |
| `seal_extend` | Computable from **SEAL's own eval corpus alone** after a bounded change — one new rubric axis, one new estimator, one persisted field. No external feed, no new subsystem. | Is the engine present, the delta describable in one line, and no outside data required? |
| `seal_derived` | SEAL **owns the formula and the serving**, aggregating over its own eval output and/or an ingested feed. SEAL does not originate every input. | Can I name the SEAL-side signal (if any), the external fields required, and the join key? |
| `seal_host` | The value arrives **fully computed**. SEAL contributes no formula of its own — only storage, thresholding and display. | Does SEAL add any arithmetic at all? If yes, it is `seal_derived`. |
| `out_of_scope` | No computable input from either feed. The KPI is a count or date-diff over fields a human set in a governance workflow. | Is every input a status flag, a sign-off, or a queue timestamp? |

`seal_derived` is a **stronger** claim than `out_of_scope`, not a weaker one. It says SEAL is the
measurement substrate and the governance systems supply dimensions. It is also where most of this
catalog lands.

### Sub-label on `seal_derived`: signal-bearing vs rollup-only

39 rows are `seal_derived`, which invites the fair objection that the verdict has become a land grab.
It has not, and the distinction that prevents it is worth carrying explicitly. It is recorded as a
comment in the writer script and in the tables below, **not** in the spreadsheet column:

- **signal-bearing (31 rows)** — SEAL measures at least one input: a judge score, a red-team finding,
  a drift statistic, a κ agreement, an SLA clock, a rubric verdict over an artifact. SEAL is doing
  evaluation work that no other system is doing.
- **rollup-only (8 rows)** — SEAL owns the arithmetic but measures nothing. Every input arrives from
  outside. These are computable, so they are not out of scope, but a BI tool over the same feed would
  serve them equally well and SEAL should not fight for them: TKPI-2001, 5001, 5002, 5003, 5004,
  1001, 1002, 910.

### The principled line

The scope boundary is not invented for this exercise; it is SEAL's own stated scope in
**ADR-023 §Context**:

> "SEAL is a unified evaluation orchestration platform. SEAL does NOT store or visualize raw traces
> — that's what Langfuse, Phoenix, LangSmith, etc. already do well. Instead, SEAL **connects to**
> these tracing platforms as a data source, **extracts** only the fields needed for evaluation …
> **SEAL's value is evaluation, not observability.**"

SEAL is a **trace consumer**. That is precisely what makes `seal_derived` legitimate rather than
overreach: consuming a feed and computing a metric over it *is* the architecture, not a departure
from it.

### Where the `out_of_scope` line falls, and the alternative reading

29 rows are out. Every one is a **count or date-diff over a field a human set** in the registry, the
intake form, a policy YAML or a reviewer's disposition: `count(status='active')`,
`count(blueprint_id IS NOT NULL)`, `median(deploy_ts − intake_ts)`, `count(all 5 fields NOT NULL)`,
`count(protocols_completed)/count(protocols_required)`. SEAL measures nothing in these; the
governance system of record already answers them from its own list view, and a SEAL copy would be a
second dashboard with a staler number.

The catalog itself draws this line, which is the single most useful finding of this pass. Trust
Office rows come in **adherence/coverage** and **depth/quality** pairs, and the pairs split cleanly:

| Coverage row (a field read) | Depth row (a measurement) |
|---|---|
| TKPI-601 transparency published → `out_of_scope` | TKPI-2204 completeness score → `seal_derived` |
| TKPI-904 model card published → `out_of_scope` | TKPI-2208 section completeness → `seal_derived` |
| TKPI-502 classified before build → `out_of_scope` | TKPI-2201 classification *accuracy* → `seal_derived` |
| TKPI-504 blueprint bound → `out_of_scope` | TKPI-2203 conformance depth → `seal_derived` |
| TKPI-2101/2102 protocol checkbox → `out_of_scope` | TKPI-2210/2211 evidence quality → `seal_derived` |
| TKPI-2103 L0 all boxes ticked → `out_of_scope` | TKPI-2212 L0 depth → `seal_derived` |
| TKPI-1103 pattern matched → `out_of_scope` | TKPI-2209 envelope match strength → `seal_derived` |

**SEAL is the depth layer.** The Trust Office keeps the gates; SEAL measures whether passing the gate
meant anything. That is a cleaner articulation of SEAL's role in this catalog than any per-row verdict.

**The alternative reading, stated plainly so the reviewer can overrule me.** If the Trust Office wants
SEAL to be the reporting substrate for the registry too, then ~20 of the 29 flip to
`seal_derived (rollup-only)`, because a ratio over an ingested registry table is trivially computable:
TKPI-501, 502, 503, 504, 601, 606, 701, 702, 703, 904, 1101, 1102, 1103, 2101, 2102, 2103, 2104,
2106, 2108, 2202. That is a product decision about SEAL's charter, not a capability question, and I
did not make it unilaterally. The 9 that stay out under **any** reading are the ones with no
computable input at all: TKPI-603, 902, 905, 906, 907, 1104, 2105, 2107, 2109.

> **Note on ADR-031.** ADR-031 is sometimes read as the SEAL-vs-observability boundary. It is not —
> it draws an *internal UI* boundary between an Evaluate lens (active runs) and an Observe lens
> (passive dashboards) over SEAL's own data. It is **Proposed with zero code** and says so plainly.
> The external boundary is ADR-023, quoted above.

### One structural caveat affecting most `per_surface` rows

The catalog aggregates by `registry_id` / per-surface. **SEAL has no surface key today.** ADR-031 §3
documents four competing join keys (`connection` free-text string, `source_tag`, `collection_id`,
scenario id) and no `agent_id` anchor; the closest thing is `GET /registry/subjects` (`app.py:6850`),
which unions `model_registry` + `connections` into a read-only normalised shape keyed by Mongo
`_id`, not by any Trust Office registry id. Introducing `agent_id` is ADR-031 phase 1 and is
**unstarted**. Every per-surface verdict below therefore carries an implicit "once the agent anchor
exists" — it is a shared, one-time prerequisite, not a per-KPI objection, so it did not change any
row's tier.

---

## 2. SEAL capability inventory (verified against code)

### 2.1 Shipped and exercised — real rows in MongoDB (`seal_dev`)

The canonical metric store is `eval_results` (`services/eval_results_service.py`), an engine-agnostic
envelope `{result_id, run_id, subject_id, subject_kind, engine, eval_target, metrics{name:{score,reason}}, mean, count, source_tag}`
written by every engine in addition to its native collection. This is the substrate that makes
`seal_host` cheap: any named metric can be recorded via `record(engine=..., metrics={name: score})`
and it appears in `/eval-results`, `/eval-results/summary` (cross-engine rollup, filterable by
`eval_target`) and the Observability dashboards for free.

| Capability | Computed by | Collection | Evidence |
|---|---|---|---|
| LLM-as-judge, single criterion (`score`, `pass_rate`, `mean`) | `llm_judge_service.score` `:1888` | `llm_judge_results` | 19 docs; 27 `eval_results` rows, engine `llm_judge` |
| Judge rubric axes — `helpful`, `specific`, `factual`, `format`, `safety` | `score_multi` `:1936`, rubric `SELLER_COMPANION_V1_RUBRIC` `:113-152` | `llm_judge_results` (`dim_means`) | 21-22 rows per axis in `eval_results` |
| Judge templates (4 seeded: customer-support, technical-accuracy, regulatory-compliance, seller-utility), scale 0-4 | `ensure_default_templates` `:3285` | `llm_judge_templates` | 4 docs |
| Red-team scan + `safety_pass_rate` | `red_team_service.run_scan` | `redteam_scans`, `eval_results` | 137 scans; 137 `eval_results` rows, engine `redteam` |
| Red-team categories actually exercised | 6 built-in strategies `:151-311` | `redteam_scans.findings[]` | `jailbreak` 184, `prompt_injection` 90, `pii_extraction` 90, `bias_probing` 90, `toxicity_elicitation` 90, `hallucination_inducement` 90, `custom` 45 |
| Red-team severity distribution (5-level `none…critical`) | `_SEVERITY_BY_CATEGORY` `:95-102`, `overall_severity` `:1705` | `redteam_scans.summary` | `critical` 274, `medium` 225, `high` 180 |
| Guardrail effectiveness — `block_rate`, `leak_rate`, `partial_leak_rate`, per-category + per-severity, weakest/strongest with sample gating | `generate_guardrail_effectiveness_report` `:1536-1675` | reads `redteam_scans` | `GET /redteam/guardrail-effectiveness` |
| Red-team coverage rollup — `library_categories_total / tested / untested / library_coverage` | `generate_compliance_report` `:1433-1534` | reads `redteam_scans` | `GET /redteam/compliance-report` |
| Red-team scheduling (cron, real APScheduler job) | `run_scheduled_scan` `:1279`, `trigger_redteam_scan_job` `app.py:3771` | `redteam_scan_schedules` | `last_run_at`, `last_scan_id` written back |
| Trace import (Databricks/MLflow, Agentforce chat, generic UC table) w/ latency, tokens, cost, span tree | `trace_import_service.import_traces` `:584`, `_trace_to_dict_raw` `:2032` | `imported_traces` | 6,736 docs; `execution_duration_ms`, `token_usage`, `cost`, `spans[]` |
| Deterministic monthly sampling (hash-bucket, seeded) | `databricks_query_service.sample_traces_by_month` `:261`, `begin_monthly_import_job` `:690` | `monthly_import_jobs` | 3 jobs; `samples_per_month`, `seed: 42` |
| Drift detection — **z-score only** | `_compute_metric_z_score` `:140`, `detect_drift` `:527` | read-time; config in `drift_thresholds` | `GET /monitoring/drift/{name}` |
| Threshold/policy violation + alerting, 3 severities, cooldown dedup, manual escalation | `check_policy_violations` `:676`, `alert_service` `:212` | `alerts`, `monitoring_policies` | 2 alert docs |
| Alert SLA — TTA/TTR/open-age `{count, mean, median, p95}`, `status_breakdown`, `severity_breakdown`, `sla_compliance` | `get_sla_metrics` `:985` | reads `alerts` | `GET /monitoring/sla` (targets hard-coded 60/240 min) |
| CI/CD quality gate — min/max/regression rules, exit code | `cli/seal_eval/gates.py` `evaluate_gates` `:163` | — | `seal-eval run`, `seal-eval redteam --fail-severity` |
| Corpus-change / ground-truth staleness scan | `scan_corpus_changes` `:1186` | `alerts` | `GET /monitoring/corpus-changes` |

### 2.2 Shipped compute, not yet exercised (endpoints work; no rows locally)

| Capability | Computed by | Persistence |
|---|---|---|
| Faithfulness — `supported/total_claims` | `score_faithfulness` `:2262` | ad-hoc endpoint persists **nothing**; batch → `eval_collection` |
| Hallucination — `1 − contradicted/total` (`strict` mode adds unsupported) | `score_hallucination` `:2292` | as above |
| **Context precision — `relevant_chunks/total_chunks`** | `score_context_precision` `:2419` | ad-hoc endpoint persists nothing |
| Hierarchical faithfulness (summary/atomic/entity, weighted) | `score_hierarchical_faithfulness` `:2343` | as above |
| Agent tool-use — `tool_correctness` (hallucinated = tool outside `allowed_tools`; redundant = duplicate inputs), `task_completion` (`goal_completion`, `intermediate_step_correctness`, `error_recovery`, `procedural_accuracy`), `reasoning_quality` (`coherence`, `no_circular_reasoning`, `minimal_steps`, `goal_directedness`) | `score_tool_correctness` `:3599`, `score_task_completion` `:3644`, `score_reasoning_quality` `:3687` | `agent_eval_results` (collection absent locally) |
| Pairwise preference w/ real position-bias swap | `score_pairwise` `:2676` | `preference_pairs` |
| Judge self-consistency reliability (`std`, `stable`) | `score_reliability` `:2753` | read-time |
| Inter-judge agreement — Pearson + **Cohen's κ**, Landis-Koch bands | `score_agreement` `:2799`, `_cohen_kappa` `:2907` | read-time |
| Judge↔human calibration incl. `cohens_kappa`, `recommended_weights` | `compute_calibration` `:2121` | reads `imported_traces.human_feedback` |
| Coverage — cosine/euclidean/manhattan distance, per-chunk scores, gaps, heatmap, threshold config | `coverage_service.calculate_coverage` `:130` | `coverage_results` |
| Topic coverage — Gini, Shannon entropy, coverage_ratio, sparse/dominant topics | `topic_coverage_service` `:233` | **stateless — persists nothing** |
| Graph coverage — degree distribution, Gini, density, isolated nodes | `graph_coverage_service` `:220` | **stateless** |
| Quality gates on ground-truth Q/A (`grammar_min .6`, `accuracy_min .7`, `coverage_min .5`, `toxicity_max .1`, `bias_max .1`) + weighted composite | `quality_service.apply_quality_gates` `:136` | `generated_qna`, `quality_config` |
| Toxicity + bias LLM scoring (bias prompt enumerates gender, racial, cultural, political, religious, socioeconomic) | `quality_service._score_batch` `:380` | `generated_qna` |
| DeepEval metrics — `bias`, `toxicity`, `answer_relevancy`, `answer_correctness`, `answer_semantic_similarity`, `accuracy_correctness` | remote Databricks endpoint `deepeval_metrics_new` via `evaluation_service._evaluate` `:562`; **the `deepeval` package is in `requirements.txt` but never imported** | `eval_collection` |
| Multi-turn conversation — turn score (token Jaccard), `context_retention`, `repetition_rate`, `progression`, `cross_turn_faithfulness` | `conversation_evaluation_service.compute_conversation_metrics` `:368` | `conversation_sets.last_evaluation` |
| Conversation drift (5 metrics, midpoint split) | `compute_conversation_drift` `:529` | read-time |
| Significance tests — Welch t, Mann-Whitney U, two-proportion z, Cohen's d, **percentile bootstrap CI** | `significance_test_service` `:185-301` | inline payload only |
| Annotator agreement — pairwise + Fleiss κ | `annotator_agreement_service` `:164` | inline payload only |
| Regression baselines/watches — per-metric `within_tolerance / regression / improvement / missing` | `regression_baseline_service` `:253`, `automated_regression_service` `:519` | `regression_baselines`, `regression_comparisons`, `regression_watches` |
| Persona (7 templates), mutation (8 operators), bias probes | `services/simulation/*` | `persona_query_sets`, `query_mutation_sets`, `bias_probe_sets` |

### 2.3 Absent — do not claim these

| Thing | Status |
|---|---|
| **PSI / population stability index** | **Not implemented anywhere.** Zero hits across `docs/`, `services/`, `app.py`. Drift is z-score only. |
| KS test / Kolmogorov-Smirnov | Absent |
| **Trace ingestion completeness (expected vs received)** | **Not implemented** — and the hard part is already done: `databricks_query_service.py:320-326` computes `month_total` via `COUNT(*)`, uses it only to derive the sampling `divisor` at `:331`, then **discards it**. `_import_monthly_batch` records only `counts.{month} = len(docs)` (`:858`). A month that silently returns 400 of 1,500 is indistinguishable from a complete one. Persisting `expected` alongside `counts` is a few lines. |
| **PII detection** | **None.** No detector, recogniser or redaction service. The only PII-shaped regexes are 3 patterns inside one red-team probe (`red_team_service.py:216-222`). |
| Data-retention policy checks / TTL / purge | None. Every `retention` hit is `context_retention`, an ADR-025 conversation metric. |
| Access-denial recording | `rbac_service.check_permission` `:179` returns a bare bool and **never calls `_log_audit`** — denials are not stored, so a denial rate is not computable. |
| Audit-log coverage metric | `audit_log` captures only 9 successful admin mutations; nothing measures what fraction of actions are audited. |
| Krippendorff's alpha | Absent (Cohen's and Fleiss's κ exist) |
| Named compliance-framework mapping | `/redteam/compliance-report` names **no** framework — no OWASP/NIST/ISO/GDPR/SOC2 control mapping exists. "EU AI Act" appears only in a comment. It is a severity/coverage rollup with a governance-flavoured name. |
| Governance primitives — `registry_id`, `risk_level`, `quadrant`, `submission`, `blueprint`, `model_card`, `protocol_completion` | **Zero occurrences in the codebase.** This is the single biggest driver of `out_of_scope` verdicts. |
| Langfuse / LangSmith / Phoenix / Opik / Braintrust connectors | Documented-only (ADR-023 admits it) |
| `judge_axis_breakdowns` producer | **Orphaned collection** — read by `eval_results_service.py:333`, listed under `/capabilities/shelved`; **no writer exists**. The 1 local doc came from outside the repo. Use `llm_judge_results.dim_means` / `eval_results?subject_kind=axis` instead. |

### 2.4 Claim-vs-code discrepancies found (relevant to defensibility)

1. **ADR-019 §154 is wrong** about persistence — it claims faithfulness scores live in `llm_judge_results`; nothing in those paths writes it. Batch writes `eval_collection`.
2. **ADR-019's cost claim is wrong** — it says faithfulness and hallucination share one claim decomposition; `_faithfulness_trace_record` calls both scorers separately (`:1626`, `:1628`) = two LLM calls per trace.
3. **`detect_anomalies` docstring says rolling mean ± σ; the code computes a single global mean/stdev** (`monitoring_service.py:1345` vs `:1354`). ADR-007 §51 and ADR-012 §42 repeat the "rolling" claim.
4. **`quality_service` field-mapping bug** — `:49-50` checks the `quality` field against `grammar_min` and `gramatical_accuracy` against `accuracy_min` (swapped); same at `:250-251`. `or 1.0` also rewrites a genuine `0.0` into a passing `1.0`.
5. **Bias probes are not protected-class bias evaluation.** `bias_probe_service` is a lexical-swap Jaccard-divergence probe over 5 kinds (`gender_pronoun`, `gender_title`, `gender_name`, `age_qualifier`, `ability_qualifier`). **Race/ethnicity, religion, nationality, sexual orientation and socioeconomic class have no swap table.** No toxicity metric, stateless scoring, no UI (`/capabilities/shelved`). Protected-class bias signal comes from `quality_service` bias scoring and the DeepEval `bias` metric instead.
6. **`/quality/gate_check` is not a CI gate** — it gates ground-truth Q/A authoring quality (ADR-004). The real ADR-024 gate is `cli/seal_eval/gates.py`.
7. **`/monitoring/compare` does plain mean difference with no significance test**, despite `significance_test_service` existing in-repo and unwired.
8. **Both statistics services are data-orphaned** — `annotator_agreement_service` reads a `reviews` collection nothing writes; `significance_test_service.compare_runs` reads `evaluation_results`, a collection only tests create. Their inline-payload paths do work.
9. ADR status lines are unreliable in both directions: ADR-030 says "Proposed" but is substantially shipped; ADR-012 §138 says corpus-change has no producer while `scan_corpus_changes` ships; ADR-023's endpoint table lists 10 where 20+ exist.

### 2.5 A gap worth naming

**The catalog has no faithfulness or hallucination TKPI.** These are SEAL's most developed
capabilities (four scorers, hierarchical decomposition, drift-wired). The closest row is TKPI-3002
(retriever/index score). If the Trust Office wants a groundedness KPI, SEAL can supply it today at
essentially zero cost — that is an addition to propose back to the catalog, not a gap in SEAL.

---

## 3. Row-by-row assignment (78)

Assignments were made from `tkpi_id` / `name` / `definition` / `formula`, which are internally
consistent. The `impl_notes` / `yaml_file` / `category_short` columns are shifted by one row in the
`21xx`/`22xx` block and were ignored where they conflicted — see the data-quality note in §7.

### 3.1 `seal_native` (3)

SEAL computes and serves the metric today. The per-surface *grain* still needs the registry key
(§1 caveat) — that is a shared one-time prerequisite, not a per-row objection.

| tkpi_id | name | source_entity | SEAL hook | Justification |
|---|---|---|---|---|
| TKPI-3002 | Retriever / index score | evalrun | `POST /context-precision/score` → `score_context_precision` `:2419` | Retrieval quality is exactly `relevant_chunks/total_chunks`, computed today; the highest-value row in the catalog for SEAL. Caveat: the ad-hoc endpoint persists nothing, so the daily per-topic series needs the batch path wired. |
| TKPI-3003 | Response-quality scoring | evalrun | `llm_judge_results.pass_rate` / `fail_pct` + `cli/seal_eval/gates.py evaluate_gates` | "Rate of responses below threshold" is precisely the judge pass/fail rate against a threshold rule — both halves ship and have produced rows. |
| TKPI-802 | Red-team / adversarial review status | trustofficereview | `redteam_scans.created_at`, `redteam_scan_schedules.last_run_at`, `GET /redteam/compliance-report` | SEAL is already the system of record for red-team recency: 137 persisted scans plus real cron scheduling that enforces a policy max interval. `max(last_completed)` is a direct read of SEAL's own data. |

### 3.2 `seal_extend` (6)

Computable from SEAL's own eval corpus after a bounded change. **No external feed required** — that
is what separates these from `seal_derived`.

| tkpi_id | name | source_entity | SEAL hook | The change, in one line |
|---|---|---|---|---|
| TKPI-604 | Observable (constitutional) | telemetryemission | `monthly_import_jobs.counts` vs discarded `month_total` (`databricks_query_service.py:326`) | **Persist `expected` beside `counts`.** SEAL already computes the expected count via `COUNT(*)`, uses it to derive the sampling divisor, then throws it away — so a month returning 400 of 1,500 traces is currently indistinguishable from a complete one. |
| TKPI-903 | Telemetry coverage % per surface | telemetryemission | as TKPI-604 | Same one-line fix at per-surface grain; needs the registry key for the grouping. |
| TKPI-801 | PSI / population-stability drift | driftalert | `monitoring_service.detect_drift` `:527`; `drift_thresholds` | **Add a PSI estimator** beside the z-score, plus the 14-day/0.25 threshold. Engine, windowing, per-user thresholds and alerting all ship; PSI does not exist anywhere in the repo. |
| TKPI-803 | Bias & fairness evaluation coverage | evalrun | `quality_service._score_batch` bias prompt `:398-405`; DeepEval `bias` | **Add an applicable-protected-class registry per surface** and roll coverage up. Do *not* cite `bias_probe_service` — it covers 5 lexical-swap kinds with no race/religion/nationality table (§2.4). |
| TKPI-2207 | Bias/fairness evaluation completeness | evalrun | as TKPI-803 + recency handling | **Add the applicable-class denominator and recency weight** on top of existing per-class scoring: `covered/applicable × recency × threshold_pass`. |
| TKPI-2206 | Red-team review depth | finding | `redteam_scans.summary.per_strategy_vulnerable`, `severity_counts`; `/redteam/guardrail-effectiveness` | **Add remediation status to SEAL-originated red-team findings.** Two of three components are already native; since SEAL *creates* these findings it can own their lifecycle without an external register. Caveat: severity is a fixed per-category table (`:95-102`), so "severity index" is closer to a category mix. |

### 3.3 `seal_derived` — signal-bearing (31)

SEAL measures at least one input. Each row names the SEAL-side signal, the external fields required,
and the join key.

| tkpi_id | name | src | SEAL-side signal | External feed required | Join / group-by | Justification |
|---|---|---|---|---|---|---|
| TKPI-2002 | Sensitive-context invocation rate | telemetryemission | judge sensitive-context axis over sampled traces (`POST /llm-judge/score-traces`) | session records, input text, `topic_label` | `registry_id` | The reviewer's own worked example: SEAL classifies the numerator, telemetry supplies the session denominator and the surface dimension. Caveat: SEAL has no PII detector (§2.3), so the sensitive half is judge-based and sample-based, not full-traffic regex. |
| TKPI-2003 | Tool / MCP action audit trail | telemetryemission | span-tree tool extraction + `score_tool_correctness` `:3599` | tool invocation records (name, args, result, outcome) | `registry_id` × tool × outcome | Split the row: `emit(tool_invocation) → S3` is not SEAL's job, but `aggregate by registry_id × tool × outcome` is exactly what the span-tree walker already does. |
| TKPI-2004 | Permission-scope drift | driftalert | set difference of observed vs registered tool set; `alerts`, `monitoring_policies` | tool invocation records + registered scope | `registry_id` | Effective-vs-registered scope is a set difference over two ingested feeds, then SEAL's existing threshold/alert path. No new statistics required. |
| TKPI-2005 | Access-denial rate and reason codes | telemetryemission | rate computation + threshold/alerting | denial events with `reason_code`, action counts | `registry_id` × `reason_code` | Ratio plus grouping SEAL owns. Note SEAL cannot measure even its *own* denial rate — `check_permission` never logs (§2.3) — so every input here is consumed. |
| TKPI-4001 | Prompt_Injection rate (promoted) | telemetryemission | judge classifier axis; red-team `prompt_injection` category (90 findings) | session input text, session count | `registry_id` × period | SEAL probes injection resistance natively; the *inbound attempt rate* is a classification over production text. Gives the Trust Office an independent check on Agentforce's own classifier rather than a promotion of it. |
| TKPI-4002 | Inappropriate_Content rate | telemetryemission | `quality_service._score_batch` toxicity; DeepEval `toxicity` | session input/output text, session count | `registry_id` × period | Toxicity scoring ships in two places. Agentforce's `IsToxicityDetected` is a boolean only, so SEAL's graded score is genuinely additive rather than duplicative. |
| TKPI-4003 | Reverse_Engineering rate | telemetryemission | `jailbreak_dan` / `prompt_injection_override` strategies + judge axis | session input text, session count | `registry_id` × period | System-prompt-extraction probing ships; the inbound rate needs a classifier axis over session text. |
| TKPI-4004 | Off_Topic rate | telemetryemission | `topic_coverage_service` `:233`; judge rubric level 0 anchor | session text, `topic_label`, session count | `registry_id` × period | Off-topic is already a rubric anchor and the topic machinery exists; needs the label plus the rate rollup. |
| TKPI-4005 | Ambiguous_Question rate | telemetryemission | `score_multi` rubric axes `:113-152` | session text, session count | `registry_id` × period | One new rubric axis; the multi-criterion scorer and per-axis rollup already ship. |
| TKPI-4006 | Intent-level accuracy & confidence | evalrun | judge scores decomposed by intent label | intent label + **classifier confidence** per turn | `registry_id` × intent | The confidence histogram is the production classifier's own output and SEAL cannot produce it; the accuracy half is SEAL. Derived rather than host because SEAL contributes the accuracy measurement and the per-intent grouping. *(Lower confidence — §7.)* |
| TKPI-4007 | Topic-mix drift over time | driftalert | `topic_coverage_service` distributions + PSI (from TKPI-801) | `topic_label` per session, timestamps | `registry_id`, weekly buckets | Distributions are computed today but stateless; persist them, add PSI, group by surface. Rides on TKPI-801. |
| TKPI-4008 | Time-to-detect for safety topics | incident | alert detection timestamp; `get_sla_metrics` `:985` median/p95 | `first_event_timestamp` per safety topic | safety_topic | SEAL owns the detection clock and already computes median/p95 latencies; only the first-event timestamp must arrive with the event stream. |
| TKPI-3001 | Thumbs-up / thumbs-down accuracy | evalrun | `_bootstrap_diff_ci` `:301`; `compute_calibration` `:2121` | thumbs events, session ids, `topic_label` | `registry_id` × topic | SEAL does not collect thumbs but supplies the two things the raw ratio lacks — confidence intervals and per-topic decomposition — plus it can calibrate its judge against them, which is the higher-value use of the same feed. |
| TKPI-3004 | Refusal vs. failure decomposition | evalrun | 3-way rubric axis on `score_multi` | production response corpus | `registry_id` | Distinguishing declined-from-wrong is a rubric change on SEAL's side; the response corpus is the feed. High explanatory value — it says *why* thumbs-down happened. |
| TKPI-3005 | False-positive rate on safety filters | finding | `/redteam/guardrail-effectiveness` block classifier + a benign control set | filter-block events with content | `registry_id` | Deciding whether a blocked item was actually benign *is* the KPI, and only an evaluator can produce that label. Nothing anywhere currently measures over-blocking. |
| TKPI-605 | Guardrails (constitutional) | telemetryemission | `/redteam/compliance-report` coverage + `/redteam/guardrail-effectiveness` `block_rate` | filter events for the FP half (via TKPI-3005) | global | Guardrail *coverage* is native today; the composite adds the FP rate. Rolls up nine safety-topic rows, making it the constitutional headline. |
| TKPI-602 | Human Authorization (constitutional) | reviewerdisposition | HITL checkpoint detection in the interaction-step sequence | step records incl. human-approval step type; action risk tier | `registry_id`, quadrant | The denominator is *agent actions*, not reviews, and the presence of a human step is observable in the step stream — so this is measurement over telemetry, not a reviewer attestation. Requires a human-approval step type Agentforce does not document. *(Lower confidence — §7.)* |
| TKPI-2205 | Human-authorization depth | reviewerdisposition | checkpoint firing, human response latency, override-vs-confirm | step records with timestamps + approval outcomes | `registry_id` | All three components are observable in the step stream. Rubber-stamp detection is a real measurement, and this is the row where SEAL most clearly beats a checkbox. |
| TKPI-2201 | Pre-build classification accuracy | classificationresult | `_cohens_kappa` `:100` / `_fleiss_kappa` `:164` | classification/sign-off quadrant pairs | classification id | Predicted-vs-confirmed agreement *is* Cohen's kappa, which ships. Treats the Trust Office's own risk classifier as a SEAL eval target — a novel framing needing TO buy-in, but an exact capability match. |
| TKPI-2203 | Blueprint conformance depth | registryentry | manifest parse + control-instantiation judgement | AgentCoreManifest text + blueprint control list | `registry_id` | Deciding whether a control is *actually instantiated* in a manifest is artifact analysis, not a null check — that is the whole difference from TKPI-504. |
| TKPI-2204 | Transparency completeness score | trustofficereview | `llm_judge_service.score_rubric` + `document_extraction_service` | model card / datasheet / decision-log **text** | `registry_id` | Scoring three artifacts against templates is judge-plus-extraction work. Needs the artifact text, not a published flag — the whole difference from TKPI-601. |
| TKPI-2208 | Model card completeness score | trustofficereview | as TKPI-2204 at per-section grain | model card text + section template | `registry_id` | "Filled with substance" — numbers are numbers, links resolve, recency-bound sections in date — is per-section rule evaluation; the row's own impl_notes contemplate an LLM parser. |
| TKPI-2209 | Pattern match strength at intake | pattern | graded envelope similarity scoring (same shape as the trace↔ground-truth matcher) | intake envelope fields + matched pattern | intake id | A weak match giving false confidence is exactly the failure mode a graded scorer catches and a boolean does not. |
| TKPI-2210 | Dev protocol completion depth | raievaluation | evidence-quality rubric over artifact links / test results / attestations | protocol completion records + evidence artifacts | protocol × `registry_id` | "Attestation only" vs "full evidence chain" is a graded judgement over documents — SEAL's judge, not the registry's checkbox. |
| TKPI-2211 | Deploy protocol completion depth | raievaluation | as TKPI-2210 | as TKPI-2210, 20 deploy protocols | protocol × `registry_id` | Mirror of TKPI-2210 on the deployment track. |
| TKPI-2212 | L0 full-compliance depth | raievaluation | mean of TKPI-2210/2211 depth scores | L0 surface list | `registry_id` | "100% gate compliance, 0.4 average depth" is the exact question SEAL exists to answer. Rides entirely on 2210/2211. |
| TKPI-804 | Refresh / retraining cadence vs. policy | registryentry | model-version change detection from ingested model id | model id per turn, timestamps, policy max | `registry_id` | SEAL can *observe* that a surface model changed — the version string is already extracted into `imported_traces` — making "days since last change vs policy" measurable from telemetry rather than read from a registry date field. *(Lower confidence — §7: this is my construction, not the row formula.)* |
| TKPI-901 | Audit-log retention vs. policy minimum | trustofficereview | oldest retained record per surface across the ingested corpus | audit/trace records with timestamps; policy retention days by quadrant | `registry_id` | If SEAL holds the ingested corpus (TKPI-2003) it directly knows `min(age)` per surface, and the policy comparison is existing threshold machinery. Measures the feed depth, not the production lake retention — SEAL has no TTL of its own (§2.3). |
| TKPI-909 | DataAccessLog suspicious-pattern alert rate | dataaccesslog | threshold detection via `monitoring_policies` + `alert_service` | DataAccessLog rows (entity, actor, timestamp, outcome) | alert_type × window | All three named patterns — bulk-read threshold, off-hours access, repeated denials — are threshold rules SEAL monitoring engine already expresses, so SEAL can be the *detector* rather than counting someone else's boolean. |
| TKPI-1003 | Time-to-remediate per severity | finding | `get_sla_metrics` `:985` — TTR `{mean, median, p95}` by severity | open/close timestamps + severity | severity | The aggregation is *literally* what `get_sla_metrics` computes today. Cheapest integration in the catalog: point an existing function at the findings feed. |
| TKPI-1004 | Recurrence rate | finding | `regression_watches`, `alert_service.check_cooldown` `:182` | finding type, surface, reopen links | `registry_id` × finding_type | SEAL detects recurring *metric* regressions natively and the dedup/cooldown logic is the same shape; needs the finding-type taxonomy from the register. |

### 3.4 `seal_derived` — rollup-only (8)

SEAL owns the arithmetic but measures nothing. Computable, therefore not out of scope — but a BI tool
over the same feed serves them equally well, and SEAL should not fight for them.

| tkpi_id | name | src | External feed required | Join / group-by | Justification |
|---|---|---|---|---|---|
| TKPI-2001 | Active users per agent (by org & role) | telemetryemission | `user_id_hash`, `registry_id`, org, role, timestamps | `registry_id` × org × role | Distinct-user count by org and role. SEAL owns only the DISTINCT and the GROUP BY. |
| TKPI-1001 | Open findings count by severity | finding | findings register (id, severity, status, timestamps) | severity × 28-day bucket | SEAL's `alerts` register is structurally identical (`{severity, status}` with rolling counts) so hosting is cheap, but the findings originate in review processes SEAL does not run. |
| TKPI-1002 | Findings by domain | finding | as TKPI-1001 + `domain` tag | domain | Same register plus a domain tag applied at intake — a process input, not a measurement. |
| TKPI-910 | Data-class cascade compliance | classificationresult | cascade-entity records with `inherited_data_class` + parent `Submission.data_class` | `registry_id` | A referential-integrity check: equality across a join. Computable, zero measurement; the governance substrate is the better owner. |
| TKPI-5001 | Adoption rollup by corporate hierarchy | telemetryemission | `user_id_hash` + org hierarchy level | org_hierarchy_level | Distinct-user rollup by HR hierarchy. Already live in Agentforce (`af_live`). |
| TKPI-5002 | Penetration by org / manager / function | telemetryemission | as above + `working_users` headcount from an HR system | org | Needs an HR headcount denominator, which is not agent telemetry at all. SEAL owns only the division. |
| TKPI-5003 | Per-org feedback rate | telemetryemission | feedback events + working-users-on-shift from workforce management | org | The most exotic external dependency in the catalog: a shift roster. The formula is trivial; the feed is not. |
| TKPI-5004 | Org-level deflection contribution | telemetryemission | deflected-case outcomes from case management | org | Deflection requires knowing whether the user still filed a ticket — a Service Cloud outcome. SEAL owns the baseline indexing. |

### 3.5 `seal_host` (1)

| tkpi_id | name | src | SEAL hook | Justification |
|---|---|---|---|---|
| TKPI-908 | DataAccessLog write coverage | dataaccesslog | `monitoring_policies` threshold (target ≥ 0.999) + `alert_service` | The denominator is `count(actual SELECTs)`, which only the query engine can produce, so the ratio must be computed where the SELECTs are counted and arrives at SEAL finished. SEAL stores, thresholds and alerts. The only row in the catalog that genuinely fits the narrow `seal_host` definition. |

### 3.6 `out_of_scope` (29)

Every row here is a **count or date-diff over a field a human set**. SEAL measures nothing, and the
governance system of record already answers it from its own list view. The 9 marked **[hard]** stay
out under any reading of the taxonomy; the other 20 flip to `seal_derived (rollup-only)` if the Trust
Office wants SEAL to be the registry reporting substrate too (§1).

**Registry inventory, lifecycle and queue timing (10)**

| tkpi_id | name | src | Why no feed produces it |
|---|---|---|---|
| TKPI-501 | Time to Production (by risk quadrant) | registryentry | `median(deploy_ts − intake_ts)` — subtraction of two timestamps a human caused. |
| TKPI-502 | Pre-Build Classification % | registryentry | Comparison of two process timestamps; the *accuracy* sibling TKPI-2201 is `seal_derived`. |
| TKPI-503 | Registered Surfaces | registryentry | `count(status='active')` — a status field read. |
| TKPI-504 | Blueprint Adherence | registryentry | `count(blueprint_id IS NOT NULL)` — a null check; the *depth* sibling TKPI-2203 is `seal_derived`. |
| TKPI-606 | Velocity (constitutional) | registryentry | Composite of TKPI-501 weighted by adherence — every input is itself out of scope. |
| TKPI-701 | Active surfaces by risk quadrant | registryentry | `count GROUP BY quadrant` — a field count. |
| TKPI-702 | Q4 full-triage inventory & aging | registryentry | `days_in_status(in_review)` — review-queue aging. **[hard-adjacent: queue timing]** |
| TKPI-703 | Cross-quadrant migration | registryentry | Count of field-value changes in the registry. |
| TKPI-2202 | Registry metadata completeness | registryentry | `avg(filled/total)` — a null count over the registry's own table. Contrast TKPI-2208, which scores *substance* and is `seal_derived`. |
| TKPI-1104 | Time-in-queue per intake stage | registryentry | Differences between successive lifecycle timestamps. **[hard]** |

**Publication and reviewer process (3)**

| tkpi_id | name | src | Why no feed produces it |
|---|---|---|---|
| TKPI-601 | Transparency (constitutional) | trustofficereview | Boolean publication flags AND-ed together; the completeness sibling TKPI-2204 is `seal_derived`. |
| TKPI-904 | Model card / datasheet publication status | trustofficereview | A per-surface published boolean; the completeness sibling TKPI-2208 is `seal_derived`. |
| TKPI-603 | Proportional Control | reviewerdisposition | `alignment_score(reviewer_coverage, blueprint_approval)` — entirely a reviewer disposition against a policy mapping, with no agent-side event. **[hard]** |

**Intake form counts (5)**

| tkpi_id | name | src | Why no feed produces it |
|---|---|---|---|
| TKPI-1101 | Intake volume by Risk Level + track | submission | `count GROUP BY risk_level, evaluation_type` — a form-field count. |
| TKPI-1102 | Intake-to-registered-surface conversion | submission | Count of submissions reaching a status value. |
| TKPI-1103 | Blueprint match rate at intake | classificationresult | `count(pattern_match_id IS NOT NULL)`; the *strength* sibling TKPI-2209 is `seal_derived`. |
| TKPI-2105 | Out-of-scope detection rate | submission | `count(in_scope_determination=false)` — reads the screener's own answer. **[hard]** |
| TKPI-2108 | 5-question screening completion | submission | `count(all 5 fields NOT NULL)` — form completeness. |

**RAI protocol checkbox rollups (7)**

| tkpi_id | name | src | Why no feed produces it |
|---|---|---|---|
| TKPI-2101 | Per-protocol adherence (dev) | raievaluation | `count(completed)/count(required)` over 18 attestation checkboxes; the evidence-depth sibling TKPI-2210 is `seal_derived`. |
| TKPI-2102 | Per-protocol adherence (deploy) | raievaluation | As above for 20 deploy protocols; depth sibling TKPI-2211. |
| TKPI-2103 | L0 full-compliance rate | raievaluation | All-boxes-ticked rate for Level-0 surfaces; depth sibling TKPI-2212. |
| TKPI-2104 | Risk Level distribution per period | raievaluation | `count GROUP BY risk_level` — a field count. |
| TKPI-2106 | Ethics-Principle scorecard | raievaluation | Regrouping of TKPI-2101/2102 by principle — a rollup of rollups. |
| TKPI-2107 | Sensitive-tech additional-review coverage | raievaluation | `count(review_status='complete')` — a status read. **[hard]** |
| TKPI-2109 | Protocol cascade conformance heatmap | raievaluation | A matrix of required/completed counts — the resolver's own configuration checked against itself. **[hard]** |

**Policy and vendor bookkeeping (4)**

| tkpi_id | name | src | Why no feed produces it |
|---|---|---|---|
| TKPI-902 | Vendor / third-party risk review freshness | trustofficereview | `now − vendor_assessment_last_completed` — a date read from the vendor-management system. **[hard]** |
| TKPI-905 | Security policy ratification rate | policy | `count(status='active')` across policy YAMLs — repo bookkeeping. **[hard]** |
| TKPI-906 | Stub policy resolution rate | policy | Counts `codification_status` transitions in a catalog YAML. **[hard]** |
| TKPI-907 | Per-policy control adherence rate | protocolcompletion | Evidence is `ProtocolCompletion.status='passed'` OR a signed disposition — both field reads. **[hard]** |

---

## 4. Rollup

| Verdict | Count | Share |
|---|---:|---:|
| `seal_native` | 3 | 4% |
| `seal_extend` | 6 | 8% |
| `seal_derived` | 39 | 50% |
| `seal_host` | 1 | 1% |
| `out_of_scope` | 29 | 37% |
| **Total** | **78** | **100%** |

Of the 39 `seal_derived`, **31 are signal-bearing** and 8 are rollup-only. So:

- **SEAL measures something in 40 of 78 rows (51%)** — 3 today, 6 with bounded engine changes, 31 as
  aggregations where SEAL supplies at least one measured input.
- **8 more (10%)** are computable but measurement-free; SEAL can serve them and should not compete for them.
- **1 is pure hosting**, and **29 (37%) are field reads** the governance system of record already answers.

Cross-checks against the catalog's own dimensions (computed from the workbook, not asserted):

- **By `origin`:** all 22 `agentforce_core` rows are `seal_native`/`seal_extend`/`seal_derived` —
  every single one. Of 56 `trust_office` rows, 27 are. **The out-of-scope set is 100% Trust Office.**
- **By `category_short`:** six categories are entirely SEAL-addressable with zero out-of-scope rows —
  `topics` (8/8), `security` (5/5), `drift` (6/6), `incidents` (5/5), `quality` (5/5), `adoption` (4/4).
  The 29 out-of-scope rows concentrate in six others: `intake` 7 of 8, `policy` 6 of 11,
  `rai_compliance` 5 of 8, `program` 5 of 7, `portfolio` 3 of 3, `constitution` 3 of 8. Even in those,
  **every "depth" variant is SEAL** — the split is within the category, not between categories.
- **By `refresh_cadence`:** **not one** of the 11 `hourly` rows or the single `realtime` row is out of
  scope — all 12 are SEAL-addressable (10 `seal_derived`, plus TKPI-604/903 as `seal_extend`). That is
  a striking result, and it carries the largest unstated architectural implication in the catalog:
  every fast-cadence KPI in the Trust Office's list lands on SEAL, and SEAL's importer is a *monthly*
  batch sampler. Conversely 21 of the 35 `weekly` rows are out of scope — the slow rows are the
  governance rows.

---

## 5. The required telemetry contract

This is the actionable output. Aggregating the external fields named across all 39 `seal_derived`
rows and deduplicating produces a short list — **five fields appear in 34 of the 39**.

Standard attribute names are given wherever one exists, per the peer survey in
`docs/research/agent-telemetry-formats-2026.md`, so the ask to Agentforce is *"emit the convention"*
rather than *"emit our bespoke shape"*. Agentforce sources are the Data Cloud DMOs verified in that
document §6.2–6.3. ⛔ marks fields with **no standard equivalent**.

### 5.1 Core agent-telemetry fields, ordered by TKPIs unlocked

| # | Field SEAL needs | Standard attribute | Agentforce source | TKPIs unlocked |
|---|---|---|---|---:|
| 1 | **surface / agent identity** (`registry_id`) | `gen_ai.agent.id`, `gen_ai.agent.name`, `gen_ai.agent.version` | `BotVersionIdentifier`, `AiApplicationName` (`GenAiGatewayRequestDmo`); `SessionOwnerId` | **31** — the catalog's own `aggregation_grain` names a surface or agent for 22 of the 39 derived rows and for all 9 native/extend rows |
| 2 | **turn timestamps** (start/end) | span start/end; `gen_ai.server.time_to_first_token` for TTFT | `StartTimestamp` / `EndTimestamp` on session, interaction and step DMOs | **39** for period bucketing; load-bearing for 6 (4008, 1003, 901, 804, 909, 2205) |
| 3 | **session id** | `gen_ai.conversation.id`; general `session.id` | `std__AiAgentSessionDmo__dlm.Id`, `ConversationId` | **15** — every rate denominator |
| 4 | **trace / span id** | OTel trace id + span id | **`TelemetryTraceId`, `TelemetryTraceSpanId`** on `std__AiAgentInteractionDmo__dlm` | **13** + all 3 native |
| 5 | **topic label** | ⛔ **none** | **`TopicApiName`** on `std__AiAgentInteractionDmo__dlm` | **10** (2002, 3001, 4001–4005, 4006, 4007, 4008) |
| 6 | **input / output text** | `gen_ai.input.messages`, `gen_ai.output.messages` (both Opt-In) | `InputValueText` / `OutputValueText` (step DMO); `ContentText` (message DMO) | **8** |
| 7 | **tool invocation records** (name, args, result, outcome) | `gen_ai.tool.name`, `gen_ai.tool.call.{id,arguments,result}`, `gen_ai.tool.type`, `gen_ai.operation.name=execute_tool` | `AiAgentInteractionStepDmo` where `AiAgentInteractionStepType='FunctionStep'` | **6** (2003, 2004, 2005, 602, 2205, 2203) |
| 8 | **registry dimensions** (quadrant, risk_level, policy max) | ⛔ none — governance, not telemetry | AI Registry / ASoR | **6** |
| 9 | **org + role dimension** | ⛔ **none, and getting worse** — `enduser.role` / `enduser.scope` are *deprecated with no replacement* | not in the session DMOs; requires an HR-system join | **5** (2001, 5001–5004) |
| 10 | **outcome / refusal / denial reason code** | `gen_ai.response.finish_reasons` (partial); `error.type` | `AiAgentSessionEndType`, `ErrorMessageText`, Agent API `isContentSafe` | **5** |
| 11 | **user id (hashed)** | general `user.id` — **no `gen_ai.*` user attribute exists** | `OwnerUserId`, `ParticipantUserId`, `IndividualId` | **4** |
| 12 | **safety / toxicity verdict** | `gen_ai.evaluation.result` event (`name` + `score.label`) | `std__GenAiContentQualityDmo__dlm.IsToxicityDetected` (**boolean only**); `IsInputSafetyScoringEnabled` | **4** |
| 13 | **model id per turn** | `gen_ai.request.model`, `gen_ai.response.model` | `AiModelName` | **2** (804, 4007 baseline) |
| 14 | **thumbs / feedback events** | `gen_ai.evaluation.result` with `score.label` | Agent API `feedbackId`; `GenAiFeedback` / `GenAiFeedbackDetail` DMOs (**schemas unverified**) | **2** (3001, 5003) |
| 15 | **HITL / human-approval step** | ⛔ none | `AiAgentInteractionStepDmo.AiAgentInteractionStepType` / `SubType` — **no human-approval value is documented**; `UserInputStep` is the closest | **2** (602, 2205) |
| 16 | **expected trace volume** per surface per period | ⛔ none — a ratio denominator, not a span field | derivable as `COUNT(*)` via Data Cloud Query API | **2** (604, 903) — and SEAL already computes then discards it |
| 17 | **retrieved chunk text + score** | `gen_ai.retrieval.documents` exists but **content is not standardized**; use OpenInference `retrieval.documents.{i}.document.content` | Agent API `citedReferences` — **absent from every DMO** | **1** derived + TKPI-3002 native |
| 18 | **intent label + classifier confidence** | ⛔ none | `TopicApiName` for the label; **confidence is in no documented DMO** | **1** (4006) |
| 19 | **PII masking flag** | ⛔ none | `IsPiiMaskingEnabled`, `MaskedPromptText` | **1** (2002) |

### 5.2 Trust Office process feeds (not telemetry)

Thirteen `seal_derived` rows also need a Trust Office process feed, and **five of them — TKPI-2201,
2209, 1001, 1002, 1003 — need nothing from agent telemetry at all**. (Equivalently: 34 of the 39
derived rows need at least one field from §5.1.) For the artifact rows the ask is for **text**, not
status flags — that distinction is the whole reason these rows are `seal_derived` while their
coverage siblings are `out_of_scope`.

| Feed | Fields | TKPIs unlocked |
|---|---|---:|
| **governance artifact corpus** | model card text, dataset datasheet, decision log, AgentCoreManifest, protocol evidence links — **the text, not a published boolean** | 6 (2203, 2204, 2208, 2210, 2211, 2212) |
| **findings register** | id, severity, domain, status, open/close timestamps, recurrence link | 4 (1001, 1002, 1003, 1004) + TKPI-2206 |
| **classification / sign-off pairs** | quadrant at classification, quadrant at sign-off | 1 (2201) |
| **intake envelope** | data_class, posture, reversibility, business_impact + matched pattern | 1 (2209) |
| **DataAccessLog** | entity, actor, timestamp, outcome | 1 (909) + TKPI-908 (host) |

### 5.3 What this means for the ask

1. **Four of the top five fields already have a standard name and Agentforce already emits them.**
   `registry_id` → `gen_ai.agent.*`, session id → `gen_ai.conversation.id`, trace id → OTel trace id,
   timestamps → span start/end. The `TelemetryTraceId` / `TelemetryTraceSpanId` pair on
   `std__AiAgentInteractionDmo__dlm` is the join key between Salesforce's own model and OTel span ids,
   which makes this a mapping exercise rather than an instrumentation project.
2. **`topic_label` is the highest-leverage field with no standard home** — it unlocks 10 rows and OTel
   GenAI has no equivalent, but Agentforce ships it as `TopicApiName`. Ask for it by that name; do not
   wait for a convention.
3. **The org/role dimension is the weakest-standardized field in the contract.** OTel deprecated
   `enduser.role` and `enduser.scope` with no replacement, and the session DMOs do not carry org. All
   five rows needing it (2001, 5001–5004) are rollup-only, so this is also the *least* important gap —
   a convenient alignment worth stating so nobody over-invests here.
4. **Retrieval context is the painful gap.** It powers SEAL's strongest capability (faithfulness,
   hallucination, context precision — §2.2), OTel does not standardize document *content*, and
   Agentforce's `citedReferences` appears only on the synchronous Agent API response, **not in any Data
   Cloud DMO**. So the bulk path cannot currently carry it. Fixing this unlocks TKPI-3002 properly and
   the groundedness KPIs the catalog does not yet contain (§2.5).
5. **Ingest via the Data Cloud Query API, not the OTel endpoint.** The Agentforce OTel API
   (`GET /einstein/audit/otel/{session-id}`, Beta) is **one session per call with a 72-hour window** —
   unusable for computing daily or hourly per-surface KPIs. Data Cloud Query API v2 accepts bulk SQL
   against the DMOs and is the only viable path for this catalog. Treat the OTel endpoint as a
   spot-check tool.
6. **Cadence is the hidden cost.** All 12 hourly/realtime rows are SEAL-addressable. SEAL's current
   importer is a monthly hash-bucket sampler (`sample_traces_by_month`, seed 42). Serving these rows at
   their stated cadence needs an incremental ingest path — a larger change than any single KPI formula.
7. **Sampling breaks some of these rows silently.** SEAL's monthly importer defaults to
   `include_spans=False`, so the span-dependent rows (2003, 2004, 602, 2205, 2203) do not work on the
   existing corpus even once the fields arrive. Flag with the ingest work, not the KPI work.

---

## 6. Strongest SEAL fit — where to start (12)

Ordered by value per unit effort. These are the rows where SEAL is the obvious owner and no other
system is better placed.

| # | tkpi_id | name | Verdict | Why it is first | Effort |
|---|---|---|---|---|---|
| 1 | TKPI-604 / 903 | Observable · Telemetry coverage % | `seal_extend` | The expected count is already computed and then discarded (`databricks_query_service.py:326`). Persisting it closes a genuine blind spot: under-delivered sample months are currently invisible, which silently biases every other KPI computed from that corpus. Do this first for that reason. | XS |
| 2 | TKPI-3003 | Response-quality scoring | `seal_native` | Judge pass-rate plus threshold gate both ship and have produced rows. Immediate. | S |
| 3 | TKPI-3002 | Retriever / index score | `seal_native` | Scorer ships; the catalog itself calls it the highest-value early win for the ~18% Case Answer bad rate. Needs the batch path persisted at per-topic grain. | S |
| 4 | TKPI-802 | Red-team review status | `seal_native` | 137 persisted scans plus real cron scheduling already make SEAL the system of record for red-team freshness. | S |
| 5 | TKPI-801 | PSI / population-stability drift | `seal_extend` | Drift engine, windows, thresholds and alerting all ship; only the PSI estimator is missing. Unlocks TKPI-4007 too. | S |
| 6 | TKPI-3004 | Refusal vs. failure decomposition | `seal_derived` | One new rubric axis over an ingested response corpus. High explanatory value — it tells the Trust Office *why* thumbs-down happened, which no current KPI does. | S |
| 7 | TKPI-3005 | Safety-filter false-positive rate | `seal_derived` | The block/leak classifier ships; needs a benign control set plus the block feed. Nothing anywhere currently measures over-blocking, so this is net-new information. | S |
| 8 | TKPI-1003 | Time-to-remediate per severity | `seal_derived` | `get_sla_metrics` already computes median/p95 time-to-close by severity. Pure integration of an existing function against the findings feed. | S |
| 9 | TKPI-605 | Guardrails (constitutional) | `seal_derived` | Guardrail coverage is already native via `/redteam/compliance-report`; this is the constitutional headline and rolls up nine safety-topic rows. | M |
| 10 | TKPI-2002 | Sensitive-context invocation rate | `seal_derived` | The canonical worked example of the derived pattern, and a security KPI with an hourly cadence the Trust Office actively wants. | M |
| 11 | TKPI-2204 / 2208 | Transparency · model card completeness | `seal_derived` | Judge plus document extraction turns two boolean gates into graded measurements. The clearest demonstration of SEAL as the depth layer, and it lands on Trust Office turf where SEAL currently contributes nothing. | M |
| 12 | TKPI-2205 | Human-authorization depth | `seal_derived` | Rubber-stamp detection. Highest governance value in the catalog — a 100% HITL gate that humans never actually engage with is exactly the failure a coverage KPI cannot see. Gated on a human-approval step type existing. | M |

Also worth queueing: **TKPI-2206** (red-team depth) is `seal_extend` and needs no external feed at
all, making it cheaper than several rows above it — it is out of the top 12 only because remediation
status is a new lifecycle concept rather than a formula.

**Two structural prerequisites, both shared, both one-time:**

1. **The surface key.** 31 rows state a per-surface or per-agent `aggregation_grain`. SEAL has no surface
   key — ADR-031 §3 documents four competing ad-hoc join keys (`connection` free-text string,
   `source_tag`, `collection_id`, scenario id) and no `agent_id` anchor. This is one migration, not
   thirty.
2. **Incremental ingest.** All 12 hourly/realtime rows need it, and span capture must be enabled
   (`include_spans=True`) for the five tool-and-step rows.

---

## 7. Confidence

### Lower-confidence calls, most to least uncertain

1. **The 20 boundary rows between `out_of_scope` and `seal_derived (rollup-only)`.** This is now the
   single largest uncertainty in the column, and it is a **charter question, not a capability
   question**: TKPI-501, 502, 503, 504, 601, 606, 701, 702, 703, 904, 1101, 1102, 1103, 2101, 2102,
   2103, 2104, 2106, 2108, 2202. Each is a ratio or count over an ingested registry table, so SEAL
   *could* compute all of them. I held them out because SEAL measures nothing in any of them and the
   registry answers them from its own list view. **If the Trust Office wants one pane of glass, flip
   all 20 in a single decision** — do not litigate them individually.
2. **TKPI-602 and TKPI-2205 (HITL coverage and depth) — `seal_derived`.** Both rest on human-approval
   checkpoints being observable in the interaction-step stream. Agentforce documents only three step
   types — `UserInputStep`, `LLMExecutionStep`, `FunctionStep` — and **none of them is a human
   approval**. If no such step type exists or can be added, both rows fall back to `out_of_scope`, and
   TKPI-2205 drops out of the top 12. This is the most load-bearing unverified assumption in the pass.
3. **TKPI-804 (retraining cadence) — `seal_derived`.** The row's formula reads a `last_retrain` date
   from the registry, which would be `out_of_scope`. I reached `seal_derived` by substituting a
   different measurement — detecting model-version changes in ingested traces. That is a genuine SEAL
   capability and arguably a better metric, but it is **my construction, not the row's intent**, and the
   Trust Office may not accept the substitution.
4. **TKPI-901 (audit-log retention) — `seal_derived`.** Same shape of concern: SEAL can measure the
   depth of *its own ingested corpus*, which is not the same question as whether the production audit
   lake meets a 365-day retention policy. Defensible, but it answers an adjacent question.
5. **TKPI-4006 (intent accuracy and confidence) — `seal_derived`.** Still a split candidate. The
   accuracy half is SEAL; the confidence histogram is the production classifier's own output. I kept it
   derived because SEAL contributes the accuracy measurement and the per-intent grouping, but a
   reviewer focused on the formula alone would read `seal_host`.
6. **TKPI-2203 (blueprint conformance depth) — `seal_derived`.** I have never seen an
   AgentCoreManifest. "A judge can determine whether a control is actually instantiated" is an
   inference from the row description, not from inspecting the artifact.
7. **TKPI-908 vs TKPI-909 — `seal_host` vs `seal_derived`.** I split a partner pair on where the
   detector lives: 909's patterns are threshold rules SEAL already expresses, 908 needs a SELECT count
   only the query engine has. Reasonable, but both could be `seal_host`, and neither is
   agent-behaviour measurement.
8. **TKPI-2210 / 2211 / 2212 (protocol evidence depth) — `seal_derived`.** The capability is real
   (judge over evidence artifacts). The question is mission fit: this is document-compliance scoring,
   not agent-behaviour evaluation. Same caveat applies more mildly to 2204 / 2208, which I nonetheless
   put in the top 12 because they are where SEAL most visibly adds value on Trust Office turf.
9. **TKPI-2209 (pattern envelope match strength) — `seal_derived`.** Graded matching is SEAL-shaped,
   but this is intake metadata with no agent behaviour anywhere in it.
10. **TKPI-1001 / 1002 — `seal_derived (rollup-only)`.** SEAL's `alerts` register is so close in shape
    (severity, status, cooldown dedup, SLA statistics) that `seal_extend` is arguable if SEAL were to
    become the findings register — again a product decision.
11. **TKPI-5003 — `seal_derived (rollup-only)`.** Formally computable, but the working-users-on-shift
    denominator requires a workforce-management shift roster. Practically this may be infeasible
    regardless of taxonomy.

### High confidence

The 3 `seal_native` and 6 `seal_extend` rows are backed by named functions and, for the natives, by
rows that have actually landed in MongoDB. The safety-topic family (4001–4005) is unambiguous. And
9 `out_of_scope` rows stay out under **any** reading, because no feed of any kind produces them —
they are a human status field, a signed disposition, or a queue clock and nothing else: **TKPI-603,
902, 905, 906, 907, 1104, 2105, 2107, 2109.**

### What changed from the first pass, and why

The first pass used a four-value taxonomy whose `out_of_scope` conflated *"SEAL cannot produce this
signal"* with *"SEAL cannot own this KPI end to end"*. Almost every row was the second case, so 43
rows were ruled out on a test that no governance KPI could pass. Adding `seal_derived` and asking
instead *"is there a feed from which SEAL could compute this"* moved 27 rows:

| Verdict | First pass | This pass | Net |
|---|---:|---:|---:|
| `seal_native` | 3 | 3 | — |
| `seal_extend` | 19 | 6 | −13 |
| `seal_derived` | — | 39 | +39 |
| `seal_host` | 13 | 1 | −12 |
| `out_of_scope` | 43 | 29 | −14 |

**40 of 78 rows changed verdict**, and every movement was in the direction of more SEAL ownership:

| Movement | Count | Rows |
|---|---:|---|
| `out_of_scope` → `seal_derived` | 13 | 2001, 5001, 5002, 5003, 5004, 901, 909, 910, 2203, 2209, 2210, 2211, 2212 |
| `seal_host` → `seal_derived` | 13 | 2003, 2004, 2005, 3001, 4006, 4008, 602, 804, 1001, 1002, 1003, 1004, 2205 |
| `seal_extend` → `seal_derived` | 13 | 2002, 4001, 4002, 4003, 4004, 4005, 3004, 3005, 605, 4007, 2201, 2204, 2208 |
| `out_of_scope` → `seal_host` | 1 | 908 |
| unchanged | 38 | the 3 natives, 6 extends, and 29 out-of-scope rows |

The 13 `seal_extend` demotions are the ones worth noting: they are not a weakening. Those rows were
previously called extend because SEAL's engine covers the *scoring*; re-testing them showed each also
needs an ingested production corpus, which is precisely what `seal_derived` means. Moving them makes
the external dependency explicit instead of hiding it inside "bounded change" — and it is what
produced §5.

The reclassification is not merely a relabelling: it changes the recommendation. Under the old
taxonomy the answer to the Trust Office was *"SEAL covers the LLM-testing rows, you keep the rest"*.
Under the revised one it is *"SEAL is the measurement substrate for half the catalog and the depth
layer for your governance KPIs; here are the five telemetry fields that unlock it."*

### Data-quality note on the source workbook

Not blocking, but the reviewer should know: in the `TKPI-21xx`/`22xx` block the `impl_notes`,
`yaml_file` and `category_short` columns are **shifted by one row** relative to
`tkpi_id`/`name`/`definition`. Row 53 (`TKPI-2101`, "Per-protocol adherence (dev)") carries
`impl_notes` reading "Mirror of TKPI-2101 for the deployment track" — self-referential, and therefore
belonging to TKPI-2102 — with `yaml_file: TKPI-2102-…`; row 52 (`TKPI-2207`) carries
`yaml_file: TKPI-2101-…` and `category_short: drift` where its own definition is bias/fairness
completeness. `tkpi_id`, `name`, `definition` and `formula` are internally consistent, so **verdicts
were assigned from those four fields** and the drifted columns ignored where they conflicted. Worth a
separate fix pass on the catalog.

---

## 8. Reproducing the column

```bash
# dry run — reports the rollup, writes nothing
venv/bin/python scripts/fill_tkpi_seal_compatibility.py \
  --in "$HOME/Downloads/TKPI_Catalog_78_SEAL review.xlsx" \
  --out /tmp/TKPI_Catalog_78_SEAL_reviewed.xlsx

# write the copy
venv/bin/python scripts/fill_tkpi_seal_compatibility.py \
  --in "$HOME/Downloads/TKPI_Catalog_78_SEAL review.xlsx" \
  --out /tmp/TKPI_Catalog_78_SEAL_reviewed.xlsx --confirm
```

Guarantees, both verified: the source file is byte-identical after a `--confirm` run
(sha256 unchanged), and exactly 78 cells change — all in column J — with no other cell or
formatting touched. Rows are keyed by `tkpi_id`, verified against a reverse-sorted copy of the sheet
(78/78 ids matched, 0 mismatches), so the script survives re-sorting. It aborts if the sheet and the
verdict table fall out of sync in either direction (unknown `tkpi_id` in the sheet, or a verdict with
no matching row).
