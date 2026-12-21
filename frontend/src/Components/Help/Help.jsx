import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useSelector } from "react-redux";
import axios from "axios";
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Container,
  Divider,
  Link,
  Stack,
  Tooltip,
  Typography,
} from "@mui/material";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import CheckIcon from "@mui/icons-material/Check";
import usePageTitle from "../../utils/usePageTitle";
import {
  buildActiveContext,
  interpolate,
  resolveAgentStatus,
} from "./helpHelpers";
import PropTypes from "prop-types";

export { interpolate } from "./helpHelpers";

// ADR-028 Phase 3 iter 138 — in-product Developer Help landing page.
// iter 139 — promoted each recipe bullet from a label to a full, copy-paste
// ready curl snippet with a one-click Copy button. Matches the $SEAL env-var
// convention used in docs/user-guide/databricks-agent-automation.md so the
// Help page is now a working runbook, not just a map.
// iter 142 — "My agent's status" dashlet at the top: a 2-call chain against
// v1-stable /evaluation/get_evaluation_list?phase=production +
// /simulation/regression-comparisons/summary renders an OK / drift / gate-fail
// banner so a developer opening the Help page on Monday morning can see at a
// glance whether their production agent is healthy before reaching for the
// runbook below.
// iter 143 — dynamic env-var interpolation in <RecipeSnippet>: pulls active
// connection / suite / eval / import / experiment / baseline / watch from
// Redux + the window origin for $SEAL, and materializes them into the rendered
// and copied curl payloads. Snippets now produce executable curl without the
// user having to `export $SEAL=...` first, as long as the relevant workspace
// state is populated. Missing vars fall back to the literal $VAR token so the
// snippet remains copy-safe in a fresh session.
//
// Every endpoint referenced here carries @contract("v1") in app.py and is
// frozen-shape per docs/automation-contract.md (229 endpoints, 72.93%
// v1-waterline as of iter 158).

const API_URL = import.meta.env?.VITE_API_URL || "";

// iter 143 — assemble the substitution map from Redux + the browser origin.
// Only concrete, string-truthy values are emitted; anything missing stays as
// the literal $VAR token after interpolation so the snippet remains a valid
// copy even in a fresh session.
export function useActiveContext() {
  const workflow = useSelector((state) => state?.workflow || {});
  const traces = useSelector((state) => state?.traces || {});
  const simulation = useSelector((state) => state?.simulation || {});

  return useMemo(
    () => buildActiveContext(workflow, traces, simulation, API_URL),
    [workflow, traces, simulation]
  );
}

const STAGES = [
  {
    key: "build",
    tag: "BUILD",
    color: "#1976d2",
    headline: "Capture what your agent is",
    summary:
      "Import traces from Databricks (or upload a file), attach a development-phase evaluation. One-time per agent, plus re-runs for fresh baselines.",
    uiLabel: "Ground Truth → Import Traces",
    uiPath: "/ground-truth?tab=import",
    recipe: [
      {
        label: "Discover Databricks MLflow traces",
        curl: `curl -s "$SEAL/traces/search" \\
  -H 'Content-Type: application/json' \\
  -d '{"experiment_ids":["$EXP_ID"],"max_results":500,"time_window_hours":24}'`,
      },
      {
        label: "Materialize a baseline batch from Databricks",
        curl: `curl -s "$SEAL/traces/import-run" \\
  -H 'Content-Type: application/json' \\
  -d '{"experiment_ids":["$EXP_ID"],"trace_ids":["trace_1","trace_2"]}'`,
      },
      {
        label: "Detect format of an upload file",
        curl: `curl -s "$SEAL/traces/detect-format" -F 'file=@my-traces.jsonl'`,
      },
      {
        label: "Upload a file as a trace import",
        curl: `curl -s "$SEAL/traces/import-upload" \\
  -F 'file=@my-traces.jsonl' \\
  -F 'format=mlflow'`,
      },
      {
        label: "Attach a development-phase evaluation",
        curl: `curl -s "$SEAL/evaluation/save_evaluation" \\
  -H 'Content-Type: application/json' \\
  -d '{"evaluation_name":"my-agent-dev","suite_id":"$SUITE_ID","lifecycle_phase":"development","import_id":"$IMPORT_ID"}'`,
      },
    ],
  },
  {
    key: "validate",
    tag: "VALIDATE",
    color: "#2e7d32",
    headline: "Prove the agent passes its gates",
    summary:
      "Produce a pass/fail signal before merge. This is the PR-gate stage — chain it behind every code change that touches the agent.",
    uiLabel: "Evaluation → Studio",
    uiPath: "/evaluation",
    recipe: [
      {
        label: "Judge scoring against a rubric",
        curl: `curl -s "$SEAL/llm-judge/score-traces" \\
  -H 'Content-Type: application/json' \\
  -d '{"import_id":"$IMPORT_ID","rubric_id":"$RUBRIC_ID"}'`,
      },
      {
        label: "Faithfulness rollup for the whole import",
        curl: `curl -s "$SEAL/trace-imports/$IMPORT_ID/evaluate-faithfulness" \\
  -H 'Content-Type: application/json' -d '{}'`,
      },
      {
        label: "The PR gate — regression compare vs baseline",
        curl: `curl -s "$SEAL/simulation/regression-baselines/compare" \\
  -H 'Content-Type: application/json' \\
  -d '{"suite_id":"$SUITE_ID","baseline_id":"$BASELINE_ID","run_label":"pr-$GIT_SHA"}'`,
      },
      {
        label: "Multi-turn dialog run (ADR-026)",
        curl: `curl -s "$SEAL/simulation/dialog-runs/run" \\
  -H 'Content-Type: application/json' \\
  -d '{"persona_id":"$PERSONA_ID","target_id":"$CONNECTION_ID"}'`,
      },
    ],
  },
  {
    key: "deploy",
    tag: "DEPLOY",
    color: "#ed6c02",
    headline: "Promote the evaluation, not the agent",
    summary:
      "SEAL does not deploy agent binaries — those live in Databricks. SEAL flips evaluation lifecycle state (development → production) so MONITOR consumers bind to the right run.",
    uiLabel: "Evaluation → lifecycle-phase toggle",
    uiPath: "/evaluation",
    recipe: [
      {
        label: "Find the dev-phase evaluation that just passed gates",
        curl: `curl -s "$SEAL/evaluation/get_evaluation_list?phase=development"`,
      },
      {
        label: "Promote development → production (reversible)",
        curl: `curl -s "$SEAL/evaluation/set_lifecycle_phase" \\
  -H 'Content-Type: application/json' \\
  -d '{"evaluation_id":"$EVAL_ID","phase":"production"}'`,
      },
      {
        label: "Arm the regression watch MONITOR will refresh",
        curl: `curl -s "$SEAL/simulation/regression-comparisons/watches/configure" \\
  -H 'Content-Type: application/json' \\
  -d '{"name":"my-agent-prod-watch","baseline_id":"$BASELINE_ID","default_tolerance":0.05,"default_direction":"higher_is_better"}'`,
      },
    ],
  },
  {
    key: "monitor",
    tag: "MONITOR",
    color: "#6d1b7b",
    headline: "Keep the deployed agent honest",
    summary:
      "Continuous drift / regression / red-team / alert coverage on the production-phase evaluation. Scheduled cron consumers live here.",
    uiLabel: "Observability (Overview · Drift · Judge · Red Team)",
    uiPath: "/observability?tab=overview",
    recipe: [
      {
        label: "Refresh the drift watch (nightly cron)",
        curl: `curl -s "$SEAL/simulation/regression-comparisons/run" \\
  -H 'Content-Type: application/json' -d '{"watch_id":"$WATCH_ID"}'`,
      },
      {
        label: "Kick off an on-demand red-team scan",
        curl: `curl -s "$SEAL/redteam/scan" \\
  -H 'Content-Type: application/json' \\
  -d '{"target_id":"$CONNECTION_ID","strategy_ids":["prompt-injection","jailbreak"]}'`,
      },
      {
        label: "Drain the open alerts queue (ops consumer)",
        curl: `curl -s "$SEAL/monitoring/alerts/history?status=open"`,
      },
      {
        label: "Governance rollup — compliance report",
        curl: `curl -s "$SEAL/redteam/compliance-report"`,
      },
    ],
  },
];

const GUIDES = [
  {
    title: "User Journey Map",
    description:
      "Meta-index chaining all nine developer guides into a single INGEST → AUTHOR → GENERATE → SCORE → GATE → MONITOR → RED-TEAM flow. Start here if you're new — by-use-case quick-pick and role-based entry-points included.",
    href: "docs/user-guide/README.md",
  },
  {
    title: "CI Recipes",
    description:
      "Copy-paste PR-gate pipelines for GitHub Actions, GitLab CI, Jenkins, and CircleCI. Consolidates the gate-check chain that individual subsystem guides scatter into four drop-in provider templates.",
    href: "docs/user-guide/ci-recipes.md",
  },
  {
    title: "Troubleshooting",
    description:
      "Failure-mode reference indexed three ways — by HTTP status code, by symptom, and by affected subsystem — so a stack-trace fragment maps to a remediation step in under a minute.",
    href: "docs/user-guide/troubleshooting.md",
  },
  {
    title: "Databricks Agent Automation — Quickstart",
    description:
      "End-to-end recipe for wiring a Databricks-deployed agent through all four stages. Curl snippets for every step.",
    href: "docs/user-guide/databricks-agent-automation.md",
  },
  {
    title: "Simulation & Agent Testing",
    description:
      "Multi-turn agent testing — mutations, personas, dialog runs, regression baselines. Covers ADR-026 scope.",
    href: "docs/user-guide/simulation-and-agent-testing.md",
  },
  {
    title: "Automation Contract (v1)",
    description:
      "The 229-endpoint v1-stable surface CI jobs can bind against. Shape changes are additive-only; breaking changes need 90-day notice.",
    href: "docs/automation-contract.md",
  },
  {
    title: "Ground Truth Workspace",
    description:
      "End-to-end authoring guide — collections, Q&A generation, quality + coverage gating, versioning, finalize. Covers ADR-002 / ADR-004 / ADR-005.",
    href: "docs/user-guide/ground-truth-workspace.md",
  },
  {
    title: "Agent Definitions",
    description:
      "Author, optimize, and analyze agent definitions (system prompt + model + few-shot) — covers ADR-027 prompt-optimization flow and §2.7 authoring contract.",
    href: "docs/user-guide/agent-definitions.md",
  },
  {
    title: "LLM-as-Judge",
    description:
      "Author judge templates + prompt versions, score traces, run pairwise / reliability / agreement studies. Covers ADR-020 framework and §2.4 contract.",
    href: "docs/user-guide/llm-as-judge.md",
  },
  {
    title: "Monitoring & Observability",
    description:
      "Configure drift thresholds + alert policies, read dashboard / drift / SLA / health rollups, acknowledge + resolve + escalate alerts. Covers ADR-023 observability layer and §2.5 contract.",
    href: "docs/user-guide/monitoring-observability.md",
  },
  {
    title: "Red Team Testing",
    description:
      "Configure strategy catalog + schedules, launch adversarial scans, read compliance + guardrail-effectiveness rollups. Covers ADR-014 adversarial testing and §2.6 contract.",
    href: "docs/user-guide/red-team.md",
  },
  {
    title: "Quality & Coverage Gates",
    description:
      "Configure per-dimension thresholds, assess + gate-check question sets, read dashboard rollups + heatmaps, close gaps via targeted regeneration. Covers ADR-004 quality + ADR-005 coverage and §2.12/§2.13 contract.",
    href: "docs/user-guide/quality-coverage-gates.md",
  },
  {
    title: "Ground Truth Generation",
    description:
      "Seed document collections, bulk-ingest Q&A CSVs, catalog question sets, curate via inline edits + topic treemaps, publish analytical reports. Covers ADR-002 generation arc and §2.15 contract.",
    href: "docs/user-guide/groundtruth-generation.md",
  },
  {
    title: "Developer Setup",
    description:
      "Local dev environment — Colima, MongoDB, FastAPI, frontend build. Start here if this is your first run.",
    href: "docs/developer-setup.md",
  },
];

function AgentStatusDashlet() {
  const [state, setState] = useState({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const prodResp = await axios.get(
          `${API_URL}/evaluation/get_evaluation_list?phase=production`
        );
        const prodEvals = Array.isArray(prodResp.data) ? prodResp.data : [];
        const summaryResp = await axios.post(
          `${API_URL}/simulation/regression-comparisons/summary`,
          {}
        );
        const summary = summaryResp.data || {};
        if (!cancelled) {
          setState({ kind: "ready", prodEvals, summary });
        }
      } catch (err) {
        if (!cancelled) {
          setState({
            kind: "error",
            message: err?.response?.data?.detail || err?.message || "unknown",
          });
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.kind === "loading") {
    return (
      <Card
        variant="outlined"
        data-testid="agent-status-dashlet"
        data-status="loading"
        sx={{ mb: 3, borderLeft: "4px solid #9e9e9e" }}
      >
        <CardContent sx={{ py: 1.5, "&:last-child": { pb: 1.5 } }}>
          <Typography variant="body2" color="text.secondary">
            Checking agent status…
          </Typography>
        </CardContent>
      </Card>
    );
  }

  if (state.kind === "error") {
    return (
      <Card
        variant="outlined"
        data-testid="agent-status-dashlet"
        data-status="error"
        sx={{ mb: 3, borderLeft: "4px solid #757575" }}
      >
        <CardContent sx={{ py: 1.5, "&:last-child": { pb: 1.5 } }}>
          <Stack direction="row" spacing={1} alignItems="center">
            <Chip
              label="STATUS UNAVAILABLE"
              size="small"
              sx={{ bgcolor: "#757575", color: "white", fontWeight: "bold" }}
            />
            <Typography variant="body2" color="text.secondary">
              Could not reach the evaluation or regression-summary endpoints.
            </Typography>
          </Stack>
        </CardContent>
      </Card>
    );
  }

  const { prodEvals, summary } = state;
  const status = resolveAgentStatus(prodEvals, summary);

  return (
    <Card
      variant="outlined"
      data-testid="agent-status-dashlet"
      data-status={status.code}
      sx={{ mb: 3, borderLeft: `4px solid ${status.color}` }}
    >
      <CardContent sx={{ py: 1.5, "&:last-child": { pb: 1.5 } }}>
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1.5}
          alignItems={{ xs: "flex-start", sm: "center" }}
          justifyContent="space-between"
        >
          <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap">
            <Chip
              label={status.chip}
              size="small"
              sx={{
                bgcolor: status.color,
                color: "white",
                fontWeight: "bold",
                letterSpacing: "0.5px",
              }}
            />
            <Box>
              <Typography variant="body2" fontWeight="500">
                {status.headline}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {status.detail}
              </Typography>
            </Box>
          </Stack>
        </Stack>
      </CardContent>
    </Card>
  );
}

function RecipeSnippet({ label, curl, color, context }) {
  const [copied, setCopied] = useState(false);

  // iter 143 — render and copy the interpolated form. Unknown vars fall back
  // to the literal $VAR token so the snippet always remains copy-safe.
  const interpolated = interpolate(curl, context);

  const onCopy = async () => {
    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(interpolated);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch (e) {
      // Silently tolerate — some browsers/contexts deny clipboard writes.
      // The snippet is still visible and selectable by hand.
    }
  };

  return (
    <Box sx={{ mb: 1.5 }} data-testid="recipe-snippet">
      <Stack
        direction="row"
        alignItems="center"
        justifyContent="space-between"
        spacing={1}
        sx={{ mb: 0.5 }}
      >
        <Typography
          variant="caption"
          sx={{ color: "text.secondary", fontWeight: 500 }}
        >
          {label}
        </Typography>
        <Button
          size="small"
          variant="outlined"
          onClick={onCopy}
          startIcon={copied ? <CheckIcon fontSize="small" /> : <ContentCopyIcon fontSize="small" />}
          aria-label={`Copy curl for ${label}`}
          sx={{
            minWidth: 90,
            textTransform: "none",
            borderColor: copied ? "success.main" : color,
            color: copied ? "success.main" : color,
          }}
        >
          {copied ? "Copied!" : "Copy"}
        </Button>
      </Stack>
      <Box
        component="pre"
        data-testid="recipe-snippet-body"
        sx={{
          fontFamily: "monospace",
          fontSize: "0.75rem",
          m: 0,
          p: 1,
          bgcolor: "grey.100",
          borderRadius: 0.5,
          overflowX: "auto",
          whiteSpace: "pre",
        }}
      >
        {interpolated}
      </Box>
    </Box>
  );
}

// iter 143 — a small chip row above the stage grid telling the developer
// which $VARs were auto-materialized from their current session state. Purely
// informational; the substitutions happen inside RecipeSnippet regardless.
function DetectedContextRow({ context }) {
  const entries = Object.entries(context).filter(([, v]) => v != null && v !== "");
  if (entries.length === 0) {
    return (
      <Typography
        variant="caption"
        color="text.secondary"
        data-testid="detected-context-none"
        sx={{ display: "block", mb: 2 }}
      >
        No active workspace context detected — curl snippets below reference
        literal $VAR tokens. Populate active connection / suite / evaluation in
        the SEAL UI (or <code>export</code> them in your shell) before running.
      </Typography>
    );
  }
  return (
    <Box sx={{ mb: 2 }} data-testid="detected-context">
      <Typography
        variant="caption"
        color="text.secondary"
        fontWeight="bold"
        sx={{ display: "block", mb: 0.5 }}
      >
        AUTO-POPULATED FROM YOUR SESSION — curl snippets below will copy with
        these values substituted:
      </Typography>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
        {entries.map(([name, value]) => (
          <Tooltip key={name} title={value} arrow>
            <Chip
              label={`$${name} = ${value.length > 24 ? value.slice(0, 21) + "…" : value}`}
              size="small"
              variant="outlined"
              data-testid={`detected-${name}`}
              sx={{ fontFamily: "monospace", fontSize: "0.7rem" }}
            />
          </Tooltip>
        ))}
      </Stack>
    </Box>
  );
}

export default function Help() {
  usePageTitle("Help");
  const navigate = useNavigate();
  const context = useActiveContext();

  return (
    <Container maxWidth="lg" sx={{ py: 4 }}>
      <Box sx={{ mb: 4 }}>
        <Typography variant="h4" component="h1" fontWeight="bold" gutterBottom>
          Getting started with SEAL
        </Typography>
        <Typography variant="body1" color="text.secondary">
          SEAL (Systematic Evaluation and Analysis for LLMs) automates
          agent evaluation across a four-stage lifecycle. Pick your stage
          below — each card links to the UI screen to click into and has
          copy-paste-ready curl recipes for the v1-stable endpoints a CI
          job binds against.
        </Typography>
      </Box>

      <AgentStatusDashlet />

      <DetectedContextRow context={context} />

      <Box
        sx={{
          display: "grid",
          gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" },
          gap: 2,
          mb: 5,
        }}
      >
        {STAGES.map((stage) => (
          <Card
            key={stage.key}
            variant="outlined"
            data-testid={`stage-card-${stage.key}`}
            sx={{ borderTop: `4px solid ${stage.color}` }}
          >
            <CardContent>
              <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
                <Chip
                  label={stage.tag}
                  size="small"
                  sx={{
                    bgcolor: stage.color,
                    color: "white",
                    fontWeight: "bold",
                    letterSpacing: "0.5px",
                  }}
                />
                <Typography variant="h6" component="h2">
                  {stage.headline}
                </Typography>
              </Stack>
              <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                {stage.summary}
              </Typography>

              <Typography variant="caption" color="text.secondary" fontWeight="bold">
                PRIMARY UI
              </Typography>
              <Box sx={{ mb: 2, mt: 0.5 }}>
                <Button
                  size="small"
                  variant="contained"
                  onClick={() => navigate(stage.uiPath)}
                  sx={{ bgcolor: stage.color, "&:hover": { bgcolor: stage.color, opacity: 0.9 } }}
                >
                  Open {stage.uiLabel}
                </Button>
              </Box>

              <Typography variant="caption" color="text.secondary" fontWeight="bold">
                AUTOMATION RECIPE (v1-stable · copy &amp; run)
              </Typography>
              <Box sx={{ mt: 1 }}>
                {stage.recipe.map((line) => (
                  <RecipeSnippet
                    key={line.label}
                    label={line.label}
                    curl={line.curl}
                    color={stage.color}
                    context={context}
                  />
                ))}
              </Box>
            </CardContent>
          </Card>
        ))}
      </Box>

      <Divider sx={{ my: 3 }} />

      <Box sx={{ mb: 4 }}>
        <Typography variant="h5" component="h2" fontWeight="bold" gutterBottom>
          Deep-dive guides
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          The cards above are the map. These recipes live in the repository under <code>docs/</code>.
        </Typography>
        <Stack spacing={1.5}>
          {GUIDES.map((g) => (
            <Card key={g.title} variant="outlined" data-testid={`guide-${g.title}`}>
              <CardContent sx={{ py: 1.5, "&:last-child": { pb: 1.5 } }}>
                <Link href={g.href} target="_blank" rel="noopener" underline="hover">
                  <Typography variant="subtitle1" fontWeight="bold">
                    {g.title} ↗
                  </Typography>
                </Link>
                <Typography variant="body2" color="text.secondary">
                  {g.description}
                </Typography>
              </CardContent>
            </Card>
          ))}
        </Stack>
      </Box>

      <Divider sx={{ my: 3 }} />

      <Box sx={{ mb: 2 }}>
        <Typography variant="h6" fontWeight="bold" gutterBottom>
          Stability guarantee
        </Typography>
        <Typography variant="body2" color="text.secondary">
          Every endpoint referenced in the cards above carries the{" "}
          <Box component="code" sx={{ bgcolor: "action.hover", px: 0.5, borderRadius: 0.5 }}>
            @contract("v1")
          </Box>{" "}
          marker in <code>app.py</code> and appears in{" "}
          <code>docs/automation-contract.md</code>. Shape changes are
          additive-only within v1; breaking changes require a 90-day deprecation
          window and a v2 bump. CI guard{" "}
          <code>scripts/check_automation_contract.py</code> rejects any PR that
          removes or renames a v1 endpoint without a contract update.
        </Typography>
      </Box>
    </Container>
  );
}

RecipeSnippet.propTypes = {
  label: PropTypes.string,
  curl: PropTypes.any,
  color: PropTypes.string,
  context: PropTypes.any,
};

DetectedContextRow.propTypes = {
  context: PropTypes.object,
};
