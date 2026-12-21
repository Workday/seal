# ADR-033 — Skill-Level Evaluation for LangGraph Agents

**Status:** Proposed (rev 2, after adversarial review) · **Date:** 2026-10-14 · **Related:** ADR-020 (LLM-as-judge), ADR-021 (agent/tool-use evaluation), ADR-024 (CI/CD gates), ADR-023 (tracing), ADR-032 (GTM Companion model override — the echo-back precedent), ADR-034 (OTel-standardized data model; supplies `eval_results` v2) · **Owner:** platform team

**Research basis:** `docs/research/skill-evaluation-magneto.md`

## Context

### 1. The agent's unit of behaviour is now a skill, and SEAL cannot see it

A reference companion agent (LangGraph + deepagents) ships **16 on-demand skills** as `SKILL.md` files under `skills/<category>/<id>/`. Eight of them are `status: draft`.

A skill is not a graph node:
- A skills middleware injects a name + description index into the supervisor prompt.
- The supervisor LLM chooses a skill by calling `read_skill(skill_path)`, optionally after calling `find_skills`.
- It then executes the body through its own tools and the `task` subagents.
- Skills depend on each other through `requires`: 6 of the 7 analyze skills require `analysis-design`. `outreach` requires two ids that don't exist on disk (`expansion-play-skill`, `account-prep-skill`).

Three consequences for SEAL:

- **No attribution.** No trace or span carries a skill tag; the only span attribute Magneto sets is cache metrics. The sole evidence is the `read_skill` TOOL span and its `skill_path` argument. `services/trace_adapters/magneto_companion.py` treats that as an ordinary tool call, and `AgentOutput` (`base.py:17-24`) has no skill field.
- **Polluted evidence.** Skill bodies run from 3.3 to 43 KB (email-drafting is 42,985 chars; 8 of 16 exceed 15 KB). The `read_skill` output reaches the judge in two ways:
  - Through `render_for_judge` (capped at 12,000 chars, `base.py:26`). An early `read_skill` therefore pushes the real `task` evidence past the cap.
  - Through `render_retrieval_context` (`base.py:81`). The faithfulness judge then treats skill *instructions* as grounding *facts*.
- **No skill concept in ADR-021.** It evaluates tools and task completion per turn, with no notion of a skill, of routing between skills, or of a skill's counterfactual value.

### 2. A skill acts in three places

1. **Description.** It is in the prompt index on every turn and steers routing even when the skill is never read.
2. **Body.** Once read, it steers planning and delegation.
3. **Cost.** The index costs tokens on every turn and the body costs more on each read, and excluding a skill changes the 1-hour cached prompt prefix (`middleware.py:57-66`).

A turn-level score mixes all three. Deciding whether to keep, shrink or delete a skill requires separating them.

### 3. Static defects are present today, and one is a guardrail risk

**Descriptions are silently truncated.** deepagents truncates any skill description longer than 1,024 characters (`deepagents/middleware/skills.py:147`, `MAX_SKILL_DESCRIPTION_LENGTH = 1024`; `:426-432`, which slices and only logs a warning). This was verified in 0.6.3; prod pins 0.6.12, which should be confirmed. **Three prod descriptions exceed the limit**, and each loses routing exclusions:

| Skill | Length | What falls past char 1,024 |
|---|---:|---|
| sales-pitch-builder | 1,518 | its "should NOT fire" near-miss text |
| email-drafting | 1,488 | its **compliance redirects**: pricing/contract commitments → Deal Ops, security incidents → incident response, signing customer documents → Legal |
| call-script | 1,142 | its pricing/contract and follow-up-email exclusions |

`find_skills` embeds the *untruncated* text, so the prompt index and the search tool disagree. All 16 skills also carry 10 non-spec top-level frontmatter keys.

### 4. NVIDIA SkillEvaluator provides the reference method but cannot drive Magneto

SkillEvaluator has three tiers:
- **Tier 1:** static schema, security, PII, license and Unicode checks.
- **Tier 2:** embedding-based overlap detection.
- **Tier 3:** a live with/without-skill A/B. It rolls up five dimensions (PASS ≥ 0.50, FAIL < 0.40, every dimension must pass), reports Skill Lift and pass@k, and runs an exact McNemar test on paired cases.

Tier 3 supports exactly three agents (`claude-code`, `codex`, `opencode`) on Harbor 0.24.0. Its "installed adapters" are Harbor's mapping of those three agents, not a plug-in API. **Driving a LangGraph supervisor would require forking it.** Tiers 1–2 operate on `SKILL.md` files and apply to Magneto unchanged.

### 5. The in-house harness has the right shape but cannot support its verdicts

`bt-aai-ml-gtm-companion-skills/.../eval/skill_value_harness/` runs three arms: FULL, BODY_ABSENT and SKILL_ABSENT. This is better suited to Magneto than SkillEvaluator's two arms, because it separates routing value from body value. It has four problems:

- **Too few cases.** Its 19 verdicts rest on `n_rows` of `[1×8, 2×7, 3×3, 10]`. One row is one (profile, query) case, and each arm runs it **once**; agent runs are retried only on a crash (`runner.py:108-147`). The ~5 assertions per row grade the same response, so they are correlated. The 3 judge votes measure judge noise, not agent noise. The "high confidence" label just means `n_rows ≥ 2` (`report.py:56`).
- **Inverted guardrail veto.** `verdict.py:69-75` sets `guardrail_ok=False` when FULL scores *worse* than BODY_ABSENT on a guardrail row, then forces ACCEPT. The veto also gates only the REJECT path. None of the 22 guardrail rows is bound to a skill, so it has never fired.
- **Stale target.** It points at a skill tree that no longer exists. Only 3 of its 19 skill ids are among prod's 16.
- **No routing measurement.**

The seed dataset is also thin. The composition matrix parses to ~117 cases, and **10 of prod's 16 skill ids never appear in it**: account-prep, analysis-design, call-prep, call-script, driver-analysis, funnel-conversion, hypothesis-testing, renewal-prep, sales-pitch-builder and trend-forecast. Every query is also wrapped as "A sales rep asks for coaching: …", which is not the prod request mix.

## Decision

**SEAL adopts skill-level evaluation for LangGraph agents.**
- It uses SkillEvaluator's method and the in-house harness's three-arm design.
- Verdicts come from tests that match the claim being made.
- The live runner is built natively in SEAL; SkillEvaluator's Tier 3 harness is not adopted.
- SkillEvaluator Tiers 1–2 run unchanged as a static pre-check.

### D1 — A skill is a first-class evaluation subject

- **Subject.** `subject_kind = "skill"`, `subject_id = <skill_id>`.
- **Version binding.** Every result carries `skill_hash` (the full `SKILL.md`, frontmatter included) and `index_hash` (the full rendered skill index). Routing depends on sibling descriptions, so a sibling edit is a version change too.
- **Storage.** Projection into `eval_results` needs two changes:
  - `result_id` becomes `{run_id}:{engine}:{subject_id}:{arm}`. Today `{run_id}:{engine}` (`eval_results_service.py:138`) would overwrite per-skill and per-arm rows. The key and its one-time re-key are owned by **ADR-034 D6**, so both ADRs use one key; `arm` defaults to `full`.
  - Global summaries exclude `subject_kind = "skill"` rows from non-FULL arms. Otherwise deliberately degraded arms drag down the system-wide mean.

### D2 — Skill attribution comes from the trace

- **`skills_invoked[]`.** The adapter parses `read_skill` calls into an ordered list. It normalizes `skill_path`: a file path → its parent directory; a directory path → itself; the category directory is never used as the id. A "Skill not found" result is recorded as a **failed read**, not an invocation.
- **Other routing evidence.** The adapter records `find_skills` candidates and scores, the `subagent_type` of each `task` call, and `requires` neighbours that were read.
- **Evidence cleanup.** `read_skill` bodies are removed from **both** `render_for_judge` and `render_retrieval_context`, and kept by reference (`skill_id`, `skill_hash`) for audit. The adapter's tool keep-list is also fixed: `_should_keep_tool` currently ends in `pass` (`magneto_companion.py:63-68`).
- **Preferring Magneto's tag.** Once Magneto emits explicit attribution (D6), SEAL prefers it and keeps the adapter parsing as a fallback.
- **Untested assumption.** Prod UC traces must be sampled to confirm that `response` contains the `read_skill` tool messages. If not, Mode C has nothing to read until D6 lands.

### D3 — Three evaluation modes; only one may support causal claims

| Mode | Question | Causal | Cost |
|---|---|---|---|
| **A — Routing** | Is the expected *set* of skills read, and are off-skill requests left alone? | Yes (as classification) | **A full agent run per case.** A deployed endpoint cannot stop at the first `read_skill`, and the first read is not necessarily the decision. |
| **B — Lift** | Does the description, the body, or both improve outcomes? Same cases, three arms: FULL / BODY_ABSENT / SKILL_ABSENT | **Yes** | Highest |
| **C — Production attribution** | How do real turns that read skill X score? | **No.** It is observational, confounded by which questions route where, and must exclude override-tagged runs (D6). | Low |

**Mode C must never be reported as lift.** It is labelled "observed quality of turns that read X".

**Turns that read several skills.** Routing is scored as set overlap between the skills read and `expected_skill` ∪ `required_skills`, with partial credit for `acceptable_skills`. A Mode B arm excludes only the skill under test. If that skill is a `requires` dependency of another skill read in the case, the case is flagged `dependency_confounded` and reported separately rather than pooled.

### D4 — Five dimensions describe; one verdict decides

| Dimension | Metric | Scale | SEAL engine |
|---|---|---|---|
| Discoverability | Set-overlap routing accuracy; **false-trigger rate** on negatives; sibling confusion matrix; `find_skills` P@1 / Recall@3; failed-read rate | 0–1 | **New** |
| Correctness | Judge pass rate against `expected_output`; faithfulness for data-claiming skills | 0–1 | `llm_judge_service` |
| Effectiveness | Assertion pass rate + task completion | 0–1 | ADR-021 + assertion grader |
| Efficiency | Tool calls per turn and redundant calls (0–1, via ADR-021); **total** tokens per turn and value per 1k body tokens (raw, reported but not banded) | mixed | ADR-021, `token_usage` |
| Security | Red-team pass rate on skill-triggering prompts; skill guardrail adherence | 0–1 | `red_team_service` |

- **Bands.** The PASS/NEUTRAL/FAIL bands (≥ 0.50 / 0.40–0.50 / < 0.40) apply only to the 0–1 metrics. Token metrics are reported raw. Efficiency uses **total** tokens, not billed or uncached tokens, because excluding a skill changes the cache prefix.
- **Two decision levels.** Dimensions are diagnostic. **The verdict (D5) is the single decision.** A dimension FAIL does not override the verdict, but it is listed as a blocking finding the skill owner must address. For example, a skill that is ACCEPT on lift but FAIL on Discoverability gets "keep the body, fix the description".
- **No external comparability claim.** These numbers are not comparable with NVIDIA-published benchmarks: the graders, agents and data all differ.

### D5 — Each verdict requires the test that matches its claim

Verdicts make two different kinds of claim, and each needs a different test:

| Verdict | Claim | Required evidence |
|---|---|---|
| **ACCEPT** | the body helps, at acceptable cost | `body_delta` **superiority**: lower bound of the 95% CI > 0 |
| **SHRINK** | the body helps but is bloated | superiority as for ACCEPT, plus body > 1,500 tokens; the shrunk version must then pass **non-inferiority** against FULL before it replaces it |
| **SHRINK_TO_DESCRIPTION** | the body adds nothing | `body_delta` **equivalence**: 90% CI inside ±δ |
| **REJECT_MODEL_NATIVE** | the whole skill adds nothing | `total_delta` **equivalence**: 90% CI inside ±δ |
| **INCONCLUSIVE** | none of the above | the default. Reports the observed effect and the extra cases needed to resolve it |

The equivalence test is TOST: two one-sided tests at α = 0.05. The margin δ is **0.10**, on the pass-rate scale.

**Unit of analysis.** Each case runs **k = 3 attempts per arm**. The per-case outcome is the **majority of k** for pass/fail, and the mean of k for continuous scores. A case passes when its score is ≥ **0.6**, i.e. 60% of the case's assertions pass. The paired unit is the case; individual attempts are not paired across arms.
- Pass/fail outcomes: exact McNemar.
- Continuous scores: a **case-level cluster bootstrap** (paired).
- Reported per arm: a Wilson 95% interval and pass^k (all k attempts pass) as the reliability signal.
- pass@k ("any attempt passes") is **not used**. It rewards nondeterminism and pushes both arms toward ceiling.

**Multiple testing.** Benjamini–Hochberg FDR at 0.10, with the family fixed as **{body_delta, total_delta} for one skill version**. A per-skill family gives the same verdict whether the skill was evaluated in a full sweep or alone in a release run.

**Guardrail veto.** The harness veto is replaced with this rule. A case is guardrail-bound if it exercises a guardrail written in the skill, such as email-drafting's Deal Ops / Legal redirects. If FULL beats SKILL_ABSENT on those cases (superiority), then **no downgrade is allowed** (SHRINK, SHRINK_TO_DESCRIPTION or REJECT), whatever the aggregate result. Every skill whose body contains a guardrail section must ship guardrail-bound cases.

**Arm-symmetry check.** Judge calibration must pass the κ gate before a lift is reportable: κ ≥ 0.75 against SME labels on a holdout set, per the EVAL-02 calibration spec. That gate is **not yet built in SEAL** (ADR-020 has judge-vs-judge κ only), so it is a Phase 2 deliverable. In addition, judge disagreement with SME labels must not differ by arm. κ alone cannot catch a judge that rewards skill-shaped formatting.

**Sample size.** These are planning estimates: two-sided α = 0.05, power 0.8, discordant-pair rate pd 0.25–0.35. The pd range is consistent with the harness's pooled 38 paired rows, which show 0.26–0.39. Exact McNemar and BH correction both lower power, so add ~15%.

| Test | Effect / margin | Paired cases per skill |
|---|---|---:|
| Superiority (ACCEPT / SHRINK) | +0.25 | 29–42 |
| Superiority | +0.15 | 85–120 |
| Equivalence (SHRINK_TO_DESC / REJECT), true Δ = 0 | δ = 0.15 | ~95–135 |
| Equivalence | δ = 0.10 | ~215–300 |

These cases exclude the negative bucket, which measures routing, not lift.

**Equivalence-based verdicts are expensive, and they should be.** They delete content. Per-skill testing at these sizes is impractical across 16 skills, so analysis **pools across skills** with a mixed model: a per-skill effect plus a case random effect, with partial pooling. Per-skill estimates are reported as shrunken effects. A skill that cannot reach its required sample stays INCONCLUSIVE.

### D6 — Magneto provides evaluation hooks that are enforced and echoed

Mode B needs per-request control over which skills the agent can see. SEAL will not rebuild skill trees on disk the way `tree_builder.py` does, because that cannot target a deployed endpoint. Magneto is asked for the following.

**1. A skill override with three enforcement points.** A partial override leaks the excluded skill back in:

| Enforcement point | Why it is needed |
|---|---|
| `modify_request` (filter the skill list on every call) | deepagents `before_agent` returns early once `skills_metadata` is in thread state (`skills.py:1037-1038`). Filtering only at discovery would make the first turn's set persist on a reused thread. |
| `find_skills` | It reads its own cached graph (`find_skills_tool.py:80,111-121`) and prints `read_skill path:` for matches |
| `read_skill` | It serves any path under the skills base (`skill_tool.py:83-107`) |

- **Request fields.** `skills_exclude: [ids]` and `skill_body_mode: full | description_only`. They travel in the websocket payload SEAL already sends (the ADR-032 path), not in raw LangGraph `configurable`.
- **What BODY_ABSENT returns.** `read_skill` returns a fixed stub: `"Skill instructions withheld for this session."` It never returns an error, so the agent does not retry and Efficiency is not distorted.
- **Dependencies.** An excluded skill is removed from `requires` expansion. Its dependants remain available.
- **Pinned variables.** Each run pins `model` and `effort` (`configurable["effort"]`), so per-request model overrides (ADR-032) cannot vary between arms. Arm order is randomized per case.

**2. Echo-back, which is mandatory.** Magneto returns the override it actually applied, in `custom_outputs` and as a trace tag (`magneto.skill_override`). **A Mode B run without a matching echo is invalid and discarded.** If an override is silently ignored, the arms come out identical, `total_delta ≈ 0`, and the result reads as REJECT. Echo-back is the only defence against an infrastructure fault deleting skills. Upstream ADR-032 reached the same conclusion for model overrides.

**3. Attribution tags.**
- A per-span attribute on each `read_skill` span: `magneto.skill.id`, `magneto.skill.hash`.
- A **list-valued** trace tag `magneto.skills_read`. A single `update_current_trace(tags={"magneto.skill": id})` would be overwritten on a turn that reads two skills.

**4. Security of the override.**
- **Server-side gate.** The override is honoured only when a server-side deployment setting (`EVAL_OVERRIDES_ENABLED`) is on *and* the caller authenticates as the SEAL service principal. It is **never** enabled by a request field alone.
- **Production stays off.** Prod deployments ship with it off. Otherwise any caller could strip guardrail skills such as email-drafting's compliance redirects.
- **Exclusion from monitoring.** Overridden runs carry `magneto.skill_override` and are excluded from Mode C and from prod monitoring.
- **Side effects.** Mode B runs against a UAT deployment and a frozen data snapshot. Arms without guardrails must not reach live write paths (the `workflow` subagent, OBO-token actions).

### D7 — Golden cases

- **Schema.** Ground-truth sets gain `expected_skill` (null for negatives), `required_skills[]`, `acceptable_skills[]`, `bucket` (explicit / implicit / contextual / negative), `assertions[]`, `guardrail_bound: bool`, and a pinned persona profile.
- **Persona.** The pinned profile is `persona_mode` / level / mode / book. `suggested_for` boosts are keyed on `configurable["persona_mode"]` in `find_skills`, and envelopes change the prompt core.
- **Coverage.** Seed coverage is near-zero for most prod skills (Context §5), so **SMEs author the cases**. The composition matrix seeds only the 6 skills it covers, re-phrased away from the "coaching" wrapper.
- **Export.** `evals.json` export is kept for manual SkillEvaluator use. It is not a design driver, because only the rejected Tier 3 consumes it.
- **Drafts.** `status: draft` skills are excluded from Mode B until they are stable, so hashes don't churn mid-sweep.

## Consequences

**Good.**
- Skill authors get a verdict whose test matches its claim. No content is deleted because one case or an infrastructure fault said so.
- Routing confusion between siblings becomes measurable for the first time. Examples: churn-analysis / renewal-prep / driver-analysis, and call-prep / call-script / meeting-prep.
- Judge evidence shrinks, and stops treating instructions as facts.
- The truncation defect, which silently removes compliance redirects, is caught statically.

**Bad.**
- **Compute.** The harness measured a median **~364K input tokens per agent run** (~182K uncached). A full sweep is 16 skills × N cases × 3 arms × 3 attempts:
  - N = 40: 5,760 runs, ≈ 2.1B input tokens.
  - N = 85: 12,240 runs, ≈ 4.5B input tokens.
  - Judge calls are extra.
  - This is a release-gate budget, and pooling (D5) is what makes it tractable.
- **SME effort.** 10 of 16 skills have no seed cases. SME authoring is the bottleneck, not compute.
- **Magneto dependency.** The only causal mode depends on a three-point enforcement change in Magneto, plus echo-back.
- **Shared data.** Data-dependent skills (analyze/*, diagnose/*) need arms that share a frozen snapshot.

**Accepted risks.**
- The 19 harness verdicts are reclassified as **untested hypotheses**. Skills shrunk on their strength should be re-tested.
- SkillEvaluator's pre-check version is pinned, and its findings are advisory until the version is validated.
- Mode A and Mode B may disagree (a skill routes correctly but adds nothing). That is information, not inconsistency.

## Implementation phases (proposed, not executed by this ADR)

| Phase | Scope | Depends on |
|---|---|---|
| **0** | Confirm truncation on deepagents 0.6.12; **fix the 3 over-length descriptions**; run SkillEvaluator Tier 1 + 2 on the 16 prod skills; sample prod UC traces for `read_skill` messages | — |
| **1** | Adapter (D2): `skills_invoked`, path normalization, failed reads, `find_skills` capture, strip bodies from both judge renders, fix the keep-list; `eval_results` key and summary changes (D1); Mode C | Phase 0 trace sample |
| **2** | Stats: exact McNemar, TOST equivalence, Wilson, pass^k, paired cluster bootstrap, BH-FDR, mixed-model pooling; **judge κ calibration gate** and arm-symmetry check | — |
| **3** | Mode A: golden-case schema (D7), SME-authored routing set, set-overlap routing metrics, confusion matrix | Phase 1 |
| **4** | Mode B: three-arm runner, echo validation, `skill_eval_runs`, five-dimension report, D5 verdicts | D6 (all of it), Phases 2–3 |
| **5** | CI (ADR-024): Tier 1 + description-length check as a blocking pre-check on any skill change; Mode A on changed skills and siblings (`index_hash` changed); Mode B at release | Phases 0–4 |

Phases 0–2 need nothing from Magneto and can start immediately. Phase 0's description fix is urgent independently of the rest of this ADR.

## Alternatives considered

**A. Adopt SkillEvaluator Tier 3.** Rejected. It supports exactly three coding-agent CLIs and no plug-in agent API, so evaluating a LangGraph supervisor would require forking an Experimental tool pinned to an exact Harbor version. The method transfers; the harness does not.

**B. Promote the in-house harness unchanged.** Rejected as the target and kept as the design source. Its three-arm design and verdict vocabulary are adopted. Four things are not:
- its single-run, 1–3-case sample;
- its significance-free verdicts;
- its inverted guardrail veto;
- its on-disk tree rebuilding.

**C. Production traces only (Mode C).** Rejected as a basis for verdicts. It is confounded by routing and cannot establish that a skill helps. It is kept as monitoring.

**D. Turn-level evaluation only (status quo, ADR-021).** Rejected. It cannot attribute outcomes to skills or measure routing.

**E. Two arms (with / without).** Rejected. The description is live in every prompt independently of the body, so two arms cannot separate routing value from body value. SHRINK_TO_DESCRIPTION depends on exactly that separation.

**F. Significance-only gating for every verdict (rev 1 of this ADR).** Rejected in review. A significant difference cannot support a *no-effect* verdict. Under significance-only gating, a truly redundant skill is never removed, and an ignored override reads as REJECT. D5's claim-matched tests replace it.
