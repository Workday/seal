import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// --- Drift Detection ---
export const fetchDrift = createAsyncThunk(
  "monitoring/fetchDrift",
  async (
    { evaluationName, windowSize, userId, zThreshold },
    { rejectWithValue }
  ) => {
    try {
      const params = new URLSearchParams();
      if (windowSize) params.append("window_size", windowSize);
      if (userId) params.append("user_id", userId);
      if (zThreshold != null) params.append("z_threshold", zThreshold);
      const response = await axios.get(
        `${API_URL}/monitoring/drift/${evaluationName}?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Drift Threshold Config ---
export const fetchDriftThreshold = createAsyncThunk(
  "monitoring/fetchDriftThreshold",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/monitoring/drift_threshold`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const saveDriftThreshold = createAsyncThunk(
  "monitoring/saveDriftThreshold",
  async ({ zThreshold, windowSize = 5 }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/monitoring/drift_threshold`,
        { z_threshold: zThreshold, window_size: windowSize }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Dashboard Data ---
export const fetchMonitoringDashboard = createAsyncThunk(
  "monitoring/fetchDashboard",
  async ({ evaluationName, userId }, { rejectWithValue }) => {
    try {
      const params = userId ? `?user_id=${userId}` : "";
      const response = await axios.get(
        `${API_URL}/monitoring/dashboard/${encodeURIComponent(evaluationName)}${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Policy Violations ---
export const fetchViolations = createAsyncThunk(
  "monitoring/fetchViolations",
  async ({ timeRange = 24, severity } = {}, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      params.append("time_range", timeRange);
      if (severity) params.append("severity", severity);
      const response = await axios.get(
        `${API_URL}/monitoring/violations?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Policies CRUD ---
export const fetchPolicies = createAsyncThunk(
  "monitoring/fetchPolicies",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/monitoring/policies`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const configurePolicies = createAsyncThunk(
  "monitoring/configurePolicies",
  async (policies, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/monitoring/policies`, {
        policies,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Comparison ---
export const fetchComparison = createAsyncThunk(
  "monitoring/fetchComparison",
  async ({ evalName1, evalName2, userId }, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      params.append("eval_name_1", evalName1);
      params.append("eval_name_2", evalName2);
      if (userId) params.append("user_id", userId);
      const response = await axios.get(
        `${API_URL}/monitoring/compare?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Alert History ---
export const fetchAlertHistory = createAsyncThunk(
  "monitoring/fetchAlertHistory",
  async (
    { timeRange = 24, alertType, severity, status } = {},
    { rejectWithValue }
  ) => {
    try {
      const params = new URLSearchParams();
      params.append("time_range", timeRange);
      if (alertType) params.append("alert_type", alertType);
      if (severity) params.append("severity", severity);
      if (status) params.append("status", status);
      const response = await axios.get(
        `${API_URL}/monitoring/alerts/history?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Acknowledge Alert ---
export const acknowledgeAlert = createAsyncThunk(
  "monitoring/acknowledgeAlert",
  async ({ alertId, userId, notes }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/monitoring/alerts/${alertId}/acknowledge`,
        { user_id: userId, notes }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Resolve Alert ---
export const resolveAlert = createAsyncThunk(
  "monitoring/resolveAlert",
  async ({ alertId, userId, notes }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/monitoring/alerts/${alertId}/resolve`,
        { user_id: userId, notes }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Escalate Stale Alerts ---
export const escalateAlerts = createAsyncThunk(
  "monitoring/escalateAlerts",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/monitoring/alerts/escalate`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- SLA Metrics ---
export const fetchSlaMetrics = createAsyncThunk(
  "monitoring/fetchSlaMetrics",
  async ({ timeRange = 168, severity } = {}, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      params.append("time_range", timeRange);
      if (severity) params.append("severity", severity);
      const response = await axios.get(
        `${API_URL}/monitoring/sla?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Monitoring Health ---
export const fetchMonitoringHealth = createAsyncThunk(
  "monitoring/fetchHealth",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/monitoring/health`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Corpus Change Scan (read-only) ---
export const fetchCorpusChanges = createAsyncThunk(
  "monitoring/fetchCorpusChanges",
  async ({ userId, includeFresh = true } = {}, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      if (userId) params.append("user_id", userId);
      params.append("include_fresh", includeFresh ? "true" : "false");
      const response = await axios.get(
        `${API_URL}/monitoring/corpus-changes?${params}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Corpus Change Scan (raises alerts) ---
export const scanCorpusChanges = createAsyncThunk(
  "monitoring/scanCorpusChanges",
  async ({ userId, cooldownMinutes = 60 } = {}, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/monitoring/corpus-changes/scan`,
        { user_id: userId, cooldown_minutes: cooldownMinutes }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Test Alert ---
export const sendTestAlert = createAsyncThunk(
  "monitoring/sendTestAlert",
  async ({ alertType = "test", message, channels = ["log"] }, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/monitoring/alerts/test`, {
        alert_type: alertType,
        message,
        channels,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const monitoringSlice = createSlice({
  name: "monitoring",
  initialState: {
    dashboard: null,
    drift: null,
    driftThreshold: null,
    violations: [],
    policies: [],
    comparison: null,
    alertHistory: [],
    sla: null,
    health: null,
    corpusChanges: null,
    status: "idle",
    error: null,
  },
  reducers: {
    clearMonitoring: (state) => {
      state.dashboard = null;
      state.drift = null;
      state.violations = [];
      state.comparison = null;
      state.alertHistory = [];
      state.status = "idle";
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchMonitoringDashboard.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchMonitoringDashboard.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.dashboard = action.payload;
      })
      .addCase(fetchMonitoringDashboard.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(fetchDrift.fulfilled, (state, action) => {
        state.drift = action.payload;
      })
      .addCase(fetchDriftThreshold.fulfilled, (state, action) => {
        state.driftThreshold = action.payload;
      })
      .addCase(saveDriftThreshold.fulfilled, (state, action) => {
        state.driftThreshold = {
          ...(state.driftThreshold || {}),
          ...action.payload,
          is_default: false,
        };
      })
      .addCase(fetchViolations.fulfilled, (state, action) => {
        state.violations = action.payload?.violations || [];
      })
      .addCase(fetchPolicies.fulfilled, (state, action) => {
        state.policies = action.payload?.policies || [];
      })
      .addCase(configurePolicies.fulfilled, (state, action) => {
        state.policies = action.payload?.policies || state.policies;
      })
      .addCase(fetchComparison.fulfilled, (state, action) => {
        state.comparison = action.payload;
      })
      .addCase(fetchAlertHistory.fulfilled, (state, action) => {
        state.alertHistory = action.payload?.alerts || [];
      })
      .addCase(acknowledgeAlert.fulfilled, (state, action) => {
        const updated = action.payload?.alert;
        if (!updated) return;
        state.alertHistory = state.alertHistory.map((a) =>
          a._id === updated._id ? updated : a
        );
      })
      .addCase(resolveAlert.fulfilled, (state, action) => {
        const updated = action.payload?.alert;
        if (!updated) return;
        state.alertHistory = state.alertHistory.map((a) =>
          a._id === updated._id ? updated : a
        );
      })
      .addCase(escalateAlerts.fulfilled, (state, action) => {
        const escalated = action.payload?.alerts || [];
        if (!escalated.length) return;
        const byId = new Map(escalated.map((a) => [a._id, a]));
        state.alertHistory = state.alertHistory.map((a) =>
          byId.has(a._id) ? byId.get(a._id) : a
        );
      })
      .addCase(fetchSlaMetrics.fulfilled, (state, action) => {
        state.sla = action.payload;
      })
      .addCase(fetchMonitoringHealth.fulfilled, (state, action) => {
        state.health = action.payload;
      })
      .addCase(fetchCorpusChanges.fulfilled, (state, action) => {
        state.corpusChanges = action.payload;
      })
      .addCase(scanCorpusChanges.fulfilled, (state, action) => {
        state.corpusChanges = action.payload;
      });
  },
});

export const { clearMonitoring } = monitoringSlice.actions;
export default monitoringSlice.reducer;
