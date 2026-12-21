import React from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import { MemoryRouter } from "react-router-dom";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import RegistryScreen from "./ModelRegistry";

const mockStore = configureMockStore([thunk]);

function renderRegistry({ abTests = [], models = [], health = null, path = "/registry?tab=1" } = {}) {
  const store = mockStore({
    models: {
      models,
      subjects: [],
      health,
      comparison: null,
      comparing: false,
      abTests,
      completingTest: null,
      status: "succeeded",
      error: null,
    },
    evaluation: {
      questionSet: [{ question_set_id: "qs-1", count: 3 }],
      loading: false,
    },
  });
  return render(
    <Provider store={store}>
      <MemoryRouter initialEntries={[path]}>
        <RegistryScreen />
      </MemoryRouter>
    </Provider>
  );
}

describe("Registry A/B Testing tab", () => {
  test("shows model B as winner when B scored higher", () => {
    renderRegistry({
      abTests: [
        {
          test_name: "ab-1",
          model_a: "m:a",
          model_b: "m:b",
          question_set_id: "qs-1",
          traffic_split: 50,
          status: "completed",
          winner: "m:b",
          decision: "model_b",
          model_a_avg: 0.4,
          model_b_avg: 0.9,
        },
      ],
    });
    const row = screen.getByText("ab-1").closest("tr");
    expect(row).toHaveTextContent("0.4000");
    expect(row).toHaveTextContent("0.9000");
    expect(row.cells[8]).toHaveTextContent("m:b");
    expect(screen.queryByText("Complete")).not.toBeInTheDocument();
  });

  test("shows Tie instead of defaulting to model A", () => {
    renderRegistry({
      abTests: [
        {
          test_name: "ab-tie",
          model_a: "m:a",
          model_b: "m:b",
          question_set_id: "qs-1",
          traffic_split: 50,
          status: "completed",
          winner: "tie",
          decision: "tie",
          model_a_avg: 0.5,
          model_b_avg: 0.5,
        },
      ],
    });
    expect(screen.getByText("Tie")).toBeInTheDocument();
  });

  test("running tests with no winner show Complete, not model A", () => {
    renderRegistry({
      abTests: [
        {
          test_name: "ab-run",
          model_a: "m:a",
          model_b: "m:b",
          question_set_id: "qs-1",
          traffic_split: 50,
          status: "running",
        },
      ],
    });
    expect(screen.getByText("Complete")).toBeInTheDocument();
    expect(screen.getAllByText("--").length).toBeGreaterThan(0);
  });
});

describe("Registry model health panel", () => {
  const model = {
    model_name: "databricks-claude-opus-4-7",
    version: "4.7",
    provider: "anthropic",
    status: "active",
    endpoint: "https://example.com",
    registered_at: "2026-09-17T00:00:00Z",
  };

  test("reads API status and metric_scores fields", async () => {
    const user = userEvent.setup();
    renderRegistry({
      path: "/registry",
      models: [model],
      health: {
        status: "healthy",
        overall_score: 0.85,
        metric_scores: { answer_relevancy: 0.9 },
      },
    });
    await user.click(screen.getByText("databricks-claude-opus-4-7"));
    expect(screen.getByText("0.8500")).toBeInTheDocument();
    expect(screen.getByText("Healthy")).toBeInTheDocument();
    expect(screen.getByText("answer relevancy")).toBeInTheDocument();
    expect(screen.getByText("0.9000")).toBeInTheDocument();
  });

  test("shows no-data message instead of blank dashes only", async () => {
    const user = userEvent.setup();
    renderRegistry({
      path: "/registry",
      models: [model],
      health: {
        status: "no_data",
        overall_score: null,
        message: "No evaluation runs found for this model",
      },
    });
    await user.click(screen.getByText("databricks-claude-opus-4-7"));
    expect(screen.getByText("No data")).toBeInTheDocument();
    expect(screen.getByText("No evaluation runs found for this model")).toBeInTheDocument();
  });
});
