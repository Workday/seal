import React, { useEffect, useRef, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import { useSearchParams } from "react-router-dom";
import { Box, Tabs, Tab, Alert } from "@mui/material";
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import {
  fetchBaselines,
  captureBaseline,
  deleteBaseline,
  runRegression,
  fetchRegressionRuns,
  fetchComparison,
  clearComparison,
  fetchAgentDefinitions,
  fetchDialogRuns,
  runDialogSimulation,
  deleteAgentDefinition,
  fetchScenarios,
  deleteScenario,
  fetchPreferenceSessions,
  captureBaselineFromDialogRun,
} from "../../Redux/Slice/SimulationSlice";
import { fetchEvalutionSuiteList } from "../../Redux/Slice/EvalStudioSlice";
import ErrorBoundary from "../Common/ErrorBoundary";
import ScenariosTabContent from "./ScenariosTabContent";
import BaselinesTab from "./BaselinesTab";
import DriftChecksTab from "./DriftChecksTab";
import DialogSimulationTab from "./DialogSimulationTab";
import PreferencePairsPanel from "./PreferencePairsPanel";
import {
  CaptureBaselineDialog,
  DialogRunDetailsDialog,
  DriftAnalysisDialog,
  TraceViewerDialog,
} from "./SimulationDashboardDialogs";

function TabPanel({ children, value, index }) {
  return value === index ? <Box sx={{ pt: 2 }}>{children}</Box> : null;
}

const EMPTY_CAPTURE_FORM = {
  suite_id: "",
  run_id: "",
  model_version: "",
  description: "",
};

export default function SimulationDashboard() {
  const dispatch = useDispatch();
  const {
    baselines,
    runs,
    comparison,
    dialogRuns,
    activeDialogRun,
    agentDefinitions,
    scenarios = [],
    loading,
    error,
  } = useSelector((state) => state.simulation);
  const suiteList = useSelector((state) => state.evaluation?.evaluationSuiteList ?? []);

  // iter-fix: sub-tab index lifted into the URL (?subtab=) so a hard
  // refresh stays on whichever Simulation sub-tab (e.g. Dialog Simulation)
  // the user was on, instead of always resetting to Scenarios (tab 0) —
  // "subtab" (not "tab") to avoid colliding with EvalStudio's own ?tab=
  // outer-tab param on the same URL.
  const [searchParams, setSearchParams] = useSearchParams();
  const [tabIndex, setTabIndexState] = useState(() => {
    const t = parseInt(searchParams.get("subtab"), 10);
    return Number.isFinite(t) && t >= 0 && t <= 4 ? t : 0;
  });
  const setTabIndex = (newIndex) => {
    setTabIndexState(newIndex);
    const params = new URLSearchParams(searchParams);
    params.set("subtab", String(newIndex));
    setSearchParams(params, { replace: true });
  };
  const [captureOpen, setCaptureOpen] = useState(false);
  const [captureSource, setCaptureSource] = useState("suite");
  const [captureForm, setCaptureForm] = useState(EMPTY_CAPTURE_FORM);
  const [compareOpen, setCompareOpen] = useState(false);
  const [editedThresholds, setEditedThresholds] = useState({});

  const [showAgentForm, setShowAgentForm] = useState(false);
  const [simForm, setSimForm] = useState({
    agent_definition_id: "",
    mode: "replica",
    num_samples: 10,
    difficulty: [5, 10],
    cost_limit: 5,
  });
  const [selectedDialogRun, setSelectedDialogRun] = useState(null);
  const [selectedTrace, setSelectedTrace] = useState(null);

  const hasFetched = useRef(false);

  useEffect(() => {
    if (hasFetched.current) return;
    hasFetched.current = true;
    dispatch(fetchBaselines());
    dispatch(fetchRegressionRuns({}));
    dispatch(fetchAgentDefinitions());
    dispatch(fetchDialogRuns());
    dispatch(fetchScenarios());
    dispatch(fetchPreferenceSessions());
    dispatch(fetchEvalutionSuiteList());
  }, [dispatch]);

  const handleRunDialogSim = () => {
    if (!simForm.agent_definition_id) return;
    dispatch(
      runDialogSimulation({
        agent_definition_id: simForm.agent_definition_id,
        mode: simForm.mode,
        num_samples: simForm.num_samples,
        min_difficulty: simForm.difficulty[0],
        max_difficulty: simForm.difficulty[1],
        cost_limit: simForm.cost_limit,
      })
    ).then((res) => {
      if (res.error) return;
      // POST /simulation/dialog/run only returns {status, task_id} — the
      // actual run doc (agent_name, status, ...) is inserted into Mongo by
      // the background task a moment later. Re-fetch shortly after so the
      // new "running" row appears without waiting for a manual refresh; the
      // poll effect below then takes over until it reaches a terminal state.
      setTimeout(() => dispatch(fetchDialogRuns()), 800);
    });
  };

  // Poll the dialog runs list while any run is still "running", so
  // completion (or a run started elsewhere/before a refresh) shows up
  // without the user having to manually reload the page.
  const dialogPollRef = useRef(null);
  useEffect(() => {
    const anyRunning = dialogRuns?.some((r) => r.status === "running");
    if (anyRunning && !dialogPollRef.current) {
      dialogPollRef.current = setInterval(() => {
        dispatch(fetchDialogRuns());
      }, 5000);
    } else if (!anyRunning && dialogPollRef.current) {
      clearInterval(dialogPollRef.current);
      dialogPollRef.current = null;
    }
    return () => {
      if (dialogPollRef.current) {
        clearInterval(dialogPollRef.current);
        dialogPollRef.current = null;
      }
    };
  }, [dialogRuns, dispatch]);

  const handleCapture = () => {
    const action =
      captureSource === "dialog_run"
        ? captureBaselineFromDialogRun({
            run_id: captureForm.run_id,
            model_version: captureForm.model_version,
            description: captureForm.description,
          })
        : captureBaseline(captureForm);
    dispatch(action).then((res) => {
      if (!res.error) {
        setCaptureOpen(false);
        setCaptureForm(EMPTY_CAPTURE_FORM);
        setCaptureSource("suite");
      }
    });
  };

  // Re-fetch regression runs up to 3 more times, 1s apart, so a run that
  // finishes shortly after starting shows up without a manual refresh.
  const pollRegressionRuns = (attempt = 0) => {
    dispatch(fetchRegressionRuns({})).then(() => {
      if (attempt < 3) {
        setTimeout(() => pollRegressionRuns(attempt + 1), 1000);
      }
    });
  };

  const handleRunRegression = (baselineId) => {
    dispatch(runRegression({ baseline_id: baselineId })).then((res) => {
      if (res.error) return;
      setTabIndex(2);
      pollRegressionRuns();
    });
  };

  const handleCompare = (baselineId, runId) => {
    dispatch(fetchComparison({ baselineId, runId }));
    setCompareOpen(true);
  };

  const handleCloseDriftDialog = () => {
    setCompareOpen(false);
    dispatch(clearComparison());
  };

  const scenariosTabLabel = scenarios.length ? `Scenarios (${scenarios.length})` : "Scenarios";

  return (
    <Box sx={{ pt: 1 }}>
      <Alert
        severity="info"
        icon={<InfoOutlinedIcon fontSize="small" />}
        sx={{ mb: 2, "& .MuiAlert-message": { fontSize: "0.85rem" } }}
      >
        <strong>How Simulation Works:</strong> Capture a snapshot of your model&apos;s current
        behavior as a &quot;preferred baseline.&quot; When you update models or configurations,
        run a drift check to detect if responses have shifted from your preferred behavior. Metrics
        that degrade beyond your threshold are flagged.
      </Alert>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {typeof error === "string" ? error : JSON.stringify(error)}
        </Alert>
      )}

      <Tabs value={tabIndex} onChange={(_, v) => setTabIndex(v)} sx={{ mb: 1 }}>
        <Tab label={scenariosTabLabel} />
        <Tab label="Preferred Baselines" />
        <Tab label="Drift Checks" />
        <Tab label="Dialog Simulation" />
        <Tab label="Preference Pairs" />
      </Tabs>

      <TabPanel value={tabIndex} index={0}>
        <ErrorBoundary label="Scenarios tab failed to render">
          <ScenariosTabContent
            scenarios={scenarios}
            agentDefinitions={agentDefinitions}
            onDelete={(id) => dispatch(deleteScenario(id))}
          />
        </ErrorBoundary>
      </TabPanel>

      <TabPanel value={tabIndex} index={1}>
        <ErrorBoundary label="Preferred Baselines tab failed to render">
          <BaselinesTab
            baselines={baselines}
            onCaptureOpen={() => setCaptureOpen(true)}
            onRunRegression={handleRunRegression}
            onCompare={(baselineId) => handleCompare(baselineId)}
            onDelete={(id) => dispatch(deleteBaseline(id))}
          />
        </ErrorBoundary>
      </TabPanel>

      <TabPanel value={tabIndex} index={2}>
        <ErrorBoundary label="Drift Checks tab failed to render">
          <DriftChecksTab runs={runs} onCompare={handleCompare} />
        </ErrorBoundary>
      </TabPanel>

      <TabPanel value={tabIndex} index={3}>
        <ErrorBoundary label="Dialog Simulation tab failed to render">
          <DialogSimulationTab
            showAgentForm={showAgentForm}
            onAgentFormBack={() => {
              setShowAgentForm(false);
              dispatch(fetchAgentDefinitions());
            }}
            simForm={simForm}
            setSimForm={setSimForm}
            agentDefinitions={agentDefinitions}
            onNewAgent={() => setShowAgentForm(true)}
            onRun={handleRunDialogSim}
            loading={loading}
            activeDialogRun={activeDialogRun}
            dialogRuns={dialogRuns}
            scenarios={scenarios}
            onSelectRun={setSelectedDialogRun}
            onDeleteAgent={(id) => dispatch(deleteAgentDefinition(id))}
            onDeleteScenario={(id) => dispatch(deleteScenario(id))}
          />
        </ErrorBoundary>
      </TabPanel>

      <TabPanel value={tabIndex} index={4}>
        <ErrorBoundary label="Preference Pairs tab failed to render">
          <PreferencePairsPanel />
        </ErrorBoundary>
      </TabPanel>

      <DialogRunDetailsDialog
        run={selectedDialogRun}
        onClose={() => setSelectedDialogRun(null)}
        onOpenTrace={setSelectedTrace}
      />

      <TraceViewerDialog traceData={selectedTrace} onClose={() => setSelectedTrace(null)} />

      <CaptureBaselineDialog
        open={captureOpen}
        onClose={() => setCaptureOpen(false)}
        captureSource={captureSource}
        setCaptureSource={setCaptureSource}
        captureForm={captureForm}
        setCaptureForm={setCaptureForm}
        suiteList={suiteList}
        dialogRuns={dialogRuns}
        onCapture={handleCapture}
      />

      <DriftAnalysisDialog
        open={compareOpen}
        loading={loading}
        comparison={comparison}
        editedThresholds={editedThresholds}
        setEditedThresholds={setEditedThresholds}
        onClose={handleCloseDriftDialog}
      />
    </Box>
  );
}
