import React from "react";
import { describe, it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter, Routes, Route, useLocation } from "react-router-dom";
import { Provider } from "react-redux";
import configureStore from "redux-mock-store";

import NavBar, { isChildActive } from "./Navbar";
import { OBSERVABILITY_TABS } from "./Monitoring/Observability";

const mockStore = configureStore([]);

// Small probe so tests can assert that a click on an Observability submenu
// item lands the user at the correct `/observability?tab=<key>` URL.
function LocationProbe() {
  const loc = useLocation();
  return (
    <div
      data-testid="location-probe"
      data-path={loc.pathname}
      data-search={loc.search}
    />
  );
}

function renderNav(initialEntry = "/ground-truth") {
  const store = mockStore({ nav: { activeItem: "" } });
  return render(
    <Provider store={store}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="*"
            element={
              <>
                <NavBar />
                <LocationProbe />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </Provider>
  );
}

describe("isChildActive — pathname + query-param aware (ADR-028 iter 94)", () => {
  it("matches when pathname + single tab param both agree", () => {
    expect(
      isChildActive("/observability", "?tab=drift", "/observability?tab=drift")
    ).toBe(true);
  });

  it("does not match sibling tabs that share a pathname", () => {
    expect(
      isChildActive("/observability", "?tab=drift", "/observability?tab=overview")
    ).toBe(false);
    expect(
      isChildActive(
        "/observability",
        "?tab=drift",
        "/observability?tab=judge-runs"
      )
    ).toBe(false);
  });

  it("does not match when pathname differs", () => {
    expect(
      isChildActive("/evaluation", "?tab=drift", "/observability?tab=drift")
    ).toBe(false);
  });

  it("matches pathname-only children regardless of search", () => {
    expect(isChildActive("/reports", "?foo=bar", "/reports")).toBe(true);
  });

  it("works for multi-param child targets", () => {
    expect(isChildActive("/models", "?tab=3", "/models?tab=3")).toBe(true);
    expect(isChildActive("/models", "", "/models?tab=3")).toBe(false);
  });
});

describe("NavBar — Observability submenu (ADR-028 iter 94)", () => {
  it("renders Observability as a group button (not a direct link)", () => {
    renderNav();
    // The trigger button carries the group label
    const trigger = screen
      .getAllByRole("button")
      .find((btn) => btn.textContent.trim() === "Observability");
    expect(trigger).toBeTruthy();
  });

  it("opens a submenu listing all four canonical tabs in order", () => {
    renderNav();
    const trigger = screen
      .getAllByRole("button")
      .find((btn) => btn.textContent.trim() === "Observability");
    fireEvent.click(trigger);
    // MUI Menu renders each child as a menuitem role
    const items = screen.getAllByRole("menuitem");
    const observabilityLabels = OBSERVABILITY_TABS.map((t) => t.label);
    const renderedLabels = items
      .map((i) => i.textContent.trim())
      .filter((t) => observabilityLabels.includes(t));
    expect(renderedLabels).toEqual(observabilityLabels);
  });

  it("clicking a submenu item navigates to /observability?tab=<key>", () => {
    renderNav();
    const trigger = screen
      .getAllByRole("button")
      .find((btn) => btn.textContent.trim() === "Observability");
    fireEvent.click(trigger);
    const redTeamItem = screen.getByRole("menuitem", { name: "Red Team" });
    fireEvent.click(redTeamItem);
    const probe = screen.getByTestId("location-probe");
    expect(probe.getAttribute("data-path")).toBe("/observability");
    expect(probe.getAttribute("data-search")).toBe("?tab=redteam");
  });

  it("highlights exactly the active child when rendered on a tab URL", () => {
    renderNav("/observability?tab=judge-runs");
    const trigger = screen
      .getAllByRole("button")
      .find((btn) => btn.textContent.trim() === "Observability");
    fireEvent.click(trigger);
    const items = screen.getAllByRole("menuitem");
    // MUI MenuItem marks selected state via the `Mui-selected` class — this
    // is what drives the visible highlight, and it is what `selected` prop
    // toggles.
    const selected = items.filter((i) =>
      i.classList.contains("Mui-selected")
    );
    expect(selected).toHaveLength(1);
    expect(selected[0].textContent.trim()).toBe("Judge Runs");
  });

  it("carries the iter-93 descriptions as tooltips on submenu items", () => {
    renderNav();
    const trigger = screen
      .getAllByRole("button")
      .find((btn) => btn.textContent.trim() === "Observability");
    fireEvent.click(trigger);
    const redTeamItem = screen.getByRole("menuitem", { name: "Red Team" });
    const redTeamDef = OBSERVABILITY_TABS.find((t) => t.key === "redteam");
    expect(redTeamItem.getAttribute("title")).toBe(redTeamDef.description);
  });
});
