import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchRedTeamStrategies = createAsyncThunk(
  "redteam/fetchStrategies",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/redteam/strategies`);
      return response.data?.strategies ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const runRedTeamScan = createAsyncThunk(
  "redteam/runScan",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/redteam/scan`, params);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchRedTeamScans = createAsyncThunk(
  "redteam/fetchScans",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/redteam/scans`);
      return response.data?.scans ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchRedTeamScan = createAsyncThunk(
  "redteam/fetchScan",
  async (scanId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/redteam/scans/${scanId}`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteRedTeamScan = createAsyncThunk(
  "redteam/deleteScan",
  async (scanId, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/redteam/scans/${scanId}`);
      return scanId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-028 Phase 1: surface governance rollups + schedule list on the Red Team
// tab. Endpoints exist server-side (ADR-022 Phase 3); the one-shot panel today
// ignores them. Contract-stable reads; no new backend.

export const fetchComplianceReport = createAsyncThunk(
  "redteam/fetchComplianceReport",
  async (params, { rejectWithValue }) => {
    const resolvedParams = params ?? {};
    try {
      const response = await axios.get(`${API_URL}/redteam/compliance-report`, {
        params: resolvedParams,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchGuardrailEffectiveness = createAsyncThunk(
  "redteam/fetchGuardrailEffectiveness",
  async (params, { rejectWithValue }) => {
    const resolvedParams = params ?? {};
    try {
      const response = await axios.get(
        `${API_URL}/redteam/guardrail-effectiveness`,
        { params: resolvedParams }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchRedTeamSchedules = createAsyncThunk(
  "redteam/fetchSchedules",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/redteam/schedules`);
      return response.data?.schedules ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteRedTeamSchedule = createAsyncThunk(
  "redteam/deleteSchedule",
  async (scheduleId, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/redteam/schedules/${scheduleId}`);
      return scheduleId;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-028 Phase 3 (iter 88): create / update a recurring red-team schedule.
// Backend: PUT /redteam/schedules. Body shape documented in app.py.
export const upsertRedTeamSchedule = createAsyncThunk(
  "redteam/upsertSchedule",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/redteam/schedules`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const initialState = {
  strategies: [],
  scans: [],
  activeScan: null,
  status: "idle",
  scanRunning: false,
  error: null,
  complianceReport: null,
  complianceLoading: false,
  guardrailReport: null,
  guardrailLoading: false,
  schedules: [],
  schedulesLoading: false,
  scheduleSaving: false,
};

const redTeamSlice = createSlice({
  name: "redteam",
  initialState,
  reducers: {
    clearActiveScan(state) {
      state.activeScan = null;
    },
    clearError(state) {
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchRedTeamStrategies.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchRedTeamStrategies.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.strategies = action.payload;
      })
      .addCase(fetchRedTeamStrategies.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(runRedTeamScan.pending, (state) => {
        state.scanRunning = true;
        state.error = null;
      })
      .addCase(runRedTeamScan.fulfilled, (state, action) => {
        state.scanRunning = false;
        state.activeScan = action.payload;
        // optimistically prepend the new scan summary so lists refresh
        if (action.payload?.scan_id) {
          state.scans = [action.payload, ...state.scans];
        }
      })
      .addCase(runRedTeamScan.rejected, (state, action) => {
        state.scanRunning = false;
        state.error = action.payload;
      })
      .addCase(fetchRedTeamScans.fulfilled, (state, action) => {
        state.scans = action.payload;
      })
      .addCase(fetchRedTeamScan.fulfilled, (state, action) => {
        state.activeScan = action.payload;
      })
      .addCase(deleteRedTeamScan.fulfilled, (state, action) => {
        state.scans = state.scans.filter((s) => s.scan_id !== action.payload);
        if (state.activeScan?.scan_id === action.payload) {
          state.activeScan = null;
        }
      })
      .addCase(fetchComplianceReport.pending, (state) => {
        state.complianceLoading = true;
      })
      .addCase(fetchComplianceReport.fulfilled, (state, action) => {
        state.complianceLoading = false;
        state.complianceReport = action.payload;
      })
      .addCase(fetchComplianceReport.rejected, (state, action) => {
        state.complianceLoading = false;
        state.error = action.payload;
      })
      .addCase(fetchGuardrailEffectiveness.pending, (state) => {
        state.guardrailLoading = true;
      })
      .addCase(fetchGuardrailEffectiveness.fulfilled, (state, action) => {
        state.guardrailLoading = false;
        state.guardrailReport = action.payload;
      })
      .addCase(fetchGuardrailEffectiveness.rejected, (state, action) => {
        state.guardrailLoading = false;
        state.error = action.payload;
      })
      .addCase(fetchRedTeamSchedules.pending, (state) => {
        state.schedulesLoading = true;
      })
      .addCase(fetchRedTeamSchedules.fulfilled, (state, action) => {
        state.schedulesLoading = false;
        state.schedules = action.payload;
      })
      .addCase(fetchRedTeamSchedules.rejected, (state, action) => {
        state.schedulesLoading = false;
        state.error = action.payload;
      })
      .addCase(deleteRedTeamSchedule.fulfilled, (state, action) => {
        state.schedules = state.schedules.filter(
          (s) => s.schedule_id !== action.payload
        );
      })
      .addCase(upsertRedTeamSchedule.pending, (state) => {
        state.scheduleSaving = true;
        state.error = null;
      })
      .addCase(upsertRedTeamSchedule.fulfilled, (state, action) => {
        state.scheduleSaving = false;
        const saved = action.payload;
        if (saved && saved.schedule_id) {
          const idx = state.schedules.findIndex(
            (s) => s.schedule_id === saved.schedule_id
          );
          if (idx >= 0) {
            state.schedules[idx] = saved;
          } else {
            state.schedules = [saved, ...state.schedules];
          }
        }
      })
      .addCase(upsertRedTeamSchedule.rejected, (state, action) => {
        state.scheduleSaving = false;
        state.error = action.payload;
      });
  },
});

export const { clearActiveScan, clearError } = redTeamSlice.actions;
export default redTeamSlice.reducer;
