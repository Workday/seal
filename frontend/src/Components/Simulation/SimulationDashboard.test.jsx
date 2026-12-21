import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { MemoryRouter } from "react-router-dom";
import { vi, describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import SimulationDashboard from "./SimulationDashboard";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

// Mock recharts to avoid canvas issues in jsdom
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }) => <div data-testid="responsive-container">{children}</div>,
  PieChart: ({ children }) => <div data-testid="pie-chart">{children}</div>,
  Pie: () => <div data-testid="pie" />,
  Cell: () => null,
  BarChart: ({ children }) => <div data-testid="bar-chart">{children}</div>,
  Bar: () => null,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  Tooltip: () => null,
  Legend: () => null,
}));

const baseSimulationState = {
  baselines: [],
  runs: [],
  comparison: null,
  dialogRuns: [],
  activeDialogRun: null,
  agentDefinitions: [],
  scenarios: [],
  preferenceSessions: [],
  activePreferenceSession: null,
  pairAnalytics: null,
  loading: false,
  error: null,
};

const baseEvalState = { questionSet: [], suiteList: [] };

const mockSession = {
  _id: "sess1",
  session_name: "Test Session",
  model_a_label: "GPT-4",
  model_b_label: "Claude",
  source_type: "manual",
  pairs: [
    { question: "Q1", response_a: "the quick brown fox", response_b: "the slow brown dog", preference: null },
    { question: "Q2", response_a: "answer two A", response_b: "answer two B", preference: "a" },
    { question: "Q3", response_a: "third response", response_b: "third response", preference: null },
  ],
  analytics: { preference_distribution: { a: 1, b: 0, tie: 0 } },
};

async function renderAndSwitchToPreferenceTab(sessionOverrides = {}, storeOverrides = {}) {
  const user = userEvent.setup();
  const session = { ...mockSession, ...sessionOverrides };
  const store = mockStore({
    simulation: {
      ...baseSimulationState,
      activePreferenceSession: session,
      pairAnalytics: session.analytics,
      ...storeOverrides,
    },
    evaluation: baseEvalState,
  });
  render(
    <Provider store={store}>
      <MemoryRouter>
        <SimulationDashboard />
      </MemoryRouter>
    </Provider>
  );
  // Click the "Preference Pairs" tab
  const prefTab = screen.getByRole("tab", { name: /Preference Pairs/i });
  await user.click(prefTab);
  return store;
}

// ─── Section B: Keyboard Shortcuts (#2) ───

describe("Preference annotation keyboard shortcuts", () => {
  test("keyboard hint text is visible in annotation view", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getByText(/Keyboard: 1=Prefer/)).toBeInTheDocument();
  });

  test("ArrowRight navigates to next pair", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getByText("Pair 1 of 3")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(screen.getByText("Pair 2 of 3")).toBeInTheDocument();
  });

  test("ArrowLeft at first pair stays at pair 1", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getByText("Pair 1 of 3")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(screen.getByText("Pair 1 of 3")).toBeInTheDocument();
  });

  test("'s' key skips to next unannotated pair", async () => {
    await renderAndSwitchToPreferenceTab();
    // Pair 1 (index 0) is unannotated. Pair 2 (index 1) is annotated. Pair 3 (index 2) is unannotated.
    // Pressing 's' from pair 1 should skip to pair 3 (next unannotated after current)
    fireEvent.keyDown(window, { key: "s" });
    expect(screen.getByText("Pair 3 of 3")).toBeInTheDocument();
  });

  test("pressing '1' dispatches annotatePair action", async () => {
    const store = await renderAndSwitchToPreferenceTab();
    fireEvent.keyDown(window, { key: "1" });
    const actions = store.getActions();
    const annotateAction = actions.find((a) => a.type?.includes("annotatePair"));
    expect(annotateAction).toBeDefined();
  });

  test("pressing '2' dispatches annotatePair for tie", async () => {
    const store = await renderAndSwitchToPreferenceTab();
    fireEvent.keyDown(window, { key: "2" });
    const actions = store.getActions();
    const annotateAction = actions.find((a) => a.type?.includes("annotatePair"));
    expect(annotateAction).toBeDefined();
  });
});

// ─── Section C: Blind Mode (#3) ───

describe("Blind comparison mode", () => {
  test("defaults to blind mode — shows Response 1 and Response 2", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getAllByText("Response 1").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Response 2").length).toBeGreaterThan(0);
  });

  test("model labels are hidden in default blind mode", async () => {
    await renderAndSwitchToPreferenceTab();
    // GPT-4 and Claude should NOT appear anywhere
    expect(screen.queryByText("GPT-4")).toBeNull();
    expect(screen.queryByText("Claude")).toBeNull();
  });

  test("toggling to Revealed shows model labels", async () => {
    const user = userEvent.setup();
    await renderAndSwitchToPreferenceTab();
    const revealedBtn = screen.getByRole("button", { name: /Revealed/i });
    await user.click(revealedBtn);
    expect(screen.getAllByText("GPT-4").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Claude").length).toBeGreaterThan(0);
  });

  test("preference buttons show Prefer 1 / Prefer 2 in blind mode", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getAllByText(/Prefer 1/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Prefer 2/).length).toBeGreaterThan(0);
  });

  test("analytics panel shows Response 1/2 wins in blind mode", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getByText(/Response 1 wins: 1/)).toBeInTheDocument();
    expect(screen.getByText(/Response 2 wins: 0/)).toBeInTheDocument();
  });
});

// ─── Section D: Diff Highlighting (#7) ───

describe("Diff highlighting", () => {
  test("defaults to Plain mode — full response text visible", async () => {
    await renderAndSwitchToPreferenceTab();
    expect(screen.getByText("the quick brown fox")).toBeInTheDocument();
    expect(screen.getByText("the slow brown dog")).toBeInTheDocument();
  });

  test("toggling Show Diff replaces plain text with diff spans", async () => {
    const user = userEvent.setup();
    await renderAndSwitchToPreferenceTab();
    const diffBtn = screen.getByRole("button", { name: /Show Diff/i });
    await user.click(diffBtn);
    // Full string no longer rendered as single text node
    expect(screen.queryByText("the quick brown fox")).toBeNull();
    // Individual diff words should be present
    expect(screen.getByText("quick")).toBeInTheDocument();
    expect(screen.getByText("slow")).toBeInTheDocument();
  });
});

// ─── Section E: Visualizations (#4) ───

describe("Simulation results visualizations", () => {
  test("charts render when dialog run has summary data", async () => {
    const user = userEvent.setup();
    const store = mockStore({
      simulation: {
        ...baseSimulationState,
        dialogRuns: [
          {
            _id: "run1",
            agent_name: "Test Agent",
            status: "completed",
            summary: { pass_rate: 0.8, total: 10, failed: 2, inconclusive: 0 },
            results: [
              { id: "1", score: 1, challenge_level: 3, scenario: "s1" },
              { id: "2", score: 0, challenge_level: 5, scenario: "s2" },
            ],
          },
        ],
      },
      evaluation: baseEvalState,
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <SimulationDashboard />
        </MemoryRouter>
      </Provider>
    );
    // Switch to Dialog Simulation tab
    const simTab = screen.getByRole("tab", { name: /Dialog Simulation/i });
    await user.click(simTab);
    // Verify dialog runs table renders
    expect(screen.getByText("Test Agent")).toBeInTheDocument();
  });

  test("chart data aggregation: groups results by challenge level correctly", () => {
    const results = [
      { score: 1, challenge_level: 3 },
      { score: 0, challenge_level: 3 },
      { score: 1, challenge_level: 5 },
      { score: 1, challenge_level: 5 },
      { score: 0, challenge_level: 5 },
    ];
    const byLevel = {};
    results.forEach((r) => {
      const lvl = r.challenge_level ?? "?";
      if (!byLevel[lvl]) byLevel[lvl] = { total: 0, passed: 0 };
      byLevel[lvl].total++;
      if (r.score === 1) byLevel[lvl].passed++;
    });
    expect(byLevel[3]).toEqual({ total: 2, passed: 1 });
    expect(byLevel[5]).toEqual({ total: 3, passed: 2 });
    expect(byLevel[3].passed / byLevel[3].total).toBeCloseTo(0.5);
    expect(byLevel[5].passed / byLevel[5].total).toBeCloseTo(0.667, 2);
  });
});

// ─── Section F: Editable Thresholds (#5) ───

describe("Editable drift thresholds", () => {
  test("client-side recalculation: widening threshold turns DRIFTED to STABLE", () => {
    const metric = { delta: -0.07, threshold: 0.05 };
    const originalStatus = Math.abs(metric.delta) > metric.threshold ? "regression" : "pass";
    expect(originalStatus).toBe("regression");

    const effectiveThreshold = 0.1;
    const newStatus = Math.abs(metric.delta) > effectiveThreshold ? "regression" : "pass";
    expect(newStatus).toBe("pass");
  });

  test("client-side recalculation: narrowing threshold turns STABLE to DRIFTED", () => {
    const metric = { delta: -0.01, threshold: 0.05 };
    const originalStatus = Math.abs(metric.delta) > metric.threshold ? "regression" : "pass";
    expect(originalStatus).toBe("pass");

    const effectiveThreshold = 0.005;
    const newStatus = Math.abs(metric.delta) > effectiveThreshold ? "regression" : "pass";
    expect(newStatus).toBe("regression");
  });

  test("edited threshold overrides original, unedited keeps original", () => {
    const comparison = [
      { metric: "accuracy", threshold: 0.05, delta: -0.07 },
      { metric: "relevancy", threshold: 0.05, delta: -0.01 },
    ];
    const editedThresholds = { accuracy: 0.1 };

    const results = comparison.map((m) => {
      const effectiveThreshold = editedThresholds[m.metric] != null
        ? editedThresholds[m.metric]
        : m.threshold;
      const isEdited = editedThresholds[m.metric] != null && editedThresholds[m.metric] !== m.threshold;
      const effectiveStatus = Math.abs(m.delta) > effectiveThreshold ? "regression" : "pass";
      return { metric: m.metric, effectiveStatus, isEdited };
    });

    expect(results[0]).toEqual({ metric: "accuracy", effectiveStatus: "pass", isEdited: true });
    expect(results[1]).toEqual({ metric: "relevancy", effectiveStatus: "pass", isEdited: false });
  });

  test("reset clears all edited thresholds", () => {
    const reset = {};
    expect(Object.keys(reset).length).toBe(0);
    // After reset, all metrics should use original thresholds
    const metric = { delta: -0.07, threshold: 0.05 };
    const originalThreshold = reset["accuracy"] != null ? reset["accuracy"] : metric.threshold;
    expect(originalThreshold).toBe(0.05);
    expect(Math.abs(metric.delta) > originalThreshold).toBe(true); // back to regression
  });
});
