import React, { useEffect, useRef } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import {
  Add as AddIcon,
  Visibility as VisibilityIcon,
  Refresh as RefreshIcon,
  Stop as StopIcon,
  Delete as DeleteIcon,
} from "@mui/icons-material";
import Swal from "sweetalert2";
import { fetchLoadTests, pollLoadTest, cancelLoadTest, deleteLoadTest } from "../../Redux/Slice/LoadTestSlice";
import PropTypes from "prop-types";

const STATUS_CHIP = {
  PENDING: { color: "default", label: "Pending" },
  RUNNING: { color: "info", label: "Running" },
  COMPLETED: { color: "success", label: "Completed" },
  FAILED: { color: "error", label: "Failed" },
  CANCELLED: { color: "warning", label: "Cancelled" },
};

const LoadTestList = ({ onNewTest, onViewDetail }) => {
  const dispatch = useDispatch();
  const loadTests = useSelector((state) => state.loadTest.items);
  const isLoading = useSelector((state) => state.loadTest.status === "loading");
  const error = useSelector((state) => state.loadTest.status === "failed");
  const [cancellingId, setCancellingId] = React.useState(null);
  const [deletingId, setDeletingId] = React.useState(null);
  const pollTimerRef = useRef(null);

  useEffect(() => {
    dispatch(fetchLoadTests());
  }, [dispatch]);

  const handleDelete = async (e, lt) => {
    e.stopPropagation();
    const confirm = await Swal.fire({
      title: "Delete load test?",
      text: "This permanently removes the load test and its results.",
      icon: "warning",
      showCancelButton: true,
      confirmButtonColor: "#d32f2f",
      confirmButtonText: "Delete",
    });
    if (!confirm.isConfirmed) return;
    setDeletingId(lt.load_test_id);
    const action = await dispatch(deleteLoadTest(lt.load_test_id));
    setDeletingId(null);
    if (!action.type.endsWith("/fulfilled")) {
      Swal.fire("Could not delete", action.payload?.detail || "Failed to delete load test.", "error");
    }
  };

  const handleCancel = async (e, lt) => {
    e.stopPropagation();
    const confirm = await Swal.fire({
      title: "Terminate Load Test?",
      text: "This will cancel the running Databricks job. This action cannot be undone.",
      icon: "warning",
      showCancelButton: true,
      confirmButtonColor: "#d32f2f",
      confirmButtonText: "Terminate",
    });
    if (confirm.isConfirmed) {
      setCancellingId(lt.load_test_id);
      const action = await dispatch(cancelLoadTest(lt.load_test_id));
      setCancellingId(null);
      if (action.type.endsWith("/fulfilled")) {
        Swal.fire("Terminated", "Load test has been cancelled.", "success");
      } else {
        Swal.fire("Error", action.payload?.detail || "Failed to cancel load test.", "error");
      }
    }
  };

  useEffect(() => {
    const runningTests = loadTests.filter((t) => t.status === "RUNNING");
    if (runningTests.length === 0) {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
      return;
    }
    pollTimerRef.current = setInterval(() => {
      runningTests.forEach((t) => dispatch(pollLoadTest(t.load_test_id)));
    }, 8000);
    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [loadTests, dispatch]);

  if (isLoading) {
    return (
      <Box display="flex" justifyContent="center" py={6}>
        <CircularProgress />
      </Box>
    );
  }

  if (error) {
    return (
      <Typography color="error" sx={{ py: 2 }}>
        Failed to load tests.
      </Typography>
    );
  }

  return (
    <>
      <Box display="flex" gap={1} mb={2}>
        <Button variant="contained" startIcon={<AddIcon />} onClick={onNewTest}>
          New Load Test
        </Button>
        <Button
          variant="outlined"
          startIcon={<RefreshIcon />}
          onClick={() => dispatch(fetchLoadTests())}
        >
          Refresh
        </Button>
      </Box>

      {loadTests.length === 0 ? (
        <Typography color="text.secondary" sx={{ py: 4, textAlign: "center" }}>
          No load tests yet.
        </Typography>
      ) : (
        <TableContainer component={Paper}>
          <Table>
            <TableHead>
              <TableRow>
                <TableCell className="!font-bold !text-lg">Host</TableCell>
                <TableCell className="!font-bold !text-lg" align="center">
                  Users
                </TableCell>
                <TableCell className="!font-bold !text-lg" align="center">
                  Req/User
                </TableCell>
                <TableCell className="!font-bold !text-lg">
                  Question Set
                </TableCell>
                <TableCell className="!font-bold !text-lg" align="center">
                  Status
                </TableCell>
                <TableCell className="!font-bold !text-lg">Created</TableCell>
                <TableCell className="!font-bold !text-lg" align="center">
                  Actions
                </TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {loadTests.map((lt, idx) => {
                const chip = STATUS_CHIP[lt.status] || STATUS_CHIP.PENDING;
                return (
                  <TableRow
                    key={lt.load_test_id}
                    hover
                    sx={{
                      cursor: "pointer",
                      backgroundColor:
                        idx % 2 === 0 ? "transparent" : "rgba(0,0,0,0.02)",
                    }}
                    onClick={() => onViewDetail(lt.load_test_id)}
                  >
                    <TableCell>
                      <Typography
                        variant="body2"
                        noWrap
                        sx={{ maxWidth: 260 }}
                        title={lt.host}
                      >
                        {lt.host}
                      </Typography>
                    </TableCell>
                    <TableCell align="center">{lt.num_users}</TableCell>
                    <TableCell align="center">{lt.requests_per_user}</TableCell>
                    <TableCell>{lt.question_set_name || "—"}</TableCell>
                    <TableCell align="center">
                      <Box display="inline-flex" alignItems="center" gap={0.5}>
                        <Chip label={chip.label} color={chip.color} size="small" />
                        {lt.status === "RUNNING" && <CircularProgress size={14} />}
                      </Box>
                    </TableCell>
                    <TableCell>
                      {lt.created_at ? new Date(lt.created_at).toLocaleString() : "—"}
                    </TableCell>
                    <TableCell align="center">
                      {lt.status === "RUNNING" && (
                        <IconButton
                          size="small"
                          color="error"
                          title="Terminate"
                          disabled={cancellingId === lt.load_test_id}
                          onClick={(e) => handleCancel(e, lt)}
                        >
                          <StopIcon fontSize="small" />
                        </IconButton>
                      )}
                      <IconButton
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          onViewDetail(lt.load_test_id);
                        }}
                      >
                        <VisibilityIcon fontSize="small" />
                      </IconButton>
                      {lt.can_delete && lt.status !== "RUNNING" && lt.status !== "PENDING" && (
                        <IconButton
                          size="small"
                          color="error"
                          title="Delete"
                          aria-label="Delete load test"
                          disabled={deletingId === lt.load_test_id}
                          onClick={(e) => handleDelete(e, lt)}
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </>
  );
};

export default LoadTestList;

LoadTestList.propTypes = {
  onNewTest: PropTypes.func,
  onViewDetail: PropTypes.func,
};
