import React from "react";
import {
  Typography,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Chip,
  IconButton,
  Tooltip,
} from "@mui/material";
import CompareArrowsIcon from "@mui/icons-material/CompareArrows";
import { driftCheckSourceLabel, driftCheckSummary } from "./simulationHelpers";

export default function DriftChecksTab({ runs, onCompare }) {
  if (runs.length === 0) {
    return (
      <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
        No drift checks yet. Capture a preferred baseline and run a drift check.
      </Typography>
    );
  }

  return (
    <TableContainer component={Paper} variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Run ID</TableCell>
            <TableCell>Source</TableCell>
            <TableCell>Run At</TableCell>
            <TableCell>Result</TableCell>
            <TableCell>Drifted Metrics</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {runs.map((r) => {
            const { driftDetected, driftedCount } = driftCheckSummary(r);
            return (
            <TableRow key={r._id}>
              <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                {r._id?.slice(-8)}
              </TableCell>
              <TableCell>{driftCheckSourceLabel(r)}</TableCell>
              <TableCell>{r.run_at ? new Date(r.run_at).toLocaleString() : "\u2014"}</TableCell>
              <TableCell>
                <Chip
                  label={driftDetected ? "DRIFT DETECTED" : "NO DRIFT"}
                  color={driftDetected ? "error" : "success"}
                  size="small"
                />
              </TableCell>
              <TableCell>{driftedCount}</TableCell>
              <TableCell align="right">
                <Tooltip title="View drift analysis">
                  <IconButton
                    size="small"
                    color="info"
                    onClick={() => onCompare(r.baseline_id, r._id)}
                  >
                    <CompareArrowsIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </TableCell>
            </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
