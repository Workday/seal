// Manage live-agent connections (A2A / MCP / OpenAI-compatible gateways).
// List existing, register new, run health probe, invoke a one-shot prompt.
import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import DeleteIcon from "@mui/icons-material/Delete";
import HealthAndSafetyIcon from "@mui/icons-material/HealthAndSafety";
import SendIcon from "@mui/icons-material/Send";
import AddIcon from "@mui/icons-material/Add";
import {
  fetchConnections,
  registerConnection,
  deleteConnection,
  checkHealth,
  invokeConnection,
} from "../../Redux/Slice/ConnectionsSlice";
import PropTypes from "prop-types";

const CONNECTION_TYPES = [
  { value: "a2a", label: "A2A — Agent-to-Agent (HTTP/JSON)" },
  { value: "mcp", label: "MCP — Model Context Protocol" },
  { value: "openai_compatible", label: "Intel EAT — OpenAI-compatible gateway" },
  { value: "custom_http", label: "Custom HTTP — plain prompt/response endpoint" },
];

const EMPTY_FORM = {
  name: "",
  connection_type: "a2a",
  base_url: "",
  auth_type: "bearer",
  auth_value: "",
  description: "",
  // a2a-specific
  agent_id: "",
  // mcp-specific
  tool_name: "ask_agent",
  arg_name: "prompt",
  transport: "http",
  // custom_http-specific
  method: "POST",
  prompt_field: "prompt",
  response_path: "",
  // openai_compatible-specific
  model: "",
  endpoint: "/v1/chat/completions",
  health_endpoint: "/v1/models",
  system_prompt: "",
  timeout_s: 60,
  tags: "",
};

function getConnectionTypeColor(connectionType) {
  if (connectionType === "a2a") return "primary";
  if (connectionType === "mcp") return "secondary";
  if (connectionType === "openai_compatible") return "success";
  return "info";
}

function getEmptyConnectionsMessage(status) {
  if (status === "loading") return "Loading…";
  return "No live connections registered yet. Click Register Connection to add an external agent target.";
}

function ConnectionTableRow({
  connection,
  health,
  invoke,
  dispatch,
  onInvokeOpen,
}) {
  const c = connection;
  return (
    <React.Fragment key={c._id}>
      <TableRow hover>
        <TableCell sx={{ fontWeight: 500 }}>{c.name}</TableCell>
        <TableCell>
          <Chip
            size="small"
            label={(c.connection_type || "").toUpperCase().replace("_", " ")}
            color={getConnectionTypeColor(c.connection_type)}
            variant="outlined"
          />
        </TableCell>
        <TableCell sx={{ fontFamily: "monospace", fontSize: "0.8rem" }}>
          {c.base_url}
        </TableCell>
        <TableCell>
          {c.has_auth ? (
            <Chip size="small" label={c.auth_type || "set"} color="success" variant="outlined" />
          ) : (
            <Chip size="small" label="none" />
          )}
        </TableCell>
        <TableCell>
          {(c.tags || []).map((t) => (
            <Chip key={t} label={t} size="small" sx={{ mr: 0.5 }} />
          ))}
        </TableCell>
        <TableCell>
          {health == null ? (
            <Typography variant="caption" color="text.secondary">—</Typography>
          ) : (
            <Chip
              size="small"
              label={health.ok ? "OK" : "Down"}
              color={health.ok ? "success" : "error"}
            />
          )}
        </TableCell>
        <TableCell align="right">
          <Tooltip title="Health probe">
            <IconButton size="small" onClick={() => dispatch(checkHealth(c._id))}>
              <HealthAndSafetyIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Invoke (send a prompt)">
            <IconButton
              size="small"
              color="primary"
              onClick={() => onInvokeOpen(c._id)}
            >
              <SendIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title="Delete">
            <IconButton
              size="small"
              color="error"
              onClick={() => {
                if (window.confirm(`Delete connection "${c.name}"?`)) {
                  dispatch(deleteConnection(c._id));
                }
              }}
            >
              <DeleteIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </TableCell>
      </TableRow>
      {health && health.detail && (
        <TableRow>
          <TableCell colSpan={7} sx={{ background: "#fafafa", py: 0.5 }}>
            <Typography variant="caption" sx={{ fontFamily: "monospace" }}>
              health: {health.detail}
            </Typography>
          </TableCell>
        </TableRow>
      )}
      {invoke && (
        <TableRow>
          <TableCell colSpan={7} sx={{ background: "#f5f9ff", py: 1 }}>
            <Typography variant="caption" color={invoke.status === "ok" ? "success.main" : "error.main"}>
              last invoke: status={invoke.status} latency={Math.round(invoke.latency_ms || 0)}ms
              {invoke.trace_id ? ` trace=${invoke.trace_id}` : ""}
            </Typography>
            {invoke.response && (
              <Typography
                variant="body2"
                sx={{ fontFamily: "monospace", mt: 0.5, whiteSpace: "pre-wrap" }}
              >
                {invoke.response.slice(0, 600)}{invoke.response.length > 600 ? "…" : ""}
              </Typography>
            )}
            {invoke.error && (
              <Typography variant="caption" color="error" sx={{ display: "block", mt: 0.5 }}>
                error: {invoke.error}
              </Typography>
            )}
          </TableCell>
        </TableRow>
      )}
    </React.Fragment>
  );
}

export default function ConnectionsManager() {
  const dispatch = useDispatch();
  const { items, healthByConnection, invokeByConnection, status, error } =
    useSelector((s) => s.connections);

  const [registerOpen, setRegisterOpen] = useState(false);
  const [form, setForm] = useState({ ...EMPTY_FORM });
  const [invokeOpenId, setInvokeOpenId] = useState(null);
  const [invokePrompt, setInvokePrompt] = useState("");

  useEffect(() => {
    dispatch(fetchConnections());
  }, [dispatch]);

  const updateField = (k, v) => setForm((f) => ({ ...f, [k]: v }));

  const submitRegister = async () => {
    const params = {};
    if (form.connection_type === "a2a") {
      if (form.agent_id) params.agent_id = form.agent_id;
    } else if (form.connection_type === "mcp") {
      params.transport = form.transport;
      params.tool_name = form.tool_name;
      params.arg_name = form.arg_name;
    } else if (form.connection_type === "custom_http") {
      params.method = form.method || "POST";
      params.prompt_field = form.prompt_field || "prompt";
      if (form.response_path) params.response_path = form.response_path;
    } else if (form.connection_type === "openai_compatible") {
      params.model = form.model.trim();
      params.endpoint = form.endpoint || "/v1/chat/completions";
      params.health_endpoint = form.health_endpoint || "/v1/models";
      if (form.system_prompt.trim()) params.system_prompt = form.system_prompt.trim();
    }
    const payload = {
      name: form.name.trim(),
      connection_type: form.connection_type,
      base_url: form.base_url.trim(),
      auth_type: form.auth_type,
      auth_value: form.auth_value,
      description: form.description,
      params,
      timeout_s: Number(form.timeout_s) || 60,
      tags: form.tags ? form.tags.split(",").map((t) => t.trim()).filter(Boolean) : [],
    };
    const res = await dispatch(registerConnection(payload));
    if (!res.error) {
      setRegisterOpen(false);
      setForm({ ...EMPTY_FORM });
      dispatch(fetchConnections());
    }
  };

  const runInvoke = async () => {
    if (!invokeOpenId || !invokePrompt.trim()) return;
    await dispatch(
      invokeConnection({ id: invokeOpenId, prompt: invokePrompt.trim() })
    );
  };

  return (
    <Box sx={{ p: 3 }}>
      <Stack direction="row" alignItems="center" justifyContent="space-between" mb={2}>
        <Box>
          <Typography variant="h5">Live-Agent Connections</Typography>
          <Typography variant="body2" color="text.secondary">
            Register A2A or MCP target systems so SEAL can drive them with prompts and capture traces.
          </Typography>
        </Box>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={() => setRegisterOpen(true)}
        >
          Register Connection
        </Button>
      </Stack>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{String(error)}</Alert>}

      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Type</TableCell>
              <TableCell>Base URL</TableCell>
              <TableCell>Auth</TableCell>
              <TableCell>Tags</TableCell>
              <TableCell>Health</TableCell>
              <TableCell align="right">Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {(items || []).length === 0 && (
              <TableRow>
                <TableCell colSpan={7}>
                  <Typography color="text.secondary" sx={{ py: 4, textAlign: "center" }}>
                    {getEmptyConnectionsMessage(status)}
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {(items || []).map((c) => (
              <ConnectionTableRow
                key={c._id}
                connection={c}
                health={healthByConnection[c._id]}
                invoke={invokeByConnection[c._id]}
                dispatch={dispatch}
                onInvokeOpen={(id) => { setInvokeOpenId(id); setInvokePrompt(""); }}
              />
            ))}
          </TableBody>
        </Table>
      </TableContainer>

      {/* Register dialog */}
      <Dialog open={registerOpen} onClose={() => setRegisterOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>Register Live Connection</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <FormControl fullWidth size="small">
              <InputLabel>Type</InputLabel>
              <Select
                value={form.connection_type}
                label="Type"
                onChange={(e) => updateField("connection_type", e.target.value)}
              >
                {CONNECTION_TYPES.map((t) => (
                  <MenuItem key={t.value} value={t.value}>{t.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
            <TextField
              label="Name" size="small" fullWidth
              value={form.name} onChange={(e) => updateField("name", e.target.value)}
              placeholder="dev-gtm-a2a"
            />
            <TextField
              label="Base URL" size="small" fullWidth
              value={form.base_url} onChange={(e) => updateField("base_url", e.target.value)}
              placeholder={form.connection_type === "a2a" ? "https://companion.example.internal" : form.connection_type === "openai_compatible" ? "https://intel-gateway.example.com" : "https://mcp-server.example/"}
            />
            <Stack direction="row" spacing={2}>
              <FormControl size="small" sx={{ minWidth: 140 }}>
                <InputLabel>Auth</InputLabel>
                <Select
                  value={form.auth_type} label="Auth"
                  onChange={(e) => updateField("auth_type", e.target.value)}
                >
                  <MenuItem value="bearer">Bearer Token</MenuItem>
                  <MenuItem value="header">Custom Header</MenuItem>
                  <MenuItem value="none">None</MenuItem>
                </Select>
              </FormControl>
              <TextField
                label={form.auth_type === "header" ? "Header (Name: value)" : "Token"}
                size="small" fullWidth
                type="password"
                value={form.auth_value}
                onChange={(e) => updateField("auth_value", e.target.value)}
                disabled={form.auth_type === "none"}
              />
            </Stack>
            {form.connection_type === "a2a" && (
              <TextField
                label="Agent ID (optional)" size="small" fullWidth
                value={form.agent_id}
                onChange={(e) => updateField("agent_id", e.target.value)}
                helperText="If the A2A endpoint hosts multiple agents"
              />
            )}
            {form.connection_type === "mcp" && (
              <Stack direction="row" spacing={2}>
                <TextField
                  label="Tool Name" size="small" fullWidth
                  value={form.tool_name}
                  onChange={(e) => updateField("tool_name", e.target.value)}
                  helperText="MCP tool to invoke as the agent"
                />
                <TextField
                  label="Arg Name" size="small" sx={{ width: 120 }}
                  value={form.arg_name}
                  onChange={(e) => updateField("arg_name", e.target.value)}
                />
              </Stack>
            )}
            {form.connection_type === "custom_http" && (
              <Stack direction="row" spacing={2}>
                <TextField
                  label="Method" size="small" sx={{ width: 110 }}
                  value={form.method}
                  onChange={(e) => updateField("method", e.target.value)}
                  helperText="HTTP verb"
                />
                <TextField
                  label="Prompt field" size="small" fullWidth
                  value={form.prompt_field}
                  onChange={(e) => updateField("prompt_field", e.target.value)}
                  helperText="JSON body key for the prompt (dotted ok)"
                />
                <TextField
                  label="Response path" size="small" fullWidth
                  value={form.response_path}
                  onChange={(e) => updateField("response_path", e.target.value)}
                  helperText="Dotted path to reply text (blank = auto)"
                />
              </Stack>
            )}
            {form.connection_type === "openai_compatible" && (
              <Stack spacing={2}>
                <TextField
                  label="Model" size="small" fullWidth required
                  value={form.model}
                  onChange={(e) => updateField("model", e.target.value)}
                  helperText="Model or route name configured in the Intel gateway"
                />
                <Stack direction="row" spacing={2}>
                  <TextField
                    label="Chat endpoint" size="small" fullWidth
                    value={form.endpoint}
                    onChange={(e) => updateField("endpoint", e.target.value)}
                    helperText="Default: /v1/chat/completions"
                  />
                  <TextField
                    label="Health endpoint" size="small" fullWidth
                    value={form.health_endpoint}
                    onChange={(e) => updateField("health_endpoint", e.target.value)}
                    helperText="Default: /v1/models"
                  />
                </Stack>
                <TextField
                  label="System prompt (optional)" size="small" fullWidth multiline minRows={2}
                  value={form.system_prompt}
                  onChange={(e) => updateField("system_prompt", e.target.value)}
                />
              </Stack>
            )}
            <TextField
              label="Description" size="small" fullWidth
              value={form.description}
              onChange={(e) => updateField("description", e.target.value)}
            />
            <Stack direction="row" spacing={2}>
              <TextField
                label="Tags (comma-separated)" size="small" fullWidth
                value={form.tags}
                onChange={(e) => updateField("tags", e.target.value)}
              />
              <TextField
                label="Timeout (s)" size="small" sx={{ width: 120 }}
                type="number"
                value={form.timeout_s}
                onChange={(e) => updateField("timeout_s", e.target.value)}
              />
            </Stack>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRegisterOpen(false)}>Cancel</Button>
          <Button variant="contained" onClick={submitRegister}
            disabled={!form.name.trim() || !form.base_url.trim()}>
            Register
          </Button>
        </DialogActions>
      </Dialog>

      {/* Invoke dialog */}
      <Dialog open={!!invokeOpenId} onClose={() => setInvokeOpenId(null)} maxWidth="md" fullWidth>
        <DialogTitle>
          Invoke connection
          {invokeOpenId && items.find((c) => c._id === invokeOpenId)?.name
            ? ` — ${items.find((c) => c._id === invokeOpenId).name}`
            : ""}
        </DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            Sends one prompt and persists the response as an imported_traces doc.
            Visible in the Trace Browser and judgeable via the Multi-Criterion Sweep.
          </Typography>
          <TextField
            label="Prompt" multiline rows={4} fullWidth
            value={invokePrompt}
            onChange={(e) => setInvokePrompt(e.target.value)}
            placeholder="What is the pricing model for healthcare?"
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setInvokeOpenId(null)}>Close</Button>
          <Button
            variant="contained" startIcon={<SendIcon />}
            onClick={runInvoke} disabled={!invokePrompt.trim()}
          >
            Send
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}

ConnectionTableRow.propTypes = {
  connection: PropTypes.any,
  health: PropTypes.object,
  invoke: PropTypes.object,
  dispatch: PropTypes.func,
  onInvokeOpen: PropTypes.func,
};
