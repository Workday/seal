import React, { useEffect, useRef, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  ListItemIcon,
  Menu,
  MenuItem,
  Paper,
  Snackbar,
  Table,
  Tooltip,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import {
  ArrowBack as ArrowBackIcon,
  ContentCopy as ContentCopyIcon,
  KeyboardArrowDown,
  Link as LinkIcon,
  PictureAsPdf as PdfIcon,
  Share as ShareIcon,
  Delete as DeleteIcon,
  Stop as StopIcon,
} from "@mui/icons-material";
import Swal from "sweetalert2";
import {
  fetchLoadTest,
  pollLoadTest,
  cancelLoadTest,
  deleteLoadTest,
  clearCurrentLoadTest,
} from "../../Redux/Slice/LoadTestSlice";
import MetricsTable from "./MetricsTable";
import ConcurrencyChart from "./ConcurrencyChart";
import LifecycleGantt from "./LifecycleGantt";
import LoadTestTermTooltip from "./LoadTestTermTooltip";
import PropTypes from "prop-types";

const ConfigItem = ({ term, label, children }) => (
  <Box>
    <Typography variant="caption" color="text.secondary">
      <LoadTestTermTooltip term={term}>{label}</LoadTestTermTooltip>
    </Typography>
    <Typography variant="body2">{children}</Typography>
  </Box>
);

const SummaryItem = ({ term, label, children }) => (
  <Box>
    <Typography variant="caption" color="text.secondary">
      <LoadTestTermTooltip term={term}>{label}</LoadTestTermTooltip>
    </Typography>
    {children}
  </Box>
);

const CopyableCell = ({ text, ariaLabel, onCopy, maxWidth = 300 }) => (
  <TableCell sx={{ maxWidth, p: 0 }}>
    <Tooltip title="Click to copy" placement="top" enterDelay={300}>
      <Box
        role="button"
        tabIndex={0}
        aria-label={ariaLabel}
        onClick={() => onCopy(text)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onCopy(text);
          }
        }}
        sx={{
          cursor: "pointer",
          display: "flex",
          alignItems: "center",
          gap: 0.75,
          px: 2,
          py: 1,
          minHeight: 40,
          outline: "none",
          "&:hover": {
            bgcolor: "action.hover",
            "& .copy-icon": { color: "primary.main", opacity: 1 },
          },
          "&:focus-visible": {
            bgcolor: "action.hover",
            boxShadow: (theme) => `inset 0 0 0 2px ${theme.palette.primary.main}`,
          },
        }}
      >
        <Typography variant="body2" noWrap sx={{ flex: 1, minWidth: 0 }}>
          {text || "—"}
        </Typography>
        <ContentCopyIcon
          className="copy-icon no-print"
          sx={{ fontSize: 16, color: "text.secondary", opacity: 0.65, flexShrink: 0 }}
          aria-hidden
        />
      </Box>
    </Tooltip>
  </TableCell>
);

const LoadTestDetail = ({ loadTestId, onClose }) => {
  const dispatch = useDispatch();
  const lt = useSelector((state) => state.loadTest.current);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const pollTimerRef = useRef(null);
  const [snackbar, setSnackbar] = useState({ open: false, message: "" });
  const [shareMenuAnchor, setShareMenuAnchor] = useState(null);
  const shareMenuOpen = Boolean(shareMenuAnchor);

  useEffect(() => {
    setIsLoading(true);
    dispatch(fetchLoadTest(loadTestId)).then((action) => {
      setIsLoading(false);
      setError(!action.type.endsWith("/fulfilled"));
    });
    return () => {
      dispatch(clearCurrentLoadTest());
    };
  }, [dispatch, loadTestId]);

  // navigator.clipboard is only available in secure contexts (HTTPS or
  // localhost) — falls back to the legacy execCommand approach so copy
  // still works when the app is served over plain HTTP.
  const copyToClipboard = async (text) => {
    const value = text == null ? "" : String(text);
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(value);
        setSnackbar({ open: true, message: "Copied to clipboard" });
        return;
      } catch {
        // fall through to legacy fallback below
      }
    }
    try {
      const textarea = document.createElement("textarea");
      textarea.value = value;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.focus();
      textarea.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(textarea);
      setSnackbar({
        open: true,
        message: ok ? "Copied to clipboard" : "Copy failed — please copy manually",
      });
    } catch {
      setSnackbar({ open: true, message: "Copy failed — please copy manually" });
    }
  };

  const handleShareMenuClose = () => setShareMenuAnchor(null);

  const handleExportPdf = () => {
    window.print();
    handleShareMenuClose();
  };

  const handleCopyShareLink = async () => {
    const url = `${window.location.origin}/load-test/${encodeURIComponent(loadTestId)}`;
    try {
      await navigator.clipboard.writeText(url);
      setSnackbar({ open: true, message: "Link copied to clipboard" });
    } catch {
      // ignore
    }
    handleShareMenuClose();
  };

  useEffect(() => {
    if (!lt || lt.status !== "RUNNING") {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
      return;
    }
    dispatch(pollLoadTest(lt.load_test_id));
    pollTimerRef.current = setInterval(() => {
      dispatch(pollLoadTest(lt.load_test_id));
    }, 8000);
    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [lt?.status, dispatch]);

  if (isLoading) {
    return (
      <Box display="flex" justifyContent="center" py={6}>
        <CircularProgress />
      </Box>
    );
  }

  if (error || !lt) {
    return (
      <Typography color="error" sx={{ py: 2 }}>
        Failed to load test details.
      </Typography>
    );
  }

  const results = lt.results || [];
  const successCount = results.filter((r) => r.success).length;
  const avgTtft =
    results.length > 0
      ? (
          results.reduce((s, r) => s + (r.ttft_ms || 0), 0) /
          results.length /
          1000
        ).toFixed(2)
      : "—";
  const avgTotal =
    results.length > 0
      ? (
          results.reduce((s, r) => s + (r.total_time_ms || 0), 0) /
          results.length /
          1000
        ).toFixed(2)
      : "—";

  const statusColor =
    lt.status === "COMPLETED"
      ? "success"
      : lt.status === "FAILED"
      ? "error"
      : lt.status === "RUNNING"
      ? "info"
      : lt.status === "CANCELLED"
      ? "warning"
      : "default";

  const canDelete = Boolean(lt.can_delete) && lt.status !== "RUNNING" && lt.status !== "PENDING";

  const handleDelete = async () => {
    const confirm = await Swal.fire({
      title: "Delete load test?",
      text: "This permanently removes the load test and its results.",
      icon: "warning",
      showCancelButton: true,
      confirmButtonColor: "#d32f2f",
      confirmButtonText: "Delete",
    });
    if (!confirm.isConfirmed) return;
    setDeleting(true);
    const action = await dispatch(deleteLoadTest(lt.load_test_id));
    setDeleting(false);
    if (action.type.endsWith("/fulfilled")) {
      onClose();
    } else {
      Swal.fire("Could not delete", action.payload?.detail || "Failed to delete load test.", "error");
    }
  };

  const handleCancel = async () => {
    const confirm = await Swal.fire({
      title: "Terminate Load Test?",
      text: "This will cancel the running Databricks job. This action cannot be undone.",
      icon: "warning",
      showCancelButton: true,
      confirmButtonColor: "#d32f2f",
      confirmButtonText: "Terminate",
    });
    if (confirm.isConfirmed) {
      setCancelling(true);
      const action = await dispatch(cancelLoadTest(lt.load_test_id));
      setCancelling(false);
      if (action.type.endsWith("/fulfilled")) {
        Swal.fire("Terminated", "Load test has been cancelled.", "success");
      } else {
        Swal.fire("Error", action.payload?.detail || "Failed to cancel load test.", "error");
      }
    }
  };

  return (
    <Box>
      <Box display="flex" alignItems="center" gap={1} mb={2}>
        <IconButton onClick={onClose} className="no-print">
          <ArrowBackIcon />
        </IconButton>
        <Typography variant="h6" fontWeight={600}>
          Load Test Details
        </Typography>
        <Chip label={lt.status} color={statusColor} size="small" sx={{ ml: 1 }} />
        {lt.status === "RUNNING" && <CircularProgress size={16} sx={{ ml: 1 }} />}
        {lt.status === "RUNNING" && (
          <Button
            className="no-print"
            variant="outlined"
            color="error"
            size="small"
            startIcon={<StopIcon />}
            onClick={handleCancel}
            disabled={cancelling}
            sx={{ ml: 1 }}
          >
            {cancelling ? "Terminating…" : "Terminate"}
          </Button>
        )}
        {canDelete && (
          <Button
            className="no-print"
            variant="outlined"
            color="error"
            size="small"
            startIcon={<DeleteIcon />}
            onClick={handleDelete}
            disabled={deleting}
            sx={{ ml: "auto" }}
          >
            {deleting ? "Deleting…" : "Delete"}
          </Button>
        )}
        {lt.status === "COMPLETED" && results.length > 0 && (
          <>
            <Button
              className="no-print"
              variant="outlined"
              size="small"
              startIcon={<ShareIcon />}
              endIcon={<KeyboardArrowDown />}
              onClick={(e) => setShareMenuAnchor(e.currentTarget)}
              sx={{ ml: canDelete ? 1 : "auto" }}
              aria-controls={shareMenuOpen ? "load-test-share-menu" : undefined}
              aria-expanded={shareMenuOpen ? "true" : undefined}
              aria-haspopup="true"
            >
              Share
            </Button>
            <Menu
              id="load-test-share-menu"
              className="no-print"
              anchorEl={shareMenuAnchor}
              open={shareMenuOpen}
              onClose={handleShareMenuClose}
              anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
              transformOrigin={{ vertical: "top", horizontal: "right" }}
            >
              <MenuItem onClick={handleExportPdf}>
                <ListItemIcon>
                  <PdfIcon fontSize="small" />
                </ListItemIcon>
                Export PDF
              </MenuItem>
              <MenuItem onClick={handleCopyShareLink}>
                <ListItemIcon>
                  <LinkIcon fontSize="small" />
                </ListItemIcon>
                Copy link
              </MenuItem>
            </Menu>
          </>
        )}
      </Box>

      <Paper sx={{ p: 3, mb: 2 }}>
        <Typography variant="subtitle2" color="text.secondary" gutterBottom>
          Configuration
        </Typography>
        <Box display="flex" gap={4} flexWrap="wrap">
          <ConfigItem term="host" label="Host">{lt.host}</ConfigItem>
          <ConfigItem term="users" label="Users">{lt.num_users}</ConfigItem>
          <ConfigItem term="requestsPerUser" label="Requests/User">{lt.requests_per_user}</ConfigItem>
          <ConfigItem term="rampUp" label="Ramp-up">{lt.ramp_up_seconds}s</ConfigItem>
          <ConfigItem term="questionSet" label="Question Set">
            {lt.question_set_name || lt.question_set_id}
          </ConfigItem>
          <ConfigItem term="created" label="Created">
            {lt.created_at ? new Date(lt.created_at).toLocaleString() : "—"}
          </ConfigItem>
        </Box>
      </Paper>

      {lt.error_message && (
        <Paper sx={{ p: 2, mb: 2, bgcolor: "error.50" }}>
          <Typography variant="body2" color="error.main">
            {lt.error_message}
          </Typography>
        </Paper>
      )}

      {lt.status === "RUNNING" && (
        <Paper sx={{ p: 4, textAlign: "center" }}>
          <CircularProgress sx={{ mb: 2 }} />
          <Typography color="text.secondary">
            Load test is running. Results will appear here when complete.
          </Typography>
        </Paper>
      )}

      {lt.status === "CANCELLED" && (
        <Paper sx={{ p: 4, textAlign: "center" }}>
          <Typography color="text.secondary">
            This load test was cancelled.
          </Typography>
        </Paper>
      )}

      {lt.status === "COMPLETED" && results.length > 0 && (
        <>
          <Paper sx={{ p: 3, mb: 2 }}>
            <Typography variant="subtitle2" color="text.secondary" gutterBottom>
              Summary
            </Typography>
            <Box display="flex" gap={4} flexWrap="wrap">
              <SummaryItem term="totalRequests" label="Total Requests">
                <Typography variant="h6">{results.length}</Typography>
              </SummaryItem>
              <SummaryItem term="successful" label="Successful">
                <Typography variant="h6" color="success.main">
                  {successCount}/{results.length}
                </Typography>
              </SummaryItem>
              <SummaryItem term="avgTtft" label="Avg TTFT">
                <Typography variant="h6">{avgTtft} s</Typography>
              </SummaryItem>
              <SummaryItem term="avgTotalTime" label="Avg Total Time">
                <Typography variant="h6">{avgTotal} s</Typography>
              </SummaryItem>
            </Box>
          </Paper>

          <MetricsTable results={results} />
          <ConcurrencyChart results={results} />
          <LifecycleGantt results={results} />

          <Paper sx={{ mb: 2 }}>
            <TableContainer sx={{ maxHeight: 500 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell sx={{ fontWeight: 600 }}>User</TableCell>
                    <TableCell sx={{ fontWeight: 600 }}>Request</TableCell>
                    <TableCell sx={{ fontWeight: 600 }}>
                      <Box
                        component="span"
                        display="inline-flex"
                        alignItems="center"
                        gap={0.75}
                      >
                        Question
                        <ContentCopyIcon
                          sx={{ fontSize: 16, color: "text.secondary", opacity: 0.85 }}
                          aria-hidden
                        />
                      </Box>
                    </TableCell>
                    <TableCell sx={{ fontWeight: 600 }} align="right">
                      <LoadTestTermTooltip term="ttft">TTFT (s)</LoadTestTermTooltip>
                    </TableCell>
                    <TableCell sx={{ fontWeight: 600 }} align="right">
                      <LoadTestTermTooltip term="totalResponse">Total (s)</LoadTestTermTooltip>
                    </TableCell>
                    <TableCell sx={{ fontWeight: 600 }} align="right">
                      Chunks
                    </TableCell>
                    <TableCell sx={{ fontWeight: 600 }} align="center">
                      Status
                    </TableCell>
                    <TableCell sx={{ fontWeight: 600 }}>
                      <Box
                        component="span"
                        display="inline-flex"
                        alignItems="center"
                        gap={0.75}
                      >
                        Response
                        <ContentCopyIcon
                          sx={{ fontSize: 16, color: "text.secondary", opacity: 0.85 }}
                          aria-hidden
                        />
                      </Box>
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {results.map((r, idx) => (
                    <TableRow key={idx}>
                      <TableCell>{(r.user ?? 0) + 1}</TableCell>
                      <TableCell>{(r.request ?? 0) + 1}</TableCell>
                      <CopyableCell
                        text={r.question}
                        ariaLabel="Copy question to clipboard"
                        onCopy={copyToClipboard}
                      />
                      <TableCell align="right">
                        {r.ttft_ms != null ? (r.ttft_ms / 1000).toFixed(2) : "—"}
                      </TableCell>
                      <TableCell align="right">
                        {r.total_time_ms != null
                          ? (r.total_time_ms / 1000).toFixed(2)
                          : "—"}
                      </TableCell>
                      <TableCell align="right">{r.chunks ?? "—"}</TableCell>
                      <TableCell align="center">
                        <Chip
                          label={r.success ? "OK" : "Fail"}
                          color={r.success ? "success" : "error"}
                          size="small"
                          variant="outlined"
                        />
                      </TableCell>
                      <CopyableCell
                        text={!r.success && r.error ? `Error: ${r.error}` : r.response_preview}
                        ariaLabel="Copy response to clipboard"
                        onCopy={copyToClipboard}
                        maxWidth={350}
                      />
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Paper>
        </>
      )}

      {lt.status === "COMPLETED" && results.length === 0 && (
        <Paper sx={{ p: 4, textAlign: "center" }}>
          <Typography color="text.secondary">
            Test completed but no result data was found.
          </Typography>
        </Paper>
      )}

      <Snackbar
        className="no-print"
        open={snackbar.open}
        autoHideDuration={2000}
        onClose={() => setSnackbar((s) => ({ ...s, open: false }))}
        message={snackbar.message}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      />

      <Button variant="outlined" onClick={onClose} sx={{ mt: 1 }} className="no-print">
        Back to List
      </Button>
    </Box>
  );
};

export default LoadTestDetail;

ConfigItem.propTypes = {
  term: PropTypes.string,
  label: PropTypes.string,
  children: PropTypes.node,
};

SummaryItem.propTypes = {
  term: PropTypes.string,
  label: PropTypes.string,
  children: PropTypes.node,
};

CopyableCell.propTypes = {
  text: PropTypes.string,
  ariaLabel: PropTypes.string,
  onCopy: PropTypes.func,
  maxWidth: PropTypes.number,
};

LoadTestDetail.propTypes = {
  loadTestId: PropTypes.string,
  onClose: PropTypes.func,
};
