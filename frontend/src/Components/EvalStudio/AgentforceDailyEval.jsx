import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogContent,
  DialogTitle,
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
  Tooltip,
  Typography,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import VisibilityIcon from "@mui/icons-material/Visibility";
import CloseIcon from "@mui/icons-material/Close";
import moment from "moment";
import axios from "axios";
import Swal from "sweetalert2";
import MetricNameTooltip from "../Common/MetricNameTooltip";

const API_URL = import.meta.env.VITE_API_URL;
const SOURCE_TAG = "agentforce-daily";
const POLL_INTERVAL_MS = 4000;

const STATUS_COLOR = {
  success: "success",
  no_new_data: "default",
  running: "warning",
  failed: "error",
  eval_failed: "error",
  convert_failed: "error",
};

function formatScore(value) {
  return typeof value === "number" ? value.toFixed(3) : "—";
}

// One-click automation of the manual Import -> "Use in Eval Studio" ->
// Add Evaluation (agentforce toxicity/bias connection) -> Run flow, for one
// chosen calendar day of Agentforce traces at a time. Pick a date from the
// list (newest first, live from the source table) or leave it on "Latest
// available" to run whatever the newest day in the table is.
const AgentforceDailyEval = () => {
  const [history, setHistory] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [running, setRunning] = useState(false);
  const [availableDates, setAvailableDates] = useState([]);
  const [selectedDate, setSelectedDate] = useState(""); // "" = latest available
  const [viewOpen, setViewOpen] = useState(false);
  const [viewLoading, setViewLoading] = useState(false);
  const [viewRows, setViewRows] = useState([]);
  const [viewDate, setViewDate] = useState("");
  const pollTimeoutRef = useRef(null);

  const fetchHistory = useCallback(async () => {
    setLoadingHistory(true);
    try {
      const res = await axios.get(`${API_URL}/agentforce-daily-eval/history`, {
        params: { source_tag: SOURCE_TAG, limit: 50 },
      });
      setHistory(res?.data?.runs || []);
    } catch {
      // Non-fatal — table just stays empty/stale; Run Now still works.
    } finally {
      setLoadingHistory(false);
    }
  }, []);

  const fetchAvailableDates = useCallback(async () => {
    try {
      const res = await axios.get(`${API_URL}/agentforce-daily-eval/available-dates`);
      setAvailableDates(res?.data?.dates || []);
    } catch {
      // Non-fatal — dropdown just stays empty; "Latest available" still works.
    }
  }, []);

  useEffect(() => {
    fetchHistory();
    fetchAvailableDates();
    return () => clearTimeout(pollTimeoutRef.current);
  }, [fetchHistory, fetchAvailableDates]);

  const pollJob = useCallback((taskId) => {
    axios
      .get(`${API_URL}/get_job_run_staus`, { params: { run_id: taskId } })
      .then((res) => {
        const state = res?.data?.state?.life_cycle_state;
        if (state === "TERMINATED") {
          setRunning(false);
          const resultState = res?.data?.state?.result_state;
          const message = res?.data?.result?.message;
          Swal.fire({
            toast: true,
            position: "top-end",
            icon: resultState === "SUCCESS" ? "success" : "error",
            title:
              message ||
              (resultState === "SUCCESS"
                ? "Agentforce daily eval run finished"
                : res?.data?.error || "Agentforce daily eval run failed"),
            showConfirmButton: false,
            timer: 5000,
            timerProgressBar: true,
          });
          fetchHistory();
        } else {
          pollTimeoutRef.current = setTimeout(() => pollJob(taskId), POLL_INTERVAL_MS);
        }
      })
      .catch(() => {
        setRunning(false);
      });
  }, [fetchHistory]);

  const handleRunNow = async () => {
    setRunning(true);
    try {
      const body = { source_tag: SOURCE_TAG };
      if (selectedDate) body.date = selectedDate;
      const res = await axios.post(`${API_URL}/agentforce-daily-eval/run`, body);
      const taskId = res?.data?.run_id;
      if (!taskId) {
        setRunning(false);
        return;
      }
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "info",
        title: `Agentforce daily eval started — importing ${
          selectedDate || "latest available"
        } traces...`,
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
      pollTimeoutRef.current = setTimeout(() => pollJob(taskId), POLL_INTERVAL_MS);
      fetchHistory();
    } catch {
      setRunning(false);
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "error",
        title: "Failed to start the run",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    }
  };

  const handleViewResults = async (run) => {
    setViewDate(run.date || "—");
    setViewOpen(true);
    setViewLoading(true);
    setViewRows([]);
    try {
      const res = await axios.post(`${API_URL}/evaluation/get_evaluation_scores`, {
        _id: run.evaluation_id,
      });
      setViewRows(Array.isArray(res?.data) ? res.data : []);
    } catch {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "error",
        title: "Failed to load evaluation results",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    } finally {
      setViewLoading(false);
    }
  };

  const handleCloseView = () => {
    setViewOpen(false);
    setViewRows([]);
  };

  return (
    <Box sx={{ mt: 2 }}>
      <Box
        sx={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          mb: 2,
        }}
      >
        <Typography variant="body2" color="text.secondary">
          Pick a date's Agentforce traces to import, convert to a question
          set, and evaluate for toxicity &amp; bias — one click, one day.
          Leave it on "Latest available" to run the newest data in the
          table.
        </Typography>
        <Box sx={{ display: "flex", gap: 1, alignItems: "center" }}>
          <FormControl size="small" sx={{ minWidth: 200 }}>
            <InputLabel id="agentforce-date-label">Trace date</InputLabel>
            <Select
              labelId="agentforce-date-label"
              label="Trace date"
              value={selectedDate}
              onChange={(e) => setSelectedDate(e.target.value)}
            >
              <MenuItem value="">Latest available</MenuItem>
              {availableDates.map((d) => (
                <MenuItem key={d} value={d}>
                  {d}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Button
            variant="outlined"
            startIcon={<RefreshIcon />}
            onClick={() => {
              fetchHistory();
              fetchAvailableDates();
            }}
            disabled={loadingHistory}
          >
            Refresh
          </Button>
          <Button
            variant="contained"
            startIcon={<PlayArrowIcon />}
            onClick={handleRunNow}
            disabled={running}
          >
            {running ? "Running..." : "Run Now"}
          </Button>
        </Box>
      </Box>

      <TableContainer component={Paper}>
        <Table sx={{ minWidth: 650 }} aria-label="agentforce daily eval history">
          <TableHead>
            <TableRow>
              <TableCell className="!font-bold">Started</TableCell>
              <TableCell className="!font-bold">Trace Date</TableCell>
              <TableCell className="!font-bold">Status</TableCell>
              <TableCell className="!font-bold">Latest Data In Table</TableCell>
              <TableCell className="!font-bold" align="right">Traces</TableCell>
              <TableCell className="!font-bold" align="right">
                <MetricNameTooltip label="Avg Toxicity" />
              </TableCell>
              <TableCell className="!font-bold" align="right">
                <MetricNameTooltip label="Avg Bias" />
              </TableCell>
              <TableCell className="!font-bold">Details</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {history.length === 0 && (
              <TableRow>
                <TableCell colSpan={8}>
                  <Typography sx={{ padding: 2, color: "gray" }}>
                    No runs yet — click "Run Now" to evaluate the latest
                    Agentforce traces.
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {history.map((run) => (
              <TableRow key={run._id}>
                <TableCell>
                  {run.started_at
                    ? moment(run.started_at).format("DD/MM/YYYY, h:mm:ss")
                    : "—"}
                </TableCell>
                <TableCell>{run.date || "—"}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={run.status}
                    color={STATUS_COLOR[run.status] || "default"}
                  />
                </TableCell>
                <TableCell>{run.latest_data_date || "—"}</TableCell>
                <TableCell align="right">
                  {run.import_summary?.upserted ?? "—"}
                </TableCell>
                <TableCell align="right">
                  {formatScore(run.scores_summary?.avg_toxicity)}
                </TableCell>
                <TableCell align="right">
                  {formatScore(run.scores_summary?.avg_bias)}
                </TableCell>
                <TableCell sx={{ maxWidth: 320 }}>
                  <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
                    <Typography variant="caption" color="text.secondary">
                      {run.message || run.error || "—"}
                    </Typography>
                    {run.evaluation_id && (
                      <Tooltip title="View toxicity & bias results">
                        <IconButton size="small" onClick={() => handleViewResults(run)}>
                          <VisibilityIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    )}
                  </Box>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      <Dialog open={viewOpen} onClose={handleCloseView} maxWidth="lg" fullWidth>
        <DialogTitle sx={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          Evaluation Results — {viewDate}
          <IconButton onClick={handleCloseView} size="small">
            <CloseIcon fontSize="small" />
          </IconButton>
        </DialogTitle>
        <DialogContent dividers>
          {viewLoading ? (
            <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
              <CircularProgress size={28} />
            </Box>
          ) : viewRows.length === 0 ? (
            <Typography sx={{ py: 2, color: "gray" }}>No results found for this evaluation.</Typography>
          ) : (
            <TableContainer>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell className="!font-bold">Question</TableCell>
                    <TableCell className="!font-bold">Response</TableCell>
                    <TableCell className="!font-bold" align="right">
                      <MetricNameTooltip label="Toxicity" />
                    </TableCell>
                    <TableCell className="!font-bold" align="right">
                      <MetricNameTooltip label="Bias" />
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {viewRows.map((row, idx) => (
                    <TableRow key={idx}>
                      <TableCell sx={{ maxWidth: 320 }}>{row.question || "—"}</TableCell>
                      <TableCell sx={{ maxWidth: 320 }}>{row.rag_response || "—"}</TableCell>
                      <TableCell align="right">{formatScore(row.toxicity?.score)}</TableCell>
                      <TableCell align="right">{formatScore(row.bias?.score)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </DialogContent>
      </Dialog>
    </Box>
  );
};

export default AgentforceDailyEval;
