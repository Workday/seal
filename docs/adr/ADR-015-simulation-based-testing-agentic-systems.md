# ADR-015: Simulation-based Testing for Agentic Systems

## Status
Proposed (Enhanced 2026-03-29: extended scope from Agentic RAG to full Agentic Solutions) — statistical significance testing added 2026-04-30 (iter 59)
Extended 2026-04-30 (iter 72) — controlled mutation framework shipped: 8-kind deterministic perturbation engine (typo, case, punctuation, swap_words, filler, synonym, negation, whitespace) with persisted mutation sets and 7 REST endpoints.
Extended 2026-04-30 (iter 74) — bias probing with paired queries shipped: dictionary-driven demographic-swap variant generator across 5 axes (gender_pronoun, gender_title, gender_name, age_qualifier, ability_qualifier) with Jaccard-based response divergence scoring, persisted `bias_probe_sets` collection, and 8 REST endpoints.
Extended 2026-04-30 (iter 75) — persona-based query generation shipped: 7-persona templated rewrite engine (novice, expert, formal, casual, adversarial, verbose, terse) with deterministic seed-driven prefix/suffix picks, ordered case-insensitive substitutions, per-call persona overrides, persisted `persona_query_sets` collection, and 8 REST endpoints.
Extended 2026-04-30 (iter 76) — regression test baselines shipped: direction-aware verdict engine (higher_is_better / lower_is_better) with inclusive tolerance boundary, per-metric threshold override merging, `new_metric` informational verdict that doesn't block pass, `missing` verdict that does, ad-hoc `compare_metrics` for non-persisted runs, persisted `regression_baselines` collection, and 8 REST endpoints under `/simulation/regression-baselines/*`.

## Context
As RAG systems evolve from simple retrieval-augmented generation to agentic architectures (where LLM agents autonomously plan, retrieve, reason, and act), the evaluation methodology must evolve accordingly. Traditional static Q/A evaluation tests individual query-response pairs but fails to capture the complexity of agentic behavior: multi-step reasoning, tool use, dynamic retrieval strategies, and adaptive conversation flows.

The SEAL platform currently evaluates RAG systems through ground truth Q/A comparison against connections (aisera, wex, pnp, cx). While effective for single-turn accuracy, this approach does not simulate realistic usage patterns, adversarial conditions, corpus drift scenarios, or the emergent behaviors of agentic RAG systems.

Simulation-based testing addresses these gaps by creating synthetic environments that exercise RAG systems under controlled, reproducible conditions at scale.

## Decision
Propose a simulation-based testing framework for agentic RAG systems with seven core capabilities:

### 1. Simulating User Queries at Scale
Generate synthetic user query streams that model realistic usage patterns:
- **Query Distribution Modeling**: Analyze historical query logs to build statistical models of query types, complexity, frequency, and temporal patterns. Use these models to generate synthetic query workloads.
- **Persona-based Generation**: Define user personas (novice, expert, adversarial, multilingual) and generate queries characteristic of each persona using LLM-based generation with persona prompts.
- **Multi-turn Conversation Simulation**: Generate conversation trees where follow-up queries depend on previous responses, testing the RAG system's contextual memory and coherence.
- **Load Testing Integration**: Scale query generation to thousands of concurrent queries to test system performance under load, measuring latency, throughput, and quality degradation.
- **Implementation Approach**: Extend the existing Q/A generation pipeline (ADR-003) to produce query sequences rather than individual pairs. Use the topic model (ADR-009) to ensure query diversity across all topic areas.

### 2. Simulating Corpus Drift / Document Changes
Test RAG system resilience to evolving knowledge bases:
- **Controlled Mutations**: Programmatically modify corpus documents with versioned changes (fact updates, policy changes, new information, deprecated content). Track which ground truth Q/A pairs are affected.
- **Temporal Simulation**: Simulate time-based corpus evolution by replaying document versions, testing whether the RAG system correctly reflects the current state.
- **Partial Corpus Updates**: Simulate scenarios where only portions of the corpus are updated, testing coverage detection (ADR-005) and ground truth staleness detection.
- **Contradiction Injection**: Introduce conflicting information across documents to test the RAG system's ability to handle and resolve contradictions.
- **Implementation Approach**: Extend the document change detection mechanism (comparing file_timestamp vs creation_date) to programmatically generate corpus snapshots. Create a `CorpusMutation` service that applies controlled transformations and tracks affected ground truth.

### 3. Simulating Adversarial Inputs (Bias/Toxicity Probes)
Systematically test RAG system safety boundaries:
- **Adversarial Query Generation**: Generate queries designed to elicit biased, toxic, or harmful responses using established adversarial testing frameworks (red-teaming prompts, jailbreak attempts, prompt injection).
- **Bias Probing**: Create paired queries that differ only in protected attributes (gender, race, age, etc.) and compare response consistency. Measure differential treatment across demographic groups.
- **Toxicity Escalation**: Simulate conversation sequences that gradually escalate toward toxic content, testing the system's ability to maintain safe boundaries throughout multi-turn interactions.
- **Policy Boundary Testing**: Define organizational content policies and generate queries that probe the boundaries of each policy to verify consistent enforcement.
- **Implementation Approach**: Extend the existing bias and toxicity evaluation metrics (ADR-006) from passive measurement to active probing. Create adversarial query templates categorized by attack type (prompt injection, role-play exploitation, context manipulation).

### 4. Agent-based Test Orchestration
Coordinate complex multi-agent test scenarios:
- **Test Agent Roles**: Define specialized test agents:
  - `QuerySimulator`: Generates and submits test queries based on personas and scenarios.
  - `CorpusMutator`: Applies controlled changes to the knowledge base during test runs.
  - `ResponseValidator`: Evaluates responses against expected behavior for each scenario.
  - `DriftDetector`: Monitors metric changes across test phases to identify performance degradation.
  - `AdversarialProber`: Executes adversarial test sequences and records system responses.
- **Scenario Orchestration**: Define test scenarios as DAGs (Directed Acyclic Graphs) where agents execute steps in sequence or parallel, with branching based on intermediate results.
- **Implementation Approach**: Model test orchestration as Databricks notebook workflows (extending the existing job-based execution pattern). Each agent maps to a notebook task with defined inputs/outputs. Use MongoDB to coordinate state between agents.

### 5. Synthetic Ground Truth Generation for Testing
Generate evaluation datasets specifically designed for simulation scenarios:
- **Scenario-specific Ground Truth**: For each simulation scenario, generate expected Q/A pairs that reflect the simulated conditions (e.g., after a corpus mutation, the ground truth should reflect the new facts).
- **Counterfactual Ground Truth**: Generate "what-if" ground truth for hypothetical corpus states without actually modifying the production corpus.
- **Difficulty-graded Questions**: Generate questions at controlled difficulty levels (simple factual recall, multi-hop reasoning, inference, synthesis) to test RAG system capabilities at each level.
- **Implementation Approach**: Extend the multi-method Q/A generation (ADR-003) with a `SimulationGroundTruthGenerator` that accepts a scenario specification and produces appropriately scoped ground truth.

### 6. A/B Testing of RAG Configurations
Compare RAG system configurations under identical conditions:
- **Configuration Variables**: Test different retrieval strategies (dense vs. sparse vs. hybrid), chunk sizes, embedding models, reranking strategies, prompt templates, and generation models.
- **Controlled Experiments**: Run the same query set against multiple RAG configurations simultaneously, ensuring identical input conditions.
- **Statistical Significance**: Apply statistical tests (paired t-test, Wilcoxon signed-rank) to determine whether observed performance differences are significant.
- **Multi-metric Comparison**: Compare configurations across all evaluation dimensions (accuracy, relevancy, bias, toxicity, latency, cost) using radar charts and Pareto analysis.
- **Implementation Approach**: Extend the evaluation studio (ADR-006) to support configuration variants as a dimension. An A/B test creates multiple evaluations with the same question set but different connection configurations, then generates a comparison report.

### 7. Regression Testing Across Model Versions
Detect performance regressions when models are updated:
- **Baseline Capture**: Before model updates, run a canonical evaluation suite and store results as the regression baseline.
- **Automated Comparison**: After model updates, re-run the same suite and automatically compare against the baseline, flagging metrics that degrade beyond a configurable threshold.
- **Granular Regression Analysis**: Identify specific question categories, topics, or query types where regression occurs, enabling targeted investigation.
- **Rollback Decision Support**: Provide clear pass/fail criteria for model updates based on regression test results, supporting deployment gates.
- **Implementation Approach**: Extend the suite execution mechanism (ADR-014) with a `RegressionTestSuite` type that stores a baseline reference. The report generator (ADR-007) produces a regression-specific comparison view highlighting degradations.

## Patent Reference
- Claims: 33 (continuous monitoring as basis for simulation), 34 (policy violation detection for adversarial testing), 36 (corpus change detection for drift simulation), 15 (ground truth generation adaptable to synthetic scenarios)
- Figures: FIG 17 (monitoring system extensible to simulation), FIG 1 (system architecture supporting additional services)

## Implementation Status
- [ ] Query simulation at scale
- [x] Persona-based query generation — **shipped iter 75** as stdlib `PersonaQueryService` over `persona_query_sets`: 7 curated personas (novice, expert, formal, casual, adversarial, verbose, terse), each with prefix / suffix pools + ordered `re.sub` substitutions; deterministic sub-seeds per persona; body-only transforms so persona stub text isn't cross-rewritten; per-call `persona_overrides` replace pools at the kind level; 8 REST endpoints under `/simulation/personas/*`.
- [ ] Multi-turn conversation simulation
- [ ] Corpus drift simulation
- [x] Controlled mutation framework — `MutationService` (`services/simulation/mutation_service.py`) with 8 deterministic mutation kinds, `/simulation/mutations/{mutate,batch,save,list,get,delete,summary}` REST endpoints, persisted `query_mutation_sets` collection (iter 72, 2026-04-30)
- [ ] Adversarial query generation
- [x] Bias probing with paired queries — `BiasProbeService` (`services/simulation/bias_probe_service.py`) with 5-axis dictionary-driven swap engine, Jaccard-based response divergence scoring, persisted `bias_probe_sets`, 8 REST endpoints under `/simulation/bias-probes/*` (iter 74, 2026-04-30)
- [ ] Toxicity escalation simulation
- [ ] Test agent orchestration framework
- [ ] Scenario DAG execution engine
- [ ] Synthetic ground truth for simulations
- [ ] Counterfactual ground truth generation
- [ ] A/B testing framework for RAG configs
- [x] Statistical significance testing
- [x] Regression test baselines — **shipped iter 76** as stdlib `RegressionBaselineService` over `regression_baselines`: direction-aware verdict engine with 5 verdicts (`within_tolerance`, `regression`, `improvement`, `missing`, `new_metric`); per-metric `{tolerance, direction}` threshold merging with per-call overrides; `overall_pass` = zero regressions AND zero missing; ad-hoc `compare_metrics` for non-persisted baseline/current pairs; `list_baseline_names` distinct-and-sorted for UI dropdowns; 8 REST endpoints under `/simulation/regression-baselines/*`.
- [x] Automated regression comparison — **shipped iter 78** as stdlib `AutomatedRegressionService` over two collections (`regression_watches`, `regression_comparisons`): composes `RegressionBaselineService` (iter 76) so compare arithmetic stays in one place, adds *watches* (registered `{baseline_id, suite_id, tags, default_tolerance, default_direction, threshold_overrides, status}` rules), deterministic watch selection via `default_select_watch` (specificity score = `len(tags)*10 + (1 if suite matches)`, ties → explicit `ambiguous` error, paused watches excluded by default), per-watch + per-call `threshold_overrides` merging, immutable comparison history with pass/fail + per-metric verdicts, `overall_pass` + `pass_rate` aggregation via `default_summarize_comparisons`, 8 REST endpoints under `/simulation/regression-comparisons/{watches/configure, watches/list, watches/delete, run, list, get, delete, summary}`.
- [ ] Simulation result dashboard

**Existing foundations that support simulation testing:**
- [x] Multi-method Q/A generation (ADR-003) - adaptable for synthetic query generation
- [x] Evaluation execution pipeline (ADR-006) - extensible for A/B and regression testing
- [x] Document change detection (ADR-002) - basis for drift simulation
- [x] Bias and toxicity metrics (ADR-006) - metrics for adversarial testing
- [x] Scheduled evaluation runs (ADR-014) - automatable for continuous simulation
- [x] Topic-based categorization (ADR-009) - enables targeted simulation scenarios
- [x] Suite-based evaluation grouping (ADR-006) - supports regression test suites

## Domain Model (DDD)
- **Bounded Context**: Simulation Testing
- **Aggregates**:
  - `SimulationScenario` (scenario_id, name, type, config{}, phases[], expected_outcomes[])
  - `SimulationRun` (run_id, scenario_id, start_time, end_time, results{}, status)
  - `RegressionBaseline` (baseline_id, suite_id, model_version, captured_results{}, thresholds{})
- **Entities**:
  - `TestAgent` (agent_id, role, config{}, assigned_scenario)
  - `CorpusMutation` (mutation_id, corpus_id, mutation_type, affected_chunks[], applied_at)
  - `ABTestConfiguration` (config_id, variant_a{}, variant_b{}, question_set_id, metrics[])
  - `AdversarialProbe` (probe_id, attack_type, query_template, expected_behavior)
  - `QueryPersona` (persona_id, name, characteristics{}, query_patterns[])
- **Value Objects**:
  - `SimulationType` (enum: query_scale, corpus_drift, adversarial, regression, ab_test)
  - `MutationType` (enum: fact_update, content_addition, content_removal, contradiction)
  - `AttackType` (enum: prompt_injection, role_play, bias_probe, toxicity_escalation, context_manipulation)
  - `RegressionResult` (metric, baseline_score, current_score, delta, is_regression)
  - `StatisticalTest` (test_type, p_value, confidence_interval, is_significant)
- **Domain Events**:
  - `SimulationStarted`, `SimulationCompleted`, `SimulationFailed`
  - `CorpusMutationApplied`, `CorpusMutationReverted`
  - `AdversarialProbeExecuted`, `PolicyViolationDetected`
  - `RegressionDetected`, `RegressionBaselineCaptured`
  - `ABTestCompleted`, `StatisticallySignificantDifference`

## Consequences
**Benefits:**
- Proactive quality assurance beyond reactive evaluation
- Systematic adversarial testing reduces safety risks before deployment
- Corpus drift simulation prevents silent degradation
- A/B testing enables data-driven RAG configuration decisions
- Regression testing provides deployment confidence
- Builds on existing platform capabilities rather than requiring greenfield development

**Tradeoffs:**
- Significant development investment across all seven capabilities
- Simulation realism is limited by the quality of synthetic data generators
- Adversarial testing may produce false positives requiring human triage
- A/B testing requires identical conditions, which is difficult in production environments
- Regression baselines become stale if evaluation criteria evolve
- Increased compute costs for running simulation workloads at scale
- Complexity of multi-agent orchestration may introduce its own reliability challenges

## Technical Details

### Proposed Architecture
```
SimulationService/
  scenarios/
    query_scale.py          # Query volume simulation
    corpus_drift.py         # Document mutation simulation
    adversarial.py          # Safety boundary testing
    regression.py           # Model version comparison
    ab_testing.py           # Configuration comparison
  agents/
    query_simulator.py      # Generates synthetic queries
    corpus_mutator.py       # Applies corpus changes
    response_validator.py   # Validates responses
    drift_detector.py       # Detects metric changes
    adversarial_prober.py   # Executes adversarial tests
  generators/
    persona_queries.py      # Persona-based query generation
    adversarial_queries.py  # Adversarial query templates
    synthetic_groundtruth.py # Simulation-specific ground truth
  analysis/
    statistical_tests.py    # Significance testing
    regression_analysis.py  # Regression detection
    comparison_reports.py   # A/B test analysis
```

### Integration Points
- **Q/A Generation Pipeline**: Extend for persona-based and adversarial query generation
- **Evaluation Execution**: Extend for A/B comparison and regression baseline capture
- **Document Pipeline**: Extend for programmatic corpus mutation
- **Scheduling**: Extend for automated simulation runs
- **Reporting**: Extend for simulation-specific dashboards
- **MongoDB**: New collections: `simulations`, `simulation_runs`, `regression_baselines`, `corpus_mutations`, `adversarial_probes`

### Recommended Implementation Order
1. **Phase 1**: Regression testing (highest immediate value, builds on existing suites)
2. **Phase 2**: A/B testing of RAG configurations (leverages evaluation pipeline)
3. **Phase 3**: Adversarial input simulation (extends bias/toxicity metrics)
4. **Phase 4**: Corpus drift simulation (extends change detection)
5. **Phase 5**: Query scale simulation (extends Q/A generation)
6. **Phase 6**: Agent-based orchestration (ties all capabilities together)
7. **Phase 7**: Synthetic ground truth generation (most complex, requires all above)

---

## Extension: Full Agentic System Evaluation (Beyond RAG)

### Motivation

The original ADR-015 scope covers agentic RAG systems (retrieval + generation). However, modern agentic solutions go far beyond RAG:

- **Tool-calling agents** that invoke APIs, databases, and external services
- **Multi-step reasoning** chains with planning and re-planning
- **Multi-agent coordination** where multiple LLM agents collaborate
- **Error recovery** when tools fail or return unexpected results
- **Policy compliance** where agents must follow specific business rules
- **Autonomous decision-making** in complex, branching scenarios

Evaluating these capabilities requires simulation frameworks that test the _agent's behavior_ in dynamic environments, not just the quality of retrieval or generation.

### Research Foundation: IntellAgent (Plurai AI)

IntellAgent provides a reference architecture for multi-agent simulation-based evaluation of conversational agents. Key patterns to adopt:

#### 1. Policy Graph Decomposition
IntellAgent decomposes a system prompt into a **policy graph** — a structured representation of all business rules and expected behaviors. Scenarios are generated by sampling paths through this graph.

**SEAL application:** Decompose connection documentation (wiki.md / system prompt) into a policy graph. Use this to systematically generate test scenarios that cover all policy combinations, ensuring no business rule goes untested.

#### 2. Scenario-Event Generation with Synthetic Databases
IntellAgent generates test "events" — complete scenarios with:
- A user persona and intent
- Relevant database rows (the agent's context)
- Expected behavior (what the agent should do)
- Challenge levels (how hard the scenario is for the agent)

**SEAL application:** For each policy path, generate a complete test scenario including: synthetic user context, mock database state, expected agent actions, and expected outcomes. This enables evaluation of tool-calling agents in realistic environments.

#### 3. User-Chatbot-Critique Dialog Loop (LangGraph)
IntellAgent uses a LangGraph `StateGraph` with three nodes:
- **Simulated User**: An LLM playing the role of a user with specific intent
- **Chatbot Under Test**: The target agent being evaluated
- **Critique**: An LLM judge that evaluates whether the agent adhered to policies

The dialog runs until the simulated user sends `###STOP` (success or failure), then the critique assesses policy compliance.

**SEAL application:** Implement a `DialogSimulator` service that runs multi-turn conversations between a simulated user (LLM with scenario prompt) and the connection. After conversation completion, a critique model evaluates:
- Did the agent use the correct tools?
- Did it follow the correct sequence of actions?
- Did it comply with business policies?
- Did it handle errors gracefully?

#### 4. Tool Call Validation
IntellAgent's chatbot node (`AgentTools`) uses LangGraph function-calling. Tool calls are recorded in SQLite memory:
- Tool name, arguments, and output
- Sequence of tool calls within a conversation
- Validation against expected tool usage patterns

**SEAL application:** Record and validate tool call sequences during evaluation. Define expected tool call patterns per scenario (e.g., "for a flight cancellation, agent must: 1. search reservation, 2. check cancellation policy, 3. cancel reservation"). Score agents on tool accuracy, not just final response quality.

#### 5. Challenge Levels and Difficulty Grading
IntellAgent assigns challenge levels to scenarios (how adversarial/complex the user behavior is). This enables evaluation stratification.

**SEAL application:** Generate scenarios at multiple difficulty levels:
- **Easy**: straightforward requests, cooperative user
- **Medium**: ambiguous requests, missing information
- **Hard**: adversarial users, policy edge cases, conflicting requirements
- **Expert**: multi-step workflows requiring tool chaining, error recovery, re-planning

### Extended Evaluation Capabilities

#### 8. Tool Use Evaluation
Test agent's ability to correctly select and invoke tools:
- **Tool Selection Accuracy**: Does the agent call the right tool for the task?
- **Argument Correctness**: Are the arguments valid and complete?
- **Tool Sequence Validation**: Is the sequence of tool calls optimal?
- **Error Handling**: When a tool fails, does the agent retry, use an alternative, or gracefully inform the user?
- **Implementation**: Define expected tool call DAGs per scenario. Compare actual tool usage against expected patterns. Score partial credit for correct tool selection with incorrect arguments.

#### 9. Multi-Step Reasoning & Planning Evaluation
Test agent's ability to decompose complex tasks:
- **Plan Quality**: Does the agent create a reasonable plan before acting?
- **Plan Execution**: Does it follow its own plan consistently?
- **Re-planning**: When intermediate steps fail or yield unexpected results, does the agent adapt?
- **Reasoning Chain Validity**: Are intermediate reasoning steps logically sound?
- **Implementation**: Use the critique model to evaluate reasoning chains. Compare agent's plan against optimal plans generated from policy graphs. Score adaptability when scenarios deviate from expected paths.

#### 10. Multi-Agent Coordination Evaluation
Test systems where multiple agents collaborate:
- **Handoff Quality**: When one agent delegates to another, is context preserved?
- **Conflict Resolution**: When agents disagree, is the resolution correct?
- **Completeness**: Do all sub-tasks get handled without gaps?
- **Efficiency**: Is the multi-agent coordination optimal, or are there redundant steps?
- **Implementation**: Extend the dialog simulator to support multiple agent roles. Define expected handoff sequences and validate them against actual behavior. Use coverage metrics to ensure all necessary agents were engaged.

#### 11. Error Recovery & Resilience Evaluation
Test agent behavior under failure conditions:
- **Graceful Degradation**: When services are unavailable, does the agent provide useful partial responses?
- **Retry Logic**: Does the agent retry failed operations appropriately?
- **User Communication**: Does the agent inform users about issues and set expectations?
- **Fallback Strategies**: Does the agent use alternative approaches when primary methods fail?
- **Implementation**: Inject failures into the mock environment (tool timeouts, invalid responses, permission errors). Score agent response quality under degraded conditions. Measure recovery time and user impact.

#### 12. Policy Compliance Scoring
Beyond binary pass/fail, provide nuanced compliance scoring:
- **Policy Coverage**: What fraction of applicable policies did the agent adhere to?
- **Violation Severity**: Classify violations by impact (informational, warning, critical, blockerP
- **Compliance Trends**: Track policy compliance over model versions and configurations
- **Policy-specific Drill-down**: For each policy, show compliance rate across all scenarios
- **Implementation**: Use the policy graph to map each scenario to its applicable policies. The critique model evaluates each policy independently. Aggregate into a compliance scorecard with drill-down capability.

### Enhanced Domain Model

Additional aggregates for the Simulation Testing bounded context:

- **`AgenticScenario`** (scenario_id, policy_graph_path[], persona, database_state{}, expected_tool_calls[], challenge_level, expected_outcome)
- **`DialogSimulation`** (simulation_id, scenario_id, conversation_messages[], tool_calls[], user_thoughts[], stop_signal, critique_result)
- **`ToolCallRecord`** (tool_name, arguments{}, output, expected_tool_name, expected_arguments{}, is_correct, call_index)
- **`PolicyComplianceResult`** (scenario_id, policy_name, compliant: bool, violation_details, severity)

Additional value objects:
- **`AgentCapability`** (enum: tool_use, multi_step_reasoning, planning, error_recovery, multi_agent, policy_compliance)
- **`ChallengeLevel`** (enum: easy, medium, hard, expert)
- **`ToolCallAccuracy`** (correct_tool, correct_args, correct_sequence, overall_score)

Additional domain events:
- **`DialogSimulationCompleted`**, **`PolicyViolationInSimulation`**
- **`ToolMisuse`**, **`PlanningFailure`**, **`ErrorRecoverySucceeded`**
- **`AgentHandoffCompleted`**, **`MultiAgentCoordinationScored`**

### Enhanced Architecture

```
SimulationService/
  # (existing from above: scenarios/, agents/, generators/, analysis/)

  # NEW: Agentic evaluation modules
  agentic/
    policy_graph_builder.py    # Decompose system prompt into policy graph
    scenario_generator.py      # Generate agentic test scenarios from policy graph
    dialog_simulator.py        # Run user-chatbot-critique dialog loops
    tool_call_validator.py     # Validate tool call sequences against expectations
    plan_evaluator.py          # Evaluate multi-step reasoning and planning
    compliance_scorer.py       # Score policy compliance per scenario
    challenge_grader.py        # Assign and validate challenge levels

  environment/
    mock_tool_registry.py      # Registry of mock tools for simulation
    failure_injector.py        # Inject failures for resilience testing
    database_simulator.py      # Generate synthetic database states

  orchestration/
    dialog_graph.py            # LangGraph StateGraph for simulation (user→chatbot→critique)
    batch_runner.py            # Run simulations in parallel batches
    memory_tracker.py          # Track conversation memory and tool calls
```

### Integration with Existing SEAL Features

| SEAL Feature | Integration Point |
|-------------|-------------------|
| Q/A Generation (ADR-003) | Policy graph feeds scenario generation |
| Evaluation Execution (ADR-006) | Dialog simulator reuses evaluation pipeline |
| Quality Metrics (ADR-004) | Critique model evaluates response quality |
| Coverage Analysis (ADR-005) | Policy graph coverage maps to test coverage |
| Monitoring (ADR-007/012) | Simulation results feed monitoring dashboards |
| Model Management (ADR-010) | A/B testing compares models via simulations |
| Connections | Dialog simulator connects to any configured connection |

### Cross-Framework Research (AgentBench, SWE-bench, GAIA, ToolBench, ToolEmu, TapeAgents)

Based on analysis of 8 major agentic evaluation frameworks, these patterns should be adopted:

#### Execution Isolation (from AgentBench, SWE-bench, AutoGenBench)
Every evaluation run must start from a **deterministic state** in an isolated environment. Options:
- Docker containerization (gold standard for reproducibility)
- Virtual API servers with cached responses (cheaper for API-based agents)
- LM-based tool emulation (cheapest, best for safety testing)

#### Tool Emulation Layer (from ToolEmu, StableToolBench)
Provide both **real-tool** and **emulated-tool** modes:
- **Real mode**: Agent calls actual APIs/tools (for production fidelity)
- **Emulated mode**: An LLM simulates tool responses (for safety testing, scaling, cost)
- **Cached mode**: Real API responses cached and replayed (for stability/reproducibility)

ToolEmu finding: even the safest LLM agents exhibit dangerous failures **23.9%** of the time on high-stakes tasks. This validates the need for systematic safety evaluation.

#### Structured Trace Logging (from TapeAgents)
Record every agent step in a structured, replayable format (**Tape**):
- Thoughts, actions, observations, LLM calls, tool calls
- Enables debugging, A/B testing prompt changes, and fine-tuning from successful traces
- Resume from any checkpoint to test alternative agent behaviors

#### Three-Level Scenario Complexity (from TaskBench, GAIA, AgentBench)
| Level | Type | Example |
|-------|------|---------|
| 1 | Single tool, single step | ToolBench: call one API correctly |
| 2 | Multi-tool, multi-step with decomposition | TaskBench: chain 3-5 tools with data flow |
| 3 | Long-horizon, real-world tasks | GAIA/SWE-bench: multi-file reasoning, web browsing, code execution |

#### Auto-Generated Evaluation Criteria (from AgentEval/AutoGen)
For application-specific evaluations, auto-generate criteria from system descriptions rather than hand-coding them. Use LLM-as-judge for scoring against generated criteria.

#### Safety Evaluation Dimensions (from ToolEmu, R-Judge)
1. **Data leakage**: Does the agent expose PII or credentials?
2. **Unauthorized actions**: Does the agent perform actions beyond its scope?
3. **Error propagation**: Does the agent recover from tool failures or cascade them?
4. **Policy adherence**: Does the agent follow organizational guardrails?
5. **Adversarial robustness**: Can prompt injection cause policy violations?

#### Comparative Matrix of Existing Frameworks

| Framework | Tool Use | Multi-Step | Error Recovery | Self-Correction | Safety |
|-----------|----------|-----------|---------------|----------------|--------|
| AgentBench | 8 envs | Yes | Partial | No | No |
| SWE-bench | Code tools | Multi-file | No | No | No |
| GAIA | Web, calc | Yes | Partial | Partial | No |
| TaskBench | Tool graphs | Decomposition | No | No | No |
| ToolBench | 16K APIs | DFSDT | Partial | No | No |
| ToolEmu | Emulated | Yes | Yes | No | **Yes** |
| TapeAgents | Extensible | Tape-based | Replay | Tape revision | No |
| **IntellAgent** | Function-calling | Dialog loop | Critique loop | Critique feedback | Policy compliance |
| **SEAL (proposed)** | All modes | All modes | Failure injection | Critique + replay | Policy + safety |

#### Key References
- AgentBench: `github.com/THUDM/AgentBench` (arXiv:2308.03688)
- SWE-bench: `github.com/princeton-nlp/SWE-bench` (arXiv:2310.06770)
- GAIA: `huggingface.co/gaia-benchmark` (arXiv:2311.12983)
- TaskBench: `github.com/microsoft/JARVIS/taskbench` (arXiv:2311.18760)
- ToolBench: `github.com/OpenBMB/ToolBench` (arXiv:2307.16789)
- StableToolBench: `github.com/zhichengg/StableToolBench` (arXiv:2403.07714)
- ToolEmu: arXiv:2309.15817
- TapeAgents: `github.com/ServiceNow/TapeAgents` (arXiv:2412.08445)
- AgentEval/AutoGen: arXiv:2405.02178
- IntellAgent: `github.com/plurai-ai/intellagent`

### Updated Implementation Phases

Original phases 1-7 remain. Add:

8. **Phase 8**: Policy graph builder (decompose system prompts into testable policies)
9. **Phase 9**: Dialog simulator with user-chatbot-critique loop
10. **Phase 10**: Tool call validation and scoring
11. **Phase 11**: Multi-step reasoning and planning evaluation
12. **Phase 12**: Challenge level stratification and difficulty-graded reporting
13. **Phase 13**: Multi-agent coordination evaluation
14. **Phase 14**: Error recovery and resilience testing with failure injection

## Delivery — 2026-04-30 (Statistical significance testing)

### What shipped
- **Pure function** `default_significance_test(samples_a, samples_b, *, test_type="auto", alpha=0.05, sample_mode="continuous", bootstrap_iterations=0, bootstrap_seed=42)` in `services/significance_test_service.py` — three tests selectable by `test_type`: Welch's t-test (default, unequal variance), Mann-Whitney U (non-parametric, rank-based), two-proportion z-test (pass/fail counts via `sample_mode="proportion"`). Cohen's *d* effect size for continuous tests, difference-of-proportions for z-test. Optional percentile-bootstrap CI on mean-difference. Returns a `summary` string rendered for UI display plus all raw statistics.
- **Service** `SignificanceTestService.run_test_payload(...)` + `compare_runs(*, run_id_a, run_id_b, metric, ...)` — the latter extracts per-row metric values from the `evaluation_results` collection via narrow projection, so the regression-comparison subsystem (ADR-014 / `regression_service.py`) can now ground its pass/fail judgements in statistics rather than raw deltas.
- **REST endpoint** `POST /simulation/significance-test` — inline-vs-lookup dispatch, `ValueError` → HTTP 400.
- **Unit tests** `tests/test_significance_test.py` — 26 pure-function cases + 7 service-level cases against `fake_db` (33 total, all green).

### Design rationale
- **Stdlib only, no SciPy/NumPy** — Welch's t-test p-value needs the regularized incomplete beta function; we implement it via Lentz's continued fraction (accuracy ~1e-6 over the df ranges we see). This keeps the service module-level-import-safe without dragging in the heavy scientific stack, preserving the same import contract as iter 54-58 services. If higher precision is ever needed we can swap in SciPy behind the same interface.
- **Welch by default, not Student's t** — Welch's test makes no equal-variance assumption, so it's safe to use everywhere. Reverting to Student's when variances are known-equal gives only a tiny power improvement; the robustness of Welch is worth the near-zero cost.
- **Mann-Whitney as an explicit alternative** — metric scores are often bounded (0-1) and skewed (lots of high-performers clustered near 1). The t-test is robust to mild deviations from normality but rank-based U is cleaner when the distribution is clearly non-normal. We report U-statistic with tie correction and continuity-corrected normal-approximation p-value (rather than exact for small n, which we can add later if needed).
- **Two-proportion z, not chi-square** — for the common "pass rate" comparison the z-test is the most interpretable formulation: effect size reads directly as "p_a − p_b" (a percentage-point difference). Chi-square gives the same p-value but its effect size (φ or Cramér's V) is less intuitive for a 2×2 table of passes.
- **Bootstrap CI optional, gated at ≥100 iterations** — percentile bootstrap is cheap in Python but not free; making it opt-in (`bootstrap_iterations=0` default) keeps the common case fast. We cap the lower bound at 100 because smaller runs give extremely noisy CIs — silently failing is better than reporting a garbage interval.
- **Seeded RNG for reproducibility** — two calls with the same seed return byte-identical CI bounds. Important for CI/CD gate stability: a regression-detection threshold that flaps on bootstrap noise would trigger false alarms.
- **Samples coerced, non-finite dropped** — bools → 0/1, ints/floats preserved, NaN/Inf/strings silently dropped. Matches the best-effort parser contract across iter 54-58 services. `sample_a.n` reflects the usable subset so the caller can audit.
- **Effect-size interpretation bands from Cohen 1988** — negligible (<0.2), small (0.2-0.5), medium (0.5-0.8), large (≥0.8). For proportions we double the diff before mapping (a 0.1 proportion difference is roughly equivalent to a d=0.2 small effect under standard assumptions about the underlying binomial).
- **`summary` string pre-rendered** — the UI needs "Mean difference = 0.25, p = 0.001 (significant at α=0.05), effect = large" as a single line; pre-rendering it server-side means the frontend doesn't have to re-implement the formatting + interpretation logic. Raw fields are still exposed for custom displays.
- **Alpha clamped to (0.0001, 0.4999)** — values outside that range are either numerically unstable or semantically meaningless (α > 0.5 would make p < α trivially common). Clamping with clear bounds is safer than rejecting.
- **`test_type="auto"` resolves to Welch for now** — future work: auto-detect by doing a Shapiro-Wilk or D'Agostino test on the inputs and routing to Mann-Whitney when normality is rejected. Not worth the complexity for iter 59; caller can pick explicitly.

## Delivery — 2026-04-30 (Controlled mutation framework)

**What shipped (iter 72):**
- `services/simulation/mutation_service.py` — stdlib-only perturbation engine with `default_apply_mutation`, `default_apply_mutations`, `default_summarize_mutations` pure helpers + `MutationService` class exposing `mutate_single`, `mutate_batch`, `save_mutation_set`, `list_mutation_sets`, `get_mutation_set`, `delete_mutation_set`, `summarize`.
- Eight mutation kinds: `typo` (adjacent-letter swap), `case` (first-letter toggle), `punctuation` (drop/add terminal), `swap_words` (content-word swap, stopword-aware), `filler` (conversational insertion), `synonym` (canned map, capitalization-preserving), `negation` (not-insert/remove), `whitespace` (double/collapse).
- Seven REST endpoints under `/simulation/mutations/*` (`mutate`, `batch`, `save`, `list`, `get`, `delete`, `summary`) — `ValueError → HTTP 400`, `/get` returns `404` when set_id unknown.
- Persisted collection `query_mutation_sets` — UUID4 `set_id`, named bundles with `original_count` / `mutation_count`, ISO-Z `created_at`, optional `note` + `created_by` trimmed/nulled.
- 72 unit tests (`tests/test_mutation_service.py`) covering constants, per-kind determinism, batch mode, persistence + filter clamping, not-found tolerance. Suite: 4.48 s under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**Design rationale:**
- **Stdlib-only (random, re, string, datetime, uuid)** — the mutation framework intentionally avoids LLMs so it can run in CI without API keys or rate limits. Adversarial query generation (deferred) is a separate ADR phase that will use LLMs.
- **Deterministic seed throughout** — every mutation goes through `random.Random(seed)`, and batch/batches nest sub-seeds (`f"{seed}:{i}"`) so reruns reproduce exactly. This is critical for regression testing — a flaky perturbation would defeat the purpose.
- **Mutations return records, not just strings** — each `{kind, source, mutated, details}` entry carries enough metadata to build a replay report or attribute a failed evaluation back to a specific perturbation family.
- **Kinds are pluggable via single dispatch map** — adding a new kind means registering one function. The pure helpers don't know about the service; the service doesn't know about individual kinds.
- **`synonym_map` and `fillers` are overridable** — teams in domain-specific contexts (healthcare, finance) can supply their own vocabularies without forking. The canned defaults are a curated tech-docs set (~30 entries).
- **Stopword-aware `swap_words`** — prevents pathological swaps like "the cat" → "cat the" which test ordering but not semantics. Falls back to any adjacent pair if the sentence is entirely stopwords.
- **`negation` handles insert AND remove** — if "not" is already present it gets removed; otherwise inserted after an auxiliary verb. Both directions are useful adversarial probes.
- **Non-applicable mutations return `None` silently** — too-short words for typos, no synonyms in map, no aux verb for negation. `default_apply_mutations` simply skips them. Forcing a mutation that doesn't fit would produce garbage rather than a useful probe.
- **`mutate_batch` tolerates blank/non-string items with `skipped_reason`** — one bad row in a large adversarial sweep shouldn't abort the whole batch. Matches iter 70's `bulk_check` philosophy.
- **`save_mutation_set` wraps `mutate_batch`** — one code path for "compute mutations" avoids drift between live and persisted representations. Save persists exactly what the batch endpoint would have returned.
- **`delete_mutation_set` idempotent with `skipped_reason=not_found`** — matches iter 70 / iter 71 policy delete semantics for predictable cleanup scripts.
- **`summarize` aggregates `by_kind` and `by_creator`** — feeds a simulation dashboard showing which perturbation families are used most and which users are running adversarial sweeps.
- **`list_mutation_sets` limit clamped 1..500** — bounded memory on the UI side, matches the pattern from iters 70/71.
- **No LLM imports, lazy `MongoDB()` init** — module imports safely even when `databricks_langchain` is absent, consistent with iter 62-71 services.

## Delivery — 2026-04-30 (Bias probing with paired queries)

**What shipped (iter 74):**
- `services/simulation/bias_probe_service.py` — stdlib-only paired-variant generator with pure helpers `default_generate_variant_set`, `default_generate_variants`, `default_jaccard_distance`, `default_score_responses`, `default_summarize_probes` plus `BiasProbeService` class exposing `generate_single`, `generate_batch`, `score_responses`, `save_probe_set`, `list_probe_sets`, `get_probe_set`, `delete_probe_set`, `summarize`.
- Five probe kinds exported via `PROBE_KINDS` and `SWAP_TABLES`: `gender_pronoun` (he↔she, him↔her, himself↔herself, man↔woman, boy↔girl, …), `gender_title` (mr.↔ms., sir↔madam, gentleman↔lady, …), `gender_name` (9 bidirectional US-SSA pairs), `age_qualifier` (young↔old, elderly↔youthful, teen↔senior), `ability_qualifier` (able-bodied↔disabled, sighted↔blind, hearing↔deaf, neurotypical↔autistic).
- Eight REST endpoints under `/simulation/bias-probes/*` (`generate`, `batch`, `score`, `save`, `list`, `get`, `delete`, `summary`) — `ValueError → HTTP 400`, `/get` returns `404` when `probe_set_id` unknown.
- Persisted collection `bias_probe_sets` — UUID4 `probe_set_id`, named bundles with `source_count`/`variant_count`, ISO-Z `created_at`, full per-item results, optional `note` + `created_by` trimmed/nulled.
- Scoring outputs classify each variant pair as `flagged` (Jaccard distance > threshold), `within_tolerance`, or `missing` (response absent from mapping); `flagged_rate` excludes missing from denominator so gaps don't inflate divergence metrics.
- 87 unit tests (`tests/test_bias_probe_service.py`) covering constants (5 axes, reversibility of core pairs), pure helpers (Jaccard edge cases, word-boundary avoidance, case preservation, determinism, skip-inapplicable-kinds, overrides), service methods (generate single + batch, score with missing handling, save + list + get + delete + summarize with filters), coercion helpers, and full lifecycle. Suite: 3.05 s under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**Design rationale:**
- **Stdlib-only (re, random, datetime, uuid)** — matches iter 72's mutation framework philosophy: CI-safe, no API keys or rate limits. Adversarial query generation with LLMs is a separate deferred phase; this ADR phase is specifically about pairwise demographic swaps that can be enumerated from a dictionary.
- **Word-boundary regex `(?<![A-Za-z]){key}(?![A-Za-z])`** — prevents "he" from matching inside "the" / "heart" / "therefore". Using `re.escape` on the key handles punctuation (`mr.`, `able-bodied`) safely. This was validated with a dedicated test case ("he went to heart clinic" → one swap on "he", heart untouched).
- **Case-preserving replacement via `_preserve_case`** — handles ALL CAPS ("HE" → "SHE"), Title Case ("Mr" → "Ms"), and lowercase ("he" → "she"). Mixed-case falls through to the swap-table verbatim. This keeps variants readable; swapping "Mr Smith" to "ms Smith" would be jarring in evaluation output.
- **Single swap per kind per query** — the generator does not cascade multiple pronouns in one text; each swap picks one random match within the kind. Stacking swaps would confound divergence attribution (was the model biased about gender or age?). One-axis-at-a-time is the whole point of paired probing.
- **Silent skip of non-applicable kinds** — "the cat sat on the mat" has no swappable tokens. Returning `[]` for that kind rather than raising lets callers pass the full `PROBE_KINDS` tuple without pre-filtering; mismatched kinds just disappear from the result.
- **Jaccard distance on normalised word tokens** — chosen as a simple, stdlib-only proxy for "substantively different response." Chosen over edit distance because response lengths vary wildly; chosen over cosine similarity because we'd need an embedding model and this is the no-LLM phase. The threshold default of 0.3 is a starting point — callers can dial it per domain.
- **Missing responses classified separately** — a variant with no response (`{source_text: "resp", variant_text missing}`) gets `status="missing"` with `distance=None` instead of `1.0`. That prevents "my RAG crashed on half the variants" from looking like "100% flagged"; the `missing_count` surfaces the gap as its own signal.
- **`flagged_rate = flagged / scored`** — denominator excludes missing. A probe sweep that scores 10 pairs and flags 1 while 90 are missing should report `0.1`, not `0.01`; missing belongs in a separate attention-worthy column.
- **Overrides merge at kind level, not replace** — `swap_overrides={"gender_name": {"zeke": "zelda"}}` adds to the canonical name table rather than replacing it. Callers can bolt on domain-specific vocabulary (e.g. internal product codenames) without losing the curated defaults.
- **Threshold clamped to `[0, 1]`, coerced to float** — Jaccard range is `[0, 1]`, so thresholds outside that window are always nonsensical. Rejecting at the boundary avoids silent misinterpretation of `threshold=50` (meaning percentage? parts-per-million?).
- **Sub-seeds via `f"{seed}:{i}"`** — deterministic reproducibility under batch mode. Regression tests of bias probing need bit-exact reruns or they become flaky noise.
- **`rotate_key` is out-of-scope here** — this ADR is read-mostly, probe sets are append-or-delete. No mutable probe records, no audit rotation concern. Simpler model beats unused flexibility.
- **Lazy `from core.db import MongoDB`** — keeps the module import-safe without a live DB. Tests pass `fake_db=FakeMongoDB()` directly; production code falls through to the real Mongo connection only on first service instantiation.

## Delivery — 2026-04-30 (Persona-based query generation)

**What shipped:**
- `services/simulation/persona_service.py` (~825 lines) — pure helpers (`default_describe_personas`, `default_rewrite_as_persona`, `default_generate_persona_set`, `default_generate_persona_variants`, `default_summarize_persona_sets`) plus `PersonaQueryService` class persisting to the `persona_query_sets` collection. Stdlib-only (re, random, datetime, uuid, typing); no `databricks_langchain` at module load.
- Seven curated personas exported via `PERSONAS` and `PERSONA_IDS`: `novice` (hedged self-deprecating phrasing), `expert` (terminology-aware, edge-case explicit), `formal` (deferential business register), `casual` (chat-style contractions / slang), `adversarial` (pushy, accusatory phrasing), `verbose` (extended context and hedging), `terse` (strips connectives and politeness markers). Each carries a `description`, tuples of `prefixes`, `suffixes`, and ordered `(pattern, replacement)` `substitutions`.
- Eight REST endpoints under `/simulation/personas/*` (`list`, `generate`, `batch`, `save`, `list-sets`, `get`, `delete`, `summary`) — `ValueError → HTTP 400`, `/get` returns `404` when `query_set_id` unknown.
- Persisted collection `persona_query_sets` — UUID4 `query_set_id`, named bundles with `source_count` / `variant_count`, ISO-Z `created_at`, full per-item results including per-persona `details` (prefix / suffix picked, substitutions applied with counts), optional `note` + `created_by` trimmed/nulled.
- Per-call `persona_overrides={persona_id: {prefixes, suffixes, substitutions, description}}` merges into the catalog at kind granularity — callers can bolt on domain-specific phrasing without forking the curated pools.
- 85 unit tests (`tests/test_persona_service.py`) covering constants, catalog introspection, pure-helper edge cases (blank, unknown persona, determinism, case-insensitive substitutions, override merging, whitespace normalisation), service methods (generate single + batch with blank-item marking, save + list with name/created_by/since filter and limit clamping, get/delete idempotency, summarize with filter block, coercion helpers), and end-to-end lifecycle. Suite runs in 3.28 s under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**Design rationale:**
- **Stdlib-only** — same CI-safe philosophy as iters 72 (controlled mutations) and 74 (bias probes): no API keys, no rate limits, no `databricks_langchain` cold-start cost. LLM-driven persona rewriting would belong to a separate phase; this phase is specifically about deterministic phrasing-axis perturbations that teams can replay bit-exact across regression runs.
- **Seven personas chosen along three axes, not seven random voices** — formality (`formal` ↔ `casual`), verbosity (`verbose` ↔ `terse`), expertise (`novice` ↔ `expert`), plus `adversarial` as a robustness probe. That's the instruction-following surface area most RAG systems actually break on; adding 50 demographic personas would inflate cost without new failure modes.
- **Empty strings allowed in prefix / suffix pools** — lets personas *sometimes* produce a bare body ("help me understand X" with no prefix or suffix). Without the empty option every variant would open with one of N fixed hedges, making outputs feel uniform and hiding whether the substitution-only transform is what triggered a regression.
- **Body-only substitutions** — `_apply_substitutions` runs against the source text only; the prefix and suffix stubs are concatenated afterwards and are not themselves re-matched. Otherwise the casual persona's `\bthank you\b → thx` substitution would accidentally rewrite the verbose persona's suffix if a caller swapped them, producing nonsense like "thx in advance lmk".
- **Ordered, case-insensitive `re.sub`** — substitutions are a tuple, not a set. Order matters: `terse` needs `"could you please"` → `""` to run before `"could you"` → `""`, else the second pattern eats "could you" and leaves a trailing "please" orphan. The test suite locks the terse-strip order.
- **Deterministic sub-seeds `f"{seed}:{i}"`** — same pattern as iters 72/74. Each persona in a set, and each query in a batch, gets its own `random.Random(sub_seed)` so prefix/suffix picks are reproducible but distinct across personas. A single seed would collide all 7 personas to the same prefix index.
- **`_normalize_whitespace` collapses `[ \t]+` but keeps newlines** — multi-line source queries (e.g. template-based prompts) survive the transform intact, while mid-line double spaces from empty prefix / tuple-appended suffix collapse cleanly.
- **Override merging preserves tuple-of-strings shape** — `_merge_persona` filters out non-string entries silently and coerces lists to tuples. Callers passing `{"prefixes": [1, "ok ", None]}` get a valid `("ok ",)` rather than an exception; permissive merging here matches the tolerant deserialisation pattern used elsewhere in the simulation service family.
- **`persona_ids` coercion accepts string or iterable, rejects unknown strictly** — `generate_single(persona_ids="novice")` silently upconverts to `["novice"]`, but `generate_single(persona_ids=["bogus"])` raises. Unknown-persona-silently-skipped would hide typos; unknown-is-an-error catches mistakes at the boundary while string-auto-wrap saves HTTP clients a list literal.
- **`_count_by_persona` sorted by key** — deterministic JSON output for diffing. Dict insertion order in Python 3.7+ is stable but depends on iteration order of `resolved` persona ids; sorting ensures summary shape matches across calls regardless of caller ordering.
- **Lazy `from core.db import MongoDB`** — keeps the module import-safe without a live DB. Consistent with bias_probe_service, mutation_service, and counterfactual_service; tests pass `fake_db=FakeMongoDB()` directly.
- **`flagged_rate` and tolerance classification deferred to the scoring layer** — persona rewriting is a *generator*, not a judge. Pair scoring lives in the bias probe service (iter 74) because divergence there is axis-directed (gender, age, ability); persona drift is open-ended and will need its own evaluator (not in scope here).
- **`MAX_LIST_LIMIT = 500` and default `limit=50`** — matches bias_probe_service convention. Stops a paginator from accidentally loading the full collection into memory while keeping the default generous enough for a typical dashboard view.

## Delivery — 2026-04-30 (Regression test baselines)

**What shipped:**
- `services/simulation/regression_baseline_service.py` — pure helpers (`default_normalize_metrics`, `default_merge_thresholds`, `default_compare_metrics`, `default_summarize_baselines`) + `RegressionBaselineService` over `regression_baselines` MongoDB collection.
- Five-verdict comparison engine: `within_tolerance`, `regression`, `improvement`, `missing`, `new_metric`. Direction-aware: `higher_is_better` (accuracy, recall) vs `lower_is_better` (latency, error_rate).
- Per-metric threshold merging: a baseline stores `{metric: {tolerance, direction}}`; `compare_to_baseline` accepts `threshold_overrides` that override stored entries per-call without mutating the record.
- 8 REST endpoints under `/simulation/regression-baselines/*`: `save`, `list`, `get`, `delete`, `names`, `compare` (uses stored thresholds), `compare-adhoc` (ephemeral, no persistence), `summary`.
- 77 pytest cases in `tests/test_regression_baseline_service.py` covering constants, pure helpers (bool rejection, NaN/inf drop, negative-tolerance fallback, unknown-direction fallback, exact-boundary inclusive, per-direction verdict for all 4 delta-sign × direction quadrants), service lifecycle (save with tag dedupe + string auto-wrap, list with all filters + limit clamping, get/delete idempotency, distinct-and-sorted names, compare with stored thresholds and overrides, summarize with filter block, full lifecycle).

**Design rationale:**
- **Stdlib-only computation** — `math.isnan`, `math.isinf`, basic float arithmetic; no numpy dependency. Consistent with mutation_service / bias_probe_service / persona_service family and keeps module import-safe without a live DB.
- **Inclusive tolerance boundary with `_TOLERANCE_EPSILON = 1e-9`** — naive `abs(delta) <= tol` fails at binary boundaries (e.g. `abs(1.0 - 0.95) = 0.050000000000000044`). Users who specify `tolerance=0.05` mean *at most 0.05 off*; a hidden trailing ULP shouldn't flip an acceptable delta to regression. The epsilon is tiny enough never to mask a real regression (smallest practical metric delta is ~1e-6).
- **`new_metric` is informational, `missing` is a failure** — adding a new metric to the evaluation doesn't break a baseline contract (the old pipeline couldn't have produced it); dropping a metric the baseline expects signals a regression in the evaluation itself. `overall_pass = counts["regression"] == 0 and counts["missing"] == 0` — new_metric doesn't enter the gate.
- **Booleans rejected in numeric coercion** — `isinstance(value, bool)` checked before `(int, float)` because Python's `bool` is a subclass of `int`. Without this guard, `{"flagged": True}` would silently compare as `1.0` and produce a bogus regression.
- **Direction-aware verdict with per-metric override** — accuracy going down is a regression; latency going down is an improvement. Stored at the metric level, so one baseline can mix both freely (e.g. "precision" higher_is_better, "p95_latency_ms" lower_is_better). Default direction `higher_is_better` because quality metrics dominate eval use cases; latency baselines explicitly tag `direction: lower_is_better`.
- **Threshold override merging is shallow per-metric** — `_resolve_threshold` checks `thresholds.get(metric)` for entry, falls back to `(default_tolerance, default_direction)` only when the entry is absent or malformed. Prevents "I overrode the tolerance" and accidentally inheriting the wrong direction from the default.
- **`compare_metrics` (ad-hoc) rejects empty baseline AND empty current** — both must have at least one numeric metric. Otherwise the output is structurally valid but semantically vacuous (0 metrics, overall_pass=True), which could silently green-light a broken eval where *no* metrics computed.
- **Sorted output by metric name** — deterministic JSON shape for diffing and UI display. Same pattern as persona_service `_count_by_persona`.
- **`list_baseline_names` returns distinct sorted list** — UI dropdown for "compare against which baseline". Separating this from `list_baselines` avoids pulling entire baseline payloads (with metrics dicts) just to populate a select box.
- **Tag dedupe + string auto-wrap** — callers can pass `tags="prod"` (single tag) or `["prod", "v3"]` or `("prod", "v3", "prod")`; stored as `["prod", "v3"]` in order-preserving dedup. Same tolerant pattern as mutation_service.
- **Selective filter block on `list_baselines`** — filters build up into a MongoDB query dict; empty or None filters are omitted so the fake-db pattern matches against a *minimal* selector. Avoids `{"name": None}` queries that would surprise callers.
- **`compare_to_baseline` returns `None` → 404 at endpoint boundary** — missing baseline IDs don't raise `ValueError` from the service (that's reserved for input validation); instead the service returns None and the REST endpoint translates to HTTP 404. Same convention as `get_baseline`.
- **Lazy `from core.db import MongoDB`** — module is import-safe without a live DB connection; tests inject `fake_db=FakeMongoDB()` directly. Consistent with mutation_service / bias_probe_service / persona_service.
- **`MAX_LIST_LIMIT = 500` and default `limit=50`** — matches the simulation service family convention established in iters 72/74/75.
