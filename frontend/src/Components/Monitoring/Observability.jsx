import React, { useMemo, useEffect } from "react";
import { useSearchParams } from "react-router-dom";
import { Box, Tab, Tabs, Typography } from "@mui/material";
import MonitoringDashboard from "./MonitoringDashboard";
import JudgeDashboard from "./JudgeDashboard";
import RedTeamPanel from "./RedTeamPanel";
import DriftTab from "./DriftTab";

// ADR-028 Phase 3 iter 92 — collapsed the seven-tab observability shell
// down to four canonical tabs. The original shape (iter 85) declared
// `overview | alerts | drift | judge-runs | prompt-versions | redteam |
// policies`, but three pairs of tabs rendered the same underlying
// component with no per-tab filtering:
//   - overview / alerts / policies  → MonitoringDashboard
//     (the dashboard already surfaces the alert table AND the policy
//     editor inline, so the extra tabs were labels-only duplicates.)
//   - judge-runs / prompt-versions  → JudgeDashboard
//     (same component, no `?tab=` awareness inside.)
// Deprecated keys still work — they redirect client-side to the canonical
// tab so existing bookmarks and the App.jsx legacy-route redirects keep
// landing on the right screen.
//
// ADR-028 Phase 3 iter 93 — each tab now carries a one-sentence purpose
// string. The string surfaces both as a tab-label tooltip (for users who
// scan the strip) and as a subtitle under the active tab (for users who
// clicked through). Directly addresses the "scattered without specifying
// why" complaint by making each tab self-describing.
export const OBSERVABILITY_TABS = [
  {
    key: "overview",
    label: "Overview",
    Component: MonitoringDashboard,
    description:
      "Live evaluation health — per-metric scores, drift, alert history, and the policy editor for the selected evaluation.",
  },
  {
    key: "drift",
    label: "Drift",
    Component: DriftTab,
    description:
      "Score drift over time and regression watches — compare two evaluations and configure pass/fail rules against baselines.",
  },
  {
    key: "judge-runs",
    label: "Judge Runs",
    Component: JudgeDashboard,
    description:
      "LLM-as-judge scoring runs, faithfulness/hallucination rollups, prompt-version history, and rubric-driven trace batch evaluation.",
  },
  {
    key: "redteam",
    label: "Red Team",
    Component: RedTeamPanel,
    description:
      "Adversarial scans, schedules, governance rollups, and guardrail effectiveness across persisted red-team runs.",
  },
];

export const DEPRECATED_TAB_REDIRECTS = {
  alerts: "overview",
  policies: "overview",
  "prompt-versions": "judge-runs",
};

const TAB_KEYS = OBSERVABILITY_TABS.map((t) => t.key);
const DEFAULT_TAB = "overview";

export default function Observability() {
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get("tab");

  useEffect(() => {
    if (requested && DEPRECATED_TAB_REDIRECTS[requested]) {
      const next = new URLSearchParams(searchParams);
      next.set("tab", DEPRECATED_TAB_REDIRECTS[requested]);
      setSearchParams(next, { replace: true });
    }
  }, [requested, searchParams, setSearchParams]);

  const activeKey = TAB_KEYS.includes(requested)
    ? requested
    : DEPRECATED_TAB_REDIRECTS[requested] || DEFAULT_TAB;

  const activeDef = useMemo(
    () => OBSERVABILITY_TABS.find((t) => t.key === activeKey) || OBSERVABILITY_TABS[0],
    [activeKey]
  );
  const ActiveBody = activeDef.Component;

  // ADR-028 Phase 3 iter 96 — reflect the active tab in the browser title so
  // users with multiple SEAL windows / history entries can distinguish them
  // without clicking into each one. Restore the pre-mount title on unmount so
  // navigating away from /observability doesn't leave a stale title behind.
  useEffect(() => {
    const previous = document.title;
    document.title = `SEAL — Observability · ${activeDef.label}`;
    return () => {
      document.title = previous;
    };
  }, [activeDef.label]);

  const handleChange = (_event, newKey) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", newKey);
    setSearchParams(next, { replace: false });
  };

  return (
    <Box sx={{ width: "100%", pt: 1 }}>
      <Box sx={{ borderBottom: 1, borderColor: "divider" }}>
        <Tabs
          value={activeKey}
          onChange={handleChange}
          variant="scrollable"
          scrollButtons="auto"
          aria-label="Observability tabs"
        >
          {OBSERVABILITY_TABS.map((t) => (
            <Tab
              key={t.key}
              value={t.key}
              label={t.label}
              title={t.description}
            />
          ))}
        </Tabs>
      </Box>
      <Box sx={{ px: 1, pt: 1, pb: 2 }}>
        <Typography
          variant="body2"
          color="text.secondary"
          data-testid="observability-tab-subtitle"
        >
          {activeDef.description}
        </Typography>
      </Box>
      <Box>
        <ActiveBody />
      </Box>
    </Box>
  );
}
