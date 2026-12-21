import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import ConversationEvalPanel from "./ConversationEvalPanel";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

function renderPanel(overrides = {}) {
  const store = mockStore({
    conversations: {
      conversations: [
        {
          conversation_id: "c1",
          conversation_name: "capitals",
          turn_count: 4,
          created_at: "2026-04-28T12:00:00",
          last_evaluation: {
            summary: {
              verdict: "pass",
              aggregate_score: 0.812,
              scored_turns: 2,
              passed_turns: 2,
              pass_rate: 1.0,
            },
          },
        },
      ],
      activeConversation: null,
      activeEvaluation: null,
      status: "idle",
      evaluating: false,
      error: null,
      ...overrides,
    },
  });
  render(
    <Provider store={store}>
      <ConversationEvalPanel />
    </Provider>
  );
  return store;
}

describe("ConversationEvalPanel rendering", () => {
  test("lists saved conversations with verdict chip and aggregate", () => {
    renderPanel();
    expect(screen.getByText("capitals")).toBeInTheDocument();
    expect(screen.getByText("pass")).toBeInTheDocument();
    expect(screen.getByText("0.812")).toBeInTheDocument();
  });

  test("renders empty state when no conversations", () => {
    renderPanel({ conversations: [] });
    expect(
      screen.getByText(/No conversations yet\. Click "New Conversation"/)
    ).toBeInTheDocument();
  });

  test("dispatches fetchConversations on mount", async () => {
    const store = renderPanel();
    await waitFor(() => {
      const actions = store.getActions();
      const pending = actions
        .filter((a) => a.type.endsWith("/pending"))
        .map((a) => a.type);
      expect(pending).toContain("conversations/fetchAll/pending");
    });
  });
});

describe("ConversationEvalPanel create dialog", () => {
  test("Save stays disabled until name + content filled", () => {
    renderPanel();
    fireEvent.click(screen.getByTestId("conversations-create-btn"));
    const save = screen.getByTestId("conversation-save-btn");
    expect(save).toBeDisabled();

    fireEvent.change(screen.getByTestId("conversation-name-input"), {
      target: { value: "my convo" },
    });
    // Default turns (one user, one assistant) have empty content — still
    // disabled until each turn is filled.
    expect(save).toBeDisabled();

    fireEvent.change(screen.getByTestId("turn-0-content"), {
      target: { value: "What is the capital?" },
    });
    fireEvent.change(screen.getByTestId("turn-1-content"), {
      target: { value: "Paris." },
    });
    expect(save).not.toBeDisabled();
  });

  test("Save dispatches createConversation with normalised turns", async () => {
    const store = renderPanel();
    fireEvent.click(screen.getByTestId("conversations-create-btn"));
    fireEvent.change(screen.getByTestId("conversation-name-input"), {
      target: { value: "capitals" },
    });
    fireEvent.change(screen.getByTestId("turn-0-content"), {
      target: { value: "What is the capital?" },
    });
    fireEvent.change(screen.getByTestId("turn-1-content"), {
      target: { value: "Paris." },
    });
    fireEvent.change(screen.getByTestId("turn-1-expected"), {
      target: { value: "The capital is Paris." },
    });
    fireEvent.click(screen.getByTestId("conversation-save-btn"));

    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "conversations/create/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg.conversation_name).toBe("capitals");
      expect(pending.meta.arg.turns).toHaveLength(2);
      expect(pending.meta.arg.turns[1].expected_output).toBe(
        "The capital is Paris."
      );
    });
  });

  test("Add turn alternates user/assistant by default", () => {
    renderPanel();
    fireEvent.click(screen.getByTestId("conversations-create-btn"));
    // Starts with two turns (user, assistant).
    expect(screen.getByTestId("turn-0")).toBeInTheDocument();
    expect(screen.getByTestId("turn-1")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("add-turn-btn"));
    // Third turn appears.
    expect(screen.getByTestId("turn-2")).toBeInTheDocument();
  });
});

describe("ConversationEvalPanel detail dialog", () => {
  const scoredActive = {
    conversation_id: "c1",
    conversation_name: "capitals",
    description: "France geography quiz",
    turns: [
      { turn_index: 0, role: "user", content: "Capital?" },
      {
        turn_index: 1,
        role: "assistant",
        content: "Paris.",
        expected_output: "The capital is Paris.",
      },
    ],
  };

  const scoredEval = {
    summary: {
      verdict: "pass",
      aggregate_score: 0.81,
      scored_turns: 1,
      passed_turns: 1,
      pass_rate: 1.0,
    },
    turn_results: [
      { turn_index: 0, role: "user", status: "not_scored" },
      {
        turn_index: 1,
        role: "assistant",
        status: "scored",
        metrics: { similarity: 0.5, length_ratio: 0.8, score: 0.63 },
        verdict: "pass",
      },
    ],
  };

  test("renders turn list and evaluation table when scored", () => {
    renderPanel({
      activeConversation: scoredActive,
      activeEvaluation: scoredEval,
    });
    expect(screen.getByText(/France geography quiz/)).toBeInTheDocument();
    // Turn cards for both turns render.
    expect(screen.getByTestId("active-turn-0")).toBeInTheDocument();
    expect(screen.getByTestId("active-turn-1")).toBeInTheDocument();
    // Only scored turn appears in the score table.
    expect(screen.getByTestId("score-row-1")).toBeInTheDocument();
    expect(screen.queryByTestId("score-row-0")).not.toBeInTheDocument();
  });

  test("shows no-scored-turns alert when evaluation has no scored turns", () => {
    renderPanel({
      activeConversation: {
        ...scoredActive,
        turns: [{ turn_index: 0, role: "user", content: "hi" }],
      },
      activeEvaluation: {
        summary: { verdict: "not_scored", scored_turns: 0 },
        turn_results: [
          { turn_index: 0, role: "user", status: "not_scored" },
        ],
      },
    });
    expect(screen.getByTestId("no-scored-turns")).toBeInTheDocument();
  });

  test("Evaluate button dispatches evaluateConversation thunk", async () => {
    const store = renderPanel({
      activeConversation: scoredActive,
      activeEvaluation: null,
    });
    fireEvent.click(screen.getByTestId("evaluate-btn"));
    await waitFor(() => {
      const pending = store
        .getActions()
        .find((a) => a.type === "conversations/evaluate/pending");
      expect(pending).toBeTruthy();
      expect(pending.meta.arg).toBe("c1");
    });
  });
});

describe("ConversationEvalPanel conversation-level metrics (Phase 2)", () => {
  const baseActive = {
    conversation_id: "c1",
    conversation_name: "capitals",
    turns: [
      { turn_index: 0, role: "user", content: "Q" },
      {
        turn_index: 1,
        role: "assistant",
        content: "A",
        expected_output: "A",
      },
    ],
  };

  test("renders context retention and repetition rate chips with percentages", () => {
    renderPanel({
      activeConversation: baseActive,
      activeEvaluation: {
        summary: {
          verdict: "pass",
          aggregate_score: 0.9,
          scored_turns: 1,
          passed_turns: 1,
          pass_rate: 1.0,
          conversation_metrics: {
            context_retention: 0.42,
            repetition_rate: 0.1,
            repetition_threshold: 0.7,
            progression: {
              first_half_mean: null,
              second_half_mean: null,
              delta: null,
              label: "insufficient",
            },
            assistant_turn_count: 1,
          },
        },
        turn_results: [
          {
            turn_index: 1,
            role: "assistant",
            status: "scored",
            metrics: { similarity: 0.5, length_ratio: 0.8, score: 0.63 },
            verdict: "pass",
          },
        ],
      },
    });
    expect(screen.getByTestId("conversation-metrics")).toBeInTheDocument();
    expect(screen.getByTestId("metric-context-retention")).toHaveTextContent(
      "42.0%"
    );
    expect(screen.getByTestId("metric-repetition-rate")).toHaveTextContent(
      "10.0%"
    );
    expect(screen.getByTestId("metric-progression")).toHaveTextContent(
      "insufficient"
    );
  });

  test("progression chip shows delta for improving trend", () => {
    renderPanel({
      activeConversation: baseActive,
      activeEvaluation: {
        summary: {
          verdict: "pass",
          aggregate_score: 0.7,
          scored_turns: 4,
          passed_turns: 3,
          pass_rate: 0.75,
          conversation_metrics: {
            context_retention: 0.3,
            repetition_rate: 0.0,
            repetition_threshold: 0.7,
            progression: {
              first_half_mean: 0.3,
              second_half_mean: 0.85,
              delta: 0.55,
              label: "improving",
            },
            assistant_turn_count: 4,
          },
        },
        turn_results: [
          {
            turn_index: 1,
            role: "assistant",
            status: "scored",
            metrics: { similarity: 0.5, length_ratio: 0.8, score: 0.63 },
            verdict: "pass",
          },
        ],
      },
    });
    const chip = screen.getByTestId("metric-progression");
    expect(chip).toHaveTextContent("improving");
    expect(chip).toHaveTextContent("+0.55");
  });

  test("metrics block renders even when no turns were scored", () => {
    renderPanel({
      activeConversation: {
        ...baseActive,
        turns: [{ turn_index: 0, role: "user", content: "hi" }],
      },
      activeEvaluation: {
        summary: {
          verdict: "not_scored",
          scored_turns: 0,
          conversation_metrics: {
            context_retention: 0.0,
            repetition_rate: 0.0,
            repetition_threshold: 0.7,
            progression: {
              first_half_mean: null,
              second_half_mean: null,
              delta: null,
              label: "insufficient",
            },
            assistant_turn_count: 0,
          },
        },
        turn_results: [],
      },
    });
    expect(screen.getByTestId("conversation-metrics")).toBeInTheDocument();
    expect(screen.getByTestId("no-scored-turns")).toBeInTheDocument();
  });
});
