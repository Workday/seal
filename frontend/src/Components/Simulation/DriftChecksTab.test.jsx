import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import "@testing-library/jest-dom";
import DriftChecksTab from "./DriftChecksTab";

describe("DriftChecksTab", () => {
  test("shows DRIFT DETECTED when stored overall_pass is true but metrics moved", () => {
    render(
      <DriftChecksTab
        runs={[
          {
            _id: "aaaaaaaaaaaaaaaaaaaaaaaa",
            baseline_id: "bbbbbbbbbbbbbbbbbbbbbbbb",
            overall_pass: true,
            regressions_count: 0,
            source_type: "dialog_run",
            agent_name: "account_strategy",
            run_at: "2026-09-15T11:00:00.000Z",
            comparison: [
              { metric: "pass_rate", delta: 0.2, threshold: 0.05, status: "pass" },
              { metric: "failure_rate", delta: -0.2, threshold: 0.05, status: "pass" },
            ],
          },
        ]}
        onCompare={vi.fn()}
      />
    );
    expect(screen.getByText("DRIFT DETECTED")).toBeInTheDocument();
    expect(screen.getByText("2")).toBeInTheDocument();
    expect(screen.getByText("account_strategy")).toBeInTheDocument();
  });

  test("shows NO DRIFT when deltas stay within threshold", () => {
    render(
      <DriftChecksTab
        runs={[
          {
            _id: "cccccccccccccccccccccccc",
            overall_pass: true,
            comparison: [
              { metric: "pass_rate", delta: 0.01, threshold: 0.05, status: "pass" },
            ],
          },
        ]}
        onCompare={vi.fn()}
      />
    );
    expect(screen.getByText("NO DRIFT")).toBeInTheDocument();
  });
});
