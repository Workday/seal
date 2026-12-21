import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { vi, describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import MonitoringDashboard from "./MonitoringDashboard";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

const baseDashboard = {
  summary: {
    total_evaluations: 5,
    metrics_tracked: 3,
    active_policies: 1,
    avg_pass_rate: 0.85,
  },
  drift_analysis: [
    { metric: "accuracy_correctness_deepeval", current: 0.42, mean: 0.42, trend: "stable" },
    { metric: "answer_relevancy", current: 0.85, mean: 0.85, trend: "improving" },
  ],
  anomaly_detection: [],
};

function renderWithDashboard(monitoringOverrides = {}, evalOverrides = {}) {
  const store = mockStore({
    monitoring: {
      dashboard: baseDashboard,
      drift: null,
      violations: [],
      policies: [
        { policy_name: "Low Accuracy", metric_name: "accuracy_correctness_deepeval", operator: "lt", threshold: 0.5, severity: "warning", alert_channels: ["log"] },
      ],
      comparison: null,
      alertHistory: [],
      status: "idle",
      error: null,
      ...monitoringOverrides,
    },
    evaluation: {
      evaluations: [
        { evaluation_name: "eval-1", creation_date: "2026-04-20" },
      ],
      ...evalOverrides,
    },
    judge: {
      agentEvalSummary: null,
      agentEvalSummaryLoading: false,
    },
  });
  render(
    <Provider store={store}>
      <MonitoringDashboard onBack={vi.fn()} />
    </Provider>
  );
  return store;
}

function selectEvaluation() {
  // MUI Select: find the combobox role, mouseDown to open, then click option
  const selectTrigger = screen.getAllByRole("combobox")[0];
  fireEvent.mouseDown(selectTrigger);
  const option = screen.getByText("eval-1");
  fireEvent.click(option);
}

function openPolicyDialog() {
  const addBtn = screen.getByText("Add Policy");
  fireEvent.click(addBtn);
}

describe("MonitoringDashboard rendering", () => {
  test("shows 'Select an evaluation' message when no eval selected", () => {
    renderWithDashboard();
    expect(screen.getByText(/Select an evaluation to view monitoring data/)).toBeInTheDocument();
  });

  test("renders evaluation selector", () => {
    renderWithDashboard();
    expect(screen.getAllByText("Select Evaluation").length).toBeGreaterThan(0);
  });
});

describe("Policy dialog after evaluation selected", () => {
  test("Add Policy button appears after selecting evaluation", () => {
    renderWithDashboard();
    selectEvaluation();
    expect(screen.getByText("Add Policy")).toBeInTheDocument();
  });

  test("dialog opens with form fields", () => {
    renderWithDashboard();
    selectEvaluation();
    openPolicyDialog();
    expect(screen.getByText("Add Monitoring Policy")).toBeInTheDocument();
  });

  test("preview section renders with default form values", () => {
    renderWithDashboard();
    selectEvaluation();
    openPolicyDialog();
    expect(screen.getByText("Preview")).toBeInTheDocument();
    expect(screen.getByText(/Alert when/)).toBeInTheDocument();
  });

  test("preview shows current mean and trigger status from drift_analysis", () => {
    renderWithDashboard();
    selectEvaluation();
    openPolicyDialog();
    // accuracy_correctness_deepeval current=0.42, threshold=0.5, operator=lt → would trigger
    expect(screen.getByText(/Current mean: 0.4200/)).toBeInTheDocument();
    expect(screen.getByText(/would trigger now/)).toBeInTheDocument();
  });
});

describe("Policy preview with no dashboard data", () => {
  test("Add Policy does not appear when dashboard is null", () => {
    renderWithDashboard({ dashboard: null });
    selectEvaluation();
    // Dashboard is null → the dashboard content section doesn't render, so no Add Policy button
    expect(screen.queryByText("Add Policy")).toBeNull();
  });
});

describe("Policy preview logic (pure)", () => {
  test("lt operator: value below threshold triggers", () => {
    const current = 0.3, threshold = 0.5, operator = "lt";
    const wouldTrigger = operator === "lt" ? current < threshold : current > threshold;
    expect(wouldTrigger).toBe(true);
  });

  test("lt operator: value above threshold does not trigger", () => {
    const current = 0.7, threshold = 0.5, operator = "lt";
    const wouldTrigger = operator === "lt" ? current < threshold : current > threshold;
    expect(wouldTrigger).toBe(false);
  });

  test("gt operator: value above threshold triggers", () => {
    const current = 0.8, threshold = 0.5, operator = "gt";
    const wouldTrigger = operator === "lt" ? current < threshold : current > threshold;
    expect(wouldTrigger).toBe(true);
  });

  test("gt operator: value below threshold does not trigger", () => {
    const current = 0.3, threshold = 0.5, operator = "gt";
    const wouldTrigger = operator === "lt" ? current < threshold : current > threshold;
    expect(wouldTrigger).toBe(false);
  });

  test("metric not in drift_analysis returns no historical data", () => {
    const driftAnalysis = [{ metric: "answer_relevancy", current: 0.85 }];
    const match = driftAnalysis.find((d) => d.metric === "accuracy_correctness_deepeval");
    expect(match).toBeUndefined();
  });

  test("metric found in drift_analysis returns current value", () => {
    const driftAnalysis = [{ metric: "accuracy_correctness_deepeval", current: 0.42 }];
    const match = driftAnalysis.find((d) => d.metric === "accuracy_correctness_deepeval");
    expect(match).toBeDefined();
    expect(match.current).toBeCloseTo(0.42);
  });
});

describe("Drift window notice", () => {
  test("tells the user when the recent window was shrunk to fit available runs", () => {
    renderWithDashboard({
      dashboard: {
        total_runs: 5,
        active_policies: 0,
        recent_violations: [],
        anomaly_summary: {},
        drift: {
          status: "ok",
          total_runs: 5,
          window_size: 4,
          configured_window_size: 5,
          message:
            "Using a recent window of 4 instead of the configured 5 because only 5 runs are available. Need 6 runs to use the full window.",
          drift_analysis: {
            accuracy_correctness_deepeval: {
              historical_mean: 0.7,
              recent_mean: 0.8,
              z_score: 1.2,
              trend: "improving",
              drift_detected: false,
            },
          },
        },
      },
    });
    selectEvaluation();
    expect(screen.getByText(/Using a recent window of 4/)).toBeInTheDocument();
  });
});
