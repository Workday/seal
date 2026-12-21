import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import RegressionWatches from "./RegressionWatches";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

function renderPanel(overrides = {}) {
  const store = mockStore({
    simulation: {
      regressionWatches: [],
      regressionWatchesLoading: false,
      watchSaving: false,
      regressionComparisons: [],
      regressionComparisonsLoading: false,
      regressionComparisonsSummary: null,
      regressionSummaryLoading: false,
      ...overrides,
    },
  });
  render(
    <Provider store={store}>
      <RegressionWatches />
    </Provider>
  );
  return store;
}

describe("RegressionWatches — initial fetches", () => {
  test("dispatches list+summary thunks on mount", async () => {
    const store = renderPanel();
    await waitFor(() => {
      const pending = store
        .getActions()
        .filter((a) => a.type.endsWith("/pending"))
        .map((a) => a.type);
      expect(pending).toEqual(
        expect.arrayContaining([
          "simulation/listRegressionWatches/pending",
          "simulation/listRegressionComparisons/pending",
          "simulation/fetchRegressionComparisonsSummary/pending",
        ])
      );
    });
  });
});

describe("RegressionWatches — summary strip", () => {
  test("renders pass/fail chips with totals", () => {
    renderPanel({
      regressionComparisonsSummary: {
        totals: {
          comparisons: 10,
          passes: 7,
          failures: 3,
          regressions: 5,
          missing: 1,
          improvements: 2,
        },
        pass_rate: 0.7,
      },
    });
    expect(screen.getByTestId("regression-summary-strip")).toBeInTheDocument();
    expect(screen.getByTestId("regression-summary-passes")).toHaveTextContent("7");
    expect(screen.getByTestId("regression-summary-failures")).toHaveTextContent("3");
    // Pass rate formatted as percent
    expect(screen.getByText("70.0%")).toBeInTheDocument();
  });

  test("renders zeros when no summary present", () => {
    renderPanel();
    expect(screen.getByTestId("regression-summary-strip")).toBeInTheDocument();
    // "–" rendered for pass_rate when null
    expect(screen.getByText("–")).toBeInTheDocument();
  });
});

describe("RegressionWatches — watches table", () => {
  test("empty state prompts user to click New Watch (iter 89)", () => {
    renderPanel({ regressionWatches: [] });
    expect(screen.getByTestId("regression-watches-panel")).toBeInTheDocument();
    // Post iter 89 the empty-state prose no longer references the raw
    // POST endpoint — CREATE dialog handles the verb.
    expect(
      screen.getByText(/No regression watches configured/)
    ).toBeInTheDocument();
    expect(screen.getByTestId("watch-create-btn")).toBeInTheDocument();
  });

  test("renders watch rows with status chip", () => {
    renderPanel({
      regressionWatches: [
        {
          watch_id: "w-1",
          name: "nightly-suite",
          suite_id: "suite-1",
          baseline_id: "bl-1",
          status: "active",
          updated_at: "2026-05-01T12:00:00Z",
        },
        {
          watch_id: "w-2",
          name: "paused-watch",
          suite_id: "suite-2",
          baseline_id: "bl-2",
          status: "paused",
          updated_at: "2026-04-20T08:00:00Z",
        },
      ],
    });
    expect(screen.getByTestId("watch-row-w-1")).toBeInTheDocument();
    expect(screen.getByTestId("watch-row-w-2")).toBeInTheDocument();
    expect(screen.getByText("active")).toBeInTheDocument();
    expect(screen.getByText("paused")).toBeInTheDocument();
  });

  test("delete icon dispatches deleteRegressionWatch with the id", async () => {
    const store = renderPanel({
      regressionWatches: [
        {
          watch_id: "w-del",
          name: "to-delete",
          suite_id: "s",
          baseline_id: "b",
          status: "active",
          updated_at: null,
        },
      ],
    });
    fireEvent.click(screen.getByTestId("watch-delete-w-del"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "simulation/deleteRegressionWatch/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg).toBe("w-del");
    });
  });

  test("refresh button dispatches listRegressionWatches again", async () => {
    const store = renderPanel({
      regressionWatches: [
        {
          watch_id: "w-r",
          name: "r",
          suite_id: "s",
          baseline_id: "b",
          status: "active",
        },
      ],
    });
    // Clear initial fetch actions before asserting the explicit refresh.
    fireEvent.click(screen.getByTestId("watches-refresh-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .filter(
          (a) => a.type === "simulation/listRegressionWatches/pending"
        );
      // One on mount + one from the refresh click
      expect(pending.length).toBeGreaterThanOrEqual(2);
    });
  });
});

describe("RegressionWatches — comparisons table", () => {
  test("empty state points at the run endpoint", () => {
    renderPanel({ regressionComparisons: [] });
    expect(
      screen.getByTestId("regression-comparisons-panel")
    ).toBeInTheDocument();
    expect(
      screen.getByText(/POST \/simulation\/regression-comparisons\/run/)
    ).toBeInTheDocument();
  });

  test("renders simulation drift checks in recent comparisons", () => {
    renderPanel({
      runs: [
        {
          _id: "sim1",
          overall_pass: true,
          source_type: "dialog_run",
          agent_name: "account_strategy",
          run_at: "2026-09-15T11:00:00Z",
          comparison: [
            { metric: "pass_rate", delta: 0.2, threshold: 0.05, status: "pass" },
          ],
        },
      ],
    });
    expect(screen.getByText("Simulation drift check")).toBeInTheDocument();
    expect(screen.getAllByText("account_strategy").length).toBeGreaterThan(0);
    expect(screen.getByTestId("comparison-result-sim-run-sim1")).toHaveTextContent(
      "drift"
    );
  });

  test("renders pass/fail chips per comparison row", () => {
    renderPanel({
      regressionComparisons: [
        {
          comparison_id: "c-pass",
          watch_id: "w-1",
          suite_id: "s",
          run_label: "run-1",
          overall_pass: true,
          regressions_count: 0,
          missing_count: 0,
          created_at: "2026-05-01T12:00:00Z",
        },
        {
          comparison_id: "c-fail",
          watch_id: "w-1",
          suite_id: "s",
          run_label: "run-2",
          overall_pass: false,
          regressions_count: 3,
          missing_count: 1,
          created_at: "2026-05-02T12:00:00Z",
        },
      ],
    });
    expect(screen.getByTestId("comparison-row-c-pass")).toBeInTheDocument();
    expect(screen.getByTestId("comparison-row-c-fail")).toBeInTheDocument();
    expect(screen.getByTestId("comparison-result-c-pass")).toHaveTextContent(
      "pass"
    );
    expect(screen.getByTestId("comparison-result-c-fail")).toHaveTextContent(
      "fail"
    );
  });

  test("caps the rendered comparisons at 20", () => {
    const many = Array.from({ length: 25 }, (_, i) => ({
      comparison_id: `c-${i}`,
      watch_id: "w",
      suite_id: "s",
      run_label: `run-${i}`,
      overall_pass: i % 2 === 0,
      regressions_count: 0,
      missing_count: 0,
      created_at: "2026-05-01T12:00:00Z",
    }));
    renderPanel({ regressionComparisons: many });
    expect(screen.getByTestId("comparison-row-c-0")).toBeInTheDocument();
    expect(screen.getByTestId("comparison-row-c-19")).toBeInTheDocument();
    expect(screen.queryByTestId("comparison-row-c-20")).not.toBeInTheDocument();
  });
});

describe("RegressionWatches — CREATE dialog (iter 89)", () => {
  test("New Watch button opens the dialog form", () => {
    renderPanel();
    fireEvent.click(screen.getByTestId("watch-create-btn"));
    expect(screen.getByTestId("watch-form")).toBeInTheDocument();
    expect(screen.getByTestId("watch-name-input")).toBeInTheDocument();
    expect(screen.getByTestId("watch-baseline-input")).toBeInTheDocument();
  });

  test("Save Watch stays disabled until name + baseline_id are entered", () => {
    renderPanel();
    fireEvent.click(screen.getByTestId("watch-create-btn"));
    const submit = screen.getByTestId("watch-submit-btn");
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByTestId("watch-name-input"), {
      target: { value: "nightly-billing" },
    });
    // Still disabled until baseline_id is present
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByTestId("watch-baseline-input"), {
      target: { value: "bl-abc" },
    });
    expect(submit).not.toBeDisabled();
  });

  test("submit dispatches configureRegressionWatch with the form payload", async () => {
    const store = renderPanel();
    fireEvent.click(screen.getByTestId("watch-create-btn"));
    fireEvent.change(screen.getByTestId("watch-name-input"), {
      target: { value: "nightly-billing" },
    });
    fireEvent.change(screen.getByTestId("watch-baseline-input"), {
      target: { value: "bl-abc" },
    });
    fireEvent.change(screen.getByTestId("watch-suite-input"), {
      target: { value: "billing-suite" },
    });
    fireEvent.change(screen.getByTestId("watch-tolerance-input"), {
      target: { value: "0.02" },
    });
    fireEvent.change(screen.getByTestId("watch-tags-input"), {
      target: { value: "nightly, billing-team" },
    });
    fireEvent.click(screen.getByTestId("watch-submit-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "simulation/configureRegressionWatch/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg.name).toBe("nightly-billing");
      expect(pending.meta.arg.baseline_id).toBe("bl-abc");
      expect(pending.meta.arg.suite_id).toBe("billing-suite");
      expect(pending.meta.arg.default_tolerance).toBeCloseTo(0.02);
      expect(pending.meta.arg.default_direction).toBe("higher_is_better");
      expect(pending.meta.arg.status).toBe("active");
      expect(pending.meta.arg.tags).toEqual(["nightly", "billing-team"]);
    });
  });
});
