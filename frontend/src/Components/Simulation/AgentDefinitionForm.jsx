import React, { useState } from "react";
import { useDispatch } from "react-redux";
import {
  Box,
  Button,
  TextField,
  Typography,
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import AddIcon from "@mui/icons-material/Add";
import DeleteIcon from "@mui/icons-material/Delete";
import { saveAgentDefinition } from "../../Redux/Slice/SimulationSlice";
import Swal from "sweetalert2";

export default function AgentDefinitionForm({ onBack, existingDef }) {
  const dispatch = useDispatch();
  const [name, setName] = useState(existingDef?.name || "");
  const [systemPrompt, setSystemPrompt] = useState(
    existingDef?.system_prompt || ""
  );
  const [tools, setTools] = useState(
    existingDef?.tools || [{ name: "", description: "", parameters: "" }]
  );
  const [connectionRef, setConnectionRef] = useState(
    existingDef?.connection_ref || ""
  );
  const [saving, setSaving] = useState(false);

  const handleAddTool = () => {
    setTools([...tools, { name: "", description: "", parameters: "" }]);
  };

  const handleRemoveTool = (index) => {
    setTools(tools.filter((_, i) => i !== index));
  };

  const handleToolChange = (index, field, value) => {
    const updated = [...tools];
    updated[index] = { ...updated[index], [field]: value };
    setTools(updated);
  };

  const handleSave = async () => {
    if (!name.trim() || !systemPrompt.trim()) {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "warning",
        title: "Name and System Prompt are required",
        showConfirmButton: false,
        timer: 3000,
      });
      return;
    }

    const parsedTools = tools
      .filter((t) => t.name.trim())
      .map((t) => {
        let params = {};
        try {
          params = t.parameters ? JSON.parse(t.parameters) : {};
        } catch {
          params = {};
        }
        return {
          name: t.name,
          description: t.description,
          parameters: params,
        };
      });

    setSaving(true);
    const res = await dispatch(
      saveAgentDefinition({
        name,
        system_prompt: systemPrompt,
        tools: parsedTools,
        connection_ref: connectionRef,
      })
    );
    setSaving(false);

    if (saveAgentDefinition.fulfilled.match(res)) {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "success",
        title: "Agent definition saved",
        showConfirmButton: false,
        timer: 3000,
      });
      onBack?.();
    } else {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "error",
        title: "Failed to save agent definition",
        showConfirmButton: false,
        timer: 3000,
      });
    }
  };

  return (
    <Box>
      <Box display="flex" alignItems="center" mb={2}>
        <IconButton onClick={onBack}>
          <ArrowBackIcon />
        </IconButton>
        <Typography variant="h6" className="!font-semibold">
          {existingDef ? "Edit" : "New"} Agent Definition
        </Typography>
      </Box>

      <Box display="flex" flexDirection="column" gap={2} maxWidth={800}>
        <TextField
          label="Agent Name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          size="small"
          fullWidth
          required
        />

        <TextField
          label="System Prompt"
          value={systemPrompt}
          onChange={(e) => setSystemPrompt(e.target.value)}
          multiline
          minRows={6}
          maxRows={16}
          fullWidth
          placeholder="Define the agent's behavior, policies, and instructions..."
          helperText="This prompt defines what the agent should do. IntellAgent will decompose it into a policy graph for testing."
        />

        <TextField
          label="Connection Reference (optional)"
          value={connectionRef}
          onChange={(e) => setConnectionRef(e.target.value)}
          size="small"
          fullWidth
          placeholder="e.g., aisera — link to existing connection for black-box mode"
        />

        <Typography variant="subtitle1" className="!font-semibold !mt-2">
          Tool Definitions
        </Typography>
        <Typography variant="caption" color="textSecondary">
          Define the tools/functions the agent can use. Parameters should be
          valid JSON schema.
        </Typography>

        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Tool Name</TableCell>
                <TableCell>Description</TableCell>
                <TableCell>Parameters (JSON)</TableCell>
                <TableCell width={50} />
              </TableRow>
            </TableHead>
            <TableBody>
              {tools.map((tool, idx) => (
                <TableRow key={tool.name || `tool-${tool.description || "unnamed"}`}>
                  <TableCell>
                    <TextField
                      size="small"
                      value={tool.name}
                      onChange={(e) =>
                        handleToolChange(idx, "name", e.target.value)
                      }
                      placeholder="lookup_policy"
                      fullWidth
                    />
                  </TableCell>
                  <TableCell>
                    <TextField
                      size="small"
                      value={tool.description}
                      onChange={(e) =>
                        handleToolChange(idx, "description", e.target.value)
                      }
                      placeholder="Look up HR policy by topic"
                      fullWidth
                    />
                  </TableCell>
                  <TableCell>
                    <TextField
                      size="small"
                      value={tool.parameters}
                      onChange={(e) =>
                        handleToolChange(idx, "parameters", e.target.value)
                      }
                      placeholder='{"type":"object","properties":{}}'
                      fullWidth
                      multiline
                      maxRows={3}
                    />
                  </TableCell>
                  <TableCell>
                    <IconButton
                      size="small"
                      onClick={() => handleRemoveTool(idx)}
                    >
                      <DeleteIcon fontSize="small" />
                    </IconButton>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>

        <Button startIcon={<AddIcon />} onClick={handleAddTool} size="small">
          Add Tool
        </Button>

        <Box display="flex" justifyContent="flex-end" gap={2} mt={2}>
          <Button variant="outlined" onClick={onBack}>
            Cancel
          </Button>
          <Button variant="contained" onClick={handleSave} disabled={saving}>
            {saving ? "Saving..." : "Save Agent Definition"}
          </Button>
        </Box>
      </Box>
    </Box>
  );
}
