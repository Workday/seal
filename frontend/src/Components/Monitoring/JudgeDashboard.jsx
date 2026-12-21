import React, { useState } from "react";
import { Box, Tabs, Tab } from "@mui/material";
import MonthlyTrajectoryTab from "./MonthlyTrajectoryTab";
import JudgeRunsTab from "./JudgeRunsTab";

export default function JudgeDashboard() {
  const [topTab, setTopTab] = useState("runs");

  return (
    <Box sx={{ p: 0 }}>
      <Tabs
        value={topTab}
        onChange={(_, v) => setTopTab(v)}
        sx={{ borderBottom: 1, borderColor: "divider", mb: 0, px: 3, pt: 1 }}
      >
        <Tab value="runs" label="Runs" />
        <Tab value="trajectory" label="Monthly Trajectory" />
      </Tabs>
      {topTab === "trajectory" && <MonthlyTrajectoryTab />}
      {topTab === "runs" && <JudgeRunsTab />}
    </Box>
  );
}
