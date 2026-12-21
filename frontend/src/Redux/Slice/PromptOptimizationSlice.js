import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;
const BASE = `${API_URL}/agent-definitions`;

export const fetchAgentDefinitions = createAsyncThunk(
  "promptOptimization/fetchDefinitions",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${BASE}/list`);
      return res.data?.agent_definitions ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const optimizeAgentDefinition = createAsyncThunk(
  "promptOptimization/optimize",
  async ({ definitionId, criteria }, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${BASE}/${definitionId}/optimize`, {
        criteria,
      });
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchOptimizationHistory = createAsyncThunk(
  "promptOptimization/fetchHistory",
  async (definitionId, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${BASE}/${definitionId}/versions`);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const revertAgentDefinition = createAsyncThunk(
  "promptOptimization/revert",
  async ({ definitionId, targetVersion }, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${BASE}/${definitionId}/revert`, {
        target_version: targetVersion,
      });
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-028 Phase 3 iter 90 — surface the MLflow-style runs timeline + the
// per-metric best-versions rollup inside the Optimization history dialog.
export const fetchOptimizationRuns = createAsyncThunk(
  "promptOptimization/fetchRuns",
  async (definitionId, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${BASE}/${definitionId}/optimization-runs`);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchBestVersions = createAsyncThunk(
  "promptOptimization/fetchBestVersions",
  async (definitionId, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${BASE}/${definitionId}/best-versions`);
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-028 Phase 3 iter 91 — side-by-side compare of any two agent-definition
// versions. Endpoint is GET ?a=X&b=Y (see ADR-027 for why GET+query params).
export const compareAgentVersions = createAsyncThunk(
  "promptOptimization/compareVersions",
  async ({ definitionId, versionA, versionB }, { rejectWithValue }) => {
    try {
      const res = await axios.get(
        `${BASE}/${definitionId}/versions/compare`,
        { params: { a: versionA, b: versionB } }
      );
      return res.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const initialState = {
  definitions: [],
  activeDefinitionId: null,
  optimizationResult: null,
  history: null,
  optimizationRuns: null,
  bestVersions: null,
  comparisonResult: null,
  runsLoading: false,
  bestLoading: false,
  comparing: false,
  status: "idle",
  optimizing: false,
  error: null,
};

const slice = createSlice({
  name: "promptOptimization",
  initialState,
  reducers: {
    selectDefinition(state, action) {
      state.activeDefinitionId = action.payload;
      state.optimizationResult = null;
      state.history = null;
      state.optimizationRuns = null;
      state.bestVersions = null;
      state.comparisonResult = null;
    },
    clearOptimizationResult(state) {
      state.optimizationResult = null;
    },
    clearComparisonResult(state) {
      state.comparisonResult = null;
    },
    clearOptimizationError(state) {
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchAgentDefinitions.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchAgentDefinitions.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.definitions = action.payload;
      })
      .addCase(fetchAgentDefinitions.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(optimizeAgentDefinition.pending, (state) => {
        state.optimizing = true;
        state.error = null;
      })
      .addCase(optimizeAgentDefinition.fulfilled, (state, action) => {
        state.optimizing = false;
        state.optimizationResult = action.payload;
        // Patch the definition in the list so the version + prompt in the
        // table reflect the optimized state without a refetch.
        const id = action.payload?.definition_id;
        if (id) {
          state.definitions = state.definitions.map((d) =>
            String(d._id) === String(id)
              ? {
                  ...d,
                  system_prompt: action.payload.after,
                  version: action.payload.version,
                  parent_version: action.payload.parent_version,
                  last_optimization_source: action.payload.strategy,
                }
              : d
          );
        }
      })
      .addCase(optimizeAgentDefinition.rejected, (state, action) => {
        state.optimizing = false;
        state.error = action.payload;
      })
      .addCase(fetchOptimizationHistory.fulfilled, (state, action) => {
        state.history = action.payload;
      })
      .addCase(fetchOptimizationRuns.pending, (state) => {
        state.runsLoading = true;
      })
      .addCase(fetchOptimizationRuns.fulfilled, (state, action) => {
        state.runsLoading = false;
        state.optimizationRuns = action.payload;
      })
      .addCase(fetchOptimizationRuns.rejected, (state, action) => {
        state.runsLoading = false;
        state.error = action.payload;
      })
      .addCase(fetchBestVersions.pending, (state) => {
        state.bestLoading = true;
      })
      .addCase(fetchBestVersions.fulfilled, (state, action) => {
        state.bestLoading = false;
        state.bestVersions = action.payload;
      })
      .addCase(fetchBestVersions.rejected, (state, action) => {
        state.bestLoading = false;
        state.error = action.payload;
      })
      .addCase(compareAgentVersions.pending, (state) => {
        state.comparing = true;
        state.error = null;
      })
      .addCase(compareAgentVersions.fulfilled, (state, action) => {
        state.comparing = false;
        state.comparisonResult = action.payload;
      })
      .addCase(compareAgentVersions.rejected, (state, action) => {
        state.comparing = false;
        state.error = action.payload;
      })
      .addCase(revertAgentDefinition.fulfilled, (state, action) => {
        state.optimizationResult = action.payload;
        const id = action.payload?.definition_id;
        if (id) {
          state.definitions = state.definitions.map((d) =>
            String(d._id) === String(id)
              ? {
                  ...d,
                  system_prompt: action.payload.after,
                  version: action.payload.version,
                  parent_version: action.payload.parent_version,
                  last_optimization_source: "revert",
                }
              : d
          );
        }
      });
  },
});

export const {
  selectDefinition,
  clearOptimizationResult,
  clearComparisonResult,
  clearOptimizationError,
} = slice.actions;
export default slice.reducer;
