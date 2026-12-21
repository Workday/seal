import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchModels = createAsyncThunk(
  "models/fetchAll",
  async (status) => {
    const params = status ? `?status=${status}` : "";
    const response = await axios.get(`${API_URL}/models/list${params}`);
    return response.data;
  }
);

// Unified registry: models + agents (connections) in one normalized list,
// so A/B + Comparison selectors can cross-cut both.
export const fetchRegistrySubjects = createAsyncThunk(
  "models/fetchRegistrySubjects",
  async (kind) => {
    const params = kind ? `?kind=${kind}` : "";
    const response = await axios.get(`${API_URL}/registry/subjects${params}`);
    return response.data?.subjects ?? [];
  }
);

export const registerModel = createAsyncThunk(
  "models/register",
  async (payload) => {
    const response = await axios.post(`${API_URL}/models/register`, payload);
    return response.data;
  }
);

export const deprecateModel = createAsyncThunk(
  "models/deprecate",
  async ({ modelName, version }) => {
    const response = await axios.put(
      `${API_URL}/models/${modelName}/${version}/deprecate`
    );
    return response.data;
  }
);

// Owner or admin only; the server enforces it and returns 403 otherwise.
export const deleteModel = createAsyncThunk(
  "models/delete",
  async ({ modelName, version }, { rejectWithValue }) => {
    try {
      const response = await axios.delete(`${API_URL}/models/registry/entry`, {
        params: { model_name: modelName, version },
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

export const fetchModelHealth = createAsyncThunk(
  "models/fetchHealth",
  async (modelName) => {
    const response = await axios.get(
      `${API_URL}/models/${encodeURIComponent(modelName)}/health`
    );
    return response.data;
  }
);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitForJob(jobId) {
  const deadline = Date.now() + 15 * 60 * 1000;
  while (Date.now() < deadline) {
    await sleep(2000);
    const poll = await axios.get(`${API_URL}/models/compare-jobs/${jobId}`);
    const data = poll.data;
    if (data?.status === "completed" || data?.status === "cancelled") {
      return data.result || data;
    }
    if (data?.status === "failed") {
      throw new Error(data.error || "Job failed");
    }
  }
  throw new Error("Timed out waiting for model scoring to finish.");
}

export const compareModels = createAsyncThunk(
  "models/compare",
  async (payload) => {
    const response = await axios.post(`${API_URL}/models/compare`, payload);
    const data = response.data;
    if (data?.status === "running" && data.job_id) {
      return waitForJob(data.job_id);
    }
    return data;
  }
);

export const createABTest = createAsyncThunk(
  "models/createABTest",
  async (payload) => {
    const response = await axios.post(`${API_URL}/models/ab_test`, payload);
    return response.data;
  }
);

export const fetchABTests = createAsyncThunk(
  "models/fetchABTests",
  async (status) => {
    const params = status ? `?status=${status}` : "";
    const response = await axios.get(`${API_URL}/models/ab_tests/list${params}`);
    return response.data;
  }
);

export const completeABTest = createAsyncThunk(
  "models/completeABTest",
  async (testName) => {
    const response = await axios.post(
      `${API_URL}/models/ab_test/${testName}/complete`
    );
    const data = response.data;
    if (data?.status === "running" && data.job_id) {
      return waitForJob(data.job_id);
    }
    return data;
  }
);

// Re-attach to an already-running complete job (e.g. after a page refresh)
// instead of POSTing /complete again, which would kick off a second,
// duplicate job for the same test.
export const resumeABTestJob = createAsyncThunk(
  "models/resumeABTestJob",
  async ({ jobId }) => waitForJob(jobId)
);

// Cooperative stop: signals the running job to cancel at its next
// checkpoint. Does not itself wait for the job — the resume/complete
// thunk's own polling (already in flight) will see the "cancelled" result.
export const cancelABTest = createAsyncThunk(
  "models/cancelABTest",
  async (testName) => {
    const response = await axios.post(`${API_URL}/models/ab_test/${testName}/cancel`);
    return response.data;
  }
);

const modelSlice = createSlice({
  name: "models",
  initialState: {
    models: [],
    subjects: [], // unified models + agents (registry)
    health: null,
    comparison: null,
    comparing: false,
    abTests: [],
    completingTest: null,
    cancellingTest: null,
    status: "idle",
    error: null,
  },
  reducers: {
    clearComparison(state) {
      state.comparison = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(fetchModels.pending, (state) => {
        state.status = "loading";
      })
      .addCase(fetchModels.fulfilled, (state, action) => {
        state.status = "succeeded";
        // /models/list returns {models: [...]}; older callers may pass the
        // array directly. Accept both — components expect state.models to
        // be an array.
        const p = action.payload;
        if (Array.isArray(p)) {
          state.models = p;
        } else if (Array.isArray(p?.models)) {
          state.models = p.models;
        } else {
          state.models = [];
        }
      })
      .addCase(fetchModels.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(fetchModelHealth.pending, (state) => {
        state.health = null;
      })
      .addCase(fetchModelHealth.fulfilled, (state, action) => {
        state.health = action.payload;
      })
      .addCase(compareModels.pending, (state) => {
        state.comparing = true;
        state.error = null;
      })
      .addCase(compareModels.fulfilled, (state, action) => {
        state.comparing = false;
        state.comparison = action.payload;
      })
      .addCase(compareModels.rejected, (state, action) => {
        state.comparing = false;
        state.error = action.error.message;
      })
      .addCase(fetchABTests.fulfilled, (state, action) => {
        const p = action.payload;
        if (Array.isArray(p)) {
          state.abTests = p;
        } else if (Array.isArray(p?.tests)) {
          state.abTests = p.tests;
        } else if (Array.isArray(p?.ab_tests)) {
          state.abTests = p.ab_tests;
        } else {
          state.abTests = [];
        }
      })
      .addCase(createABTest.rejected, (state, action) => {
        state.error = action.error.message;
      })
      .addCase(completeABTest.pending, (state, action) => {
        state.completingTest = action.meta.arg;
        state.error = null;
      })
      .addCase(completeABTest.fulfilled, (state, action) => {
        state.completingTest = null;
        if (action.payload?.error) {
          state.error = action.payload.error;
        }
      })
      .addCase(completeABTest.rejected, (state, action) => {
        state.completingTest = null;
        state.error = action.error.message;
      })
      .addCase(resumeABTestJob.pending, (state, action) => {
        state.completingTest = action.meta.arg.testName;
      })
      .addCase(resumeABTestJob.fulfilled, (state, action) => {
        state.completingTest = null;
        if (action.payload?.error) {
          state.error = action.payload.error;
        }
      })
      .addCase(resumeABTestJob.rejected, (state, action) => {
        state.completingTest = null;
        state.error = action.error.message;
      })
      .addCase(cancelABTest.pending, (state, action) => {
        state.cancellingTest = action.meta.arg;
      })
      .addCase(cancelABTest.fulfilled, (state) => {
        state.cancellingTest = null;
      })
      .addCase(cancelABTest.rejected, (state, action) => {
        state.cancellingTest = null;
        state.error = action.error.message;
      })
      .addCase(fetchRegistrySubjects.fulfilled, (state, action) => {
        state.subjects = Array.isArray(action.payload) ? action.payload : [];
      });
  },
});

export const { clearComparison } = modelSlice.actions;
export default modelSlice.reducer;
