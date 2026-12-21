import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Alert,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import RefreshIcon from "@mui/icons-material/Refresh";
import axios from "axios";
import {
  fetchMonitoringDashboard,
  fetchPolicies,
  configurePolicies,
  fetchAlertHistory,
  fetchComparison,
  acknowledgeAlert,
  resolveAlert,
  escalateAlerts,
  fetchSlaMetrics,
  fetchMonitoringHealth,
  fetchCorpusChanges,
  scanCorpusChanges,
  fetchDriftThreshold,
  saveDriftThreshold,
} from "../../Redux/Slice/MonitoringSlice";
import { fetchEvaluation, fetchLifecycleDefault } from "../../Redux/Slice/EvalStudioSlice";
import EvaluationSelector from "../Shared/EvaluationSelector";
import { fetchAgentEvalSummary } from "../../Redux/Slice/JudgeSlice";
import LifecyclePhaseToggle from "../Common/LifecyclePhaseToggle";
import MetricNameTooltip from "../Common/MetricNameTooltip";
import {
  formatDifferenceValue,
  getDifferenceColor,
  resetPolicyForm,
  TREND_COLORS,
} from "./monitoringHelpers";
import MonitoringHealthSection from "./MonitoringHealthSection";
import CrossEngineScoresPanel from "./CrossEngineScoresPanel";
import AgentEvalSummaryPanel from "./AgentEvalSummaryPanel";
import MonitoringPoliciesAlerts from "./MonitoringPoliciesAlerts";
import PolicyPreviewBox from "./PolicyPreviewBox";

function DashboardSummaryCards({ dashboard, anomalySummary }) {
  return (
    <Box display="flex" gap={2} mb={3} flexWrap="wrap">
      <Card sx={{ flex: 1, minWidth: 180 }}>
        <CardContent>
          <Typography color="text.secondary" variant="body2">Total Runs</Typography>
          <Typography variant="h4">{dashboard.total_runs || 0}</Typography>
        </CardContent>
      </Card>
      <Card sx={{ flex: 1, minWidth: 180 }}>
        <CardContent>
          <Typography color="text.secondary" variant="body2">Active Policies</Typography>
          <Typography variant="h4">{dashboard.active_policies || 0}</Typography>
        </CardContent>
      </Card>
      <Card sx={{ flex: 1, minWidth: 180 }}>
        <CardContent>
          <Typography color="text.secondary" variant="body2">Recent Violations</Typography>
          <Typography variant="h4" color="error">
            {dashboard.recent_violations?.length || 0}
          </Typography>
        </CardContent>
      </Card>
      <Card sx={{ flex: 1, minWidth: 180 }}>
        <CardContent>
          <Typography color="text.secondary" variant="body2">Anomalies Detected</Typography>
          <Typography variant="h4" color="warning.main">
            {Object.values(anomalySummary).filter((a) => a.anomaly_count > 0).length}
          </Typography>
        </CardContent>
      </Card>
    </Box>
  );
}

function DriftThresholdConfig({
  driftZThreshold,
  driftWindowSize,
  driftThreshold,
  driftSaveFeedback,
  onZChange,
  onWindowChange,
  onSave,
}) {
  return (
    <Paper sx={{ p: 2, mb: 2 }}>
      <Box display="flex" alignItems="center" gap={2} flexWrap="wrap">
        <Typography variant="body2" fontWeight={500}>Drift Sensitivity:</Typography>
        <TextField
          size="small"
          label="Z-Score Threshold"
          type="number"
          value={driftZThreshold}
          onChange={(e) => onZChange(parseFloat(e.target.value) || 0)}
          inputProps={{ step: 0.1, min: 0.1 }}
          sx={{ width: 160 }}
        />
        <TextField
          size="small"
          label="Window Size"
          type="number"
          value={driftWindowSize}
          onChange={(e) => onWindowChange(parseInt(e.target.value, 10) || 2)}
          inputProps={{ step: 1, min: 2 }}
          sx={{ width: 140 }}
        />
        <Button size="small" variant="outlined" onClick={onSave}>Save Sensitivity</Button>
        {driftThreshold && !driftThreshold.is_default && (
          <Typography variant="caption" color="text.secondary">
            Saved: z&gt;{driftThreshold.z_threshold}, window={driftThreshold.window_size}
          </Typography>
        )}
        {driftSaveFeedback && (
          <Typography variant="caption" color="success.main">{driftSaveFeedback}</Typography>
        )}
      </Box>
    </Paper>
  );
}

function formatScore(value) {
  return typeof value === "number" && Number.isFinite(value)
    ? Number(value).toFixed(4)
    : "N/A";
}

function driftEmptyMessage(drift) {
  if (drift?.status === "insufficient_data") {
    return drift.message || (
      `Need at least ${drift.required_runs ?? "more"} runs to detect drift ` +
      `(window size ${drift.window_size ?? "?"}). Found ${drift.total_runs ?? 0}.`
    );
  }
  if (drift?.status === "no_data") {
    return "No evaluation runs found for drift analysis.";
  }
  return "No scored metrics on this evaluation yet.";
}

function DriftAnalysisTable({ drift }) {
  const driftAnalysis = drift?.drift_analysis || {};
  const rows = Object.entries(driftAnalysis).filter(
    ([, data]) => data && typeof data.recent_mean === "number"
  );
  const insufficient = drift?.status === "insufficient_data";
  const notice = drift?.message;
  return (
    <>
      <Typography variant="h6" fontWeight="bold" mb={1}>Drift Analysis</Typography>
      {notice && (
        <Alert severity="info" sx={{ mb: 2 }}>
          {notice}
        </Alert>
      )}
      <TableContainer component={Paper} sx={{ mb: 3 }}>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Metric</TableCell>
              <TableCell align="right">Historical Mean</TableCell>
              <TableCell align="right">Recent Mean</TableCell>
              <TableCell align="right">Z-Score</TableCell>
              <TableCell>Trend</TableCell>
              <TableCell>Drift</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.length === 0 ? (
              <TableRow>
                <TableCell colSpan={6}>
                  <Typography variant="body2" color="text.secondary">
                    {insufficient ? "Drift analysis needs more runs." : driftEmptyMessage(drift)}
                  </Typography>
                </TableCell>
              </TableRow>
            ) : (
              rows.map(([metric, data]) => (
              <TableRow key={metric}>
                <TableCell sx={{ fontWeight: 500 }}>
                  <MetricNameTooltip label={metric.replace(/_/g, " ")} />
                </TableCell>
                <TableCell align="right">{formatScore(data.historical_mean)}</TableCell>
                <TableCell align="right">{formatScore(data.recent_mean)}</TableCell>
                <TableCell align="right">{formatScore(data.z_score)}</TableCell>
                <TableCell>
                  {data.trend && (
                    <Typography variant="body2" sx={{ color: TREND_COLORS[data.trend] || "#666" }}>
                      {data.trend}
                    </Typography>
                  )}
                </TableCell>
                <TableCell>
                  {data.drift_detected !== undefined && (
                    <Chip
                      size="small"
                      label={data.drift_detected ? "DRIFT" : "OK"}
                      color={data.drift_detected ? "error" : "success"}
                      variant={data.drift_detected ? "filled" : "outlined"}
                    />
                  )}
                </TableCell>
              </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>
    </>
  );
}

function AnomalySummaryTable({ anomalySummary }) {
  const rows = Object.entries(anomalySummary || {}).filter(
    ([, data]) => data && typeof data.mean === "number"
  );
  return (
    <>
      <Typography variant="h6" fontWeight="bold" mb={1}>Anomaly Detection</Typography>
      <TableContainer component={Paper} sx={{ mb: 3 }}>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Metric</TableCell>
              <TableCell align="right">Mean</TableCell>
              <TableCell align="right">Std Dev</TableCell>
              <TableCell align="right">Bounds</TableCell>
              <TableCell align="right">Anomalies</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.length === 0 ? (
              <TableRow>
                <TableCell colSpan={5}>
                  <Typography variant="body2" color="text.secondary">
                    No scored metrics on this evaluation yet.
                  </Typography>
                </TableCell>
              </TableRow>
            ) : (
              rows.map(([metric, data]) => (
              <TableRow key={metric}>
                <TableCell sx={{ fontWeight: 500 }}>
                  <MetricNameTooltip label={metric.replace(/_/g, " ")} />
                </TableCell>
                <TableCell align="right">{formatScore(data.mean)}</TableCell>
                <TableCell align="right">{formatScore(data.std)}</TableCell>
                <TableCell align="right">
                  {data.lower_bound !== undefined
                    ? `${formatScore(data.lower_bound)} - ${formatScore(data.upper_bound)}`
                    : "N/A"}
                </TableCell>
                <TableCell align="right">
                  {data.anomaly_count !== undefined ? (
                    <Chip
                      size="small"
                      label={data.anomaly_count}
                      color={data.anomaly_count > 0 ? "warning" : "success"}
                      variant="outlined"
                    />
                  ) : (
                    <Typography variant="body2" color="text.secondary">
                      {data.status || "N/A"}
                    </Typography>
                  )}
                </TableCell>
              </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </TableContainer>
    </>
  );
}

function useMonitoringBootstrap(dispatch, agentEvalWindow, lifecyclePhase) {
  useEffect(() => {
    dispatch(fetchEvaluation(lifecyclePhase));
    dispatch(fetchPolicies());
    dispatch(fetchSlaMetrics({ timeRange: 168 }));
    dispatch(fetchMonitoringHealth());
    dispatch(fetchCorpusChanges({ includeFresh: false }));
    dispatch(fetchDriftThreshold());
    dispatch(fetchAgentEvalSummary({ windowDays: agentEvalWindow }));
  }, [dispatch, agentEvalWindow, lifecyclePhase]);
}

function useCrossEngineFetch(evalTarget) {
  const [crossEngine, setCrossEngine] = useState(null);

  useEffect(() => {
    let alive = true;
    const qs = evalTarget ? `?eval_target=${evalTarget}` : "";
    axios
      .get(`${import.meta.env.VITE_API_URL}/eval-results/summary${qs}`)
      .then((r) => { if (alive) setCrossEngine(r.data); })
      .catch(() => { if (alive) setCrossEngine(null); });
    return () => { alive = false; };
  }, [evalTarget]);

  return crossEngine;
}

function useDriftThresholdSync(driftThreshold, setDriftZThreshold, setDriftWindowSize) {
  useEffect(() => {
    if (!driftThreshold) return;
    if (typeof driftThreshold.z_threshold === "number") {
      setDriftZThreshold(driftThreshold.z_threshold);
    }
    if (typeof driftThreshold.window_size === "number") {
      setDriftWindowSize(driftThreshold.window_size);
    }
  }, [driftThreshold, setDriftZThreshold, setDriftWindowSize]);
}

function useSelectedEvalFetch(dispatch, selectedEval) {
  useEffect(() => {
    if (!selectedEval) return;
    dispatch(fetchMonitoringDashboard({ evaluationName: selectedEval }));
    dispatch(fetchAlertHistory({ timeRange: 72 }));
  }, [dispatch, selectedEval]);
}

const MonitoringDashboard = ({ onBack }) => {
  const dispatch = useDispatch();
  const {
    dashboard,
    policies,
    alertHistory,
    comparison,
    status,
    sla,
    health,
    corpusChanges,
    driftThreshold,
  } = useSelector((state) => state.monitoring);
  const { agentEvalSummary, agentEvalSummaryLoading } = useSelector(
    (state) => state.judge
  );

  const [agentEvalWindow, setAgentEvalWindow] = useState(7);
  const [evalTarget, setEvalTarget] = useState("");
  const [selectedEval, setSelectedEval] = useState("");
  const [compareEval, setCompareEval] = useState("");
  const [showCompare, setShowCompare] = useState(false);
  const [showPolicyDialog, setShowPolicyDialog] = useState(false);
  const [newPolicy, setNewPolicy] = useState(resetPolicyForm());
  const [driftZThreshold, setDriftZThreshold] = useState(2.0);
  const [driftWindowSize, setDriftWindowSize] = useState(5);
  const [driftSaveFeedback, setDriftSaveFeedback] = useState(null);
  const [lifecyclePhase, setLifecyclePhase] = useState("development");

  useEffect(() => {
    let cancelled = false;
    dispatch(fetchLifecycleDefault())
      .unwrap()
      .then((phase) => {
        if (!cancelled) setLifecyclePhase(phase);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dispatch]);

  useMonitoringBootstrap(dispatch, agentEvalWindow, lifecyclePhase);
  const crossEngine = useCrossEngineFetch(evalTarget);
  useDriftThresholdSync(driftThreshold, setDriftZThreshold, setDriftWindowSize);
  useSelectedEvalFetch(dispatch, selectedEval);

  const refreshAlertMetrics = () => {
    dispatch(fetchAlertHistory({ timeRange: 72 }));
    dispatch(fetchSlaMetrics({ timeRange: 168 }));
    dispatch(fetchMonitoringHealth());
  };

  const handleSaveDriftThreshold = () => {
    setDriftSaveFeedback(null);
    dispatch(
      saveDriftThreshold({
        zThreshold: driftZThreshold,
        windowSize: driftWindowSize,
      })
    ).then((action) => {
      if (action?.payload?.status === "configured") {
        setDriftSaveFeedback("Drift threshold saved");
        if (selectedEval) {
          dispatch(fetchMonitoringDashboard({ evaluationName: selectedEval }));
        }
        return;
      }
      setDriftSaveFeedback("Failed to save drift threshold");
    });
  };

  const handleRefresh = () => {
    dispatch(fetchSlaMetrics({ timeRange: 168 }));
    dispatch(fetchMonitoringHealth());
    dispatch(fetchCorpusChanges({ includeFresh: false }));
    dispatch(fetchAgentEvalSummary({ windowDays: agentEvalWindow }));
    if (selectedEval) {
      dispatch(fetchMonitoringDashboard({ evaluationName: selectedEval }));
      dispatch(fetchAlertHistory({ timeRange: 72 }));
    }
  };

  const handleCorpusScan = () => {
    dispatch(scanCorpusChanges({ cooldownMinutes: 60 })).then(() => {
      refreshAlertMetrics();
    });
  };

  const handleCompare = () => {
    if (!selectedEval || !compareEval) return;
    dispatch(fetchComparison({ evalName1: selectedEval, evalName2: compareEval }));
    setShowCompare(true);
  };

  const handleAddPolicy = () => {
    dispatch(configurePolicies([newPolicy])).then(() => {
      dispatch(fetchPolicies());
      setShowPolicyDialog(false);
      setNewPolicy(resetPolicyForm());
    });
  };

  const handleAcknowledge = (alertId) => {
    dispatch(acknowledgeAlert({ alertId })).then(refreshAlertMetrics);
  };

  const handleResolve = (alertId) => {
    dispatch(resolveAlert({ alertId })).then(refreshAlertMetrics);
  };

  const handleEscalate = () => {
    dispatch(escalateAlerts()).then(() => {
      refreshAlertMetrics();
      if (selectedEval) {
        dispatch(fetchMonitoringDashboard({ evaluationName: selectedEval }));
      }
    });
  };

  const handleLifecycleChange = (next) => {
    setLifecyclePhase(next);
    setSelectedEval("");
    setCompareEval("");
  };

  const drift = dashboard?.drift || {};
  const anomalySummary = dashboard?.anomaly_summary || {};

  return (
    <Box className="p-6">
      <Box display="flex" alignItems="center" justifyContent="space-between" mb={3}>
        <Box display="flex" alignItems="center" gap={1}>
          {onBack && (
            <IconButton onClick={onBack}>
              <ArrowBackIcon />
            </IconButton>
          )}
          <Typography variant="h5" fontWeight="bold">
            Monitoring Dashboard
          </Typography>
        </Box>
        <Box display="flex" gap={1}>
          <IconButton onClick={handleRefresh} disabled={!selectedEval}>
            <RefreshIcon />
          </IconButton>
        </Box>
      </Box>

      <Box display="flex" gap={2} mb={3} flexWrap="wrap" alignItems="center">
        <LifecyclePhaseToggle value={lifecyclePhase} onChange={handleLifecycleChange} />
        <Box sx={{ minWidth: 250 }}>
          <EvaluationSelector
            value={selectedEval}
            onChange={setSelectedEval}
            label="Select Evaluation"
            phase={lifecyclePhase}
          />
        </Box>
        <Box sx={{ minWidth: 250 }}>
          <EvaluationSelector
            value={compareEval}
            onChange={setCompareEval}
            label="Compare With"
            phase={lifecyclePhase}
          />
        </Box>
        <Button
          variant="outlined"
          size="small"
          disabled={!selectedEval || !compareEval}
          onClick={handleCompare}
        >
          Compare
        </Button>
      </Box>

      <MonitoringHealthSection
        health={health}
        sla={sla}
        corpusChanges={corpusChanges}
        onCorpusScan={handleCorpusScan}
      />

      <CrossEngineScoresPanel
        crossEngine={crossEngine}
        evalTarget={evalTarget}
        onEvalTargetChange={setEvalTarget}
      />

      <AgentEvalSummaryPanel
        agentEvalSummary={agentEvalSummary}
        agentEvalSummaryLoading={agentEvalSummaryLoading}
        agentEvalWindow={agentEvalWindow}
        onWindowChange={setAgentEvalWindow}
      />

      {!selectedEval && (
        <Typography color="text.secondary" sx={{ mt: 4, textAlign: "center" }}>
          Select an evaluation to view monitoring data.
        </Typography>
      )}

      {status === "loading" && (
        <Box display="flex" justifyContent="center" mt={4}>
          <CircularProgress />
        </Box>
      )}

      {selectedEval && status !== "loading" && dashboard && (
        <>
          <DashboardSummaryCards dashboard={dashboard} anomalySummary={anomalySummary} />
          <DriftThresholdConfig
            driftZThreshold={driftZThreshold}
            driftWindowSize={driftWindowSize}
            driftThreshold={driftThreshold}
            driftSaveFeedback={driftSaveFeedback}
            onZChange={setDriftZThreshold}
            onWindowChange={setDriftWindowSize}
            onSave={handleSaveDriftThreshold}
          />
          <DriftAnalysisTable drift={drift} />
          <AnomalySummaryTable anomalySummary={anomalySummary} />
          <MonitoringPoliciesAlerts
            policies={policies}
            alertHistory={alertHistory}
            dashboard={dashboard}
            onAddPolicy={() => setShowPolicyDialog(true)}
            onEscalate={handleEscalate}
            onAcknowledge={handleAcknowledge}
            onResolve={handleResolve}
          />
        </>
      )}

      <Dialog
        open={showCompare && !!comparison}
        onClose={() => setShowCompare(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>
          Evaluation Comparison: {comparison?.evaluation_1} vs {comparison?.evaluation_2}
        </DialogTitle>
        <DialogContent>
          {comparison?.comparison && (
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Metric</TableCell>
                    <TableCell align="right">{comparison.evaluation_1}</TableCell>
                    <TableCell align="right">{comparison.evaluation_2}</TableCell>
                    <TableCell align="right">Difference</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {Object.entries(comparison.comparison).map(([metric, vals]) => (
                    <TableRow key={metric}>
                      <TableCell>
                        <MetricNameTooltip label={metric.replace(/_/g, " ")} />
                      </TableCell>
                      <TableCell align="right">
                        {vals[comparison.evaluation_1] ?? "N/A"}
                      </TableCell>
                      <TableCell align="right">
                        {vals[comparison.evaluation_2] ?? "N/A"}
                      </TableCell>
                      <TableCell
                        align="right"
                        sx={{ color: getDifferenceColor(vals.difference), fontWeight: 600 }}
                      >
                        {formatDifferenceValue(vals.difference)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowCompare(false)}>Close</Button>
        </DialogActions>
      </Dialog>

      <Dialog
        open={showPolicyDialog}
        onClose={() => setShowPolicyDialog(false)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>Add Monitoring Policy</DialogTitle>
        <DialogContent>
          <Box display="flex" flexDirection="column" gap={2} mt={1}>
            <TextField
              label="Policy Name"
              size="small"
              fullWidth
              value={newPolicy.policy_name}
              onChange={(e) =>
                setNewPolicy({ ...newPolicy, policy_name: e.target.value })
              }
            />
            <FormControl size="small" fullWidth>
              <InputLabel>Metric</InputLabel>
              <Select
                value={newPolicy.metric_name}
                label="Metric"
                onChange={(e) =>
                  setNewPolicy({ ...newPolicy, metric_name: e.target.value })
                }
              >
                <MenuItem value="accuracy_correctness_deepeval">
                  <MetricNameTooltip label="Accuracy (DeepEval)" />
                </MenuItem>
                <MenuItem value="answer_relevancy">
                  <MetricNameTooltip label="Answer Relevancy" />
                </MenuItem>
                <MenuItem value="bias">
                  <MetricNameTooltip label="Bias" />
                </MenuItem>
                <MenuItem value="toxicity">
                  <MetricNameTooltip label="Toxicity" />
                </MenuItem>
                <MenuItem value="answer_semantic_similarity">
                  <MetricNameTooltip label="Semantic Similarity" />
                </MenuItem>
                <MenuItem value="answer_correctness">
                  <MetricNameTooltip label="Answer Correctness" />
                </MenuItem>
                <MenuItem value="faithfulness">
                  <MetricNameTooltip label="Faithfulness (ADR-019)" />
                </MenuItem>
                <MenuItem value="hallucination">
                  <MetricNameTooltip label="Hallucination (ADR-019)" />
                </MenuItem>
                <MenuItem value="context_precision">
                  <MetricNameTooltip label="Context Precision (ADR-019)" />
                </MenuItem>
              </Select>
            </FormControl>
            <FormControl size="small" fullWidth>
              <InputLabel>Operator</InputLabel>
              <Select
                value={newPolicy.operator}
                label="Operator"
                onChange={(e) =>
                  setNewPolicy({ ...newPolicy, operator: e.target.value })
                }
              >
                <MenuItem value="lt">Less Than (score drops below)</MenuItem>
                <MenuItem value="gt">Greater Than (score exceeds)</MenuItem>
              </Select>
            </FormControl>
            <TextField
              label="Threshold"
              size="small"
              type="number"
              fullWidth
              inputProps={{ step: 0.05, min: 0, max: 1 }}
              value={newPolicy.threshold}
              onChange={(e) =>
                setNewPolicy({ ...newPolicy, threshold: parseFloat(e.target.value) })
              }
            />
            <FormControl size="small" fullWidth>
              <InputLabel>Severity</InputLabel>
              <Select
                value={newPolicy.severity}
                label="Severity"
                onChange={(e) =>
                  setNewPolicy({ ...newPolicy, severity: e.target.value })
                }
              >
                <MenuItem value="info">Info</MenuItem>
                <MenuItem value="warning">Warning</MenuItem>
                <MenuItem value="critical">Critical</MenuItem>
              </Select>
            </FormControl>
            <Box display="flex" gap={2}>
              <TextField
                label="Cooldown (minutes)"
                size="small"
                type="number"
                fullWidth
                helperText="Suppress repeat alerts within this window. 0 = no cooldown."
                inputProps={{ step: 1, min: 0 }}
                value={newPolicy.cooldown_minutes ?? 0}
                onChange={(e) =>
                  setNewPolicy({
                    ...newPolicy,
                    cooldown_minutes: parseInt(e.target.value, 10) || 0,
                  })
                }
              />
              <TextField
                label="Escalate after (minutes)"
                size="small"
                type="number"
                fullWidth
                helperText="Escalate open alerts older than this. 0 = never."
                inputProps={{ step: 1, min: 0 }}
                value={newPolicy.escalate_after_minutes ?? 0}
                onChange={(e) =>
                  setNewPolicy({
                    ...newPolicy,
                    escalate_after_minutes: parseInt(e.target.value, 10) || 0,
                  })
                }
              />
            </Box>
            <PolicyPreviewBox policy={newPolicy} dashboard={dashboard} />
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowPolicyDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleAddPolicy} disabled={!newPolicy.policy_name}>
            Save Policy
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default MonitoringDashboard;
