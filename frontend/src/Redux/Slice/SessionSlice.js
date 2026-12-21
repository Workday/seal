// ADR-021 Phase 3 — Agent session recording & replay.
//
// A session is a replayable, annotated review of an imported trace.
// Thunks here wrap the /agent-sessions/* endpoints.

import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const markTraceAsSession = createAsyncThunk(
  "sessions/markTraceAsSession",
  async ({ traceId, sessionName, notes }, { rejectWithValue }) => {
    try {
      const body = { trace_id: traceId };
      if (sessionName) body.session_name = sessionName;
      if (notes) body.notes = notes;
      const res = await axios.post(`${API_URL}/agent-sessions/mark`, body);
      return res.data;
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

export const fetchAgentSessions = createAsyncThunk(
  "sessions/fetchAgentSessions",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${API_URL}/agent-sessions`);
      return res.data?.sessions ?? res.data ?? [];
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

export const fetchSessionDetail = createAsyncThunk(
  "sessions/fetchSessionDetail",
  async (sessionId, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${API_URL}/agent-sessions/${sessionId}`);
      return res.data;
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

export const annotateSessionStep = createAsyncThunk(
  "sessions/annotateSessionStep",
  async ({ sessionId, spanId, note, verdict }, { rejectWithValue }) => {
    try {
      const body = { span_id: spanId, note, verdict: verdict || null };
      const res = await axios.post(
        `${API_URL}/agent-sessions/${sessionId}/annotate`,
        body
      );
      return res.data;
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

export const updateSessionStatus = createAsyncThunk(
  "sessions/updateSessionStatus",
  async ({ sessionId, status }, { rejectWithValue }) => {
    try {
      const res = await axios.post(
        `${API_URL}/agent-sessions/${sessionId}/status`,
        { status }
      );
      return res.data;
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

export const deleteAgentSession = createAsyncThunk(
  "sessions/deleteAgentSession",
  async (sessionId, { rejectWithValue }) => {
    try {
      const res = await axios.delete(`${API_URL}/agent-sessions/${sessionId}`);
      return { sessionId, ...res.data };
    } catch (err) {
      return rejectWithValue(err.response?.data || err.message);
    }
  }
);

const sessionSlice = createSlice({
  name: "sessions",
  initialState: {
    sessions: [],
    activeSession: null,
    loading: false,
    detailLoading: false,
    annotating: false,
    marking: false,
    error: null,
    lastMarkResult: null,
  },
  reducers: {
    clearActiveSession: (state) => {
      state.activeSession = null;
    },
    clearSessionError: (state) => {
      state.error = null;
    },
    clearLastMarkResult: (state) => {
      state.lastMarkResult = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(markTraceAsSession.pending, (state) => {
        state.marking = true;
        state.error = null;
      })
      .addCase(markTraceAsSession.fulfilled, (state, action) => {
        state.marking = false;
        state.lastMarkResult = action.payload;
        // Prepend so the newly marked session shows up on top of the list
        // without requiring an explicit refetch.
        if (action.payload?.session_id) {
          state.sessions = [action.payload, ...state.sessions];
        }
      })
      .addCase(markTraceAsSession.rejected, (state, action) => {
        state.marking = false;
        state.error = action.payload;
      })
      .addCase(fetchAgentSessions.pending, (state) => {
        state.loading = true;
      })
      .addCase(fetchAgentSessions.fulfilled, (state, action) => {
        state.loading = false;
        state.sessions = action.payload;
      })
      .addCase(fetchAgentSessions.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(fetchSessionDetail.pending, (state) => {
        state.detailLoading = true;
        state.activeSession = null;
      })
      .addCase(fetchSessionDetail.fulfilled, (state, action) => {
        state.detailLoading = false;
        state.activeSession = action.payload;
      })
      .addCase(fetchSessionDetail.rejected, (state, action) => {
        state.detailLoading = false;
        state.error = action.payload;
      })
      .addCase(annotateSessionStep.pending, (state) => {
        state.annotating = true;
      })
      .addCase(annotateSessionStep.fulfilled, (state, action) => {
        state.annotating = false;
        const payload = action.payload;
        if (state.activeSession && payload?.session_id === state.activeSession.session_id) {
          // Optimistic merge so the panel updates without a round-trip.
          const next = { ...(state.activeSession.annotations || {}) };
          next[payload.span_id] = payload.annotation;
          state.activeSession.annotations = next;
          state.activeSession.updated_at = payload.annotation?.annotated_at || state.activeSession.updated_at;
        }
      })
      .addCase(annotateSessionStep.rejected, (state, action) => {
        state.annotating = false;
        state.error = action.payload;
      })
      .addCase(updateSessionStatus.fulfilled, (state, action) => {
        const { session_id, status, updated_at } = action.payload || {};
        if (state.activeSession?.session_id === session_id) {
          state.activeSession.status = status;
          state.activeSession.updated_at = updated_at;
        }
        state.sessions = state.sessions.map((s) =>
          s.session_id === session_id ? { ...s, status, updated_at } : s
        );
      })
      .addCase(deleteAgentSession.fulfilled, (state, action) => {
        const id = action.payload?.sessionId;
        state.sessions = state.sessions.filter((s) => s.session_id !== id);
        if (state.activeSession?.session_id === id) {
          state.activeSession = null;
        }
      });
  },
});

export const { clearActiveSession, clearSessionError, clearLastMarkResult } =
  sessionSlice.actions;
export default sessionSlice.reducer;
