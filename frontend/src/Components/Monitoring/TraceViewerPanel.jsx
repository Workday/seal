/**
 * TraceViewerPanel — rich trace viewer inspired by agent-prism.
 *
 * Two-panel layout:
 *   Left  — collapsible span tree with timeline waterfall bars
 *   Right — selected span detail (input/output, attributes, raw JSON)
 *
 * Uses agent-prism data utilities (formatDuration, findTimeRange, getTimelineData)
 * and MUI for the UI layer.
 */
import React, { useState, useMemo, useCallback, useEffect } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Collapse,
  Divider,
  IconButton,
  Paper,
  Stack,
  Tab,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import ChevronRightIcon from "@mui/icons-material/ChevronRight";
import AccessTimeIcon from "@mui/icons-material/AccessTime";
import TokenIcon from "@mui/icons-material/DataObject";
import AttachMoneyIcon from "@mui/icons-material/AttachMoney";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import BookmarkAddIcon from "@mui/icons-material/BookmarkAdd";
import {
  formatDuration,
  findTimeRange,
  getTimelineData,
  flattenSpans,
} from "@evilmartians/agent-prism-data";

import { adaptMlflowTrace } from "./mlflowTraceAdapter";
import {
  scoreToolCorrectness,
  scoreTaskCompletion,
  scoreReasoningQuality,
  clearAgentEvalResults,
} from "../../Redux/Slice/JudgeSlice";

// ── Span category colors & labels ──

const CATEGORY_CONFIG = {
  llm_call: { label: "LLM", color: "#7c3aed" },
  tool_execution: { label: "Tool", color: "#ea580c" },
  agent_invocation: { label: "Agent", color: "#0284c7" },
  chain_operation: { label: "Chain", color: "#0d9488" },
  retrieval: { label: "Retrieval", color: "#059669" },
  embedding: { label: "Embedding", color: "#d97706" },
  create_agent: { label: "Create Agent", color: "#6366f1" },
  guardrail: { label: "Guardrail", color: "#dc2626" },
  span: { label: "Span", color: "#6b7280" },
  event: { label: "Event", color: "#8b5cf6" },
  unknown: { label: "Unknown", color: "#9ca3af" },
};

const STATUS_COLORS = {
  success: "#16a34a",
  error: "#dc2626",
  warning: "#d97706",
  pending: "#6b7280",
};

// ── SpanTreeNode ──

function SpanTreeNode({
  span,
  level,
  selectedId,
  onSelect,
  expanded,
  onToggle,
  minStart,
  maxEnd,
}) {
  const hasChildren = span.children && span.children.length > 0;
  const isExpanded = expanded.has(span.id);
  const isSelected = selectedId === span.id;
  const cat = CATEGORY_CONFIG[span.type] || CATEGORY_CONFIG.unknown;
  const timeline = getTimelineData({ spanCard: span, minStart, maxEnd });

  return (
    <>
      <Box
        onClick={() => onSelect(span)}
        sx={{
          display: "flex",
          alignItems: "center",
          gap: 0.5,
          px: 1,
          py: 0.5,
          pl: 1 + level * 2,
          cursor: "pointer",
          bgcolor: isSelected ? "action.selected" : "transparent",
          "&:hover": { bgcolor: isSelected ? "action.selected" : "action.hover" },
          borderLeft: isSelected ? "3px solid" : "3px solid transparent",
          borderColor: isSelected ? "primary.main" : "transparent",
          minHeight: 36,
        }}
      >
        {/* Expand toggle */}
        <Box sx={{ width: 24, flexShrink: 0 }}>
          {hasChildren && (
            <IconButton
              size="small"
              onClick={(e) => {
                e.stopPropagation();
                onToggle(span.id);
              }}
              sx={{ p: 0 }}
            >
              {isExpanded ? (
                <ExpandMoreIcon fontSize="small" />
              ) : (
                <ChevronRightIcon fontSize="small" />
              )}
            </IconButton>
          )}
        </Box>

        {/* Category badge */}
        <Chip
          label={cat.label}
          size="small"
          sx={{
            height: 20,
            fontSize: "0.65rem",
            fontWeight: 600,
            bgcolor: cat.color + "18",
            color: cat.color,
            borderColor: cat.color + "40",
            border: "1px solid",
            flexShrink: 0,
          }}
        />

        {/* Span name */}
        <Typography
          variant="body2"
          noWrap
          sx={{
            flex: 1,
            fontSize: "0.8rem",
            fontWeight: isSelected ? 600 : 400,
            minWidth: 0,
          }}
        >
          {span.title}
        </Typography>

        {/* Status dot */}
        <Box
          sx={{
            width: 8,
            height: 8,
            borderRadius: "50%",
            bgcolor: STATUS_COLORS[span.status] || STATUS_COLORS.pending,
            flexShrink: 0,
          }}
        />

        {/* Duration */}
        <Typography
          variant="caption"
          sx={{ color: "text.secondary", fontFamily: "monospace", fontSize: "0.7rem", flexShrink: 0, minWidth: 45, textAlign: "right" }}
        >
          {formatDuration(span.duration)}
        </Typography>

        {/* Timeline bar */}
        <Box
          sx={{
            width: 100,
            height: 8,
            bgcolor: "grey.100",
            borderRadius: 1,
            position: "relative",
            flexShrink: 0,
            overflow: "hidden",
          }}
        >
          <Box
            sx={{
              position: "absolute",
              left: `${Math.max(0, timeline.startPercent)}%`,
              width: `${Math.max(1, timeline.widthPercent)}%`,
              height: "100%",
              bgcolor: cat.color,
              borderRadius: 1,
              opacity: 0.7,
            }}
          />
        </Box>
      </Box>

      {/* Children */}
      {hasChildren && (
        <Collapse in={isExpanded}>
          {span.children.map((child) => (
            <SpanTreeNode
              key={child.id}
              span={child}
              level={level + 1}
              selectedId={selectedId}
              onSelect={onSelect}
              expanded={expanded}
              onToggle={onToggle}
              minStart={minStart}
              maxEnd={maxEnd}
            />
          ))}
        </Collapse>
      )}
    </>
  );
}

// ── SpanDetails ──

// ADR-021 Phase 2: match frontend span.id → backend tool-call index so we can
// overlay the judge's verdict on the selected TOOL span. Backend
// `_extract_tool_calls` walks `trace.spans` in order, picking TOOL span_type or
// name-prefix matches — mirror that here.
function buildToolCallIndex(rawSpans) {
  const map = new Map();
  if (!rawSpans) return map;
  let idx = 0;
  for (const s of rawSpans) {
    const rawType = (s?.span_type || "").toUpperCase();
    const isTool =
      rawType === "TOOL" ||
      rawType === "SPANTYPE.TOOL" ||
      rawType.endsWith(".TOOL");
    const name = (s?.name || "").toLowerCase();
    const isToolLike =
      !isTool &&
      (rawType === "UNKNOWN" || rawType === "") &&
      (name.startsWith("tool_") ||
        name.startsWith("retrie") ||
        name.startsWith("call_"));
    if (isTool || isToolLike) {
      map.set(s.span_id, idx);
      idx += 1;
      if (idx >= 40) break; // mirror backend max_calls cap
    }
  }
  return map;
}

function getToolCallVerdictColor(ok, hallucinated, redundant) {
  if (ok) return "#16a34a";
  if (hallucinated) return "#dc2626";
  if (redundant) return "#d97706";
  return "#dc2626";
}

function getToolCallVerdictLabel(hallucinated, redundant, correctTool, correctArgs) {
  if (hallucinated) return "HALLUCINATED";
  if (redundant) return "REDUNDANT";
  if (!correctTool) return "WRONG TOOL";
  if (!correctArgs) return "BAD ARGS";
  return "OK";
}

function getReasoningSubLabel(reasoningResult) {
  if (reasoningResult.circular_steps?.length > 0) {
    return `${reasoningResult.circular_steps.length} circular`;
  }
  if (reasoningResult.unnecessary_steps?.length > 0) {
    return `${reasoningResult.unnecessary_steps.length} unnecessary`;
  }
  if (reasoningResult.total_steps != null) {
    return `${reasoningResult.total_steps} steps`;
  }
  return null;
}

function ToolCallVerdict({ perCall }) {
  const correctTool = perCall.correct_tool !== false;
  const correctArgs = perCall.correct_args !== false;
  const hallucinated = !!perCall.hallucinated || !!perCall.programmatic?.hallucinated;
  const redundant = !!perCall.redundant || !!perCall.programmatic?.redundant;
  const ok = correctTool && correctArgs && !hallucinated && !redundant;
  const color = getToolCallVerdictColor(ok, hallucinated, redundant);
  const label = getToolCallVerdictLabel(hallucinated, redundant, correctTool, correctArgs);
  return (
    <Paper
      variant="outlined"
      sx={{
        mt: 1,
        p: 1,
        bgcolor: color + "10",
        borderColor: color + "60",
      }}
    >
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 0.25 }}>
        <Typography variant="caption" fontWeight={700} sx={{ color: "#ea580c" }}>
          TOOL JUDGE VERDICT
        </Typography>
        <Chip
          size="small"
          label={label}
          sx={{
            height: 18,
            fontSize: "0.65rem",
            fontWeight: 700,
            bgcolor: color + "20",
            color,
          }}
        />
        {hallucinated && perCall.programmatic?.hallucinated && (
          <Chip
            size="small"
            label="programmatic"
            sx={{ height: 18, fontSize: "0.6rem" }}
            variant="outlined"
          />
        )}
        {redundant && perCall.programmatic?.redundant && (
          <Chip
            size="small"
            label="programmatic"
            sx={{ height: 18, fontSize: "0.6rem" }}
            variant="outlined"
          />
        )}
      </Box>
      {perCall.reason && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: "block" }}
        >
          {perCall.reason}
        </Typography>
      )}
    </Paper>
  );
}

function SpanDetails({ span, toolCallIndex }) {
  const [tab, setTab] = useState(0);
  const cat = CATEGORY_CONFIG[span.type] || CATEGORY_CONFIG.unknown;

  const { toolCorrectnessResult } = useSelector((s) => s.judge);
  const perCall = useMemo(() => {
    if (!toolCorrectnessResult?.per_call || !span?.id) return null;
    const idx = toolCallIndex?.get(span.id);
    if (idx == null) return null;
    return toolCorrectnessResult.per_call[idx] || null;
  }, [toolCorrectnessResult, span?.id, toolCallIndex]);

  const handleCopy = (text) => {
    navigator.clipboard.writeText(text || "").catch(() => {});
  };

  return (
    <Box sx={{ height: "100%", display: "flex", flexDirection: "column" }}>
      {/* Header */}
      <Box sx={{ p: 1.5, borderBottom: "1px solid", borderColor: "divider" }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 0.5 }}>
          <Chip
            label={cat.label}
            size="small"
            sx={{
              height: 22,
              fontSize: "0.7rem",
              fontWeight: 600,
              bgcolor: cat.color + "18",
              color: cat.color,
            }}
          />
          <Typography variant="subtitle2" fontWeight={600} noWrap sx={{ flex: 1 }}>
            {span.title}
          </Typography>
          <Chip
            label={span.status}
            size="small"
            sx={{
              height: 20,
              fontSize: "0.65rem",
              bgcolor: STATUS_COLORS[span.status] + "18",
              color: STATUS_COLORS[span.status],
            }}
          />
        </Box>
        <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap" }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
            <AccessTimeIcon sx={{ fontSize: 14, color: "text.secondary" }} />
            <Typography variant="caption" color="text.secondary">
              {formatDuration(span.duration)}
            </Typography>
          </Box>
          {span.tokensCount > 0 && (
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
              <TokenIcon sx={{ fontSize: 14, color: "text.secondary" }} />
              <Typography variant="caption" color="text.secondary">
                {span.tokensCount.toLocaleString()} tokens
              </Typography>
            </Box>
          )}
          {span.cost > 0 && (
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
              <AttachMoneyIcon sx={{ fontSize: 14, color: "text.secondary" }} />
              <Typography variant="caption" color="text.secondary">
                ${span.cost.toFixed(4)}
              </Typography>
            </Box>
          )}
          {span.metadata?.model_name && (
            <Typography variant="caption" color="text.secondary">
              Model: {span.metadata.model_name}
            </Typography>
          )}
        </Box>
        {perCall && <ToolCallVerdict perCall={perCall} />}
      </Box>

      {/* Tabs */}
      <Tabs
        value={tab}
        onChange={(_, v) => setTab(v)}
        variant="scrollable"
        scrollButtons="auto"
        sx={{ borderBottom: "1px solid", borderColor: "divider", minHeight: 36 }}
      >
        <Tab label="Input / Output" sx={{ minHeight: 36, textTransform: "none", fontSize: "0.8rem" }} />
        <Tab label="Attributes" sx={{ minHeight: 36, textTransform: "none", fontSize: "0.8rem" }} />
        <Tab label="Raw" sx={{ minHeight: 36, textTransform: "none", fontSize: "0.8rem" }} />
      </Tabs>

      {/* Tab content */}
      <Box sx={{ flex: 1, overflow: "auto", p: 1.5 }}>
        {tab === 0 && (
          <>
            {span.input && (
              <Box sx={{ mb: 2 }}>
                <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", mb: 0.5 }}>
                  <Typography variant="caption" fontWeight={600} color="text.secondary">
                    INPUT
                  </Typography>
                  <Tooltip title="Copy">
                    <IconButton size="small" onClick={() => handleCopy(span.input)} sx={{ p: 0.25 }}>
                      <ContentCopyIcon sx={{ fontSize: 14 }} />
                    </IconButton>
                  </Tooltip>
                </Box>
                <Paper
                  variant="outlined"
                  sx={{
                    p: 1.5,
                    bgcolor: "#fafbfc",
                    maxHeight: 280,
                    overflow: "auto",
                  }}
                >
                  <Typography
                    variant="body2"
                    component="pre"
                    sx={{ fontFamily: "monospace", fontSize: "0.75rem", whiteSpace: "pre-wrap", m: 0 }}
                  >
                    {span.input}
                  </Typography>
                </Paper>
              </Box>
            )}
            {span.output && (
              <Box>
                <Box sx={{ display: "flex", justifyContent: "space-between", alignItems: "center", mb: 0.5 }}>
                  <Typography variant="caption" fontWeight={600} color="text.secondary">
                    OUTPUT
                  </Typography>
                  <Tooltip title="Copy">
                    <IconButton size="small" onClick={() => handleCopy(span.output)} sx={{ p: 0.25 }}>
                      <ContentCopyIcon sx={{ fontSize: 14 }} />
                    </IconButton>
                  </Tooltip>
                </Box>
                <Paper
                  variant="outlined"
                  sx={{
                    p: 1.5,
                    bgcolor: "#f0f7f0",
                    maxHeight: 280,
                    overflow: "auto",
                  }}
                >
                  <Typography
                    variant="body2"
                    component="pre"
                    sx={{ fontFamily: "monospace", fontSize: "0.75rem", whiteSpace: "pre-wrap", m: 0 }}
                  >
                    {span.output}
                  </Typography>
                </Paper>
              </Box>
            )}
            {!span.input && !span.output && (
              <Typography variant="body2" color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
                No input/output data available for this span.
              </Typography>
            )}
          </>
        )}

        {tab === 1 && (
          <>
            {span.attributes && span.attributes.length > 0 ? (
              <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5 }}>
                {span.attributes.map((attr) => (
                  <Box
                    key={attr.key}
                    sx={{
                      display: "flex",
                      gap: 1,
                      py: 0.5,
                      borderBottom: "1px solid",
                      borderColor: "divider",
                    }}
                  >
                    <Typography
                      variant="caption"
                      sx={{
                        fontFamily: "monospace",
                        fontWeight: 600,
                        color: "#7c3aed",
                        minWidth: 180,
                        flexShrink: 0,
                        fontSize: "0.72rem",
                        wordBreak: "break-all",
                      }}
                    >
                      {attr.key}
                    </Typography>
                    <Typography
                      variant="caption"
                      sx={{
                        fontFamily: "monospace",
                        fontSize: "0.72rem",
                        wordBreak: "break-all",
                        flex: 1,
                      }}
                    >
                      {attr.value?.stringValue ??
                        attr.value?.intValue ??
                        String(attr.value?.boolValue ?? "")}
                    </Typography>
                  </Box>
                ))}
              </Box>
            ) : (
              <Typography variant="body2" color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
                No attributes on this span.
              </Typography>
            )}
          </>
        )}

        {tab === 2 && (
          <Box>
            <Box sx={{ display: "flex", justifyContent: "flex-end", mb: 0.5 }}>
              <Tooltip title="Copy raw">
                <IconButton size="small" onClick={() => handleCopy(span.raw)} sx={{ p: 0.25 }}>
                  <ContentCopyIcon sx={{ fontSize: 14 }} />
                </IconButton>
              </Tooltip>
            </Box>
            <Paper
              variant="outlined"
              sx={{ p: 1.5, bgcolor: "#fafbfc", maxHeight: 500, overflow: "auto" }}
            >
              <Typography
                variant="body2"
                component="pre"
                sx={{ fontFamily: "monospace", fontSize: "0.72rem", whiteSpace: "pre-wrap", m: 0 }}
              >
                {span.raw}
              </Typography>
            </Paper>
          </Box>
        )}
      </Box>
    </Box>
  );
}

// ── TraceSummaryHeader ──

function TraceSummaryHeader({ trace, onBack, onMarkSession }) {
  const statusStr = (trace.status || "").replace("TraceStatus.", "");
  return (
    <Box
      sx={{
        display: "flex",
        alignItems: "center",
        gap: 2,
        px: 2,
        py: 1,
        borderBottom: "1px solid",
        borderColor: "divider",
        bgcolor: "background.paper",
        flexWrap: "wrap",
      }}
    >
      <Button size="small" startIcon={<ArrowBackIcon />} onClick={onBack}>
        Back
      </Button>
      <Divider orientation="vertical" flexItem />
      <Typography variant="subtitle1" fontWeight={600} noWrap sx={{ maxWidth: 350 }}>
        {trace.name?.length > 60 ? trace.name.slice(0, 60) + "..." : trace.name}
      </Typography>
      <Chip
        label={statusStr}
        size="small"
        color={statusStr === "OK" ? "success" : "default"}
      />
      {onMarkSession && (
        <Tooltip title="Bookmark this trace as a reviewable session (ADR-021 Phase 3)">
          <Button
            size="small"
            variant="outlined"
            startIcon={<BookmarkAddIcon />}
            onClick={onMarkSession}
            sx={{ textTransform: "none" }}
          >
            Mark as session
          </Button>
        </Tooltip>
      )}
      <Box sx={{ display: "flex", gap: 2, ml: "auto" }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
          <AccessTimeIcon sx={{ fontSize: 16, color: "text.secondary" }} />
          <Typography variant="body2" color="text.secondary">
            {formatDuration(trace.durationMs)}
          </Typography>
        </Box>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
          <TokenIcon sx={{ fontSize: 16, color: "text.secondary" }} />
          <Typography variant="body2" color="text.secondary">
            {trace.totalTokens?.toLocaleString() || 0} tokens
          </Typography>
        </Box>
        {trace.totalCost > 0 && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
            <AttachMoneyIcon sx={{ fontSize: 16, color: "text.secondary" }} />
            <Typography variant="body2" color="text.secondary">
              ${trace.totalCost.toFixed(4)}
            </Typography>
          </Box>
        )}
        <Typography variant="body2" color="text.secondary">
          {trace.spansCount} spans
        </Typography>
      </Box>
    </Box>
  );
}

// ── ADR-021: AgentEvalStrip — run tool-correctness and task-completion on a trace ──

function ScorePill({ label, score, color, sub }) {
  const v = typeof score === "number" ? score : null;
  return (
    <Box
      sx={{
        display: "flex",
        alignItems: "center",
        gap: 0.75,
        px: 1,
        py: 0.5,
        borderRadius: 1,
        bgcolor: color + "14",
        border: "1px solid",
        borderColor: color + "40",
      }}
    >
      <Typography variant="caption" fontWeight={600} sx={{ color }}>
        {label}
      </Typography>
      <Typography variant="body2" fontFamily="monospace" fontWeight={600} sx={{ color }}>
        {v != null ? v.toFixed(2) : "—"}
      </Typography>
      {sub && (
        <Typography variant="caption" color="text.secondary">
          {sub}
        </Typography>
      )}
    </Box>
  );
}

function AgentEvalStrip({ traceId }) {
  const dispatch = useDispatch();
  const {
    toolCorrectnessResult,
    toolCorrectnessRunning,
    taskCompletionResult,
    taskCompletionRunning,
    reasoningQualityResult,
    reasoningQualityRunning,
  } = useSelector((s) => s.judge);

  const [allowedTools, setAllowedTools] = useState("");
  const [expectedOutcome, setExpectedOutcome] = useState("");
  const [showInputs, setShowInputs] = useState(false);

  // Clear stale per-trace results when switching traces
  useEffect(() => {
    dispatch(clearAgentEvalResults());
  }, [traceId, dispatch]);

  const matchesThisTrace = (r) => r && (!r.trace_id || r.trace_id === traceId);
  const toolResult = matchesThisTrace(toolCorrectnessResult) ? toolCorrectnessResult : null;
  const taskResult = matchesThisTrace(taskCompletionResult) ? taskCompletionResult : null;
  const reasoningResult = matchesThisTrace(reasoningQualityResult) ? reasoningQualityResult : null;

  const handleRunTool = () => {
    const list = allowedTools
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    dispatch(
      scoreToolCorrectness({
        traceId,
        allowedTools: list.length ? list : undefined,
      })
    );
  };

  const handleRunTask = () => {
    dispatch(
      scoreTaskCompletion({
        traceId,
        expectedOutcome: expectedOutcome.trim() || undefined,
      })
    );
  };

  const handleRunReasoning = () => {
    dispatch(scoreReasoningQuality({ traceId }));
  };

  return (
    <Paper
      square
      variant="outlined"
      sx={{
        px: 2,
        py: 1,
        borderLeft: 0,
        borderRight: 0,
        borderTop: 0,
        bgcolor: "#fafbfc",
      }}
    >
      <Stack direction="row" spacing={1.5} alignItems="center" flexWrap="wrap">
        <Typography variant="caption" fontWeight={700} color="text.secondary">
          AGENT EVALUATION (ADR-021)
        </Typography>
        <Button
          size="small"
          variant="contained"
          disabled={!traceId || toolCorrectnessRunning}
          onClick={handleRunTool}
          sx={{ textTransform: "none" }}
        >
          {toolCorrectnessRunning ? (
            <>
              <CircularProgress size={14} sx={{ mr: 1, color: "inherit" }} />
              Scoring…
            </>
          ) : (
            "Score tool correctness"
          )}
        </Button>
        <Button
          size="small"
          variant="contained"
          disabled={!traceId || taskCompletionRunning}
          onClick={handleRunTask}
          sx={{ textTransform: "none" }}
        >
          {taskCompletionRunning ? (
            <>
              <CircularProgress size={14} sx={{ mr: 1, color: "inherit" }} />
              Scoring…
            </>
          ) : (
            "Score task completion"
          )}
        </Button>
        <Button
          size="small"
          variant="contained"
          disabled={!traceId || reasoningQualityRunning}
          onClick={handleRunReasoning}
          sx={{ textTransform: "none" }}
        >
          {reasoningQualityRunning ? (
            <>
              <CircularProgress size={14} sx={{ mr: 1, color: "inherit" }} />
              Scoring…
            </>
          ) : (
            "Score reasoning"
          )}
        </Button>
        <Button
          size="small"
          onClick={() => setShowInputs((v) => !v)}
          sx={{ textTransform: "none", fontSize: "0.7rem" }}
        >
          {showInputs ? "Hide options" : "Options"}
        </Button>
        <Box sx={{ flex: 1 }} />
        {toolResult && (
          <ScorePill
            label="Tool"
            score={toolResult.score}
            color="#ea580c"
            sub={
              toolResult.total_calls != null
                ? `${toolResult.correct_calls ?? 0}/${toolResult.total_calls} ok, ${toolResult.hallucinated_calls ?? 0} hallucinated`
                : null
            }
          />
        )}
        {taskResult && (
          <ScorePill
            label="Task"
            score={taskResult.score}
            color="#0284c7"
            sub={
              taskResult.goal_completion != null
                ? `goal ${taskResult.goal_completion.toFixed(2)}`
                : null
            }
          />
        )}
        {reasoningResult && (
          <ScorePill
            label="Reasoning"
            score={reasoningResult.score}
            color="#7c3aed"
            sub={getReasoningSubLabel(reasoningResult)}
          />
        )}
      </Stack>
      <Collapse in={showInputs}>
        <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
          <TextField
            size="small"
            label="Allowed tools (comma-separated)"
            placeholder="search, fetch_doc, lookup_user"
            value={allowedTools}
            onChange={(e) => setAllowedTools(e.target.value)}
            sx={{ flex: 1 }}
          />
          <TextField
            size="small"
            label="Expected outcome (optional)"
            placeholder="Describe what a successful run looks like"
            value={expectedOutcome}
            onChange={(e) => setExpectedOutcome(e.target.value)}
            sx={{ flex: 2 }}
          />
        </Stack>
      </Collapse>
      {toolResult?.reason && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
          Tool judge: {toolResult.reason}
        </Typography>
      )}
      {taskResult?.reason && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
          Task judge: {taskResult.reason}
        </Typography>
      )}
      {reasoningResult?.reason && (
        <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
          Reasoning judge: {reasoningResult.reason}
          {reasoningResult.missed_shortcuts?.length > 0 && (
            <> · Missed shortcuts: {reasoningResult.missed_shortcuts.join("; ")}</>
          )}
        </Typography>
      )}
    </Paper>
  );
}

// ── Main: TraceViewerPanel ──

export default function TraceViewerPanel({ traceData, onBack, onMarkSession }) {
  const adapted = useMemo(() => adaptMlflowTrace(traceData), [traceData]);
  const toolCallIndex = useMemo(
    () => buildToolCallIndex(traceData?.spans),
    [traceData]
  );

  const [selectedSpan, setSelectedSpan] = useState(null);
  const [expanded, setExpanded] = useState(new Set());

  // Auto-expand first two levels on load
  useMemo(() => {
    if (!adapted?.spans) return;
    const ids = new Set();
    for (const span of adapted.spans) {
      ids.add(span.id);
      if (span.children) {
        for (const child of span.children) {
          ids.add(child.id);
        }
      }
    }
    setExpanded(ids);
    // Auto-select first span
    if (adapted.spans.length > 0 && !selectedSpan) {
      setSelectedSpan(adapted.spans[0]);
    }
  }, [adapted]);

  const allFlat = useMemo(
    () => (adapted?.spans ? flattenSpans(adapted.spans) : []),
    [adapted]
  );

  const timeRange = useMemo(
    () =>
      allFlat.length > 0
        ? findTimeRange(allFlat)
        : { minStart: 0, maxEnd: 1 },
    [allFlat]
  );

  const handleToggle = useCallback((id) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const handleExpandAll = () => {
    setExpanded(new Set(allFlat.map((s) => s.id)));
  };

  const handleCollapseAll = () => {
    setExpanded(new Set());
  };

  if (!adapted) {
    return (
      <Box sx={{ p: 4, textAlign: "center" }}>
        <Typography color="text.secondary">No trace data to display.</Typography>
        {onBack && (
          <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mt: 2 }}>
            Back
          </Button>
        )}
      </Box>
    );
  }

  return (
    <Box sx={{ display: "flex", flexDirection: "column", height: "calc(100vh - 120px)" }}>
      {/* Header bar */}
      <TraceSummaryHeader trace={adapted.trace} onBack={onBack} onMarkSession={onMarkSession} />

      {/* ADR-021 agent evaluation strip */}
      <AgentEvalStrip traceId={traceData?.trace_id || adapted.trace.id} />

      {/* Two-panel body */}
      <Box sx={{ display: "flex", flex: 1, overflow: "hidden" }}>
        {/* Left: Span Tree */}
        <Box
          sx={{
            width: selectedSpan ? "55%" : "100%",
            borderRight: selectedSpan ? "1px solid" : "none",
            borderColor: "divider",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
            transition: "width 0.2s",
          }}
        >
          {/* Tree toolbar */}
          <Box
            sx={{
              display: "flex",
              alignItems: "center",
              gap: 1,
              px: 1.5,
              py: 0.5,
              borderBottom: "1px solid",
              borderColor: "divider",
              bgcolor: "#fafbfc",
            }}
          >
            <Typography variant="caption" fontWeight={600} color="text.secondary" sx={{ flex: 1 }}>
              SPAN TREE
            </Typography>
            <Button size="small" onClick={handleExpandAll} sx={{ textTransform: "none", fontSize: "0.7rem", minWidth: 0 }}>
              Expand All
            </Button>
            <Button size="small" onClick={handleCollapseAll} sx={{ textTransform: "none", fontSize: "0.7rem", minWidth: 0 }}>
              Collapse All
            </Button>
          </Box>

          {/* Tree content */}
          <Box sx={{ flex: 1, overflow: "auto" }}>
            {adapted.spans.length === 0 ? (
              <Typography variant="body2" color="text.secondary" sx={{ p: 2 }}>
                No span tree for this trace — tool calls were not stored as spans.
              </Typography>
            ) : (
              adapted.spans.map((span) => (
              <SpanTreeNode
                key={span.id}
                span={span}
                level={0}
                selectedId={selectedSpan?.id}
                onSelect={setSelectedSpan}
                expanded={expanded}
                onToggle={handleToggle}
                minStart={timeRange.minStart}
                maxEnd={timeRange.maxEnd}
              />
              ))
            )}
          </Box>
        </Box>

        {/* Right: Span Detail */}
        {selectedSpan && (
          <Box sx={{ flex: 1, overflow: "hidden" }}>
            <SpanDetails span={selectedSpan} toolCallIndex={toolCallIndex} />
          </Box>
        )}
      </Box>
    </Box>
  );
}
