import React, { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import {
  Autocomplete, Box, Button, Chip, CircularProgress, Dialog, DialogActions,
  DialogContent, DialogTitle, FormControl, FormControlLabel, IconButton,
  InputLabel, MenuItem, Paper, Radio, RadioGroup, Select, Tab, Table,
  TableBody, TableCell, TableContainer, TableHead, TableRow, Tabs, TextField,
  Tooltip, Typography,
} from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";
import DeleteIcon from "@mui/icons-material/Delete";
import Swal from "sweetalert2";
import {
  fetchModels, registerModel, deprecateModel, deleteModel, fetchModelHealth,
  compareModels, clearComparison, createABTest, fetchABTests, completeABTest,
  resumeABTestJob, cancelABTest, fetchRegistrySubjects,
} from "../../Redux/Slice/ModelSlice";
import ConnectionsManager from "../Connections/ConnectionsManager";
import QuestionSetSelector from "../Shared/QuestionSetSelector";
import { definitionForLabel } from "../../utils/metricDefinitions";
import ABComparisonReport from "./ABComparisonReport";

const AB_RUBRIC_SET = "ab_comparison_v1";

const STATUS_COLORS = { active: "success", deprecated: "default", pending: "warning" };
const HEALTH_COLORS = {
  healthy: "#4caf50",
  degraded: "#ff9800",
  unhealthy: "#f44336",
  no_data: "#666",
};

function healthStatusValue(health) {
  return health?.health_status || health?.status || "";
}

function formatHealthStatus(health) {
  const status = healthStatusValue(health);
  if (!status) return "--";
  if (status === "no_data") return "No data";
  return status.charAt(0).toUpperCase() + status.slice(1);
}

function formatOverallScore(value) {
  if (value == null || Number.isNaN(Number(value))) return "--";
  return Number(value).toFixed(4);
}

function healthMetricEntries(health) {
  const raw = health?.metrics || health?.metric_scores || {};
  return Object.entries(raw).filter(([, v]) => v != null);
}

const HEALTH_STATUS_DEFINITIONS = {
  healthy:
    "Overall score ≥ 0.70 — The model is performing well across all evaluated metrics. It is safe to use in production.",
  degraded:
    "Overall score between 0.50 and 0.69 — The model is working but showing signs of reduced quality. Review individual metrics to identify areas for improvement.",
  unhealthy:
    "Overall score < 0.50 — The model is performing poorly. It should not be used in production until issues are investigated and resolved.",
  no_data:
    "No evaluation runs found for this model. Run at least one evaluation in Eval Studio to generate a health score.",
};

const OVERALL_SCORE_DEFINITION =
  "The average of all available metric scores (accuracy correctness, answer relevancy, answer semantic similarity, answer correctness) from the last 10 evaluation runs. Range: 0.0 (worst) to 1.0 (best).";

function abTestStatusColor(status) {
  if (status === "scoring") return "warning";
  if (status === "running") return "info";
  if (status === "completed") return "success";
  if (status === "cancelled") return "default";
  return "default";
}

function abTestStatusLabel(status) {
  if (status === "scoring") return "Scoring…";
  if (status === "cancelled") return "Cancelled";
  return status;
}

function formatAbWinner(test) {
  if (test?.decision === "tie" || test?.winner === "tie") return "Tie";
  if (test?.winner) return test.winner;
  return "--";
}

function formatAbAvg(value) {
  if (value == null || Number.isNaN(Number(value))) return "--";
  return Number(value).toFixed(4);
}

function comparisonDiffColor(difference) {
  if (difference > 0) return "#4caf50";
  if (difference < 0) return "#f44336";
  return "#666";
}

function formatMetricDifference(difference) {
  if (difference == null) return "N/A";
  const prefix = difference > 0 ? "+" : "";
  return `${prefix}${Number(difference).toFixed(4)}`;
}

const REGISTER_INIT = { model_name: "", version: "", endpoint: "", provider: "", description: "", tags: "" };
const AB_INIT = {
  test_name: "", model_a: "", model_b: "", model_names: [], traffic_split: 50,
  question_set_id: "", rubric_set: "",
};

const HeaderCell = ({ children }) => (
  <TableCell sx={{ fontWeight: 600 }}>{children}</TableCell>
);

const EmptyRow = ({ cols, text }) => (
  <TableRow>
    <TableCell colSpan={cols} align="center">
      <Typography color="text.secondary" variant="body2">{text}</Typography>
    </TableCell>
  </TableRow>
);

// Unified selector items: models + agents, grouped, keyed by their
// registry name (model "name:version" / agent name). Cross-cuts both.
const renderSubjectItems = (subjects, exclude = "") =>
  subjects.filter((s) => s.name !== exclude).map((s) => (
    <MenuItem key={s.name} value={s.name}>
      {s.kind === "agent" ? "🤖 " : "🧠 "}{s.name}
      <Typography component="span" variant="caption" color="text.secondary" sx={{ ml: 1 }}>
        {s.subtype}
      </Typography>
    </MenuItem>
  ));

const RegistryScreen = () => {
  usePageTitle("Registry");
  const dispatch = useDispatch();
  const {
    models, subjects, health, comparison, abTests, status, error,
    completingTest, cancellingTest, comparing,
  } = useSelector((s) => s.models);
  const [searchParams] = useSearchParams();
  const initialTab = Number(searchParams.get("tab")) || 0;
  const [tabIndex, setTabIndex] = useState(initialTab);
  const [selectedModel, setSelectedModel] = useState(null);
  const [showRegisterDialog, setShowRegisterDialog] = useState(false);
  const [showABDialog, setShowABDialog] = useState(false);
  const [registerForm, setRegisterForm] = useState(REGISTER_INIT);
  const [abForm, setABForm] = useState(AB_INIT);
  const [abMode, setABMode] = useState("deepeval"); // "deepeval" | "rubric"
  const [expandedTest, setExpandedTest] = useState(null);
  const [compareForm, setCompareForm] = useState({ model_a: "", model_b: "", evaluation_name: "" });

  useEffect(() => {
    dispatch(fetchModels());
    dispatch(fetchABTests());
    dispatch(fetchRegistrySubjects());
  }, [dispatch]);
  useEffect(() => { if (selectedModel) dispatch(fetchModelHealth(selectedModel)); }, [dispatch, selectedModel]);

  // A test whose complete-job outlived a page refresh shows status
  // "scoring" with an active_job_id — reattach to that job instead of
  // showing a stale "Complete" button that would kick off a duplicate run.
  const resumedJobsRef = useRef(new Set());
  useEffect(() => {
    if (!Array.isArray(abTests)) return;
    abTests.forEach((t) => {
      if (t.status !== "scoring" || !t.active_job_id) return;
      if (resumedJobsRef.current.has(t.test_name)) return;
      resumedJobsRef.current.add(t.test_name);
      dispatch(resumeABTestJob({ testName: t.test_name, jobId: t.active_job_id }))
        .unwrap()
        .finally(() => {
          resumedJobsRef.current.delete(t.test_name);
          dispatch(fetchABTests());
        });
    });
  }, [dispatch, abTests]);

  // Unified A/B + Comparison pool: models + agents.
  const subjectPool = Array.isArray(subjects) ? subjects : [];
  const metricEntries = healthMetricEntries(health);
  const healthStatus = healthStatusValue(health);

  const handleRegister = () => {
    const payload = { ...registerForm, tags: registerForm.tags ? registerForm.tags.split(",").map((t) => t.trim()) : [] };
    dispatch(registerModel(payload)).then(() => {
      dispatch(fetchModels()); setShowRegisterDialog(false); setRegisterForm(REGISTER_INIT);
    });
  };

  const handleDeprecate = (name, version) => {
    dispatch(deprecateModel({ modelName: name, version })).then(() => dispatch(fetchModels()));
  };

  const handleDeleteModel = async (event, model) => {
    event.stopPropagation();
    const label = `${model.model_name}:${model.version}`;
    const confirm = await Swal.fire({
      title: "Delete model?",
      text: `Remove ${label} from the registry. Past evaluation runs are not affected.`,
      icon: "warning",
      showCancelButton: true,
      confirmButtonColor: "#d32f2f",
      confirmButtonText: "Delete",
    });
    if (!confirm.isConfirmed) return;
    const action = await dispatch(deleteModel({ modelName: model.model_name, version: model.version }));
    if (action.type.endsWith("/fulfilled")) {
      if (selectedModel === model.model_name) setSelectedModel(null);
      dispatch(fetchModels());
    } else {
      Swal.fire("Could not delete", String(action.payload || "The model is still in the registry."), "error");
    }
  };

  const handleCreateAB = () => {
    const payload = abMode === "rubric"
      ? { ...abForm, rubric_set: AB_RUBRIC_SET }
      : { ...abForm, model_names: [], rubric_set: "" };
    dispatch(createABTest(payload)).unwrap().then(() => {
      dispatch(fetchABTests());
      setShowABDialog(false);
      setABForm(AB_INIT);
      setABMode("deepeval");
    });
  };

  const abCreateDisabled = abMode === "rubric"
    ? !abForm.test_name || abForm.model_names.length < 2 || !abForm.question_set_id
    : !abForm.test_name || !abForm.model_a || !abForm.model_b || !abForm.question_set_id;

  const handleCompleteAB = (name) => {
    dispatch(completeABTest(name)).unwrap().finally(() => dispatch(fetchABTests()));
  };

  const handleCancelAB = (name) => {
    dispatch(cancelABTest(name)).unwrap().finally(() => dispatch(fetchABTests()));
  };

  const handleCompare = () => {
    if (compareForm.model_a && compareForm.model_b && compareForm.evaluation_name) dispatch(compareModels(compareForm));
  };

  const regField = (label, key, extra) => (
    <TextField label={label} size="small" fullWidth value={registerForm[key]}
      onChange={(e) => setRegisterForm({ ...registerForm, [key]: e.target.value })} {...extra} />
  );

  return (
    <Box className="p-6">
      <Typography variant="h5" fontWeight="bold" mb={3}>Registry</Typography>

      <Box sx={{ borderBottom: 1, borderColor: "divider", mb: 3 }}>
        <Tabs value={tabIndex} onChange={(_, v) => { setTabIndex(v); if (v !== 2) dispatch(clearComparison()); }}
          sx={{ "& .MuiTab-root": { textTransform: "none", borderRadius: "8px 8px 0 0" } }}>
          <Tab label="Models" />
          <Tab label="A/B Testing" />
          <Tab label="Comparison" />
          <Tab label="Agents (A2A / MCP / Custom)" />
        </Tabs>
      </Box>

      {status === "loading" && (
        <Box display="flex" justifyContent="center" mt={4}><CircularProgress /></Box>
      )}

      {/* Registry Tab */}
      {tabIndex === 0 && status !== "loading" && (
        <Box>
          <Box display="flex" justifyContent="flex-end" mb={2}>
            <Button variant="outlined" size="small" startIcon={<AddIcon />}
              onClick={() => setShowRegisterDialog(true)}>Register Model</Button>
          </Box>
          <TableContainer component={Paper} variant="outlined">
            <Table size="small">
              <TableHead>
                <TableRow>
                  <HeaderCell>Model Name</HeaderCell><HeaderCell>Version</HeaderCell>
                  <HeaderCell>Provider</HeaderCell><HeaderCell>Status</HeaderCell>
                  <HeaderCell>Endpoint</HeaderCell><HeaderCell>Registered At</HeaderCell>
                  <HeaderCell>Actions</HeaderCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {Array.isArray(models) && models.length > 0 ? models.map((m) => (
                  <TableRow key={`${m.model_name}-${m.version}`} hover sx={{ cursor: "pointer" }}
                    onClick={() => setSelectedModel(m.model_name)}
                    selected={selectedModel === m.model_name}>
                    <TableCell>{m.model_name}</TableCell>
                    <TableCell>{m.version}</TableCell>
                    <TableCell>{m.provider}</TableCell>
                    <TableCell>
                      <Chip size="small" label={m.status} color={STATUS_COLORS[m.status] || "default"} variant="outlined" />
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2" noWrap sx={{ maxWidth: 200 }}>{m.endpoint}</Typography>
                    </TableCell>
                    <TableCell>{m.registered_at ? new Date(m.registered_at).toLocaleDateString() : "--"}</TableCell>
                    <TableCell>
                      {m.status === "active" && (
                        <Button size="small" color="warning" onClick={(e) => { e.stopPropagation(); handleDeprecate(m.model_name, m.version); }}>
                          Deprecate
                        </Button>
                      )}
                      {m.can_delete && (
                        <Tooltip title="Delete this model">
                          <IconButton
                            size="small"
                            color="error"
                            aria-label={`Delete ${m.model_name}:${m.version}`}
                            onClick={(e) => handleDeleteModel(e, m)}
                          >
                            <DeleteIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      )}
                    </TableCell>
                  </TableRow>
                )) : <EmptyRow cols={7} text="No models registered." />}
              </TableBody>
            </Table>
          </TableContainer>

          {selectedModel && health && (
            <Paper variant="outlined" sx={{ mt: 3, p: 3 }}>
              <Typography variant="h6" fontWeight="bold" mb={2}>Model Health: {selectedModel}</Typography>
              <Box display="flex" gap={3} flexWrap="wrap" mb={2}>
                <Tooltip title={OVERALL_SCORE_DEFINITION} placement="top" arrow>
                  <Box sx={{ cursor: "help" }}>
                    <Typography variant="body2" color="text.secondary"
                      sx={{ borderBottom: "1px dashed #aaa", display: "inline-block" }}>
                      Overall Score
                    </Typography>
                    <Typography variant="h4">{formatOverallScore(health.overall_score)}</Typography>
                  </Box>
                </Tooltip>
                <Tooltip
                  title={HEALTH_STATUS_DEFINITIONS[healthStatus] || "Health status based on evaluation scores."}
                  placement="top"
                  arrow
                >
                  <Box sx={{ cursor: "help" }}>
                    <Typography variant="body2" color="text.secondary"
                      sx={{ borderBottom: "1px dashed #aaa", display: "inline-block" }}>
                      Health Status
                    </Typography>
                    <Typography variant="h6" sx={{ color: HEALTH_COLORS[healthStatus] || "#666", fontWeight: 600 }}>
                      {formatHealthStatus(health)}
                    </Typography>
                  </Box>
                </Tooltip>
              </Box>
              {health.message && healthStatus === "no_data" && (
                <Typography variant="body2" color="text.secondary" mb={2}>{health.message}</Typography>
              )}
              {metricEntries.length > 0 && (
                <>
                  <Typography variant="subtitle2" fontWeight="bold" mb={1}>Metric Breakdown</Typography>
                  <TableContainer>
                    <Table size="small">
                      <TableHead>
                        <TableRow>
                          <HeaderCell>Metric</HeaderCell>
                          <TableCell sx={{ fontWeight: 600 }} align="center">Value</TableCell>
                        </TableRow>
                      </TableHead>
                      <TableBody>
                        {metricEntries.map(([k, v]) => {
                          const metricDef = definitionForLabel(k);
                          return (
                            <TableRow key={k}>
                              <TableCell>
                                <Tooltip
                                  title={metricDef}
                                  placement="top"
                                  arrow
                                  disableHoverListener={!metricDef}
                                >
                                  <span style={{
                                    borderBottom: metricDef ? "1px dashed #aaa" : "none",
                                    cursor: metricDef ? "help" : "default",
                                  }}>
                                    {k.replace(/_/g, " ")}
                                  </span>
                                </Tooltip>
                              </TableCell>
                              <TableCell align="center">{typeof v === "number" ? v.toFixed(4) : String(v)}</TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </>
              )}
            </Paper>
          )}
        </Box>
      )}

      {/* A/B Testing Tab — do not gate on models fetch `status`, or the
          list stays empty/spins while GET /models/ab_tests/list already returned. */}
      {tabIndex === 1 && (
        <Box>
          {error && (
            <Typography color="error" variant="body2" sx={{ mb: 2 }}>{error}</Typography>
          )}
          <Box display="flex" justifyContent="flex-end" mb={2}>
            <Button variant="outlined" size="small" startIcon={<AddIcon />}
              onClick={() => setShowABDialog(true)}>Create A/B Test</Button>
          </Box>
          <TableContainer component={Paper} variant="outlined">
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell />
                  <HeaderCell>Test Name</HeaderCell><HeaderCell>Model A</HeaderCell>
                  <HeaderCell>Model B</HeaderCell><HeaderCell>Question Set</HeaderCell>
                  <HeaderCell>Traffic Split</HeaderCell>
                  <HeaderCell>Status</HeaderCell>
                  <HeaderCell>Score A</HeaderCell>
                  <HeaderCell>Score B</HeaderCell>
                  <HeaderCell>Winner</HeaderCell>
                  <HeaderCell>Actions</HeaderCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {Array.isArray(abTests) && abTests.length > 0 ? abTests.map((t) => {
                  const isRubric = !!t.rubric_set;
                  const isExpanded = expandedTest === t.test_name;
                  const modelNames = t.model_names || [t.model_a, t.model_b].filter(Boolean);
                  return (
                    <React.Fragment key={t.test_name}>
                      <TableRow hover>
                        <TableCell>
                          {isRubric && t.status === "completed" && (
                            <IconButton size="small"
                              onClick={() => setExpandedTest(isExpanded ? null : t.test_name)}>
                              {isExpanded ? <ExpandLessIcon fontSize="small" /> : <ExpandMoreIcon fontSize="small" />}
                            </IconButton>
                          )}
                        </TableCell>
                        <TableCell>{t.test_name}</TableCell>
                        <TableCell>{isRubric ? modelNames.join(", ") : t.model_a}</TableCell>
                        <TableCell>{isRubric ? `LLM judge (${modelNames.length} models)` : t.model_b}</TableCell>
                        <TableCell>{t.question_set_id || t.evaluation_name || "--"}</TableCell>
                        <TableCell>{isRubric ? "--" : (t.traffic_split ? `${t.traffic_split}/${100 - t.traffic_split}` : "--")}</TableCell>
                        <TableCell>
                          <Chip size="small" label={abTestStatusLabel(t.status)} variant="outlined"
                            color={abTestStatusColor(t.status)} />
                        </TableCell>
                        <TableCell>{isRubric ? "--" : formatAbAvg(t.model_a_avg)}</TableCell>
                        <TableCell>{isRubric ? "--" : formatAbAvg(t.model_b_avg)}</TableCell>
                        <TableCell>{formatAbWinner(t)}</TableCell>
                        <TableCell>
                          {(t.status === "running" || t.status === "cancelled") && (
                            <Button
                              size="small"
                              disabled={completingTest === t.test_name}
                              onClick={() => handleCompleteAB(t.test_name)}
                            >
                              {completingTest === t.test_name
                                ? "Scoring…"
                                : (t.status === "cancelled" ? "Restart" : "Complete")}
                            </Button>
                          )}
                          {t.status === "scoring" && (
                            <Box display="flex" alignItems="center" gap={1}>
                              <Typography variant="caption" color="text.secondary">
                                Scoring in progress…
                              </Typography>
                              <Button
                                size="small" color="error" variant="outlined"
                                disabled={cancellingTest === t.test_name}
                                onClick={() => handleCancelAB(t.test_name)}
                              >
                                {cancellingTest === t.test_name ? "Stopping…" : "Stop"}
                              </Button>
                            </Box>
                          )}
                        </TableCell>
                      </TableRow>
                      {isRubric && isExpanded && (
                        <TableRow>
                          <TableCell colSpan={11} sx={{ p: 0, border: 0 }}>
                            <ABComparisonReport test={t} />
                          </TableCell>
                        </TableRow>
                      )}
                    </React.Fragment>
                  );
                }) : <EmptyRow cols={11} text="No A/B tests found." />}
              </TableBody>
            </Table>
          </TableContainer>
        </Box>
      )}

      {/* Comparison Tab */}
      {tabIndex === 2 && (
        <Box>
          <Box display="flex" gap={2} mb={3} flexWrap="wrap" alignItems="flex-end">
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel>Model A</InputLabel>
              <Select value={compareForm.model_a} label="Model A"
                onChange={(e) => setCompareForm({ ...compareForm, model_a: e.target.value })}>
                {renderSubjectItems(subjectPool)}
              </Select>
            </FormControl>
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel>Model B</InputLabel>
              <Select value={compareForm.model_b} label="Model B"
                onChange={(e) => setCompareForm({ ...compareForm, model_b: e.target.value })}>
                {renderSubjectItems(subjectPool, compareForm.model_a)}
              </Select>
            </FormControl>
            <QuestionSetSelector
              label="Question Set"
              value={compareForm.evaluation_name}
              onChange={(evaluation_name) => setCompareForm({ ...compareForm, evaluation_name })}
              fullWidth={false}
              sx={{ minWidth: 260 }}
            />
            <Button variant="outlined" size="small" onClick={handleCompare}
              disabled={!compareForm.model_a || !compareForm.model_b || !compareForm.evaluation_name || comparing}>
              {comparing ? "Comparing… scoring can take several minutes" : "Compare"}
            </Button>
          </Box>
          {error && tabIndex === 2 && (
            <Typography color="error" variant="body2" sx={{ mb: 2 }}>{error}</Typography>
          )}
          {comparison ? (
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <HeaderCell>Metric</HeaderCell>
                    <TableCell align="right" sx={{ fontWeight: 600 }}>{compareForm.model_a}</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600 }}>{compareForm.model_b}</TableCell>
                    <TableCell align="right" sx={{ fontWeight: 600 }}>Difference</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {comparison.comparison ? Object.entries(comparison.comparison).map(([metric, vals]) => (
                    <TableRow key={metric}>
                      <TableCell>{metric.replace(/_/g, " ")}</TableCell>
                      <TableCell align="right">{vals[compareForm.model_a] ?? vals.model_a ?? "N/A"}</TableCell>
                      <TableCell align="right">{vals[compareForm.model_b] ?? vals.model_b ?? "N/A"}</TableCell>
                      <TableCell align="right" sx={{
                        color: comparisonDiffColor(vals.difference),
                        fontWeight: 600,
                      }}>
                        {formatMetricDifference(vals.difference)}
                      </TableCell>
                    </TableRow>
                  )) : <EmptyRow cols={4} text="No comparison data available." />}
                </TableBody>
              </Table>
            </TableContainer>
          ) : (
            <Typography color="text.secondary" sx={{ mt: 4, textAlign: "center" }}>
              Select two models and an evaluation name to compare.
            </Typography>
          )}
        </Box>
      )}

      {/* Agents Tab — A2A / MCP / Custom-HTTP live connections. These are
          registry subjects too: they show in A/B + Comparison selectors. */}
      {tabIndex === 3 && (
        <Box>
          <ConnectionsManager />
        </Box>
      )}

      {/* Register Model Dialog */}
      <Dialog open={showRegisterDialog} onClose={() => setShowRegisterDialog(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Register New Model</DialogTitle>
        <DialogContent>
          <Box display="flex" flexDirection="column" gap={2} mt={1}>
            {regField("Model Name", "model_name")}
            {regField("Version", "version")}
            {regField("Endpoint", "endpoint")}
            {regField("Provider", "provider")}
            {regField("Description", "description", { multiline: true, rows: 2 })}
            {regField("Tags (comma-separated)", "tags")}
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowRegisterDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleRegister}
            disabled={!registerForm.model_name || !registerForm.version}>Register</Button>
        </DialogActions>
      </Dialog>

      {/* Create A/B Test Dialog */}
      <Dialog open={showABDialog} onClose={() => setShowABDialog(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Create A/B Test</DialogTitle>
        <DialogContent>
          <Box display="flex" flexDirection="column" gap={2} mt={1}>
            <TextField label="Test Name" size="small" fullWidth value={abForm.test_name}
              onChange={(e) => setABForm({ ...abForm, test_name: e.target.value })} />

            <FormControl size="small">
              <RadioGroup row value={abMode} onChange={(e) => setABMode(e.target.value)}>
                <FormControlLabel value="deepeval" control={<Radio size="small" />}
                  label="DeepEval metrics (2 models)" />
                <FormControlLabel value="rubric" control={<Radio size="small" />}
                  label="Depth / Accuracy / Context Relevance / Clarity (LLM judge)" />
              </RadioGroup>
            </FormControl>

            {abMode === "deepeval" ? (
              <>
                <FormControl size="small" fullWidth>
                  <InputLabel>Model A</InputLabel>
                  <Select value={abForm.model_a} label="Model A"
                    onChange={(e) => setABForm({ ...abForm, model_a: e.target.value })}>
                    {renderSubjectItems(subjectPool)}
                  </Select>
                </FormControl>
                <FormControl size="small" fullWidth>
                  <InputLabel>Model B</InputLabel>
                  <Select value={abForm.model_b} label="Model B"
                    onChange={(e) => setABForm({ ...abForm, model_b: e.target.value })}>
                    {renderSubjectItems(subjectPool, abForm.model_a)}
                  </Select>
                </FormControl>
                <TextField label="Traffic Split (% to Model A)" size="small" type="number" fullWidth
                  inputProps={{ min: 1, max: 99 }} value={abForm.traffic_split}
                  onChange={(e) => setABForm({ ...abForm, traffic_split: parseInt(e.target.value, 10) || 50 })} />
              </>
            ) : (
              <Box>
                <Autocomplete
                  multiple freeSolo size="small"
                  options={subjectPool.map((s) => s.name)}
                  value={abForm.model_names}
                  onChange={(_, value) => setABForm({ ...abForm, model_names: value })}
                  renderInput={(params) => (
                    <TextField {...params} label="Models (2 or more)"
                      placeholder="Pick a registered model/agent, or type gtm_companion:<model>" />
                  )}
                />
                <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: "block" }}>
                  To compare a companion app under different underlying models (ADR-032), type
                  connection strings like <code>gtm_companion:claude-sonnet-4-5</code> and{" "}
                  <code>gtm_companion:databricks-claude-sonnet-4-5</code> and press Enter.
                </Typography>
              </Box>
            )}

            <QuestionSetSelector
              label="Question Set"
              value={abForm.question_set_id}
              onChange={(question_set_id) => setABForm({ ...abForm, question_set_id })}
            />
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowABDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleCreateAB} disabled={abCreateDisabled}>Create</Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default RegistryScreen;
