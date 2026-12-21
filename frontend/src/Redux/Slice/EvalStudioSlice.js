import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const API_URL = import.meta.env.VITE_API_URL;

export const fetchEvaluation = createAsyncThunk(
  "evaluation/fetchEvaluation",
  async (phase, { rejectWithValue }) => {
    try {
      const url =
        phase && phase !== "all"
          ? `${API_URL}/evaluation/get_evaluation_list?phase=${encodeURIComponent(
              phase
            )}`
          : `${API_URL}/evaluation/get_evaluation_list`;
      const response = await axios.get(url);
      return Array.isArray(response.data) ? response.data : [];
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// The phase this deployment stamps on new evaluations, so the Studio can open
// on the matching filter instead of always starting on Dev.
export const fetchLifecycleDefault = createAsyncThunk(
  "evaluation/fetchLifecycleDefault",
  async () => {
    const response = await axios.get(`${API_URL}/evaluation/lifecycle_default`);
    return response.data?.default_phase || "development";
  }
);

export const fetchConnections = createAsyncThunk(
  "evaluation/fetchConnections",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/evaluation/get_connections`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

// Deprecated alias — use fetchConnections instead
export const fetchTargetSystem = fetchConnections;

export const fetchQuestionSet = createAsyncThunk(
  "evaluation/fetchQuestionSet",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/groundtruth_generation/get_question_set`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);
export const fetchEvalutionSuiteList = createAsyncThunk(
  "evaluation/fetchEvalutionSuiteList",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/evaluation/list_suite`);
      return response?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);
export const fetchTopicList = createAsyncThunk(
  "evaluation/list_topics",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(`${API_URL}/evaluation/list_topics`);
      return response?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);
// Persist the "Add connection" form as a custom_http connection; the saved
// name then shows up in fetchConnections and can be picked for evaluations.
export const saveConnection = createAsyncThunk(
  "evaluation/saveConnection",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/save_connection`,
        payload,
        { headers: { "Content-Type": "application/json" } }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

// TEST button on a registered connection: the backend invokes it by name
// with the sample agent_inputs and returns the parsed response.
export const testSavedConnection = createAsyncThunk(
  "evaluation/testSavedConnection",
  async ({ name }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/test_saved_connection`,
        { name },
        { headers: { "Content-Type": "application/json" } }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

// Registered Connections list: [{name, url, connection_type}].
export const fetchConnectionDetails = createAsyncThunk(
  "evaluation/fetchConnectionDetails",
  async (_, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/evaluation/get_connection_details`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

// "Generate from endpoint": discover the endpoint's input fields and a
// suggested body template ({found, source, fields, suggested_template}).
export const fetchConnectionSchema = createAsyncThunk(
  "evaluation/fetchConnectionSchema",
  async ({ url }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/connection_schema`,
        { url },
        { headers: { "Content-Type": "application/json" } }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

// Delete button on a registered connection: remove it by name.
export const deleteConnection = createAsyncThunk(
  "evaluation/deleteConnection",
  async ({ name }, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/delete_connection`,
        { name },
        { headers: { "Content-Type": "application/json" } }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

export const testConnection = createAsyncThunk(
  "evaluation/testConnection",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/test_connection`,
        payload,
        {
          headers: {
            "Content-Type": "application/json",
          },
        }
      );
      return {
        status: response.status,
        statusText: response.statusText,
        headers: response.headers,
        data: response.data,
        requestHeaders: response.config.headers,
      };
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const saveEvaluation = createAsyncThunk(
  "evaluation/saveEvaluation",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/save_evaluation`,
      payload
    );
    return res;
  }
);

export const runEvaluation = createAsyncThunk(
  "evaluation/runEvaluation",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/run_evaluation`,
      payload
    );
    return res;
  }
);

export const runEvaluationSuite = createAsyncThunk(
  "evaluation/runEvaluationSuite",
  async (payload) => {
    const res = await axios.post(`${API_URL}/evaluation/run_suite`, payload);
    return res;
  }
);

export const addEvaluationSchedule = createAsyncThunk(
  "evaluation/addEvaluationSchedule",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/evaluation/add_schedule`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const addSuiteSchedule = createAsyncThunk(
  "evaluation/addSuiteSchedule",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/suite/add_schedule`,
        payload
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const createEvaluationSuite = createAsyncThunk(
  "evaluation/createEvaluationSuite",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/create_evaluation_suite`,
      payload
    );
    return res;
  }
);
export const addEvaluationSuite = createAsyncThunk(
  "evaluation/addEvaluationSuite",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/add_evaluation_to_suite`,
      payload
    );
    return res;
  }
);

export const updateEvaluationSuite = createAsyncThunk(
  "evaluation/updateEvaluationSuite",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.put(
        `${API_URL}/evaluation/update_suite/${payload?._id}`,
        payload,
        {
          headers: {
            "Content-Type": "application/json",
          },
        }
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);
export const updateEvaluationListSuite = createAsyncThunk(
  "evaluation/updateEvaluationListSuite",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/update_suite`,
        payload,
        {
          headers: {
            "Content-Type": "application/json",
          },
        }
      );
      return response;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchEvalutionJobRunStatus = createAsyncThunk(
  "evaluation/fetchEvalutionJobRunStatus",
  async (runId, { rejectWithValue }) => {
    try {
      const response = await axios.get(
        `${API_URL}/evaluation/get_evaluation_job_run_staus?run_id=${runId}`
      );
      return response.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const fetchGtmCompanionModels = createAsyncThunk(
  "evaluation/fetchGtmCompanionModels",
  async () => {
    const res = await axios.get(`${API_URL}/evaluation/gtm_companion_models`);
    return res?.data;
  }
);

export const fetchSuccessCompanionModels = createAsyncThunk(
  "evaluation/fetchSuccessCompanionModels",
  async () => {
    const res = await axios.get(`${API_URL}/evaluation/success_companion_models`);
    return res?.data;
  }
);

export const fetchDealCompanionModels = createAsyncThunk(
  "evaluation/fetchDealCompanionModels",
  async () => {
    const res = await axios.get(`${API_URL}/evaluation/deal_companion_models`);
    return res?.data;
  }
);

export const listEvaluationRuns = createAsyncThunk(
  "evaluation/listEvaluationRuns",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/list_evaluation_runs`,
      payload
    );
    return res?.data;
  }
);

export const compareGtmModels = createAsyncThunk(
  "evaluation/compareGtmModels",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/compare_gtm_models`,
      payload
    );
    return res?.data;
  }
);

export const compareAnswers = createAsyncThunk(
  "evaluation/compareAnswers",
  async (payload, { rejectWithValue }) => {
    try {
      const res = await axios.post(
        `${API_URL}/evaluation/compare_answers`,
        payload
      );
      return res?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const judgeRuns = createAsyncThunk(
  "evaluation/judgeRuns",
  async (payload, { rejectWithValue }) => {
    try {
      const res = await axios.post(
        `${API_URL}/evaluation/judge_runs`,
        payload
      );
      return res?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

export const getEvalutionScore = createAsyncThunk(
  "evaluation/getEvalutionScore",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/get_evaluation_scores`,
      payload
    );
    return res?.data;
  }
);

export const getSuiteEvalutionScore = createAsyncThunk(
  "suite/getSuiteEvalutionScore",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/suite/get_evaluation_scores`,
      payload
    );
    return res?.data;
  }
);

export const deleteEvaluation = createAsyncThunk(
  "evaluation/delete_eval",
  async (payload) => {
    const res = await axios.post(
      `${API_URL}/evaluation/delete_eval`,
      payload
    );
    return res?.data;
  }
);

// Users + teams (managed in the Admin panel) an evaluation can be shared with.
export const fetchShareOptions = createAsyncThunk(
  "evaluation/fetchShareOptions",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${API_URL}/evaluation/share_options`);
      return {
        users: Array.isArray(res?.data?.users) ? res.data.users : [],
        teams: Array.isArray(res?.data?.teams) ? res.data.teams : [],
      };
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

// Replaces the users/teams an evaluation is shared with (owner only).
export const shareEvaluation = createAsyncThunk(
  "evaluation/shareEvaluation",
  async ({ evaluationId, users = [], teams = [] }, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${API_URL}/evaluation/share_evaluation`, {
        evaluation_id: evaluationId,
        users,
        teams,
      });
      return res?.data;
    } catch (error) {
      return rejectWithValue(error.response?.data?.detail || error.message);
    }
  }
);

export const deleteEvaluationSuite = createAsyncThunk(
  "evaluation/deleteEvaluationSuite",
  async (payload, { rejectWithValue }) => {
    try {
      const response = await axios.post(
        `${API_URL}/evaluation/delete_suite`,
        payload,
        {
          headers: {
            "Content-Type": "application/json",
          },
        }
      );
      return response;
    } catch (error) {
      return rejectWithValue(error.response?.data || error.message);
    }
  }
);

const evaluationSlice = createSlice({
  name: "evaluation",
  initialState: {
    evaluations: [],
    connections: [],
    questionSet: [],
    evaluationSuiteList: [],
    topicsList:[],
    evaluationInProgressData: {},
    runEvaluationData: [],
    saveEvaluationData: [],
    runEvaluationSuiteData: [],
    evalutionScoreData: [],
    addSuiteList: [],
    suiteEvalutionScoreData: [],
    createSuiteList: [],
    testSystem: null,
    evaluationRunStatus: { 'status': { state: '' } },
    loading: false,
    error: null,
    status: 'idle',
  },
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(fetchEvaluation.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(fetchEvaluation.fulfilled, (state, action) => {
        state.loading = false;
        state.evaluations = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(fetchEvaluation.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(fetchConnections.fulfilled, (state, action) => {
        state.connections = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(fetchConnections.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(fetchQuestionSet.fulfilled, (state, action) => {
        state.questionSet = Array.isArray(action.payload) ? action.payload : [];
      })
      .addCase(fetchQuestionSet.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(fetchEvalutionSuiteList.fulfilled, (state, action) => {
        state.evaluationSuiteList = Array.isArray(action.payload)
          ? action.payload
          : [];
      })
      .addCase(fetchEvalutionSuiteList.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(fetchTopicList.fulfilled, (state, action) => {
        state.topicsList = action.payload;
      })
      .addCase(fetchTopicList.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(testConnection.fulfilled, (state, action) => {
        state.testSystem = action.payload;
      })
      .addCase(testConnection.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(createEvaluationSuite.fulfilled, (state, action) => {
        state.createSuiteList = action.payload;
      })
      .addCase(runEvaluation.pending, (state) => {
        state.status = "loading";
      })
      .addCase(runEvaluation.fulfilled, (state, action) => {
        state.status = "succeeded";
        const evalId = action.meta.arg._id;
        const runId = action.payload?.data?.run_id;

        if (evalId && runId) {
          state.evaluationInProgressData[evalId] = runId;
        }
        state.runEvaluationData = action.payload;
      })
      .addCase(runEvaluation.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(runEvaluationSuite.pending, (state) => {
        state.status = "loading";
      })
      .addCase(runEvaluationSuite.fulfilled, (state, action) => {
        state.status = "succeeded";
        const evalId = action.meta.arg._id;
        const runId = action.payload?.data?.run_id;

        if (evalId && runId) {
          state.evaluationInProgressData[evalId] = runId;
        }
        state.runEvaluationSuiteData = action.payload;
      })
      .addCase(runEvaluationSuite.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(saveEvaluation.pending, (state) => {
        state.status = "loading";
      })
      .addCase(saveEvaluation.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.saveEvaluationData = action.payload;
      })
      .addCase(saveEvaluation.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(updateEvaluationSuite.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(updateEvaluationSuite.fulfilled, (state) => {
        state.loading = false;
      })
      .addCase(updateEvaluationSuite.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(updateEvaluationListSuite.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(updateEvaluationListSuite.fulfilled, (state) => {
        state.loading = false;
      })
      .addCase(updateEvaluationListSuite.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(deleteEvaluationSuite.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(deleteEvaluationSuite.fulfilled, (state, action) => {
        state.loading = false;
        state.evaluationSuiteList = state.evaluationSuiteList.filter(item => item._id !== action.meta.arg.object_id[0])
      })
      .addCase(deleteEvaluationSuite.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(addEvaluationSuite.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(addEvaluationSuite.fulfilled, (state, action) => {
        state.loading = false;
        state.addSuiteList = action.payload;
      })
      .addCase(addEvaluationSuite.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      })
      .addCase(fetchEvalutionJobRunStatus.fulfilled, (state, action) => {
        state.evaluationRunStatus = action.payload;
        if (action.payload.status?.state !== "RUNNING") {
          // Find the corresponding evaluation ID from evaluationInProgressData
          const evaluationId = Object.keys(state.evaluationInProgressData).find(
            key => state.evaluationInProgressData[key] === action.payload.job_run_id
          );

          if (evaluationId) {
            delete state.evaluationInProgressData[evaluationId];
            console.log(`Removed ${evaluationId} from evaluationInProgressData`);
          }
        }
      })
      .addCase(fetchEvalutionJobRunStatus.rejected, (state, action) => {
        state.error = action.payload;
      })
      .addCase(getEvalutionScore.pending, (state) => {
        state.status = "loading";
      })
      .addCase(getEvalutionScore.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.evalutionScoreData = action.payload;
      })
      .addCase(getEvalutionScore.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(getSuiteEvalutionScore.pending, (state) => {
        state.status = "loading";
      })
      .addCase(getSuiteEvalutionScore.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.suiteEvalutionScoreData = action.payload;
      })
      .addCase(getSuiteEvalutionScore.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.error.message;
      })
      .addCase(deleteEvaluation.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(deleteEvaluation.fulfilled, (state, action) => {
        state.loading = false;
        state.addSuiteList = action.payload;
        const filteredEvalIds = action.meta.arg.object_id;
        state.evaluations = state.evaluations.filter((item) => !filteredEvalIds.includes(item._id))
      })
      .addCase(deleteEvaluation.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload;
      });
  },
});

export default evaluationSlice.reducer;
