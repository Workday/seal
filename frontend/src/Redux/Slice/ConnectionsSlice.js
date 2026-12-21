import { createAsyncThunk, createSlice } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// iter-195: A2A + MCP live-agent connections.

export const fetchConnections = createAsyncThunk(
  "connections/fetchAll",
  async (connectionType) => {
    const params = connectionType ? `?connection_type=${connectionType}` : "";
    const r = await axios.get(`${API_URL}/connections/list${params}`);
    return r.data?.connections || [];
  }
);

export const registerConnection = createAsyncThunk(
  "connections/register",
  async (payload, { rejectWithValue }) => {
    try {
      const r = await axios.post(`${API_URL}/connections/register`, payload);
      return r.data?.connection;
    } catch (err) {
      return rejectWithValue(err.response?.data?.detail || err.message);
    }
  }
);

export const deleteConnection = createAsyncThunk(
  "connections/delete",
  async (id) => {
    await axios.delete(`${API_URL}/connections/${id}`);
    return id;
  }
);

export const checkHealth = createAsyncThunk(
  "connections/health",
  async (id) => {
    const r = await axios.post(`${API_URL}/connections/${id}/health`);
    return { id, result: r.data };
  }
);

export const invokeConnection = createAsyncThunk(
  "connections/invoke",
  async ({ id, prompt, persistTrace = true }, { rejectWithValue }) => {
    try {
      const r = await axios.post(`${API_URL}/connections/${id}/invoke`, {
        prompt,
        persist_trace: persistTrace,
      });
      return { id, result: r.data };
    } catch (err) {
      return rejectWithValue(err.response?.data?.detail || err.message);
    }
  }
);

const slice = createSlice({
  name: "connections",
  initialState: {
    items: [],
    healthByConnection: {},
    invokeByConnection: {},
    status: "idle",
    error: null,
  },
  reducers: {
    clearInvokeResult: (state, action) => {
      delete state.invokeByConnection[action.payload];
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchConnections.pending, (s) => { s.status = "loading"; })
      .addCase(fetchConnections.fulfilled, (s, a) => {
        s.status = "succeeded";
        s.items = Array.isArray(a.payload) ? a.payload : [];
      })
      .addCase(fetchConnections.rejected, (s, a) => {
        s.status = "failed"; s.error = a.error.message;
      })
      .addCase(registerConnection.fulfilled, (s, a) => {
        if (a.payload) s.items = [a.payload, ...s.items];
      })
      .addCase(registerConnection.rejected, (s, a) => { s.error = a.payload || a.error.message; })
      .addCase(deleteConnection.fulfilled, (s, a) => {
        s.items = s.items.filter((c) => c._id !== a.payload && c.name !== a.payload);
      })
      .addCase(checkHealth.fulfilled, (s, a) => {
        s.healthByConnection[a.payload.id] = a.payload.result;
      })
      .addCase(invokeConnection.fulfilled, (s, a) => {
        s.invokeByConnection[a.payload.id] = a.payload.result;
      })
      .addCase(invokeConnection.rejected, (s, a) => { s.error = a.payload || a.error.message; });
  },
});

export const { clearInvokeResult } = slice.actions;
export default slice.reducer;
