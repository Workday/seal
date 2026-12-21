/**
 * Adapter: converts MLflow trace data (from SEAL backend) into agent-prism
 * TraceSpan[] tree structure for the trace viewer UI.
 *
 * MLflow span format (from trace_import_service._trace_to_dict):
 *   { span_id, parent_id, name, span_type, status, start_time_ns, end_time_ns,
 *     inputs, outputs, attributes, model_name }
 *
 * Agent-prism TraceSpan format:
 *   { id, title, startTime (Date), endTime (Date), duration (ms), type, status,
 *     input (string), output (string), raw (string), attributes[], children[],
 *     cost, tokensCount, metadata }
 */

// ── Span type mapping ──
const SPAN_TYPE_MAP = {
  "SpanType.LLM": "llm_call",
  "SpanType.CHAIN": "chain_operation",
  "SpanType.AGENT": "agent_invocation",
  "SpanType.TOOL": "tool_execution",
  "SpanType.RETRIEVER": "retrieval",
  "SpanType.EMBEDDING": "embedding",
  "SpanType.CHAT_MODEL": "llm_call",
  "SpanType.PARSER": "chain_operation",
  "SpanType.RERANKER": "retrieval",
  LLM: "llm_call",
  CHAIN: "chain_operation",
  AGENT: "agent_invocation",
  TOOL: "tool_execution",
  RETRIEVER: "retrieval",
  EMBEDDING: "embedding",
  CHAT_MODEL: "llm_call",
};

// ── Status mapping ──
const STATUS_MAP = {
  "SpanStatus.OK": "success",
  "SpanStatus.ERROR": "error",
  "SpanStatus.UNSET": "pending",
  OK: "success",
  ERROR: "error",
  UNSET: "pending",
};

// ── Helpers ──

function nsToDate(ns) {
  if (!ns) return new Date(0);
  return new Date(Number(ns) / 1e6);
}

function nsToDurationMs(startNs, endNs) {
  if (!startNs || !endNs) return 0;
  return (Number(endNs) - Number(startNs)) / 1e6;
}

function stringify(val) {
  if (val == null) return undefined;
  if (typeof val === "string") return val;
  try {
    return JSON.stringify(val, null, 2);
  } catch {
    return String(val);
  }
}

function extractTokens(span) {
  const attrs = span.attributes || {};
  if (typeof attrs === "object") {
    // MLflow stores token usage in span attributes
    const total =
      attrs["llm.token_usage.total_tokens"] ??
      attrs["gen_ai.usage.total_tokens"];
    if (total != null) return Number(total);

    const input =
      attrs["llm.token_usage.prompt_tokens"] ??
      attrs["gen_ai.usage.input_tokens"] ??
      0;
    const output =
      attrs["llm.token_usage.completion_tokens"] ??
      attrs["gen_ai.usage.output_tokens"] ??
      0;
    if (input || output) return Number(input) + Number(output);
  }
  return 0;
}

function extractCost(span) {
  const attrs = span.attributes || {};
  const cost =
    attrs["gen_ai.usage.cost"] ??
    attrs["llm.cost"] ??
    attrs["cost"];
  return cost != null ? Number(cost) : 0;
}

function toAttributeValue(value) {
  if (typeof value === "boolean") return { boolValue: value };
  if (typeof value === "number") return { intValue: String(value) };
  return { stringValue: String(value ?? "") };
}

function toAttributes(attrs) {
  if (!attrs || typeof attrs !== "object") return [];
  return Object.entries(attrs).map(([key, value]) => ({
    key,
    value: toAttributeValue(value),
  }));
}

function sumSpanTotals(spans) {
  let totalTokens = 0;
  let totalCost = 0;
  const walk = (nodes) => {
    for (const n of nodes) {
      totalTokens += n.tokensCount || 0;
      totalCost += n.cost || 0;
      if (n.children) walk(n.children);
    }
  };
  walk(spans);
  return { totalTokens, totalCost };
}

// ── Main adapter ──

/**
 * Convert a single MLflow span dict to an agent-prism TraceSpan (no children yet).
 */
function convertSpan(mlSpan) {
  const spanType = mlSpan.span_type || "";
  return {
    id: mlSpan.span_id,
    title: mlSpan.name || spanType || "span",
    startTime: nsToDate(mlSpan.start_time_ns),
    endTime: nsToDate(mlSpan.end_time_ns),
    duration: nsToDurationMs(mlSpan.start_time_ns, mlSpan.end_time_ns),
    type: SPAN_TYPE_MAP[spanType] || "unknown",
    status: STATUS_MAP[mlSpan.status] || "warning",
    input: stringify(mlSpan.inputs),
    output: stringify(mlSpan.outputs),
    raw: stringify(mlSpan),
    attributes: toAttributes(mlSpan.attributes),
    children: [],
    tokensCount: extractTokens(mlSpan),
    cost: extractCost(mlSpan),
    metadata: {
      model_name: mlSpan.model_name,
      parent_id: mlSpan.parent_id,
      span_type_raw: spanType,
    },
  };
}

/**
 * Build a tree of TraceSpan from flat MLflow spans using parent_id references.
 */
function buildSpanTree(mlSpans) {
  if (!mlSpans || mlSpans.length === 0) return [];

  const spanMap = new Map();
  const roots = [];

  // Pass 1: convert all spans
  for (const s of mlSpans) {
    spanMap.set(s.span_id, convertSpan(s));
  }

  // Pass 2: link children to parents
  for (const s of mlSpans) {
    const converted = spanMap.get(s.span_id);
    if (s.parent_id && spanMap.has(s.parent_id)) {
      spanMap.get(s.parent_id).children.push(converted);
    } else {
      roots.push(converted);
    }
  }

  return roots;
}

/**
 * Convert a full SEAL trace document (from GET /traces/:id) to the format
 * needed by TraceViewerPanel.
 *
 * Returns: { trace: TraceRecord, spans: TraceSpan[] }
 */
export function adaptMlflowTrace(traceDoc) {
  if (!traceDoc) return null;

  const spans = buildSpanTree(traceDoc.spans || []);
  const { totalTokens, totalCost } = sumSpanTotals(spans);

  // Use trace-level values if available
  const traceLevelTokens =
    typeof traceDoc.token_usage === "object"
      ? traceDoc.token_usage?.total_tokens
      : traceDoc.token_usage;
  const traceLevelCost = traceDoc.cost;

  const trace = {
    id: traceDoc.trace_id || traceDoc._id,
    name: traceDoc.request_preview || traceDoc.trace_id || "Trace",
    spansCount: (traceDoc.spans || []).length,
    durationMs: traceDoc.execution_duration_ms || 0,
    totalTokens: Number(traceLevelTokens) || totalTokens || 0,
    totalCost:
      traceLevelCost != null ? Number(traceLevelCost) : totalCost || 0,
    startTime: traceDoc.timestamp || 0,
    status: traceDoc.status,
    experimentId: traceDoc.experiment_id,
    request: traceDoc.request,
    response: traceDoc.response,
    tags: traceDoc.tags,
  };

  return { trace, spans };
}

/** MLflow cost may be a number or `{ total_cost, input_cost, output_cost }`. */
export function formatTraceCost(cost) {
  if (cost == null) return "-";
  if (typeof cost === "number" && Number.isFinite(cost)) return `$${cost.toFixed(4)}`;
  if (typeof cost === "object") {
    const total =
      cost.total_cost ??
      (Number(cost.input_cost || 0) + Number(cost.output_cost || 0));
    if (Number.isFinite(total)) return `$${Number(total).toFixed(4)}`;
  }
  return "-";
}

export default adaptMlflowTrace;
