import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  MenuItem,
  Paper,
  Select,
  Stack,
  Switch,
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
import RefreshIcon from "@mui/icons-material/Refresh";
import DeleteIcon from "@mui/icons-material/Delete";
import AddIcon from "@mui/icons-material/Add";
import {
  listRegressionWatches,
  listRegressionComparisons,
  fetchRegressionComparisonsSummary,
  deleteRegressionWatch,
  configureRegressionWatch,
  fetchBaselines,
  fetchRegressionRuns,
} from "../../Redux/Slice/SimulationSlice";
import { driftCheckSummary } from "../Simulation/simulationHelpers";

// ADR-028 Phase 1/3: surface /simulation/regression-comparisons/* (iter 78
// backend) inside the Observability Drift tab. Iter 89 added the CREATE
// dialog + graduated watches CRUD to the v1 automation contract.

function formatPct(v) {
  if (v === null || v === undefined) return "–";
  return `${(v * 100).toFixed(1)}%`;
}

function formatDate(iso) {
  if (!iso) return "–";
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export function watchSourceLabel(watch = {}) {
  if (watch.source_type === "dialog_run" || (!watch.suite_id && (watch.agent_name || watch.run_id))) {
    return watch.agent_name || "Dialog simulation";
  }
  if (watch.suite_id) return watch.suite_name || watch.suite_id;
  return "–";
}

export function simulationBaselineOptionLabel(baseline = {}) {
  const name =
    baseline.description ||
    baseline.model_version ||
    baseline.agent_name ||
    baseline.suite_name ||
    "Preferred baseline";
  if (baseline.source_type === "dialog_run") {
    return `${name} · Dialog · ${baseline.agent_name || baseline.run_id || baseline._id}`;
  }
  return `${name} · Suite · ${baseline.suite_name || baseline.suite_id || baseline._id}`;
}

export function mergeRecentComparisons(watchComparisons = [], simulationRuns = []) {
  const fromWatches = (watchComparisons || []).map((c) => ({
    ...c,
    origin: c.origin || "watch",
  }));
  const fromSim = (simulationRuns || []).map((run) => {
    const summary = driftCheckSummary(run);
    return {
      comparison_id: `sim-run-${run._id}`,
      watch_id: run.baseline_id,
      watch_name: "Simulation drift check",
      suite_id: run.suite_id,
      source_type: run.source_type || (!run.suite_id ? "dialog_run" : "suite"),
      agent_name: run.agent_name,
      run_label: run.dialog_run_id || run.agent_name || run._id,
      overall_pass: !summary.driftDetected,
      regressions_count: summary.driftedCount,
      missing_count: 0,
      created_at: run.run_at,
      origin: "simulation",
    };
  });
  const seen = new Set();
  const merged = [];
  for (const row of [...fromWatches, ...fromSim]) {
    const id = row.comparison_id || row._id;
    if (!id || seen.has(String(id))) continue;
    seen.add(String(id));
    merged.push(row);
  }
  merged.sort((a, b) =>
    String(b.created_at || "").localeCompare(String(a.created_at || ""))
  );
  return merged;
}

export function observabilityComparisonSummary(rows, fallback) {
  if (!rows?.length) return fallback;
  const passes = rows.filter((r) => r.overall_pass).length;
  const failures = rows.length - passes;
  const regressions = rows.reduce(
    (sum, r) => sum + (Number(r.regressions_count) || 0),
    0
  );
  return {
    totals: {
      comparisons: rows.length,
      passes,
      failures,
      regressions,
    },
    pass_rate: rows.length ? passes / rows.length : null,
  };
}

function SummaryStrip({ summary, loading }) {
  const totals = summary?.totals || {};
  return (
    <Stack
      direction="row"
      spacing={2}
      flexWrap="wrap"
      sx={{ mb: 1 }}
      data-testid="regression-summary-strip"
    >
      {loading && <CircularProgress size={16} />}
      <Typography variant="body2">
        Comparisons: <strong>{totals.comparisons ?? 0}</strong>
      </Typography>
      <Typography variant="body2">
        Passed:{" "}
        <Chip
          size="small"
          color="success"
          label={totals.passes ?? 0}
          data-testid="regression-summary-passes"
        />
      </Typography>
      <Typography variant="body2">
        Failed:{" "}
        <Chip
          size="small"
          color={totals.failures > 0 ? "error" : "default"}
          label={totals.failures ?? 0}
          data-testid="regression-summary-failures"
        />
      </Typography>
      <Typography variant="body2">
        Regressions: <strong>{totals.regressions ?? 0}</strong>
      </Typography>
      <Typography variant="body2">
        Pass rate: <strong>{formatPct(summary?.pass_rate)}</strong>
      </Typography>
    </Stack>
  );
}

function WatchesTable({ watches, loading, onDelete, onRefresh, onCreate }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }} data-testid="regression-watches-panel">
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Box>
          <Typography variant="subtitle1">Regression Watches</Typography>
          <Typography variant="caption" color="text.secondary">
            Rules that automatically compare new runs against a captured
            baseline. Click <strong>New Watch</strong> to create one.
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} alignItems="center">
          <Button
            size="small"
            variant="contained"
            startIcon={<AddIcon />}
            onClick={onCreate}
            data-testid="watch-create-btn"
          >
            New Watch
          </Button>
          <Tooltip title="Reload watches">
            <IconButton onClick={onRefresh} data-testid="watches-refresh-btn">
              {loading ? <CircularProgress size={16} /> : <RefreshIcon />}
            </IconButton>
          </Tooltip>
        </Stack>
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Source</TableCell>
              <TableCell>Baseline</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Updated</TableCell>
              <TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {(!watches || watches.length === 0) && (
              <TableRow>
                <TableCell colSpan={6} align="center">
                  <Typography variant="body2" color="text.secondary">
                    No regression watches configured. Click{" "}
                    <strong>New Watch</strong> to create one.
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {(watches || []).map((w) => (
              <TableRow
                key={w.watch_id}
                data-testid={`watch-row-${w.watch_id}`}
              >
                <TableCell>{w.name}</TableCell>
                <TableCell>
                  <Typography variant="caption">{watchSourceLabel(w)}</Typography>
                </TableCell>
                <TableCell>
                  <Typography variant="caption">
                    {w.baseline_name || w.baseline_id || "–"}
                  </Typography>
                </TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={w.status || "active"}
                    color={w.status === "paused" ? "default" : "success"}
                  />
                </TableCell>
                <TableCell>{formatDate(w.updated_at || w.created_at)}</TableCell>
                <TableCell>
                  <IconButton
                    size="small"
                    onClick={() => onDelete(w.watch_id)}
                    data-testid={`watch-delete-${w.watch_id}`}
                    aria-label="delete watch"
                  >
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}

function ComparisonsTable({ comparisons, loading }) {
  return (
    <Paper
      variant="outlined"
      sx={{ p: 2, mb: 2 }}
      data-testid="regression-comparisons-panel"
    >
      <Box sx={{ mb: 1 }}>
        <Typography variant="subtitle1">Recent Comparisons</Typography>
        <Typography variant="caption" color="text.secondary">
          Most recent runs against the baselines tracked above.
        </Typography>
      </Box>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Run</TableCell>
              <TableCell>Watch</TableCell>
              <TableCell>Source</TableCell>
              <TableCell>Result</TableCell>
              <TableCell>Regressions</TableCell>
              <TableCell>Missing</TableCell>
              <TableCell>Created</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {loading && (
              <TableRow>
                <TableCell colSpan={7} align="center">
                  <CircularProgress size={20} />
                </TableCell>
              </TableRow>
            )}
            {!loading && (!comparisons || comparisons.length === 0) && (
              <TableRow>
                <TableCell colSpan={7} align="center">
                  <Typography variant="body2" color="text.secondary">
                    No regression comparisons yet. Capture a preferred baseline
                    in Simulation and run a drift check, or trigger a watch via{" "}
                    <code>POST /simulation/regression-comparisons/run</code>.
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {!loading &&
              (comparisons || []).slice(0, 20).map((c) => {
                const cid = c.comparison_id || c._id;
                return (
                  <TableRow
                    key={cid}
                    data-testid={`comparison-row-${cid}`}
                  >
                    <TableCell>
                      <Typography variant="caption">
                        {c.run_label || cid}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption">
                        {c.watch_name || c.watch_id || "–"}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption">
                        {watchSourceLabel(c)}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={
                          c.origin === "simulation"
                            ? c.overall_pass
                              ? "stable"
                              : "drift"
                            : c.overall_pass
                              ? "pass"
                              : "fail"
                        }
                        color={c.overall_pass ? "success" : "error"}
                        data-testid={`comparison-result-${cid}`}
                      />
                    </TableCell>
                    <TableCell>{c.regressions_count ?? 0}</TableCell>
                    <TableCell>{c.missing_count ?? 0}</TableCell>
                    <TableCell>{formatDate(c.created_at)}</TableCell>
                  </TableRow>
                );
              })}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}

function WatchDialog({ open, onClose, onSave, saving, simulationBaselines }) {
  const [name, setName] = useState("");
  const [baselineId, setBaselineId] = useState("");
  const [suiteId, setSuiteId] = useState("");
  const [defaultTolerance, setDefaultTolerance] = useState("0.05");
  const [defaultDirection, setDefaultDirection] = useState("higher_is_better");
  const [status, setStatus] = useState("active");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("");

  const reset = () => {
    setName("");
    setBaselineId("");
    setSuiteId("");
    setDefaultTolerance("0.05");
    setDefaultDirection("higher_is_better");
    setStatus("active");
    setDescription("");
    setTags("");
  };

  const handleClose = () => {
    reset();
    onClose();
  };

  const disabled = !name.trim() || !baselineId.trim();

  const handleSubmit = () => {
    const tol = parseFloat(defaultTolerance);
    const payload = {
      name: name.trim(),
      baseline_id: baselineId.trim(),
      status,
      default_direction: defaultDirection,
    };
    if (suiteId.trim()) payload.suite_id = suiteId.trim();
    if (!Number.isNaN(tol)) payload.default_tolerance = tol;
    if (description.trim()) payload.description = description.trim();
    const tagList = tags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    if (tagList.length) payload.tags = tagList;
    onSave(payload);
    reset();
  };

  return (
    <Dialog
      open={open}
      onClose={handleClose}
      maxWidth="sm"
      fullWidth
      data-testid="watch-form"
    >
      <DialogTitle>New regression watch</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }}>
          <TextField
            label="Name"
            required
            fullWidth
            size="small"
            value={name}
            onChange={(e) => setName(e.target.value)}
            inputProps={{ "data-testid": "watch-name-input" }}
          />
          <TextField
            select
            label="Simulation preferred baseline"
            fullWidth
            size="small"
            value={
              (simulationBaselines || []).some((b) => b._id === baselineId)
                ? baselineId
                : ""
            }
            onChange={(e) => {
              const next = e.target.value;
              setBaselineId(next);
              const selected = (simulationBaselines || []).find((b) => b._id === next);
              if (selected?.suite_id) setSuiteId(selected.suite_id);
              if (selected?.source_type === "dialog_run") setSuiteId("");
            }}
            helperText="Baselines captured under Evaluation → Simulation. Dialog runs do not need a suite id."
            SelectProps={{ native: false }}
            inputProps={{ "data-testid": "watch-sim-baseline-select" }}
          >
            <MenuItem value="">
              <em>Select a captured baseline…</em>
            </MenuItem>
            {(simulationBaselines || []).map((b) => (
              <MenuItem key={b._id} value={b._id}>
                {simulationBaselineOptionLabel(b)}
              </MenuItem>
            ))}
          </TextField>
          <TextField
            label="Baseline ID"
            required
            fullWidth
            size="small"
            value={baselineId}
            onChange={(e) => setBaselineId(e.target.value)}
            helperText="Or paste a baseline id from Simulation / regression-baselines."
            inputProps={{ "data-testid": "watch-baseline-input" }}
          />
          <TextField
            label="Suite ID (optional)"
            fullWidth
            size="small"
            value={suiteId}
            onChange={(e) => setSuiteId(e.target.value)}
            inputProps={{ "data-testid": "watch-suite-input" }}
          />
          <Stack direction="row" spacing={2}>
            <TextField
              label="Default tolerance"
              type="number"
              size="small"
              value={defaultTolerance}
              onChange={(e) => setDefaultTolerance(e.target.value)}
              inputProps={{
                step: "0.01",
                min: "0",
                "data-testid": "watch-tolerance-input",
              }}
              sx={{ flex: 1 }}
            />
            <Box sx={{ flex: 1 }}>
              <Typography variant="caption" color="text.secondary">
                Direction
              </Typography>
              <Select
                fullWidth
                size="small"
                value={defaultDirection}
                onChange={(e) => setDefaultDirection(e.target.value)}
                inputProps={{ "data-testid": "watch-direction-select" }}
              >
                <MenuItem value="higher_is_better">higher is better</MenuItem>
                <MenuItem value="lower_is_better">lower is better</MenuItem>
              </Select>
            </Box>
          </Stack>
          <Stack direction="row" spacing={2} alignItems="center">
            <Typography variant="body2">Active</Typography>
            <Switch
              checked={status === "active"}
              onChange={(e) =>
                setStatus(e.target.checked ? "active" : "paused")
              }
              data-testid="watch-active-toggle"
            />
            <Typography variant="caption" color="text.secondary">
              Paused watches stay configured but skip automatic comparisons.
            </Typography>
          </Stack>
          <TextField
            label="Tags (comma-separated)"
            fullWidth
            size="small"
            value={tags}
            onChange={(e) => setTags(e.target.value)}
            placeholder="nightly, billing-team"
            inputProps={{ "data-testid": "watch-tags-input" }}
          />
          <TextField
            label="Description (optional)"
            fullWidth
            size="small"
            multiline
            minRows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            inputProps={{ "data-testid": "watch-description-input" }}
          />
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose}>Cancel</Button>
        <Button
          onClick={handleSubmit}
          disabled={disabled || saving}
          variant="contained"
          data-testid="watch-submit-btn"
        >
          {saving ? "Saving..." : "Save Watch"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export default function RegressionWatches() {
  const dispatch = useDispatch();
  const {
    regressionWatches,
    regressionWatchesLoading,
    watchSaving,
    regressionComparisons,
    regressionComparisonsLoading,
    regressionComparisonsSummary,
    regressionSummaryLoading,
    baselines = [],
    runs = [],
  } = useSelector((state) => state.simulation);
  const [dialogOpen, setDialogOpen] = useState(false);

  useEffect(() => {
    dispatch(listRegressionWatches());
    dispatch(listRegressionComparisons({ limit: 20 }));
    dispatch(fetchRegressionComparisonsSummary());
    dispatch(fetchBaselines());
    dispatch(fetchRegressionRuns({}));
  }, [dispatch]);

  const recentComparisons = mergeRecentComparisons(regressionComparisons, runs);

  const handleRefreshWatches = () => {
    dispatch(listRegressionWatches());
  };

  const handleDeleteWatch = (watchId) => {
    dispatch(deleteRegressionWatch(watchId));
  };

  const handleCreateWatch = (payload) => {
    dispatch(configureRegressionWatch(payload)).then((action) => {
      if (action?.meta?.requestStatus === "fulfilled") {
        setDialogOpen(false);
      }
    });
  };

  return (
    <Box sx={{ mt: 2 }} data-testid="regression-watches-section">
      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="h6" sx={{ mb: 0.5 }}>
          Regression Watches
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          Automated regression gates (ADR-015 iter 78). Each watch compares a
          new run against a captured baseline and flags regressions.
        </Typography>
        <SummaryStrip
          summary={observabilityComparisonSummary(
            recentComparisons,
            regressionComparisonsSummary
          )}
          loading={regressionSummaryLoading}
        />
      </Paper>
      <WatchesTable
        watches={regressionWatches}
        loading={regressionWatchesLoading}
        onDelete={handleDeleteWatch}
        onRefresh={handleRefreshWatches}
        onCreate={() => setDialogOpen(true)}
      />
      <ComparisonsTable
        comparisons={recentComparisons}
        loading={regressionComparisonsLoading}
      />
      <WatchDialog
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        onSave={handleCreateWatch}
        saving={watchSaving}
        simulationBaselines={baselines}
      />
    </Box>
  );
}
