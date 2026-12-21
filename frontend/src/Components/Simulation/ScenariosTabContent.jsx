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
import DeleteIcon from "@mui/icons-material/Delete";
import {
  formatScenarioCreatedAt,
  resolveScenarioAgentName,
} from "./simulationHelpers";

function ScenarioTableRow({ scenario, agentDefinitions, onDelete }) {
  const s = scenario || {};
  const innerScenariosLen = Array.isArray(s.scenarios) ? s.scenarios.length : 0;

  return (
    <TableRow>
      <TableCell sx={{ fontWeight: 500 }}>
        {resolveScenarioAgentName(s, agentDefinitions)}
      </TableCell>
      <TableCell>
        <Chip label={String(s.source || "trace_import")} size="small" variant="outlined" />
      </TableCell>
      <TableCell sx={{ fontFamily: "monospace", fontSize: "0.8rem" }}>
        {String(s.source_import_id || "—")}
      </TableCell>
      <TableCell>
        <Chip
          label={`${innerScenariosLen} items`}
          size="small"
          color={innerScenariosLen > 0 ? "primary" : "default"}
        />
      </TableCell>
      <TableCell>{formatScenarioCreatedAt(s.created_at)}</TableCell>
      <TableCell>{String(s.created_by || "—")}</TableCell>
      <TableCell align="right">
        <Tooltip title="Delete">
          <IconButton size="small" color="error" onClick={() => s._id && onDelete(s._id)}>
            <DeleteIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </TableCell>
    </TableRow>
  );
}

export default function ScenariosTabContent({ scenarios, agentDefinitions, onDelete }) {
  const safeScenarios = Array.isArray(scenarios) ? scenarios : [];
  const safeAgentDefs = Array.isArray(agentDefinitions) ? agentDefinitions : [];

  if (safeScenarios.length === 0) {
    return (
      <Typography color="text.secondary" sx={{ textAlign: "center", py: 6 }}>
        No imported scenarios yet. Go to the <strong>Traces</strong> tab, import traces from
        MLflow, and click <em>Convert to scenarios</em>.
      </Typography>
    );
  }

  return (
    <TableContainer component={Paper} variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Agent Definition</TableCell>
            <TableCell>Source</TableCell>
            <TableCell>Source Import</TableCell>
            <TableCell>Scenarios</TableCell>
            <TableCell>Created</TableCell>
            <TableCell>Created By</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {safeScenarios.map((rawS) => (
            <ScenarioTableRow
              key={rawS?._id || rawS?.scenario_id || rawS?.source_import_id}
              scenario={rawS}
              agentDefinitions={safeAgentDefs}
              onDelete={onDelete}
            />
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
