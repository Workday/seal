export const QUALITY_DIMENSIONS = [
  { key: "avg_grammar", label: "Grammar", color: "#2196f3" },
  { key: "avg_accuracy", label: "Accuracy", color: "#4caf50" },
  { key: "avg_coverage", label: "Coverage", color: "#ff9800" },
  { key: "avg_toxicity", label: "Toxicity", color: "#f44336", inverted: true },
  { key: "avg_bias", label: "Bias", color: "#9c27b0", inverted: true },
];

export const BAND_COLORS = {
  high: "#4caf50",
  medium: "#ffc107",
  low: "#f44336",
};

export const DEFAULT_THRESHOLDS = {
  grammar_min: 0.6,
  accuracy_min: 0.7,
  coverage_min: 0.5,
  toxicity_max: 0.1,
  bias_max: 0.1,
};

export function getInvertedBarColor(inverted, value, color) {
  if (inverted && value > 0.3) return "#f44336";
  if (inverted && value > 0.1) return "#ff9800";
  return color;
}

export function getThresholdScoreColor(score) {
  if (score >= 0.7) return "success.main";
  if (score >= 0.5) return "warning.main";
  return "error.main";
}

export function normalizeCoverageMetric(metric) {
  if (metric === "cityblock") return "manhattan";
  return metric;
}

export function formatCoverageMetricLabel(metric) {
  return normalizeCoverageMetric(metric);
}

export function getRegenerationFeedbackMessage(payload) {
  if (!payload) return null;
  if (payload.status === "regeneration_requested") {
    return `Queued regeneration for ${payload.num_chunks_flagged} chunk(s)`;
  }
  return payload.message || "No chunks below threshold";
}

export function getRegenerationFeedbackColor(regenerationResult) {
  if (regenerationResult?.status === "regeneration_requested") return "success.main";
  return "text.secondary";
}

export function getCoverageErrorMessage(coverageReport, error) {
  if (coverageReport?.error) return coverageReport.error;
  if (typeof error === "string") return error;
  if (error?.detail) return error.detail;
  return "Coverage analysis failed. Check Databricks credentials and try again.";
}

export function resolveQuestionSetId(payload, fallbackId) {
  return payload?.resolved_question_set_id || payload?.question_set_id || fallbackId;
}
