import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// --- Baselines ---

export const fetchBaselines = createAsyncThunk(
  "simulation/fetchBaselines",
  async (suiteId, { rejectWithValue }) => {
    try {
      const url = suiteId
        ? `${API_URL}/simulation/regression/baselines?suite_id=${suiteId}`
        : `${API_URL}/simulation/regression/baselines`;
      const response = await axios.get(url);
      return response.data?.baselines ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const captureBaseline = createAsyncThunk(
  "simulation/captureBaseline",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression/capture_baseline`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteBaseline = createAsyncThunk(
  "simulation/deleteBaseline",
  async (baselineId, { rejectWithValue }) => {
    try {
      await axios.delete(
        `${API_URL}/simulation/regression/baseline/${baselineId}`
      );
      return baselineId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const captureBaselineFromDialogRun = createAsyncThunk(
  "simulation/captureBaselineFromDialogRun",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression/capture_baseline_from_run`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Regression Runs ---

export const runRegression = createAsyncThunk(
  "simulation/runRegression",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression/run`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchRegressionRuns = createAsyncThunk(
  "simulation/fetchRegressionRuns",
  async ({ baselineId, suiteId } = {}, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      if (baselineId) params.append("baseline_id", baselineId);
      if (suiteId) params.append("suite_id", suiteId);
      const response = await axios.get(
        `${API_URL}/simulation/regression/runs?${params.toString()}`
      );
      return response.data?.runs ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchComparison = createAsyncThunk(
  "simulation/fetchComparison",
  async ({ baselineId, runId }, { rejectWithValue }) => {
    try {
      const url = runId
        ? `${API_URL}/simulation/regression/compare/${baselineId}?run_id=${runId}`
        : `${API_URL}/simulation/regression/compare/${baselineId}`;
      const response = await axios.get(url);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Automated Regression Watches + Comparisons (ADR-015 iter 78) ---
// ADR-028 Phase 1: surface these in the Observability Drift tab. Endpoints
// exist server-side; no frontend wiring until now.

export const listRegressionWatches = createAsyncThunk(
  "simulation/listRegressionWatches",
  async (params, { rejectWithValue }) => {
    const resolvedParams = params ?? {};
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression-comparisons/watches/list`,
        resolvedParams
      );
      return response.data?.watches ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const configureRegressionWatch = createAsyncThunk(
  "simulation/configureRegressionWatch",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression-comparisons/watches/configure`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteRegressionWatch = createAsyncThunk(
  "simulation/deleteRegressionWatch",
  async (watchId, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression-comparisons/watches/delete`,
        { watch_id: watchId }
      );
      return { ...response.data, watch_id: watchId };
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const listRegressionComparisons = createAsyncThunk(
  "simulation/listRegressionComparisons",
  async (params, { rejectWithValue }) => {
    const resolvedParams = params ?? {};
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression-comparisons/list`,
        resolvedParams
      );
      return response.data?.comparisons ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchRegressionComparisonsSummary = createAsyncThunk(
  "simulation/fetchRegressionComparisonsSummary",
  async (params, { rejectWithValue }) => {
    const resolvedParams = params ?? {};
    try {
      const response = await axios.post(
        `${API_URL}/simulation/regression-comparisons/summary`,
        resolvedParams
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Dialog Simulation (ADR-026) ---

export const runDialogSimulation = createAsyncThunk(
  "simulation/runDialogSimulation",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/dialog/run`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchDialogRun = createAsyncThunk(
  "simulation/fetchDialogRun",
  async (runId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/simulation/dialog/run/${runId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchDialogRuns = createAsyncThunk(
  "simulation/fetchDialogRuns",
  async (agentDefinitionId, { rejectWithValue }) => {
    try {
      const url = agentDefinitionId
        ? `${API_URL}/simulation/dialog/runs?agent_definition_id=${agentDefinitionId}`
        : `${API_URL}/simulation/dialog/runs`;
      const response = await axios.get(url);
      return response.data?.runs ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Agent Definitions (ADR-026) ---

export const saveAgentDefinition = createAsyncThunk(
  "simulation/saveAgentDefinition",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/agent-definitions/save`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchAgentDefinitions = createAsyncThunk(
  "simulation/fetchAgentDefinitions",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/agent-definitions/list`);
      return response.data?.agent_definitions ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Simulation Scenarios (imported from traces) ---

export const fetchScenarios = createAsyncThunk(
  "simulation/fetchScenarios",
  async (agentDefinitionId, { rejectWithValue }) => {
    try {
      const url = agentDefinitionId
        ? `${API_URL}/simulation/scenarios?agent_definition_id=${agentDefinitionId}`
        : `${API_URL}/simulation/scenarios`;
      const response = await axios.get(url);
      const data = response.data?.scenarios ?? response.data;
      return Array.isArray(data) ? data : [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteScenario = createAsyncThunk(
  "simulation/deleteScenario",
  async (scenarioId, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/simulation/scenarios/${scenarioId}`);
      return scenarioId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteAgentDefinition = createAsyncThunk(
  "simulation/deleteAgentDefinition",
  async (definitionId, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/agent-definitions/${definitionId}`);
      return definitionId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Preference Pairs (DPO Dataset Builder) ---

export const fetchPreferenceSessions = createAsyncThunk(
  "simulation/fetchPreferenceSessions",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/simulation/preference/sessions`);
      return response.data?.sessions ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const createPreferenceSession = createAsyncThunk(
  "simulation/createPreferenceSession",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/simulation/preference/session`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchPreferenceSession = createAsyncThunk(
  "simulation/fetchPreferenceSession",
  async (sessionId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/simulation/preference/session/${sessionId}`);
      return response.data?.session ?? response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deletePreferenceSession = createAsyncThunk(
  "simulation/deletePreferenceSession",
  async (sessionId, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/simulation/preference/session/${sessionId}`);
      return sessionId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const importDialogRunPairs = createAsyncThunk(
  "simulation/importDialogRunPairs",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/simulation/preference/import_dialog_runs`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const importEvaluationPairs = createAsyncThunk(
  "simulation/importEvaluationPairs",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/simulation/preference/import_evaluations`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const addManualPair = createAsyncThunk(
  "simulation/addManualPair",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/simulation/preference/add_pair`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const annotatePair = createAsyncThunk(
  "simulation/annotatePair",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/simulation/preference/annotate`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchPairAnalytics = createAsyncThunk(
  "simulation/fetchPairAnalytics",
  async (sessionId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/simulation/preference/analytics/${sessionId}`);
      return response.data?.analytics ?? response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const exportDpo = createAsyncThunk(
  "simulation/exportDpo",
  async (sessionId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/simulation/preference/export/${sessionId}`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-020 #5: auto-annotate via blinded LLM-judge pairwise comparison
export const autoAnnotatePairs = createAsyncThunk(
  "simulation/autoAnnotatePairs",
  async (params, { rejectWithValue, dispatch }) => {
    try {
      const response = await axios.post(
        `${API_URL}/simulation/preference/auto-annotate`,
        {
          session_id: params.sessionId,
          criterion: params.criterion,
          model: params.model,
          overwrite: params.overwrite ?? false,
        },
        { timeout: 600000 } // walks many pairs; can take minutes
      );
      // Refetch session so pair rows reflect judge verdicts
      if (params.sessionId) {
        dispatch(fetchPreferenceSession(params.sessionId));
      }
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const simulationSlice = createSlice({
  name: "simulation",
  initialState: {
    baselines: [],
    runs: [],
    comparison: null,
    activeRunId: null,
    // Dialog simulation (ADR-026)
    dialogRuns: [],
    activeDialogRun: null,
    agentDefinitions: [],
    scenarios: [],
    // Preference Pairs (DPO)
    preferenceSessions: [],
    activePreferenceSession: null,
    pairAnalytics: null,
    autoAnnotating: false,
    autoAnnotateResult: null,
    // Automated regression watches + comparisons (ADR-015 iter 78 / ADR-028)
    regressionWatches: [],
    regressionWatchesLoading: false,
    watchSaving: false,
    regressionComparisons: [],
    regressionComparisonsLoading: false,
    regressionComparisonsSummary: null,
    regressionSummaryLoading: false,
    loading: false,
    error: null,
  },
  reducers: {
    clearComparison: (state) => {
      state.comparison = null;
    },
    clearError: (state) => {
      state.error = null;
    },
    clearActivePreferenceSession: (state) => {
      state.activePreferenceSession = null;
      state.pairAnalytics = null;
    },
  },
  extraReducers: (builder) => {
    builder
      // Baselines
      .addCase(fetchBaselines.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchBaselines.fulfilled, (state, action) => {
        state.loading = false;
        state.baselines = action.payload;
      })
      .addCase(fetchBaselines.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(captureBaseline.fulfilled, (state, action) => {
        if (action.payload?.baseline) {
          state.baselines.unshift(action.payload.baseline);
        }
      })
      .addCase(deleteBaseline.fulfilled, (state, action) => {
        state.baselines = state.baselines.filter(
          (b) => b._id !== action.payload
        );
      })
      .addCase(captureBaselineFromDialogRun.fulfilled, (state, action) => {
        if (action.payload?.baseline) {
          state.baselines.unshift(action.payload.baseline);
        }
      })
      // Runs
      .addCase(runRegression.fulfilled, (state, action) => {
        state.activeRunId = action.payload?.run_id ?? null;
      })
      .addCase(fetchRegressionRuns.fulfilled, (state, action) => {
        state.runs = action.payload;
      })
      // Comparison
      .addCase(fetchComparison.pending, (state) => {
        state.loading = true;
      })
      .addCase(fetchComparison.fulfilled, (state, action) => {
        state.loading = false;
        state.comparison = action.payload;
      })
      .addCase(fetchComparison.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Dialog Simulation
      .addCase(runDialogSimulation.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(runDialogSimulation.fulfilled, (state, action) => {
        state.loading = false;
        state.activeDialogRun = action.payload;
      })
      .addCase(runDialogSimulation.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(fetchDialogRun.fulfilled, (state, action) => {
        state.activeDialogRun = action.payload;
      })
      .addCase(fetchDialogRuns.pending, (state) => {
        state.loading = true;
      })
      .addCase(fetchDialogRuns.fulfilled, (state, action) => {
        state.loading = false;
        state.dialogRuns = action.payload;
      })
      .addCase(fetchDialogRuns.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Agent Definitions
      .addCase(fetchAgentDefinitions.fulfilled, (state, action) => {
        state.agentDefinitions = action.payload;
      })
      .addCase(saveAgentDefinition.fulfilled, (state, action) => {
        if (action.payload?.agent_definition) {
          state.agentDefinitions.unshift(action.payload.agent_definition);
        }
      })
      .addCase(deleteAgentDefinition.fulfilled, (state, action) => {
        state.agentDefinitions = state.agentDefinitions.filter(
          (d) => d._id !== action.payload
        );
      })
      // Scenarios
      .addCase(fetchScenarios.fulfilled, (state, action) => {
        state.scenarios = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(fetchScenarios.rejected, (state) => {
        state.scenarios = [];
      })
      .addCase(deleteScenario.fulfilled, (state, action) => {
        state.scenarios = state.scenarios.filter(
          (s) => s._id !== action.payload
        );
      })
      // Preference Pairs
      .addCase(fetchPreferenceSessions.fulfilled, (state, action) => {
        state.preferenceSessions = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(createPreferenceSession.fulfilled, (state, action) => {
        if (action.payload?.session) {
          state.preferenceSessions.unshift(action.payload.session);
        }
      })
      .addCase(fetchPreferenceSession.fulfilled, (state, action) => {
        state.activePreferenceSession = action.payload;
      })
      .addCase(deletePreferenceSession.fulfilled, (state, action) => {
        state.preferenceSessions = state.preferenceSessions.filter(
          (s) => s._id !== action.payload
        );
        if (state.activePreferenceSession?._id === action.payload) {
          state.activePreferenceSession = null;
        }
      })
      .addCase(importDialogRunPairs.fulfilled, (state) => {
        // Re-fetch session to get updated pairs
      })
      .addCase(importEvaluationPairs.fulfilled, (state) => {
        // Re-fetch session to get updated pairs
      })
      .addCase(addManualPair.fulfilled, (state) => {
        // Re-fetch session to get updated pairs
      })
      .addCase(annotatePair.fulfilled, (state, action) => {
        if (action.payload?.analytics) {
          state.pairAnalytics = action.payload.analytics;
        }
      })
      .addCase(fetchPairAnalytics.fulfilled, (state, action) => {
        state.pairAnalytics = action.payload;
      })
      .addCase(exportDpo.fulfilled, (state) => {
        // Download handled in component
      })
      .addCase(autoAnnotatePairs.pending, (state) => {
        state.autoAnnotating = true;
        state.autoAnnotateResult = null;
      })
      .addCase(autoAnnotatePairs.fulfilled, (state, action) => {
        state.autoAnnotating = false;
        state.autoAnnotateResult = action.payload;
        if (action.payload?.analytics) {
          state.pairAnalytics = action.payload.analytics;
        }
      })
      .addCase(autoAnnotatePairs.rejected, (state, action) => {
        state.autoAnnotating = false;
        state.error = action.payload;
      })
      // Regression watches + comparisons (ADR-015 iter 78 / ADR-028)
      .addCase(listRegressionWatches.pending, (state) => {
        state.regressionWatchesLoading = true;
      })
      .addCase(listRegressionWatches.fulfilled, (state, action) => {
        state.regressionWatchesLoading = false;
        state.regressionWatches = action.payload;
      })
      .addCase(listRegressionWatches.rejected, (state, action) => {
        state.regressionWatchesLoading = false;
        state.error = action.payload;
      })
      .addCase(configureRegressionWatch.pending, (state) => {
        state.watchSaving = true;
      })
      .addCase(configureRegressionWatch.fulfilled, (state, action) => {
        state.watchSaving = false;
        const watch = action.payload?.watch || action.payload;
        if (watch && watch.watch_id) {
          const idx = state.regressionWatches.findIndex(
            (w) => w.watch_id === watch.watch_id
          );
          if (idx >= 0) {
            state.regressionWatches[idx] = watch;
          } else {
            state.regressionWatches.unshift(watch);
          }
        }
      })
      .addCase(configureRegressionWatch.rejected, (state, action) => {
        state.watchSaving = false;
        state.error = action.payload;
      })
      .addCase(deleteRegressionWatch.fulfilled, (state, action) => {
        const wid = action.payload?.watch_id;
        if (wid) {
          state.regressionWatches = state.regressionWatches.filter(
            (w) => w.watch_id !== wid
          );
        }
      })
      .addCase(listRegressionComparisons.pending, (state) => {
        state.regressionComparisonsLoading = true;
      })
      .addCase(listRegressionComparisons.fulfilled, (state, action) => {
        state.regressionComparisonsLoading = false;
        state.regressionComparisons = action.payload;
      })
      .addCase(listRegressionComparisons.rejected, (state, action) => {
        state.regressionComparisonsLoading = false;
        state.error = action.payload;
      })
      .addCase(fetchRegressionComparisonsSummary.pending, (state) => {
        state.regressionSummaryLoading = true;
      })
      .addCase(fetchRegressionComparisonsSummary.fulfilled, (state, action) => {
        state.regressionSummaryLoading = false;
        state.regressionComparisonsSummary = action.payload;
      })
      .addCase(fetchRegressionComparisonsSummary.rejected, (state, action) => {
        state.regressionSummaryLoading = false;
        state.error = action.payload;
      });
  },
});

export const { clearComparison, clearError, clearActivePreferenceSession } = simulationSlice.actions;
export default simulationSlice.reducer;
