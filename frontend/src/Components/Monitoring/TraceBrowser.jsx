import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Alert,
  Autocomplete,
  Box,
  Button,
  Card,
  CardContent,
  Checkbox,
  Chip,
  CircularProgress,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Snackbar,
  Switch,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import CheckBoxOutlineBlankIcon from "@mui/icons-material/CheckBoxOutlineBlank";
import CheckBoxIcon from "@mui/icons-material/CheckBox";
import SearchIcon from "@mui/icons-material/Search";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import VisibilityIcon from "@mui/icons-material/Visibility";
import RefreshIcon from "@mui/icons-material/Refresh";
import TransformIcon from "@mui/icons-material/Transform";
import ScienceIcon from "@mui/icons-material/Science";
import FactCheckIcon from "@mui/icons-material/FactCheck";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import GavelIcon from "@mui/icons-material/Gavel";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import {
  fetchExperiments,
  searchTraces,
  importTraces,
  fetchImports,
  fetchImportedTraces,
  fetchTraceDetail,
  convertToGroundTruth,
  convertToScenarios,
  clearSelectedTrace,
  clearLastResults,
  detectTraceFormat,
  importUploadedTraces,
  clearDetectedFormat,
  fetchUcFormats,
  ucDescribe,
  ucImport,
  ucImportUpload,
} from "../../Redux/Slice/TraceSlice";
import { fetchCollections } from "../../Redux/Slice/DatastoreSlice";
import { fetchAgentDefinitions } from "../../Redux/Slice/SimulationSlice";
import {
  evaluateImportFaithfulness,
  clearImportEvalResult,
} from "../../Redux/Slice/JudgeSlice";
import TraceViewerPanel from "./TraceViewerPanel";
import { formatTraceCost } from "./mlflowTraceAdapter";
import SessionReplayPanel from "./SessionReplayPanel";
import {
  markTraceAsSession,
  fetchAgentSessions,
  fetchSessionDetail,
  deleteAgentSession,
  clearActiveSession,
  clearLastMarkResult,
} from "../../Redux/Slice/SessionSlice";
import DeleteOutlineIcon from "@mui/icons-material/DeleteOutline";
import PlayCircleOutlineIcon from "@mui/icons-material/PlayCircleOutline";

function formatTokenUsage(tokenUsage) {
  if (typeof tokenUsage === "object") {
    return tokenUsage?.total_tokens ?? JSON.stringify(tokenUsage);
  }
  return tokenUsage ?? "-";
}

function buildImportPayload(lastImportResult) {
  if (lastImportResult?.status === "imported") {
    return lastImportResult;
  }
  if (lastImportResult?.result?.status === "imported") {
    return lastImportResult.result;
  }
  return null;
}

function buildAutoEvalSuffix(autoEval) {
  if (!autoEval?.triggered) return "";
  if (autoEval.error) {
    return ` · auto-eval failed: ${autoEval.error}`;
  }
  const means = autoEval.summary?.means || {};
  const evalParts = Object.entries(means).map(
    ([k, v]) => `${k} μ=${Number(v.mean).toFixed(3)}`
  );
  if (evalParts.length) {
    return ` · auto-eval: ${evalParts.join(" · ")}`;
  }
  return " · auto-eval ran (no scored results)";
}

function SessionsTabPanel({ sessions, onRefresh, onOpenSession, onDeleteSession }) {
  return (
    <Box sx={{ py: 2 }}>
      <Box sx={{ display: "flex", alignItems: "center", mb: 2 }}>
        <Typography variant="h6" fontWeight={600}>
          Review Sessions
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ ml: 2, flex: 1 }}>
          Bookmarked traces that reviewers are stepping through with annotations.
          Mark a session from the trace viewer's "Mark as session" button.
        </Typography>
        <Button size="small" startIcon={<RefreshIcon />} onClick={onRefresh}>
          Refresh
        </Button>
      </Box>
      {sessions.length === 0 ? (
        <Alert severity="info">
          No sessions yet. Open any imported trace and click "Mark as session"
          to start a reviewable replay.
        </Alert>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Session</TableCell>
                <TableCell>Trace</TableCell>
                <TableCell>Status</TableCell>
                <TableCell align="right">Progress</TableCell>
                <TableCell>Created by</TableCell>
                <TableCell>Created at</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {sessions.map((s) => {
                const total = s.total_steps ?? (s.step_order?.length || 0);
                const annotated = s.annotated_steps ?? 0;
                return (
                  <TableRow key={s.session_id} hover>
                    <TableCell>
                      <Typography variant="body2" fontWeight={600}>
                        {s.session_name || s.session_id}
                      </Typography>
                      {s.notes && (
                        <Typography variant="caption" color="text.secondary" noWrap>
                          {s.notes}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption" sx={{ fontFamily: "monospace" }}>
                        {String(s.trace_id).slice(0, 40)}
                        {String(s.trace_id).length > 40 ? "…" : ""}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={s.status}
                        color={s.status === "complete" ? "success" : "default"}
                        variant={s.status === "complete" ? "filled" : "outlined"}
                      />
                    </TableCell>
                    <TableCell align="right">
                      <Typography variant="body2">
                        {annotated} / {total}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption" color="text.secondary">
                        {s.created_by || "—"}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Typography variant="caption" color="text.secondary">
                        {s.created_at
                          ? new Date(s.created_at).toLocaleString()
                          : "—"}
                      </Typography>
                    </TableCell>
                    <TableCell align="right">
                      <Tooltip title="Open replay">
                        <IconButton size="small" onClick={() => onOpenSession(s.session_id)}>
                          <PlayCircleOutlineIcon />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Delete session">
                        <IconButton
                          size="small"
                          onClick={() => onDeleteSession(s.session_id)}
                        >
                          <DeleteOutlineIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );
}

const TraceBrowser = ({ onBack, onConvertComplete }) => {
  const dispatch = useDispatch();
  const {
    experiments,
    searchResults,
    imports,
    importedTraces,
    selectedTrace,
    loading,
    searchLoading,
    importLoading,
    error,
    lastImportResult,
    lastConvertResult,
  } = useSelector((state) => state.traces);
  const collectionList = useSelector((state) => state.collection?.list || []);
  const agentDefinitions = useSelector((state) => state.simulation?.agentDefinitions || []);
  const importEvalRunning = useSelector((state) => state.judge?.importEvalRunning || false);
  const importEvalResult = useSelector((state) => state.judge?.importEvalResult || null);
  const detectedFormat = useSelector((state) => state.traces?.detectedFormat || null);
  const detecting = useSelector((state) => state.traces?.detecting || false);
  // Generic UC-table import
  const ucFormats = useSelector((state) => state.traces?.ucFormats || []);
  const ucDescribeResult = useSelector((state) => state.traces?.ucDescribeResult || null);
  const ucDescribing = useSelector((state) => state.traces?.ucDescribing || false);
  const ucImporting = useSelector((state) => state.traces?.ucImporting || false);
  const ucImportResult = useSelector((state) => state.traces?.ucImportResult || null);

  const [viewMode, setViewMode] = useState("list"); // "list" | "detail"
  const [tab, setTab] = useState(0);
  const [selectedExperiments, setSelectedExperiments] = useState([]);
  const [filterString, setFilterString] = useState("");
  const [maxResults, setMaxResults] = useState(50);
  const [importName, setImportName] = useState("");
  const [autoEvalOnImport, setAutoEvalOnImport] = useState(false);
  const [selectedImportId, setSelectedImportId] = useState("");
  const [convertDialog, setConvertDialog] = useState({ open: false, type: null });
  const [convertTarget, setConvertTarget] = useState("");
  const [convertCollection, setConvertCollection] = useState("");
  const [convertGtMode, setConvertGtMode] = useState("agent_response");
  const [snackbar, setSnackbar] = useState({ open: false, message: "", severity: "success" });
  // Advanced filters
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [durationMinMs, setDurationMinMs] = useState("");
  const [durationMaxMs, setDurationMaxMs] = useState("");
  const [timeFrom, setTimeFrom] = useState("");
  const [timeTo, setTimeTo] = useState("");
  const [sampleSize, setSampleSize] = useState("");
  const [sampleSeed, setSampleSeed] = useState("");
  // Upload (ADR-021 Phase 3)
  const [uploadedPayload, setUploadedPayload] = useState(null);
  const [uploadedFileName, setUploadedFileName] = useState("");
  const [uploadImportName, setUploadImportName] = useState("");
  const [uploadError, setUploadError] = useState("");
  // Session recording & replay (ADR-021 Phase 3)
  const sessions = useSelector((state) => state.sessions?.sessions || []);
  const activeSession = useSelector((state) => state.sessions?.activeSession || null);
  const sessionDetailLoading = useSelector(
    (state) => state.sessions?.detailLoading || false
  );
  const sessionMarking = useSelector((state) => state.sessions?.marking || false);
  const lastMarkResult = useSelector(
    (state) => state.sessions?.lastMarkResult || null
  );
  const [sessionDialog, setSessionDialog] = useState({ open: false });
  const [sessionFormName, setSessionFormName] = useState("");
  const [sessionFormNotes, setSessionFormNotes] = useState("");

  // Generic UC-table import UI state
  const [ucFormat, setUcFormat] = useState("agentforce");
  const [ucSource, setUcSource] = useState("sql"); // "sql" | "csv"
  const [ucTable, setUcTable] = useState("");
  const [ucLimit, setUcLimit] = useState(100);
  const [ucSince, setUcSince] = useState("");
  const [ucUntil, setUcUntil] = useState("");
  const [ucSourceTag, setUcSourceTag] = useState(""); // = "Dataset name"
  const [ucFile, setUcFile] = useState(null);
  // Collection = the folder a dataset lands in (shared with Eval Studio).
  // "" = existing collection selection empty; "__new__" reveals a text field.
  const [ucCollectionId, setUcCollectionId] = useState("");
  const [ucNewCollection, setUcNewCollection] = useState("");

  useEffect(() => {
    dispatch(fetchExperiments());
    dispatch(fetchImports());
    dispatch(fetchCollections());
    dispatch(fetchAgentDefinitions());
    dispatch(fetchAgentSessions());
    dispatch(fetchUcFormats());
  }, [dispatch]);

  // When format changes, pre-fill the table with that format's default.
  useEffect(() => {
    const f = ucFormats.find((x) => x.format === ucFormat);
    if (f && !ucTable) setUcTable(f.default_table || "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ucFormats, ucFormat]);

  // Surface UC import result as a toast + refresh the imports list.
  useEffect(() => {
    if (ucImportResult?.import_id) {
      setSnackbar({
        open: true,
        message: `Imported ${ucImportResult.upserted} of ${ucImportResult.fetched} rows (${ucImportResult.format}) — skipped ${ucImportResult.skipped}`,
        severity: ucImportResult.upserted > 0 ? "success" : "warning",
      });
      dispatch(fetchImports());
    }
  }, [ucImportResult, dispatch]);

  const handleUcFormatChange = (val) => {
    setUcFormat(val);
    const f = ucFormats.find((x) => x.format === val);
    setUcTable(f?.default_table || "");
    dispatch({ type: "traces/ucDescribe/fulfilled", payload: null }); // clear preview
  };

  const handleUcPreview = () => {
    dispatch(ucDescribe({ format: ucFormat, table: ucTable }));
  };

  const handleUcImport = () => {
    // Resolve the collection folder: a picked existing one, or a freshly
    // typed name. Left blank → backend defaults collection_id = source_tag.
    const collectionId =
      ucCollectionId === "__new__"
        ? (ucNewCollection.trim() || undefined)
        : (ucCollectionId || undefined);
    if (ucSource === "csv") {
      if (!ucFile) return;
      dispatch(ucImportUpload({
        file: ucFile, format: ucFormat,
        sourceTag: ucSourceTag || undefined,
        collectionId,
      }));
    } else {
      dispatch(ucImport({
        format: ucFormat, table: ucTable || undefined,
        limit: String(ucLimit).trim() === "" ? 0 : (Number(ucLimit) || 100),
        since: ucSince || undefined,
        until: ucUntil || undefined,
        sourceTag: ucSourceTag || undefined,
        collectionId,
      }));
    }
  };

  // Surface a toast + auto-open the replay view when a mark succeeds.
  useEffect(() => {
    if (lastMarkResult?.session_id) {
      setSnackbar({
        open: true,
        message: `Session "${lastMarkResult.session_name}" created — opening replay…`,
        severity: "success",
      });
      setSessionDialog({ open: false });
      setSessionFormName("");
      setSessionFormNotes("");
      dispatch(fetchSessionDetail(lastMarkResult.session_id));
      dispatch(clearLastMarkResult());
    }
  }, [lastMarkResult, dispatch]);

  useEffect(() => {
    // Polling wraps the import result under `.result`; direct path is top-level.
    const payload = buildImportPayload(lastImportResult);
    if (payload) {
      const autoEval = payload.auto_eval;
      const evalSuffix = buildAutoEvalSuffix(autoEval);
      setSnackbar({
        open: true,
        message: `Imported ${payload.count} traces as "${payload.import_name}"${evalSuffix}`,
        severity: autoEval?.error ? "warning" : "success",
      });
      dispatch(fetchImports());
      dispatch(clearLastResults());
    }
  }, [lastImportResult, dispatch]);

  useEffect(() => {
    if (!importEvalResult) return;
    if (importEvalResult.error) {
      const err = importEvalResult.error;
      const msg =
        typeof err === "string"
          ? err
          : err?.detail || err?.message || JSON.stringify(err);
      setSnackbar({
        open: true,
        message: `Faithfulness scoring failed: ${msg}`,
        severity: "error",
      });
      dispatch(clearImportEvalResult());
      return;
    }
    const means = importEvalResult.means || {};
    const parts = Object.entries(means).map(
      ([k, v]) => `${k} μ=${Number(v.mean).toFixed(3)} (n=${v.n})`
    );
    const evalName = importEvalResult.evaluation_name
      ? ` · evaluation "${importEvalResult.evaluation_name}" (Monitoring → Drift)`
      : "";
    setSnackbar({
      open: true,
      message:
        `Scored ${importEvalResult.num_scored}/${importEvalResult.num_traces} traces — ` +
        (parts.length ? parts.join(" · ") : "no scored results") +
        evalName,
      severity: parts.length ? "success" : "warning",
    });
    dispatch(clearImportEvalResult());
  }, [importEvalResult, dispatch]);

  useEffect(() => {
    if (lastConvertResult?.status === "converted") {
      setSnackbar({
        open: true,
        message: `Converted: ${lastConvertResult.qa_pairs_created ?? lastConvertResult.scenarios_created} items created`,
        severity: "success",
      });
      const collId = convertCollection || lastConvertResult.question_set_id;
      dispatch(clearLastResults());
      setConvertDialog({ open: false, type: null });
      if (onConvertComplete && lastConvertResult.qa_pairs_created != null) {
        onConvertComplete(collId);
      }
    }
  }, [lastConvertResult, dispatch]);

  const _buildFilterParams = () => {
    const p = {};
    if (durationMinMs) p.durationMinMs = parseInt(durationMinMs);
    if (durationMaxMs) p.durationMaxMs = parseInt(durationMaxMs);
    if (timeFrom) p.timeFrom = new Date(timeFrom).toISOString();
    if (timeTo) p.timeTo = new Date(timeTo).toISOString();
    if (sampleSize) p.sampleSize = parseInt(sampleSize);
    if (sampleSeed) p.sampleSeed = parseInt(sampleSeed);
    return p;
  };

  const handleSearch = () => {
    if (selectedExperiments.length === 0) return;
    dispatch(
      searchTraces({
        experimentIds: selectedExperiments,
        filterString: filterString || undefined,
        maxResults,
        ..._buildFilterParams(),
      })
    );
  };

  const handleImport = () => {
    if (selectedExperiments.length === 0) return;
    const adv = _buildFilterParams();
    dispatch(
      importTraces({
        experiment_ids: selectedExperiments,
        filter_string: filterString || undefined,
        max_results: maxResults,
        import_name: importName || `import-${new Date().toISOString().slice(0, 19)}`,
        user_name: "",
        auto_evaluate_faithfulness: autoEvalOnImport,
        ...(adv.durationMinMs != null && { duration_min_ms: adv.durationMinMs }),
        ...(adv.durationMaxMs != null && { duration_max_ms: adv.durationMaxMs }),
        ...(adv.timeFrom && { time_from: adv.timeFrom }),
        ...(adv.timeTo && { time_to: adv.timeTo }),
        ...(adv.sampleSize != null && { sample_size: adv.sampleSize }),
        ...(adv.sampleSeed != null && { sample_seed: adv.sampleSeed }),
      })
    );
  };

  const handleViewTrace = (traceId) => {
    dispatch(fetchTraceDetail(traceId));
    setViewMode("detail");
  };

  // ADR-021 Phase 3 — file upload + auto-detection
  const handleFileUpload = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = ""; // allow re-upload of the same file
    if (!file) return;
    setUploadError("");
    setUploadedFileName(file.name);
    if (!uploadImportName) {
      setUploadImportName(file.name.replace(/\.json$/i, ""));
    }
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      setUploadedPayload(parsed);
      dispatch(detectTraceFormat(parsed));
    } catch (err) {
      setUploadedPayload(null);
      dispatch(clearDetectedFormat());
      setUploadError(`Could not parse JSON: ${err.message}`);
    }
  };

  const handleUploadImport = () => {
    if (!uploadedPayload) return;
    dispatch(
      importUploadedTraces({
        payload: uploadedPayload,
        importName: uploadImportName || `uploaded-${new Date().toISOString().slice(0, 19)}`,
        format: detectedFormat && detectedFormat !== "unknown" ? detectedFormat : undefined,
      })
    ).then(() => {
      setUploadedPayload(null);
      setUploadedFileName("");
      dispatch(clearDetectedFormat());
    });
  };

  const handleBackFromDetail = () => {
    setViewMode("list");
    dispatch(clearSelectedTrace());
  };

  // ADR-021 Phase 3 — mark the currently-open trace as a review session
  const handleOpenMarkSessionDialog = () => {
    const defaultName = selectedTrace?.trace_id
      ? `Review: ${String(selectedTrace.trace_id).slice(0, 40)}`
      : "Review session";
    setSessionFormName(defaultName);
    setSessionFormNotes("");
    setSessionDialog({ open: true });
  };

  const handleConfirmMarkSession = () => {
    if (!selectedTrace?.trace_id) return;
    dispatch(
      markTraceAsSession({
        traceId: selectedTrace.trace_id,
        sessionName: sessionFormName,
        notes: sessionFormNotes,
      })
    );
  };

  const handleOpenSession = (sessionId) => {
    dispatch(fetchSessionDetail(sessionId));
  };

  const handleCloseSession = () => {
    dispatch(clearActiveSession());
    dispatch(fetchAgentSessions());
  };

  const handleDeleteSession = (sessionId) => {
    if (!window.confirm("Delete this session? Annotations will be lost.")) return;
    dispatch(deleteAgentSession(sessionId));
  };

  const handleBrowseImport = (importId) => {
    setSelectedImportId(importId);
    dispatch(fetchImportedTraces({ importId }));
    setTab(3); // "Browse Traces" (shifted +1 after adding "Import from UC Table")
  };

  const handleScoreFaithfulness = (importId) => {
    if (!importId) return;
    dispatch(
      evaluateImportFaithfulness({
        importId,
        hallucinationMode: "contradictions",
        includePrecision: true,
      })
    );
  };

  const handleConvert = () => {
    const params = { import_id: selectedImportId };
    if (convertDialog.type === "groundtruth") {
      // question_set_id is optional now — backend auto-generates it from
      // the import when blank ("Use in Eval Studio" needs no typing).
      if (convertTarget) params.question_set_id = convertTarget;
      if (convertCollection) params.collection_id = convertCollection;
      params.groundtruth_mode = convertGtMode;
      dispatch(convertToGroundTruth(params));
    } else {
      if (!convertTarget) return;
      params.agent_definition_id = convertTarget;
      dispatch(convertToScenarios(params));
    }
  };

  // ── Tab 0: Search & Import from Databricks ──

  const renderSearchTab = () => (
    <Box sx={{ mt: 2 }}>
      <Card variant="outlined" sx={{ mb: 2 }}>
        <CardContent>
          <Typography variant="subtitle1" fontWeight="bold" gutterBottom>
            Search MLflow Experiments
          </Typography>
          <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap", alignItems: "flex-end" }}>
            <Autocomplete
              multiple
              size="small"
              sx={{ minWidth: 350 }}
              options={experiments}
              disableCloseOnSelect
              getOptionLabel={(opt) => `${opt.name} (${opt.experiment_id})`}
              value={experiments.filter((e) => selectedExperiments.includes(e.experiment_id))}
              onChange={(_, newVal) => setSelectedExperiments(newVal.map((e) => e.experiment_id))}
              isOptionEqualToValue={(opt, val) => opt.experiment_id === val.experiment_id}
              renderOption={(props, option, { selected }) => (
                <li {...props} key={option.experiment_id}>
                  <Checkbox
                    icon={<CheckBoxOutlineBlankIcon fontSize="small" />}
                    checkedIcon={<CheckBoxIcon fontSize="small" />}
                    checked={selected}
                    sx={{ mr: 1 }}
                  />
                  {option.name} ({option.experiment_id})
                </li>
              )}
              renderInput={(params) => (
                <TextField {...params} label="Experiments" placeholder="Type to search..." />
              )}
              renderTags={(value, getTagProps) =>
                value.length <= 2
                  ? value.map((opt, idx) => (
                      <Chip {...getTagProps({ index: idx })} key={opt.experiment_id} label={opt.name} size="small" />
                    ))
                  : <Chip label={`${value.length} selected`} size="small" />
              }
            />
            <TextField
              size="small"
              label="Filter (optional)"
              placeholder='e.g. status = "OK"'
              value={filterString}
              onChange={(e) => setFilterString(e.target.value)}
              sx={{ minWidth: 200 }}
            />
            <TextField
              size="small"
              label="Max results"
              type="number"
              value={maxResults}
              onChange={(e) => setMaxResults(parseInt(e.target.value) || 50)}
              sx={{ width: 120 }}
            />
            <Button
              variant="contained"
              startIcon={searchLoading ? <CircularProgress size={16} /> : <SearchIcon />}
              onClick={handleSearch}
              disabled={selectedExperiments.length === 0 || searchLoading}
            >
              Search
            </Button>
            <Tooltip title="Refresh experiments list">
              <IconButton onClick={() => dispatch(fetchExperiments())}>
                <RefreshIcon />
              </IconButton>
            </Tooltip>
            <Button
              size="small"
              variant="text"
              onClick={() => setShowAdvanced(!showAdvanced)}
              endIcon={showAdvanced ? <ExpandLessIcon /> : <ExpandMoreIcon />}
            >
              Filters
            </Button>
          </Box>

          <Collapse in={showAdvanced}>
            <Divider sx={{ my: 1.5 }} />
            <Typography variant="caption" color="text.secondary" sx={{ mb: 1, display: "block" }}>
              Duration & Time Filters
            </Typography>
            <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap", alignItems: "flex-end", mb: 1.5 }}>
              <TextField
                size="small"
                label="Min duration (ms)"
                type="number"
                value={durationMinMs}
                onChange={(e) => setDurationMinMs(e.target.value)}
                placeholder="e.g. 500"
                sx={{ width: 150 }}
              />
              <TextField
                size="small"
                label="Max duration (ms)"
                type="number"
                value={durationMaxMs}
                onChange={(e) => setDurationMaxMs(e.target.value)}
                placeholder="e.g. 10000"
                sx={{ width: 150 }}
              />
              <TextField
                size="small"
                label="From date"
                type="datetime-local"
                value={timeFrom}
                onChange={(e) => setTimeFrom(e.target.value)}
                InputLabelProps={{ shrink: true }}
                sx={{ width: 200 }}
              />
              <TextField
                size="small"
                label="To date"
                type="datetime-local"
                value={timeTo}
                onChange={(e) => setTimeTo(e.target.value)}
                InputLabelProps={{ shrink: true }}
                sx={{ width: 200 }}
              />
            </Box>
            <Typography variant="caption" color="text.secondary" sx={{ mb: 1, display: "block" }}>
              Random Sampling (stratified by duration for statistical distribution)
            </Typography>
            <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap", alignItems: "flex-end" }}>
              <TextField
                size="small"
                label="Sample size"
                type="number"
                value={sampleSize}
                onChange={(e) => setSampleSize(e.target.value)}
                placeholder="e.g. 30"
                sx={{ width: 130 }}
                helperText="Leave empty for all"
              />
              <TextField
                size="small"
                label="Random seed"
                type="number"
                value={sampleSeed}
                onChange={(e) => setSampleSeed(e.target.value)}
                placeholder="42"
                sx={{ width: 130 }}
                helperText="For reproducibility"
              />
            </Box>
          </Collapse>
        </CardContent>
      </Card>

      {/* Upload external traces (ADR-021 Phase 3 auto-detection) */}
      <Card variant="outlined" sx={{ mb: 2 }}>
        <CardContent>
          <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", mb: 1 }}>
            <Box>
              <Typography variant="subtitle1" fontWeight="bold">
                Upload trace file
              </Typography>
              <Typography variant="caption" color="text.secondary">
                LangChain / LangSmith / LangGraph runs, OpenInference OTLP spans, or SEAL MLflow exports — format is auto-detected.
              </Typography>
            </Box>
            <Box sx={{ display: "flex", gap: 1, alignItems: "center" }}>
              <Button
                variant="outlined"
                component="label"
                size="small"
                startIcon={<UploadFileIcon />}
              >
                {uploadedFileName ? "Replace file" : "Choose JSON"}
                <input hidden type="file" accept="application/json,.json" onChange={handleFileUpload} />
              </Button>
              {uploadedFileName && (
                <Chip label={uploadedFileName} size="small" onDelete={() => {
                  setUploadedPayload(null);
                  setUploadedFileName("");
                  setUploadError("");
                  dispatch(clearDetectedFormat());
                }} />
              )}
              {detecting && <CircularProgress size={16} />}
              {detectedFormat && detectedFormat !== "unknown" && (
                <Chip
                  label={`Detected: ${detectedFormat}`}
                  size="small"
                  color="info"
                  variant="outlined"
                />
              )}
              {detectedFormat === "unknown" && (
                <Chip label="Unknown format" size="small" color="warning" variant="outlined" />
              )}
            </Box>
          </Box>
          {uploadedPayload && (
            <Box sx={{ display: "flex", gap: 1, alignItems: "center", mt: 1 }}>
              <TextField
                size="small"
                label="Import name"
                value={uploadImportName}
                onChange={(e) => setUploadImportName(e.target.value)}
                sx={{ flex: 1, maxWidth: 320 }}
              />
              <Button
                variant="contained"
                color="success"
                size="small"
                onClick={handleUploadImport}
                disabled={importLoading || !detectedFormat || detectedFormat === "unknown"}
                startIcon={importLoading ? <CircularProgress size={14} /> : <CloudDownloadIcon />}
              >
                Import uploaded
              </Button>
            </Box>
          )}
          {uploadError && (
            <Alert severity="error" sx={{ mt: 1 }}>{uploadError}</Alert>
          )}
        </CardContent>
      </Card>

      {searchResults.length > 0 && (
        <Card variant="outlined">
          <CardContent>
            <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", mb: 1 }}>
              <Typography variant="subtitle1" fontWeight="bold">
                {searchResults.length} Traces Found
              </Typography>
              <Box sx={{ display: "flex", gap: 1, alignItems: "center" }}>
                <TextField
                  size="small"
                  label="Import name"
                  value={importName}
                  onChange={(e) => setImportName(e.target.value)}
                  placeholder="my-import-batch"
                  sx={{ width: 200 }}
                />
                <Tooltip title="After import, automatically run faithfulness/hallucination/precision batch eval (ADR-019). Writes to eval_collection so drift charts populate without a manual click. Capped at 50 traces to bound cost.">
                  <FormControlLabel
                    control={
                      <Switch
                        size="small"
                        checked={autoEvalOnImport}
                        onChange={(e) => setAutoEvalOnImport(e.target.checked)}
                      />
                    }
                    label="Auto-eval faithfulness"
                  />
                </Tooltip>
                <Button
                  variant="contained"
                  color="success"
                  startIcon={importLoading ? <CircularProgress size={16} /> : <CloudDownloadIcon />}
                  onClick={handleImport}
                  disabled={importLoading}
                >
                  Import All
                </Button>
              </Box>
            </Box>
            <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 400 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell>Trace ID</TableCell>
                    <TableCell>Status</TableCell>
                    <TableCell>Duration (ms)</TableCell>
                    <TableCell>Request Preview</TableCell>
                    <TableCell>Response Preview</TableCell>
                    <TableCell>Tokens</TableCell>
                    <TableCell>Cost</TableCell>
                    <TableCell>Inspect</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {searchResults.map((trace) => (
                    <TableRow key={trace.trace_id} hover>
                      <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                        {trace.trace_id?.slice(0, 12)}...
                      </TableCell>
                      <TableCell>
                        <Chip
                          label={trace.status}
                          size="small"
                          color={trace.status === "OK" || trace.status === "TraceStatus.OK" ? "success" : "default"}
                        />
                      </TableCell>
                      <TableCell>{trace.execution_duration_ms ?? "-"}</TableCell>
                      <TableCell sx={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {trace.request_preview || "-"}
                      </TableCell>
                      <TableCell sx={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {trace.response_preview || "-"}
                      </TableCell>
                      <TableCell>{formatTokenUsage(trace.token_usage)}</TableCell>
                      <TableCell>{formatTraceCost(trace.cost)}</TableCell>
                      <TableCell>
                        <Tooltip title="Inspect full trace">
                          <IconButton size="small" onClick={() => handleViewTrace(trace.trace_id)}>
                            <VisibilityIcon fontSize="small" />
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </CardContent>
        </Card>
      )}
    </Box>
  );

  // ── Tab: Import from UC Table (generic, format selector) ──

  const renderUcImportTab = () => {
    const activeFmt = ucFormats.find((f) => f.format === ucFormat);
    // Distinct existing collection folders (from input_documents).
    const existingCollections = Array.from(
      new Set((collectionList || []).map((c) => c.collection_id).filter(Boolean))
    );
    // Collection folder picker — shared by the SQL + CSV branches so weekly
    // re-imports can stack under the same collection instead of a re-typed tag.
    const collectionPicker = (
      <Box sx={{ display: "flex", gap: 2, mb: 2, flexWrap: "wrap" }}>
        <FormControl size="small" sx={{ minWidth: 240 }}>
          <InputLabel>Collection</InputLabel>
          <Select
            label="Collection"
            value={ucCollectionId}
            onChange={(e) => setUcCollectionId(e.target.value)}
          >
            <MenuItem value="">
              <em>Auto (new collection = dataset name)</em>
            </MenuItem>
            {existingCollections.map((cid) => (
              <MenuItem key={cid} value={cid}>{cid}</MenuItem>
            ))}
            <MenuItem value="__new__">＋ New collection…</MenuItem>
          </Select>
        </FormControl>
        {ucCollectionId === "__new__" && (
          <TextField
            size="small" label="New collection name" sx={{ width: 240 }}
            value={ucNewCollection}
            onChange={(e) => setUcNewCollection(e.target.value)}
            placeholder="e.g. Q3 Safety Review"
          />
        )}
      </Box>
    );
    return (
      <Box sx={{ mt: 2, maxWidth: 720 }}>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Import from any Unity Catalog table. Pick a format (each maps rows
          to the same trace shape as MLflow imports), then read live from the
          warehouse or upload a CSV export. Imported batches appear in the
          Imports tab and can be scored with the judge. Group the import under
          a <b>Collection</b> (a folder shared with Eval Studio) and give the
          <b> Dataset</b> a name so weekly re-imports stack into one trend.
        </Typography>

        <Box sx={{ display: "flex", gap: 2, mb: 2, flexWrap: "wrap" }}>
          <FormControl size="small" sx={{ minWidth: 260 }}>
            <InputLabel>Format</InputLabel>
            <Select
              label="Format"
              value={ucFormat}
              onChange={(e) => handleUcFormatChange(e.target.value)}
            >
              {ucFormats.map((f) => (
                <MenuItem key={f.format} value={f.format}>
                  {f.label || f.format}
                </MenuItem>
              ))}
            </Select>
          </FormControl>

          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel>Source</InputLabel>
            <Select label="Source" value={ucSource} onChange={(e) => setUcSource(e.target.value)}>
              <MenuItem value="sql">UC Table (SQL)</MenuItem>
              <MenuItem value="csv">Upload CSV</MenuItem>
            </Select>
          </FormControl>
        </Box>

        {ucSource === "sql" && (
          <>
            <TextField
              size="small" fullWidth label="UC table" sx={{ mb: 2 }}
              value={ucTable}
              onChange={(e) => setUcTable(e.target.value)}
              placeholder={activeFmt?.default_table}
              helperText="Fully-qualified catalog.schema.table"
            />
            {collectionPicker}
            <Box sx={{ display: "flex", gap: 2, mb: 2, flexWrap: "wrap" }}>
              <TextField
                size="small" label="Limit" type="number" sx={{ width: 120 }}
                value={ucLimit} onChange={(e) => setUcLimit(e.target.value)}
                helperText="blank = no cap"
              />
              <TextField
                size="small" label="Since (ISO date, optional)" sx={{ width: 220 }}
                value={ucSince} onChange={(e) => setUcSince(e.target.value)}
                placeholder="2026-05-15"
                helperText="CreatedDate >= since"
              />
              <TextField
                size="small" label="Until (ISO date, optional)" sx={{ width: 220 }}
                value={ucUntil} onChange={(e) => setUcUntil(e.target.value)}
                placeholder=""
                helperText="CreatedDate < until"
              />
              <TextField
                size="small" label="Dataset name" sx={{ width: 200 }}
                value={ucSourceTag} onChange={(e) => setUcSourceTag(e.target.value)}
                placeholder={`uc-${ucFormat}`}
                helperText="the eval/trend unit"
              />
            </Box>
            <Button
              variant="outlined" size="small" sx={{ mr: 1, mb: 2 }}
              onClick={handleUcPreview}
              disabled={ucDescribing || !ucTable}
            >
              {ucDescribing ? "Previewing… (warehouse may take 1–2 min)" : "Preview columns"}
            </Button>
            {ucDescribing && (
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
                Connecting to SQL warehouse — first request can be slow while the warehouse starts.
              </Typography>
            )}
            {ucDescribeResult && (
              <Box sx={{ mb: 2 }}>
                {ucDescribeResult.ok === false ? (
                  <Alert severity="error">{ucDescribeResult.detail}</Alert>
                ) : (
                  <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 220 }}>
                    <Table size="small" stickyHeader>
                      <TableHead>
                        <TableRow>
                          <TableCell>Column</TableCell>
                          <TableCell>Type</TableCell>
                        </TableRow>
                      </TableHead>
                      <TableBody>
                        {(ucDescribeResult.columns || []).map((c) => (
                          <TableRow key={c.name}>
                            <TableCell>{c.name}</TableCell>
                            <TableCell sx={{ fontFamily: "monospace", fontSize: "0.8rem" }}>
                              {c.type}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                )}
              </Box>
            )}
          </>
        )}

        {ucSource === "csv" && (
          <>
            <Button variant="outlined" component="label" startIcon={<UploadFileIcon />} sx={{ mb: 2, mr: 2 }}>
              {ucFile ? ucFile.name : "Choose CSV file"}
              <input
                type="file" accept=".csv" hidden
                onChange={(e) => setUcFile(e.target.files?.[0] || null)}
              />
            </Button>
            {collectionPicker}
            <TextField
              size="small" label="Dataset name" sx={{ width: 200, mb: 2 }}
              value={ucSourceTag} onChange={(e) => setUcSourceTag(e.target.value)}
              placeholder={`uc-csv-${ucFormat}`}
              helperText="the eval/trend unit"
            />
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
              CSV columns must match the {ucFormat} format's expected columns
              ({Object.values(activeFmt?.columns || {}).join(", ")}).
            </Typography>
          </>
        )}

        <Button
          variant="contained"
          onClick={handleUcImport}
          disabled={ucImporting || (ucSource === "csv" && !ucFile)}
          startIcon={ucImporting ? <CircularProgress size={16} /> : null}
        >
          {ucImporting ? "Importing…" : "Import"}
        </Button>

        {ucImportResult?.import_id && (
          <Alert severity={ucImportResult.upserted > 0 ? "success" : "warning"} sx={{ mt: 2 }}>
            Imported <b>{ucImportResult.upserted}</b> of {ucImportResult.fetched} rows
            {" "}as <code>{ucImportResult.import_id}</code>
            {ucImportResult.skipped ? ` · skipped ${ucImportResult.skipped}` : ""}.
            {" "}See the Imports tab to score it.
          </Alert>
        )}
      </Box>
    );
  };

  // ── Tab 1: Import Batches ──

  const renderImportsTab = () => (
    <Box sx={{ mt: 2 }}>
      <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", mb: 2 }}>
        <Typography variant="subtitle1" fontWeight="bold">
          Import History
        </Typography>
        <IconButton onClick={() => dispatch(fetchImports())}>
          <RefreshIcon />
        </IconButton>
      </Box>
      {imports.length === 0 ? (
        <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
          No imports yet. Use the "Search & Import" tab to import traces from Databricks.
        </Typography>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Import Name</TableCell>
                <TableCell>Import ID</TableCell>
                <TableCell>Traces</TableCell>
                <TableCell>Imported By</TableCell>
                <TableCell>Date</TableCell>
                <TableCell>Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {imports.map((imp) => (
                <TableRow key={imp._id} hover>
                  <TableCell fontWeight="bold">{imp.import_name}</TableCell>
                  <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                    {imp._id}
                  </TableCell>
                  <TableCell>
                    <Chip label={imp.count} size="small" color="primary" />
                  </TableCell>
                  <TableCell>{imp.imported_by || "-"}</TableCell>
                  <TableCell>
                    {imp.imported_at
                      ? new Date(imp.imported_at).toLocaleString()
                      : "-"}
                  </TableCell>
                  <TableCell>
                    <Box sx={{ display: "flex", gap: 0.5 }}>
                      <Tooltip title="Browse traces">
                        <IconButton size="small" onClick={() => handleBrowseImport(imp._id)}>
                          <VisibilityIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Use in Eval Studio — convert traces to a question set (auto collection)">
                        <IconButton
                          size="small"
                          onClick={() => {
                            setSelectedImportId(imp._id);
                            setConvertDialog({ open: true, type: "groundtruth" });
                          }}
                        >
                          <TransformIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Convert to Simulation Scenarios">
                        <IconButton
                          size="small"
                          onClick={() => {
                            setSelectedImportId(imp._id);
                            setConvertDialog({ open: true, type: "scenarios" });
                          }}
                        >
                          <ScienceIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                      <Tooltip title="Score faithfulness / hallucination / context precision (ADR-019) — writes to eval_collection for drift monitoring">
                        <span>
                          <IconButton
                            size="small"
                            disabled={importEvalRunning}
                            onClick={() => handleScoreFaithfulness(imp._id)}
                          >
                            <FactCheckIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                      {/* R3 (lifecycle break #4): hand-off to the Judge —
                          pre-opens the New Run dialog scoped to this import,
                          so scoring is one click instead of a screen jump. */}
                      <Tooltip title="Score with multi-criterion judge — opens Judge Runs pre-scoped to this import">
                        <IconButton
                          size="small"
                          color="primary"
                          onClick={() => {
                            window.location.href = `/observability?tab=judge-runs&judge_import_id=${encodeURIComponent(
                              imp._id
                            )}`;
                          }}
                        >
                          <GavelIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </Box>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </Box>
  );

  // ── Tab 2: Browse Imported Traces ──

  const renderTracesTab = () => {
    let tracesContent;
    if (loading) {
      tracesContent = (
        <Box sx={{ textAlign: "center", py: 4 }}>
          <CircularProgress />
        </Box>
      );
    } else if (importedTraces.length === 0) {
      tracesContent = (
        <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
          No imported traces found. Select an import batch or import new traces.
        </Typography>
      );
    } else {
      tracesContent = (
        <TableContainer component={Paper} variant="outlined" sx={{ maxHeight: 500 }}>
          <Table size="small" stickyHeader>
            <TableHead>
              <TableRow>
                <TableCell>Trace ID</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Duration (ms)</TableCell>
                <TableCell>Request</TableCell>
                <TableCell>Response</TableCell>
                <TableCell>Tokens</TableCell>
                <TableCell>Cost</TableCell>
                <TableCell>Imported</TableCell>
                <TableCell>Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {importedTraces.map((trace) => (
                <TableRow key={trace.trace_id || trace._id} hover>
                  <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                    {(trace.trace_id || "")?.slice(0, 12)}...
                  </TableCell>
                  <TableCell>
                    <Chip
                      label={trace.status?.replace("TraceStatus.", "") || "?"}
                      size="small"
                      color={
                        trace.status === "OK" || trace.status === "TraceStatus.OK"
                          ? "success"
                          : "default"
                      }
                    />
                  </TableCell>
                  <TableCell>{trace.execution_duration_ms ?? "-"}</TableCell>
                  <TableCell
                    sx={{
                      maxWidth: 180,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {trace.request_preview || "-"}
                  </TableCell>
                  <TableCell
                    sx={{
                      maxWidth: 180,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {trace.response_preview || "-"}
                  </TableCell>
                  <TableCell>{formatTokenUsage(trace.token_usage)}</TableCell>
                  <TableCell>
                    {formatTraceCost(trace.cost)}
                  </TableCell>
                  <TableCell sx={{ fontSize: "0.75rem" }}>
                    {trace.imported_at
                      ? new Date(trace.imported_at).toLocaleDateString()
                      : "-"}
                  </TableCell>
                  <TableCell>
                    <Tooltip title="View full trace">
                      <IconButton
                        size="small"
                        onClick={() => handleViewTrace(trace.trace_id)}
                      >
                        <VisibilityIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      );
    }

    return (
      <Box sx={{ mt: 2 }}>
        <Box sx={{ display: "flex", gap: 2, alignItems: "center", mb: 2 }}>
          <FormControl size="small" sx={{ minWidth: 250 }}>
            <InputLabel>Filter by Import</InputLabel>
            <Select
              value={selectedImportId}
              onChange={(e) => {
                setSelectedImportId(e.target.value);
                dispatch(fetchImportedTraces({ importId: e.target.value || undefined }));
              }}
              label="Filter by Import"
            >
              <MenuItem value="">All imports</MenuItem>
              {imports.map((imp) => (
                <MenuItem key={imp._id} value={imp._id}>
                  {imp.import_name} ({imp.count} traces)
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Button
            size="small"
            onClick={() => dispatch(fetchImportedTraces({ importId: selectedImportId || undefined }))}
            startIcon={<RefreshIcon />}
          >
            Refresh
          </Button>
        </Box>
        {tracesContent}
      </Box>
    );
  };

  // ── Tab 3: Review Sessions (ADR-021 Phase 3) ──

  const renderSessionsTab = () => (
    <SessionsTabPanel
      sessions={sessions}
      onRefresh={() => dispatch(fetchAgentSessions())}
      onOpenSession={handleOpenSession}
      onDeleteSession={handleDeleteSession}
    />
  );

  // ── Mark-as-session dialog ──

  const renderSessionMarkDialog = () => (
    <Dialog
      open={sessionDialog.open}
      onClose={() => setSessionDialog({ open: false })}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>Mark trace as review session</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Creates a replayable session bookmark on this trace. Reviewers can
          step through the spans and attach a verdict (correct / incorrect /
          ambiguous / flagged) plus free-text notes per step.
        </Typography>
        <TextField
          autoFocus
          fullWidth
          label="Session name"
          value={sessionFormName}
          onChange={(e) => setSessionFormName(e.target.value)}
          sx={{ mb: 2 }}
        />
        <TextField
          fullWidth
          label="Notes (optional)"
          value={sessionFormNotes}
          onChange={(e) => setSessionFormNotes(e.target.value)}
          multiline
          minRows={2}
          placeholder="Why is this trace worth reviewing?"
        />
      </DialogContent>
      <DialogActions>
        <Button onClick={() => setSessionDialog({ open: false })}>Cancel</Button>
        <Button
          variant="contained"
          onClick={handleConfirmMarkSession}
          disabled={!sessionFormName.trim() || sessionMarking}
          startIcon={sessionMarking ? <CircularProgress size={14} /> : null}
        >
          Create session
        </Button>
      </DialogActions>
    </Dialog>
  );

  // ── Convert Dialog ──

  const renderConvertDialog = () => (
    <Dialog
      open={convertDialog.open}
      onClose={() => setConvertDialog({ open: false, type: null })}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>
        {convertDialog.type === "groundtruth"
          ? "Convert to Ground Truth"
          : "Convert to Simulation Scenarios"}
      </DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          {convertDialog.type === "groundtruth"
            ? "Extract request/response pairs from imported traces and add them to a question set for evaluation."
            : "Convert traces into IntellAgent simulation scenarios for dialog testing."}
        </Typography>
        {convertDialog.type === "groundtruth" ? (
          <TextField
            fullWidth
            label="Question Set ID"
            value={convertTarget}
            onChange={(e) => setConvertTarget(e.target.value)}
            placeholder="e.g. qs-hr-assistant-v1"
            size="small"
            sx={{ mt: 1 }}
          />
        ) : (
          <FormControl fullWidth size="small" sx={{ mt: 1 }}>
            <InputLabel>Agent Definition</InputLabel>
            <Select
              value={convertTarget}
              onChange={(e) => setConvertTarget(e.target.value)}
              label="Agent Definition"
            >
              {agentDefinitions.map((ad) => (
                <MenuItem key={ad._id} value={ad._id}>
                  {ad.name}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}
        {convertDialog.type === "groundtruth" && (
          <>
            <FormControl fullWidth size="small" sx={{ mt: 2 }}>
              <InputLabel>Target Collection (optional)</InputLabel>
              <Select
                value={convertCollection}
                onChange={(e) => setConvertCollection(e.target.value)}
                label="Target Collection (optional)"
              >
                <MenuItem value=""><em>Auto (new collection from import)</em></MenuItem>
                {collectionList.map((c) => (
                  <MenuItem key={c.collection_id} value={c.collection_id}>
                    {c.collection_id}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl fullWidth size="small" sx={{ mt: 2 }}>
              <InputLabel>Groundtruth</InputLabel>
              <Select
                value={convertGtMode}
                onChange={(e) => setConvertGtMode(e.target.value)}
                label="Groundtruth"
              >
                <MenuItem value="agent_response">
                  Use agent response as groundtruth (DeepEval + Judge)
                </MenuItem>
                <MenuItem value="blank">
                  Leave blank — LLM-as-Judge only (no reference)
                </MenuItem>
              </Select>
            </FormControl>
            <Typography variant="caption" color="text.secondary" sx={{ mt: 1, display: "block" }}>
              {convertGtMode === "blank"
                ? "Blank groundtruth: DeepEval metrics can't score this — use the Judge (Score with judge) path."
                : "Agent response becomes the reference. Good for regression/consistency; not a gold accuracy reference."}
            </Typography>
          </>
        )}
        <Typography variant="caption" color="text.secondary" sx={{ mt: 1, display: "block" }}>
          Import batch: {selectedImportId}
          {convertDialog.type === "groundtruth" && !convertTarget
            ? " · question set will be auto-named"
            : ""}
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={() => setConvertDialog({ open: false, type: null })}>Cancel</Button>
        <Button
          variant="contained"
          onClick={handleConvert}
          disabled={
            (convertDialog.type !== "groundtruth" && !convertTarget) || importLoading
          }
          startIcon={importLoading ? <CircularProgress size={16} /> : null}
        >
          {convertDialog.type === "groundtruth" ? "Use in Eval Studio" : "Convert"}
        </Button>
      </DialogActions>
    </Dialog>
  );

  // ── Session replay view (takes precedence over trace detail) ──
  if (activeSession) {
    return (
      <Box sx={{ py: 0 }}>
        {sessionDetailLoading ? (
          <Box sx={{ display: "flex", justifyContent: "center", alignItems: "center", height: "50vh" }}>
            <CircularProgress />
          </Box>
        ) : (
          <SessionReplayPanel session={activeSession} onBack={handleCloseSession} />
        )}
      </Box>
    );
  }

  // ── Detail view (TraceViewerPanel) ──
  if (viewMode === "detail") {
    let detailContent;
    if (loading) {
      detailContent = (
        <Box sx={{ display: "flex", justifyContent: "center", alignItems: "center", height: "50vh" }}>
          <CircularProgress />
        </Box>
      );
    } else if (selectedTrace) {
      detailContent = (
        <>
          <TraceViewerPanel
            traceData={selectedTrace}
            onBack={handleBackFromDetail}
            onMarkSession={handleOpenMarkSessionDialog}
          />
          {renderSessionMarkDialog()}
        </>
      );
    } else {
      detailContent = (
        <Box sx={{ p: 4, textAlign: "center" }}>
          <Typography color="text.secondary">Loading trace...</Typography>
          <Button startIcon={<ArrowBackIcon />} onClick={handleBackFromDetail} sx={{ mt: 2 }}>
            Back
          </Button>
        </Box>
      );
    }

    return (
      <Box sx={{ py: 0 }}>
        {detailContent}
      </Box>
    );
  }

  // ── List view ──
  return (
    <Box sx={{ py: 2 }}>
      {onBack && (
        <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mb: 1 }}>
          Back
        </Button>
      )}
      <Typography variant="h5" fontWeight="bold" gutterBottom>
        Trace Browser — Databricks Unity Catalog
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Import MLflow experiment traces from Databricks, browse them, and convert to ground truth or simulation scenarios.
      </Typography>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {typeof error === "string" ? error : JSON.stringify(error)}
        </Alert>
      )}

      <Box sx={{ borderBottom: 1, borderColor: "divider" }}>
        <Tabs value={tab} onChange={(_, v) => setTab(v)}>
          <Tab label="Search & Import" />
          <Tab label="Import from UC Table" />
          <Tab label={`Imports (${imports.length})`} />
          <Tab label="Browse Traces" />
          <Tab label={`Sessions (${sessions.length})`} />
        </Tabs>
      </Box>

      {tab === 0 && renderSearchTab()}
      {tab === 1 && renderUcImportTab()}
      {tab === 2 && renderImportsTab()}
      {tab === 3 && renderTracesTab()}
      {tab === 4 && renderSessionsTab()}

      {renderConvertDialog()}

      <Snackbar
        open={snackbar.open}
        autoHideDuration={4000}
        onClose={() => setSnackbar({ ...snackbar, open: false })}
      >
        <Alert severity={snackbar.severity} onClose={() => setSnackbar({ ...snackbar, open: false })}>
          {snackbar.message}
        </Alert>
      </Snackbar>
    </Box>
  );
};

export default TraceBrowser;
