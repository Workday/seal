import React from "react";
import {
  Box,
  Typography,
  Button,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Chip,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  CircularProgress,
  IconButton,
  Tooltip,
} from "@mui/material";
import VisibilityIcon from "@mui/icons-material/Visibility";
import {
  PieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip as RTooltip,
  Legend,
} from "recharts";
import FormControl from "@mui/material/FormControl";
import InputLabel from "@mui/material/InputLabel";
import Select from "@mui/material/Select";
import MenuItem from "@mui/material/MenuItem";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import {
  scoreLabel,
  scoreChipColor,
  scoreRowBackground,
  effectiveDriftStatus,
  summarizePreferenceDrift,
  driftDeltaColor,
  driftStatusLabel,
  driftStatusChipColor,
  formatSignedDelta,
} from "./simulationHelpers";

const DONUT_COLORS = ["#4caf50", "#f44336", "#ff9800"];

function buildChallengeLevelBarData(results) {
  const byLevel = {};
  results.forEach((r) => {
    const lvl = r.challenge_level ?? "?";
    if (!byLevel[lvl]) byLevel[lvl] = { level: String(lvl), total: 0, passed: 0 };
    byLevel[lvl].total++;
    if (r.score === 1) byLevel[lvl].passed++;
  });
  return Object.values(byLevel)
    .map((d) => ({
      ...d,
      pass_rate: d.total > 0 ? +(d.passed / d.total).toFixed(2) : 0,
    }))
    .sort((a, b) => (parseInt(a.level, 10) || 0) - (parseInt(b.level, 10) || 0));
}

function SimulationResultsCharts({ summary, results }) {
  if (!summary) return null;

  const pieData = [
    {
      name: "Pass",
      value: summary.total - (summary.failed || 0) - (summary.inconclusive || 0),
    },
    { name: "Fail", value: summary.failed || 0 },
    { name: "Inconclusive", value: summary.inconclusive || 0 },
  ].filter((d) => d.value > 0);

  const barData = results?.length > 0 ? buildChallengeLevelBarData(results) : [];

  return (
    <Box display="flex" gap={3} mb={2} flexWrap="wrap" alignItems="center">
      <Box sx={{ width: 140, height: 140 }}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={pieData}
              cx="50%"
              cy="50%"
              innerRadius={30}
              outerRadius={55}
              dataKey="value"
              paddingAngle={2}
            >
              {DONUT_COLORS.map((color) => (
                <Cell key={color} fill={color} />
              ))}
            </Pie>
            <RTooltip />
            <Legend iconSize={8} wrapperStyle={{ fontSize: 11 }} />
          </PieChart>
        </ResponsiveContainer>
      </Box>
      {barData.length > 0 && (
        <Box sx={{ width: 320, height: 140 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={barData} margin={{ top: 5, right: 10, left: 0, bottom: 5 }}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis
                dataKey="level"
                tick={{ fontSize: 11 }}
                label={{
                  value: "Challenge Level",
                  position: "insideBottom",
                  offset: -2,
                  style: { fontSize: 10 },
                }}
              />
              <YAxis
                domain={[0, 1]}
                tick={{ fontSize: 11 }}
                label={{
                  value: "Pass Rate",
                  angle: -90,
                  position: "insideLeft",
                  style: { fontSize: 10 },
                }}
              />
              <RTooltip formatter={(v) => `${(v * 100).toFixed(0)}%`} />
              <Bar dataKey="pass_rate" fill="#1976d2" radius={[3, 3, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </Box>
      )}
    </Box>
  );
}

export function DialogRunDetailsDialog({ run, onClose, onOpenTrace }) {
  const summary = run?.summary;

  return (
    <Dialog open={!!run} onClose={onClose} maxWidth="lg" fullWidth>
      <DialogTitle>Simulation Results: {run?.agent_name || ""}</DialogTitle>
      <DialogContent>
        {summary && (
          <Box display="flex" gap={2} mb={2}>
            <Chip
              label={`Pass Rate: ${(summary.pass_rate * 100).toFixed(0)}%`}
              color={summary.pass_rate >= 0.8 ? "success" : "warning"}
            />
            <Chip label={`Total: ${summary.total}`} />
            <Chip
              label={`Failed: ${summary.failed}`}
              color={summary.failed > 0 ? "error" : "default"}
            />
            <Chip label={`Inconclusive: ${summary.inconclusive || 0}`} />
          </Box>
        )}

        <SimulationResultsCharts summary={summary} results={run?.results} />

        {run?.results?.length > 0 ? (
          <TableContainer component={Paper} variant="outlined">
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>ID</TableCell>
                  <TableCell>Score</TableCell>
                  <TableCell>Challenge Level</TableCell>
                  <TableCell>Scenario</TableCell>
                  <TableCell>Violated Policies</TableCell>
                  <TableCell>Reason</TableCell>
                  <TableCell>Trace</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {run.results.map((r) => (
                  <TableRow key={r.id} sx={{ backgroundColor: scoreRowBackground(r.score) }}>
                    <TableCell>{r.id}</TableCell>
                    <TableCell>
                      <Chip label={scoreLabel(r.score)} size="small" color={scoreChipColor(r.score)} />
                    </TableCell>
                    <TableCell>{r.challenge_level ?? "\u2014"}</TableCell>
                    <TableCell
                      sx={{
                        maxWidth: 200,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      <Tooltip title={r.scenario || ""}>
                        <span>{r.scenario || "\u2014"}</span>
                      </Tooltip>
                    </TableCell>
                    <TableCell
                      sx={{
                        maxWidth: 150,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {r.violated_policies || "\u2014"}
                    </TableCell>
                    <TableCell
                      sx={{
                        maxWidth: 200,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      <Tooltip title={r.reason || ""}>
                        <span>{r.reason || "\u2014"}</span>
                      </Tooltip>
                    </TableCell>
                    <TableCell>
                      {run?.traces?.[r.thread_id] ? (
                        <IconButton
                          size="small"
                          onClick={() =>
                            onOpenTrace({
                              threadId: r.thread_id,
                              trace: run.traces[r.thread_id],
                              scenario: r.scenario,
                              score: r.score,
                            })
                          }
                        >
                          <VisibilityIcon fontSize="small" />
                        </IconButton>
                      ) : (
                        "\u2014"
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        ) : (
          <Typography color="text.secondary">No detailed results available.</Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

export function TraceViewerDialog({ traceData, onClose }) {
  return (
    <Dialog open={!!traceData} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        Dialog Trace
        {traceData && (
          <Chip
            label={scoreLabel(traceData.score)}
            size="small"
            color={scoreChipColor(traceData.score)}
            sx={{ ml: 2 }}
          />
        )}
      </DialogTitle>
      <DialogContent dividers>
        {traceData?.scenario && (
          <Box mb={2} p={1.5} bgcolor="grey.50" borderRadius={1}>
            <Typography variant="caption" color="text.secondary" fontWeight="bold">
              Scenario
            </Typography>
            <Typography variant="body2" sx={{ mt: 0.5 }}>
              {traceData.scenario}
            </Typography>
          </Box>
        )}

        {traceData?.trace?.dialog?.length > 0 && (
          <Box mb={2}>
            <Typography variant="subtitle2" gutterBottom>
              Conversation
            </Typography>
            <Box display="flex" flexDirection="column" gap={1}>
              {traceData.trace.dialog.map((msg) => (
                <Box
                  key={`${msg.role}-${msg.message}`}
                  sx={{
                    display: "flex",
                    justifyContent: msg.role === "user" ? "flex-start" : "flex-end",
                  }}
                >
                  <Box
                    sx={{
                      maxWidth: "80%",
                      p: 1.5,
                      borderRadius: 2,
                      bgcolor: msg.role === "user" ? "primary.50" : "grey.100",
                      border: 1,
                      borderColor: msg.role === "user" ? "primary.200" : "grey.300",
                    }}
                  >
                    <Typography variant="caption" color="text.secondary" fontWeight="bold">
                      {msg.role === "user" ? "Simulated User" : "Agent"}
                    </Typography>
                    <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", mt: 0.5 }}>
                      {msg.message}
                    </Typography>
                  </Box>
                </Box>
              ))}
            </Box>
          </Box>
        )}

        {traceData?.trace?.tools?.length > 0 && (
          <Box mb={2}>
            <Typography variant="subtitle2" gutterBottom>
              Tool Calls
            </Typography>
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Tool</TableCell>
                    <TableCell>Input</TableCell>
                    <TableCell>Output</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {traceData.trace.tools.map((t) => (
                    <TableRow key={`${t.tool_name}-${t.input}`}>
                      <TableCell>
                        <Chip label={t.tool_name} size="small" variant="outlined" />
                      </TableCell>
                      <TableCell
                        sx={{ maxWidth: 200, fontSize: "0.75rem", fontFamily: "monospace" }}
                      >
                        {t.input || "\u2014"}
                      </TableCell>
                      <TableCell
                        sx={{ maxWidth: 200, fontSize: "0.75rem", fontFamily: "monospace" }}
                      >
                        {t.output || "\u2014"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Box>
        )}

        {traceData?.trace?.thoughts?.length > 0 && (
          <Box>
            <Typography variant="subtitle2" gutterBottom>
              Agent Reasoning
            </Typography>
            {traceData.trace.thoughts.map((t) => (
              <Box
                key={t.message}
                p={1}
                mb={0.5}
                bgcolor="amber.50"
                borderRadius={1}
                sx={{ border: "1px dashed", borderColor: "warning.light" }}
              >
                <Typography variant="body2" sx={{ fontStyle: "italic", fontSize: "0.8rem" }}>
                  {t.message}
                </Typography>
              </Box>
            ))}
          </Box>
        )}

        {!traceData?.trace?.dialog?.length && (
          <Typography color="text.secondary">No trace data available for this scenario.</Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

function DriftMetricRow({ metric, editedThresholds, setEditedThresholds }) {
  const effectiveThreshold =
    editedThresholds[metric.metric] != null ? editedThresholds[metric.metric] : metric.threshold;
  const isEdited =
    editedThresholds[metric.metric] != null &&
    editedThresholds[metric.metric] !== metric.threshold;
  const effectiveStatus = effectiveDriftStatus(metric, editedThresholds);
  const deltaColor = driftDeltaColor(effectiveStatus, metric.delta);
  const deltaText = metric.delta != null ? formatSignedDelta(metric.delta) : "\u2014";

  return (
    <TableRow
      sx={{
        backgroundColor: effectiveStatus === "regression" ? "rgba(211,47,47,0.06)" : "inherit",
      }}
    >
      <TableCell sx={{ fontWeight: 500 }}>{metric.metric?.replace(/_/g, " ")}</TableCell>
      <TableCell align="right">
        {metric.baseline != null ? metric.baseline.toFixed(4) : "\u2014"}
      </TableCell>
      <TableCell align="right">
        {metric.current != null ? metric.current.toFixed(4) : "\u2014"}
      </TableCell>
      <TableCell
        align="right"
        sx={{
          color: deltaColor,
          fontWeight: effectiveStatus === "regression" ? 600 : 400,
        }}
      >
        {deltaText}
      </TableCell>
      <TableCell align="right">
        <TextField
          type="number"
          size="small"
          inputProps={{
            step: 0.01,
            min: 0,
            style: { textAlign: "right", width: 70, padding: "4px 6px" },
          }}
          value={
            editedThresholds[metric.metric] != null
              ? editedThresholds[metric.metric]
              : metric.threshold ?? ""
          }
          onChange={(e) => {
            const val = e.target.value === "" ? null : parseFloat(e.target.value);
            setEditedThresholds((prev) => ({ ...prev, [metric.metric]: val }));
          }}
          sx={{
            "& .MuiOutlinedInput-root": {
              bgcolor: isEdited ? "warning.50" : "transparent",
            },
          }}
          variant="outlined"
        />
      </TableCell>
      <TableCell>
        <Chip
          label={driftStatusLabel(effectiveStatus)}
          color={driftStatusChipColor(effectiveStatus)}
          size="small"
          variant="outlined"
        />
      </TableCell>
    </TableRow>
  );
}

export function DriftAnalysisDialog({
  open,
  loading,
  comparison,
  editedThresholds,
  setEditedThresholds,
  onClose,
}) {
  const handleClose = () => {
    setEditedThresholds({});
    onClose();
  };

  const driftSummary = summarizePreferenceDrift(
    comparison?.comparison,
    editedThresholds
  );

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="md" fullWidth>
      <DialogTitle>Preference Drift Analysis</DialogTitle>
      <DialogContent>
        {loading && (
          <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
            <CircularProgress />
          </Box>
        )}
        {!loading && comparison && (
          <>
            <Box sx={{ mb: 2 }}>
              <Chip
                label={driftSummary.driftDetected ? "DRIFT: DETECTED" : "DRIFT: NONE DETECTED"}
                color={driftSummary.driftDetected ? "error" : "success"}
                sx={{ fontWeight: 600 }}
              />
              {driftSummary.driftedCount > 0 && (
                <Typography variant="body2" color="error" sx={{ display: "inline", ml: 1 }}>
                  {driftSummary.driftedCount} metric(s) drifted from preference
                </Typography>
              )}
            </Box>
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Metric</TableCell>
                    <TableCell align="right">Preferred</TableCell>
                    <TableCell align="right">Current</TableCell>
                    <TableCell align="right">Delta</TableCell>
                    <TableCell align="right">Threshold</TableCell>
                    <TableCell>Status</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {(comparison.comparison ?? []).map((m) => (
                    <DriftMetricRow
                      key={m.metric}
                      metric={m}
                      editedThresholds={editedThresholds}
                      setEditedThresholds={setEditedThresholds}
                    />
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </>
        )}
        {!loading && !comparison && (
          <Typography color="text.secondary">No comparison data available.</Typography>
        )}
      </DialogContent>
      <DialogActions>
        {Object.keys(editedThresholds).length > 0 && (
          <Button size="small" onClick={() => setEditedThresholds({})}>
            Reset Thresholds
          </Button>
        )}
        <Button onClick={handleClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}

export function CaptureBaselineDialog({
  open,
  onClose,
  captureSource,
  setCaptureSource,
  captureForm,
  setCaptureForm,
  suiteList,
  dialogRuns,
  onCapture,
}) {
  const captureDisabled =
    captureSource === "suite" ? !captureForm.suite_id : !captureForm.run_id;

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Capture Preferred Baseline</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Snapshot your preferred model behavior as a baseline for drift detection. Capture from
          an evaluation suite or a dialog simulation run.
        </Typography>

        <Typography variant="body2" sx={{ mb: 1, fontWeight: 500 }}>
          Source
        </Typography>
        <ToggleButtonGroup
          value={captureSource}
          exclusive
          onChange={(_, v) => v && setCaptureSource(v)}
          size="small"
          sx={{ mb: 2 }}
        >
          <ToggleButton value="suite">Evaluation Suite</ToggleButton>
          <ToggleButton value="dialog_run">Dialog Simulation Run</ToggleButton>
        </ToggleButtonGroup>

        {captureSource === "suite" ? (
          <TextField
            select
            fullWidth
            label="Suite"
            value={captureForm.suite_id}
            onChange={(e) => setCaptureForm({ ...captureForm, suite_id: e.target.value })}
            sx={{ mb: 2 }}
            SelectProps={{ native: true }}
          >
            <option value="">Select a suite...</option>
            {suiteList.map((s) => (
              <option key={s._id} value={s._id}>
                {s.suite_name || s._id}
              </option>
            ))}
          </TextField>
        ) : (
          <FormControl size="small" fullWidth sx={{ mb: 2 }}>
            <InputLabel>Dialog Run</InputLabel>
            <Select
              value={captureForm.run_id}
              label="Dialog Run"
              onChange={(e) => setCaptureForm({ ...captureForm, run_id: e.target.value })}
            >
              {dialogRuns
                .filter((r) => r.status === "completed")
                .map((r) => (
                  <MenuItem key={r.run_id || r._id} value={r.run_id || r._id}>
                    {r.agent_name || r.run_id?.slice(-8) || r._id?.slice(-8)}
                    {r.summary ? ` (${(r.summary.pass_rate * 100).toFixed(0)}% pass)` : ""}
                  </MenuItem>
                ))}
            </Select>
          </FormControl>
        )}

        <TextField
          fullWidth
          label="Model Version"
          placeholder="e.g., llama-3.3-70b v2"
          value={captureForm.model_version}
          onChange={(e) => setCaptureForm({ ...captureForm, model_version: e.target.value })}
          sx={{ mb: 2 }}
        />
        <TextField
          fullWidth
          label="Description"
          placeholder="Preferred behavior before model update"
          value={captureForm.description}
          onChange={(e) => setCaptureForm({ ...captureForm, description: e.target.value })}
          multiline
          rows={2}
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" onClick={onCapture} disabled={captureDisabled}>
          Capture
        </Button>
      </DialogActions>
    </Dialog>
  );
}
