import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  IconButton,
  Paper,
  TextField,
  Typography,
  MenuItem,
  CircularProgress,
} from "@mui/material";
import { ArrowBack as ArrowBackIcon, Send as SendIcon } from "@mui/icons-material";
import Swal from "sweetalert2";
import { fetchLoadTestQuestionSets, createLoadTest } from "../../Redux/Slice/LoadTestSlice";
import LoadTestTermTooltip from "./LoadTestTermTooltip";
import PropTypes from "prop-types";

const LoadTestForm = ({ onClose }) => {
  const dispatch = useDispatch();
  const questionSets = useSelector((state) => state.loadTest.questionSets);
  const loadingSets = useSelector((state) => state.loadTest.questionSetsStatus === "loading");
  const creating = useSelector((state) => state.loadTest.createStatus === "loading");

  const [host, setHost] = useState("");
  const [numUsers, setNumUsers] = useState(5);
  const [requestsPerUser, setRequestsPerUser] = useState(1);
  const [rampUpSeconds, setRampUpSeconds] = useState(10);
  const [questionSetId, setQuestionSetId] = useState("");

  useEffect(() => {
    dispatch(fetchLoadTestQuestionSets());
  }, [dispatch]);

  const handleSubmit = () => {
    if (!host.trim()) {
      Swal.fire("Validation", "Host URL is required.", "warning");
      return;
    }
    if (!questionSetId) {
      Swal.fire("Validation", "Please select a question set.", "warning");
      return;
    }
    if (numUsers < 1) {
      Swal.fire("Validation", "Number of users must be at least 1.", "warning");
      return;
    }

    dispatch(
      createLoadTest({
        host: host.trim(),
        num_users: Number(numUsers),
        requests_per_user: Number(requestsPerUser),
        ramp_up_seconds: Number(rampUpSeconds),
        question_set_id: questionSetId,
      })
    ).then((action) => {
      if (action.type.endsWith("/fulfilled")) {
        Swal.fire("Triggered", "Load test job submitted.", "success");
        onClose();
      } else {
        Swal.fire(
          "Error",
          action.payload?.detail || "Failed to trigger load test.",
          "error"
        );
      }
    });
  };

  return (
    <Box>
      <Box display="flex" alignItems="center" gap={1} mb={2}>
        <IconButton onClick={onClose}>
          <ArrowBackIcon />
        </IconButton>
        <Typography variant="h6" fontWeight={600}>
          New Load Test
        </Typography>
      </Box>

      <Paper sx={{ p: 3, display: "flex", flexDirection: "column", gap: 2.5 }}>
        <LoadTestTermTooltip term="host" wrap>
          <TextField
            label="Host URL"
            size="small"
            fullWidth
            value={host}
            onChange={(e) => setHost(e.target.value)}
            placeholder="https://your-app.databricksapps.com"
            InputLabelProps={{ required: true }}
          />
        </LoadTestTermTooltip>

        <LoadTestTermTooltip term="questionSet" wrap>
          <TextField
            label="Question Set"
            size="small"
            fullWidth
            select
            value={questionSetId}
            onChange={(e) => setQuestionSetId(e.target.value)}
            InputLabelProps={{ required: true }}
            disabled={loadingSets}
          >
            {loadingSets ? (
              <MenuItem disabled>Loading...</MenuItem>
            ) : questionSets.length === 0 ? (
              <MenuItem disabled>No question sets available</MenuItem>
            ) : (
              questionSets.map((qs) => (
                <MenuItem key={qs.question_set_id} value={qs.question_set_id}>
                  {qs.name} ({qs.count} questions)
                </MenuItem>
              ))
            )}
          </TextField>
        </LoadTestTermTooltip>

        <Box display="flex" gap={2}>
          <LoadTestTermTooltip term="users" wrap>
            <TextField
              label="Number of Users"
              size="small"
              type="number"
              value={numUsers}
              onChange={(e) => setNumUsers(e.target.value)}
              inputProps={{ min: 1 }}
              fullWidth
            />
          </LoadTestTermTooltip>
          <LoadTestTermTooltip term="requestsPerUser" wrap>
            <TextField
              label="Requests per User"
              size="small"
              type="number"
              value={requestsPerUser}
              onChange={(e) => setRequestsPerUser(e.target.value)}
              inputProps={{ min: 1 }}
              fullWidth
            />
          </LoadTestTermTooltip>
          <LoadTestTermTooltip term="rampUp" wrap>
            <TextField
              label="Ramp-up (seconds)"
              size="small"
              type="number"
              value={rampUpSeconds}
              onChange={(e) => setRampUpSeconds(e.target.value)}
              inputProps={{ min: 0 }}
              fullWidth
            />
          </LoadTestTermTooltip>
        </Box>

        <Box display="flex" gap={1} mt={1}>
          <Button
            variant="contained"
            startIcon={creating ? <CircularProgress size={16} color="inherit" /> : <SendIcon />}
            onClick={handleSubmit}
            disabled={creating}
          >
            {creating ? "Submitting..." : "Start Load Test"}
          </Button>
          <Button variant="outlined" onClick={onClose} disabled={creating}>
            Cancel
          </Button>
        </Box>
      </Paper>
    </Box>
  );
};

export default LoadTestForm;

LoadTestForm.propTypes = {
  onClose: PropTypes.func,
};
