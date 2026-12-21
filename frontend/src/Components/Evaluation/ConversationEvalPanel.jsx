import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  IconButton,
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
import AddIcon from "@mui/icons-material/Add";
import RefreshIcon from "@mui/icons-material/Refresh";
import DeleteIcon from "@mui/icons-material/Delete";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import ForumIcon from "@mui/icons-material/Forum";
import {
  fetchConversations,
  createConversation,
  fetchConversation,
  deleteConversation,
  evaluateConversation,
  clearActiveConversation,
} from "../../Redux/Slice/ConversationSlice";
import PropTypes from "prop-types";

const VERDICT_COLORS = {
  pass: "success",
  partial: "warning",
  fail: "error",
  not_scored: "default",
};

const EMPTY_TURN = { role: "user", content: "", expected_output: "" };

function turnRowKey(turn) {
  return turn.turn_id || `turn-${turn.role}-${(turn.content || "").slice(0, 48)}`;
}

export default function ConversationEvalPanel() {
  usePageTitle("Conversations");
  const dispatch = useDispatch();
  const {
    conversations,
    activeConversation,
    activeEvaluation,
    evaluating,
    error,
  } = useSelector((s) => s.conversations);

  const [createOpen, setCreateOpen] = useState(false);
  const [conversationName, setConversationName] = useState("");
  const [description, setDescription] = useState("");
  const [turns, setTurns] = useState([
    { ...EMPTY_TURN },
    { ...EMPTY_TURN, role: "assistant" },
  ]);

  useEffect(() => {
    dispatch(fetchConversations());
  }, [dispatch]);

  const resetCreateForm = () => {
    setConversationName("");
    setDescription("");
    setTurns([{ ...EMPTY_TURN }, { ...EMPTY_TURN, role: "assistant" }]);
  };

  const updateTurn = (idx, field, value) => {
    setTurns((prev) =>
      prev.map((t, i) => (i === idx ? { ...t, [field]: value } : t))
    );
  };

  const addTurn = () => {
    // Alternate user/assistant by default so multi-turn conversations
    // build naturally.
    const nextRole =
      turns.length === 0 || turns[turns.length - 1].role === "assistant"
        ? "user"
        : "assistant";
    setTurns((prev) => [...prev, { ...EMPTY_TURN, role: nextRole }]);
  };

  const removeTurn = (idx) => {
    setTurns((prev) => prev.filter((_, i) => i !== idx));
  };

  const canSubmit =
    conversationName.trim().length > 0 &&
    turns.length > 0 &&
    turns.every((t) => t.content.trim().length > 0);

  const handleCreate = async () => {
    const payload = {
      conversation_name: conversationName.trim(),
      description: description.trim(),
      turns: turns.map((t) => ({
        role: t.role,
        content: t.content,
        expected_output: t.expected_output || undefined,
      })),
    };
    const result = await dispatch(createConversation(payload));
    if (!result.error) {
      setCreateOpen(false);
      resetCreateForm();
    }
  };

  return (
    <Box sx={{ p: 2 }} data-testid="conversation-eval-panel">
      <Stack
        direction="row"
        alignItems="center"
        justifyContent="space-between"
        sx={{ mb: 2 }}
      >
        <Stack direction="row" alignItems="center" spacing={1}>
          <ForumIcon />
          <Typography variant="h5">Conversational Evaluations</Typography>
        </Stack>
        <Stack direction="row" spacing={1}>
          <Tooltip title="Reload conversations">
            <IconButton
              onClick={() => dispatch(fetchConversations())}
              data-testid="conversations-refresh-btn"
            >
              <RefreshIcon />
            </IconButton>
          </Tooltip>
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => setCreateOpen(true)}
            data-testid="conversations-create-btn"
          >
            New Conversation
          </Button>
        </Stack>
      </Stack>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {typeof error === "string" ? error : JSON.stringify(error)}
        </Alert>
      )}

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="subtitle1" sx={{ mb: 1 }}>
          Saved conversations
        </Typography>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Turns</TableCell>
                <TableCell>Last verdict</TableCell>
                <TableCell>Aggregate</TableCell>
                <TableCell>Created</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {conversations.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} align="center">
                    <Typography variant="body2" color="text.secondary">
                      No conversations yet. Click "New Conversation" to
                      author a multi-turn dataset.
                    </Typography>
                  </TableCell>
                </TableRow>
              )}
              {conversations.map((c) => {
                const verdict =
                  c.last_evaluation?.summary?.verdict || "not_scored";
                const agg = c.last_evaluation?.summary?.aggregate_score;
                return (
                  <TableRow
                    key={c.conversation_id}
                    hover
                    sx={{ cursor: "pointer" }}
                    onClick={() => dispatch(fetchConversation(c.conversation_id))}
                    data-testid={`conversation-row-${c.conversation_id}`}
                  >
                    <TableCell>{c.conversation_name}</TableCell>
                    <TableCell>{c.turn_count ?? (c.turns || []).length}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={verdict}
                        color={VERDICT_COLORS[verdict] || "default"}
                      />
                    </TableCell>
                    <TableCell>
                      {typeof agg === "number" ? agg.toFixed(3) : "—"}
                    </TableCell>
                    <TableCell>
                      {c.created_at
                        ? new Date(c.created_at).toLocaleString()
                        : "—"}
                    </TableCell>
                    <TableCell>
                      <IconButton
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          dispatch(deleteConversation(c.conversation_id));
                        }}
                        data-testid={`conversation-delete-${c.conversation_id}`}
                      >
                        <DeleteIcon fontSize="small" />
                      </IconButton>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      {/* Create dialog */}
      <Dialog
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle>New Multi-Turn Conversation</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              label="Conversation name"
              size="small"
              fullWidth
              value={conversationName}
              onChange={(e) => setConversationName(e.target.value)}
              inputProps={{ "data-testid": "conversation-name-input" }}
            />
            <TextField
              label="Description (optional)"
              size="small"
              fullWidth
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              multiline
              minRows={2}
            />
            <Divider textAlign="left">
              <Typography variant="caption">
                Turns ({turns.length})
              </Typography>
            </Divider>
            {turns.map((turn, idx) => (
              <Paper
                key={turnRowKey(turn)}
                variant="outlined"
                sx={{ p: 1.5 }}
                data-testid={`turn-${idx}`}
              >
                <Stack
                  direction="row"
                  spacing={1}
                  alignItems="flex-start"
                  sx={{ mb: 1 }}
                >
                  <Select
                    size="small"
                    value={turn.role}
                    onChange={(e) => updateTurn(idx, "role", e.target.value)}
                    inputProps={{ "data-testid": `turn-${idx}-role` }}
                  >
                    <MenuItem value="user">user</MenuItem>
                    <MenuItem value="assistant">assistant</MenuItem>
                    <MenuItem value="system">system</MenuItem>
                  </Select>
                  <Typography variant="caption" sx={{ pt: 1 }}>
                    Turn {idx + 1}
                  </Typography>
                  <Box sx={{ flexGrow: 1 }} />
                  <IconButton
                    size="small"
                    onClick={() => removeTurn(idx)}
                    disabled={turns.length <= 1}
                    data-testid={`turn-${idx}-remove`}
                  >
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </Stack>
                <TextField
                  label="Content"
                  size="small"
                  fullWidth
                  multiline
                  minRows={2}
                  value={turn.content}
                  onChange={(e) => updateTurn(idx, "content", e.target.value)}
                  inputProps={{ "data-testid": `turn-${idx}-content` }}
                />
                {turn.role === "assistant" && (
                  <TextField
                    label="Expected output (optional — required for turn scoring)"
                    size="small"
                    fullWidth
                    multiline
                    minRows={2}
                    sx={{ mt: 1 }}
                    value={turn.expected_output}
                    onChange={(e) =>
                      updateTurn(idx, "expected_output", e.target.value)
                    }
                    inputProps={{ "data-testid": `turn-${idx}-expected` }}
                  />
                )}
              </Paper>
            ))}
            <Button
              size="small"
              startIcon={<AddIcon />}
              onClick={addTurn}
              data-testid="add-turn-btn"
            >
              Add turn
            </Button>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setCreateOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            disabled={!canSubmit}
            onClick={handleCreate}
            data-testid="conversation-save-btn"
          >
            Save
          </Button>
        </DialogActions>
      </Dialog>

      {/* Detail + evaluate dialog */}
      <Dialog
        open={Boolean(activeConversation)}
        onClose={() => dispatch(clearActiveConversation())}
        maxWidth="md"
        fullWidth
      >
        {activeConversation && (
          <>
            <DialogTitle>
              {activeConversation.conversation_name}{" "}
              <Chip
                size="small"
                sx={{ ml: 1 }}
                label={
                  activeEvaluation?.summary?.verdict ||
                  activeConversation.last_evaluation?.summary?.verdict ||
                  "not_scored"
                }
                color={
                  VERDICT_COLORS[
                    activeEvaluation?.summary?.verdict ||
                      activeConversation.last_evaluation?.summary?.verdict ||
                      "not_scored"
                  ] || "default"
                }
              />
            </DialogTitle>
            <DialogContent>
              {activeConversation.description && (
                <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
                  {activeConversation.description}
                </Typography>
              )}
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                Turns
              </Typography>
              <Stack spacing={1} sx={{ mb: 2 }}>
                {(activeConversation.turns || []).map((t) => (
                  <Paper
                    key={t.turn_index}
                    variant="outlined"
                    sx={{ p: 1.5 }}
                    data-testid={`active-turn-${t.turn_index}`}
                  >
                    <Stack direction="row" spacing={1} alignItems="center">
                      <Chip size="small" label={t.role} />
                      <Typography variant="caption" color="text.secondary">
                        Turn {t.turn_index + 1}
                      </Typography>
                    </Stack>
                    <Typography variant="body2" sx={{ mt: 0.5 }}>
                      {t.content}
                    </Typography>
                    {t.expected_output && (
                      <Typography
                        variant="caption"
                        color="text.secondary"
                        sx={{ display: "block", mt: 0.5 }}
                      >
                        Expected: {t.expected_output}
                      </Typography>
                    )}
                  </Paper>
                ))}
              </Stack>

              {(activeEvaluation ||
                activeConversation.last_evaluation) && (
                <>
                  <Divider sx={{ my: 1 }} />
                  <Typography variant="subtitle2" sx={{ mb: 1 }}>
                    Turn-level scores
                  </Typography>
                  <EvaluationTable
                    evaluation={
                      activeEvaluation || activeConversation.last_evaluation
                    }
                  />
                </>
              )}
            </DialogContent>
            <DialogActions>
              <Button
                variant="contained"
                startIcon={<PlayArrowIcon />}
                disabled={evaluating}
                onClick={() =>
                  dispatch(
                    evaluateConversation(activeConversation.conversation_id)
                  )
                }
                data-testid="evaluate-btn"
              >
                {evaluating ? <CircularProgress size={16} /> : "Evaluate"}
              </Button>
              <Button onClick={() => dispatch(clearActiveConversation())}>
                Close
              </Button>
            </DialogActions>
          </>
        )}
      </Dialog>
    </Box>
  );
}

const PROGRESSION_COLORS = {
  improving: "success",
  stable: "default",
  degrading: "error",
  insufficient: "default",
};

function repetitionRateColor(rate) {
  const value = rate ?? 0;
  if (value >= 0.5) return "error";
  if (value >= 0.25) return "warning";
  return "default";
}

function formatProgressionSuffix(progression) {
  if (progression?.delta === null || progression?.delta === undefined) {
    return "";
  }
  const sign = progression.delta > 0 ? "+" : "";
  return ` (${sign}${progression.delta.toFixed(2)})`;
}

function ConversationMetrics({ metrics }) {
  if (!metrics) return null;
  const { context_retention, repetition_rate, progression } = metrics;
  const retentionPct = ((context_retention ?? 0) * 100).toFixed(1);
  const repetitionPct = ((repetition_rate ?? 0) * 100).toFixed(1);
  const progressionLabel = progression?.label || "insufficient";
  return (
    <Box sx={{ mt: 1, mb: 2 }} data-testid="conversation-metrics">
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        Conversation-level metrics
      </Typography>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
        <Tooltip title="Avg token overlap between each assistant turn and the prior user turn. Higher = assistant stays on-topic.">
          <Chip
            size="small"
            variant="outlined"
            label={`Context retention: ${retentionPct}%`}
            data-testid="metric-context-retention"
          />
        </Tooltip>
        <Tooltip title="Fraction of assistant turns that closely mirror the previous assistant turn. Higher = agent is regurgitating.">
          <Chip
            size="small"
            variant="outlined"
            color={repetitionRateColor(repetition_rate)}
            label={`Repetition rate: ${repetitionPct}%`}
            data-testid="metric-repetition-rate"
          />
        </Tooltip>
        <Tooltip title="Trend between the first and second halves of scored turns. Insufficient when fewer than 4 scored turns.">
          <Chip
            size="small"
            color={PROGRESSION_COLORS[progressionLabel] || "default"}
            label={`Progression: ${progressionLabel}${formatProgressionSuffix(progression)}`}
            data-testid="metric-progression"
          />
        </Tooltip>
      </Stack>
    </Box>
  );
}

function EvaluationTable({ evaluation }) {
  const summary = evaluation?.summary || {};
  const results = evaluation?.turn_results || [];
  const scored = results.filter((r) => r.status === "scored");
  if (scored.length === 0) {
    return (
      <>
        <ConversationMetrics metrics={summary.conversation_metrics} />
        <Alert severity="info" data-testid="no-scored-turns">
          No turns were scored. Add an `expected_output` to at least one
          assistant turn and evaluate again.
        </Alert>
      </>
    );
  }
  return (
    <Box>
      <ConversationMetrics metrics={summary.conversation_metrics} />
      <Stack direction="row" spacing={2} sx={{ mb: 1 }}>
        <Typography variant="body2">
          Scored: {summary.scored_turns ?? 0}
        </Typography>
        <Typography variant="body2">
          Passed: {summary.passed_turns ?? 0}
        </Typography>
        <Typography variant="body2">
          Aggregate: {(summary.aggregate_score ?? 0).toFixed(3)}
        </Typography>
        <Typography variant="body2">
          Pass rate: {((summary.pass_rate ?? 0) * 100).toFixed(1)}%
        </Typography>
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Turn</TableCell>
              <TableCell>Role</TableCell>
              <TableCell>Similarity</TableCell>
              <TableCell>Length ratio</TableCell>
              <TableCell>Score</TableCell>
              <TableCell>Verdict</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {scored.map((r) => (
              <TableRow
                key={r.turn_index}
                data-testid={`score-row-${r.turn_index}`}
              >
                <TableCell>{r.turn_index + 1}</TableCell>
                <TableCell>{r.role}</TableCell>
                <TableCell>{r.metrics?.similarity}</TableCell>
                <TableCell>{r.metrics?.length_ratio}</TableCell>
                <TableCell>{r.metrics?.score}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={r.verdict}
                    color={VERDICT_COLORS[r.verdict] || "default"}
                  />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Box>
  );
}

ConversationMetrics.propTypes = {
  metrics: PropTypes.object,
};

EvaluationTable.propTypes = {
  evaluation: PropTypes.object,
};
