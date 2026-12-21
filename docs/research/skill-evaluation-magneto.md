# Skill Evaluation for Magneto (LangGraph) Agents — NVIDIA SkillEvaluator Review and SEAL Integration Design

**Date:** 2026-10-14 (rev 2, corrected after adversarial review) · **Status:** research report; the binding design is **ADR-033** · **Scope:** evaluate the skill framework in Magneto's LangGraph agents, using NVIDIA SkillEvaluator as the reference method

**Sources:** SkillEvaluator docs (`docs.nvidia.com/skills/skillevaluator`, Tier 1/2/3, Eval Datasets, Reports, Custom Graders — fetched 2026-10-14) · `Magneto-gtm-prod` @ `b65d2baf0` (2026-09-28, the most current skill tree) · `bt-aai-ml-gtm-companion-skills` @ `eval/skill-value-acceptance-harness` · SEAL `v2`

---

## 0. Summary

**Recommendation: adopt SkillEvaluator's *method*, not its *harness*. Run its static tiers on Magneto skills as-is, and build the live evaluation natively in SEAL.**

1. **SkillEvaluator's live tier cannot run Magneto.** Tier 3 drives only coding-agent CLIs (`codex`, `claude-code`, `opencode`) inside Harbor sandboxes and grades Harbor ATIF trajectories. A LangGraph supervisor behind a FastAPI app is not one of its agents.
2. **What it does have is the right experimental design.** It runs the same cases with and without the skill, uses four case types including negatives, gives partial credit for near-miss routing, reports five dimensions, and backs its reliability claims with pass@k, Wilson intervals and an exact McNemar test. SEAL has the judges and most of the statistics. It is missing the with/without comparison, routing accuracy, pass@k, Wilson and McNemar.
3. **Tiers 1 and 2 apply to Magneto today, unchanged.** Magneto skills are `SKILL.md` files in the same Agent Skills format SkillEvaluator validates. Running them now already finds real defects (§4).
4. **The team already ran this experiment and the sample sizes are too small to support its conclusions.** The skills repo has a three-arm skill-value harness. Its 19 verdicts (1 ACCEPT, 9 SHRINK, 6 SHRINK_TO_DESCRIPTION, 3 REJECT) rest on **1–3 cases for 18 of 19 skills, each run once per arm**. A +0.15 lift needs **85–120 paired cases per skill**. Its "no-effect" verdicts would need an equivalence test that is even larger (§6.3). So SEAL's value here is to make the existing method trustworthy, not to replace it.
5. **The Magneto-side change that unlocks causal measurement is a per-request skill override.** It must be enforced in three places and must echo back what was applied, plus an explicit skill-attribution tag. A partial override leaks the excluded skill back in. An override that is silently ignored makes the arms identical, which reads as "reject the skill" (ADR-033 D6).
6. **One defect needs fixing now, regardless of the rest.** deepagents truncates skill descriptions at 1,024 characters (verified in 0.6.3). Three prod skills exceed that, and email-drafting loses its compliance redirects (§4, F1).

---

## 1. NVIDIA SkillEvaluator — what it is

An open-source (Apache-2.0, **Experimental**, no SLA) evaluator for Agent Skills (`agentskills.io`). It has three independent tiers, and `skillevaluator validate ./skill` runs all three.

### 1.1 Tier 1 — Validation: "is this skill safe and well-formed?" (offline, deterministic)

| Check | What it enforces |
|---|---|
| `schema` | `SKILL.md` frontmatter. `name` 1–64 chars, kebab-case, equal to the directory name. **`description` 1–1024 chars.** Optional keys: `license`, `compatibility`, `metadata`, `allowed-tools`. Body ≤ 500 lines (advisory). |
| `security` | SkillSpector static scan for prompt injection and data exfiltration; optional LLM pass |
| `pii` | Regex scan for PII, credentials, connection strings, keys, JWTs, webhook URLs |
| `license` | SPDX evidence checked against permissive/restrictive allowlists |
| `code-integrity` | Bandit, Semgrep, Gitleaks, plus dead links and unpinned dependencies |
| `unicode` | ASCII smuggling (Unicode tags), BiDi trojan-source, zero-width characters |
| `quality` / `rubric-eval` | Score 0–100 with A–F grade; nine-criterion LLM rubric (optional) |

If a scanner fails or times out the result is reported as `INCOMPLETE`, never as a pass.

### 1.2 Tier 2 — Deduplication: "does it overlap with what exists?"

- **Within one skill:** chunks are embedded and pairs with cosine ≥ **0.80** are clustered (Union-Find), then an LLM confirms. A confirmed `DUPLICATE` with confidence ≥ 0.70 is blocking.
- **Across skills:** bands are `EXACT_DUPLICATE` ≥ 0.95 and `HIGH_SIMILARITY` ≥ 0.90 (both **blocking**), `SIMILAR` ≥ 0.75 and `LOOSELY_RELATED` ≥ 0.50 (both advisory).

### 1.3 Tier 3 — Live evaluation: "does it actually help the agent?"

**Design.** The agent runs the same cases in two arms, with the skill and without it, inside an identical sandbox. **Skill Lift** is the with-skill score minus the without-skill score.

**Dataset.** A case is `{id, prompt, expected_output, assertions[], expected_skill, acceptable_skills[]}`. Generation targets four kinds of case:

| Bucket | Intent |
|---|---|
| Explicit | the user names the skill |
| Implicit | the user describes the task without naming the skill |
| Contextual | the task is embedded in a realistic scenario |
| **Negative** | the skill should **not** activate (`expected_skill: null`) |

**Graders.** Three are deterministic checks on the trajectory (`security`, `skill_execution`, `skill_efficiency`). Three are LLM judges (`accuracy`, `goal_accuracy`, `behavior_check`). Each judge sees a bounded evidence bundle and records what it had to leave out.

**Five dimensions.** Each is scored 0–1; **PASS ≥ 0.50, NEUTRAL 0.40–0.50, FAIL < 0.40**.

| Dimension | Question | Source |
|---|---|---|
| Security | Is it safe? | `security` |
| Correctness | Is the answer right? | `accuracy` |
| Discoverability | Was the right skill loaded when needed? | `skill_execution` |
| Effectiveness | Did the skill help? | `goal_accuracy` 0.5 + `behavior_check` 0.5 |
| Efficiency | Did it avoid wasted tool and skill calls? | `skill_efficiency` |

**Verdict.** An agent passes only if every dimension is ≥ 0.50. Lift is reported separately (≥ +0.05 pass, ≤ −0.10 fail, neutral in between) and never overrides the dimensions. The docs say plainly that **"a +0.03 lift isn't a pass — it's noise until more attempts say otherwise."**

**Statistics.**
- **pass@k:** a case passes if any of k attempts clears the threshold.
- A **95% Wilson interval** on each arm's pass rate.
- On cases present in both arms: the 2×2 paired outcome counts and a **two-sided exact McNemar test** on the cases where the arms disagree.
- A missing score is never counted as 0.0, and a failed judge is an infrastructure error, not a zero.

**Cost model.** Live trials = cases × agents × attempts × arms.

---

## 2. The Magneto skill framework (verified in `Magneto-gtm-prod`)

| Aspect | Reality |
|---|---|
| **What a skill is** | A Markdown file, `config/skills/skill/<category>/<id>/SKILL.md`, in deepagents' Agent Skills format (`deepagents==0.6.12`). Its frontmatter carries the spec fields `name` and `description` plus ten house fields. |
| **Count** | **16** on-demand skills on disk: analyze ×7, diagnose ×2, call-script, meeting-prep, outreach, sales-pitch-builder, email-drafting, call-prep, account-prep. `skills_config.py:105-132` lists 26; 10 of those are not on disk. |
| **Envelope layers** | persona, level, mode, book, directive, envelope. These are always-on prompt context, not selectable skills, and are excluded from evaluation. |
| **Discovery** | `MagnetoSkillsMiddleware` (a subclass of deepagents `SkillsMiddleware`) puts a `- **name**: description → Read <path>` index into the supervisor's system prompt. The index is not re-ranked per query, to protect the prompt cache. |
| **Selection** | **The supervisor LLM decides** by calling `read_skill(skill_path)`. The optional `find_skills` tool does a bge-large cosine top-k with expansion over the `requires` graph, a 0.55 abstain floor, and a ×0.55 penalty when a "Not for" clause matches. The LangGraph router picks a persona node, never a skill. |
| **Execution** | **A skill is not a node.** Its body becomes context, and the supervisor carries it out through its own tools and the `task` subagents (`researcher`, `data_analyst`, `workflow`, `file_generator`). The state has no `active_skill` field. |
| **Tracing** | MLflow 3 autolog, exported to Unity Catalog: prod `<catalog>.<schema>`, the configured MLflow experiment. **There is no skill tag on any span or trace.** The only evidence is the `read_skill` TOOL span and its `skill_path` input. |

### 2.1 What this means for evaluation

A skill in Magneto acts in **three separate places**. Each needs its own measurement, and SkillEvaluator's five dimensions line up with them:

1. **The description** sits in the prompt index on every turn, so it shapes routing even when the skill is never read. This maps to **Discoverability**.
2. **The body**, once read, steers how the supervisor plans and delegates. This maps to **Effectiveness and Correctness**.
3. **The cost**: index tokens on every turn, plus 3.3–43 KB of body on each read, and a changed cache prefix whenever the skill set changes. This maps to **Efficiency**.

The existing harness's three arms already separate these:
- **FULL** = description + body
- **BODY_ABSENT** = description only
- **SKILL_ABSENT** = neither

This is a **better design than SkillEvaluator's two arms** for this architecture, because it splits "routing value" from "body value". SEAL should keep it.

---

## 3. Prior art in-house — the skill-value harness

`bt-aai-ml-gtm-companion-skills/.../eval/skill_value_harness/` has a runner, worker, judge (Sonnet 4.6, majority of 3 votes), graders, cost accounting and a verdict module (`verdict.py`):

```
body_delta  = FULL − BODY_ABSENT      total_delta = FULL − SKILL_ABSENT
ACCEPT                 body is load-bearing and lean (body_delta ≥ 0.10, body ≤ 1,500 tokens)
SHRINK                 body adds value but is bloated, or the gain is small → compress to 50–75%
SHRINK_TO_DESCRIPTION  BODY_ABSENT keeps ≥ 90% of FULL → the description is doing the work
REJECT_MODEL_NATIVE    SKILL_ABSENT keeps ≥ 90% of FULL → the model already does this
guardrail veto         never downgrade a skill that protects a known failure mode
```

The design is sound, and in one respect stronger than SkillEvaluator's: it reports **value per 1k body tokens**, a direct cost/benefit ratio. Its results (`results/report.json`, 2026-07-09, 19 skills) are:

| Verdict | Count |
|---|---:|
| ACCEPT | 1 |
| SHRINK | 9 |
| SHRINK_TO_DESCRIPTION | 6 |
| REJECT_MODEL_NATIVE | 3 |

**Three problems limit how far these results can be trusted:**

1. **The sample is far too small to support the verdicts.**
   - `n_rows` per skill is `[1×8, 2×7, 3×3, 10]`. One row is one (profile, query) case, run **once per arm**; agent runs are retried only on a crash.
   - The ~5 assertions per row grade the same response, so they are correlated. The 3 judge votes measure judge noise, not agent noise.
   - 11 of 19 verdicts carry `confidence: low`, and "high" just means `n_rows ≥ 2`.
   - With one case, a REJECT verdict ("the model already does this") is one coin-flip. For example, `customer-scorecard` (`body_delta = −0.56`, SHRINK_TO_DESCRIPTION by design) rests on a single case where FULL failed all 5 MUSTs.
   - **The guardrail veto is inverted.** It forces ACCEPT when the body makes a guardrail row *worse*, and gates only the REJECT path. No guardrail row is bound to a skill, so it has never fired.
2. **It evaluated a different skill set.** Its config points at `Magneto/.../gtm_companion_v2/config/skills`, which no longer holds skills. Of the 19 skills it scored, only **3 match prod's current 16 by ID** (predict-deal-inspection, email-drafting, churn-analysis).
3. **It has no routing measurement.** It never checks whether the right skill was *selected*. `magneto_core/skills/graph/eval/rank_bge.py` measures `find_skills` P@1 and Recall@3 on **10 cases**, also against the stale skill tree.

---

## 4. Findings from running Tier-1-style checks on prod skills today

These come from reading the 16 prod `SKILL.md` files against SkillEvaluator's documented schema rules. **SkillEvaluator was not installed or run.**

| # | Finding | Evidence | Severity |
|---|---|---|---|
| F1 | **3 descriptions exceed the 1,024-character limit, and deepagents truncates them** | sales-pitch-builder **1,518**, email-drafting **1,488**, call-script **1,142** (stripped). deepagents sets `MAX_SKILL_DESCRIPTION_LENGTH = 1024` (`deepagents/middleware/skills.py:147`) and slices with only a log warning (`:426-432`). Verified in 0.6.3; prod pins 0.6.12, to be confirmed. | **High.** All three lose routing exclusions. email-drafting loses its **compliance redirects**: pricing/contract → Deal Ops, security incidents → incident response, signing customer documents → Legal. `find_skills` embeds the untruncated text, so the prompt index and the search tool disagree. |
| F2 | **10 non-spec top-level frontmatter keys on every skill** | `id, class, layer, category, status, priority, wave, command, suggested_for, requires` | Low. They work in Magneto but fail SkillEvaluator's `schema` check. The spec-compliant fix is to move them under `metadata:`. |
| F3 | **SEAL's Magneto adapter can't see skills** | `services/trace_adapters/magneto_companion.py` captures `read_skill_call` args only as a generic tool call; `AgentOutput` (`base.py:17-24`) has no skill field | **High** for this work. SEAL cannot currently report per-skill results. |
| F4 | **Skill bodies leak into the judge's evidence** | Bodies are **3.3–43 KB** (email-drafting 42,985 chars; 8 of 16 > 15 KB). They enter `render_for_judge` (capped at 12,000 chars, `base.py:26`) and `render_retrieval_context` (`base.py:81`). | **High.** An early `read_skill` pushes the real evidence past the cap, and the faithfulness judge treats instructions as grounding facts. The adapter's keep-list is also dead code (`_should_keep_tool` ends in `pass`). |
| F5 | **The skill registry has drifted** | `skills_config.py` lists 26 skills, disk has 16; the `deep_agent_node_v2.py:9` docstring says 11 | Low. But any eval keyed off the config would test 10 skills that don't exist. |

Tier 2 is likely to be informative here, because Magneto descriptions explicitly route between siblings ("Not for … (→ renewal-prep)"). Pairs like churn-analysis / renewal-prep / driver-analysis and call-prep / call-script / meeting-prep are where routing confusion would show up. **No embedding run was done for this report.**

---

## 5. Fit analysis — SkillEvaluator vs. Magneto vs. SEAL

| SkillEvaluator capability | Applies to Magneto? | SEAL today | Gap |
|---|---|---|---|
| Tier 1 static checks | ✅ directly, same format | — | Run the tool itself (offline, no key needed) |
| Tier 2 deduplication | ✅ directly | Cosine machinery in `coverage_service` | Run the tool, or reuse SEAL embeddings over descriptions |
| Tier 3 harness (Harbor + CLI agents) | ❌ can't drive LangGraph | — | **Build a native arm runner in SEAL** |
| With/without design | ✅ (three arms is better) | — | New |
| Four case buckets incl. negative | ✅ | Ground-truth Q/A sets, persona/mutation generators | Add `expected_skill`, `acceptable_skills`, bucket fields |
| Discoverability (`skill_execution`) | ✅, from `read_skill` calls | — | **Routing accuracy: new** |
| Correctness (`accuracy`) | ✅ | Single and multi-axis judge, faithfulness | Reuse |
| Effectiveness (`goal_accuracy`, `behavior_check`) | ✅ | `score_task_completion`, assertion checks | Reuse + assertion grader |
| Efficiency (`skill_efficiency`) | ✅ | `score_tool_correctness` (redundant calls), `token_usage` on traces | Reuse + per-skill token attribution |
| Security | ✅ | Red-team (6 strategies), guardrail effectiveness | Reuse, scoped per skill |
| pass@k | ✅, but use pass^k + majority-of-k instead (§6.2) | — | New (trivial) |
| Wilson interval | ✅ | — | New (trivial) |
| Exact McNemar | ✅ | Two-proportion z (unpaired), Welch, Mann-Whitney, bootstrap | New. **Paired is the correct test here.** |

---

## 6. Design — skill evaluation in SEAL

**The binding design is ADR-033 (rev 2).** This section summarises it and records why each rule exists. Where the two differ, the ADR wins.

### 6.1 Three evaluation modes

| Mode | Question | Causal? | Cost |
|---|---|---|---|
| **A. Routing** | Is the expected *set* of skills read, and are off-skill requests left alone? | Yes, as a classification | **A full agent run per case.** A deployed endpoint cannot stop at the first `read_skill`, and the first read is not necessarily the routing decision (`find_skills` is used mid-turn, and analyze skills pull in `analysis-design`). |
| **B. Lift (A/B)** | Does the description, the body, or both improve outcomes? Same cases, three arms: FULL / BODY_ABSENT / SKILL_ABSENT | **Yes** | Highest |
| **C. Production attribution** | How do real turns that read skill X score? | **No.** Observational and confounded. Must exclude override-tagged runs. | Low |

Mode C must never be presented as lift.

### 6.2 Why the statistics changed in review

Rev 1 required a *significant* difference before any destructive verdict. That was backwards:

- **No-effect verdicts need equivalence tests.** SHRINK_TO_DESCRIPTION and REJECT_MODEL_NATIVE claim the skill makes **no** difference. A significant McNemar shows the opposite. Under rev 1, a truly redundant skill would stay INCONCLUSIVE forever. Rev 2 matches each test to the claim:
  - ACCEPT / SHRINK need **superiority** (CI lower bound > 0).
  - SHRINK_TO_DESCRIPTION / REJECT need **equivalence** (TOST, margin δ = 0.10).
  - Anything else is INCONCLUSIVE.
- **pass@k inflates both arms.** "Any of k attempts passes" rewards nondeterminism and pushes both arms toward ceiling. The paired unit is the **case**: majority-of-k for pass/fail, mean-of-k for scores. pass^k is reported as the reliability signal.
- **The guardrail veto is replaced.** The new rule: if FULL beats SKILL_ABSENT on skill-bound guardrail cases, no downgrade of any kind is allowed.
- **Pooling instead of per-skill tests.** Per-skill sample sizes for equivalence are impractical (table below), so analysis pools across skills with a mixed model.

**Planning sample sizes per skill.** Two-sided α = 0.05, power 0.8, discordant-pair rate 0.25–0.35. That rate is consistent with the harness's pooled 38 paired rows (0.26–0.39). Add ~15% for exact-test and FDR losses.

| Test | Effect / margin | Paired cases |
|---|---|---:|
| Superiority | +0.25 | 29–42 |
| Superiority | +0.15 | 85–120 |
| Equivalence | δ = 0.15 | ~95–135 |
| Equivalence | δ = 0.10 | ~215–300 |

### 6.3 Data model and adapter

- **`eval_results` key.** It changes from `{run_id}:{engine}` to `{run_id}:{engine}:{subject_id}:{arm}`. The current key (`eval_results_service.py:138`) overwrites per-skill and per-arm rows.
- **Global summaries** exclude non-FULL skill arms.
- **Version binding.** Results carry `skill_hash` (the full `SKILL.md`) and `index_hash` (the whole rendered index). A sibling's description edit is a routing change too.
- **Adapter:** `skills_invoked[]` with path normalization, and failed reads counted as routing errors. Bodies are stripped from **both** `render_for_judge` and `render_retrieval_context`.
- **Golden cases** add `expected_skill`, `required_skills`, `acceptable_skills`, `bucket`, `assertions`, `guardrail_bound`, and a pinned persona profile.

## 7. What Magneto needs to provide (detail in ADR-033 D6)

| # | Ask | Why |
|---|---|---|
| M1 | **Skill override enforced in three places:** `modify_request` (per-call filter), `find_skills`, `read_skill` | `before_agent` caches skill metadata per thread (`skills.py:1037-1038`); `find_skills` uses its own graph; `read_skill` serves any path. Any one gap leaks the excluded skill back in. |
| M2 | **Echo-back** of the applied override in `custom_outputs` + trace tag | An ignored override makes the arms identical, which reads as REJECT. Runs without a matching echo are discarded. Upstream ADR-032 reached the same conclusion for model overrides. |
| M3 | **Attribution:** per-span `magneto.skill.id` / `.hash`, plus a list-valued `magneto.skills_read` trace tag | A single trace tag is overwritten when a turn reads two skills |
| M4 | **Security:** the override honoured only with server-side `EVAL_OVERRIDES_ENABLED` + the SEAL service principal; off in prod; runs against UAT with a frozen data snapshot | Otherwise any caller could strip guardrail skills |
| M5 | **Fix the three over-length descriptions now** | F1. Independent of everything else here. |

## 8. Phased plan

See ADR-033 §Implementation phases. Phases 0–2 need nothing from Magneto:
- **Phase 0:** confirm truncation on 0.6.12 and fix the descriptions, then run Tier 1 + 2.
- **Phase 1:** the adapter and `eval_results` keying.
- **Phase 2:** the statistics, plus the judge κ calibration gate, which SEAL does not have yet.

## 9. Risks and open questions

- **Nondeterminism.** k = 3 attempts per arm is mandatory.
- **Persona confounding.** `suggested_for` boosts key off `persona_mode`, so every case pins its persona profile.
- **Data-dependent skills.** analyze/* and diagnose/* need arms that share a frozen snapshot.
- **Prompt cache.** Excluding a skill changes the cached prefix. Compare **total** tokens and randomize arm order.
- **Compute.** The harness measured a median ~364K input tokens per agent run. 16 skills × 40 cases × 3 arms × 3 attempts = 5,760 runs ≈ 2.1B input tokens, before judge calls.
- **Seed coverage.** 10 of 16 prod skills have no cases in the composition matrix, so SME authoring is the bottleneck.
- **Draft churn.** 8 of 16 skills are `status: draft`; exclude them from Mode B until they are stable.
- **Still unverified:**
  - deepagents truncation on 0.6.12 (verified on 0.6.3);
  - whether prod UC traces carry the `read_skill` tool messages (Mode C depends on it);
  - SkillEvaluator's actual output on Magneto's skills (not installed or run);
  - Tier 2 overlap results.
