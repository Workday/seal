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
  IconButton,
  Tooltip,
} from "@mui/material";
import DeleteIcon from "@mui/icons-material/Delete";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import CompareArrowsIcon from "@mui/icons-material/CompareArrows";
import AddIcon from "@mui/icons-material/Add";

export default function BaselinesTab({ baselines, onCaptureOpen, onRunRegression, onCompare, onDelete }) {
  return (
    <>
      <Box sx={{ display: "flex", justifyContent: "flex-end", mb: 2 }}>
        <Button
          variant="contained"
          size="small"
          startIcon={<AddIcon />}
          onClick={onCaptureOpen}
        >
          Capture Preferred Baseline
        </Button>
      </Box>

      {baselines.length === 0 ? (
        <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
          No baselines captured yet. Run an eval suite first, then capture its results as your
          preferred baseline.
        </Typography>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Source</TableCell>
                <TableCell>Model Version</TableCell>
                <TableCell>Description</TableCell>
                <TableCell>Captured At</TableCell>
                <TableCell>Metrics</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {baselines.map((b) => (
                <TableRow key={b._id}>
                  <TableCell>
                    {b.suite_name || b.agent_name || b.suite_id || b.run_id || "\u2014"}
                    {b.source_type === "dialog_run" && (
                      <Chip label="Sim" size="small" sx={{ ml: 0.5, fontSize: "0.65rem" }} />
                    )}
                  </TableCell>
                  <TableCell>{b.model_version || "\u2014"}</TableCell>
                  <TableCell>{b.description || "\u2014"}</TableCell>
                  <TableCell>
                    {b.captured_at ? new Date(b.captured_at).toLocaleString() : "\u2014"}
                  </TableCell>
                  <TableCell>
                    {b.scores
                      ? Object.entries(b.scores).map(([k, v]) => (
                          <Chip
                            key={k}
                            label={`${k.replace(/_/g, " ")}: ${v}`}
                            size="small"
                            sx={{ mr: 0.5, mb: 0.5, fontSize: "0.7rem" }}
                          />
                        ))
                      : "\u2014"}
                  </TableCell>
                  <TableCell align="right">
                    <Tooltip title="Check for drift">
                      <IconButton size="small" color="primary" onClick={() => onRunRegression(b._id)}>
                        <PlayArrowIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                    <Tooltip title="Compare with latest">
                      <IconButton size="small" color="info" onClick={() => onCompare(b._id)}>
                        <CompareArrowsIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                    <Tooltip title="Delete baseline">
                      <IconButton size="small" color="error" onClick={() => onDelete(b._id)}>
                        <DeleteIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}
    </>
  );
}
