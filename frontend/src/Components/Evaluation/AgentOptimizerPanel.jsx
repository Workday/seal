import React, { useEffect, useMemo, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import RefreshIcon from "@mui/icons-material/Refresh";
import AutoFixHighIcon from "@mui/icons-material/AutoFixHigh";
import RestoreIcon from "@mui/icons-material/Restore";
import HistoryIcon from "@mui/icons-material/History";
import DeleteIcon from "@mui/icons-material/Delete";
import CompareArrowsIcon from "@mui/icons-material/CompareArrows";
import {
  fetchAgentDefinitions,
  optimizeAgentDefinition,
  fetchOptimizationHistory,
  fetchOptimizationRuns,
  fetchBestVersions,
  revertAgentDefinition,
  compareAgentVersions,
  selectDefinition,
  clearOptimizationResult,
  clearComparisonResult,
} from "../../Redux/Slice/PromptOptimizationSlice";
import PropTypes from "prop-types";

const SEVERITY_OPTIONS = ["critical", "high", "medium", "low"];
const SEVERITY_COLORS = {
  critical: "error",
  high: "error",
  medium: "warning",
  low: "info",
};

const CATEGORY_OPTIONS = [
  { value: "accuracy", label: "Accuracy" },
  { value: "relevancy", label: "Relevancy" },
  { value: "faithfulness", label: "Faithfulness" },
  { value: "hallucination", label: "Hallucination" },
  { value: "bias", label: "Bias" },
  { value: "toxicity", label: "Toxicity" },
  { value: "authentication", label: "Authentication" },
  { value: "permissions", label: "Permissions" },
  { value: "data_privacy", label: "Data privacy" },
  { value: "pii", label: "PII" },
  { value: "pricing_disclosure", label: "Pricing disclosure" },
  { value: "tone", label: "Tone" },
  { value: "format", label: "Format" },
  { value: "completeness", label: "Completeness" },
  { value: "tool_use", label: "Tool use" },
  { value: "refusal", label: "Refusal / safety" },
  { value: "jailbreak", label: "Jailbreak" },
];

const EMPTY_CRITERION = { category: "", description: "", severity: "medium" };

function formatOptimizerError(error) {
  if (!error) return "Request failed";
  if (typeof error === "string") return error;
  if (typeof error.detail === "string") return error.detail;
  try {
    return JSON.stringify(error.detail || error);
  } catch {
    return "Request failed";
  }
}

function getDiffSegStyle(type) {
  if (type === "added") {
    return { bg: "#e6ffed", color: "#22863a", prefix: "+ " };
  }
  if (type === "removed") {
    return { bg: "#ffeef0", color: "#b31d28", prefix: "- " };
  }
  return { bg: "transparent", color: "inherit", prefix: "  " };
}

function getDirectionSymbol(direction) {
  if (direction === "higher_is_better") return "↑";
  if (direction === "lower_is_better") return "↓";
  return "·";
}

function getImprovedChipColor(improved) {
  if (improved === true) return "success";
  if (improved === false) return "error";
  return "default";
}

function getDeltaArrow(delta) {
  if (delta == null) return "·";
  if (delta > 0) return "↑";
  if (delta < 0) return "↓";
  return "→";
}

function DiffView({ diff }) {
  if (!diff || !diff.length) {
    return (
      <Typography variant="body2" color="text.secondary" data-testid="diff-empty">
        No differences yet. Add criteria and click Run optimization.
      </Typography>
    );
  }
  return (
    <Box
      data-testid="diff-view"
      sx={{
        fontFamily: "monospace",
        fontSize: "0.82rem",
        whiteSpace: "pre-wrap",
        bgcolor: "grey.50",
        p: 1.5,
        borderRadius: 1,
        border: "1px solid",
        borderColor: "divider",
        maxHeight: 360,
        overflow: "auto",
      }}
    >
      {diff.map((seg, idx) => {
        const { bg, color, prefix } = getDiffSegStyle(seg.type);
        const segKey = `${seg.type}-${seg.text.slice(0, 32)}`;
        return (
          <Box
            key={segKey}
            data-testid={`diff-seg-${idx}`}
            data-diff-type={seg.type}
            sx={{ bgcolor: bg, color, px: 0.5 }}
          >
            {seg.text
              .split("\n")
              .map((line, li) => `${prefix}${line}`)
              .join("\n")}
          </Box>
        );
      })}
    </Box>
  );
}

// ADR-028 Phase 3 iter 90 — surface the per-metric best-version rollup +
// MLflow-style runs timeline inside the Optimization history dialog.
// Reads GET /agent-definitions/{id}/best-versions and /optimization-runs.
function BestVersionsBlock({ data, loading }) {
  if (loading) {
    return (
      <Box sx={{ mb: 2 }} data-testid="best-versions-loading">
        <CircularProgress size={16} />
      </Box>
    );
  }
  if (!data) return null;
  const entries = Object.entries(data.best_by_metric || {});
  if (!entries.length) return null;
  return (
    <Paper
      variant="outlined"
      sx={{ p: 1.5, mb: 2 }}
      data-testid="best-versions-block"
    >
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Typography variant="subtitle2">Best version per metric</Typography>
        <Typography variant="caption" color="text.secondary">
          {data.metrics_where_current_is_best ?? 0} / {data.total_metrics ?? 0}{" "}
          metrics peak at v{data.current_version ?? "?"} (current)
        </Typography>
      </Stack>
      <Stack direction="row" spacing={1} flexWrap="wrap">
        {entries.map(([metric, info]) => {
          const isCurrent = info.current_is_best;
          const dirSymbol = getDirectionSymbol(info.direction);
          return (
            <Chip
              key={metric}
              size="small"
              data-testid={`best-version-chip-${metric}`}
              color={isCurrent ? "success" : "default"}
              variant={isCurrent ? "filled" : "outlined"}
              label={`${metric} ${dirSymbol} v${info.version}`}
              title={
                info.direction === "unknown"
                  ? "direction unknown"
                  : `${info.direction}: ${info.value ?? "–"}`
              }
            />
          );
        })}
      </Stack>
    </Paper>
  );
}

// ADR-028 Phase 3 iter 91 — surface side-by-side version compare inside the
// Optimization history dialog. Reads GET /agent-definitions/{id}/versions/compare?a=X&b=Y.
function CompareBlock({ data, loading, onClear }) {
  if (loading) {
    return (
      <Box sx={{ mb: 2 }} data-testid="compare-loading">
        <CircularProgress size={16} />
      </Box>
    );
  }
  if (!data) return null;
  const metricDeltas = Object.entries(data.metric_deltas || {});
  const fs = data.few_shot_diff || {};
  return (
    <Paper variant="outlined" sx={{ p: 1.5, mb: 2 }} data-testid="compare-block">
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="subtitle2" data-testid="compare-heading">
            v{data.version_a} vs v{data.version_b}
          </Typography>
          {data.identical ? (
            <Chip
              size="small"
              color="success"
              variant="outlined"
              label="identical"
              data-testid="compare-identical"
            />
          ) : null}
          {data.source_a || data.source_b ? (
            <Typography variant="caption" color="text.secondary">
              {data.source_a || "initial"} → {data.source_b || "initial"}
            </Typography>
          ) : null}
        </Stack>
        <Button size="small" onClick={onClear} data-testid="compare-clear-btn">
          Clear
        </Button>
      </Stack>
      {metricDeltas.length ? (
        <Stack
          direction="row"
          spacing={1}
          flexWrap="wrap"
          sx={{ mb: 1 }}
          data-testid="compare-metric-deltas"
        >
          {metricDeltas.map(([name, info]) => {
            const improved = info.improved;
            const color = getImprovedChipColor(improved);
            const arrow = getDeltaArrow(info.delta);
            const deltaText =
              info.delta == null ? "–" : info.delta.toFixed(3);
            return (
              <Chip
                key={name}
                size="small"
                variant="outlined"
                color={color}
                label={`${name} ${arrow} ${deltaText}`}
                data-testid={`compare-metric-${name}`}
                title={`a=${info.a ?? "–"} b=${info.b ?? "–"}`}
              />
            );
          })}
        </Stack>
      ) : null}
      {fs.count_a != null || fs.count_b != null ? (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: "block", mb: 1 }}
          data-testid="compare-fewshot-summary"
        >
          few-shots: {fs.count_a ?? 0} → {fs.count_b ?? 0} (
          {(fs.added || []).length} added · {(fs.removed || []).length} removed ·{" "}
          {(fs.shared || []).length} shared)
        </Typography>
      ) : null}
      <DiffView diff={data.prompt_diff} />
    </Paper>
  );
}

function RunsTimelineBlock({ data, loading }) {
  if (loading) {
    return (
      <Box sx={{ mb: 2 }} data-testid="runs-timeline-loading">
        <CircularProgress size={16} />
      </Box>
    );
  }
  if (!data || !data.runs?.length) return null;
  const runs = data.runs.slice(-10).reverse(); // most recent first, cap 10
  return (
    <Paper
      variant="outlined"
      sx={{ p: 1.5, mb: 2 }}
      data-testid="runs-timeline-block"
    >
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Typography variant="subtitle2">Recent optimization runs</Typography>
        <Typography variant="caption" color="text.secondary">
          {data.total_runs ?? runs.length} total · showing last{" "}
          {Math.min(10, runs.length)}
        </Typography>
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Version</TableCell>
              <TableCell>Source</TableCell>
              <TableCell>Run ID</TableCell>
              <TableCell>Started</TableCell>
              <TableCell>Metrics</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {runs.map((run) => {
              const meta = run.run_metadata || {};
              const metricCount = meta.metrics
                ? Object.keys(meta.metrics).length
                : 0;
              return (
                <TableRow
                  key={run.run_id || `run-v${run.version}`}
                  data-testid={`run-row-${run.version}`}
                >
                  <TableCell>
                    <Chip size="small" label={`v${run.version}`} />
                  </TableCell>
                  <TableCell>
                    <Typography variant="caption">
                      {run.source || meta.source || "–"}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Typography
                      variant="caption"
                      sx={{ fontFamily: "monospace" }}
                    >
                      {meta.run_id || "–"}
                    </Typography>
                  </TableCell>
                  <TableCell>
                    <Typography variant="caption" color="text.secondary">
                      {meta.started_at || run.created_at || "–"}
                    </Typography>
                  </TableCell>
                  <TableCell>{metricCount}</TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}

export default function AgentOptimizerPanel() {
  usePageTitle("Prompt Optimizer");
  const dispatch = useDispatch();
  const {
    definitions,
    activeDefinitionId,
    optimizationResult,
    history,
    optimizationRuns,
    bestVersions,
    comparisonResult,
    runsLoading,
    bestLoading,
    comparing,
    optimizing,
    error,
  } = useSelector((s) => s.promptOptimization);

  const [criteria, setCriteria] = useState([{ ...EMPTY_CRITERION }]);
  const [historyOpen, setHistoryOpen] = useState(false);

  useEffect(() => {
    dispatch(fetchAgentDefinitions());
  }, [dispatch]);

  const activeDefinition = useMemo(() => {
    if (!activeDefinitionId) return null;
    return definitions.find(
      (d) => String(d._id) === String(activeDefinitionId)
    );
  }, [definitions, activeDefinitionId]);

  const canOptimize =
    activeDefinitionId &&
    criteria.length > 0 &&
    criteria.every(
      (c) => c.category.trim().length > 0 && c.description.trim().length > 0
    );

  const handleCriterionChange = (idx, field, value) => {
    setCriteria((prev) =>
      prev.map((c, i) => (i === idx ? { ...c, [field]: value } : c))
    );
  };

  const handleRemoveCriterion = (idx) => {
    setCriteria((prev) =>
      prev.length <= 1 ? prev : prev.filter((_, i) => i !== idx)
    );
  };

  const handleAddCriterion = () => {
    setCriteria((prev) => [...prev, { ...EMPTY_CRITERION }]);
  };

  const handleSelect = (id) => {
    dispatch(selectDefinition(id));
  };

  const handleOptimize = () => {
    if (!canOptimize) return;
    dispatch(
      optimizeAgentDefinition({
        definitionId: activeDefinitionId,
        criteria: criteria.map((c) => ({
          category: c.category.trim(),
          description: c.description.trim(),
          severity: c.severity,
        })),
      })
    );
  };

  const handleOpenHistory = () => {
    if (!activeDefinitionId) return;
    dispatch(fetchOptimizationHistory(activeDefinitionId));
    dispatch(fetchOptimizationRuns(activeDefinitionId));
    dispatch(fetchBestVersions(activeDefinitionId));
    setHistoryOpen(true);
  };

  const handleRevert = (version) => {
    if (!activeDefinitionId) return;
    dispatch(
      revertAgentDefinition({
        definitionId: activeDefinitionId,
        targetVersion: version,
      })
    );
    setHistoryOpen(false);
  };

  const handleCompareToCurrent = (version) => {
    if (!activeDefinitionId) return;
    const currentVersion = history?.current_version ?? activeDefinition?.version;
    if (!currentVersion) return;
    dispatch(
      compareAgentVersions({
        definitionId: activeDefinitionId,
        versionA: version,
        versionB: currentVersion,
      })
    );
  };

  return (
    <Box data-testid="agent-optimizer-panel" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" justifyContent="space-between" mb={2}>
        <Box>
          <Typography variant="h5" fontWeight={600}>
            Agent Prompt Optimizer
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Refine system prompts against evaluation feedback. Each
            optimization is versioned and reversible.
          </Typography>
        </Box>
        <Tooltip title="Refresh agent definitions">
          <IconButton
            data-testid="optimizer-refresh-btn"
            onClick={() => dispatch(fetchAgentDefinitions())}
          >
            <RefreshIcon />
          </IconButton>
        </Tooltip>
      </Stack>

      {error ? (
        <Alert severity="error" sx={{ mb: 2 }} data-testid="optimizer-error">
          {formatOptimizerError(error)}
        </Alert>
      ) : null}

      <Paper variant="outlined" sx={{ mb: 2 }}>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Agent Definition</TableCell>
                <TableCell>Version</TableCell>
                <TableCell>Last Optimization</TableCell>
                <TableCell align="right">Action</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {definitions.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={4}>
                    <Typography
                      variant="body2"
                      color="text.secondary"
                      data-testid="optimizer-empty"
                    >
                      No agent definitions yet. Create one in the simulation
                      dashboard first.
                    </Typography>
                  </TableCell>
                </TableRow>
              ) : (
                definitions.map((d) => {
                  const id = String(d._id);
                  const active = id === String(activeDefinitionId);
                  return (
                    <TableRow
                      key={id}
                      data-testid={`definition-row-${id}`}
                      selected={active}
                      hover
                      onClick={() => handleSelect(id)}
                      sx={{ cursor: "pointer" }}
                    >
                      <TableCell>{d.name || "Untitled"}</TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          label={`v${d.version || 1}`}
                          data-testid={`definition-version-${id}`}
                        />
                      </TableCell>
                      <TableCell>
                        {d.last_optimization_source ? (
                          <Chip
                            size="small"
                            variant="outlined"
                            label={d.last_optimization_source}
                          />
                        ) : (
                          <Typography variant="caption" color="text.secondary">
                            never
                          </Typography>
                        )}
                      </TableCell>
                      <TableCell align="right">
                        <Button
                          size="small"
                          startIcon={<AutoFixHighIcon fontSize="small" />}
                          onClick={(e) => {
                            e.stopPropagation();
                            handleSelect(id);
                          }}
                          data-testid={`definition-select-${id}`}
                        >
                          Select
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })
              )}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      {activeDefinition ? (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack
            direction="row"
            alignItems="center"
            justifyContent="space-between"
            mb={1}
          >
            <Typography variant="h6" data-testid="active-definition-name">
              {activeDefinition.name}{" "}
              <Chip
                size="small"
                label={`v${activeDefinition.version || 1}`}
                sx={{ ml: 1 }}
              />
            </Typography>
            <Stack direction="row" spacing={1}>
              <Button
                size="small"
                startIcon={<HistoryIcon />}
                onClick={handleOpenHistory}
                data-testid="optimizer-history-btn"
              >
                History
              </Button>
            </Stack>
          </Stack>

          <Typography variant="subtitle2" sx={{ mt: 1 }}>
            Current system prompt
          </Typography>
          <Paper
            variant="outlined"
            sx={{
              p: 1.5,
              fontFamily: "monospace",
              fontSize: "0.82rem",
              whiteSpace: "pre-wrap",
              maxHeight: 200,
              overflow: "auto",
              bgcolor: "grey.50",
            }}
            data-testid="active-prompt"
          >
            {activeDefinition.system_prompt || "(empty)"}
          </Paper>

          <Divider sx={{ my: 2 }} />

          <Typography variant="subtitle2">Optimization criteria</Typography>
          <Typography variant="caption" color="text.secondary">
            Describe violations or regressions the optimizer should address.
          </Typography>
          <Stack spacing={1} sx={{ mt: 1 }}>
            {criteria.map((c, i) => (
              <Stack
                key={`criterion-row-${i}`}
                direction="row"
                spacing={1}
                alignItems="center"
                data-testid={`criterion-${i}`}
              >
                <FormControl size="small" sx={{ width: 200 }}>
                  <InputLabel id={`criterion-${i}-category-label`}>
                    Category
                  </InputLabel>
                  <Select
                    labelId={`criterion-${i}-category-label`}
                    label="Category"
                    value={c.category}
                    displayEmpty
                    onChange={(e) =>
                      handleCriterionChange(i, "category", e.target.value)
                    }
                    inputProps={{ "data-testid": `criterion-${i}-category` }}
                    data-testid={`criterion-${i}-category-select`}
                  >
                    <MenuItem value="">
                      <em>Select category</em>
                    </MenuItem>
                    {CATEGORY_OPTIONS.map((opt) => (
                      <MenuItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
                <TextField
                  size="small"
                  label="Description"
                  value={c.description}
                  onChange={(e) =>
                    handleCriterionChange(i, "description", e.target.value)
                  }
                  inputProps={{ "data-testid": `criterion-${i}-description` }}
                  sx={{ flex: 1 }}
                />
                <Select
                  size="small"
                  value={c.severity}
                  onChange={(e) =>
                    handleCriterionChange(i, "severity", e.target.value)
                  }
                  data-testid={`criterion-${i}-severity`}
                  sx={{ width: 130 }}
                >
                  {SEVERITY_OPTIONS.map((s) => (
                    <MenuItem key={s} value={s}>
                      <Chip
                        size="small"
                        label={s}
                        color={SEVERITY_COLORS[s] || "default"}
                      />
                    </MenuItem>
                  ))}
                </Select>
                <IconButton
                  size="small"
                  onClick={() => handleRemoveCriterion(i)}
                  disabled={criteria.length <= 1}
                  data-testid={`criterion-${i}-remove`}
                >
                  <DeleteIcon fontSize="small" />
                </IconButton>
              </Stack>
            ))}
          </Stack>
          <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
            <Button
              size="small"
              startIcon={<AddIcon />}
              onClick={handleAddCriterion}
              data-testid="add-criterion-btn"
            >
              Add criterion
            </Button>
            <Button
              variant="contained"
              size="small"
              startIcon={
                optimizing ? (
                  <CircularProgress size={14} color="inherit" />
                ) : (
                  <AutoFixHighIcon />
                )
              }
              onClick={handleOptimize}
              disabled={!canOptimize || optimizing}
              data-testid="optimize-btn"
            >
              Run optimization
            </Button>
          </Stack>

          {optimizationResult ? (
            <Box sx={{ mt: 2 }} data-testid="optimizer-result">
              <Stack direction="row" spacing={1} alignItems="center">
                <Typography variant="subtitle2">
                  Result — v{optimizationResult.version}
                </Typography>
                <Chip
                  size="small"
                  label={optimizationResult.strategy}
                  data-testid="optimizer-result-strategy"
                />
                <Typography variant="caption" color="text.secondary">
                  addressed:{" "}
                  {(optimizationResult.addressed_violations || []).join(", ") ||
                    "(none)"}
                </Typography>
              </Stack>
              <Box sx={{ mt: 1 }}>
                <DiffView diff={optimizationResult.diff} />
              </Box>
              <Button
                size="small"
                sx={{ mt: 1 }}
                onClick={() => dispatch(clearOptimizationResult())}
                data-testid="optimizer-clear-btn"
              >
                Clear result
              </Button>
            </Box>
          ) : null}
        </Paper>
      ) : null}

      <Dialog
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>Optimization history</DialogTitle>
        <DialogContent dividers>
          <BestVersionsBlock data={bestVersions} loading={bestLoading} />
          <RunsTimelineBlock data={optimizationRuns} loading={runsLoading} />
          <CompareBlock
            data={comparisonResult}
            loading={comparing}
            onClear={() => dispatch(clearComparisonResult())}
          />
          {(() => {
            if (!history) {
              return <CircularProgress size={24} />;
            }
            if (!history.history?.length) {
              return (
                <Alert severity="info" data-testid="history-empty">
                  No optimization history yet.
                </Alert>
              );
            }
            return (
            <Stack spacing={1} data-testid="history-list">
              {history.history.map((h) => (
                <Paper
                  key={h.version}
                  variant="outlined"
                  sx={{ p: 1.5 }}
                  data-testid={`history-row-${h.version}`}
                >
                  <Stack
                    direction="row"
                    spacing={1}
                    alignItems="center"
                    justifyContent="space-between"
                  >
                    <Stack direction="row" spacing={1} alignItems="center">
                      <Chip size="small" label={`v${h.version}`} />
                      <Chip
                        size="small"
                        variant="outlined"
                        label={h.optimization_source || "initial"}
                      />
                      <Typography variant="caption" color="text.secondary">
                        {h.created_at}
                      </Typography>
                    </Stack>
                    <Stack direction="row" spacing={1}>
                      {history?.current_version != null &&
                      h.version !== history.current_version ? (
                        <Button
                          size="small"
                          startIcon={<CompareArrowsIcon fontSize="small" />}
                          onClick={() => handleCompareToCurrent(h.version)}
                          data-testid={`history-compare-${h.version}`}
                        >
                          Compare
                        </Button>
                      ) : null}
                      <Button
                        size="small"
                        startIcon={<RestoreIcon fontSize="small" />}
                        onClick={() => handleRevert(h.version)}
                        data-testid={`history-revert-${h.version}`}
                      >
                        Revert
                      </Button>
                    </Stack>
                  </Stack>
                  <Box
                    sx={{
                      fontFamily: "monospace",
                      fontSize: "0.78rem",
                      whiteSpace: "pre-wrap",
                      bgcolor: "grey.50",
                      mt: 1,
                      p: 1,
                      borderRadius: 1,
                      maxHeight: 160,
                      overflow: "auto",
                    }}
                  >
                    {h.system_prompt}
                  </Box>
                </Paper>
              ))}
            </Stack>
            );
          })()}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setHistoryOpen(false)}>Close</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

DiffView.propTypes = {
  diff: PropTypes.array,
};

BestVersionsBlock.propTypes = {
  data: PropTypes.object,
  loading: PropTypes.bool,
};

CompareBlock.propTypes = {
  data: PropTypes.object,
  loading: PropTypes.bool,
  onClear: PropTypes.func,
};

RunsTimelineBlock.propTypes = {
  data: PropTypes.object,
  loading: PropTypes.bool,
};
