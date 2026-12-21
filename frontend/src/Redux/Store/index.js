
import { configureStore } from '@reduxjs/toolkit';
import navSlice from '../Slice/Navslice';
import dataStoreSlice from '../Slice/DatastoreSlice';
import treeMapSlice from '../Slice/Treemap';
import excelsheetSlice from '../Slice/ExcelsheetSlice';
import evaluationSlice from '../Slice/EvalStudioSlice';
import reportSlice from '../Slice/ReportSlice';
import monitoringSlice from '../Slice/MonitoringSlice';
import qualityCoverageSlice from '../Slice/QualityCoverageSlice';
import workflowSlice from '../Slice/WorkflowSlice';
import modelSlice from '../Slice/ModelSlice';
import adminSlice from '../Slice/AdminSlice';
import simulationSlice from '../Slice/SimulationSlice';
import traceSlice from '../Slice/TraceSlice';
import judgeSlice from '../Slice/JudgeSlice';
import sessionSlice from '../Slice/SessionSlice';
import redTeamSlice from '../Slice/RedTeamSlice';
import conversationSlice from '../Slice/ConversationSlice';
import promptOptimizationSlice from '../Slice/PromptOptimizationSlice';
import connectionsSlice from '../Slice/ConnectionsSlice';
import loadTestSlice from '../Slice/LoadTestSlice';

const store = configureStore({
  reducer: {
    nav: navSlice,
    collection: dataStoreSlice,
    treeMap: treeMapSlice,
    excelsheet: excelsheetSlice,
    evaluation: evaluationSlice,
    report: reportSlice,
    monitoring: monitoringSlice,
    qualityCoverage: qualityCoverageSlice,
    workflow: workflowSlice,
    models: modelSlice,
    admin: adminSlice,
    simulation: simulationSlice,
    traces: traceSlice,
    judge: judgeSlice,
    sessions: sessionSlice,
    redteam: redTeamSlice,
    conversations: conversationSlice,
    promptOptimization: promptOptimizationSlice,
    connections: connectionsSlice,
    loadTest: loadTestSlice,
  },
});

export default store;
