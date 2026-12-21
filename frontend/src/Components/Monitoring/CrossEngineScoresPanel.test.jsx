import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import CrossEngineScoresPanel, { orderedEngineEntries } from "./CrossEngineScoresPanel";

describe("CrossEngineScoresPanel", () => {
  test("renders deepeval alongside llm_judge", () => {
    render(
      <CrossEngineScoresPanel
        evalTarget=""
        onEvalTargetChange={() => {}}
        crossEngine={{
          total_rows: 3,
          engines: {
            llm_judge: { mean: 0.344, count: 2 },
            deepeval: { mean: 0.72, count: 1 },
          },
          metric_means: { accuracy_correctness_deepeval: 0.72 },
        }}
      />
    );
    expect(screen.getByText("llm_judge")).toBeInTheDocument();
    expect(screen.getByText("deepeval")).toBeInTheDocument();
    expect(screen.getByText("0.344")).toBeInTheDocument();
    expect(screen.getByText("0.720")).toBeInTheDocument();
    expect(screen.getByText("2 runs")).toBeInTheDocument();
    expect(screen.getByText("1 run")).toBeInTheDocument();
  });

  test("orders llm_judge before deepeval", () => {
    const ordered = orderedEngineEntries({
      redteam: { mean: 1, count: 1 },
      deepeval: { mean: 0.7, count: 1 },
      llm_judge: { mean: 0.3, count: 2 },
    }).map(([name]) => name);
    expect(ordered).toEqual(["llm_judge", "deepeval", "redteam"]);
  });
});
