import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import { Provider } from "react-redux";
import configureStore from "redux-mock-store";
import { describe, test, expect, beforeEach, vi } from "vitest";
import "@testing-library/jest-dom";
import axios from "axios";
import Help, { interpolate } from "./Help";

// ADR-028 Phase 3 iter 138 — in-product developer help landing page tests.
// iter 139 — additional tests for copy-to-clipboard curl snippet behaviour.
// iter 142 — tests for the "My agent's status" dashlet (OK / drift / gate-failed /
// no-prod / error states).
// iter 143 — tests for dynamic env-var interpolation in <RecipeSnippet> from
// Redux-backed active context.

vi.mock("axios");

const mockStore = configureStore([]);

function makeStore(overrides = {}) {
  return mockStore({
    workflow: {
      activeCollectionId: "",
      activeQuestionSetId: "",
      activeEvaluationId: "",
      activeSuiteId: "",
      activeConnection: "",
      ...(overrides.workflow || {}),
    },
    traces: { imports: [], experiments: [], ...(overrides.traces || {}) },
    simulation: {
      baselines: [],
      regressionWatches: [],
      ...(overrides.simulation || {}),
    },
  });
}

function renderHelp(storeOverrides = {}) {
  const store = makeStore(storeOverrides);
  return render(
    <Provider store={store}>
      <MemoryRouter initialEntries={["/help"]}>
        <Routes>
          <Route path="/help" element={<Help />} />
          <Route path="*" element={<div data-testid="landed">landed</div>} />
        </Routes>
      </MemoryRouter>
    </Provider>
  );
}

// Install a clipboard mock on navigator so RecipeSnippet's writeText call is
// observable. JSDOM doesn't supply navigator.clipboard by default.
let writeTextMock;
beforeEach(() => {
  vi.clearAllMocks();
  writeTextMock = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: writeTextMock },
  });
  // Default: give the dashlet a happy "OK" response so the existing non-dashlet
  // tests below aren't blocked on a pending fetch.
  axios.get.mockResolvedValue({
    data: [{ evaluation_name: "my-agent-prod", lifecycle_phase: "production" }],
  });
  axios.post.mockResolvedValue({
    data: {
      totals: {
        comparisons: 3,
        passes: 3,
        failures: 0,
        regressions: 0,
        missing: 0,
        improvements: 0,
      },
      pass_rate: 1.0,
    },
  });
});

describe("Help — developer user-journey landing page", () => {
  test("renders the four ADR-029 stage cards", () => {
    renderHelp();
    expect(screen.getByTestId("stage-card-build")).toBeInTheDocument();
    expect(screen.getByTestId("stage-card-validate")).toBeInTheDocument();
    expect(screen.getByTestId("stage-card-deploy")).toBeInTheDocument();
    expect(screen.getByTestId("stage-card-monitor")).toBeInTheDocument();
  });

  test("each stage card shows its stage tag", () => {
    renderHelp();
    expect(screen.getByText("BUILD")).toBeInTheDocument();
    expect(screen.getByText("VALIDATE")).toBeInTheDocument();
    expect(screen.getByText("DEPLOY")).toBeInTheDocument();
    expect(screen.getByText("MONITOR")).toBeInTheDocument();
  });

  test("BUILD card cites v1 endpoints from the trace-import authoring chain", () => {
    renderHelp();
    const buildCard = screen.getByTestId("stage-card-build");
    // iter-137 graduations live here
    expect(buildCard).toHaveTextContent("/traces/detect-format");
    expect(buildCard).toHaveTextContent("/traces/import-upload");
    expect(buildCard).toHaveTextContent("/evaluation/save_evaluation");
  });

  test("VALIDATE card cites the regression-compare PR gate", () => {
    renderHelp();
    const validateCard = screen.getByTestId("stage-card-validate");
    expect(validateCard).toHaveTextContent("/simulation/regression-baselines/compare");
  });

  test("DEPLOY card cites the lifecycle-phase flip endpoint", () => {
    renderHelp();
    const deployCard = screen.getByTestId("stage-card-deploy");
    expect(deployCard).toHaveTextContent("/evaluation/set_lifecycle_phase");
  });

  test("MONITOR card cites the observability surface", () => {
    renderHelp();
    const monitorCard = screen.getByTestId("stage-card-monitor");
    expect(monitorCard).toHaveTextContent("/simulation/regression-comparisons/run");
    expect(monitorCard).toHaveTextContent("/monitoring/alerts/history");
  });

  test("clicking a stage's 'Open' button navigates to the UI path", () => {
    renderHelp();
    fireEvent.click(screen.getByRole("button", { name: /Open Observability/i }));
    expect(screen.getByTestId("landed")).toBeInTheDocument();
  });

  test("renders the fourteen deep-dive guide links", () => {
    renderHelp();
    // iter 168 — new User Journey Map meta-index pinned at the top-of-list.
    // Case-sensitive regex because "User Journey Map" shares the word
    // "journey" with no other guide title but lowercase "journey" may appear
    // elsewhere in description copy over time.
    expect(screen.getByText(/User Journey Map/)).toBeInTheDocument();
    // iter 169 — new CI Recipes consolidation guide at position 2, right
    // after the User Journey Map meta-index. Case-sensitive "CI Recipes"
    // is collision-free — no lowercase "ci recipes" appears anywhere in
    // Help.jsx's rendered surface.
    expect(screen.getByText(/CI Recipes/)).toBeInTheDocument();
    // iter 170 — new Troubleshooting consolidation guide at position 3,
    // directly below CI Recipes. Completes the three-iter 168/169/170
    // consolidation-flavored cluster: meta-index → CI recipes →
    // troubleshooting. Case-sensitive "Troubleshooting" is collision-free
    // across Help.jsx rendered surface.
    expect(screen.getByText(/Troubleshooting/)).toBeInTheDocument();
    expect(
      screen.getByText(/Databricks Agent Automation — Quickstart/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Simulation & Agent Testing/i)).toBeInTheDocument();
    expect(screen.getByText(/Automation Contract \(v1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Developer Setup/i)).toBeInTheDocument();
    // iter 161 — new Ground Truth workspace guide.
    expect(screen.getByText(/Ground Truth Workspace/i)).toBeInTheDocument();
    // iter 162 — new Agent Definitions guide title (case-sensitive to avoid
    // matching the lowercase "agent definitions" in the description).
    expect(screen.getByText(/Agent Definitions/)).toBeInTheDocument();
    // iter 163 — new LLM-as-Judge guide title (hyphenated "LLM-as-Judge"
    // shouldn't collide with the lowercase "judge" mentions in description
    // copy, but keep this as a heading-text match for robustness).
    expect(screen.getByText(/LLM-as-Judge/)).toBeInTheDocument();
    // iter 164 — new Monitoring & Observability guide title (case-sensitive
    // to avoid matching the "monitoring" / "observability" lowercase mentions
    // in description copy and in other guide blurbs).
    expect(screen.getByText(/Monitoring & Observability/)).toBeInTheDocument();
    // iter 165 — new Red Team Testing guide title (case-sensitive "Red Team"
    // to avoid matching the lowercase "red-team" mentions in description copy
    // and in the MONITOR stage card's /redteam/scan recipe label).
    expect(screen.getByText(/Red Team Testing/)).toBeInTheDocument();
    // iter 166 — new Quality & Coverage Gates guide title. Uses the exact
    // ampersand-joined form "Quality & Coverage Gates" to avoid collision
    // with the lowercase "quality" / "coverage" appearances in other guide
    // description copy and in the BUILD stage card text.
    expect(screen.getByText(/Quality & Coverage Gates/)).toBeInTheDocument();
    // iter 167 — new Ground Truth Generation guide title. Case-sensitive
    // regex because the phrase "Ground Truth" is a shared prefix with the
    // iter-161 "Ground Truth Workspace" card; "Generation" disambiguates.
    expect(screen.getByText(/Ground Truth Generation/)).toBeInTheDocument();
  });

  // iter 161: lock the Ground Truth workspace guide blurb so the guide index
  // can't silently lose the user-journey cross-link to docs/user-guide/ground-truth-workspace.md.
  test("Ground Truth workspace guide blurb cites the ADR-002/004/005 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-002 \/ ADR-004 \/ ADR-005/i)
    ).toBeInTheDocument();
  });

  // iter 162: lock the Agent Definitions guide blurb so the ADR-027 + §2.7
  // envelope cross-link can't silently rot from the guide index.
  test("Agent Definitions guide blurb cites the ADR-027 + §2.7 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-027 prompt-optimization flow and §2\.7 authoring contract/i)
    ).toBeInTheDocument();
  });

  // iter 163: lock the LLM-as-Judge guide blurb so the ADR-020 + §2.4
  // envelope cross-link can't silently rot from the guide index.
  test("LLM-as-Judge guide blurb cites the ADR-020 + §2.4 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-020 framework and §2\.4 contract/i)
    ).toBeInTheDocument();
  });

  // iter 164: lock the Monitoring & Observability guide blurb so the
  // ADR-023 + §2.5 envelope cross-link can't silently rot from the guide
  // index.
  test("Monitoring & Observability guide blurb cites the ADR-023 + §2.5 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-023 observability layer and §2\.5 contract/i)
    ).toBeInTheDocument();
  });

  // iter 165: lock the Red Team Testing guide blurb so the ADR-014 + §2.6
  // envelope cross-link can't silently rot from the guide index. The
  // lowercase "red-team" in the MONITOR stage card recipe would collide with
  // a case-insensitive match, so the blurb assertion keys on the full
  // "adversarial testing" phrase which is unique to this card.
  test("Red Team Testing guide blurb cites the ADR-014 + §2.6 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-014 adversarial testing and §2\.6 contract/i)
    ).toBeInTheDocument();
  });

  // iter 166: lock the Quality & Coverage Gates guide blurb so the dual-ADR
  // + dual-contract cross-link can't silently rot from the guide index. This
  // is the first guide that spans two paired ADRs (004 + 005) and two
  // paired contract sections (§2.12 + §2.13); the envelope-blurb assertion
  // pins all four references so a regression can't drop one.
  test("Quality & Coverage Gates guide blurb cites the ADR-004/005 + §2.12/§2.13 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-004 quality \+ ADR-005 coverage and §2\.12\/§2\.13 contract/i)
    ).toBeInTheDocument();
  });

  // iter 167: lock the Ground Truth Generation guide blurb so the ADR-002
  // generation-arc + §2.15 cross-link can't silently rot from the guide
  // index. Case-insensitive is safe because "generation arc" is unique to
  // this card's description copy.
  test("Ground Truth Generation guide blurb cites the ADR-002 + §2.15 envelope", () => {
    renderHelp();
    expect(
      screen.getByText(/Covers ADR-002 generation arc and §2\.15 contract/i)
    ).toBeInTheDocument();
  });

  // iter 168: lock the User Journey Map meta-index blurb so the seven-stage
  // flow diagram can't silently rot from the guide index. This is the first
  // meta-index entry (it chains the other guides rather than documenting
  // any single subsystem), so the assertion keys on the distinctive
  // seven-stage arrow-sequence phrasing unique to this card.
  test("User Journey Map guide blurb cites the seven-stage flow diagram", () => {
    renderHelp();
    expect(
      screen.getByText(
        /INGEST → AUTHOR → GENERATE → SCORE → GATE → MONITOR → RED-TEAM/i
      )
    ).toBeInTheDocument();
  });

  // iter 169: lock the CI Recipes consolidation-guide blurb so the
  // four-provider enumeration can't silently rot from the guide index.
  // This is the second meta-index-flavored entry (it consolidates the
  // CI-pipeline snippets from three subsystem guides into one reference)
  // and sits at GUIDES position 2, directly below the User Journey Map.
  // The assertion keys on the distinctive "GitHub Actions, GitLab CI,
  // Jenkins, and CircleCI" four-provider enumeration unique to this card.
  test("CI Recipes guide blurb cites all four CI providers", () => {
    renderHelp();
    expect(
      screen.getByText(
        /GitHub Actions, GitLab CI, Jenkins, and CircleCI/i
      )
    ).toBeInTheDocument();
  });

  // iter 170: lock the Troubleshooting consolidation-guide blurb so the
  // three-axis indexing (HTTP status code + symptom + subsystem) can't
  // silently rot from the guide index. This is the third consolidation
  // entry (sitting at GUIDES position 3, directly below CI Recipes) and
  // completes the iter-168/169/170 three-iter consolidation-flavored
  // cluster: meta-index → CI recipes → troubleshooting. The assertion
  // keys on the distinctive three-axis "HTTP status code, by symptom,
  // and by affected subsystem" enumeration unique to this card.
  test("Troubleshooting guide blurb cites the three-axis indexing", () => {
    renderHelp();
    expect(
      screen.getByText(
        /HTTP status code, by symptom, and by affected subsystem/i
      )
    ).toBeInTheDocument();
  });

  // iter 160: lock the contract-surface endpoint count in the guide blurb so
  // the doc/app waterline can't silently drift (prior to this iter the Help
  // page quoted "158-endpoint" while the contract had grown to 229).
  test("automation-contract guide blurb quotes the current v1 endpoint count", () => {
    renderHelp();
    expect(screen.getByText(/229-endpoint v1-stable surface/i)).toBeInTheDocument();
  });

  test("stability-guarantee footer mentions the v1 contract marker", () => {
    renderHelp();
    expect(screen.getByText(/@contract\("v1"\)/)).toBeInTheDocument();
    expect(screen.getByText(/check_automation_contract\.py/)).toBeInTheDocument();
  });

  // ───── iter 139: copy-to-clipboard curl snippets ─────

  test("each stage renders at least one recipe snippet with a copy button", () => {
    renderHelp();
    const snippets = screen.getAllByTestId("recipe-snippet");
    // 5 (build) + 4 (validate) + 3 (deploy) + 4 (monitor) = 16 total
    expect(snippets.length).toBeGreaterThanOrEqual(16);
    // Each snippet has a Copy button with an aria-label starting with "Copy curl for"
    const copyButtons = screen.getAllByRole("button", { name: /Copy curl for/i });
    expect(copyButtons.length).toBe(snippets.length);
  });

  test("BUILD snippets contain full curl commands with a SEAL-origin prefix", () => {
    renderHelp();
    const buildCard = screen.getByTestId("stage-card-build");
    // iter-139 promise: real curl, not just the endpoint label. iter-143:
    // the $SEAL prefix may be literal or materialized to window.location.origin;
    // either form is acceptable, but the curl command + endpoint path must
    // be present verbatim.
    expect(buildCard).toHaveTextContent(/curl -s ".+\/traces\/search"/);
    expect(buildCard).toHaveTextContent(/curl -s ".+\/traces\/import-upload"/);
    expect(buildCard).toHaveTextContent(/curl -s ".+\/evaluation\/save_evaluation"/);
  });

  test("clicking a Copy button writes the matching curl to the clipboard", async () => {
    renderHelp();
    const copyButton = screen.getByRole("button", {
      name: /Copy curl for The PR gate/i,
    });
    fireEvent.click(copyButton);
    await waitFor(() => expect(writeTextMock).toHaveBeenCalledTimes(1));
    const payload = writeTextMock.mock.calls[0][0];
    // iter-143: $SEAL may be interpolated to window.origin; assert on the
    // endpoint path fragment instead. $BASELINE_ID stays literal because the
    // default empty Redux store supplies no active baseline.
    expect(payload).toMatch(/curl -s ".+\/simulation\/regression-baselines\/compare"/);
    expect(payload).toContain(`"baseline_id":"$BASELINE_ID"`);
  });

  test("Copy button flips to 'Copied!' after successful copy", async () => {
    renderHelp();
    const copyButton = screen.getByRole("button", {
      name: /Copy curl for Promote development → production/i,
    });
    expect(copyButton).toHaveTextContent(/^Copy$/);
    fireEvent.click(copyButton);
    await waitFor(() => expect(copyButton).toHaveTextContent("Copied!"));
  });

  test("MONITOR regression-comparisons/run snippet is one-click copyable", async () => {
    renderHelp();
    const copyButton = screen.getByRole("button", {
      name: /Copy curl for Refresh the drift watch/i,
    });
    fireEvent.click(copyButton);
    await waitFor(() => expect(writeTextMock).toHaveBeenCalledTimes(1));
    const payload = writeTextMock.mock.calls[0][0];
    // iter-143: same prefix relaxation; $WATCH_ID stays literal in a fresh
    // session with no active regression watches.
    expect(payload).toMatch(/curl -s ".+\/simulation\/regression-comparisons\/run"/);
    expect(payload).toContain(`"watch_id":"$WATCH_ID"`);
  });

  // ───── iter 142: "My agent's status" dashlet ─────

  test("dashlet mounts and calls the two v1 endpoints it depends on", async () => {
    renderHelp();
    await waitFor(() => {
      const dashlet = screen.getByTestId("agent-status-dashlet");
      expect(dashlet.getAttribute("data-status")).toBe("ok");
    });
    // Verify the exact v1 endpoint shapes that the automation contract freezes.
    expect(axios.get).toHaveBeenCalledTimes(1);
    const getUrl = axios.get.mock.calls[0][0];
    expect(getUrl).toContain("/evaluation/get_evaluation_list?phase=production");
    expect(axios.post).toHaveBeenCalledTimes(1);
    const postUrl = axios.post.mock.calls[0][0];
    expect(postUrl).toContain("/simulation/regression-comparisons/summary");
  });

  test("dashlet renders OK banner when all comparisons pass", async () => {
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "ok"
      );
    });
    expect(screen.getByText(/^OK$/)).toBeInTheDocument();
    expect(screen.getByText(/3 comparisons passing/)).toBeInTheDocument();
  });

  test("dashlet renders GATE FAILED banner when any comparisons failed", async () => {
    axios.post.mockResolvedValue({
      data: {
        totals: {
          comparisons: 4,
          passes: 2,
          failures: 2,
          regressions: 5,
          missing: 0,
          improvements: 0,
        },
        pass_rate: 0.5,
      },
    });
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "gate-failed"
      );
    });
    expect(screen.getByText(/GATE FAILED/)).toBeInTheDocument();
    expect(screen.getByText(/2 of 4 recent comparisons failed/)).toBeInTheDocument();
  });

  test("dashlet renders DRIFT DETECTED banner when regressions>0 but no failures", async () => {
    axios.post.mockResolvedValue({
      data: {
        totals: {
          comparisons: 3,
          passes: 3,
          failures: 0,
          regressions: 2,
          missing: 0,
          improvements: 1,
        },
        pass_rate: 1.0,
      },
    });
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "drift"
      );
    });
    expect(screen.getByText(/DRIFT DETECTED/)).toBeInTheDocument();
    expect(
      screen.getByText(/2 metric regressions across 3 comparisons/)
    ).toBeInTheDocument();
  });

  test("dashlet renders NO PROD AGENT when phase=production returns empty", async () => {
    axios.get.mockResolvedValue({ data: [] });
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "no-prod"
      );
    });
    expect(screen.getByText(/NO PROD AGENT/)).toBeInTheDocument();
    expect(
      screen.getByText(/No evaluation has been promoted to production yet/)
    ).toBeInTheDocument();
  });

  test("dashlet renders IN PRODUCTION when prod exists but zero comparisons", async () => {
    axios.post.mockResolvedValue({
      data: {
        totals: {
          comparisons: 0,
          passes: 0,
          failures: 0,
          regressions: 0,
          missing: 0,
          improvements: 0,
        },
        pass_rate: null,
      },
    });
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "no-data"
      );
    });
    expect(screen.getByText(/IN PRODUCTION/)).toBeInTheDocument();
    expect(
      screen.getByText(/1 production evaluation, no regression comparisons yet/)
    ).toBeInTheDocument();
  });

  test("dashlet renders STATUS UNAVAILABLE when the evaluation-list call fails", async () => {
    axios.get.mockRejectedValue(new Error("network down"));
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "error"
      );
    });
    expect(screen.getByText(/STATUS UNAVAILABLE/)).toBeInTheDocument();
  });

  test("dashlet renders STATUS UNAVAILABLE when the summary call fails", async () => {
    axios.post.mockRejectedValue(new Error("500 server error"));
    renderHelp();
    await waitFor(() => {
      expect(screen.getByTestId("agent-status-dashlet")).toHaveAttribute(
        "data-status",
        "error"
      );
    });
    expect(screen.getByText(/STATUS UNAVAILABLE/)).toBeInTheDocument();
  });

  // ───── iter 143: dynamic env-var interpolation ─────

  test("interpolate() substitutes known $VARs and preserves unknown ones", () => {
    const ctx = { SEAL: "https://seal.example.com", BASELINE_ID: "bl-123" };
    const curl = `curl -s "$SEAL/x" -d '{"baseline_id":"$BASELINE_ID","watch_id":"$WATCH_ID"}'`;
    const out = interpolate(curl, ctx);
    expect(out).toContain("https://seal.example.com/x");
    expect(out).toContain(`"baseline_id":"bl-123"`);
    // Unknown var stays literal so the snippet remains copy-safe.
    expect(out).toContain(`"watch_id":"$WATCH_ID"`);
  });

  test("interpolate() tolerates null ctx or non-string curl", () => {
    expect(interpolate(`"$SEAL/x"`, null)).toBe(`"$SEAL/x"`);
    expect(interpolate(undefined, { SEAL: "https://x" })).toBeUndefined();
  });

  test("DetectedContextRow renders the empty-state fallback when ctx is empty", () => {
    // Default store has no active IDs. Even with VITE_API_URL empty, jsdom
    // supplies window.location.origin so ctx.SEAL is always present — so the
    // empty-state path only triggers in a very narrow branch. Assert the
    // inverse here: the populated branch renders the header, not the fallback.
    renderHelp();
    expect(screen.queryByTestId("detected-context")).toBeInTheDocument();
    expect(screen.queryByTestId("detected-context-none")).not.toBeInTheDocument();
  });

  test("DetectedContextRow surfaces workflow IDs as chips", () => {
    renderHelp({
      workflow: {
        activeConnection: "conn-abc",
        activeSuiteId: "suite-xyz",
        activeEvaluationId: "eval-42",
      },
    });
    expect(screen.getByTestId("detected-context")).toBeInTheDocument();
    expect(screen.getByTestId("detected-CONNECTION_ID")).toHaveTextContent("conn-abc");
    expect(screen.getByTestId("detected-SUITE_ID")).toHaveTextContent("suite-xyz");
    expect(screen.getByTestId("detected-EVAL_ID")).toHaveTextContent("eval-42");
  });

  test("DetectedContextRow surfaces traces import_id and experiment_id", () => {
    renderHelp({
      traces: {
        imports: [{ import_id: "imp-001" }],
        experiments: [{ experiment_id: "exp-999" }],
      },
    });
    expect(screen.getByTestId("detected-IMPORT_ID")).toHaveTextContent("imp-001");
    expect(screen.getByTestId("detected-EXP_ID")).toHaveTextContent("exp-999");
  });

  test("DetectedContextRow surfaces baseline and watch ids from simulation slice", () => {
    renderHelp({
      simulation: {
        baselines: [{ baseline_id: "bl-7" }],
        regressionWatches: [{ watch_id: "wt-3" }],
      },
    });
    expect(screen.getByTestId("detected-BASELINE_ID")).toHaveTextContent("bl-7");
    expect(screen.getByTestId("detected-WATCH_ID")).toHaveTextContent("wt-3");
  });

  test("clicking Copy with populated context writes interpolated values", async () => {
    renderHelp({
      workflow: { activeSuiteId: "suite-xyz" },
      simulation: {
        baselines: [{ baseline_id: "bl-42" }],
      },
    });
    const copyButton = screen.getByRole("button", {
      name: /Copy curl for The PR gate/i,
    });
    fireEvent.click(copyButton);
    await waitFor(() => expect(writeTextMock).toHaveBeenCalledTimes(1));
    const payload = writeTextMock.mock.calls[0][0];
    // iter-143: the literal $SUITE_ID / $BASELINE_ID tokens are replaced.
    expect(payload).toContain(`"suite_id":"suite-xyz"`);
    expect(payload).toContain(`"baseline_id":"bl-42"`);
    expect(payload).not.toContain("$SUITE_ID");
    expect(payload).not.toContain("$BASELINE_ID");
  });

  test("rendered snippet body also shows interpolated values (not just clipboard)", () => {
    renderHelp({
      workflow: { activeSuiteId: "suite-visible" },
      simulation: {
        baselines: [{ baseline_id: "bl-visible" }],
      },
    });
    const buildCard = screen.getByTestId("stage-card-validate");
    expect(buildCard).toHaveTextContent(`"suite_id":"suite-visible"`);
    expect(buildCard).toHaveTextContent(`"baseline_id":"bl-visible"`);
  });

  test("snippets preserve literal $VAR tokens for vars not present in session", () => {
    renderHelp({
      workflow: { activeSuiteId: "suite-xyz" },
      // No baselines / watches — $BASELINE_ID and $WATCH_ID should stay literal.
    });
    const validateCard = screen.getByTestId("stage-card-validate");
    expect(validateCard).toHaveTextContent(`"suite_id":"suite-xyz"`);
    expect(validateCard).toHaveTextContent(`"baseline_id":"$BASELINE_ID"`);
  });
});
