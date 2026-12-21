function trimStr(value) {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function firstRecordId(records, ...keys) {
  if (!Array.isArray(records) || records.length === 0) return null;
  const record = records[0];
  for (const key of keys) {
    const id = trimStr(record?.[key]);
    if (id) return id;
  }
  return null;
}

function pluralSuffix(count) {
  return count === 1 ? "" : "s";
}

export function buildActiveContext(workflow, traces, simulation, apiUrl) {
  const ctx = {};

  if (apiUrl) {
    ctx.SEAL = apiUrl;
  } else if (typeof window !== "undefined" && window?.location?.origin) {
    ctx.SEAL = window.location.origin;
  }

  const connectionId = trimStr(workflow.activeConnection);
  if (connectionId) ctx.CONNECTION_ID = connectionId;
  const suiteId = trimStr(workflow.activeSuiteId);
  if (suiteId) ctx.SUITE_ID = suiteId;
  const evalId = trimStr(workflow.activeEvaluationId);
  if (evalId) ctx.EVAL_ID = evalId;

  const importId = firstRecordId(traces.imports, "import_id", "importId");
  if (importId) ctx.IMPORT_ID = importId;

  const experimentId = firstRecordId(traces.experiments, "experiment_id", "experimentId");
  if (experimentId) ctx.EXP_ID = experimentId;

  const baselineId = firstRecordId(simulation.baselines, "baseline_id", "baselineId");
  if (baselineId) ctx.BASELINE_ID = baselineId;

  const watchId = firstRecordId(
    simulation.regressionWatches,
    "watch_id",
    "watchId"
  );
  if (watchId) ctx.WATCH_ID = watchId;

  return ctx;
}

function noProdStatus() {
  return {
    code: "no-prod",
    color: "#607d8b",
    chip: "NO PROD AGENT",
    headline: "No evaluation has been promoted to production yet.",
    detail: "Run DEPLOY step to flip a development-phase evaluation to production.",
  };
}

function noDataStatus(prodCount) {
  const suffix = pluralSuffix(prodCount);
  return {
    code: "no-data",
    color: "#1976d2",
    chip: "IN PRODUCTION",
    headline: `${prodCount} production evaluation${suffix}, no regression comparisons yet.`,
    detail: "Run MONITOR step (regression-comparisons/run) to populate the watch.",
  };
}

function gateFailedStatus(failures, comparisons, passes, regressions) {
  const compSuffix = pluralSuffix(comparisons);
  return {
    code: "gate-failed",
    color: "#d32f2f",
    chip: "GATE FAILED",
    headline: `${failures} of ${comparisons} recent comparison${compSuffix} failed.`,
    detail: `Passes: ${passes} · Failures: ${failures} · Regressions: ${regressions}`,
  };
}

function driftStatus(regressions, comparisons) {
  const regSuffix = pluralSuffix(regressions);
  const compSuffix = pluralSuffix(comparisons);
  return {
    code: "drift",
    color: "#ed6c02",
    chip: "DRIFT DETECTED",
    headline: `${regressions} metric regression${regSuffix} across ${comparisons} comparison${compSuffix}.`,
    detail: "All comparisons passing gates, but metrics are trending down.",
  };
}

function okStatus(comparisons, prodCount, passes) {
  const compSuffix = pluralSuffix(comparisons);
  const evalSuffix = pluralSuffix(prodCount);
  return {
    code: "ok",
    color: "#2e7d32",
    chip: "OK",
    headline: `${comparisons} comparison${compSuffix} passing across ${prodCount} production evaluation${evalSuffix}.`,
    detail: `Passes: ${passes} · No failures · No regressions`,
  };
}

export function resolveAgentStatus(prodEvals, summary) {
  const totals = summary?.totals || {};
  const comparisons = Number(totals.comparisons) || 0;
  const failures = Number(totals.failures) || 0;
  const regressions = Number(totals.regressions) || 0;
  const passes = Number(totals.passes) || 0;

  if (prodEvals.length === 0) return noProdStatus();
  if (comparisons === 0) return noDataStatus(prodEvals.length);
  if (failures > 0) return gateFailedStatus(failures, comparisons, passes, regressions);
  if (regressions > 0) return driftStatus(regressions, comparisons);
  return okStatus(comparisons, prodEvals.length, passes);
}

export function interpolate(curl, ctx) {
  if (!ctx || typeof curl !== "string") return curl;
  return curl.replace(/\$([A-Z][A-Z0-9_]*)/g, (match, name) => {
    const value = ctx[name];
    return value != null && value !== "" ? value : match;
  });
}
