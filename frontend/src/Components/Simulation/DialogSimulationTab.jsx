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
  Alert,
  TextField,
} from "@mui/material";
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import DeleteIcon from "@mui/icons-material/Delete";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import AddIcon from "@mui/icons-material/Add";
import FormControl from "@mui/material/FormControl";
import InputLabel from "@mui/material/InputLabel";
import Select from "@mui/material/Select";
import MenuItem from "@mui/material/MenuItem";
import Slider from "@mui/material/Slider";
import ToggleButton from "@mui/material/ToggleButton";
import ToggleButtonGroup from "@mui/material/ToggleButtonGroup";
import AgentDefinitionForm from "./AgentDefinitionForm";
import { runStatusChipColor } from "./simulationHelpers";

function DialogRunTableRow({ run, onSelect }) {
  return (
    <TableRow>
      <TableCell>{run.agent_name || run.agent_definition_id?.slice(-8)}</TableCell>
      <TableCell>
        <Chip
          label={run.mode === "replica" ? "Replica" : "Black-box"}
          size="small"
          variant="outlined"
        />
      </TableCell>
      <TableCell>
        <Chip label={run.status} size="small" color={runStatusChipColor(run.status)} />
      </TableCell>
      <TableCell>
        {run.started_at ? new Date(run.started_at).toLocaleString() : "\u2014"}
      </TableCell>
      <TableCell>
        {run.summary ? `${(run.summary.pass_rate * 100).toFixed(0)}%` : "\u2014"}
      </TableCell>
      <TableCell>{run.summary?.total ?? "\u2014"}</TableCell>
      <TableCell>
        {run.summary?.failed != null ? (
          <Typography
            color={run.summary.failed > 0 ? "error" : "inherit"}
            component="span"
          >
            {run.summary.failed}
          </Typography>
        ) : (
          "\u2014"
        )}
      </TableCell>
      <TableCell align="right">
        <Tooltip title="View details">
          <IconButton size="small" color="info" onClick={() => onSelect(run)}>
            <InfoOutlinedIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </TableCell>
    </TableRow>
  );
}

function ImportedScenariosTable({ scenarios, agentDefinitions, onDelete }) {
  if (scenarios.length === 0) {
    return (
      <Typography color="text.secondary" sx={{ textAlign: "center", py: 2 }}>
        No imported scenarios yet. Import traces and convert them to scenarios from the Traces tab.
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
            <TableCell>Scenarios</TableCell>
            <TableCell>Created</TableCell>
            <TableCell>Created By</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {scenarios.map((s) => {
            const agentDef = agentDefinitions.find((ad) => ad._id === s.agent_definition_id);
            return (
              <TableRow key={s._id}>
                <TableCell sx={{ fontWeight: 500 }}>
                  {agentDef?.name || s.agent_definition_id?.slice(-8)}
                </TableCell>
                <TableCell>
                  <Chip label={s.source || "trace_import"} size="small" variant="outlined" />
                </TableCell>
                <TableCell>{s.scenarios?.length || 0}</TableCell>
                <TableCell>
                  {s.created_at ? new Date(s.created_at).toLocaleDateString() : "\u2014"}
                </TableCell>
                <TableCell>{s.created_by || "\u2014"}</TableCell>
                <TableCell align="right">
                  <Tooltip title="Delete">
                    <IconButton size="small" color="error" onClick={() => onDelete(s._id)}>
                      <DeleteIcon fontSize="small" />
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

function AgentDefinitionsTable({ agentDefinitions, onDelete }) {
  if (agentDefinitions.length === 0) {
    return (
      <Typography color="text.secondary" sx={{ textAlign: "center", py: 2 }}>
        No agent definitions yet.
      </Typography>
    );
  }

  return (
    <TableContainer component={Paper} variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Name</TableCell>
            <TableCell>Connection</TableCell>
            <TableCell>Tools</TableCell>
            <TableCell>Created</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {agentDefinitions.map((ad) => (
            <TableRow key={ad._id}>
              <TableCell sx={{ fontWeight: 500 }}>{ad.name}</TableCell>
              <TableCell>{ad.connection_ref || "\u2014"}</TableCell>
              <TableCell>{ad.tools?.length || 0} tools</TableCell>
              <TableCell>
                {ad.created_at ? new Date(ad.created_at).toLocaleDateString() : "\u2014"}
              </TableCell>
              <TableCell align="right">
                <Tooltip title="Delete">
                  <IconButton size="small" color="error" onClick={() => onDelete(ad._id)}>
                    <DeleteIcon fontSize="small" />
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

function SimulationConfigForm({ simForm, setSimForm, agentDefinitions, onNewAgent, onRun, loading }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
      <Typography variant="subtitle2" sx={{ mb: 2, fontWeight: 600 }}>
        Configure Simulation
      </Typography>
      <Box display="flex" flexDirection="column" gap={2}>
        <Box display="flex" gap={2} alignItems="flex-end">
          <FormControl size="small" sx={{ minWidth: 250 }}>
            <InputLabel>Agent Definition</InputLabel>
            <Select
              value={simForm.agent_definition_id}
              label="Agent Definition"
              onChange={(e) => setSimForm({ ...simForm, agent_definition_id: e.target.value })}
            >
              {agentDefinitions.map((ad) => (
                <MenuItem key={ad._id} value={ad._id}>
                  {ad.name}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Button variant="outlined" size="small" startIcon={<AddIcon />} onClick={onNewAgent}>
            New Agent
          </Button>
        </Box>

        <Box display="flex" gap={2} alignItems="center">
          <Typography variant="body2" sx={{ minWidth: 60 }}>
            Mode:
          </Typography>
          <ToggleButtonGroup
            size="small"
            value={simForm.mode}
            exclusive
            onChange={(_, v) => v && setSimForm({ ...simForm, mode: v })}
          >
            <ToggleButton value="replica">Replica (White-box)</ToggleButton>
            <ToggleButton value="blackbox">Connection (Black-box)</ToggleButton>
          </ToggleButtonGroup>
        </Box>

        <Box display="flex" gap={3}>
          <TextField
            label="Scenarios"
            type="number"
            size="small"
            value={simForm.num_samples}
            onChange={(e) =>
              setSimForm({ ...simForm, num_samples: parseInt(e.target.value, 10) || 10 })
            }
            sx={{ width: 120 }}
            inputProps={{ min: 1, max: 100 }}
          />
          <TextField
            label="Cost Limit ($)"
            type="number"
            size="small"
            value={simForm.cost_limit}
            onChange={(e) =>
              setSimForm({ ...simForm, cost_limit: parseFloat(e.target.value) || 5 })
            }
            sx={{ width: 120 }}
            inputProps={{ min: 0.5, max: 50, step: 0.5 }}
          />
          <Box sx={{ width: 250 }}>
            <Typography variant="caption" color="text.secondary">
              Difficulty Range: {simForm.difficulty[0]} - {simForm.difficulty[1]}
            </Typography>
            <Slider
              value={simForm.difficulty}
              onChange={(_, v) => setSimForm({ ...simForm, difficulty: v })}
              min={1}
              max={10}
              valueLabelDisplay="auto"
              size="small"
            />
          </Box>
        </Box>

        <Box display="flex" justifyContent="flex-end">
          <Button
            variant="contained"
            startIcon={<PlayArrowIcon />}
            onClick={onRun}
            disabled={!simForm.agent_definition_id || loading}
          >
            {loading ? "Running..." : "Run Simulation"}
          </Button>
        </Box>
      </Box>
    </Paper>
  );
}

export default function DialogSimulationTab({
  showAgentForm,
  onAgentFormBack,
  simForm,
  setSimForm,
  agentDefinitions,
  onNewAgent,
  onRun,
  loading,
  activeDialogRun,
  dialogRuns,
  scenarios,
  onSelectRun,
  onDeleteAgent,
  onDeleteScenario,
}) {
  if (showAgentForm) {
    return <AgentDefinitionForm onBack={onAgentFormBack} />;
  }

  return (
    <>
      <Alert
        severity="info"
        icon={<InfoOutlinedIcon fontSize="small" />}
        sx={{ mb: 2, "& .MuiAlert-message": { fontSize: "0.85rem" } }}
      >
        <strong>Dialog Simulation</strong> uses IntellAgent to run multi-turn conversations
        between a simulated user and your agent. It decomposes the system prompt into a policy
        graph, generates test scenarios at varying difficulty levels, and scores pass/fail based
        on policy adherence.
      </Alert>

      <SimulationConfigForm
        simForm={simForm}
        setSimForm={setSimForm}
        agentDefinitions={agentDefinitions}
        onNewAgent={onNewAgent}
        onRun={onRun}
        loading={loading}
      />

      {activeDialogRun && (
        <Alert severity="success" sx={{ mb: 2 }}>
          Simulation started (task: {activeDialogRun.task_id || activeDialogRun.run_id}). Results
          will appear below when complete.
        </Alert>
      )}

      <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
        Simulation Runs
      </Typography>
      {dialogRuns.length === 0 ? (
        <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
          No dialog simulations yet. Create an agent definition and run a simulation.
        </Typography>
      ) : (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Agent</TableCell>
                <TableCell>Mode</TableCell>
                <TableCell>Status</TableCell>
                <TableCell>Started</TableCell>
                <TableCell>Pass Rate</TableCell>
                <TableCell>Total</TableCell>
                <TableCell>Failed</TableCell>
                <TableCell align="right">Actions</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {dialogRuns.map((r) => (
                <DialogRunTableRow
                  key={r.run_id || r._id}
                  run={r}
                  onSelect={onSelectRun}
                />
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Typography variant="subtitle2" sx={{ mt: 3, mb: 1, fontWeight: 600 }}>
        Agent Definitions
      </Typography>
      <AgentDefinitionsTable agentDefinitions={agentDefinitions} onDelete={onDeleteAgent} />

      <Typography variant="subtitle2" sx={{ mt: 3, mb: 1, fontWeight: 600 }}>
        Imported Scenarios (from Traces)
      </Typography>
      <ImportedScenariosTable
        scenarios={scenarios}
        agentDefinitions={agentDefinitions}
        onDelete={onDeleteScenario}
      />
    </>
  );
}
