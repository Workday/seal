import { createSlice } from "@reduxjs/toolkit";

const STORAGE_KEY = "seal_workflow";

const loadFromStorage = () => {
  try {
    const stored = sessionStorage.getItem(STORAGE_KEY);
    return stored ? JSON.parse(stored) : null;
  } catch {
    return null;
  }
};

const STAGES = [
  "data_upload",
  "qna_generation",
  "ground_truth_review",
  "evaluation",
  "monitoring",
  "report",
];

const defaultState = {
  activeCollectionId: "",
  activeQuestionSetId: "",
  activeEvaluationId: "",
  activeSuiteId: "",
  activeConnection: "",
  pipelineStage: "",
  completedStages: [],
  breadcrumbs: [],
};

const persisted = loadFromStorage();

const workflowSlice = createSlice({
  name: "workflow",
  initialState: persisted || defaultState,
  reducers: {
    setActiveCollection(state, action) {
      state.activeCollectionId = action.payload;
      state.pipelineStage = "data_upload";
      if (!state.completedStages.includes("data_upload")) {
        state.completedStages.push("data_upload");
      }
      state.breadcrumbs = [{ label: action.payload, type: "collection" }];
      _persist(state);
    },
    setActiveQuestionSet(state, action) {
      state.activeQuestionSetId = action.payload;
      if (!state.completedStages.includes("qna_generation")) {
        state.completedStages.push("qna_generation");
      }
      state.pipelineStage = "ground_truth_review";
      const idx = state.breadcrumbs.findIndex((b) => b.type === "questionSet");
      if (idx >= 0) {
        state.breadcrumbs = state.breadcrumbs.slice(0, idx);
      }
      state.breadcrumbs.push({ label: action.payload, type: "questionSet" });
      _persist(state);
    },
    setActiveEvaluation(state, action) {
      state.activeEvaluationId = action.payload;
      state.pipelineStage = "evaluation";
      if (!state.completedStages.includes("evaluation")) {
        state.completedStages.push("evaluation");
      }
      const idx = state.breadcrumbs.findIndex((b) => b.type === "evaluation");
      if (idx >= 0) {
        state.breadcrumbs = state.breadcrumbs.slice(0, idx);
      }
      state.breadcrumbs.push({ label: action.payload, type: "evaluation" });
      _persist(state);
    },
    setActiveSuite(state, action) {
      state.activeSuiteId = action.payload;
      _persist(state);
    },
    setActiveConnection(state, action) {
      state.activeConnection = action.payload;
      _persist(state);
    },
    setPipelineStage(state, action) {
      state.pipelineStage = action.payload;
      if (
        STAGES.includes(action.payload) &&
        !state.completedStages.includes(action.payload)
      ) {
        state.completedStages.push(action.payload);
      }
      _persist(state);
    },
    resetWorkflow(state) {
      Object.assign(state, defaultState);
      sessionStorage.removeItem(STORAGE_KEY);
    },
  },
});

function _persist(state) {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // ignore quota errors
  }
}

export const PIPELINE_STAGES = STAGES;

export const {
  setActiveCollection,
  setActiveQuestionSet,
  setActiveEvaluation,
  setActiveSuite,
  setActiveConnection,
  setPipelineStage,
  resetWorkflow,
} = workflowSlice.actions;

export default workflowSlice.reducer;
