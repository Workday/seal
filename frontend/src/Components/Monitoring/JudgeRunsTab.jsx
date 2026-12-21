import React, { useEffect, useMemo, useState } from "react";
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
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Paper,
  Select,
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
  Alert,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import AddIcon from "@mui/icons-material/Add";
import {
  PieChart,
  Pie,
  Cell,
  ResponsiveContainer,
  Tooltip as RTooltip,
  Legend,
} from "recharts";
import {
  fetchJudgeRuns,
  fetchJudgeRunDetail,
  fetchImportsForJudge,
  fetchTemplates,
  fetchTraceContext,
  fetchPromptVersions,
  createPromptVersion,
  updatePromptVersion,
  deletePromptVersion,
  comparePromptVersions,
  scoreTraces,
  clearSelectedJudgeRun,
  clearFaithResult,
  clearHallResult,
  clearPrecisionResult,
  clearHierarchicalResult,
  clearReliabilityResult,
  clearAgreementResult,
  clearTraceContext,
  clearPromptCompareResult,
} from "../../Redux/Slice/JudgeSlice";
import {
  BUCKET_COLORS,
  bucketOf,
  buildPieData,
  computeDetailStats,
  DEFAULT_COMPARE_FORM,
  DEFAULT_PROMPT_FORM,
  DEFAULT_RUN_FORM,
  deltaTrendColor,
  fmtPct,
  fmtScore,
  formatSignedDelta,
  isCompareFormValid,
  winnerChipColor,
  winnerChipLabel,
} from "./judgeHelpers";
import JudgeTraceDetailDialog from "./JudgeTraceDetailDialog";

function useJudgeDashboardBootstrap(dispatch) {
  useEffect(() => {
    dispatch(fetchJudgeRuns(100));
    dispatch(fetchImportsForJudge());
    dispatch(fetchTemplates());
    dispatch(fetchPromptVersions());
  }, [dispatch]);
}

export default function JudgeRunsTab() {
  const dispatch = useDispatch();
  const {
    runs,
    selectedRun,
    imports,
    templates,
    loading,
    detailLoading,
    sweepRunning,
    error,
    promptVersions,
    promptCompareRunning,
    promptCompareResult,
  } = useSelector((state) => state.judge);

  const [probeFilter, setProbeFilter] = useState(true);
  const [newRunOpen, setNewRunOpen] = useState(false);
  const [runForm, setRunForm] = useState(DEFAULT_RUN_FORM);
  const [selectedTrace, setSelectedTrace] = useState(null); // trace-detail drilldown
  const [promptDialogOpen, setPromptDialogOpen] = useState(false);
  const [promptEditingId, setPromptEditingId] = useState(null);
  const [promptForm, setPromptForm] = useState(DEFAULT_PROMPT_FORM);
  const [compareDialogOpen, setCompareDialogOpen] = useState(false);
  const [compareForm, setCompareForm] = useState(DEFAULT_COMPARE_FORM);

  useJudgeDashboardBootstrap(dispatch);

  // R3 (lifecycle break #4): hand-off from the Trace Browser's "Score this
  // import" button. When we arrive with ?judge_import_id=<id>, pre-open the
  // New Run dialog scoped to that import so the user doesn't have to leave
  // Ground Truth, come here, and re-find their import in a dropdown.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const importId = params.get("judge_import_id");
    if (importId) {
      setRunForm((f) => ({ ...f, import_id: importId }));
      setNewRunOpen(true);
    }
  }, []);

  const handleRefresh = () => dispatch(fetchJudgeRuns(100));

  const handleSelectRun = (runId) => dispatch(fetchJudgeRunDetail(runId));
  const handleCloseDetail = () => dispatch(clearSelectedJudgeRun());

  const handleStartRun = async () => {
    const params = {
      importId: runForm.import_id,
      criterion: runForm.criterion,
      runName: runForm.run_name || undefined,
    };
    if (runForm.limit && !Number.isNaN(+runForm.limit)) {
      params.limit = +runForm.limit;
    }
    if (runForm.rubric) {
      params.rubric = runForm.rubric;
    }
    setNewRunOpen(false);
    const action = await dispatch(scoreTraces(params));
    if (action.meta.requestStatus === "fulfilled") {
      dispatch(fetchJudgeRuns(100));
      const runId = action.payload?.summary?.run_id;
      if (runId) dispatch(fetchJudgeRunDetail(runId));
    }
  };

  const handleTemplateSelect = (id) => {
    if (!id) {
      setRunForm({ ...runForm, template_id: "", rubric: null });
      return;
    }
    const t = templates.find((x) => x._id === id);
    if (!t) return;
    setRunForm({
      ...runForm,
      template_id: id,
      criterion: t.criterion || runForm.criterion,
      rubric: t.rubric || null,
      run_name:
        runForm.run_name ||
        `${t.name} — ${new Date().toISOString().slice(0, 10)}`,
    });
  };

  const handleOpenTraceDetail = (trace) => {
    setSelectedTrace(trace);
    dispatch(clearFaithResult());
    dispatch(clearHallResult());
    dispatch(clearPrecisionResult());
    dispatch(clearHierarchicalResult());
    dispatch(clearReliabilityResult());
    dispatch(clearAgreementResult());
    dispatch(clearTraceContext());
    if (trace?.trace_id) {
      dispatch(fetchTraceContext(trace.trace_id));
    }
  };

  const handleCloseTraceDetail = () => {
    setSelectedTrace(null);
    dispatch(clearFaithResult());
    dispatch(clearHallResult());
    dispatch(clearPrecisionResult());
    dispatch(clearHierarchicalResult());
    dispatch(clearReliabilityResult());
    dispatch(clearAgreementResult());
    dispatch(clearTraceContext());
  };

  // --- Prompt versions (ADR-020 Phase 3) ---
  const openNewPromptDialog = () => {
    setPromptEditingId(null);
    setPromptForm(DEFAULT_PROMPT_FORM);
    setPromptDialogOpen(true);
  };

  const openEditPromptDialog = (v) => {
    setPromptEditingId(v._id);
    setPromptForm({
      name: v.name || "",
      version: v.version || "",
      prompt_text: v.prompt_text || "",
      model_hint: v.model_hint || "",
      notes: v.notes || "",
    });
    setPromptDialogOpen(true);
  };

  const handleSavePromptVersion = async () => {
    if (!promptForm.prompt_text.trim()) return;
    const payload = {
      name: promptForm.name.trim(),
      version: promptForm.version.trim(),
      prompt_text: promptForm.prompt_text,
      model_hint: promptForm.model_hint.trim(),
      notes: promptForm.notes,
    };
    if (promptEditingId) {
      await dispatch(
        updatePromptVersion({ id: promptEditingId, payload })
      );
    } else {
      await dispatch(createPromptVersion(payload));
    }
    setPromptDialogOpen(false);
  };

  const handleDeletePromptVersion = (id) => {
    if (!window.confirm("Delete this prompt version?")) return;
    dispatch(deletePromptVersion(id));
  };

  const openCompareDialog = () => {
    dispatch(clearPromptCompareResult());
    setCompareDialogOpen(true);
  };

  const handleRunCompare = () => {
    if (!isCompareFormValid(compareForm, promptCompareRunning)) return;
    dispatch(
      comparePromptVersions({
        importId: compareForm.import_id,
        versionAId: compareForm.version_a_id,
        versionBId: compareForm.version_b_id,
        criterion: compareForm.criterion,
        maxTraces: Number(compareForm.max_traces) || 20,
      })
    );
  };

  const detailStats = useMemo(
    () => computeDetailStats(selectedRun, probeFilter),
    [selectedRun, probeFilter]
  );

  const pieData = useMemo(() => buildPieData(detailStats), [detailStats]);

  return (
    <Box sx={{ p: 3 }}>
      <Box
        sx={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          mb: 2,
        }}
      >
        <Box>
          <Typography variant="h5" fontWeight="bold">
            LLM-as-Judge
          </Typography>
          <Typography variant="body2" color="text.secondary">
            ADR-020 — custom-criterion + rubric + template scoring with
            per-trace faithfulness/hallucination drill-down (ADR-019)
          </Typography>
        </Box>
        <Box sx={{ display: "flex", gap: 1 }}>
          <Button
            startIcon={<RefreshIcon />}
            onClick={handleRefresh}
            disabled={loading}
            variant="outlined"
          >
            Refresh
          </Button>
          <Button
            startIcon={<AddIcon />}
            onClick={() => setNewRunOpen(true)}
            disabled={sweepRunning}
            variant="contained"
          >
            New Run
          </Button>
        </Box>
      </Box>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => {}}>
          {typeof error === "string" ? error : JSON.stringify(error)}
        </Alert>
      )}

      {sweepRunning && (
        <Alert severity="info" sx={{ mb: 2 }} icon={<CircularProgress size={16} />}>
          Judge sweep running — this can take 1–3 minutes for 50 traces. The
          run will appear in the list when complete.
        </Alert>
      )}

      {/* --- Run history --- */}
      <Card sx={{ mb: 3 }}>
        <CardContent>
          <Typography variant="subtitle1" fontWeight={600} sx={{ mb: 1 }}>
            Run history ({runs.length})
          </Typography>
          {loading && (
            <Box sx={{ display: "flex", justifyContent: "center", p: 3 }}>
              <CircularProgress size={24} />
            </Box>
          )}
          {!loading && runs.length === 0 && (
            <Typography variant="body2" color="text.secondary">
              No judge runs yet. Click <b>New Run</b> to score an imported
              trace batch against a criterion.
            </Typography>
          )}
          {!loading && runs.length > 0 && (
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Run ID</TableCell>
                    <TableCell>Name</TableCell>
                    <TableCell>Criterion</TableCell>
                    <TableCell align="right">N</TableCell>
                    <TableCell align="right">Mean</TableCell>
                    <TableCell align="right">Pass rate</TableCell>
                    <TableCell>Created</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {runs.map((r) => (
                    <TableRow
                      key={r.run_id}
                      hover
                      sx={{ cursor: "pointer" }}
                      onClick={() => handleSelectRun(r.run_id)}
                    >
                      <TableCell>
                        <code style={{ fontSize: 12 }}>{r.run_id}</code>
                      </TableCell>
                      <TableCell>{r.run_name || "—"}</TableCell>
                      <TableCell
                        sx={{
                          maxWidth: 320,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        <Tooltip title={r.criterion || ""}>
                          <span>{r.criterion}</span>
                        </Tooltip>
                      </TableCell>
                      <TableCell align="right">
                        {r.scored ?? "—"}/{r.total ?? "—"}
                      </TableCell>
                      <TableCell align="right">{fmtScore(r.mean)}</TableCell>
                      <TableCell align="right">{fmtPct(r.pass_rate)}</TableCell>
                      <TableCell sx={{ fontSize: 12 }}>
                        {r.created_at
                          ? new Date(r.created_at).toLocaleString()
                          : "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </CardContent>
      </Card>

      {/* --- Prompt versions (ADR-020 Phase 3: A/B testing) --- */}
      <Card sx={{ mb: 3 }}>
        <CardContent>
          <Box
            sx={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              mb: 1,
            }}
          >
            <Box>
              <Typography variant="subtitle1" fontWeight={600}>
                Judge prompt versions ({promptVersions.length})
              </Typography>
              <Typography variant="caption" color="text.secondary">
                Store alternate system prompts and A/B-test them on the same
                import to compare agreement + mean score.
              </Typography>
            </Box>
            <Box sx={{ display: "flex", gap: 1 }}>
              <Button
                size="small"
                variant="outlined"
                disabled={promptVersions.length < 2 || imports.length === 0}
                onClick={openCompareDialog}
              >
                Compare A/B
              </Button>
              <Button
                size="small"
                variant="contained"
                startIcon={<AddIcon />}
                onClick={openNewPromptDialog}
              >
                New version
              </Button>
            </Box>
          </Box>
          {promptVersions.length === 0 ? (
            <Typography variant="body2" color="text.secondary">
              No prompt versions yet. Create one to run A/B comparisons against
              the default judge prompt.
            </Typography>
          ) : (
            <TableContainer component={Paper} variant="outlined">
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>Name</TableCell>
                    <TableCell>Version</TableCell>
                    <TableCell>Model hint</TableCell>
                    <TableCell>Notes</TableCell>
                    <TableCell>Created</TableCell>
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {promptVersions.map((v) => (
                    <TableRow key={v._id} hover>
                      <TableCell>{v.name}</TableCell>
                      <TableCell>
                        <Chip size="small" label={v.version} />
                      </TableCell>
                      <TableCell sx={{ fontSize: 12 }}>
                        {v.model_hint || "—"}
                      </TableCell>
                      <TableCell
                        sx={{
                          maxWidth: 320,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        <Tooltip title={v.notes || ""}>
                          <span>{v.notes || "—"}</span>
                        </Tooltip>
                      </TableCell>
                      <TableCell sx={{ fontSize: 12 }}>
                        {v.created_at
                          ? new Date(v.created_at).toLocaleString()
                          : "—"}
                      </TableCell>
                      <TableCell align="right">
                        <Button
                          size="small"
                          onClick={() => openEditPromptDialog(v)}
                        >
                          Edit
                        </Button>
                        <Button
                          size="small"
                          color="error"
                          onClick={() => handleDeletePromptVersion(v._id)}
                        >
                          Delete
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </CardContent>
      </Card>

      {/* --- Prompt version create/edit dialog --- */}
      <Dialog
        open={promptDialogOpen}
        onClose={() => setPromptDialogOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>
          {promptEditingId ? "Edit prompt version" : "New prompt version"}
        </DialogTitle>
        <DialogContent dividers>
          <Box sx={{ display: "flex", flexDirection: "column", gap: 2, mt: 1 }}>
            <TextField
              label="Name"
              value={promptForm.name}
              onChange={(e) =>
                setPromptForm({ ...promptForm, name: e.target.value })
              }
              helperText="e.g. 'gtm-strict', 'closer-focused'. Group versions with the same name."
              fullWidth
            />
            <TextField
              label="Version tag"
              value={promptForm.version}
              onChange={(e) =>
                setPromptForm({ ...promptForm, version: e.target.value })
              }
              helperText="e.g. 'v1', 'v2-adds-examples'. Auto-generated if blank."
              fullWidth
            />
            <TextField
              label="System prompt"
              value={promptForm.prompt_text}
              onChange={(e) =>
                setPromptForm({ ...promptForm, prompt_text: e.target.value })
              }
              multiline
              minRows={8}
              fullWidth
              required
              helperText="The system prompt the judge uses. The CRITERION / REQUEST / RESPONSE user template is applied automatically on top of this."
            />
            <TextField
              label="Model hint (optional)"
              value={promptForm.model_hint}
              onChange={(e) =>
                setPromptForm({ ...promptForm, model_hint: e.target.value })
              }
              helperText="Intended judge model for this prompt (informational only)."
              fullWidth
            />
            <TextField
              label="Notes"
              value={promptForm.notes}
              onChange={(e) =>
                setPromptForm({ ...promptForm, notes: e.target.value })
              }
              multiline
              minRows={2}
              fullWidth
              helperText="What changed vs. prior versions; when to use."
            />
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPromptDialogOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleSavePromptVersion}
            disabled={!promptForm.prompt_text.trim()}
          >
            {promptEditingId ? "Save" : "Create"}
          </Button>
        </DialogActions>
      </Dialog>

      {/* --- Prompt-version A/B compare dialog --- */}
      <Dialog
        open={compareDialogOpen}
        onClose={() => setCompareDialogOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>Compare prompt versions (A/B)</DialogTitle>
        <DialogContent dividers>
          <Box sx={{ display: "flex", flexDirection: "column", gap: 2, mt: 1 }}>
            <FormControl fullWidth>
              <InputLabel>Import batch</InputLabel>
              <Select
                label="Import batch"
                value={compareForm.import_id}
                onChange={(e) =>
                  setCompareForm({ ...compareForm, import_id: e.target.value })
                }
              >
                {imports.map((imp) => {
                  const importId = imp._id ?? imp.import_id;
                  const importName = imp.import_name ?? imp.batch_name ?? importId;
                  const traceCount = imp.count ?? imp.trace_count;
                  return (
                    <MenuItem key={importId} value={importId}>
                      {importName} ({traceCount ?? "?"})
                    </MenuItem>
                  );
                })}
              </Select>
            </FormControl>
            <Box sx={{ display: "flex", gap: 2 }}>
              <FormControl fullWidth>
                <InputLabel>Version A</InputLabel>
                <Select
                  label="Version A"
                  value={compareForm.version_a_id}
                  onChange={(e) =>
                    setCompareForm({
                      ...compareForm,
                      version_a_id: e.target.value,
                    })
                  }
                >
                  {promptVersions.map((v) => (
                    <MenuItem key={v._id} value={v._id}>
                      {v.name} — {v.version}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <FormControl fullWidth>
                <InputLabel>Version B</InputLabel>
                <Select
                  label="Version B"
                  value={compareForm.version_b_id}
                  onChange={(e) =>
                    setCompareForm({
                      ...compareForm,
                      version_b_id: e.target.value,
                    })
                  }
                >
                  {promptVersions.map((v) => (
                    <MenuItem
                      key={v._id}
                      value={v._id}
                      disabled={v._id === compareForm.version_a_id}
                    >
                      {v.name} — {v.version}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            </Box>
            <TextField
              label="Criterion"
              value={compareForm.criterion}
              onChange={(e) =>
                setCompareForm({ ...compareForm, criterion: e.target.value })
              }
              multiline
              minRows={3}
              fullWidth
            />
            <TextField
              label="Max traces"
              type="number"
              value={compareForm.max_traces}
              onChange={(e) =>
                setCompareForm({ ...compareForm, max_traces: e.target.value })
              }
              helperText="Cost control — each trace is scored twice (once per prompt)."
              size="small"
            />
            {promptCompareRunning && (
              <Alert
                severity="info"
                icon={<CircularProgress size={16} />}
              >
                Running A/B comparison — 2× judge calls per trace. 20 traces ≈
                2 min.
              </Alert>
            )}
            {promptCompareResult && !promptCompareResult.error && (
              <Paper variant="outlined" sx={{ p: 2 }}>
                <Typography variant="subtitle2" gutterBottom>
                  Result — {promptCompareResult.n_valid} traces scored on both
                  prompts ({promptCompareResult.skipped} skipped)
                </Typography>
                <Box sx={{ display: "flex", gap: 3, flexWrap: "wrap", mb: 2 }}>
                  <Stat
                    label={`Mean A (${promptCompareResult.version_a.name})`}
                    value={fmtScore(promptCompareResult.mean_a)}
                  />
                  <Stat
                    label={`Mean B (${promptCompareResult.version_b.name})`}
                    value={fmtScore(promptCompareResult.mean_b)}
                  />
                  <Stat
                    label="Δ (B−A)"
                    value={
                      promptCompareResult.mean_delta == null
                        ? "—"
                        : formatSignedDelta(promptCompareResult.mean_delta)
                    }
                    color={deltaTrendColor(promptCompareResult.mean_delta)}
                  />
                  <Stat
                    label="Pass A"
                    value={fmtPct(promptCompareResult.pass_rate_a)}
                  />
                  <Stat
                    label="Pass B"
                    value={fmtPct(promptCompareResult.pass_rate_b)}
                  />
                  <Stat
                    label="Binary agreement"
                    value={fmtPct(promptCompareResult.binary_agreement_rate)}
                  />
                </Box>
                <Box sx={{ mb: 1 }}>
                  <Chip
                    size="small"
                    color={winnerChipColor(promptCompareResult.winner)}
                    label={winnerChipLabel(
                      promptCompareResult.winner,
                      promptCompareResult.version_a,
                      promptCompareResult.version_b
                    )}
                  />
                </Box>
                <TableContainer
                  component={Paper}
                  variant="outlined"
                  sx={{ maxHeight: 280 }}
                >
                  <Table size="small" stickyHeader>
                    <TableHead>
                      <TableRow>
                        <TableCell>Trace</TableCell>
                        <TableCell align="right">A</TableCell>
                        <TableCell align="right">B</TableCell>
                        <TableCell align="right">Δ</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {promptCompareResult.per_trace.map((p) => (
                        <TableRow key={p.trace_id}>
                          <TableCell sx={{ fontSize: 11 }}>
                            <code>{p.trace_id}</code>
                          </TableCell>
                          <TableCell align="right">
                            {fmtScore(p.score_a)}
                          </TableCell>
                          <TableCell align="right">
                            {fmtScore(p.score_b)}
                          </TableCell>
                          <TableCell
                            align="right"
                            sx={{ color: deltaTrendColor(p.delta) }}
                          >
                            {p.delta == null
                              ? "—"
                              : formatSignedDelta(p.delta)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
              </Paper>
            )}
            {promptCompareResult?.error && (
              <Alert severity="warning">{promptCompareResult.error}</Alert>
            )}
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCompareDialogOpen(false)}>Close</Button>
          <Button
            variant="contained"
            onClick={handleRunCompare}
            disabled={
              !isCompareFormValid(compareForm, promptCompareRunning)
            }
          >
            Run A/B
          </Button>
        </DialogActions>
      </Dialog>

      {/* --- Run detail dialog --- */}
      <Dialog
        open={!!selectedRun || detailLoading}
        onClose={handleCloseDetail}
        maxWidth="lg"
        fullWidth
      >
        <DialogTitle>
          <Box
            sx={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
            }}
          >
            <Box>
              <Typography variant="h6">
                {selectedRun?.run_name || selectedRun?.run_id || "Run detail"}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {selectedRun?.run_id}
              </Typography>
            </Box>
            <FormControlLabel
              control={
                <Switch
                  checked={probeFilter}
                  onChange={(e) => setProbeFilter(e.target.checked)}
                />
              }
              label="Filter health-check probes"
            />
          </Box>
        </DialogTitle>
        <DialogContent dividers>
          {detailLoading && (
            <Box sx={{ display: "flex", justifyContent: "center", p: 4 }}>
              <CircularProgress />
            </Box>
          )}
          {!detailLoading && selectedRun && (
            <>
              <Box sx={{ mb: 2 }}>
                <Typography variant="body2" color="text.secondary">
                  <b>Criterion:</b> {selectedRun.criterion}
                </Typography>
                <Typography variant="body2" color="text.secondary">
                  <b>Model:</b> {selectedRun.model}
                </Typography>
              </Box>

              {detailStats && (
                <Box
                  sx={{
                    display: "grid",
                    gridTemplateColumns: { xs: "1fr", md: "1fr 1fr" },
                    gap: 2,
                    mb: 3,
                  }}
                >
                  {/* Summary stats */}
                  <Card variant="outlined">
                    <CardContent>
                      <Typography variant="subtitle2" sx={{ mb: 1 }}>
                        Summary
                        {probeFilter && detailStats.probesFiltered > 0 && (
                          <Chip
                            size="small"
                            label={`${detailStats.probesFiltered} probes filtered`}
                            sx={{ ml: 1 }}
                          />
                        )}
                      </Typography>
                      <Box
                        sx={{
                          display: "grid",
                          gridTemplateColumns: "repeat(3, 1fr)",
                          gap: 2,
                        }}
                      >
                        <Stat label="Traces" value={detailStats.total} />
                        <Stat label="Scored" value={detailStats.scored.length} />
                        <Stat label="Mean" value={fmtScore(detailStats.mean)} />
                        <Stat
                          label="Pass (≥0.75)"
                          value={fmtPct(detailStats.passRate)}
                          color={BUCKET_COLORS.excellent}
                        />
                        <Stat
                          label="Fail (<0.25)"
                          value={fmtPct(detailStats.failRate)}
                          color={BUCKET_COLORS.fail}
                        />
                        <Stat
                          label="Unscored"
                          value={detailStats.buckets.unscored}
                        />
                      </Box>
                    </CardContent>
                  </Card>

                  {/* Distribution chart */}
                  <Card variant="outlined">
                    <CardContent>
                      <Typography variant="subtitle2" sx={{ mb: 1 }}>
                        Score distribution
                      </Typography>
                      <Box sx={{ height: 200 }}>
                        {pieData.length > 0 ? (
                          <ResponsiveContainer width="100%" height="100%">
                            <PieChart>
                              <Pie
                                data={pieData}
                                dataKey="value"
                                nameKey="name"
                                cx="50%"
                                cy="50%"
                                outerRadius={70}
                                label={(e) => `${e.name}: ${e.value}`}
                              >
                                {pieData.map((d) => (
                                  <Cell key={d.name} fill={d.color} />
                                ))}
                              </Pie>
                              <RTooltip />
                              <Legend />
                            </PieChart>
                          </ResponsiveContainer>
                        ) : (
                          <Typography variant="body2" color="text.secondary">
                            No data
                          </Typography>
                        )}
                      </Box>
                    </CardContent>
                  </Card>
                </Box>
              )}

              {/* --- Per-trace drill-down --- */}
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                Traces ({detailStats?.rows.length ?? 0})
              </Typography>
              <TableContainer component={Paper} variant="outlined">
                <Table size="small" stickyHeader>
                  <TableHead>
                    <TableRow>
                      <TableCell>Trace ID</TableCell>
                      <TableCell align="right">Score</TableCell>
                      <TableCell>Bucket</TableCell>
                      <TableCell>Judge reason</TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {(detailStats?.rows ?? []).map((row) => {
                      const bucket = bucketOf(row.score);
                      return (
                        <TableRow
                          key={row.trace_id}
                          hover
                          sx={{ cursor: "pointer" }}
                          onClick={() => handleOpenTraceDetail(row)}
                        >
                          <TableCell>
                            <code style={{ fontSize: 11 }}>
                              {row.trace_id?.slice(0, 20) ?? "—"}
                            </code>
                          </TableCell>
                          <TableCell align="right">
                            {fmtScore(row.score)}
                          </TableCell>
                          <TableCell>
                            <Chip
                              size="small"
                              label={bucket}
                              sx={{
                                bgcolor: BUCKET_COLORS[bucket],
                                color: "#fff",
                                textTransform: "capitalize",
                              }}
                            />
                          </TableCell>
                          <TableCell
                            sx={{
                              maxWidth: 500,
                              fontSize: 12,
                            }}
                          >
                            <Tooltip title={row.reason || ""}>
                              <span>{row.reason}</span>
                            </Tooltip>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </TableContainer>
            </>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={handleCloseDetail}>Close</Button>
        </DialogActions>
      </Dialog>

      {/* --- Trace-detail drill-down (ADR-019 faithfulness + hallucination) --- */}
      {selectedTrace && (
        <JudgeTraceDetailDialog
          key={selectedTrace.trace_id}
          trace={selectedTrace}
          onClose={handleCloseTraceDetail}
        />
      )}

      {/* --- New run dialog --- */}
      <Dialog
        open={newRunOpen}
        onClose={() => setNewRunOpen(false)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>New judge run</DialogTitle>
        <DialogContent dividers>
          <Box sx={{ display: "flex", flexDirection: "column", gap: 2, mt: 1 }}>
            <FormControl fullWidth>
              <InputLabel>Import batch</InputLabel>
              <Select
                label="Import batch"
                value={runForm.import_id}
                onChange={(e) =>
                  setRunForm({ ...runForm, import_id: e.target.value })
                }
              >
                {imports.length === 0 && (
                  <MenuItem disabled>No imports yet</MenuItem>
                )}
                {imports.map((imp) => {
                  const importId = imp._id ?? imp.import_id;
                  const importName = imp.import_name ?? imp.batch_name ?? importId;
                  const traceCount = imp.count ?? imp.trace_count;
                  return (
                    <MenuItem key={importId} value={importId}>
                      {importName} ({traceCount ?? "?"})
                    </MenuItem>
                  );
                })}
              </Select>
            </FormControl>
            <FormControl fullWidth>
              <InputLabel>Template (optional)</InputLabel>
              <Select
                label="Template (optional)"
                value={runForm.template_id}
                onChange={(e) => handleTemplateSelect(e.target.value)}
              >
                <MenuItem value="">
                  <em>— Custom criterion —</em>
                </MenuItem>
                {templates.map((t) => (
                  <MenuItem key={t._id} value={t._id}>
                    {t.name}
                    {t.is_default && (
                      <Chip
                        size="small"
                        label="default"
                        sx={{ ml: 1, height: 18 }}
                      />
                    )}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <TextField
              label="Criterion"
              value={runForm.criterion}
              onChange={(e) =>
                setRunForm({ ...runForm, criterion: e.target.value })
              }
              multiline
              minRows={3}
              fullWidth
              helperText={
                runForm.rubric
                  ? "Rubric attached — judge will pick a level and normalize to 0–1."
                  : "The rubric the judge scores against (0.0–1.0)."
              }
            />
            {runForm.rubric && (
              <Paper variant="outlined" sx={{ p: 1.5, bgcolor: "grey.50" }}>
                <Typography variant="caption" color="text.secondary">
                  Rubric scale: {runForm.rubric.scale?.join(" → ") || "—"}
                </Typography>
                <Box sx={{ mt: 1 }}>
                  {Object.entries(runForm.rubric.levels || {}).map(
                    ([lvl, desc]) => (
                      <Typography
                        key={lvl}
                        variant="caption"
                        display="block"
                        sx={{ fontSize: 11 }}
                      >
                        <b>{lvl}:</b> {desc}
                      </Typography>
                    )
                  )}
                </Box>
              </Paper>
            )}
            <TextField
              label="Run name (optional)"
              value={runForm.run_name}
              onChange={(e) =>
                setRunForm({ ...runForm, run_name: e.target.value })
              }
              fullWidth
            />
            <TextField
              label="Trace limit (optional)"
              value={runForm.limit}
              onChange={(e) =>
                setRunForm({ ...runForm, limit: e.target.value })
              }
              type="number"
              size="small"
              fullWidth
              helperText="Blank = score all traces in the import."
            />
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setNewRunOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            onClick={handleStartRun}
            disabled={!runForm.import_id || !runForm.criterion.trim()}
          >
            Start run
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

function Stat({ label, value, color }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="h6" sx={{ color: color || "inherit" }}>
        {value}
      </Typography>
    </Box>
  );
}
