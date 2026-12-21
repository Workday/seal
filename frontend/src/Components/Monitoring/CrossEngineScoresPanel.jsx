import React from "react";
import {
  Box,
  Card,
  CardContent,
  Chip,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Typography,
} from "@mui/material";
import { getMetricChipColor } from "./monitoringHelpers";

const ENGINE_ORDER = ["llm_judge", "deepeval", "agent_eval", "redteam"];

export function orderedEngineEntries(engines) {
  const entries = Object.entries(engines || {});
  const rank = (name) => {
    const i = ENGINE_ORDER.indexOf(name);
    return i === -1 ? ENGINE_ORDER.length : i;
  };
  return entries.sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}

export default function CrossEngineScoresPanel({ crossEngine, evalTarget, onEvalTargetChange }) {
  if (!crossEngine) return null;

  const engineCount = Object.keys(crossEngine.engines || {}).length;
  const targetSuffix = evalTarget ? ` · ${evalTarget}-eval only` : "";

  return (
    <Paper sx={{ p: 2, mb: 3 }} variant="outlined">
      <Box display="flex" alignItems="center" justifyContent="space-between" flexWrap="wrap" gap={1}>
        <Typography variant="subtitle1" fontWeight={700}>
          Cross-Engine Scores
        </Typography>
        <FormControl size="small" sx={{ minWidth: 160 }}>
          <InputLabel>Eval target</InputLabel>
          <Select
            label="Eval target"
            value={evalTarget}
            onChange={(e) => onEvalTargetChange(e.target.value)}
          >
            <MenuItem value="">All</MenuItem>
            <MenuItem value="rag">RAG</MenuItem>
            <MenuItem value="agent">Agent</MenuItem>
          </Select>
        </FormControl>
      </Box>
      <Typography variant="caption" color="text.secondary">
        Convergence roll-up over <code>eval_results</code> — {crossEngine.total_rows} results
        across {engineCount} engines{targetSuffix}. One view regardless of which engine
        produced the score.
      </Typography>
      {crossEngine.total_rows === 0 && (
        <Typography variant="body2" color="text.secondary" sx={{ py: 1 }}>
          No {evalTarget || ""} eval results yet.
        </Typography>
      )}
      <Box display="flex" flexWrap="wrap" gap={1.5} mt={1.5}>
        {orderedEngineEntries(crossEngine.engines).map(([eng, v]) => (
          <Card key={eng} variant="outlined" sx={{ minWidth: 150 }}>
            <CardContent sx={{ py: 1.5, "&:last-child": { pb: 1.5 } }}>
              <Typography variant="caption" color="text.secondary">
                {eng}
              </Typography>
              <Typography variant="h6" fontWeight={700}>
                {v.mean != null ? Number(v.mean).toFixed(3) : "—"}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {v.count} run{v.count === 1 ? "" : "s"}
              </Typography>
            </CardContent>
          </Card>
        ))}
      </Box>
      {Object.keys(crossEngine.metric_means || {}).length > 0 && (
        <Box display="flex" flexWrap="wrap" gap={1} mt={1.5}>
          {Object.entries(crossEngine.metric_means).map(([m, val]) => (
            <Chip
              key={m}
              size="small"
              label={`${m}: ${Number(val).toFixed(2)}`}
              color={getMetricChipColor(val)}
              variant="outlined"
            />
          ))}
        </Box>
      )}
    </Paper>
  );
}
