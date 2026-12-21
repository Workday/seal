import React from "react";
import {
  Box,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Typography,
} from "@mui/material";
import {
  formatMeanScore,
  getCircularReasoningColor,
  getCircularReasoningWeight,
  getHallucinationRateColor,
  getHallucinationRateWeight,
} from "./monitoringHelpers";

function MetricRow({ label, value }) {
  return (
    <Box display="flex" justifyContent="space-between">
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="body2" fontFamily="monospace">
        {value}
      </Typography>
    </Box>
  );
}

function ToolCorrectnessCard({ data }) {
  const hallucinationPct = (data.hallucination_rate * 100).toFixed(1);
  const redundancyPct = (data.redundancy_rate * 100).toFixed(1);

  return (
    <Card sx={{ flex: 1, minWidth: 280, borderLeft: "3px solid #ea580c" }}>
      <CardContent>
        <Box display="flex" alignItems="center" gap={1} mb={1}>
          <Typography variant="caption" fontWeight={700} sx={{ color: "#ea580c" }}>
            TOOL CORRECTNESS
          </Typography>
          <Chip size="small" label={`${data.runs} runs`} variant="outlined" />
        </Box>
        <Typography variant="h4" fontWeight={700}>
          {formatMeanScore(data.mean_score)}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          mean score
        </Typography>
        <Box mt={1.5} display="flex" flexDirection="column" gap={0.5}>
          <MetricRow
            label="Calls"
            value={`${data.correct_calls}/${data.total_calls} ok`}
          />
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Hallucination rate
            </Typography>
            <Typography
              variant="body2"
              fontFamily="monospace"
              color={getHallucinationRateColor(data.hallucination_rate)}
              fontWeight={getHallucinationRateWeight(data.hallucination_rate)}
            >
              {hallucinationPct}%
            </Typography>
          </Box>
          <MetricRow label="Redundancy rate" value={`${redundancyPct}%`} />
          <MetricRow
            label="Traces w/ hallucination"
            value={`${data.traces_with_hallucination}/${data.runs}`}
          />
        </Box>
      </CardContent>
    </Card>
  );
}

const TASK_COMPLETION_METRICS = [
  ["Goal completion", "mean_goal_completion"],
  ["Intermediate steps", "mean_intermediate_step_correctness"],
  ["Error recovery", "mean_error_recovery"],
  ["Procedural accuracy", "mean_procedural_accuracy"],
];

function TaskCompletionCard({ data }) {
  return (
    <Card sx={{ flex: 1, minWidth: 280, borderLeft: "3px solid #0284c7" }}>
      <CardContent>
        <Box display="flex" alignItems="center" gap={1} mb={1}>
          <Typography variant="caption" fontWeight={700} sx={{ color: "#0284c7" }}>
            TASK COMPLETION
          </Typography>
          <Chip size="small" label={`${data.runs} runs`} variant="outlined" />
        </Box>
        <Typography variant="h4" fontWeight={700}>
          {formatMeanScore(data.mean_score)}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          mean score
        </Typography>
        <Box mt={1.5} display="flex" flexDirection="column" gap={0.5}>
          {TASK_COMPLETION_METRICS.map(([label, key]) => (
            <MetricRow
              key={key}
              label={label}
              value={data[key] != null ? data[key].toFixed(2) : "—"}
            />
          ))}
        </Box>
      </CardContent>
    </Card>
  );
}

const REASONING_METRICS = [
  ["Coherence", "mean_coherence"],
  ["No circular reasoning", "mean_no_circular_reasoning"],
  ["Minimal steps", "mean_minimal_steps"],
  ["Goal directedness", "mean_goal_directedness"],
];

function ReasoningQualityCard({ data }) {
  return (
    <Card sx={{ flex: 1, minWidth: 280, borderLeft: "3px solid #7c3aed" }}>
      <CardContent>
        <Box display="flex" alignItems="center" gap={1} mb={1}>
          <Typography variant="caption" fontWeight={700} sx={{ color: "#7c3aed" }}>
            REASONING QUALITY
          </Typography>
          <Chip size="small" label={`${data.runs} runs`} variant="outlined" />
        </Box>
        <Typography variant="h4" fontWeight={700}>
          {formatMeanScore(data.mean_score)}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          mean score
        </Typography>
        <Box mt={1.5} display="flex" flexDirection="column" gap={0.5}>
          {REASONING_METRICS.map(([label, key]) => (
            <MetricRow
              key={key}
              label={label}
              value={data[key] != null ? data[key].toFixed(2) : "—"}
            />
          ))}
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Traces w/ circular reasoning
            </Typography>
            <Typography
              variant="body2"
              fontFamily="monospace"
              color={getCircularReasoningColor(data.traces_with_circular_reasoning)}
              fontWeight={getCircularReasoningWeight(data.traces_with_circular_reasoning)}
            >
              {data.traces_with_circular_reasoning}/{data.runs}
            </Typography>
          </Box>
        </Box>
      </CardContent>
    </Card>
  );
}

function hasAgentEvalData(summary) {
  return Boolean(
    summary?.tool_correctness ||
      summary?.task_completion ||
      summary?.reasoning_quality
  );
}

export default function AgentEvalSummaryPanel({
  agentEvalSummary,
  agentEvalSummaryLoading,
  agentEvalWindow,
  onWindowChange,
}) {
  const showEmpty = !agentEvalSummaryLoading && !hasAgentEvalData(agentEvalSummary);
  const showCards = !agentEvalSummaryLoading && hasAgentEvalData(agentEvalSummary);

  return (
    <Paper sx={{ p: 2, mb: 3 }} variant="outlined">
      <Box
        display="flex"
        alignItems="center"
        justifyContent="space-between"
        mb={1}
        flexWrap="wrap"
        gap={1}
      >
        <Box>
          <Typography variant="subtitle1" fontWeight={700}>
            Agent Evaluation (ADR-021)
          </Typography>
          <Typography variant="caption" color="text.secondary">
            Tool correctness and task completion aggregated from{" "}
            <code>agent_eval_results</code> over the selected window. Scored from
            the trace viewer.
          </Typography>
        </Box>
        <FormControl size="small" sx={{ minWidth: 140 }}>
          <InputLabel>Window</InputLabel>
          <Select
            label="Window"
            value={agentEvalWindow}
            onChange={(e) => onWindowChange(Number(e.target.value))}
          >
            <MenuItem value={1}>Last 24h</MenuItem>
            <MenuItem value={7}>Last 7 days</MenuItem>
            <MenuItem value={30}>Last 30 days</MenuItem>
            <MenuItem value={90}>Last 90 days</MenuItem>
          </Select>
        </FormControl>
      </Box>
      {agentEvalSummaryLoading && (
        <Box display="flex" justifyContent="center" py={2}>
          <CircularProgress size={20} />
        </Box>
      )}
      {showEmpty && (
        <Typography variant="body2" color="text.secondary" sx={{ py: 1 }}>
          No agent evaluations in this window. Open a trace in the trace viewer and
          click &quot;Score tool correctness&quot;, &quot;Score task completion&quot;, or
          &quot;Score reasoning&quot;.
        </Typography>
      )}
      {showCards && (
        <Box display="flex" gap={2} flexWrap="wrap">
          {agentEvalSummary.tool_correctness && (
            <ToolCorrectnessCard data={agentEvalSummary.tool_correctness} />
          )}
          {agentEvalSummary.task_completion && (
            <TaskCompletionCard data={agentEvalSummary.task_completion} />
          )}
          {agentEvalSummary.reasoning_quality && (
            <ReasoningQualityCard data={agentEvalSummary.reasoning_quality} />
          )}
        </Box>
      )}
    </Paper>
  );
}
