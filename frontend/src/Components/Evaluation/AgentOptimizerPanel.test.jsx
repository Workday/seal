import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import AgentOptimizerPanel from "./AgentOptimizerPanel";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

function renderPanel(overrides = {}) {
  const store = mockStore({
    promptOptimization: {
      definitions: [
        {
          _id: "def1",
          name: "GTM Advisor",
          system_prompt: "You are a helpful GTM advisor.",
          version: 1,
          last_optimization_source: null,
        },
      ],
      activeDefinitionId: null,
      optimizationResult: null,
      history: null,
      optimizationRuns: null,
      bestVersions: null,
      runsLoading: false,
      bestLoading: false,
      comparisonResult: null,
      comparing: false,
      status: "idle",
      optimizing: false,
      error: null,
      ...overrides,
    },
  });
  render(
    <Provider store={store}>
      <AgentOptimizerPanel />
    </Provider>
  );
  return store;
}

describe("AgentOptimizerPanel rendering", () => {
  test("lists agent definitions with version chip", () => {
    renderPanel();
    expect(screen.getByText("GTM Advisor")).toBeInTheDocument();
    expect(screen.getByTestId("definition-version-def1")).toHaveTextContent(
      "v1"
    );
  });

  test("shows empty state when no definitions", () => {
    renderPanel({ definitions: [] });
    expect(screen.getByTestId("optimizer-empty")).toBeInTheDocument();
  });

  test("dispatches fetchAgentDefinitions on mount", async () => {
    const store = renderPanel();
    await waitFor(() => {
      const pending = store
        .getActions()
        .map((a) => a.type)
        .filter((t) => t.endsWith("/pending"));
      expect(pending).toContain("promptOptimization/fetchDefinitions/pending");
    });
  });
});

describe("AgentOptimizerPanel selection + criteria", () => {
  test("selecting a row reveals the current prompt + criteria editor", () => {
    renderPanel({ activeDefinitionId: "def1" });
    expect(screen.getByTestId("active-definition-name")).toHaveTextContent(
      "GTM Advisor"
    );
    expect(screen.getByTestId("active-prompt")).toHaveTextContent(
      "You are a helpful GTM advisor."
    );
    expect(screen.getByTestId("criterion-0")).toBeInTheDocument();
  });

  test("Optimize button disabled until category + description filled", () => {
    renderPanel({ activeDefinitionId: "def1" });
    const btn = screen.getByTestId("optimize-btn");
    expect(btn).toBeDisabled();

    fireEvent.change(screen.getByTestId("criterion-0-category"), {
      target: { value: "tone" },
    });
    expect(btn).toBeDisabled();

    fireEvent.change(screen.getByTestId("criterion-0-description"), {
      target: { value: "Be warmer." },
    });
    expect(btn).not.toBeDisabled();
  });

  test("category field is a dropdown of known tags", () => {
    renderPanel({ activeDefinitionId: "def1" });
    fireEvent.mouseDown(screen.getByLabelText("Category"));
    expect(screen.getByRole("option", { name: "Tone" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Accuracy" })).toBeInTheDocument();
    expect(
      screen.getByRole("option", { name: "Authentication" })
    ).toBeInTheDocument();
  });

  test("Add criterion button adds a new row", () => {
    renderPanel({ activeDefinitionId: "def1" });
    expect(screen.getByTestId("criterion-0")).toBeInTheDocument();
    expect(screen.queryByTestId("criterion-1")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("add-criterion-btn"));
    expect(screen.getByTestId("criterion-1")).toBeInTheDocument();
  });

  test("Run optimization dispatches optimize thunk with criteria shape", async () => {
    const store = renderPanel({ activeDefinitionId: "def1" });
    fireEvent.change(screen.getByTestId("criterion-0-category"), {
      target: { value: "tone" },
    });
    fireEvent.change(screen.getByTestId("criterion-0-description"), {
      target: { value: "Be warmer." },
    });
    fireEvent.click(screen.getByTestId("optimize-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "promptOptimization/optimize/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg.definitionId).toBe("def1");
      expect(pending.meta.arg.criteria).toEqual([
        { category: "tone", description: "Be warmer.", severity: "medium" },
      ]);
    });
  });
});

describe("AgentOptimizerPanel result + history", () => {
  const resultPayload = {
    definition_id: "def1",
    version: 2,
    parent_version: 1,
    before: "before",
    after: "after",
    strategy: "append_constraints",
    addressed_violations: ["tone"],
    diff: [
      { type: "unchanged", text: "base" },
      { type: "added", text: "new line" },
    ],
  };

  test("renders diff segments with type attrs when result present", () => {
    renderPanel({
      activeDefinitionId: "def1",
      optimizationResult: resultPayload,
    });
    expect(screen.getByTestId("optimizer-result")).toBeInTheDocument();
    expect(screen.getByTestId("optimizer-result-strategy")).toHaveTextContent(
      "append_constraints"
    );
    const added = screen.getByTestId("diff-seg-1");
    expect(added.getAttribute("data-diff-type")).toBe("added");
    expect(added).toHaveTextContent("new line");
  });

  test("History button opens dialog and shows empty state", async () => {
    const store = renderPanel({ activeDefinitionId: "def1" });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "promptOptimization/fetchHistory/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg).toBe("def1");
    });
  });

  test("History dialog lists versions with revert buttons", async () => {
    renderPanel({
      activeDefinitionId: "def1",
      history: {
        definition_id: "def1",
        current_version: 2,
        current_prompt: "current",
        history: [
          {
            version: 1,
            system_prompt: "v1 prompt",
            optimization_source: "append_constraints",
            created_at: "2026-04-29T12:00:00",
          },
        ],
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("history-list")).toBeInTheDocument();
    expect(screen.getByTestId("history-row-1")).toBeInTheDocument();
    expect(screen.getByTestId("history-revert-1")).toBeInTheDocument();
  });

  test("Revert button dispatches revert thunk", async () => {
    const store = renderPanel({
      activeDefinitionId: "def1",
      history: {
        definition_id: "def1",
        current_version: 2,
        history: [
          {
            version: 1,
            system_prompt: "v1",
            optimization_source: "initial",
          },
        ],
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    fireEvent.click(screen.getByTestId("history-revert-1"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "promptOptimization/revert/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg.targetVersion).toBe(1);
    });
  });
});

describe("AgentOptimizerPanel optimization rollups (iter 90)", () => {
  test("opening History fires runs + best-versions thunks alongside /versions", async () => {
    const store = renderPanel({ activeDefinitionId: "def1" });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .filter((a) => a.type.endsWith("/pending"))
        .map((a) => a.type);
      expect(pending).toEqual(
        expect.arrayContaining([
          "promptOptimization/fetchHistory/pending",
          "promptOptimization/fetchRuns/pending",
          "promptOptimization/fetchBestVersions/pending",
        ])
      );
    });
  });

  test("Best-versions block renders one chip per metric with current-peak highlight", () => {
    renderPanel({
      activeDefinitionId: "def1",
      bestVersions: {
        definition_id: "def1",
        current_version: 3,
        total_metrics: 2,
        metrics_where_current_is_best: 1,
        best_by_metric: {
          accuracy: {
            version: 3,
            value: 0.92,
            direction: "higher_is_better",
            current_is_best: true,
          },
          latency_ms: {
            version: 2,
            value: 120,
            direction: "lower_is_better",
            current_is_best: false,
          },
        },
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("best-versions-block")).toBeInTheDocument();
    expect(screen.getByTestId("best-version-chip-accuracy")).toHaveTextContent(
      "accuracy ↑ v3"
    );
    expect(
      screen.getByTestId("best-version-chip-latency_ms")
    ).toHaveTextContent("latency_ms ↓ v2");
    expect(screen.getByText(/1 \/ 2 metrics peak at v3/)).toBeInTheDocument();
  });

  test("Runs-timeline block renders recent runs with version + run_id + metric count", () => {
    renderPanel({
      activeDefinitionId: "def1",
      optimizationRuns: {
        definition_id: "def1",
        current_version: 2,
        total_runs: 2,
        runs: [
          {
            version: 1,
            source: "append_constraints",
            created_at: "2026-04-28T09:00:00",
            run_metadata: {
              run_id: "mlflow-run-1",
              started_at: "2026-04-28T09:00:00",
              metrics: { accuracy: 0.85, latency_ms: 150 },
            },
          },
          {
            version: 2,
            source: "dspy_miprov2",
            created_at: "2026-04-29T10:00:00",
            run_metadata: {
              run_id: "mlflow-run-2",
              started_at: "2026-04-29T10:00:00",
              metrics: { accuracy: 0.92 },
            },
          },
        ],
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("runs-timeline-block")).toBeInTheDocument();
    // Most-recent-first: v2 row present, run_id rendered
    expect(screen.getByTestId("run-row-2")).toBeInTheDocument();
    expect(screen.getByTestId("run-row-1")).toBeInTheDocument();
    expect(screen.getByText("mlflow-run-2")).toBeInTheDocument();
    expect(screen.getByText("2 total · showing last 2")).toBeInTheDocument();
  });

  test("Runs-timeline block is omitted when no runs exist", () => {
    renderPanel({
      activeDefinitionId: "def1",
      optimizationRuns: {
        definition_id: "def1",
        current_version: 1,
        total_runs: 0,
        runs: [],
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.queryByTestId("runs-timeline-block")).not.toBeInTheDocument();
  });
});

describe("AgentOptimizerPanel version compare (iter 91)", () => {
  const historyPayload = {
    definition_id: "def1",
    current_version: 3,
    current_prompt: "You are v3.",
    history: [
      {
        version: 1,
        system_prompt: "You are v1.",
        optimization_source: "initial",
        created_at: "2026-04-27T10:00:00",
      },
      {
        version: 2,
        system_prompt: "You are v2.",
        optimization_source: "append_constraints",
        created_at: "2026-04-28T10:00:00",
      },
      {
        version: 3,
        system_prompt: "You are v3.",
        optimization_source: "dspy_miprov2",
        created_at: "2026-04-29T10:00:00",
      },
    ],
  };

  test("Compare button renders for non-current history rows only", () => {
    renderPanel({ activeDefinitionId: "def1", history: historyPayload });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("history-compare-1")).toBeInTheDocument();
    expect(screen.getByTestId("history-compare-2")).toBeInTheDocument();
    // current version gets no compare button (nothing to compare against)
    expect(screen.queryByTestId("history-compare-3")).not.toBeInTheDocument();
  });

  test("Clicking Compare dispatches compareVersions thunk with a=row, b=current", async () => {
    const store = renderPanel({
      activeDefinitionId: "def1",
      history: historyPayload,
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    fireEvent.click(screen.getByTestId("history-compare-2"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "promptOptimization/compareVersions/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg.definitionId).toBe("def1");
      expect(pending.meta.arg.versionA).toBe(2);
      expect(pending.meta.arg.versionB).toBe(3);
    });
  });

  test("CompareBlock renders metric deltas with improved/worsened coloring + diff segments", () => {
    renderPanel({
      activeDefinitionId: "def1",
      history: historyPayload,
      comparisonResult: {
        definition_id: "def1",
        version_a: 2,
        version_b: 3,
        identical: false,
        source_a: "append_constraints",
        source_b: "dspy_miprov2",
        created_at_a: "2026-04-28T10:00:00",
        created_at_b: "2026-04-29T10:00:00",
        time_delta_seconds: 86400,
        prompt_diff: [
          { type: "unchanged", text: "You are" },
          { type: "removed", text: " v2." },
          { type: "added", text: " v3." },
        ],
        few_shot_diff: {
          added: ["q1"],
          removed: [],
          shared: ["q2", "q3"],
          count_a: 2,
          count_b: 3,
        },
        metric_deltas: {
          accuracy: { a: 0.8, b: 0.92, delta: 0.12, improved: true },
          latency_ms: { a: 120, b: 150, delta: 30, improved: false },
        },
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("compare-block")).toBeInTheDocument();
    expect(screen.getByTestId("compare-heading")).toHaveTextContent(
      "v2 vs v3"
    );
    expect(screen.getByTestId("compare-metric-accuracy")).toHaveTextContent(
      "accuracy ↑ 0.120"
    );
    expect(screen.getByTestId("compare-metric-latency_ms")).toHaveTextContent(
      "latency_ms ↑ 30.000"
    );
    expect(screen.getByTestId("compare-fewshot-summary")).toHaveTextContent(
      "2 → 3 (1 added · 0 removed · 2 shared)"
    );
    // DiffView renders the changed segments
    expect(screen.getByTestId("diff-seg-1")).toHaveAttribute(
      "data-diff-type",
      "removed"
    );
    expect(screen.getByTestId("diff-seg-2")).toHaveAttribute(
      "data-diff-type",
      "added"
    );
  });

  test("Identical chip renders when comparison result is identical", () => {
    renderPanel({
      activeDefinitionId: "def1",
      history: historyPayload,
      comparisonResult: {
        definition_id: "def1",
        version_a: 3,
        version_b: 3,
        identical: true,
        prompt_diff: [{ type: "unchanged", text: "You are v3." }],
        few_shot_diff: { added: [], removed: [], shared: [], count_a: 0, count_b: 0 },
        metric_deltas: {},
      },
    });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.getByTestId("compare-identical")).toBeInTheDocument();
  });

  test("CompareBlock is omitted when no comparison result exists", () => {
    renderPanel({ activeDefinitionId: "def1", history: historyPayload });
    fireEvent.click(screen.getByTestId("optimizer-history-btn"));
    expect(screen.queryByTestId("compare-block")).not.toBeInTheDocument();
  });
});
