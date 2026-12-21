export const SEVERITY_COLORS = {
  critical: "error",
  warning: "warning",
  info: "info",
};

export const ALERT_STATUS_COLORS = {
  open: "error",
  acknowledged: "warning",
  resolved: "success",
  escalated: "error",
};

export const TREND_COLORS = {
  improving: "#4caf50",
  degrading: "#f44336",
  stable: "#9e9e9e",
};

export function getSchedulerStatusColor(status) {
  if (status === "running") return "success";
  if (status === "stopped") return "error";
  return "default";
}

export function getSlaComplianceColor(pct) {
  if (pct >= 90) return "success";
  if (pct >= 70) return "warning";
  return "error";
}

export function getMetricChipColor(val) {
  if (val >= 0.75) return "success";
  if (val >= 0.5) return "default";
  return "warning";
}

export function getDifferenceColor(difference) {
  if (difference > 0) return "#4caf50";
  if (difference < 0) return "#f44336";
  return "#666";
}

export function formatDifferenceValue(difference) {
  if (difference === null) return "N/A";
  const sign = difference > 0 ? "+" : "";
  return sign + difference;
}

export function alertRowKey(alert) {
  return (
    alert._id ||
    `${alert.alert_type || "alert"}-${alert.created_at || alert.timestamp || ""}-${alert.metric_name || alert.evaluation_name || ""}`
  );
}

export function formatMinutesAgo(minutes) {
  if (minutes == null) return "—";
  return `${minutes} min ago`;
}

export function formatSlaMinutes(seconds) {
  if (seconds == null) return "—";
  return `${Math.round(seconds / 60)}m`;
}

export function getOpenAlertCountColor(count) {
  if (count > 0) return "error.main";
  return "text.primary";
}

export function getHallucinationRateColor(rate) {
  if (rate > 0) return "error.main";
  return "text.primary";
}

export function getHallucinationRateWeight(rate) {
  if (rate > 0) return 600;
  return 400;
}

export function getCircularReasoningColor(count) {
  if (count > 0) return "error.main";
  return "text.primary";
}

export function getCircularReasoningWeight(count) {
  if (count > 0) return 600;
  return 400;
}

export function formatMeanScore(score) {
  if (score == null) return "—";
  return score.toFixed(2);
}

export function getPolicyPreviewMessage(policy) {
  const metricLabel = policy.metric_name.replace(/_/g, " ");
  const direction = policy.operator === "lt" ? "below" : "above";
  return { metricLabel, direction };
}

export function getPolicyTriggerPreview(dashboard, policy) {
  if (!dashboard?.drift_analysis) {
    return { kind: "no-dashboard" };
  }
  const metrics = dashboard.drift_analysis || [];
  const match = metrics.find((d) => d.metric === policy.metric_name);
  if (!match) {
    return { kind: "no-metric" };
  }
  const current = match.current ?? match.mean ?? 0;
  const wouldTrigger =
    policy.operator === "lt"
      ? current < policy.threshold
      : current > policy.threshold;
  return { kind: "preview", current, wouldTrigger };
}

export const DEFAULT_NEW_POLICY = {
  policy_name: "",
  metric_name: "accuracy_correctness_deepeval",
  operator: "lt",
  threshold: 0.5,
  severity: "warning",
  alert_channels: ["log"],
};

export function resetPolicyForm() {
  return {
    ...DEFAULT_NEW_POLICY,
    cooldown_minutes: 0,
    escalate_after_minutes: 0,
    escalation_channels: ["log"],
  };
}
