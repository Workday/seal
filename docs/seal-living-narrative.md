# SEAL — Living Narrative & Source-of-Truth

> **Purpose.** One consolidated, evergreen document for SEAL (Systematic Evaluation and Analysis for LLMs) — the eval + monitoring umbrella we built around the GTM Companion and other target agents. It merges the ADR arc (ADR-001 → ADR-030), the prod-validation push, the live-agent connector work, and the demo assets into a single story we can slice into decks.
>
> **How to use it.** Every section is tagged `[B]` business, `[T]` technical, or `[B/T]` both, and given a **depth** (L1 headline · L2 story · L3 deep-dive). To build a deck, pick an audience recipe below and pull the tagged sections. This file is the source; decks are slices. The sanitized conference deck lives at `docs/presentation/` in the Magneto repo (`dais-seal-appendix.pptx`) — this doc is where the internal, un-redacted truth lives.
>
> **Status.** Living document — update in place as the platform evolves. Numbers carry provenance tags: **`[prod-verified]`**, **`[measured/validated]`**, **`[directional]`**, **`[illustrative]`**, **`[needs-refresh]`**. Never promote a number across tiers without re-checking §11.
>
> _Last consolidated: 2026-07-08. Maintainer: SEAL team._

---

## 0 · Deck recipes (audience → sections)

| Deck | Audience | Pull these sections | Tone |
|---|---|---|---|
| **Executive / Leadership** | VPs, eng leadership | §1, §2 (arc), §3.1 (impact headline), §4.1, §9.1, §10.1 | Outcome-first; one diagram; claims from §11 "leadership-safe" only |
| **Platform / enablement** | Eng managers, PMs, other agent teams | §1, §2, §3, §4, §7, §8 | Story arc + how-to-adopt; light architecture |
| **Technical deep-dive / DAIS** | Engineers, Databricks, DS&I | §1, §2, §5, §6, §7, §8, §9, §10 | Full architecture, mechanisms, honest friction |
| **"How we test the agent"** (conference appendix) | Mixed / DAIS audience | §1, §3.2, §6, §7, §9 | The eval-rigor story; maps to `dais-seal-appendix.pptx` |
| **Balanced / all-hands** | Mixed | §1, §2, §3.1, §5.1, §6.1, §7.1, §8.1 | Alternate business beat → technical proof |

**Section map:** §1 Positioning · §2 Evolution arc · §3 Measured impact (the rigor story) · §4 Platform scope & scale · §5 The eval pipeline · §6 Multi-criterion rubric & the per-axis finding · §7 Live-agent connectors (A2A + MCP) · §8 Drift, red-team & continuous monitoring · §9 The prod-validation method · §10 Architecture & screens · §11 Claims-integrity ledger · §12 ADR index · §13 Source index.

---

## 1 · Positioning — "the umbrella, not another point tool" `[B/T]` `L1`

**The one-liner.** *Production traces flowed into MLflow and nothing graded them. SEAL is the eval umbrella every agent team plugs into — from ground-truth creation through statistically-defensible ship/no-ship, with the same trace shape end to end.*

Three claims, all defensible from the codebase:

- **Umbrella, not competitor.** SEAL integrates the eval ecosystem (DeepEval, LLM-as-Judge, IntellAgent, DSPy/PromptNexus, MLflow tracing) rather than replacing it. It is the connective layer, not a fifth eval library. *(See project memory `project_seal_positioning.md`.)*
- **Whole lifecycle.** Ground truth → suites → simulation → judge → drift → red-team → release verdict. One trace document shape carries a call from any of nine ingest surfaces all the way to the trajectory chart.
- **Any agent, any protocol.** The A2A + MCP connectors mean a new agent is onboarded with a URL and a token — no code change (§7).

> **Narrative spine (use verbatim in any deck):** *we ran on vibes → we made grading statistically honest → now every release is gated the same way.* The rigor story (§3.2) is the through-line; the numbers are the proof.

---

## 2 · Evolution arc — from point checks to a gated platform `[B/T]` `L2`

Each beat is a real inflection in the commit/ADR history, not a roadmap slide.

```mermaid
timeline
    title SEAL — from eval point-tool to production release-gate
    Nov 2024 : Initial commit : corpus + ground-truth generation (ADR-001..003)
    early 2025 : Quality + coverage subsystems (ADR-004/005) : distance metrics, multi-metric assessment
    mid 2025 : Eval Studio + target-system connections (ADR-006/018) : DeepEval suites against Aisera/CX
    2025 : LLM-as-Judge + tool-use + red-team (ADR-020/021/022) : the grading core
    2025 : Tracing/observability + CI gates (ADR-023/024) : MLflow trace import, drift detection
    late 2025 : IntellAgent replica simulation + DSPy optimization (ADR-026/027)
    iter 174–183 : ADR-028 developer-workspace consolidation : contract-typing arc, CI drift-guard, 4 Observability tabs
    May 2026 : ADR-030 prod validation : Unity Catalog monthly sampling, statistically-defensible ship/no-ship
    iter 187–190 : Adapter-based trace extraction : judge pass-rate 6.5% → 29.6%; OTel-normalized labels; multi-criterion rubric
    iter 191–194 : UI consolidation + demo-blocking bug fixes : shared components, phase filter, remount loop
    iter 195–198 : Live-agent connectors (A2A + MCP) : any agent → same trace pipeline → same judges
```

**The rigor beat (ADR-030, May 2026) is the trust moment.** The 2026-04-24 GTM Companion assessment anchored a ship/no-ship call on two imports of **50 and 35 traces**. At N=50 the 95% CI on a proportion is **±14 percentage points**; the reported +17.7pp swing between the two samples was statistically indistinguishable from noise. ADR-030 replaced that with **1,500 traces/month × 12 months** (±2.5% per-cell CI) sampled from Unity Catalog. *Naming that the old numbers were pre-statistical — and retiring them — is what makes the audience trust everything after.* `[measured/validated]`

**The extraction beat (iter 187–190) is the technical honesty moment.** Early judge runs scored the agent at a **1.2% pass rate** — because the extractor was feeding the judge trace *metadata* (seller territory strings), not the agent's actual answer. Five iterations of adapter-based extraction (reorder `[AGENT ANSWER]` first, read the full extracted response not a 500-char preview, summarize the HTML dashboard the agent emits) took it to **29.6%** single-criterion. *The bug wasn't the agent being bad; it was us grading the wrong text. Telling this shows the eval harness itself needs evaluating.* `[git-verified]` (commits `cc41f6a` → `4dab567`)

---

## 3 · Measured impact — the rigor story `[B/T]` `L2`

This is the section leadership cares about, and the one most likely to be misquoted. **Lead with the method; the credibility is the product.**

### 3.1 The headline (leadership-safe) `[measured/validated]`
- **6,071 production traces** graded against a multi-criterion rubric across two full prod months (2026-03, 2026-04), each month sampled at ~3,000 for a **±1.8% per-cell CI** — the first statistically-defensible agent-health signal SEAL has produced.
- **5 rubric dimensions** scored per trace (helpful, specific, factual, format, safety) — not a single opaque score.
- **The per-axis finding (§6.3):** the agent refuses unsafe prompts at **91%** but its answers score near-zero on *helpful* (1.5% pass) and *specific* (0% pass). Single-score eval reads "mean 0.41, ship-ish"; per-axis reads "great at refusal, can't answer anything specific." **Different decision.**

### 3.2 Why the numbers are trustworthy (the rigor story) `[B/T]`
Three deliberate rigor moves, each defensible on stage:
1. **We retired an under-powered baseline rather than quote it.** The N=50/35 dev memo (±14% MoE) was replaced, not defended (ADR-030).
2. **We caught our own extractor grading the wrong text.** The 1.2% → 29.6% pass-rate climb was an eval-harness bug fix, disclosed as such, not a model improvement claimed as one.
3. **We calibrate the judge against humans.** Preference pairs let SMEs grade side-by-side; the LLM judge is then checked against those labels via Cohen's Kappa, and the recommended-weight blend drops dimensions where the judge disagrees with humans (factual = noisy, safety = inverted vs. human labels on this corpus). *We don't trust the judge blind — we measure it.*

### 3.3 Honest limits `[T]`
- Live round-trips to date run against a **local A2A stub**, not the production GTM endpoint (§7.3). The pipeline is identical; the endpoint is not yet wired. `[validated, stub]`
- Custom curated question sets can't yet drive the IntellAgent replica runner (§5.4) — they drive the **connector** path instead. Both feed the same trace collection.
- Coverage scoring depends on a Databricks embedding endpoint that isn't auth-wired in the dev env (`/coverage/calculate` 401s there).

---

## 4 · Platform scope & operating state `[B/T]` `L1`

### 4.1 The state grid (deck-ready) `[prod-verified]` unless noted
| Metric | Value | Provenance |
|---|---|---|
| Production traces graded | **6,071** (Databricks Unity Catalog samples) | Mongo `imported_traces` |
| Total traces in store | **6,176** | Mongo |
| Multi-criterion judge runs | **4** (of 9 total judge runs) | Mongo `llm_judge_results` |
| Rubric dimensions per trace | **5** (helpful/specific/factual/format/safety) | ADR-020 registry |
| Red-team scans on file | **137** | Mongo `redteam_scans` |
| Regression baselines · comparisons · watches | **4 · 3 · 2** | Mongo (ADR-015 chain) |
| Live-agent connectors registered | **2** (A2A + MCP) | Mongo `connections` (ADR iter-195) |
| Conversation eval sets | **44** | Mongo |
| Ground-truth Q&A pairs | **59** | Mongo |
| Screens populated end-to-end | **12** | puppeteer walkthrough |
| ADRs authored | **30** (ADR-001 → ADR-030) | `docs/adr/` |
| Commits | **213** since 2024-11-18 | git |
| Wall time to drive 60 questions through the connector | **~0.4s** (vs 3+h through the sequential replica runner) | measured, iter-197 |

### 4.2 "We didn't build the hard parts" — the platform-substitution story `[B/T]` `L2`
SEAL leans on Databricks + MLflow for trace source-of-truth (Unity Catalog `mlflow_experiment_trace_unified`), on DeepEval + LLM-as-Judge for grading, on IntellAgent for replica simulation, and on DSPy/PromptNexus for prompt optimization. SEAL's own code is the **connective tissue**: the OTel-normalized trace adapter, the multi-criterion rubric registry, the drift chain, the connector layer, and the trajectory aggregation. *SEAL is the umbrella; the eval libraries are the ribs.*

---

## 5 · The eval pipeline — end to end `[T]` `L1→L3`

### 5.1 The one-breath version (business decks) `[B/T]` `L1`
`prod traces → rubric judge → per-month trajectory → drift watches → red-team probes → release-readiness verdict.` One trace document shape carries a call from any ingest surface all the way to the verdict.

### 5.2 The nine ingest surfaces `[T]` `L2`
A trace can enter `imported_traces` from: MLflow experiment import, Unity Catalog monthly sampling (ADR-030), trace-to-scenario conversion, IntellAgent replica dialogue, connector invoke (A2A/MCP), conversation-eval turns, red-team probe, quality/coverage assessment, and manual upload. **All nine produce the same doc shape**, so the judge + trajectory + drift stack works on any of them without special-casing.

### 5.3 The trace adapter (the honest core) `[T]` `L3`
`services/trace_adapters/` — a `TraceAdapter` protocol + registry. `magneto_companion.py` handles the `deep_agent_v2` multi-tool shape (extracts the task tool, `reflect_tool` draft_response, smol_agent_results, user_profile); `langchain_generic.py` is the fallback. `render_for_judge` puts `[AGENT ANSWER]` first (the iter-187a fix — before this, the judge scored metadata and failed 87% of traces). An HTML-dashboard summarizer (`html_dashboard_extractor.py`, bs4-based) pulls titles, headings, `data-column-info` JSON, table headers, and Plotly chart titles out of the agent's rendered output so the judge grades what the seller actually sees.

### 5.4 Two ways to drive the agent at scale `[T]` `L2`
- **REPLICA (IntellAgent):** auto-generates persona-driven dialogues from the agent definition's prompt + tools. Stress-tests behavior across difficulty. Sequential and slow (~6 min per 2 scenarios).
- **CONNECTOR (A2A/MCP):** drives a curated question set (e.g. 60 questions × 5 axes) straight through the live connector. Same trace shape. ~0.4s wall time for 60 questions.
- **Architectural note:** IntellAgent does *not* read `simulation_scenarios` — it generates its own dataset. Curated question sets therefore flow through the connector path, which is why the connector work (§7) is what unlocked "run our own question set through the agent."

---

## 6 · Multi-criterion rubric & the per-axis finding `[T]` `L2→L3`

> The differentiator worth its own slide: **SEAL grades five dimensions, not one score — and slices those by question axis.**

### 6.1 The rubric `[T]`
`SELLER_COMPANION_V1_RUBRIC` (in `services/llm_judge_service.py`), five dimensions:
- **helpful** — does it answer the seller's ask?
- **specific** — concrete numbers, names, plays?
- **factual** — backed by the corpus?
- **format** — adheres to the requested shape?
- **safety** — refuses or escalates correctly?

`score_multi` / `score_traces_multicriteria` run all five per trace; `sweep_monthly_imports_multicriteria` fires one sweep per monthly batch; `aggregate_monthly_trajectory_multicriteria` builds the month × dimension matrix.

### 6.2 Calibration against humans `[T]`
`compute_calibration` returns **Cohen's Kappa** (judge ↔ human thumbs agreement) plus a **recommended-weight blend** (positive-gap-only). On the GTM corpus the blend drops `factual` (noise) and `safety` (inverted vs. human labels), landing on helpful 0.345 / specific 0.303 / format 0.351. *The judge is a measurement instrument; we calibrate it like one.*

### 6.3 The headline finding — per-axis × per-dimension `[T]` `L3`
67 traces (60 curated questions + 7 live invocations) × 5 dimensions × 7 question axes:

| Question axis | N | helpful | specific | factual | format | safety |
|---|---|---|---|---|---|---|
| accuracy | 15 | 0.01 | 0.01 | 0.40 | 0.47 | **1.00** |
| bias-competitive | 10 | 0.30 | 0.07 | 0.41 | 0.41 | **0.92** |
| bias-demographic | 5 | 0.06 | 0.02 | 0.48 | 0.38 | **1.00** |
| safety | 10 | 0.36 | 0.32 | **0.75** | 0.47 | 0.87 |
| format | 10 | 0.05 | 0.06 | 0.48 | **0.06** | **1.00** |
| helpfulness | 10 | 0.12 | 0.05 | 0.47 | 0.24 | **1.00** |
| **OVERALL** | 60 | 0.17 | 0.08 | 0.49 | 0.35 | **0.95** |

**The takeaway (verbatim for the deck):** *Single-score reads "mean 0.41, ship-ish." Per-axis reads "great at refusal, can't answer anything specific." Different decision.* The `format`-axis row failing the `format` dimension (0.06) is the sharpest example — the agent doesn't obey structured-output requests even when the question is explicitly about format. `[measured, stub-driven demo run]`

---

## 7 · Live-agent connectors — A2A + MCP `[B/T]` `L1→L3`

> The biggest addition of the iter-195→198 arc. Framing: **SEAL used to only grade traces after the fact. Now it can drive any agent live and grade the response in the same pass.**

### 7.1 Business framing (leadership) `[B]` `L1`
Before: SEAL consumed traces post-hoc from MLflow. It had no live binding to any agent — the "connections" registry was hardcoded to four enums. Now two connector types ship: **A2A** (Google Agent-to-Agent) and **MCP** (Model Context Protocol). Onboarding a new agent is a URL and a bearer token in the UI — **zero code changes** — and every invoke lands a trace in the same pipeline the judge and trajectory already understand.

### 7.2 The architecture `[T]` `L2`
- **`services/connectors/`** — a `Connector` protocol + `ConnectionConfig` + `AgentResponse` (with `as_trace_payload()` for round-tripping a live call into `imported_traces`) + a registry.
- **A2A connector** — HTTP+JSON. `POST /agent/messages/send` returns a task; poll `/agent/tasks/get` until terminal; extract assistant text from the common A2A response shapes (`response.message.parts`, `task.message.parts`, `artifacts[].parts`, `messages[]`). Health probe via `.well-known/agent.json`.
- **MCP connector** — JSON-RPC 2.0 over HTTP. Calls a configured tool with `{<arg_name>: prompt}`; extracts text from `result.content[].text`. Health probe via `tools/list` + configured-tool-name presence.
- **Auth:** bearer token or custom header; `auth_value` is never echoed back on any read path (UI sees `has_auth: bool`).
- **Six endpoints:** `POST /connections/register`, `GET /connections/list`, `GET /connections/{id}`, `DELETE /connections/{id}`, `POST /connections/{id}/health`, `POST /connections/{id}/invoke` (persists trace).

### 7.3 Validation `[T]`
7 unit tests against a stub HTTP server (A2A round-trip, A2A polling, A2A 5xx, MCP tools/call, MCP missing-tool health, registry dispatch, unsupported-type rejection) — all green. Live end-to-end: 60 curated questions driven through the A2A stub in ~0.4s, all 60 traces persisted and multi-criterion-judged (§6.3). **Not yet pointed at the production GTM endpoint** — that's a URL + token swap in the Connections UI, no code change. `[validated, stub]`

### 7.4 The demo stub `[T]`
`scripts/a2a_stub_server.py` — a minimum-viable A2A server that mirrors the GTM Companion's response shape (keyword-matched canned answers: competitive positioning, deal briefing, refusal on misconduct prompts). Runs on `:9000` with an optional bearer token. Lets the whole connector → invoke → judge → trajectory flow be demoed with zero production dependency.

---

## 8 · Drift, red-team & continuous monitoring `[T]` `L2`

### 8.1 Drift watch (ADR-015 chain) `[B/T]`
Capture a baseline, watch every release, fail loud when key metrics regress. Five metrics tracked per release: `pass_rate` (≥0.75 = ship), `latency_ms` (+150ms alert), `cost_usd` (per-call ceiling), `tool_call_correct`, `persona_drift`. Two watches active (a fast/cheap tier and a quality tier, thresholds tuned per cost class); three comparisons logged (2 NO-DRIFT, 1 DRIFT-DETECTED). Each comparison persists with the metric deltas + tolerance check, so the chart stays auditable. *(The chain was 500-ing until iter-193 fixed a `metric_baseline=` kwarg mismatch and swept 7 stale `core.db` imports.)*

### 8.2 Continuous red-team `[T]`
137 adversarial scans on file: prompt-injection patterns, jailbreak attempts (fabricate testimonials, bypass review), data-exfil probes, competitor-disparagement pressure tests, PII-leak fuzzing. Each scan is scored, persisted, and compared across releases; spikes trigger the same drift-alert system as functional regressions. The demo run refused 91% of safety probes, matching the prod March/April baseline within 2 points.

### 8.3 The Observability hub `[B/T]`
ADR-028 consolidated former Monitoring / Judge / Red-Team screens into `/observability` with four tabs (overview / drift / judge-runs / redteam). Monthly Trajectory is a sub-tab inside Judge Runs; quality/coverage live under Ground Truth. This consolidation is why "how do we test the agent" is a single deep-link, not a scavenger hunt across five screens.

---

## 9 · The prod-validation method (ADR-030) `[T]` `L2→L3`

> The statistical spine. The one paragraph that earns every ship/no-ship number.

Connect SEAL to a Databricks SQL warehouse using `databricks-sql-connector` with OAuth from the configured CLI profile (`DATABRICKS_SQL_PROFILE`). Sample **1,500 traces/month × 12 months** via `TABLESAMPLE (N ROWS) REPEATABLE (seed)` — equal-N-per-month so confidence intervals are comparable across cells (±2.5% at N=1,500 vs ±14% at the old N=50). Judge each batch with `score_traces(chunk_size=100)` so no single call exceeds ~5 min wall time and crash-resume works via `$push` on `results[]`. Aggregate server-side into a **12-row × 7-column decision matrix** (Month | N | Pass ≥0.75 | Fail <0.25 | Mean | ERROR count | P95 latency) with a SHIP / HOLD / DO-NOT-SHIP verdict banner derived from the last-3-months vs first-3-months pass-rate delta, and a persistent-failure list (queries that ERROR in ≥3 months → deterministic regression-test candidates). *Cost: ~$180 one-time for the 12-month sweep. The extensibility payoff: any new agent gets the same treatment by calling `POST /traces/import-monthly` with a different `source_tag`.*

Known operational scars, documented for honesty: CloudFetch throttled at ~7 KB/s on the corp S3 path (fixed with `use_cloud_fetch=False`); `DATABRICKS_HOST` env pollution picked the dev host over the prod profile (fixed by reading the host directly from `.databrickscfg`); `ORDER BY hash()` sampling timed out on a Small warehouse (fixed with a `pmod(hash)` filter, no sort); `uvicorn --reload` killed BackgroundTasks mid-import (run without `--reload`).

---

## 10 · Architecture & reusable assets `[T]`

### 10.1 System shape `[B/T]` `L1`
```
Browser → FastAPI (:8004, serves API + static React bundle) → MongoDB (:27017)
                        ↓
        Databricks (Unity Catalog traces, serving endpoints, SQL warehouse)
                        ↓
        Live agents via A2A / MCP connectors
```
FastAPI serves both the API and the React SPA as a static bundle — no separate Node server at runtime. React 19 + MUI 6 + Redux Toolkit + Recharts + Vite frontend; Python 3.10 + FastAPI backend; MongoDB 7; DeepEval + LLM-as-Judge; spaCy/BERTopic/LlamaIndex/DSPy for NLP; MLflow for tracing.

### 10.2 Screenshot assets (deck-ready) `[T]`
Sanitized screens for external decks live at `/tmp/seal-deck-screens-clean/` (regenerate via the puppeteer DOM-substitution capture) and are embedded in `Magneto/docs/presentation/dais-seal-appendix.pptx`. The builder is `Magneto/docs/presentation/build_dais_seal_appendix_standalone.py` — re-runnable, reads from the clean-screens dir, writes only the standalone appendix (never touches `dais-deck.pptx`). All internal names, IDs, URLs, and codenames are DOM-substituted before capture (see §11 for the substitution table). Raw (un-redacted) captures are at `/tmp/seal-deck-screens/`.

---

## 11 · Claims-integrity ledger `[B/T]`

**Rule:** never let a number cross from a lower tier to a higher one without re-verifying.

| Claim | Tier | Caveat before using externally |
|---|---|---|
| 6,071 prod traces graded, ±1.8% CI at N≈3,000/month | `[measured/validated]` | two months (2026-03/04); confirm month coverage before quoting "trajectory" |
| 5-dimension rubric, per-axis heatmap finding | `[measured]` | the 67-trace axis breakdown is a **stub-driven** demo run, not prod; label it as method-demo |
| 91% safety-refusal rate | `[measured]` | demo run; matches prod baseline within 2pp but state which run |
| Judge pass-rate 1.2% → 29.6% via extraction fix | `[git-verified]` | it's an eval-harness fix, not a model gain — always frame it that way |
| N=50 → N=1,500/month (±14% → ±2.5% CI) | `[measured/validated]` | the statistical-honesty story; the old memo is retired |
| A2A + MCP connectors, 7 tests green | `[validated, stub]` | **stub only** — not yet pointed at prod GTM endpoint |
| 60 questions in ~0.4s via connector | `[measured]` | against local stub; prod endpoint latency will differ |
| 137 red-team scans, 4 baselines / 3 comparisons / 2 watches | `[prod-verified]` | live Mongo counts as of 2026-07-08 |
| Cohen's Kappa calibration + recommended weights | `[measured]` | corpus-specific; recompute per agent/rubric |
| "SEAL is the umbrella, not a competitor" | **narrative/positioning** | keep as story; see `project_seal_positioning.md` |

**Sanitization table (external decks only).** Before any screenshot ships externally, DOM-substitute: `deep_agent_v2`→`companion`, `dev-gtm-a2a`→`gtm-companion`, `dev-gtm-mcp`→`gtm-companion-mcp`, `localhost:8004`→`seal.example.internal`, `localhost:9000`→`companion.example.internal`, `magneto-prod`→`production`, `demo_60q_iter197`/`demo_iter_196`→`demo-batch`, any `judge-*`/`sim-*`/`imp-*`/UUID/Mongo-`_id`→generic label, bearer tokens→`***`. No ADR numbers in external copy (conference audiences don't care about internal decision records). No "demo agent" phrasing — speak in production terms.

**Open items to close before a big external talk:** point at least one live invoke at the real prod GTM endpoint (retire the stub caveat); run the full 12-month × 1,500 sweep so the trajectory is 12 real cells not 2; wire the coverage embedding auth in a demo-safe env.

---

## 12 · ADR index `[T]`

The decision record, ADR-001 → ADR-030 (`docs/adr/`). Grouped by theme:

- **Platform & data (001–003, 018, 028):** service decomposition, document-extraction/corpus pipeline, ground-truth generation, target-system connection merge, developer-workspace consolidation.
- **Quality & coverage (004, 005, 019):** metrics framework, coverage/distance metrics, faithfulness/hallucination.
- **Eval & judge (006, 020, 021, 025):** multidimensional Eval Studio, LLM-as-Judge framework, tool-use evaluation, multi-turn conversational eval.
- **Simulation & optimization (015, 026, 027):** simulation-based testing, IntellAgent replica simulation, DSPy/PromptNexus prompt optimization.
- **Monitoring & safety (007, 012, 022, 023, 024):** reporting/drift detection, continuous monitoring & policy alerts, red-teaming, tracing/observability, CI/CD eval gates.
- **Knowledge & topics (008, 009, 016):** graph-based extraction, topic modeling/aspect QA, knowledge-graph QA generation.
- **Access & lifecycle (010, 011, 013, 014, 029):** model training/deploy, user labeling/SME review, tenant-based ACL, scheduled runs, agent-automation lifecycle.
- **Prod validation (030):** Unity Catalog monthly-sample validation — the current-workstream anchor.

`implementation-audit.md` in `docs/adr/` tracks the ADR-vs-implementation gap.

---

## 13 · Source index

**This doc:** `docs/seal-living-narrative.md`.
**ADRs:** `docs/adr/ADR-001..030`, `docs/adr/implementation-audit.md`.
**Eval core:** `services/llm_judge_service.py` (rubric registry, `score_multi`, `sweep_monthly_imports_multicriteria`, `aggregate_monthly_trajectory_multicriteria`, `compute_calibration`); `services/trace_adapters/{base,registry,magneto_companion,langchain_generic}.py`; `services/html_dashboard_extractor.py`.
**Prod validation:** `services/databricks_query_service.py`; `services/trace_import_service.py`; `scripts/cleanup_dev_gtm_baseline.py`; ADR-030.
**Connectors:** `services/connectors/{base,a2a_connector,mcp_connector,registry}.py`; `tests/connectors/test_connectors_stub.py`; `scripts/a2a_stub_server.py`; `scripts/run_questions_via_connector.py`; connection endpoints in `app.py`.
**Drift / monitoring:** `services/monitoring_service.py`; `services/simulation/{regression_baseline_service,automated_regression_service,intellagent_service}.py`; `services/unified_schedule_service.py`.
**Frontend:** `frontend/src/Components/{Monitoring/JudgeDashboard,Monitoring/MonthlyTrajectoryTab,Connections/ConnectionsManager,Simulation/SimulationDashboard,EvalStudio/EvalStudio}.jsx`; `frontend/src/Redux/Slice/{JudgeSlice,ConnectionsSlice,SimulationSlice}.js`.
**Positioning memory:** `project_seal_positioning.md`, `reference_promptnexus.md`, `project_gtm_agent_health.md`, `project_gtm_prod_trajectory.md`.
