import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// --- Question sets (reuses existing ground-truth question sets) ---
export const fetchLoadTestQuestionSets = createAsyncThunk(
  "loadTest/fetchQuestionSets",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/api/load-tests/question-sets`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- List ---
export const fetchLoadTests = createAsyncThunk(
  "loadTest/fetchLoadTests",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/api/load-tests`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Detail ---
export const fetchLoadTest = createAsyncThunk(
  "loadTest/fetchLoadTest",
  async (loadTestId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/api/load-tests/${loadTestId}`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Create ---
export const createLoadTest = createAsyncThunk(
  "loadTest/createLoadTest",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/api/load-tests`, payload);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Poll ---
export const pollLoadTest = createAsyncThunk(
  "loadTest/pollLoadTest",
  async (loadTestId, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/api/load-tests/${loadTestId}/poll`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Cancel ---
export const cancelLoadTest = createAsyncThunk(
  "loadTest/cancelLoadTest",
  async (loadTestId, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/api/load-tests/${loadTestId}/cancel`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Delete (owner or admin only; the server enforces it) ---
export const deleteLoadTest = createAsyncThunk(
  "loadTest/deleteLoadTest",
  async (loadTestId, { rejectWithValue }) => {
    try {
      const response = await axios.delete(`${API_URL}/api/load-tests/${loadTestId}`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

function upsertLoadTest(list, updated) {
  const idx = list.findIndex((t) => t.load_test_id === updated.load_test_id);
  if (idx === -1) return [updated, ...list];
  const next = [...list];
  next[idx] = updated;
  return next;
}

const loadTestSlice = createSlice({
  name: "loadTest",
  initialState: {
    items: [],
    current: null,
    questionSets: [],
    status: "idle",
    questionSetsStatus: "idle",
    createStatus: "idle",
    error: null,
  },
  reducers: {
    clearCurrentLoadTest: (state) => {
      state.current = null;
    },
    clearLoadTestError: (state) => {
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchLoadTestQuestionSets.pending, (state) => {
        state.questionSetsStatus = "loading";
      })
      .addCase(fetchLoadTestQuestionSets.fulfilled, (state, action) => {
        state.questionSetsStatus = "succeeded";
        state.questionSets = action.payload || [];
      })
      .addCase(fetchLoadTestQuestionSets.rejected, (state, action) => {
        state.questionSetsStatus = "failed";
        state.error = action.payload;
      })
      .addCase(fetchLoadTests.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchLoadTests.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.items = action.payload || [];
      })
      .addCase(fetchLoadTests.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(fetchLoadTest.fulfilled, (state, action) => {
        state.current = action.payload;
      })
      .addCase(createLoadTest.pending, (state) => {
        state.createStatus = "loading";
      })
      .addCase(createLoadTest.fulfilled, (state, action) => {
        state.createStatus = "succeeded";
        state.items = upsertLoadTest(state.items, action.payload);
      })
      .addCase(createLoadTest.rejected, (state, action) => {
        state.createStatus = "failed";
        state.error = action.payload;
      })
      .addCase(pollLoadTest.fulfilled, (state, action) => {
        state.items = upsertLoadTest(state.items, action.payload);
        if (state.current?.load_test_id === action.payload.load_test_id) {
          state.current = action.payload;
        }
      })
      .addCase(cancelLoadTest.fulfilled, (state, action) => {
        state.items = upsertLoadTest(state.items, action.payload);
        if (state.current?.load_test_id === action.payload.load_test_id) {
          state.current = action.payload;
        }
      })
      .addCase(deleteLoadTest.fulfilled, (state, action) => {
        const deletedId = action.meta.arg;
        state.items = state.items.filter((t) => t.load_test_id !== deletedId);
        if (state.current?.load_test_id === deletedId) {
          state.current = null;
        }
      });
  },
});

export const { clearCurrentLoadTest, clearLoadTestError } = loadTestSlice.actions;
export default loadTestSlice.reducer;
