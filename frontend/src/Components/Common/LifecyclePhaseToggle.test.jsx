import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { vi, describe, test, expect } from "vitest";
import "@testing-library/jest-dom";
import LifecyclePhaseToggle, { LIFECYCLE_PHASES } from "./LifecyclePhaseToggle";

describe("LifecyclePhaseToggle — ADR-028 Phase 1 §4", () => {
  test("exposes the three ADR-028 phase keys in documented order", () => {
    expect(LIFECYCLE_PHASES).toEqual(["development", "production", "all"]);
  });

  test("renders Dev/Prod/All buttons with testids", () => {
    render(<LifecyclePhaseToggle value="development" onChange={() => {}} />);
    expect(screen.getByTestId("lifecycle-phase-toggle")).toBeInTheDocument();
    expect(screen.getByTestId("lifecycle-toggle-development")).toBeInTheDocument();
    expect(screen.getByTestId("lifecycle-toggle-production")).toBeInTheDocument();
    expect(screen.getByTestId("lifecycle-toggle-all")).toBeInTheDocument();
  });

  test("marks the current value as pressed", () => {
    render(<LifecyclePhaseToggle value="production" onChange={() => {}} />);
    expect(screen.getByTestId("lifecycle-toggle-production")).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    expect(screen.getByTestId("lifecycle-toggle-development")).toHaveAttribute(
      "aria-pressed",
      "false"
    );
  });

  test("clicking a button calls onChange with the phase key", () => {
    const onChange = vi.fn();
    render(<LifecyclePhaseToggle value="development" onChange={onChange} />);
    fireEvent.click(screen.getByTestId("lifecycle-toggle-production"));
    expect(onChange).toHaveBeenCalledWith("production");
    fireEvent.click(screen.getByTestId("lifecycle-toggle-all"));
    expect(onChange).toHaveBeenCalledWith("all");
  });

  test("re-clicking the active button (deselect) does not fire onChange", () => {
    // MUI's exclusive ToggleButtonGroup returns null when the active button is
    // clicked again. The component is suggestive, not restrictive — so we keep
    // the previous value rather than entering an invalid null state.
    const onChange = vi.fn();
    render(<LifecyclePhaseToggle value="development" onChange={onChange} />);
    fireEvent.click(screen.getByTestId("lifecycle-toggle-development"));
    expect(onChange).not.toHaveBeenCalled();
  });

  test("hides the 'Lifecycle' caption when showLabel=false", () => {
    const { rerender } = render(
      <LifecyclePhaseToggle value="development" onChange={() => {}} />
    );
    expect(screen.getByText("Lifecycle")).toBeInTheDocument();
    rerender(
      <LifecyclePhaseToggle
        value="development"
        onChange={() => {}}
        showLabel={false}
      />
    );
    expect(screen.queryByText("Lifecycle")).not.toBeInTheDocument();
  });
});
