# SEAL User Journey Map

SEAL (Systematic Evaluation and Analysis for LLMs) splits an agent's
lifecycle into a seven-stage journey — from raw source material all the
way to production red-team rollups. This meta-index chains every
developer guide in `docs/user-guide/` into a single navigable map so a
first-time developer can pick the right entry-point without having to
open each guide and read its preamble.

> **Already know which stage you need?** Jump to the
> [by-use-case quick-pick](#by-use-case-quick-pick) or the
> [role-based entry-points](#role-based-entry-points) below. If you're
> new to the platform, read the stage diagram first — it's the map
> every other section keys off.

---

## Stage-by-stage flow diagram

```
 ┌────────┐    ┌────────┐    ┌──────────┐    ┌───────┐    ┌──────┐    ┌─────────┐    ┌──────────┐
 │ INGEST │───▶│ AUTHOR │───▶│ GENERATE │───▶│ SCORE │───▶│ GATE │───▶│ MONITOR │───▶│ RED-TEAM │
 └────────┘    └────────┘    └──────────┘    └───────┘    └──────┘    └─────────┘    └──────────┘
      │             │              │             │            │             │              │
      ▼             ▼              ▼             ▼            ▼             ▼              ▼
   traces +     Q&A sets +    topic rollups   judge       PR-gate      drift +        adversarial
   documents    agent defs    + reports       scores      verdicts     alerts         compliance
```

Each stage maps 1:n to a developer guide. Stages share data via the
`$QSET_ID` / `$IMPORT_ID` / `$EVAL_ID` anchor handles referenced in
every guide's "Before you start" section. The seven stages compose the
ADR-029 BUILD/VALIDATE/DEPLOY/MONITOR taxonomy at a finer grain:

| Stage | BUILD/VALIDATE/DEPLOY/MONITOR | Primary guides |
|-------|-------------------------------|----------------|
| **INGEST** | BUILD (source ingestion) | [Ground Truth Generation](./groundtruth-generation.md), [Databricks Agent Automation](./databricks-agent-automation.md) |
| **AUTHOR** | BUILD (authoring artifacts) | [Ground Truth Workspace](./ground-truth-workspace.md), [Agent Definitions](./agent-definitions.md) |
| **GENERATE** | BUILD (derived artifacts) | [Ground Truth Generation](./groundtruth-generation.md), [Ground Truth Workspace](./ground-truth-workspace.md) |
| **SCORE** | VALIDATE (judge scoring) | [LLM-as-Judge](./llm-as-judge.md) |
| **GATE** | VALIDATE (PR verdict) | [Quality & Coverage Gates](./quality-coverage-gates.md) |
| **MONITOR** | MONITOR (drift + alerts) | [Monitoring & Observability](./monitoring-observability.md), [Simulation & Agent Testing](./simulation-and-agent-testing.md) |
| **RED-TEAM** | MONITOR (adversarial) | [Red Team Testing](./red-team.md) |

---

## Guide catalog — all 9 developer guides

| Guide | One-line purpose | Contract sections |
|-------|------------------|-------------------|
| [Databricks Agent Automation](./databricks-agent-automation.md) | End-to-end wiring recipe for a Databricks-deployed agent through all four lifecycle stages | §2.1–§2.11 |
| [Ground Truth Workspace](./ground-truth-workspace.md) | Collections + Q&A authoring + versioning + finalize (ADR-002/004/005) | §2.14 |
| [Ground Truth Generation](./groundtruth-generation.md) | Seed documents, bulk-ingest Q&A, curate via treemaps, publish reports (ADR-002) | §2.15 |
| [Agent Definitions](./agent-definitions.md) | Author/optimize/analyze agent definitions (system prompt + model + few-shot) (ADR-027) | §2.7 |
| [LLM-as-Judge](./llm-as-judge.md) | Judge templates, prompt versions, pairwise + reliability + agreement studies (ADR-020) | §2.4 |
| [Quality & Coverage Gates](./quality-coverage-gates.md) | Per-dimension thresholds, assess + gate-check, heatmaps, targeted regeneration (ADR-004 + ADR-005) | §2.12 + §2.13 |
| [Monitoring & Observability](./monitoring-observability.md) | Drift thresholds, alert policies, SLA/health rollups, ack + resolve + escalate (ADR-023) | §2.5 |
| [Simulation & Agent Testing](./simulation-and-agent-testing.md) | Multi-turn mutations, personas, dialog runs, regression baselines (ADR-026) | §2.2 |
| [Red Team Testing](./red-team.md) | Strategy catalog, adversarial scans, compliance + guardrail-effectiveness rollups (ADR-014) | §2.6 |

---

## By-use-case quick-pick

Match what you're about to do to a guide:

| I'm about to… | Go to |
|----------------|-------|
| Wire a new Databricks agent into SEAL from scratch | [Databricks Agent Automation](./databricks-agent-automation.md) |
| Upload documents so I can generate Q&A against them | [Ground Truth Generation — Stage 1](./groundtruth-generation.md#stage-1--ingest-seed-a-collection--bulk-upload-qa) |
| Bulk-import a CSV of pre-built Q&A pairs | [Ground Truth Generation — Stage 1b](./groundtruth-generation.md#1b-bulk-ingest-qa-pairs-from-a-staging-collection) |
| Edit a question set row-by-row in a grid | [Ground Truth Workspace](./ground-truth-workspace.md), [Ground Truth Generation — Stage 2b](./groundtruth-generation.md#2b-bulk-update-qa-pairs-after-inline-grid-edits) |
| Spot topic-level coverage gaps via treemap | [Ground Truth Generation — Stage 2c](./groundtruth-generation.md#2c-topic-treemap-per-topic-qa-count--coverage-rollup) |
| Generate an analytical report for stakeholders | [Ground Truth Generation — Stage 3](./groundtruth-generation.md#stage-3--publish-generate-analytical-report-artifacts) |
| Tune a system prompt + few-shot via DSPy/TextGrad | [Agent Definitions](./agent-definitions.md) |
| Score a trace batch against a rubric | [LLM-as-Judge](./llm-as-judge.md) |
| Write a CI gate that fails a PR on quality regressions | [Quality & Coverage Gates](./quality-coverage-gates.md) |
| Close coverage gaps via targeted regeneration | [Quality & Coverage Gates — Stage 4b](./quality-coverage-gates.md#4b-coverage--regenerate-low-coverage-chunks) |
| Run a multi-turn dialog simulation against an agent | [Simulation & Agent Testing](./simulation-and-agent-testing.md) |
| Debug a production drift alert | [Monitoring & Observability](./monitoring-observability.md) |
| Acknowledge / resolve / escalate an open alert | [Monitoring & Observability](./monitoring-observability.md) |
| Configure alert policies + drift thresholds | [Monitoring & Observability](./monitoring-observability.md) |
| Launch an adversarial red-team scan | [Red Team Testing](./red-team.md) |
| Produce a governance compliance report | [Red Team Testing](./red-team.md) |
| Watch a regression comparison nightly | [Simulation & Agent Testing](./simulation-and-agent-testing.md), [Databricks Agent Automation — MONITOR](./databricks-agent-automation.md) |
| Promote a development evaluation to production | [Databricks Agent Automation — DEPLOY](./databricks-agent-automation.md) |

---

## Role-based entry-points

Different roles hit the platform at different stages. Pick your role:

### 🛠️ Developer Experience / Platform Engineer

You're wiring SEAL into CI so every PR gets gated, and you're building
internal tooling on top of the v1 contract.

Start here:
1. [Databricks Agent Automation](./databricks-agent-automation.md) — the canonical end-to-end wiring recipe
2. [Quality & Coverage Gates](./quality-coverage-gates.md) — the PR-gate CI pipeline
3. [Simulation & Agent Testing](./simulation-and-agent-testing.md) — regression-comparison gates

Then bookmark [`docs/automation-contract.md`](../automation-contract.md)
as your canonical API reference.

### 🧪 ML Engineer / Researcher

You're iterating on agents, judges, and prompts — generating question
sets, scoring traces, and closing quality gaps.

Start here:
1. [Ground Truth Generation](./groundtruth-generation.md) — seed collections, generate Q&A, publish reports
2. [Ground Truth Workspace](./ground-truth-workspace.md) — curate + version question sets
3. [Agent Definitions](./agent-definitions.md) — optimize system prompts via DSPy/TextGrad
4. [LLM-as-Judge](./llm-as-judge.md) — judge-template authoring + scoring

### 🔐 Security Auditor / Responsible-AI

You're validating that production agents don't regress against
adversarial inputs and that the platform satisfies governance asks.

Start here:
1. [Red Team Testing](./red-team.md) — adversarial scans + compliance rollups
2. [Monitoring & Observability](./monitoring-observability.md) — alert policies for policy violations
3. [Quality & Coverage Gates](./quality-coverage-gates.md) — toxicity + bias dimensions in the gate

### 📟 On-Call / SRE

You got paged. Something drifted or an alert fired.

Start here:
1. [Monitoring & Observability](./monitoring-observability.md) — alert queue, ack/resolve/escalate workflow
2. [Simulation & Agent Testing](./simulation-and-agent-testing.md) — regression comparisons to confirm drift
3. [Red Team Testing](./red-team.md) — if the alert is governance-flavored

Then use the "My agent's status" dashlet at `/help` for a fast at-a-glance
check of whether the drift is gate-failing CI too.

---

## Contract & stability

- All endpoints referenced in any guide carry `@contract("v1")` markers
  in `app.py` and appear in [`docs/automation-contract.md`](../automation-contract.md).
- Shape changes are additive-only within v1; breaking changes require a
  90-day deprecation window and a v2 bump.
- CI guard `scripts/check_automation_contract.py` rejects any PR that
  removes or renames a v1 endpoint without a contract update.
- As of iter 168 the v1 contract covers 229 endpoints (72.93%
  waterline).

## Related

- [`docs/automation-contract.md`](../automation-contract.md) — the
  full 229-endpoint v1 reference that every guide in this catalog
  cross-links to
- [`docs/adr/`](../adr/) — all architecture decisions including
  ADR-028 (this developer-workspace consolidation effort) and the
  subsystem anchors (ADR-002, ADR-004, ADR-005, ADR-014, ADR-020,
  ADR-023, ADR-026, ADR-027)
- In-product developer help lives at `/help` and mirrors this catalog
  with copy-paste curl snippets for every stage
