import { Navigate, Route, Routes } from "react-router-dom";
import { Container } from "@mui/material";
import NavBar from "./Components/Navbar";
import Review from "./Components/GroundTruth/Review";
import ConnectionTest from "./Components/EvalStudio/ServingConnectionForm";
import EvalStudio from "./Components/EvalStudio/EvalStudio";
import Report from "./Components/Report";
import Observability from "./Components/Monitoring/Observability";
import ConversationEvalPanel from "./Components/Evaluation/ConversationEvalPanel";
import AgentOptimizerPanel from "./Components/Evaluation/AgentOptimizerPanel";
import RegistryScreen from "./Components/Models/ModelRegistry";
import AdminPanel from "./Components/Admin/AdminPanel";
import Help from "./Components/Help/Help";
import LoadTest from "./Components/LoadTest/LoadTest";

function App() {
  return (
    <div className="App">
      <NavBar open={open} />
      <Container maxWidth="xl">
        <Routes>
          {/* Ground Truth — unified hub for all data ingest and Q&A review */}
          <Route path="/ground-truth" element={<Review />} />

          {/* Evaluation */}
          <Route path="/evaluation" element={<EvalStudio />} />
          {/* iter-194: /evaluation/target-systems was rendering the
              connection-test form (no list view component exists) — redirect
              to the EvalStudio target-systems sub-flow inside Eval tab. */}
          <Route path="/evaluation/target-systems" element={<Navigate to="/evaluation?tab=0" replace />} />
          {/* iter-194: /evaluation/conversations collided with the FastAPI
              endpoint of the same name (API returns JSON, SPA never loads).
              Move the React route to /conversation-eval so the URL no longer
              shadows the API path. */}
          <Route path="/conversation-eval" element={<ConversationEvalPanel />} />
          <Route path="/evaluation/optimize" element={<AgentOptimizerPanel />} />

          {/* Observability — ADR-028: consolidates former Monitoring / Judge / Red Team screens */}
          <Route path="/observability" element={<Observability />} />
          <Route path="/monitoring" element={<Navigate to="/observability?tab=overview" replace />} />
          <Route path="/monitoring/judge" element={<Navigate to="/observability?tab=judge-runs" replace />} />
          <Route path="/monitoring/redteam" element={<Navigate to="/observability?tab=redteam" replace />} />

          {/* Registry — unified models + agents (A2A/MCP/custom). */}
          <Route path="/registry" element={<RegistryScreen />} />
          {/* Back-compat: Models + standalone A2A/MCP Connections now live
              under Registry. /connections lands on the Agents tab (index 3). */}
          <Route path="/models" element={<Navigate to="/registry" replace />} />
          <Route path="/connections" element={<Navigate to="/registry?tab=3" replace />} />

          {/* Load Test */}
          <Route path="/load-test" element={<LoadTest />} />
          <Route path="/load-test/new" element={<LoadTest />} />
          <Route path="/load-test/:loadTestId" element={<LoadTest />} />

          {/* Reports */}
          <Route path="/reports" element={<Report />} />

          {/* Admin */}
          <Route path="/admin" element={<AdminPanel />} />

          {/* Help — ADR-028 Phase 3 iter 138: in-product developer user-journey landing page */}
          <Route path="/help" element={<Help />} />

          {/* Legacy routes */}
          <Route path="/eval-studio" element={<EvalStudio />} />
          <Route path="/eval-target-system" element={<ConnectionTest />} />
          <Route path="/report" element={<Report />} />

          {/* Redirect / and /traces to ground-truth */}
          <Route path="/" element={<Navigate to="/ground-truth" replace />} />
          <Route path="/traces" element={<Navigate to="/ground-truth" replace />} />

          {/* iter-192 fix: /simulation was a blank page because no Route
              matched it. Simulation is a tab inside EvalStudio (tabIndex=2),
              not a top-level route. This redirect makes direct /simulation
              navigation work, AND the catch-all below makes any other typo
              land somewhere sane instead of a blank screen. */}
          <Route path="/simulation" element={<Navigate to="/evaluation?tab=2" replace />} />
          <Route path="*" element={<Navigate to="/ground-truth" replace />} />
        </Routes>
      </Container>
    </div>
  );
}

export default App;
