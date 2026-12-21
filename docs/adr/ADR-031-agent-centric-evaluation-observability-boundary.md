# ADR-031 — Agent-Centric Boundary Between Evaluation and Observability

**Status:** Proposed · **Date:** 2026-07-22 · **Related:** ADR-028 (supersedes §2 nav-grouping and §4 lifecycle split as the *organizing axis*), ADR-029, ADR-023, ADR-021, ADR-020 · **Owner:** platform team

## Context

### 1. The boundary today is drawn on the wrong axis

ADR-028 consolidated the scattered Monitoring screens into one **Observability** workspace and named a boundary — `lifecycle_phase ∈ {development, production}` — as the divider between the **Evaluation** tab (dev loop) and **Observability** tab (prod loop). That fixed the "three apps under one menu" problem, but the divider it chose does not match how users actually think, and the seams show:

- **A "start a run" action lives inside a "watch" surface.** Observability → Judge Runs has a *New Run* wizard (`JudgeDashboard.jsx:185` `handleStartRun` → `scoreTraces`), and Monthly Trajectory has a *Run sweep* button (`MonthlyTrajectoryTab.jsx` `runSweep`). Observability is meant to be passive monitoring, yet it actively launches scoring jobs.
- **The "active run against a live system" path is fragmented across three top-level tabs.** Connection+question-set runs live in **Evaluation → Studio** (`EvalStudio.jsx` → `POST /evaluation/run_evaluation`), live dialog in **Evaluation → Simulation** (`SimulationDashboard` → `POST /simulation/dialog/run`), and the connection registry + one-shot invoke in **Registry → Agents** (`ConnectionsManager.jsx`).
- **The "historic import + score" path is fragmented too.** Import + browse lives under **Ground Truth** (`Review.jsx` → `TraceBrowser`), but scoring those same imports and viewing the resulting trend lives under **Observability → Judge Runs** (`JudgeDashboard`, `MonthlyTrajectoryTab`).
- **Results are triplicated.** DeepEval + LLM-judge scores render in **Evaluation** (`EvaluationList.jsx:655-664`), **Observability** (`MonitoringDashboard` cross-engine roll-up `:522-589` + `JudgeDashboard`), and **Reports** (`Report.jsx`).
- **`lifecycle_phase` is a weak divider.** It is a soft filter with a "show all" toggle (ADR-028 §4), so the same evaluation legitimately appears in both tabs — the split is suggestive, not structural.

### 2. The real axes are two, and neither is lifecycle phase

Mapping the surface reveals the two concepts users name — **actively running against a system** vs **checking historic records by importing** — cut across a second axis, the **engine** (LLM-as-Judge vs DeepEval vs Simulation vs Red Team):

| | **Active** (run against a live system now) | **Historic** (score records already imported) |
|---|---|---|
| **LLM-as-Judge** | — | Observability → Judge Runs |
| **DeepEval** | Evaluation → Studio (vs connection) | — |
| **Simulation** | Evaluation → Simulation (live dialog) | — |
| **Red Team** | Observability → Red Team (one-shot scan) | — |

No cell is empty by design — the emptiness is the accident. The judge can score live output; DeepEval can score imported traces; both are blocked only by which tab happens to host the button.

### 3. There is no primary object tying the concerns together

ADR-028 §Context already diagnosed this: "There is no primary 'agent' object that ties those concerns together… only evaluation names, import batches, and scan IDs that happen to belong to the same underlying system." The data model confirms it:

- `agent_definitions` collection exists (`prompt_optimization_service.py:61`) but is used only by the prompt optimizer.
- Evaluations link to a system by a free-text `connection` string (`evaluation_service.py:40`).
- Judge results link by `source_tag` / `collection_id` (ADR-031-adjacent work, iter-199).
- Simulations link by scenario/agent-definition.

Four different join keys for "the thing I am evaluating." A user asking "how is *my agent* doing?" must visit Ground Truth, Evaluation, and Observability and mentally join them — exactly the journey ADR-028 set out to fix but only half-fixed (it consolidated Monitoring internally; it did not introduce the anchor).

### 4. ADR-028 explicitly deferred the fix

ADR-028 §5 and §Decision scoped the agent-as-primary-object rearchitecture *out*: "Larger rearchitectures — agent-as-primary-object, non-Databricks trace sources, full CI/CD SDK — remain in their respective ADRs." This ADR is that respective ADR.

## Decision

### 1. Make the **agent** the primary object; Evaluate and Observe are two lenses on it

Adopt an agent-centric information architecture. The user first selects (or is scoped to) an **agent**, then chooses a lens:

```
              ┌──────────────  AGENT  ──────────────┐
              │  (registry entry: connection +      │
              │   definition + its imported data)   │
              ▼                                       ▼
        EVALUATE (active)                       OBSERVE (historic)
        "run/score it now"                      "watch what's scored"
        · DeepEval vs connection                · drift & trend
        · Judge live output                     · alerts & SLA
        · Simulation / dialog                   · cross-engine rollup
        · Red-team probe                        · red-team history
        (every "start a run" action)            (read-only dashboards)
```

The boundary is **active vs historic**, unified under a single agent anchor. `lifecycle_phase` is demoted from *tab divider* to *filter within a lens* (dev/prod toggle), where ADR-028 §4 actually wanted it.

### 2. The agent is the join key

Introduce/repurpose an **agent** entity (extend `agent_definitions`, or a thin `agents` registry row) carrying: display name, the `connection` it invokes, and the `collection_id`/`source_tag`s of its imported historic data. Every evaluation, judge run, simulation, and red-team scan stamps `agent_id`. This replaces the four ad-hoc join keys (`connection` string, `source_tag`, `collection_id`, scenario id) with one anchor, additively (existing keys stay; `agent_id` is layered on).

### 3. Evaluate lens = every "start a run" action, engine-agnostic

Consolidate all active-run entry points under **Evaluate**, regardless of engine:
- DeepEval run against a connection (from EvalStudio) — stays.
- **Move** the LLM-judge *New Run* + *Run sweep* actions out of Observability → Judge Runs / Monthly Trajectory **into** Evaluate. Observability keeps only the *view* of judge results/trend.
- Simulation / dialog — stays (already under Evaluation).
- Red-team *scan* action — moves under Evaluate; red-team *history* stays under Observe.

An agent can be evaluated by any engine over either live output or historic imports — the engine is a choice inside Evaluate, not a reason to switch tabs.

### 4. Observe lens = passive, read-only, over already-scored data

Observability becomes strictly "look at results for this agent": drift, alerts, SLA, cross-engine roll-up, trajectory/trend, red-team history. No job-launching buttons. This makes Observability safe to hand to an operator and removes the jarring "start a scoring job from the monitoring screen" overlap.

### 5. De-duplicate results presentation

One canonical results surface per concern, referenced (not re-rendered) elsewhere:
- Per-run detail (DeepEval + judge rows) → the run's own detail view, linked from Evaluate.
- Aggregated cross-engine health → Observe (`MonitoringDashboard` cross-engine, already the convergence point via `/eval-results/summary`).
- Formal reports → Reports.
Evaluate shows "did this run pass"; Observe shows "is the agent trending healthy"; Reports shows "the formal record." Same data, three intentional framings — not three competing copies.

### 6. Ground Truth stays the data-in surface

Import + browse (`TraceBrowser` under Ground Truth) is already clean and correct — the "get the agent's data in" step. Left unchanged. The imported data becomes an agent's *historic dataset* (via the collection→dataset model, iter-199) that the Observe lens reads and the Evaluate lens can score.

## Consequences

### Positive
- One mental model: pick an agent → Evaluate (run) or Observe (watch). Matches the two concepts users articulated.
- Observability becomes purely passive — operator-safe, no accidental job launches.
- Engine choice (judge/DeepEval/sim/red-team) is orthogonal to the tab, so no capability is stranded by which button lives where.
- `agent_id` gives the platform the primary object ADR-028 said it lacked, enabling agent-scoped everything (history, comparison, CI gates).

### Negative / risks
- Non-trivial migration: stamping `agent_id` across evaluations/judge/sim/redteam, and a reconciliation for existing records that only have `connection`/`source_tag`.
- Moving the judge *New Run* / *Run sweep* out of Observability changes muscle memory for current users; needs redirects + a transition note.
- Agent registry overlaps the existing Registry → Agents (connections) tab; must reconcile "connection" vs "agent" rather than add a third concept.
- Bigger than ADR-028's "navigational only" scope — this touches data model, not just nav.

### Neutral
- `lifecycle_phase` is retained (as an in-lens filter), so no data migration for that field.
- The v1 automation contract (ADR-028 §3, ADR-029) is unaffected — endpoints keep their shapes; `agent_id` is additive.

## Implementation phases (proposed, for a follow-up build ADR/tasks — not executed by this ADR)

1. **Anchor** — introduce `agent_id`; backfill from `connection`/`source_tag`/`collection_id`; agent selector component.
2. **Evaluate consolidation** — relocate judge New-Run + Run-sweep + red-team scan into an engine-agnostic Evaluate surface; leave view-only trend in Observe. Add redirects from the old Observability actions.
3. **Observe cleanup** — strip job-launch controls from `JudgeDashboard`/`MonthlyTrajectoryTab`/`RedTeamPanel`; keep read-only views scoped by `agent_id`.
4. **De-dup** — make Evaluate/Observe/Reports reference one canonical per-run + one aggregate surface.

_This ADR records the boundary decision only. No code changes are made by adopting it; the phased build is a separate, approved effort._

## Alternatives considered

- **Keep `lifecycle_phase` as the divider (ADR-028 status quo), just de-dup results.** Rejected as the primary axis: it doesn't resolve "start-a-run lives in the watch tab," and the dev/prod line is soft and frequently crossed. (Still retained as a within-lens filter.)
- **Split purely by active vs historic without an agent anchor.** Simpler, but leaves the four-join-key fragmentation and can't answer "how is *this agent* doing" across lenses. Chosen axis (active/historic) is kept, but *anchored on the agent* so the lenses reconcile.
