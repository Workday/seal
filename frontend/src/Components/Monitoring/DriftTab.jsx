import React from "react";
import { Box } from "@mui/material";
import MonitoringDashboard from "./MonitoringDashboard";
import RegressionWatches from "./RegressionWatches";

// ADR-028 Phase 1: the Drift tab composes the existing monitoring dashboard
// with the previously un-surfaced Regression Watches sub-section.
export default function DriftTab() {
  return (
    <Box data-testid="drift-tab-body">
      <MonitoringDashboard />
      <RegressionWatches />
    </Box>
  );
}
