import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import EvalStudio from "./EvalStudio"; // adjust path as needed
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import thunk from "redux-thunk";
import { MemoryRouter } from "react-router-dom";

import configureMockStore from "redux-mock-store";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

describe("EvalStudio Component", () => {
  const mockEvaluations = [
    {
      evaluation_name: "Test Evaluation 1",
      creation_date: "2025-05-20T12:00:00Z",
      connection: "System A",
      question_set_id: "Q1",
    },
  ];

  const mockSuiteList = [{ suite_name: "Suite Alpha" }];

  test("calls Add Evaluation UI on button click", () => {
    const store = mockStore({
      evaluation: {
        evaluations: [],
        connections: [],
        questionSet: [],
        suiteList: [],
        evaluationSuiteList: [],
        runEvaluationData: [],
        createSuiteList: [],
        testSystem: null,
      },
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio
            evaluations={mockEvaluations}
            evaluationSuiteList={mockSuiteList}
            connections={["System A", "System B"]}
            questionSet={["Q1", "Q2"]}
            matrics={[]}
          />
        </MemoryRouter>
      </Provider>
    );

    const button = screen.getByTestId("createEvaluation");
    fireEvent.click(button);

    expect(screen.getByTestId("addEvaluationForm")).toBeInTheDocument();
  });

  test("renders Evalution and Eval Suite tabs", () => {
    const store = mockStore({
      evaluation: {
        evaluations: [],
        connections: [],
        questionSet: [],
        suiteList: [],
        evaluationSuiteList: [],
        runEvaluationData: [],
        createSuiteList: [],
        testSystem: null,
      },
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio
            evaluations={mockEvaluations}
            evaluationSuiteList={mockSuiteList}
            connections={["System A", "System B"]}
            questionSet={["Q1", "Q2"]}
            matrics={[]}
          />
        </MemoryRouter>
      </Provider>
    );

    const tab = screen.getByTestId("tabchange");
    fireEvent.click(tab);

    expect(screen.getByTestId("evaluation-tab")).toBeInTheDocument();
  });
  test("renders Evalution and Eval Suite tabs", () => {
    const store = mockStore({
      evaluation: {
        evaluations: [],
        connections: [],
        questionSet: [],
        suiteList: [],
        evaluationSuiteList: [],
        runEvaluationData: [],
        createSuiteList: [],
        testSystem: null,
      },
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio
            evaluations={mockEvaluations}
            evaluationSuiteList={mockSuiteList}
            connections={["System A", "System B"]}
            questionSet={["Q1", "Q2"]}
            matrics={[]}
          />
        </MemoryRouter>
      </Provider>
    );

    const tab = screen.getByTestId("tabchange");
    fireEvent.click(tab);

    expect(screen.getByTestId("eval")).toBeInTheDocument();
  });
  test("renders Evalution and Eval Suite tabs", () => {
    const store = mockStore({
      evaluation: {
        evaluations: [],
        connections: [],
        questionSet: [],
        suiteList: [],
        evaluationSuiteList: [],
        runEvaluationData: [],
        createSuiteList: [],
        testSystem: null,
      },
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio
            evaluations={mockEvaluations}
            evaluationSuiteList={mockSuiteList}
            connections={["System A", "System B"]}
            questionSet={["Q1", "Q2"]}
            matrics={[]}
          />
        </MemoryRouter>
      </Provider>
    );

    const tab = screen.getByTestId("tabchange");
    fireEvent.click(tab);

    expect(screen.getByTestId("eval")).toBeInTheDocument();
  });
  test("clicking Create Eval Suite button triggers", () => {
    const store = mockStore({
        evaluation: {
          evaluations: [],
          connections: [],
          questionSet: [],
          suiteList: [],
          evaluationSuiteList: [],
          runEvaluationData: [],
          createSuiteList: [],
          testSystem: null,
        },
      });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio
            tabIndex={0}
            evaluations={[
              {
                evaluation_name: "Eval 1",
                creation_date: new Date(),
                connection: "System A",
                question_set_id: "Q1",
              },
            ]}
            selectedEvaluations={[
              {
                evaluation_name: "Eval 1",
                creation_date: new Date(),
                connection: "System A",
                question_set_id: "Q1",
              },
            ]}
          />
        </MemoryRouter>
      </Provider>
    );

    const button = screen.getByTestId("showsuite");
    fireEvent.click(button);
  });

  test("Simulation and Agentforce tabs stay available and render their panels", () => {
    const store = mockStore({
      evaluation: {
        evaluations: [],
        connections: [],
        questionSet: [],
        suiteList: [],
        evaluationSuiteList: [],
        runEvaluationData: [],
        createSuiteList: [],
        testSystem: null,
        loading: false,
        error: null,
      },
      simulation: {
        baselines: [],
        runs: [],
        comparison: null,
        dialogRuns: [],
        activeDialogRun: null,
        agentDefinitions: [],
        scenarios: [],
        preferenceSessions: [],
        loading: false,
        error: null,
      },
    });
    render(
      <Provider store={store}>
        <MemoryRouter>
          <EvalStudio />
        </MemoryRouter>
      </Provider>
    );

    fireEvent.click(screen.getByRole("tab", { name: "Simulation" }));
    expect(screen.getByText(/How Simulation Works/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Agentforce Daily Eval" }));
    expect(
      screen.getByText(/Pick a date's Agentforce traces/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Eval Suite" }));
    expect(screen.getByText(/No Eval Suite found/i)).toBeInTheDocument();
  });
});
