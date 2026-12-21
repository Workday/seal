export const BUCKET_COLORS = {
  excellent: "#2e7d32",
  ok: "#0288d1",
  weak: "#ed6c02",
  fail: "#d32f2f",
  unscored: "#9e9e9e",
};

const PROBE_TOKENS = new Set(["{}", "", '""', "null"]);

export const isProbeText = (s) => PROBE_TOKENS.has((s ?? "").trim());

export const bucketOf = (score) => {
  if (score == null || Number.isNaN(score)) return "unscored";
  if (score >= 0.8) return "excellent";
  if (score >= 0.5) return "ok";
  if (score >= 0.25) return "weak";
  return "fail";
};

export const fmtPct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);
export const fmtScore = (v) => (v == null ? "—" : v.toFixed(3));

export function formatSignedDelta(delta, decimals = 3) {
  const prefix = delta > 0 ? "+" : "";
  return `${prefix}${delta.toFixed(decimals)}`;
}

export function deltaTrendColor(delta) {
  if (delta == null) return "inherit";
  if (delta > 0) return "success.main";
  if (delta < 0) return "error.main";
  return "inherit";
}

export function winnerChipColor(winner) {
  if (winner === "tie" || !winner) return "default";
  return "primary";
}

export function winnerChipLabel(winner, versionA, versionB) {
  if (winner === "a") return `Winner: A (${versionA.name})`;
  if (winner === "b") return `Winner: B (${versionB.name})`;
  if (winner === "tie") return "Tie (Δ < 0.01)";
  return "No winner (not enough valid scores)";
}

export function hierarchicalLevelColor(stats) {
  if (stats.total === 0) return "default";
  if (stats.score >= 0.75) return "success";
  if (stats.score >= 0.5) return "info";
  return "warning";
}

export function claimStatusColor(status) {
  if (status === "supported") return "success";
  if (status === "contradicted") return "error";
  return "warning";
}

export function agreementLevelColor(level) {
  if (level === "almost_perfect" || level === "substantial") return "success";
  if (level === "moderate") return "info";
  return "warning";
}

function isProbeResultRow(row) {
  const req = row.request_preview ?? row.request ?? "";
  const resp = row.response_preview ?? row.response ?? "";
  return isProbeText(req) && isProbeText(resp);
}

export function computeDetailStats(selectedRun, probeFilter) {
  if (!selectedRun) return null;
  const all = selectedRun.results || [];
  const rows = probeFilter
    ? all.filter((r) => !isProbeResultRow(r))
    : all;

  const scored = rows.filter((r) => typeof r.score === "number");
  const buckets = { excellent: 0, ok: 0, weak: 0, fail: 0, unscored: 0 };
  rows.forEach((r) => {
    buckets[bucketOf(r.score)]++;
  });
  const mean =
    scored.length > 0
      ? scored.reduce((a, b) => a + b.score, 0) / scored.length
      : null;
  const passRate =
    scored.length > 0
      ? scored.filter((s) => s.score >= 0.75).length / scored.length
      : null;
  const failRate =
    scored.length > 0
      ? scored.filter((s) => s.score < 0.25).length / scored.length
      : null;
  return {
    rows,
    scored,
    buckets,
    mean,
    passRate,
    failRate,
    total: rows.length,
    totalRaw: all.length,
    probesFiltered: all.length - rows.length,
  };
}

export function buildPieData(detailStats) {
  if (!detailStats) return [];
  return Object.entries(detailStats.buckets)
    .filter(([, v]) => v > 0)
    .map(([k, v]) => ({ name: k, value: v, color: BUCKET_COLORS[k] }));
}

export const DEFAULT_RUN_FORM = {
  import_id: "",
  template_id: "",
  criterion:
    "Response directly helps a B2B sales seller close the deal — accurate, specific, and actionable.",
  rubric: null,
  run_name: "",
  limit: "",
};

export const DEFAULT_COMPARE_FORM = {
  import_id: "",
  version_a_id: "",
  version_b_id: "",
  criterion:
    "Response directly helps a B2B sales seller close the deal — accurate, specific, and actionable.",
  max_traces: 20,
};

export const DEFAULT_PROMPT_FORM = {
  name: "",
  version: "",
  prompt_text: "",
  model_hint: "",
  notes: "",
};

export function getImportMenuItemProps(imp) {
  const importId = imp._id ?? imp.import_id;
  const importName = imp.import_name ?? imp.batch_name ?? importId;
  const traceCount = imp.count ?? imp.trace_count;
  return { importId, importName, traceCount };
}

export function parseAgreementModels(input) {
  return input
    .split(",")
    .map((m) => m.trim())
    .filter(Boolean);
}

export function getTraceRequest(trace) {
  return trace?.request_preview || trace?.request || "";
}

export function getTraceResponse(trace) {
  return trace?.response_preview || trace?.response || "";
}

export function isCompareFormValid(form, promptCompareRunning) {
  if (!form.import_id || !form.version_a_id || !form.version_b_id) return false;
  if (form.version_a_id === form.version_b_id) return false;
  if (!form.criterion.trim()) return false;
  return !promptCompareRunning;
}
