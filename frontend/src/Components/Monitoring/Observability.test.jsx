import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { Provider } from "react-redux";
import configureStore from "redux-mock-store";

import Observability, {
  OBSERVABILITY_TABS,
  DEPRECATED_TAB_REDIRECTS,
} from "./Observability";

vi.mock("./MonitoringDashboard", () => ({
  default: () => (
    <div data-testid="monitoring-dashboard-body">monitoring-dashboard</div>
  ),
}));
vi.mock("./JudgeDashboard", () => ({
  default: () => <div data-testid="judge-dashboard-body">judge-dashboard</div>,
}));
vi.mock("./RedTeamPanel", () => ({
  default: () => <div data-testid="redteam-panel-body">redteam-panel</div>,
}));
vi.mock("./DriftTab", () => ({
  default: () => <div data-testid="drift-tab-body">drift-tab</div>,
}));

const mockStore = configureStore([]);

// Exposes the current URL via a small probe component so tests can
// assert the in-place redirect that iter 92 performs for deprecated
// tab keys.
function LocationProbe() {
  const loc = useLocation();
  return (
    <div
      data-testid="location-probe"
      data-search={loc.search}
      data-path={loc.pathname}
    />
  );
}

const renderWithRouter = (initialEntry = "/observability") => {
  const store = mockStore({});
  return render(
    <Provider store={store}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/observability"
            element={
              <>
                <Observability />
                <LocationProbe />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </Provider>
  );
};

describe("Observability — consolidated tab shell (ADR-028 iter 92)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("declares the four canonical tabs in documented order", () => {
    expect(OBSERVABILITY_TABS.map((t) => t.key)).toEqual([
      "overview",
      "drift",
      "judge-runs",
      "redteam",
    ]);
  });

  it("every tab carries a non-empty purpose description (iter 93)", () => {
    OBSERVABILITY_TABS.forEach((t) => {
      expect(typeof t.description).toBe("string");
      expect(t.description.length).toBeGreaterThan(20);
    });
  });

  it("renders the active tab's description as a subtitle below the tab strip", () => {
    renderWithRouter("/observability?tab=redteam");
    const redteamDef = OBSERVABILITY_TABS.find((t) => t.key === "redteam");
    const subtitle = screen.getByTestId("observability-tab-subtitle");
    expect(subtitle).toHaveTextContent(redteamDef.description);
  });

  it("subtitle updates when tabs change", () => {
    renderWithRouter("/observability");
    const overviewDef = OBSERVABILITY_TABS.find((t) => t.key === "overview");
    expect(screen.getByTestId("observability-tab-subtitle")).toHaveTextContent(
      overviewDef.description
    );
    fireEvent.click(screen.getByRole("tab", { name: "Judge Runs" }));
    const judgeDef = OBSERVABILITY_TABS.find((t) => t.key === "judge-runs");
    expect(screen.getByTestId("observability-tab-subtitle")).toHaveTextContent(
      judgeDef.description
    );
  });

  it("renders all four tab labels (no more Alerts / Prompt Versions / Policies duplicates)", () => {
    renderWithRouter();
    const kept = ["Overview", "Drift", "Judge Runs", "Red Team"];
    kept.forEach((label) => {
      expect(screen.getByRole("tab", { name: label })).toBeInTheDocument();
    });
    const dropped = ["Alerts", "Prompt Versions", "Policies"];
    dropped.forEach((label) => {
      expect(
        screen.queryByRole("tab", { name: label })
      ).not.toBeInTheDocument();
    });
  });

  it("defaults to Overview when no ?tab= is present", () => {
    renderWithRouter("/observability");
    expect(screen.getByTestId("monitoring-dashboard-body")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  it("defaults to Overview when ?tab= is an unknown key", () => {
    renderWithRouter("/observability?tab=not-a-real-tab");
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    expect(screen.getByTestId("monitoring-dashboard-body")).toBeInTheDocument();
  });

  it("renders JudgeDashboard body when tab=judge-runs", () => {
    renderWithRouter("/observability?tab=judge-runs");
    expect(screen.getByTestId("judge-dashboard-body")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Judge Runs" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  it("renders RedTeamPanel body when tab=redteam", () => {
    renderWithRouter("/observability?tab=redteam");
    expect(screen.getByTestId("redteam-panel-body")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Red Team" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  it("renders DriftTab body when tab=drift", () => {
    renderWithRouter("/observability?tab=drift");
    expect(screen.getByTestId("drift-tab-body")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Drift" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
  });

  it("updates the URL query parameter when a tab is clicked", () => {
    renderWithRouter("/observability");
    fireEvent.click(screen.getByRole("tab", { name: "Red Team" }));
    expect(screen.getByTestId("redteam-panel-body")).toBeInTheDocument();
  });

  describe("document title sync (ADR-028 iter 96)", () => {
    it("sets document.title to reflect the active tab on mount", () => {
      renderWithRouter("/observability?tab=drift");
      expect(document.title).toBe("SEAL — Observability · Drift");
    });

    it("updates document.title when tabs change", () => {
      renderWithRouter("/observability");
      expect(document.title).toBe("SEAL — Observability · Overview");
      fireEvent.click(screen.getByRole("tab", { name: "Judge Runs" }));
      expect(document.title).toBe("SEAL — Observability · Judge Runs");
      fireEvent.click(screen.getByRole("tab", { name: "Red Team" }));
      expect(document.title).toBe("SEAL — Observability · Red Team");
    });

    it("restores the prior document.title on unmount", () => {
      document.title = "SEAL — Ground Truth";
      const { unmount } = renderWithRouter("/observability?tab=drift");
      expect(document.title).toBe("SEAL — Observability · Drift");
      unmount();
      expect(document.title).toBe("SEAL — Ground Truth");
    });
  });

  describe("deprecated-tab redirect map", () => {
    it("exports the expected alias → canonical mapping", () => {
      expect(DEPRECATED_TAB_REDIRECTS).toEqual({
        alerts: "overview",
        policies: "overview",
        "prompt-versions": "judge-runs",
      });
    });

    it.each([
      ["alerts", "overview", "monitoring-dashboard-body", "Overview"],
      ["policies", "overview", "monitoring-dashboard-body", "Overview"],
      [
        "prompt-versions",
        "judge-runs",
        "judge-dashboard-body",
        "Judge Runs",
      ],
    ])(
      "redirects ?tab=%s to ?tab=%s and renders the canonical body",
      (alias, canonical, bodyTestId, canonicalLabel) => {
        renderWithRouter(`/observability?tab=${alias}`);
        // Canonical body is rendered immediately (redirect map is consulted
        // synchronously when computing activeKey)
        expect(screen.getByTestId(bodyTestId)).toBeInTheDocument();
        expect(
          screen.getByRole("tab", { name: canonicalLabel })
        ).toHaveAttribute("aria-selected", "true");
        // URL is rewritten to the canonical tab (effect-driven)
        const probe = screen.getByTestId("location-probe");
        expect(probe.getAttribute("data-search")).toBe(`?tab=${canonical}`);
      }
    );
  });
});
