import { describe, expect, test } from "vitest";
import { summarizePreferenceDrift, driftCheckSummary } from "./simulationHelpers";

describe("summarizePreferenceDrift", () => {
  test("banner matches row status when metrics moved beyond threshold either direction", () => {
    const summary = summarizePreferenceDrift([
      { metric: "failure_rate", delta: -0.2, threshold: 0.05, status: "pass" },
      { metric: "pass_rate", delta: 0.2, threshold: 0.05, status: "pass" },
    ]);
    expect(summary).toEqual({ driftDetected: true, driftedCount: 2 });
  });

  test("no drift when deltas stay within threshold", () => {
    const summary = summarizePreferenceDrift([
      { metric: "pass_rate", delta: 0.01, threshold: 0.05, status: "pass" },
    ]);
    expect(summary).toEqual({ driftDetected: false, driftedCount: 0 });
  });

  test("edited threshold can clear detected drift", () => {
    const metrics = [{ metric: "pass_rate", delta: 0.2, threshold: 0.05, status: "regression" }];
    expect(summarizePreferenceDrift(metrics).driftDetected).toBe(true);
    expect(summarizePreferenceDrift(metrics, { pass_rate: 0.25 })).toEqual({
      driftDetected: false,
      driftedCount: 0,
    });
  });
});

describe("driftCheckSummary", () => {
  test("uses metric deltas even when overall_pass is true", () => {
    const summary = driftCheckSummary({
      overall_pass: true,
      regressions_count: 0,
      comparison: [
        { metric: "pass_rate", delta: 0.2, threshold: 0.05, status: "pass" },
        { metric: "failure_rate", delta: -0.2, threshold: 0.05, status: "pass" },
      ],
    });
    expect(summary).toEqual({ driftDetected: true, driftedCount: 2 });
  });

  test("falls back to overall_pass when comparison is missing", () => {
    expect(driftCheckSummary({ overall_pass: true })).toEqual({
      driftDetected: false,
      driftedCount: 0,
    });
    expect(driftCheckSummary({ overall_pass: false, regressions_count: 1 })).toEqual({
      driftDetected: true,
      driftedCount: 1,
    });
  });
});
