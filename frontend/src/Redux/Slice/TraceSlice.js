import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// --- Experiment Discovery ---

export const fetchExperiments = createAsyncThunk(
  "traces/fetchExperiments",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/traces/experiments`);
      return response.data?.experiments ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Search Traces (live from Databricks) ---

export const searchTraces = createAsyncThunk(
  "traces/searchTraces",
  async (params, { rejectWithValue }) => {
    try {
      const body = {
        experiment_ids: params.experimentIds,
        max_results: params.maxResults || 50,
      };
      if (params.filterString) body.filter_string = params.filterString;
      if (params.durationMinMs != null) body.duration_min_ms = params.durationMinMs;
      if (params.durationMaxMs != null) body.duration_max_ms = params.durationMaxMs;
      if (params.timeFrom) body.time_from = params.timeFrom;
      if (params.timeTo) body.time_to = params.timeTo;
      if (params.sampleSize != null) body.sample_size = params.sampleSize;
      if (params.sampleSeed != null) body.sample_seed = params.sampleSeed;
      const response = await axios.post(`${API_URL}/traces/search`, body);
      return response.data?.traces ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Import Traces into SEAL ---

export const importTraces = createAsyncThunk(
  "traces/importTraces",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/traces/import`, params);
      const { task_id } = response.data;
      if (!task_id) return response.data; // Direct result (no background task)

      // Poll until background task completes
      const poll = async () => {
        for (let i = 0; i < 120; i++) { // up to ~10 min
          await new Promise((r) => setTimeout(r, 5000));
          const status = await axios.get(
            `${API_URL}/get_job_run_staus?run_id=${task_id}`
          );
          const state = status.data?.state;
          if (state?.life_cycle_state === "TERMINATED") {
            if (state?.result_state === "SUCCESS") {
              // Fetch the final result from task store
              return status.data;
            }
            throw new Error("Import task failed");
          }
        }
        throw new Error("Import timed out");
      };
      return await poll();
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Upload & auto-detect (ADR-021 Phase 3) ---
// Posts a raw LangChain/LangSmith/OpenInference/MLflow JSON payload directly;
// backend detects the shape and persists to imported_traces.

export const detectTraceFormat = createAsyncThunk(
  "traces/detectTraceFormat",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/traces/detect-format`, { payload });
      return response.data?.format || "unknown";
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const importUploadedTraces = createAsyncThunk(
  "traces/importUploadedTraces",
  async ({ payload, importName, format }, { rejectWithValue }) => {
    try {
      const body = { payload };
      if (importName) body.import_name = importName;
      if (format) body.format = format;
      const response = await axios.post(`${API_URL}/traces/import-upload`, body);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Generic UC-table import (format selector: agentforce | mlflow_unified) ---

export const fetchUcFormats = createAsyncThunk(
  "traces/fetchUcFormats",
  async (_, { rejectWithValue }) => {
    try {
      const r = await axios.get(`${API_URL}/traces/uc-formats`);
      return r.data?.formats ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const ucDescribe = createAsyncThunk(
  "traces/ucDescribe",
  async ({ format, table, warehouseHttpPath }, { rejectWithValue }) => {
    try {
      const body = { format };
      if (table) body.table = table;
      if (warehouseHttpPath) body.warehouse_http_path = warehouseHttpPath;
      const r = await axios.post(`${API_URL}/traces/uc-describe`, body);
      return r.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const ucImport = createAsyncThunk(
  "traces/ucImport",
  async ({ format, table, limit, since, until, sourceTag, collectionId, importId, warehouseHttpPath }, { rejectWithValue }) => {
    try {
      const body = { format };
      if (table) body.table = table;
      if (limit || limit === 0) body.limit = limit;
      if (since) body.since = since;
      if (until) body.until = until;
      if (sourceTag) body.source_tag = sourceTag;
      if (collectionId) body.collection_id = collectionId;
      if (importId) body.import_id = importId;
      if (warehouseHttpPath) body.warehouse_http_path = warehouseHttpPath;
      const r = await axios.post(`${API_URL}/traces/uc-import`, body);
      return r.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const ucImportUpload = createAsyncThunk(
  "traces/ucImportUpload",
  async ({ file, format, sourceTag, collectionId, importId }, { rejectWithValue }) => {
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("format", format);
      if (sourceTag) form.append("source_tag", sourceTag);
      if (collectionId) form.append("collection_id", collectionId);
      if (importId) form.append("import_id", importId);
      const r = await axios.post(`${API_URL}/traces/uc-import-upload`, form, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      return r.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- List Import Batches ---

export const fetchImports = createAsyncThunk(
  "traces/fetchImports",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/traces/imports`);
      return response.data?.imports ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- List Imported Traces ---

export const fetchImportedTraces = createAsyncThunk(
  "traces/fetchImportedTraces",
  async ({ importId, limit = 100 } = {}, { rejectWithValue }) => {
    try {
      const params = new URLSearchParams();
      if (importId) params.append("import_id", importId);
      if (limit) params.append("limit", limit);
      const response = await axios.get(`${API_URL}/traces/list?${params}`);
      return response.data?.traces ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Get Single Trace Detail ---
// Tries imported trace (MongoDB) first, falls back to live Databricks fetch

export const fetchTraceDetail = createAsyncThunk(
  "traces/fetchTraceDetail",
  async (traceId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/traces/${encodeURIComponent(traceId)}`
      );
      return response.data;
    } catch (error) {
      // If not found in MongoDB (not imported yet), try live Databricks fetch
      if (error.response?.status === 404) {
        try {
          const liveResponse = await axios.get(
            `${API_URL}/traces/detail/${encodeURIComponent(traceId)}`
          );
          return liveResponse.data;
        } catch (liveError) {
          return rejectWithValue(liveError.response?.data || liveError.message);
        }
      }
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Convert to Ground Truth ---

export const convertToGroundTruth = createAsyncThunk(
  "traces/convertToGroundTruth",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/traces/convert-to-ground-truth`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Convert to Simulation Scenarios ---

export const convertToScenarios = createAsyncThunk(
  "traces/convertToScenarios",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/traces/convert-to-scenarios`,
        params
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const traceSlice = createSlice({
  name: "traces",
  initialState: {
    experiments: [],
    searchResults: [],
    imports: [],
    importedTraces: [],
    selectedTrace: null,
    loading: false,
    searchLoading: false,
    importLoading: false,
    error: null,
    lastImportResult: null,
    lastConvertResult: null,
    detectedFormat: null,
    detecting: false,
    // Generic UC-table import
    ucFormats: [],
    ucDescribeResult: null,
    ucDescribing: false,
    ucImporting: false,
    ucImportResult: null,
  },
  reducers: {
    clearTraceError: (state) => {
      state.error = null;
    },
    clearSelectedTrace: (state) => {
      state.selectedTrace = null;
    },
    clearSearchResults: (state) => {
      state.searchResults = [];
    },
    clearLastResults: (state) => {
      state.lastImportResult = null;
      state.lastConvertResult = null;
    },
    clearDetectedFormat: (state) => {
      state.detectedFormat = null;
    },
  },
  extraReducers: (builder) => {
    builder
      // Experiments
      .addCase(fetchExperiments.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchExperiments.fulfilled, (state, action) => {
        state.loading = false;
        state.experiments = action.payload;
      })
      .addCase(fetchExperiments.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Search
      .addCase(searchTraces.pending, (state) => {
        state.searchLoading = true;
        state.error = null;
      })
      .addCase(searchTraces.fulfilled, (state, action) => {
        state.searchLoading = false;
        state.searchResults = action.payload;
      })
      .addCase(searchTraces.rejected, (state, action) => {
        state.searchLoading = false;
        state.error = action.payload;
      })
      // Import
      .addCase(importTraces.pending, (state) => {
        state.importLoading = true;
        state.error = null;
      })
      .addCase(importTraces.fulfilled, (state, action) => {
        state.importLoading = false;
        state.lastImportResult = action.payload;
      })
      .addCase(importTraces.rejected, (state, action) => {
        state.importLoading = false;
        state.error = action.payload;
      })
      // Imports list
      .addCase(fetchImports.fulfilled, (state, action) => {
        state.imports = action.payload;
      })
      // Imported traces
      .addCase(fetchImportedTraces.pending, (state) => {
        state.loading = true;
      })
      .addCase(fetchImportedTraces.fulfilled, (state, action) => {
        state.loading = false;
        state.importedTraces = action.payload;
      })
      .addCase(fetchImportedTraces.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Trace detail
      .addCase(fetchTraceDetail.pending, (state) => {
        state.loading = true;
        state.selectedTrace = null;
        state.error = null;
      })
      .addCase(fetchTraceDetail.fulfilled, (state, action) => {
        state.loading = false;
        state.selectedTrace = action.payload;
      })
      .addCase(fetchTraceDetail.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Convert
      .addCase(convertToGroundTruth.pending, (state) => {
        state.importLoading = true;
      })
      .addCase(convertToGroundTruth.fulfilled, (state, action) => {
        state.importLoading = false;
        state.lastConvertResult = action.payload;
      })
      .addCase(convertToGroundTruth.rejected, (state, action) => {
        state.importLoading = false;
        state.error = action.payload;
      })
      .addCase(convertToScenarios.pending, (state) => {
        state.importLoading = true;
      })
      .addCase(convertToScenarios.fulfilled, (state, action) => {
        state.importLoading = false;
        state.lastConvertResult = action.payload;
      })
      .addCase(convertToScenarios.rejected, (state, action) => {
        state.importLoading = false;
        state.error = action.payload;
      })
      // Detect format (dry-run)
      .addCase(detectTraceFormat.pending, (state) => {
        state.detecting = true;
      })
      .addCase(detectTraceFormat.fulfilled, (state, action) => {
        state.detecting = false;
        state.detectedFormat = action.payload;
      })
      .addCase(detectTraceFormat.rejected, (state, action) => {
        state.detecting = false;
        state.error = action.payload;
      })
      // Upload import
      .addCase(importUploadedTraces.pending, (state) => {
        state.importLoading = true;
        state.error = null;
      })
      .addCase(importUploadedTraces.fulfilled, (state, action) => {
        state.importLoading = false;
        state.lastImportResult = action.payload;
      })
      .addCase(importUploadedTraces.rejected, (state, action) => {
        state.importLoading = false;
        state.error = action.payload;
      })
      // Generic UC-table import
      .addCase(fetchUcFormats.fulfilled, (state, action) => {
        state.ucFormats = action.payload;
      })
      .addCase(ucDescribe.pending, (state) => {
        state.ucDescribing = true;
        state.ucDescribeResult = null;
      })
      .addCase(ucDescribe.fulfilled, (state, action) => {
        state.ucDescribing = false;
        state.ucDescribeResult = action.payload;
      })
      .addCase(ucDescribe.rejected, (state, action) => {
        state.ucDescribing = false;
        const detail = action.payload?.detail
          || action.payload?.message
          || (typeof action.payload === "string" ? action.payload : null)
          || "Column preview failed — check server logs or warehouse access.";
        state.ucDescribeResult = { ok: false, detail };
      })
      .addCase(ucImport.pending, (state) => {
        state.ucImporting = true;
        state.ucImportResult = null;
        state.error = null;
      })
      .addCase(ucImport.fulfilled, (state, action) => {
        state.ucImporting = false;
        state.ucImportResult = action.payload;
      })
      .addCase(ucImport.rejected, (state, action) => {
        state.ucImporting = false;
        state.error = action.payload;
      })
      .addCase(ucImportUpload.pending, (state) => {
        state.ucImporting = true;
        state.ucImportResult = null;
        state.error = null;
      })
      .addCase(ucImportUpload.fulfilled, (state, action) => {
        state.ucImporting = false;
        state.ucImportResult = action.payload;
      })
      .addCase(ucImportUpload.rejected, (state, action) => {
        state.ucImporting = false;
        state.error = action.payload;
      });
  },
});

export const {
  clearTraceError,
  clearSelectedTrace,
  clearSearchResults,
  clearLastResults,
  clearDetectedFormat,
} = traceSlice.actions;
export default traceSlice.reducer;
