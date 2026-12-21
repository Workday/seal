export function scoreLabel(score) {
  if (score === 1) return "PASS";
  if (score === 0) return "FAIL";
  return "N/A";
}

export function scoreChipColor(score) {
  if (score === 1) return "success";
  if (score === 0) return "error";
  return "default";
}

export function scoreRowBackground(score) {
  if (score === 0) return "rgba(211,47,47,0.06)";
  if (score === 1) return "rgba(46,125,50,0.06)";
  return "inherit";
}

export function runStatusChipColor(status) {
  if (status === "completed") return "success";
  if (status === "failed") return "error";
  return "warning";
}

export function preferenceSourceLabel(sourceType) {
  if (sourceType === "dialog_runs") return "Dialog Runs";
  if (sourceType === "evaluation") return "Evaluations";
  return "Manual";
}

export function diffWordBackground(w, side) {
  const highlightStatus = side === "a" ? "only_a" : "only_b";
  if (w.status !== highlightStatus) return "transparent";
  return side === "a" ? "rgba(211,47,47,0.15)" : "rgba(46,125,50,0.15)";
}

export function driftMetricStatus(delta, threshold) {
  if (Math.abs(delta) > threshold) return "regression";
  return "pass";
}

export function effectiveDriftStatus(metric, editedThresholds = {}) {
  const effectiveThreshold =
    editedThresholds[metric.metric] != null ? editedThresholds[metric.metric] : metric.threshold;
  if (effectiveThreshold != null && metric.delta != null) {
    return driftMetricStatus(metric.delta, effectiveThreshold);
  }
  return metric.status;
}

export function summarizePreferenceDrift(metrics = [], editedThresholds = {}) {
  const driftedCount = (metrics ?? []).filter(
    (metric) => effectiveDriftStatus(metric, editedThresholds) === "regression"
  ).length;
  return {
    driftDetected: driftedCount > 0,
    driftedCount,
  };
}

export function driftCheckSummary(run = {}) {
  const metrics = run.comparison ?? [];
  if (metrics.length) return summarizePreferenceDrift(metrics);
  const driftDetected = run.drift_detected === true || run.overall_pass === false;
  return {
    driftDetected,
    driftedCount: run.regressions_count ?? 0,
  };
}

export function driftCheckSourceLabel(run = {}) {
  if (run.suite_id) return run.suite_name || String(run.suite_id).slice(-8);
  return run.agent_name || run.dialog_run_id || "Dialog run";
}

export function driftDeltaColor(effectiveStatus, delta) {
  if (effectiveStatus === "regression") return "error.main";
  if (delta > 0) return "success.main";
  return "text.primary";
}

export function driftStatusLabel(effectiveStatus) {
  if (effectiveStatus === "regression") return "DRIFTED";
  if (effectiveStatus === "pass") return "STABLE";
  return (effectiveStatus ?? "").toUpperCase();
}

export function driftStatusChipColor(effectiveStatus) {
  if (effectiveStatus === "pass") return "success";
  if (effectiveStatus === "regression") return "error";
  return "default";
}

export function formatSignedDelta(delta, decimals = 4) {
  const prefix = delta > 0 ? "+" : "";
  return `${prefix}${delta.toFixed(decimals)}`;
}

export function resolveScenarioAgentName(scenario, agentDefinitions) {
  try {
    const agentDef = agentDefinitions.find(
      (ad) => ad && ad._id === scenario.agent_definition_id
    );
    if (agentDef?.name) return agentDef.name;
    if (typeof scenario.agent_definition_id === "string") {
      return scenario.agent_definition_id.slice(-8);
    }
  } catch {
    /* fall back to em-dash */
  }
  return "—";
}

export function formatScenarioCreatedAt(createdAt) {
  if (!createdAt) return "—";
  try {
    const date = new Date(createdAt);
    if (!isNaN(date.getTime())) return date.toLocaleString();
    return String(createdAt).slice(0, 19);
  } catch {
    return "—";
  }
}

export function shouldIgnoreAnnotationKeydown(target) {
  const tag = target?.tagName;
  return tag === "INPUT" || tag === "TEXTAREA";
}

const ANNOTATION_KEY_CHOICES = new Map([
  ["1", "a"],
  ["a", "a"],
  ["2", "tie"],
  ["t", "tie"],
  ["3", "b"],
  ["b", "b"],
]);

function nextUnannotatedPairIndex(pairs, currentPairIndex) {
  for (let i = currentPairIndex + 1; i < pairs.length; i += 1) {
    if (!pairs[i].preference) return i;
  }
  return -1;
}

export function handleAnnotationKeydown(key, { annotateFn, pairs, currentPairIndex, setCurrentPairIndex }) {
  const choice = ANNOTATION_KEY_CHOICES.get(key);
  if (choice) {
    if (annotateFn) annotateFn(choice);
    return;
  }
  if (key === "ArrowLeft") {
    setCurrentPairIndex((i) => Math.max(0, i - 1));
    return;
  }
  if (key === "ArrowRight") {
    setCurrentPairIndex((i) => Math.min(pairs.length - 1, i + 1));
    return;
  }
  if (key === "s") {
    const idx = nextUnannotatedPairIndex(pairs, currentPairIndex);
    if (idx !== -1) setCurrentPairIndex(idx);
  }
}

export function importPairsAfterSessionCreate(dispatch, sessionForm, newId, actions) {
  const { importDialogRunPairs, importEvaluationPairs, fetchPreferenceSessions } = actions;
  if (
    sessionForm.source_type === "dialog_runs" &&
    sessionForm.run_id_a &&
    sessionForm.run_id_b
  ) {
    return dispatch(
      importDialogRunPairs({
        session_id: newId,
        run_id_a: sessionForm.run_id_a,
        run_id_b: sessionForm.run_id_b,
      })
    ).then(() => dispatch(fetchPreferenceSessions()));
  }
  if (
    sessionForm.source_type === "evaluation" &&
    sessionForm.eval_id_a &&
    sessionForm.eval_id_b
  ) {
    return dispatch(
      importEvaluationPairs({
        session_id: newId,
        eval_id_a: sessionForm.eval_id_a,
        eval_id_b: sessionForm.eval_id_b,
      })
    ).then(() => dispatch(fetchPreferenceSessions()));
  }
  return Promise.resolve();
}

export function downloadDpoRecords(records, filename) {
  if (!records?.length) return;
  const lines = records.map((r) => JSON.stringify(r)).join("\n");
  const blob = new Blob([lines], { type: "application/jsonl" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
