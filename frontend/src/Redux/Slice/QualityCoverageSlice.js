import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// ======================== Quality (ADR-004) ========================

export const fetchQualityReport = createAsyncThunk(
  "qualityCoverage/fetchQualityReport",
  async (questionSetId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/quality/report/${questionSetId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchQualityTrends = createAsyncThunk(
  "qualityCoverage/fetchQualityTrends",
  async ({ questionSetId, timeRange }, { rejectWithValue }) => {
    try {
      const params = timeRange ? `?time_range=${timeRange}` : "";
      const response = await axios.get(
        `${API_URL}/quality/trends/${questionSetId}${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchQualityAggregate = createAsyncThunk(
  "qualityCoverage/fetchQualityAggregate",
  async (questionSetId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/quality/aggregate/${questionSetId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const configureQualityThresholds = createAsyncThunk(
  "qualityCoverage/configureQualityThresholds",
  async (thresholds, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/quality/configure_thresholds`,
        thresholds
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const runQualityGateCheck = createAsyncThunk(
  "qualityCoverage/runQualityGateCheck",
  async ({ questionSetId, thresholds }, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/quality/gate_check`, {
        question_set_id: questionSetId,
        thresholds: thresholds || {},
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const triggerQualityRegeneration = createAsyncThunk(
  "qualityCoverage/triggerQualityRegeneration",
  async ({ questionSetId, lowQualityIds }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/quality/trigger_regeneration`,
        { question_set_id: questionSetId, low_quality_ids: lowQualityIds }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ======================== Score Ground Truth ========================

export const scoreGroundTruth = createAsyncThunk(
  "qualityCoverage/scoreGroundTruth",
  async (questionSetId, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/groundtruth/score/${questionSetId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ======================== Coverage (ADR-005) ========================

export const runCoverageAnalysis = createAsyncThunk(
  "qualityCoverage/runCoverageAnalysis",
  async ({ questionSetId, collectionId, metric = "cosine" }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/coverage/analyze/${questionSetId}`,
        {
          collection_id: collectionId || null,
          metric,
        }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchCoverageReport = createAsyncThunk(
  "qualityCoverage/fetchCoverageReport",
  async (questionSetId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/coverage/report/${questionSetId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchCoverageHeatmap = createAsyncThunk(
  "qualityCoverage/fetchCoverageHeatmap",
  async (arg, { rejectWithValue }) => {
    // Accept plain string (legacy) or { questionSetId, metric }.
    const questionSetId = typeof arg === "string" ? arg : arg?.questionSetId;
    const metric = typeof arg === "string" ? null : arg?.metric;
    try {
      const qs = metric ? `?metric=${encodeURIComponent(metric)}` : "";
      const response = await axios.get(
        `${API_URL}/coverage/heatmap/${questionSetId}${qs}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchCoverageGaps = createAsyncThunk(
  "qualityCoverage/fetchCoverageGaps",
  async ({ questionSetId, threshold = 0.7, metric }, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      params.append("threshold", threshold);
      if (metric) params.append("metric", metric);
      const response = await axios.get(
        `${API_URL}/coverage/gaps/${questionSetId}?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const configureCoverageThreshold = createAsyncThunk(
  "qualityCoverage/configureCoverageThreshold",
  async ({ threshold, metric = "cosine" }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/coverage/configure_threshold`,
        { threshold, metric }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchCoverageThresholdConfig = createAsyncThunk(
  "qualityCoverage/fetchCoverageThresholdConfig",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/coverage/threshold_config`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const triggerCoverageRegeneration = createAsyncThunk(
  "qualityCoverage/triggerCoverageRegeneration",
  async ({ questionSetId, threshold = 0.7, metric }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/coverage/regenerate/${questionSetId}`,
        { threshold, metric }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const qualityCoverageSlice = createSlice({
  name: "qualityCoverage",
  initialState: {
    // Quality state
    qualityReport: null,
    qualityTrends: [],
    qualityAggregate: null,
    gateCheckResult: null,
    qualityStatus: "idle",
    // Coverage state
    coverageReport: null,
    coverageHeatmap: null,
    coverageGaps: null,
    coverageStatus: "idle",
    coverageAnalysisStatus: "idle",
    coverageThresholdConfig: null,
    coverageRegenerationResult: null,
    // Scoring
    scoringStatus: "idle",
    scoringResult: null,
    // Shared
    error: null,
  },
  reducers: {
    clearQualityCoverage: (state) => {
      state.qualityReport = null;
      state.qualityTrends = [];
      state.qualityAggregate = null;
      state.gateCheckResult = null;
      state.coverageReport = null;
      state.coverageHeatmap = null;
      state.coverageGaps = null;
      state.qualityStatus = "idle";
      state.coverageStatus = "idle";
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      // Quality
      .addCase(fetchQualityReport.pending, (state) => {
        state.qualityStatus = "loading";
      })
      .addCase(fetchQualityReport.fulfilled, (state, action) => {
        state.qualityStatus = "succeeded";
        state.qualityReport = action.payload;
      })
      .addCase(fetchQualityReport.rejected, (state, action) => {
        state.qualityStatus = "failed";
        state.error = action.payload;
      })
      .addCase(fetchQualityTrends.fulfilled, (state, action) => {
        state.qualityTrends = action.payload?.trends || [];
      })
      .addCase(fetchQualityAggregate.fulfilled, (state, action) => {
        state.qualityAggregate = action.payload;
      })
      .addCase(runQualityGateCheck.fulfilled, (state, action) => {
        state.gateCheckResult = action.payload;
      })
      // Coverage
      .addCase(fetchCoverageReport.pending, (state) => {
        state.coverageStatus = "loading";
      })
      .addCase(fetchCoverageReport.fulfilled, (state, action) => {
        state.coverageStatus = "succeeded";
        state.coverageReport = action.payload;
      })
      .addCase(fetchCoverageReport.rejected, (state, action) => {
        state.coverageStatus = "failed";
        state.coverageReport = {
          error:
            action.payload?.detail ||
            action.payload?.error ||
            "No coverage data yet. Run coverage analysis first.",
        };
        state.error = action.payload;
      })
      .addCase(runCoverageAnalysis.pending, (state) => {
        state.coverageAnalysisStatus = "loading";
        state.error = null;
      })
      .addCase(runCoverageAnalysis.fulfilled, (state) => {
        state.coverageAnalysisStatus = "succeeded";
      })
      .addCase(runCoverageAnalysis.rejected, (state, action) => {
        state.coverageAnalysisStatus = "failed";
        state.error = action.payload;
      })
      .addCase(fetchCoverageHeatmap.fulfilled, (state, action) => {
        state.coverageHeatmap = action.payload;
      })
      .addCase(fetchCoverageGaps.fulfilled, (state, action) => {
        state.coverageGaps = action.payload;
      })
      .addCase(fetchCoverageThresholdConfig.fulfilled, (state, action) => {
        state.coverageThresholdConfig = action.payload;
      })
      .addCase(configureCoverageThreshold.fulfilled, (state, action) => {
        state.coverageThresholdConfig = action.payload;
      })
      .addCase(triggerCoverageRegeneration.fulfilled, (state, action) => {
        state.coverageRegenerationResult = action.payload;
      })
      // Scoring
      .addCase(scoreGroundTruth.pending, (state) => {
        state.scoringStatus = "loading";
        state.scoringResult = null;
      })
      .addCase(scoreGroundTruth.fulfilled, (state, action) => {
        state.scoringStatus = "succeeded";
        state.scoringResult = action.payload;
      })
      .addCase(scoreGroundTruth.rejected, (state, action) => {
        state.scoringStatus = "failed";
        state.error = action.payload;
      });
  },
});

export const { clearQualityCoverage } = qualityCoverageSlice.actions;
export default qualityCoverageSlice.reducer;
