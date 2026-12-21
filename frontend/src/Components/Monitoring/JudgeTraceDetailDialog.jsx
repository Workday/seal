import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  TextField,
  Typography,
} from "@mui/material";
import {
  scoreFaithfulness,
  scoreHallucination,
  scoreContextPrecision,
  scoreHierarchicalFaithfulness,
  scoreReliability,
  scoreAgreement,
} from "../../Redux/Slice/JudgeSlice";
import {
  agreementLevelColor,
  claimStatusColor,
  fmtPct,
  fmtScore,
  getTraceRequest,
  getTraceResponse,
  hierarchicalLevelColor,
  parseAgreementModels,
} from "./judgeHelpers";

const DEFAULT_AGREEMENT_MODELS =
  "databricks-claude-sonnet-4-6,databricks-claude-opus-4-7";

function RetrievalContextChip({ loading, traceContext }) {
  if (loading) {
    return (
      <Chip
        size="small"
        icon={<CircularProgress size={12} />}
        label="Extracting retrieval context…"
        variant="outlined"
      />
    );
  }
  const sourceCount = traceContext?.sources?.length ?? 0;
  if (sourceCount > 0) {
    const plural = sourceCount === 1 ? "" : "s";
    const truncated = traceContext.truncated ? " (truncated)" : "";
    return (
      <Chip
        size="small"
        color="success"
        variant="outlined"
        label={`Auto-filled from ${sourceCount} retrieval span${plural}${truncated}`}
      />
    );
  }
  if (traceContext) {
    return (
      <Chip
        size="small"
        variant="outlined"
        label="No retrieval spans found — paste context manually"
      />
    );
  }
  return null;
}

function HierarchicalClaimRow({ claim }) {
  return (
    <Box
      sx={{
        display: "flex",
        alignItems: "flex-start",
        gap: 1,
        fontSize: "0.75rem",
      }}
    >
      <Chip
        size="small"
        label={claim.status}
        color={claimStatusColor(claim.status)}
        sx={{ minWidth: 100 }}
      />
      <Box sx={{ flex: 1 }}>
        <Typography variant="caption" sx={{ display: "block", fontWeight: 500 }}>
          {claim.claim}
        </Typography>
        {claim.reason && (
          <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
            {claim.reason}
          </Typography>
        )}
        {claim.evidence && (
          <Typography
            variant="caption"
            color="text.secondary"
            sx={{ display: "block", fontStyle: "italic" }}
          >
            evidence: {claim.evidence}
          </Typography>
        )}
      </Box>
    </Box>
  );
}

function HierarchicalResultPanel({ result }) {
  if (!result || result.error) return null;
  const scoresByLevel = Object.entries(result.scores_by_level || {});
  const claimsByLevel = Object.entries(result.claims_by_level || {}).filter(
    ([, claims]) => claims.length > 0
  );
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="caption" color="text.secondary">
        Hierarchical faithfulness (ADR-019 Phase 3 #4)
      </Typography>
      <Typography variant="body2">
        <b>Overall score: {fmtScore(result.score)}</b>
        {result._guard === "no_context" && (
          <Chip size="small" label="no context" color="warning" sx={{ ml: 1 }} />
        )}
      </Typography>
      <Typography
        variant="caption"
        color="text.secondary"
        sx={{ display: "block", mt: 0.5 }}
      >
        {result.reason}
      </Typography>
      <Box sx={{ mt: 1, display: "flex", gap: 0.5, flexWrap: "wrap" }}>
        {scoresByLevel.map(([lvl, stats]) => (
          <Chip
            key={lvl}
            size="small"
            variant="outlined"
            color={hierarchicalLevelColor(stats)}
            label={`${lvl}: ${fmtScore(stats.score)} (${stats.supported}/${stats.total})`}
          />
        ))}
      </Box>
      {claimsByLevel.map(([lvl, claims]) => (
        <Box key={lvl} sx={{ mt: 1.5 }}>
          <Typography variant="caption" sx={{ fontWeight: 600, textTransform: "capitalize" }}>
            {lvl} claims ({claims.length})
          </Typography>
          <Box sx={{ mt: 0.5, display: "flex", flexDirection: "column", gap: 0.5 }}>
            {claims.map((c) => (
              <HierarchicalClaimRow key={`${lvl}-${c.claim}`} claim={c} />
            ))}
          </Box>
        </Box>
      ))}
    </Box>
  );
}

function PrecisionResultPanel({ result }) {
  if (!result) return null;
  const chunks = Array.isArray(result.chunks) ? result.chunks : [];
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="caption" color="text.secondary">
        Context precision (ADR-019 #3)
      </Typography>
      <Typography variant="body2">
        <b>Score: {fmtScore(result.score)}</b> · {result.relevant_chunks}/
        {result.total_chunks} retrieved chunks relevant to the question
      </Typography>
      {result.reason && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ display: "block", mt: 0.5 }}
        >
          {result.reason}
        </Typography>
      )}
      {chunks.length > 0 && (
        <Box sx={{ mt: 1, display: "flex", flexDirection: "column", gap: 0.5 }}>
          {chunks.map((c) => (
            <Box
              key={c.index}
              sx={{
                display: "flex",
                alignItems: "flex-start",
                gap: 1,
                fontSize: "0.75rem",
              }}
            >
              <Chip
                size="small"
                label={c.relevant ? "relevant" : "irrelevant"}
                color={c.relevant ? "success" : "default"}
                sx={{ minWidth: 88 }}
              />
              <Box sx={{ flex: 1 }}>
                <Typography variant="caption" sx={{ display: "block", fontWeight: 500 }}>
                  Chunk {c.index}: {c.preview}
                  {c.preview && c.preview.length >= 160 ? "…" : ""}
                </Typography>
                {c.reason && (
                  <Typography variant="caption" color="text.secondary">
                    {c.reason}
                  </Typography>
                )}
              </Box>
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
}

function ReliabilityResultPanel({ result }) {
  if (!result || result.error) return null;
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="body2">
        <b>
          Mean: {fmtScore(result.mean)} · Std: {fmtScore(result.std)} · Range:{" "}
          {fmtScore(result.range)}
        </b>{" "}
        <Chip
          size="small"
          label={result.stable ? "stable" : "unstable"}
          color={result.stable ? "success" : "warning"}
          sx={{ ml: 1 }}
        />
      </Typography>
      <Typography variant="caption" color="text.secondary" display="block">
        {result.n_valid} / {result.n_samples} valid samples · min{" "}
        {fmtScore(result.min)} · max {fmtScore(result.max)}
      </Typography>
      <Box sx={{ mt: 1, display: "flex", gap: 0.5, flexWrap: "wrap" }}>
        {result.samples?.map((s) => (
          <Chip
            key={s.run_id || `${fmtScore(s.score)}-${s.sample_index}`}
            size="small"
            label={fmtScore(s.score)}
            variant="outlined"
          />
        ))}
      </Box>
    </Box>
  );
}

function AgreementResultPanel({ result }) {
  if (!result || result.error) return null;
  const perModel = Object.entries(result.per_model || {});
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="body2">
        <b>Min κ: {fmtScore(result.min_kappa)}</b>
        <Chip
          size="small"
          label={result.agreement_level}
          color={agreementLevelColor(result.agreement_level)}
          sx={{ ml: 1 }}
        />
      </Typography>
      <Box sx={{ mt: 1, display: "flex", gap: 0.5, flexWrap: "wrap" }}>
        {perModel.map(([mdl, info]) => (
          <Chip
            key={mdl}
            size="small"
            variant="outlined"
            label={`${mdl.split("-").slice(-2).join("-")}: ${fmtScore(info.mean)}`}
          />
        ))}
      </Box>
      {(result.agreements || []).map((a) => (
        <Box key={`${a.pair[0]}-${a.pair[1]}`} sx={{ mt: 1, fontSize: "0.8rem" }}>
          <Typography variant="caption" display="block">
            <b>
              {a.pair[0].split("-").slice(-2).join("-")} ↔{" "}
              {a.pair[1].split("-").slice(-2).join("-")}
            </b>
            : Δmean={fmtScore(a.mean_difference)} · κ={fmtScore(a.cohen_kappa_binary)} · r=
            {fmtScore(a.pearson_correlation)} · agree={fmtPct(a.binary_agreement_rate)}
          </Typography>
        </Box>
      ))}
    </Box>
  );
}

function useAutoFilledContext(traceContext, faithContext, setFaithContext) {
  // Auto-populate context textarea once retrieval spans resolve — but don't
  // stomp on user edits if they've already typed something.
  useEffect(() => {
    if (!traceContext?.context || faithContext.trim() !== "") return;
    setFaithContext(traceContext.context);
  }, [traceContext, faithContext, setFaithContext]);
}

export default function JudgeTraceDetailDialog({ trace, onClose }) {
  const dispatch = useDispatch();
  const {
    selectedRun,
    faithResult,
    hallResult,
    precisionResult,
    precisionRunning,
    hierarchicalResult,
    hierarchicalRunning,
    reliabilityResult,
    reliabilityRunning,
    agreementResult,
    agreementRunning,
    traceContext,
    traceContextLoading,
  } = useSelector((state) => state.judge);

  const [faithContext, setFaithContext] = useState("");
  const [faithMode, setFaithMode] = useState("contradictions");
  const [agreementModelsInput, setAgreementModelsInput] = useState(
    DEFAULT_AGREEMENT_MODELS
  );

  useAutoFilledContext(traceContext, faithContext, setFaithContext);

  const request = getTraceRequest(trace);
  const response = getTraceResponse(trace);
  const criterion = selectedRun?.criterion;
  const noContext = !faithContext.trim();

  const handleScoreFaithfulness = () =>
    dispatch(scoreFaithfulness({ request, response, context: faithContext }));

  const handleScoreHallucination = () =>
    dispatch(
      scoreHallucination({ request, response, context: faithContext, mode: faithMode })
    );

  const handleScoreContextPrecision = () =>
    dispatch(scoreContextPrecision({ question: request, context: faithContext }));

  const handleScoreHierarchicalFaithfulness = () =>
    dispatch(
      scoreHierarchicalFaithfulness({ request, response, context: faithContext })
    );

  const handleScoreReliability = () => {
    if (!criterion) return;
    dispatch(
      scoreReliability({
        request,
        response,
        criterion,
        nSamples: 5,
        temperature: 0.7,
      })
    );
  };

  const handleScoreAgreement = () => {
    const models = parseAgreementModels(agreementModelsInput);
    if (!criterion || models.length < 2) return;
    dispatch(
      scoreAgreement({
        request,
        response,
        criterion,
        models,
        nSamplesPerModel: 1,
        temperature: 0.0,
        passThreshold: 0.5,
      })
    );
  };

  return (
    <Dialog open={!!trace} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>
        <Typography variant="h6">Trace detail</Typography>
        <Typography variant="caption" color="text.secondary">
          <code>{trace?.trace_id}</code>
        </Typography>
      </DialogTitle>
      <DialogContent dividers>
        {trace && (
          <Box sx={{ display: "flex", flexDirection: "column", gap: 2 }}>
            <Paper variant="outlined" sx={{ p: 1.5 }}>
              <Typography variant="caption" color="text.secondary">
                Judge score
              </Typography>
              <Typography variant="body2">
                <b>{fmtScore(trace.score)}</b> — {trace.reason || "—"}
              </Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 1.5 }}>
              <Typography variant="caption" color="text.secondary">
                Request
              </Typography>
              <Typography
                variant="body2"
                sx={{ whiteSpace: "pre-wrap", fontFamily: "monospace", fontSize: 12 }}
              >
                {request || "—"}
              </Typography>
            </Paper>

            <Paper variant="outlined" sx={{ p: 1.5 }}>
              <Typography variant="caption" color="text.secondary">
                Response
              </Typography>
              <Typography
                variant="body2"
                sx={{ whiteSpace: "pre-wrap", fontFamily: "monospace", fontSize: 12 }}
              >
                {response || "—"}
              </Typography>
            </Paper>

            {/* --- Faithfulness / hallucination panel --- */}
            <Paper variant="outlined" sx={{ p: 1.5, bgcolor: "grey.50" }}>
              <Box
                sx={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  mb: 1,
                  gap: 1,
                  flexWrap: "wrap",
                }}
              >
                <Typography variant="subtitle2">
                  Faithfulness / Hallucination (ADR-019)
                </Typography>
                <RetrievalContextChip
                  loading={traceContextLoading}
                  traceContext={traceContext}
                />
              </Box>
              <TextField
                label="Retrieval context"
                value={faithContext}
                onChange={(e) => setFaithContext(e.target.value)}
                multiline
                minRows={3}
                fullWidth
                size="small"
                placeholder="Paste the retrieved context (documents/snippets) the model was supposed to ground its answer in."
                helperText="Required — faithfulness/hallucination compare response claims against this context."
              />
              <Box
                sx={{ display: "flex", gap: 1, mt: 2, alignItems: "center", flexWrap: "wrap" }}
              >
                <FormControl size="small" sx={{ minWidth: 160 }}>
                  <InputLabel>Hallucination mode</InputLabel>
                  <Select
                    label="Hallucination mode"
                    value={faithMode}
                    onChange={(e) => setFaithMode(e.target.value)}
                  >
                    <MenuItem value="contradictions">Contradictions only</MenuItem>
                    <MenuItem value="strict">Strict (unsupported + contradicted)</MenuItem>
                  </Select>
                </FormControl>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={handleScoreFaithfulness}
                  disabled={noContext}
                >
                  Score faithfulness
                </Button>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={handleScoreHallucination}
                  disabled={noContext}
                >
                  Score hallucination
                </Button>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={handleScoreContextPrecision}
                  disabled={noContext || precisionRunning}
                >
                  {precisionRunning ? "Scoring…" : "Score context precision"}
                </Button>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={handleScoreHierarchicalFaithfulness}
                  disabled={noContext || hierarchicalRunning}
                >
                  {hierarchicalRunning ? "Decomposing…" : "Score hierarchical faithfulness"}
                </Button>
              </Box>

              {faithResult && (
                <Box sx={{ mt: 2 }}>
                  <Typography variant="caption" color="text.secondary">
                    Faithfulness result
                  </Typography>
                  <Typography variant="body2">
                    <b>Score: {fmtScore(faithResult.score)}</b> · {faithResult.supported}/
                    {faithResult.total_claims} supported · {faithResult.unsupported}{" "}
                    unsupported · {faithResult.contradicted} contradicted
                  </Typography>
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ display: "block", mt: 0.5 }}
                  >
                    {faithResult.reason}
                  </Typography>
                </Box>
              )}

              {hallResult && (
                <Box sx={{ mt: 2 }}>
                  <Typography variant="caption" color="text.secondary">
                    Hallucination result ({hallResult.mode})
                  </Typography>
                  <Typography variant="body2">
                    <b>Score: {fmtScore(hallResult.score)}</b> (higher = fewer
                    hallucinations) · {hallResult.contradicted} contradicted ·{" "}
                    {hallResult.unsupported} unsupported · {hallResult.total_claims} total
                  </Typography>
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ display: "block", mt: 0.5 }}
                  >
                    {hallResult.reason}
                  </Typography>
                </Box>
              )}

              <HierarchicalResultPanel result={hierarchicalResult} />
              {hierarchicalResult?.error && (
                <Alert severity="error" sx={{ mt: 1 }}>
                  {hierarchicalResult.error}
                </Alert>
              )}

              <PrecisionResultPanel result={precisionResult} />
            </Paper>

            {/* --- Judge reliability (ADR-020 #6) --- */}
            <Paper variant="outlined" sx={{ p: 1.5, bgcolor: "grey.50" }}>
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                Judge reliability (ADR-020 #6)
              </Typography>
              <Typography
                variant="caption"
                color="text.secondary"
                display="block"
                sx={{ mb: 1 }}
              >
                Re-scores this pair N=5 times at T=0.7 against the run&apos;s criterion. Low
                std-dev → stable judge; high std-dev → judge is inconsistent on this
                criterion.
              </Typography>
              <Button
                variant="outlined"
                size="small"
                onClick={handleScoreReliability}
                disabled={reliabilityRunning || !criterion}
              >
                {reliabilityRunning ? "Sampling…" : "Check judge reliability"}
              </Button>

              <ReliabilityResultPanel result={reliabilityResult} />
              {reliabilityResult?.error && (
                <Alert severity="error" sx={{ mt: 1 }}>
                  {reliabilityResult.error}
                </Alert>
              )}
            </Paper>

            {/* --- Inter-judge agreement (ADR-020 #6 extension) --- */}
            <Paper variant="outlined" sx={{ p: 1.5, bgcolor: "grey.50" }}>
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                Inter-judge agreement (ADR-020 #6)
              </Typography>
              <Typography
                variant="caption"
                color="text.secondary"
                display="block"
                sx={{ mb: 1 }}
              >
                Runs multiple judge models on this pair and reports Cohen&apos;s kappa +
                Pearson correlation. Low agreement → criterion is ambiguous or judges
                disagree on &quot;good&quot;; tighten the prompt before trusting scores.
              </Typography>
              <TextField
                fullWidth
                size="small"
                label="Judge models (comma-separated)"
                helperText="Need at least 2. Must be models available on the serving endpoint."
                value={agreementModelsInput}
                onChange={(e) => setAgreementModelsInput(e.target.value)}
                sx={{ mb: 1 }}
              />
              <Button
                variant="outlined"
                size="small"
                onClick={handleScoreAgreement}
                disabled={
                  agreementRunning ||
                  !criterion ||
                  parseAgreementModels(agreementModelsInput).length < 2
                }
              >
                {agreementRunning ? "Running judges…" : "Score inter-judge agreement"}
              </Button>

              <AgreementResultPanel result={agreementResult} />
              {agreementResult?.error && (
                <Alert severity="error" sx={{ mt: 1 }}>
                  {agreementResult.error}
                </Alert>
              )}
            </Paper>
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
