import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

// --- List all judge runs (summary, no per-trace results) ---
export const fetchJudgeRuns = createAsyncThunk(
  "judge/fetchRuns",
  async (limit, { rejectWithValue }) => {
    const resolvedLimit = limit ?? 50;
    try {
      const response = await axios.get(`${API_URL}/llm-judge/runs?limit=${resolvedLimit}`);
      return response.data?.runs ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Get a single run with per-trace results ---
export const fetchJudgeRunDetail = createAsyncThunk(
  "judge/fetchRunDetail",
  async (runId, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/llm-judge/runs/${runId}`);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// iter-192: Monthly Trajectory tab thunks
export const fetchMonthlyTrajectory = createAsyncThunk(
  "judge/fetchMonthlyTrajectory",
  async ({ source_tag = "magneto-prod" } = {}, { rejectWithValue }) => {
    try {
      const r = await axios.get(
        `${API_URL}/llm-judge/monthly-trajectory?source_tag=${encodeURIComponent(source_tag)}`
      );
      return r.data;
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

export const fetchMulticriteriaTrajectory = createAsyncThunk(
  "judge/fetchMulticriteriaTrajectory",
  async ({ source_tag = "magneto-prod", rubric_set_name = "seller_companion_v1" } = {}, { rejectWithValue }) => {
    try {
      const r = await axios.get(
        `${API_URL}/llm-judge/multicriteria-trajectory?source_tag=${encodeURIComponent(source_tag)}&rubric_set_name=${encodeURIComponent(rubric_set_name)}`
      );
      return r.data;
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

// Available source_tags (with run counts) so the trajectory picker is a
// dropdown, not a free-text field the user must remember + type.
export const fetchSourceTags = createAsyncThunk(
  "judge/fetchSourceTags",
  async (_, { rejectWithValue }) => {
    try {
      const r = await axios.get(`${API_URL}/llm-judge/source-tags`);
      return r.data?.source_tags ?? [];
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

// Collection→dataset catalog: users pick "the collection I added data to"
// (a folder), then the dataset within it — instead of typing an internal
// source_tag. Each collection holds trace datasets (judge trajectory) and/or
// Q&A datasets (Eval Studio).
export const fetchCollections = createAsyncThunk(
  "judge/fetchCollections",
  async (_, { rejectWithValue }) => {
    try {
      const r = await axios.get(`${API_URL}/llm-judge/collections`);
      return r.data?.collections ?? [];
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

export const fetchCalibration = createAsyncThunk(
  "judge/fetchCalibration",
  async ({ source_tag = "magneto-prod", rubric_set_name = "seller_companion_v1", threshold = 0.50 } = {}, { rejectWithValue }) => {
    try {
      const url = `${API_URL}/llm-judge/calibration?source_tag=${encodeURIComponent(source_tag)}&rubric_set_name=${encodeURIComponent(rubric_set_name)}&threshold=${threshold}`;
      const r = await axios.get(url);
      return r.data;
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

export const triggerMonthlyImport = createAsyncThunk(
  "judge/triggerMonthlyImport",
  async (params, { rejectWithValue }) => {
    try {
      const r = await axios.post(`${API_URL}/traces/import-monthly`, params);
      return r.data;
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

export const triggerMulticriteriaSweep = createAsyncThunk(
  "judge/triggerMulticriteriaSweep",
  async (params, { rejectWithValue }) => {
    try {
      const r = await axios.post(`${API_URL}/llm-judge/sweep-multicriteria`, params);
      return r.data;
    } catch (e) { return rejectWithValue(e.response?.data || e.message); }
  }
);

// --- Bulk-score traces (import_id or trace_ids) against a criterion or rubric ---
export const scoreTraces = createAsyncThunk(
  "judge/scoreTraces",
  async (params, { rejectWithValue }) => {
    try {
      const body = {
        criterion: params.criterion,
        run_name: params.runName,
        model: params.model,
        judge_prompt: params.judgePrompt,
      };
      if (params.importId) body.import_id = params.importId;
      if (params.traceIds) body.trace_ids = params.traceIds;
      if (params.limit != null) body.limit = params.limit;
      if (params.rubric) body.rubric = params.rubric;

      const response = await axios.post(
        `${API_URL}/llm-judge/score-traces`,
        body,
        { timeout: 600000 } // 10 min — judge sweeps can run long
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- Ad-hoc single-pair scoring ---
export const scoreSingle = createAsyncThunk(
  "judge/scoreSingle",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/llm-judge/score`, {
        request: params.request,
        response: params.response,
        criterion: params.criterion,
        model: params.model,
        judge_prompt: params.judgePrompt,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-020 Decision #6 extension: judge-vs-judge inter-annotator agreement ---
export const scoreAgreement = createAsyncThunk(
  "judge/scoreAgreement",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/llm-judge/agreement`,
        {
          request: params.request,
          response: params.response,
          criterion: params.criterion,
          models: params.models,
          n_samples_per_model: params.nSamplesPerModel ?? 1,
          temperature: params.temperature ?? 0.0,
          pass_threshold: params.passThreshold ?? 0.5,
        },
        { timeout: 180000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-020 Decision #6: judge reliability (N-sample variance) ---
export const scoreReliability = createAsyncThunk(
  "judge/scoreReliability",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/llm-judge/reliability`,
        {
          request: params.request,
          response: params.response,
          criterion: params.criterion,
          model: params.model,
          n_samples: params.nSamples ?? 5,
          temperature: params.temperature ?? 0.7,
        },
        { timeout: 120000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 Phase 1 faithfulness scoring ---
export const scoreFaithfulness = createAsyncThunk(
  "judge/scoreFaithfulness",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/faithfulness/score`, {
        request: params.request,
        response: params.response,
        context: params.context,
        model: params.model,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 Phase 1 Future: auto-populate context from trace's RETRIEVER spans ---
export const fetchTraceContext = createAsyncThunk(
  "judge/fetchTraceContext",
  async (traceId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/trace-context/${encodeURIComponent(traceId)}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 hallucination scoring (contradiction-specific) ---
export const scoreHallucination = createAsyncThunk(
  "judge/scoreHallucination",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/hallucination/score`, {
        request: params.request,
        response: params.response,
        context: params.context,
        model: params.model,
        mode: params.mode || "contradictions",
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 Phase 3 Decision #4: hierarchical claim verification ---
export const scoreHierarchicalFaithfulness = createAsyncThunk(
  "judge/scoreHierarchicalFaithfulness",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/hierarchical-faithfulness/score`,
        {
          request: params.request,
          response: params.response,
          context: params.context,
          model: params.model,
          level_weights: params.levelWeights,
        },
        { timeout: 120000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 Decision #3 context precision scoring ---
export const scoreContextPrecision = createAsyncThunk(
  "judge/scoreContextPrecision",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/context-precision/score`, {
        question: params.question,
        context: params.context,
        model: params.model,
      });
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-019 batch: score an import's traces and write to eval_collection ---
export const evaluateImportFaithfulness = createAsyncThunk(
  "judge/evaluateImportFaithfulness",
  async (params, { rejectWithValue }) => {
    try {
      const body = {};
      if (params.maxTraces != null) body.max_traces = params.maxTraces;
      if (params.hallucinationMode) body.hallucination_mode = params.hallucinationMode;
      if (params.includePrecision != null)
        body.include_precision = params.includePrecision;
      if (params.model) body.model = params.model;
      if (params.userName) body.user_name = params.userName;

      const response = await axios.post(
        `${API_URL}/trace-imports/${encodeURIComponent(params.importId)}/evaluate-faithfulness`,
        body,
        { timeout: 600000 } // 10 min — batch can be long per-trace
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-020 Phase 2: evaluation templates library ---
export const fetchTemplates = createAsyncThunk(
  "judge/fetchTemplates",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/llm-judge/templates`);
      return response.data?.templates ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const createTemplate = createAsyncThunk(
  "judge/createTemplate",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(`${API_URL}/llm-judge/templates`, payload);
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const updateTemplate = createAsyncThunk(
  "judge/updateTemplate",
  async ({ id, payload }, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/llm-judge/templates/${id}`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deleteTemplate = createAsyncThunk(
  "judge/deleteTemplate",
  async (id, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/llm-judge/templates/${id}`);
      return id;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-020 Phase 3: judge prompt versions (A/B) ---
export const fetchPromptVersions = createAsyncThunk(
  "judge/fetchPromptVersions",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/llm-judge/prompt-versions`);
      return response.data?.prompt_versions ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const createPromptVersion = createAsyncThunk(
  "judge/createPromptVersion",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/llm-judge/prompt-versions`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const updatePromptVersion = createAsyncThunk(
  "judge/updatePromptVersion",
  async ({ id, payload }, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/llm-judge/prompt-versions/${id}`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const deletePromptVersion = createAsyncThunk(
  "judge/deletePromptVersion",
  async (id, { rejectWithValue }) => {
    try {
      await axios.delete(`${API_URL}/llm-judge/prompt-versions/${id}`);
      return id;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const comparePromptVersions = createAsyncThunk(
  "judge/comparePromptVersions",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/llm-judge/prompt-versions/compare`,
        {
          import_id: params.importId,
          version_a_id: params.versionAId,
          version_b_id: params.versionBId,
          criterion: params.criterion,
          max_traces: params.maxTraces ?? 20,
          model: params.model,
          pass_threshold: params.passThreshold ?? 0.5,
        },
        { timeout: 600000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-021 Phase 1: agent tool-correctness metric ---
export const scoreToolCorrectness = createAsyncThunk(
  "judge/scoreToolCorrectness",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/agent-eval/tool-correctness`,
        {
          trace_id: params.traceId,
          allowed_tools: params.allowedTools,
          model: params.model,
          persist: params.persist ?? true,
        },
        { timeout: 120000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- ADR-021 Phase 1: agent task-completion metric ---
export const scoreTaskCompletion = createAsyncThunk(
  "judge/scoreTaskCompletion",
  async (params, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/agent-eval/task-completion`,
        {
          trace_id: params.traceId,
          expected_outcome: params.expectedOutcome,
          model: params.model,
          persist: params.persist ?? true,
        },
        { timeout: 120000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-021 Phase 3 — multi-step reasoning quality
export const scoreReasoningQuality = createAsyncThunk(
  "judge/scoreReasoningQuality",
  async ({ traceId, model, persist = true } = {}, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/agent-eval/reasoning-quality`,
        { trace_id: traceId, model, persist },
        { timeout: 120000 }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// ADR-021 Phase 2 — aggregate agent eval runs for the monitoring dashboard
export const fetchAgentEvalSummary = createAsyncThunk(
  "judge/fetchAgentEvalSummary",
  async ({ windowDays = 7 } = {}, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/agent-eval/summary?window_days=${windowDays}`
      );
      return response.data ?? null;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// --- List imports (shared endpoint — reuse for the "pick import" dropdown) ---
export const fetchImportsForJudge = createAsyncThunk(
  "judge/fetchImports",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/traces/imports`);
      return response.data?.imports ?? response.data ?? [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const judgeSlice = createSlice({
  name: "judge",
  initialState: {
    runs: [],
    selectedRun: null,
    imports: [],
    templates: [],
    templatesLoaded: false,
    promptVersions: [],
    promptVersionsLoaded: false,
    promptCompareRunning: false,
    promptCompareResult: null,
    loading: false,
    detailLoading: false,
    sweepRunning: false,
    singleResult: null,
    faithResult: null,
    hallResult: null,
    precisionResult: null,
    precisionRunning: false,
    hierarchicalResult: null,
    hierarchicalRunning: false,
    importEvalRunning: false,
    importEvalResult: null,
    reliabilityResult: null,
    reliabilityRunning: false,
    agreementResult: null,
    agreementRunning: false,
    traceContext: null,
    traceContextLoading: false,
    lastSweepResult: null,
    // ADR-021 agent evaluation
    toolCorrectnessResult: null,
    toolCorrectnessRunning: false,
    taskCompletionResult: null,
    taskCompletionRunning: false,
    reasoningQualityResult: null,
    reasoningQualityRunning: false,
    agentEvalSummary: null,
    agentEvalSummaryLoading: false,
    // Collection→dataset catalog for the trajectory picker
    collections: [],
    collectionsLoading: false,
    error: null,
  },
  reducers: {
    clearJudgeError: (state) => {
      state.error = null;
    },
    clearSelectedJudgeRun: (state) => {
      state.selectedRun = null;
    },
    clearSingleResult: (state) => {
      state.singleResult = null;
    },
    clearFaithResult: (state) => {
      state.faithResult = null;
    },
    clearHallResult: (state) => {
      state.hallResult = null;
    },
    clearPrecisionResult: (state) => {
      state.precisionResult = null;
    },
    clearHierarchicalResult: (state) => {
      state.hierarchicalResult = null;
    },
    clearImportEvalResult: (state) => {
      state.importEvalResult = null;
    },
    clearReliabilityResult: (state) => {
      state.reliabilityResult = null;
    },
    clearAgreementResult: (state) => {
      state.agreementResult = null;
    },
    clearTraceContext: (state) => {
      state.traceContext = null;
      state.traceContextLoading = false;
    },
    clearPromptCompareResult: (state) => {
      state.promptCompareResult = null;
    },
    clearAgentEvalResults: (state) => {
      state.toolCorrectnessResult = null;
      state.taskCompletionResult = null;
      state.reasoningQualityResult = null;
    },
  },
  extraReducers: (builder) => {
    builder
      // Runs list
      .addCase(fetchJudgeRuns.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchJudgeRuns.fulfilled, (state, action) => {
        state.loading = false;
        state.runs = action.payload;
      })
      .addCase(fetchJudgeRuns.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      // Run detail
      .addCase(fetchJudgeRunDetail.pending, (state) => {
        state.detailLoading = true;
        state.selectedRun = null;
        state.error = null;
      })
      .addCase(fetchJudgeRunDetail.fulfilled, (state, action) => {
        state.detailLoading = false;
        state.selectedRun = action.payload;
      })
      .addCase(fetchJudgeRunDetail.rejected, (state, action) => {
        state.detailLoading = false;
        state.error = action.payload;
      })
      // Collection→dataset catalog
      .addCase(fetchCollections.pending, (state) => {
        state.collectionsLoading = true;
      })
      .addCase(fetchCollections.fulfilled, (state, action) => {
        state.collectionsLoading = false;
        state.collections = action.payload;
      })
      .addCase(fetchCollections.rejected, (state, action) => {
        state.collectionsLoading = false;
        state.error = action.payload;
      })
      // Bulk sweep
      .addCase(scoreTraces.pending, (state) => {
        state.sweepRunning = true;
        state.error = null;
      })
      .addCase(scoreTraces.fulfilled, (state, action) => {
        state.sweepRunning = false;
        state.lastSweepResult = action.payload;
      })
      .addCase(scoreTraces.rejected, (state, action) => {
        state.sweepRunning = false;
        state.error = action.payload;
      })
      // Single pair
      .addCase(scoreSingle.fulfilled, (state, action) => {
        state.singleResult = action.payload;
      })
      .addCase(scoreSingle.rejected, (state, action) => {
        state.error = action.payload;
      })
      // Faithfulness
      .addCase(scoreFaithfulness.fulfilled, (state, action) => {
        state.faithResult = action.payload;
      })
      .addCase(scoreFaithfulness.rejected, (state, action) => {
        state.error = action.payload;
      })
      // Hallucination
      .addCase(scoreHallucination.fulfilled, (state, action) => {
        state.hallResult = action.payload;
      })
      .addCase(scoreHallucination.rejected, (state, action) => {
        state.error = action.payload;
      })
      // Context precision (ADR-019 Decision #3)
      .addCase(scoreContextPrecision.pending, (state) => {
        state.precisionRunning = true;
        state.precisionResult = null;
      })
      .addCase(scoreContextPrecision.fulfilled, (state, action) => {
        state.precisionRunning = false;
        state.precisionResult = action.payload;
      })
      .addCase(scoreContextPrecision.rejected, (state, action) => {
        state.precisionRunning = false;
        state.error = action.payload;
      })
      // Hierarchical claim verification (ADR-019 Phase 3 Decision #4)
      .addCase(scoreHierarchicalFaithfulness.pending, (state) => {
        state.hierarchicalRunning = true;
        state.hierarchicalResult = null;
      })
      .addCase(scoreHierarchicalFaithfulness.fulfilled, (state, action) => {
        state.hierarchicalRunning = false;
        state.hierarchicalResult = action.payload;
      })
      .addCase(scoreHierarchicalFaithfulness.rejected, (state, action) => {
        state.hierarchicalRunning = false;
        state.error = action.payload;
      })
      // ADR-019 batch eval of an import (writes to eval_collection)
      .addCase(evaluateImportFaithfulness.pending, (state) => {
        state.importEvalRunning = true;
        state.importEvalResult = null;
      })
      .addCase(evaluateImportFaithfulness.fulfilled, (state, action) => {
        state.importEvalRunning = false;
        state.importEvalResult = action.payload;
      })
      .addCase(evaluateImportFaithfulness.rejected, (state, action) => {
        state.importEvalRunning = false;
        state.error = action.payload;
        state.importEvalResult = { error: action.payload };
      })
      // Reliability
      .addCase(scoreReliability.pending, (state) => {
        state.reliabilityRunning = true;
        state.reliabilityResult = null;
      })
      .addCase(scoreReliability.fulfilled, (state, action) => {
        state.reliabilityRunning = false;
        state.reliabilityResult = action.payload;
      })
      .addCase(scoreReliability.rejected, (state, action) => {
        state.reliabilityRunning = false;
        state.error = action.payload;
      })
      // Inter-judge agreement (ADR-020 #6 extension)
      .addCase(scoreAgreement.pending, (state) => {
        state.agreementRunning = true;
        state.agreementResult = null;
      })
      .addCase(scoreAgreement.fulfilled, (state, action) => {
        state.agreementRunning = false;
        state.agreementResult = action.payload;
      })
      .addCase(scoreAgreement.rejected, (state, action) => {
        state.agreementRunning = false;
        state.error = action.payload;
      })
      // Trace retrieval context (ADR-019 auto-populate)
      .addCase(fetchTraceContext.pending, (state) => {
        state.traceContextLoading = true;
        state.traceContext = null;
      })
      .addCase(fetchTraceContext.fulfilled, (state, action) => {
        state.traceContextLoading = false;
        state.traceContext = action.payload;
      })
      .addCase(fetchTraceContext.rejected, (state) => {
        state.traceContextLoading = false;
        state.traceContext = null;
      })
      // Imports
      .addCase(fetchImportsForJudge.fulfilled, (state, action) => {
        state.imports = action.payload;
      })
      // Templates
      .addCase(fetchTemplates.fulfilled, (state, action) => {
        state.templates = action.payload;
        state.templatesLoaded = true;
      })
      .addCase(createTemplate.fulfilled, (state, action) => {
        state.templates = [...state.templates, action.payload];
      })
      .addCase(updateTemplate.fulfilled, (state, action) => {
        state.templates = state.templates.map((t) =>
          t._id === action.payload._id ? action.payload : t
        );
      })
      .addCase(deleteTemplate.fulfilled, (state, action) => {
        state.templates = state.templates.filter((t) => t._id !== action.payload);
      })
      // Prompt versions (ADR-020 Phase 3)
      .addCase(fetchPromptVersions.fulfilled, (state, action) => {
        state.promptVersions = action.payload;
        state.promptVersionsLoaded = true;
      })
      .addCase(createPromptVersion.fulfilled, (state, action) => {
        state.promptVersions = [action.payload, ...state.promptVersions];
      })
      .addCase(updatePromptVersion.fulfilled, (state, action) => {
        state.promptVersions = state.promptVersions.map((v) =>
          v._id === action.payload._id ? action.payload : v
        );
      })
      .addCase(deletePromptVersion.fulfilled, (state, action) => {
        state.promptVersions = state.promptVersions.filter(
          (v) => v._id !== action.payload
        );
      })
      .addCase(comparePromptVersions.pending, (state) => {
        state.promptCompareRunning = true;
        state.promptCompareResult = null;
      })
      .addCase(comparePromptVersions.fulfilled, (state, action) => {
        state.promptCompareRunning = false;
        state.promptCompareResult = action.payload;
      })
      .addCase(comparePromptVersions.rejected, (state, action) => {
        state.promptCompareRunning = false;
        state.error = action.payload;
      })
      // ADR-021: tool correctness
      .addCase(scoreToolCorrectness.pending, (state) => {
        state.toolCorrectnessRunning = true;
        state.toolCorrectnessResult = null;
        state.error = null;
      })
      .addCase(scoreToolCorrectness.fulfilled, (state, action) => {
        state.toolCorrectnessRunning = false;
        state.toolCorrectnessResult = action.payload;
      })
      .addCase(scoreToolCorrectness.rejected, (state, action) => {
        state.toolCorrectnessRunning = false;
        state.error = action.payload;
      })
      // ADR-021: task completion
      .addCase(scoreTaskCompletion.pending, (state) => {
        state.taskCompletionRunning = true;
        state.taskCompletionResult = null;
        state.error = null;
      })
      .addCase(scoreTaskCompletion.fulfilled, (state, action) => {
        state.taskCompletionRunning = false;
        state.taskCompletionResult = action.payload;
      })
      .addCase(scoreTaskCompletion.rejected, (state, action) => {
        state.taskCompletionRunning = false;
        state.error = action.payload;
      })
      // ADR-021 Phase 3: reasoning quality
      .addCase(scoreReasoningQuality.pending, (state) => {
        state.reasoningQualityRunning = true;
        state.reasoningQualityResult = null;
        state.error = null;
      })
      .addCase(scoreReasoningQuality.fulfilled, (state, action) => {
        state.reasoningQualityRunning = false;
        state.reasoningQualityResult = action.payload;
      })
      .addCase(scoreReasoningQuality.rejected, (state, action) => {
        state.reasoningQualityRunning = false;
        state.error = action.payload;
      })
      // ADR-021 Phase 2: agent eval summary for monitoring
      .addCase(fetchAgentEvalSummary.pending, (state) => {
        state.agentEvalSummaryLoading = true;
      })
      .addCase(fetchAgentEvalSummary.fulfilled, (state, action) => {
        state.agentEvalSummaryLoading = false;
        state.agentEvalSummary = action.payload;
      })
      .addCase(fetchAgentEvalSummary.rejected, (state) => {
        state.agentEvalSummaryLoading = false;
      });
  },
});

export const {
  clearJudgeError,
  clearSelectedJudgeRun,
  clearSingleResult,
  clearFaithResult,
  clearHallResult,
  clearPrecisionResult,
  clearHierarchicalResult,
  clearImportEvalResult,
  clearReliabilityResult,
  clearAgreementResult,
  clearTraceContext,
  clearPromptCompareResult,
  clearAgentEvalResults,
} = judgeSlice.actions;
export default judgeSlice.reducer;
