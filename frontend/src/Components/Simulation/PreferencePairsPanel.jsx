import React, { useEffect, useRef, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Typography,
  Button,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Chip,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  IconButton,
  Tooltip,
  Alert,
  Switch,
  FormControlLabel,
  LinearProgress,
  ToggleButton,
  ToggleButtonGroup,
} from "@mui/material";
import InfoOutlinedIcon from "@mui/icons-material/InfoOutlined";
import AddIcon from "@mui/icons-material/Add";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import ArrowForwardIcon from "@mui/icons-material/ArrowForward";
import DownloadIcon from "@mui/icons-material/Download";
import DeleteIcon from "@mui/icons-material/Delete";
import VisibilityIcon from "@mui/icons-material/Visibility";
import VisibilityOffIcon from "@mui/icons-material/VisibilityOff";
import FormControl from "@mui/material/FormControl";
import InputLabel from "@mui/material/InputLabel";
import Select from "@mui/material/Select";
import MenuItem from "@mui/material/MenuItem";
import computeWordDiff from "./computeWordDiff";
import {
  diffWordBackground,
  downloadDpoRecords,
  handleAnnotationKeydown,
  importPairsAfterSessionCreate,
  preferenceSourceLabel,
  shouldIgnoreAnnotationKeydown,
} from "./simulationHelpers";
import { getConnectionLabel } from "../../utils/constants";
import {
  fetchPreferenceSessions,
  createPreferenceSession,
  fetchPreferenceSession,
  deletePreferenceSession,
  importDialogRunPairs,
  importEvaluationPairs,
  addManualPair,
  annotatePair,
  autoAnnotatePairs,
  fetchPairAnalytics,
  exportDpo,
  clearActivePreferenceSession,
} from "../../Redux/Slice/SimulationSlice";

function modelLabel(session, side, blindMode) {
  if (blindMode) return side === "a" ? "Response 1" : "Response 2";
  const key = side === "a" ? "model_a_label" : "model_b_label";
  const fallback = side === "a" ? "Model A" : "Model B";
  return session[key] || fallback;
}

function preferButtonLabel(session, side, blindMode) {
  if (blindMode) return side === "a" ? "1" : "2";
  const key = side === "a" ? "model_a_label" : "model_b_label";
  const fallback = side === "a" ? "A" : "B";
  return session[key] || fallback;
}

function DiffWords({ words, side }) {
  return words.map((w) => (
    <span
      key={`${side}-${w.tokenKey}`}
      style={{ backgroundColor: diffWordBackground(w, side) }}
    >
      {w.word}
    </span>
  ));
}

function PreferencePairResponses({ pair, session, blindMode, showDiff }) {
  const diff = showDiff ? computeWordDiff(pair.response_a, pair.response_b) : null;

  const responseContent = (text, words, side) => {
    if (diff) return <DiffWords words={words} side={side} />;
    return text || "(empty)";
  };

  return (
    <Box display="flex" gap={2} mb={2}>
      <Paper
        variant="outlined"
        sx={{
          flex: 1,
          p: 2,
          border: pair.preference === "a" ? 2 : 1,
          borderColor: pair.preference === "a" ? "success.main" : "divider",
        }}
      >
        <Chip label={modelLabel(session, "a", blindMode)} size="small" color="primary" sx={{ mb: 1 }} />
        <Typography
          variant="body2"
          component="div"
          sx={{ whiteSpace: "pre-wrap", maxHeight: 300, overflow: "auto" }}
        >
          {responseContent(pair.response_a, diff?.wordsA, "a")}
        </Typography>
      </Paper>
      <Paper
        variant="outlined"
        sx={{
          flex: 1,
          p: 2,
          border: pair.preference === "b" ? 2 : 1,
          borderColor: pair.preference === "b" ? "success.main" : "divider",
        }}
      >
        <Chip label={modelLabel(session, "b", blindMode)} size="small" color="secondary" sx={{ mb: 1 }} />
        <Typography
          variant="body2"
          component="div"
          sx={{ whiteSpace: "pre-wrap", maxHeight: 300, overflow: "auto" }}
        >
          {responseContent(pair.response_b, diff?.wordsB, "b")}
        </Typography>
      </Paper>
    </Box>
  );
}

function PreferencePairNavigator({
  currentPairIndex,
  totalPairs,
  onPrev,
  onNext,
  onSkipUnannotated,
}) {
  return (
    <Box display="flex" alignItems="center" justifyContent="center" gap={2} mb={2}>
      <IconButton size="small" disabled={currentPairIndex === 0} onClick={onPrev}>
        <ArrowBackIcon />
      </IconButton>
      <Typography variant="body2">
        Pair {currentPairIndex + 1} of {totalPairs}
      </Typography>
      <IconButton
        size="small"
        disabled={currentPairIndex >= totalPairs - 1}
        onClick={onNext}
      >
        <ArrowForwardIcon />
      </IconButton>
      <Button size="small" variant="text" onClick={onSkipUnannotated}>
        Skip to unannotated
      </Button>
    </Box>
  );
}

function PreferenceAnnotationProgress({ annotatedCount, totalPairs }) {
  const pct = totalPairs > 0 ? Math.round((annotatedCount / totalPairs) * 100) : 0;
  return (
    <Box mb={2}>
      <Box display="flex" justifyContent="space-between" mb={0.5}>
        <Typography variant="caption">
          {annotatedCount} / {totalPairs} annotated
        </Typography>
        <Typography variant="caption">{pct}%</Typography>
      </Box>
      <LinearProgress
        variant="determinate"
        value={totalPairs > 0 ? (annotatedCount / totalPairs) * 100 : 0}
        sx={{ height: 6, borderRadius: 3 }}
      />
    </Box>
  );
}

function PreferencePairAnalytics({ session, dist, decisive, blindMode }) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle2" sx={{ mb: 1, fontWeight: 600 }}>
        Analytics
      </Typography>
      <Box display="flex" gap={1} mb={1.5}>
        <Chip
          label={`${modelLabel(session, "a", blindMode)} wins: ${dist.a}`}
          size="small"
          color="primary"
          variant="outlined"
        />
        <Chip
          label={`${modelLabel(session, "b", blindMode)} wins: ${dist.b}`}
          size="small"
          color="secondary"
          variant="outlined"
        />
        <Chip label={`Ties: ${dist.tie}`} size="small" variant="outlined" />
      </Box>
      {decisive > 0 && (
        <>
          <Box display="flex" height={12} borderRadius={6} overflow="hidden" mb={1}>
            <Box
              sx={{
                width: `${(dist.a / decisive) * 100}%`,
                bgcolor: "primary.main",
                transition: "width 0.3s",
              }}
            />
            <Box
              sx={{
                width: `${(dist.b / decisive) * 100}%`,
                bgcolor: "secondary.main",
                transition: "width 0.3s",
              }}
            />
          </Box>
          <Typography variant="caption" color="text.secondary">
            Win rate: {modelLabel(session, "a", blindMode)}{" "}
            {((dist.a / decisive) * 100).toFixed(1)}% vs{" "}
            {modelLabel(session, "b", blindMode)}{" "}
            {((dist.b / decisive) * 100).toFixed(1)}%
          </Typography>
        </>
      )}
    </Paper>
  );
}

function PreferenceAnnotationToolbar({
  session,
  blindMode,
  showDiff,
  annotatedCount,
  autoAnnotating,
  totalPairs,
  onBack,
  onBlindModeChange,
  onShowDiffChange,
  onExport,
  onAddPair,
  onAutoAnnotate,
}) {
  return (
    <Box display="flex" alignItems="center" gap={1} mb={2}>
      <Button size="small" startIcon={<ArrowBackIcon />} onClick={onBack}>
        Back
      </Button>
      <Typography variant="subtitle1" sx={{ fontWeight: 600, flex: 1 }}>
        {session.session_name}
      </Typography>
      <Chip label={modelLabel(session, "a", blindMode)} size="small" color="primary" variant="outlined" />
      <Typography variant="body2">vs</Typography>
      <Chip label={modelLabel(session, "b", blindMode)} size="small" color="secondary" variant="outlined" />
      <ToggleButtonGroup
        value={blindMode ? "blind" : "revealed"}
        exclusive
        size="small"
        onChange={(_, v) => {
          if (v) onBlindModeChange(v === "blind");
        }}
      >
        <ToggleButton value="blind">
          <VisibilityOffIcon fontSize="small" sx={{ mr: 0.5 }} /> Blind
        </ToggleButton>
        <ToggleButton value="revealed">
          <VisibilityIcon fontSize="small" sx={{ mr: 0.5 }} /> Revealed
        </ToggleButton>
      </ToggleButtonGroup>
      <ToggleButtonGroup
        value={showDiff ? "diff" : "plain"}
        exclusive
        size="small"
        onChange={(_, v) => {
          if (v) onShowDiffChange(v === "diff");
        }}
      >
        <ToggleButton value="plain">Plain</ToggleButton>
        <ToggleButton value="diff">Show Diff</ToggleButton>
      </ToggleButtonGroup>
      <Button
        size="small"
        startIcon={<DownloadIcon />}
        variant="outlined"
        onClick={onExport}
        disabled={annotatedCount === 0}
      >
        Export DPO
      </Button>
      {session.source_type === "manual" && (
        <Button size="small" startIcon={<AddIcon />} variant="outlined" onClick={onAddPair}>
          Add Pair
        </Button>
      )}
      <Tooltip title="ADR-020 #5 — LLM judge picks the better response in each pair (blinded, random side-swap for position-bias mitigation)">
        <span>
          <Button
            size="small"
            variant="outlined"
            onClick={onAutoAnnotate}
            disabled={autoAnnotating || totalPairs === 0}
          >
            {autoAnnotating ? "Judging…" : "Auto-annotate"}
          </Button>
        </span>
      </Tooltip>
    </Box>
  );
}

function PreferenceAnnotationView({
  session,
  pairAnalytics,
  currentPairIndex,
  setCurrentPairIndex,
  annotationNotes,
  setAnnotationNotes,
  blindMode,
  setBlindMode,
  showDiff,
  setShowDiff,
  annotateRef,
  autoAnnotating,
  onAddPair,
  onAutoAnnotate,
  onBack,
  dispatch,
}) {
  const pairs = session.pairs || [];
  const pair = pairs[currentPairIndex];
  const totalPairs = pairs.length;
  const annotatedCount = pairs.filter((p) => p.preference).length;
  const analytics = pairAnalytics || session.analytics || {};
  const dist = analytics.preference_distribution || { a: 0, b: 0, tie: 0 };
  const decisive = dist.a + dist.b;

  const handleAnnotate = (pref) => {
    dispatch(
      annotatePair({
        session_id: session._id,
        pair_index: currentPairIndex,
        preference: pref,
        notes: annotationNotes,
      })
    ).then(() => dispatch(fetchPreferenceSession(session._id)));
  };
  annotateRef.current = handleAnnotate;

  const handleExport = () => {
    dispatch(exportDpo(session._id)).then((res) => {
      if (res.payload?.records) {
        downloadDpoRecords(res.payload.records, `dpo_${session.session_name || session._id}.jsonl`);
      }
    });
  };

  const skipToUnannotated = () => {
    const idx = pairs.findIndex((p, i) => i > currentPairIndex && !p.preference);
    if (idx !== -1) setCurrentPairIndex(idx);
    else {
      const first = pairs.findIndex((p) => !p.preference);
      if (first !== -1) setCurrentPairIndex(first);
    }
  };

  return (
    <>
      <PreferenceAnnotationToolbar
        session={session}
        blindMode={blindMode}
        showDiff={showDiff}
        annotatedCount={annotatedCount}
        autoAnnotating={autoAnnotating}
        totalPairs={totalPairs}
        onBack={onBack}
        onBlindModeChange={setBlindMode}
        onShowDiffChange={setShowDiff}
        onExport={handleExport}
        onAddPair={onAddPair}
        onAutoAnnotate={onAutoAnnotate}
      />

      <PreferenceAnnotationProgress annotatedCount={annotatedCount} totalPairs={totalPairs} />

      {totalPairs === 0 ? (
        <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
          No pairs in this session yet.
          {session.source_type === "manual" && " Click 'Add Pair' to start."}
        </Typography>
      ) : (
        <>
          <PreferencePairNavigator
            currentPairIndex={currentPairIndex}
            totalPairs={totalPairs}
            onPrev={() => setCurrentPairIndex((i) => Math.max(0, i - 1))}
            onNext={() => setCurrentPairIndex((i) => Math.min(totalPairs - 1, i + 1))}
            onSkipUnannotated={skipToUnannotated}
          />

          {pair && (
            <>
              <Paper variant="outlined" sx={{ p: 2, mb: 2, bgcolor: "grey.50" }}>
                <Typography variant="caption" color="text.secondary" fontWeight="bold">
                  Question / Prompt
                </Typography>
                <Typography variant="body2" sx={{ mt: 0.5, whiteSpace: "pre-wrap" }}>
                  {pair.question}
                </Typography>
              </Paper>

              <PreferencePairResponses
                pair={pair}
                session={session}
                blindMode={blindMode}
                showDiff={showDiff}
              />

              <Box display="flex" flexDirection="column" alignItems="center" gap={1} mb={2}>
                <ToggleButtonGroup
                  value={pair.preference}
                  exclusive
                  onChange={(_, val) => {
                    if (val) handleAnnotate(val);
                  }}
                  size="small"
                >
                  <ToggleButton
                    value="a"
                    sx={{
                      px: 3,
                      "&.Mui-selected": { bgcolor: "success.light", color: "success.contrastText" },
                    }}
                  >
                    Prefer {preferButtonLabel(session, "a", blindMode)}
                  </ToggleButton>
                  <ToggleButton
                    value="tie"
                    sx={{
                      px: 3,
                      "&.Mui-selected": { bgcolor: "grey.400", color: "white" },
                    }}
                  >
                    Tie
                  </ToggleButton>
                  <ToggleButton
                    value="b"
                    sx={{
                      px: 3,
                      "&.Mui-selected": { bgcolor: "info.light", color: "info.contrastText" },
                    }}
                  >
                    Prefer {preferButtonLabel(session, "b", blindMode)}
                  </ToggleButton>
                </ToggleButtonGroup>
                <Typography variant="caption" color="text.secondary">
                  Keyboard: 1=Prefer {preferButtonLabel(session, "a", blindMode)} &nbsp; 2=Tie &nbsp; 3=Prefer{" "}
                  {preferButtonLabel(session, "b", blindMode)} &nbsp; &larr;&rarr;=Navigate &nbsp; S=Skip
                </Typography>
              </Box>

              <TextField
                fullWidth
                size="small"
                label="Notes (optional)"
                value={annotationNotes}
                onChange={(e) => setAnnotationNotes(e.target.value)}
                sx={{ mb: 3 }}
              />
            </>
          )}

          <PreferencePairAnalytics session={session} dist={dist} decisive={decisive} blindMode={blindMode} />
        </>
      )}
    </>
  );
}

function PreferenceSessionList({ sessions, onOpenSession, onExport, onDelete }) {
  if (sessions.length === 0) {
    return (
      <Typography color="text.secondary" sx={{ textAlign: "center", py: 4 }}>
        No preference sessions yet. Create one to start annotating.
      </Typography>
    );
  }

  return (
    <TableContainer component={Paper} variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Name</TableCell>
            <TableCell>Source</TableCell>
            <TableCell>Model A</TableCell>
            <TableCell>Model B</TableCell>
            <TableCell>Pairs</TableCell>
            <TableCell>Annotated</TableCell>
            <TableCell>Created</TableCell>
            <TableCell align="right">Actions</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {sessions.map((s) => {
            const a = s.analytics || {};
            return (
              <TableRow key={s._id}>
                <TableCell sx={{ fontWeight: 500 }}>{s.session_name}</TableCell>
                <TableCell>
                  <Chip
                    label={preferenceSourceLabel(s.source_type)}
                    size="small"
                    variant="outlined"
                  />
                </TableCell>
                <TableCell>{s.model_a_label || "\u2014"}</TableCell>
                <TableCell>{s.model_b_label || "\u2014"}</TableCell>
                <TableCell>{a.total_pairs ?? 0}</TableCell>
                <TableCell>
                  {a.annotated_count ?? 0}
                  {a.total_pairs > 0 && ` (${Math.round((a.completion_pct || 0) * 100)}%)`}
                </TableCell>
                <TableCell>
                  {s.created_at ? new Date(s.created_at).toLocaleDateString() : "\u2014"}
                </TableCell>
                <TableCell align="right">
                  <Tooltip title="Open">
                    <IconButton size="small" color="primary" onClick={() => onOpenSession(s)}>
                      <VisibilityIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Export DPO">
                    <IconButton size="small" color="info" onClick={() => onExport(s)}>
                      <DownloadIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Delete">
                    <IconButton size="small" color="error" onClick={() => onDelete(s._id)}>
                      <DeleteIcon fontSize="small" />
                    </IconButton>
                  </Tooltip>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function CreatePreferenceSessionDialog({
  open,
  onClose,
  sessionForm,
  setSessionForm,
  dialogRuns,
  evaluationList,
  onCreate,
}) {
  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>New Preference Session</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Create a session to compare two model responses side-by-side. Choose a source: dialog
          simulation runs, evaluation runs, or add pairs manually.
        </Typography>
        <TextField
          fullWidth
          label="Session Name"
          value={sessionForm.session_name}
          onChange={(e) => setSessionForm({ ...sessionForm, session_name: e.target.value })}
          sx={{ mb: 2 }}
        />
        <Typography variant="body2" sx={{ mb: 1, fontWeight: 500 }}>
          Source Type
        </Typography>
        <ToggleButtonGroup
          value={sessionForm.source_type}
          exclusive
          onChange={(_, v) => v && setSessionForm({ ...sessionForm, source_type: v })}
          size="small"
          sx={{ mb: 2 }}
        >
          <ToggleButton value="dialog_runs">Dialog Runs</ToggleButton>
          <ToggleButton value="evaluation">Evaluations</ToggleButton>
          <ToggleButton value="manual">Manual</ToggleButton>
        </ToggleButtonGroup>

        {sessionForm.source_type === "dialog_runs" && (
          <Box display="flex" flexDirection="column" gap={2}>
            <FormControl size="small" fullWidth>
              <InputLabel>Run A</InputLabel>
              <Select
                value={sessionForm.run_id_a}
                label="Run A"
                onChange={(e) => setSessionForm({ ...sessionForm, run_id_a: e.target.value })}
              >
                {dialogRuns.map((r) => (
                  <MenuItem key={r.run_id || r._id} value={r.run_id || r._id}>
                    {r.agent_name || r.run_id?.slice(-8) || r._id?.slice(-8)}
                    {r.started_at ? ` (${new Date(r.started_at).toLocaleDateString()})` : ""}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl size="small" fullWidth>
              <InputLabel>Run B</InputLabel>
              <Select
                value={sessionForm.run_id_b}
                label="Run B"
                onChange={(e) => setSessionForm({ ...sessionForm, run_id_b: e.target.value })}
              >
                {dialogRuns.map((r) => (
                  <MenuItem key={r.run_id || r._id} value={r.run_id || r._id}>
                    {r.agent_name || r.run_id?.slice(-8) || r._id?.slice(-8)}
                    {r.started_at ? ` (${new Date(r.started_at).toLocaleDateString()})` : ""}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          </Box>
        )}

        {sessionForm.source_type === "evaluation" && (
          <Box display="flex" flexDirection="column" gap={2}>
            <FormControl size="small" fullWidth>
              <InputLabel>Evaluation A</InputLabel>
              <Select
                value={sessionForm.eval_id_a}
                label="Evaluation A"
                onChange={(e) => setSessionForm({ ...sessionForm, eval_id_a: e.target.value })}
              >
                {evaluationList.map((ev) => (
                  <MenuItem key={ev._id} value={ev._id}>
                    {ev.evaluation_name || getConnectionLabel(ev.connection || "") || ev._id?.slice(-8)}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
            <FormControl size="small" fullWidth>
              <InputLabel>Evaluation B</InputLabel>
              <Select
                value={sessionForm.eval_id_b}
                label="Evaluation B"
                onChange={(e) => setSessionForm({ ...sessionForm, eval_id_b: e.target.value })}
              >
                {evaluationList.map((ev) => (
                  <MenuItem key={ev._id} value={ev._id}>
                    {ev.evaluation_name || getConnectionLabel(ev.connection || "") || ev._id?.slice(-8)}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          </Box>
        )}

        {sessionForm.source_type === "manual" && (
          <Typography variant="body2" color="text.secondary">
            You can add pairs manually after creating the session.
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!sessionForm.session_name} onClick={onCreate}>
          Create
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function AddManualPairDialog({ open, onClose, session, form, setForm, onSubmit }) {
  const canSubmit = form.question && form.response_a && form.response_b;
  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>Add Preference Pair</DialogTitle>
      <DialogContent>
        <TextField
          fullWidth
          label="Question / Prompt"
          value={form.question}
          onChange={(e) => setForm({ ...form, question: e.target.value })}
          sx={{ mb: 2, mt: 1 }}
          multiline
          rows={2}
        />
        <Box display="flex" gap={2}>
          <TextField
            fullWidth
            label={`Response A (${session?.model_a_label || "Model A"})`}
            value={form.response_a}
            onChange={(e) => setForm({ ...form, response_a: e.target.value })}
            multiline
            rows={5}
          />
          <TextField
            fullWidth
            label={`Response B (${session?.model_b_label || "Model B"})`}
            value={form.response_b}
            onChange={(e) => setForm({ ...form, response_b: e.target.value })}
            multiline
            rows={5}
          />
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!canSubmit} onClick={onSubmit}>
          Add Pair
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function AutoAnnotateDialog({
  open,
  onClose,
  criterion,
  setCriterion,
  overwrite,
  setOverwrite,
  autoAnnotating,
  autoAnnotateResult,
  onRun,
}) {
  return (
    <Dialog open={open} onClose={() => !autoAnnotating && onClose()} maxWidth="sm" fullWidth>
      <DialogTitle>Auto-annotate with LLM judge</DialogTitle>
      <DialogContent dividers>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Walks each pair and asks an LLM judge to pick A, B, or tie. Side assignment is
          randomized per pair to neutralize position bias. Judge verdicts are tagged{" "}
          <code>llm-judge:&lt;model&gt;</code> in the annotator field — human annotations are
          preserved unless &quot;Overwrite&quot; is checked.
        </Typography>
        <TextField
          label="Criterion"
          value={criterion}
          onChange={(e) => setCriterion(e.target.value)}
          multiline
          minRows={3}
          fullWidth
        />
        <FormControlLabel
          sx={{ mt: 1 }}
          control={
            <Switch checked={overwrite} onChange={(e) => setOverwrite(e.target.checked)} />
          }
          label="Overwrite existing annotations"
        />
        {autoAnnotateResult && !autoAnnotating && (
          <Box sx={{ mt: 2, p: 1.5, bgcolor: "grey.50", borderRadius: 1 }}>
            <Typography variant="caption" color="text.secondary">
              Last run
            </Typography>
            <Typography variant="body2">
              Annotated <b>{autoAnnotateResult.annotated}</b> · Skipped {autoAnnotateResult.skipped}{" "}
              · Failed {autoAnnotateResult.failed}
            </Typography>
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={autoAnnotating}>
          Close
        </Button>
        <Button
          variant="contained"
          onClick={onRun}
          disabled={autoAnnotating || !criterion.trim()}
        >
          {autoAnnotating ? "Running…" : "Run judge"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

const EMPTY_SESSION_FORM = {
  session_name: "",
  source_type: "dialog_runs",
  run_id_a: "",
  run_id_b: "",
  eval_id_a: "",
  eval_id_b: "",
};

const EMPTY_MANUAL_PAIR_FORM = {
  question: "",
  response_a: "",
  response_b: "",
};

export default function PreferencePairsPanel() {
  const dispatch = useDispatch();
  const {
    preferenceSessions = [],
    activePreferenceSession,
    pairAnalytics,
    autoAnnotating = false,
    autoAnnotateResult,
    dialogRuns = [],
  } = useSelector((state) => state.simulation);
  const evaluationList = useSelector((state) => state.evaluation?.questionSet ?? []);

  const [createSessionOpen, setCreateSessionOpen] = useState(false);
  const [sessionForm, setSessionForm] = useState(EMPTY_SESSION_FORM);
  const [addPairOpen, setAddPairOpen] = useState(false);
  const [manualPairForm, setManualPairForm] = useState(EMPTY_MANUAL_PAIR_FORM);
  const [currentPairIndex, setCurrentPairIndex] = useState(0);
  const [annotationNotes, setAnnotationNotes] = useState("");
  const [blindMode, setBlindMode] = useState(true);
  const [showDiff, setShowDiff] = useState(false);
  const [autoAnnotateOpen, setAutoAnnotateOpen] = useState(false);
  const [autoAnnotateCriterion, setAutoAnnotateCriterion] = useState(
    "Which response better answers the user's request — more accurate, specific, and directly useful?"
  );
  const [autoAnnotateOverwrite, setAutoAnnotateOverwrite] = useState(false);

  const annotateRef = useRef(null);

  useEffect(() => {
    const session = activePreferenceSession;
    if (!session) return;
    const pairs = session.pairs || [];
    const handler = (e) => {
      if (shouldIgnoreAnnotationKeydown(e.target)) return;
      handleAnnotationKeydown(e.key, {
        annotateFn: annotateRef.current,
        pairs,
        currentPairIndex,
        setCurrentPairIndex,
      });
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [activePreferenceSession, currentPairIndex]);

  const handleBackFromAnnotation = () => {
    dispatch(clearActivePreferenceSession());
    setCurrentPairIndex(0);
    setAnnotationNotes("");
  };

  const handleOpenSession = (s) => {
    dispatch(fetchPreferenceSession(s._id));
    dispatch(fetchPairAnalytics(s._id));
    setCurrentPairIndex(0);
    setAnnotationNotes("");
  };

  const handleExportSession = (s) => {
    dispatch(exportDpo(s._id)).then((res) => {
      if (res.payload?.records) {
        downloadDpoRecords(res.payload.records, `dpo_${s.session_name || s._id}.jsonl`);
      }
    });
  };

  const handleCreateSession = () => {
    dispatch(
      createPreferenceSession({
        session_name: sessionForm.session_name,
        source_type: sessionForm.source_type,
        config: {},
      })
    ).then((res) => {
      if (!res.error && res.payload?.session?._id) {
        const newId = res.payload.session._id;
        importPairsAfterSessionCreate(dispatch, sessionForm, newId, {
          importDialogRunPairs,
          importEvaluationPairs,
          fetchPreferenceSessions,
        });
        setCreateSessionOpen(false);
        setSessionForm(EMPTY_SESSION_FORM);
      }
    });
  };

  const handleAddManualPair = () => {
    if (!activePreferenceSession?._id) return;
    dispatch(
      addManualPair({
        session_id: activePreferenceSession._id,
        question: manualPairForm.question,
        response_a: manualPairForm.response_a,
        response_b: manualPairForm.response_b,
      })
    ).then(() => {
      dispatch(fetchPreferenceSession(activePreferenceSession._id));
      setManualPairForm(EMPTY_MANUAL_PAIR_FORM);
      setAddPairOpen(false);
    });
  };

  const handleRunAutoAnnotate = () => {
    if (!activePreferenceSession?._id) return;
    dispatch(
      autoAnnotatePairs({
        sessionId: activePreferenceSession._id,
        criterion: autoAnnotateCriterion,
        overwrite: autoAnnotateOverwrite,
      })
    );
  };

  return (
    <>
      {activePreferenceSession ? (
        <PreferenceAnnotationView
          session={activePreferenceSession}
          pairAnalytics={pairAnalytics}
          currentPairIndex={currentPairIndex}
          setCurrentPairIndex={setCurrentPairIndex}
          annotationNotes={annotationNotes}
          setAnnotationNotes={setAnnotationNotes}
          blindMode={blindMode}
          setBlindMode={setBlindMode}
          showDiff={showDiff}
          setShowDiff={setShowDiff}
          annotateRef={annotateRef}
          autoAnnotating={autoAnnotating}
          onAddPair={() => setAddPairOpen(true)}
          onAutoAnnotate={() => setAutoAnnotateOpen(true)}
          onBack={handleBackFromAnnotation}
          dispatch={dispatch}
        />
      ) : (
        <>
          <Alert
            severity="info"
            icon={<InfoOutlinedIcon fontSize="small" />}
            sx={{ mb: 2, "& .MuiAlert-message": { fontSize: "0.85rem" } }}
          >
            <strong>Preference Pairs</strong> lets you compare two model responses side-by-side
            and mark which is better. Build a DPO-format dataset from dialog simulation runs,
            evaluations, or manual entry.
          </Alert>

          <Box display="flex" justifyContent="flex-end" mb={2}>
            <Button
              variant="contained"
              size="small"
              startIcon={<AddIcon />}
              onClick={() => setCreateSessionOpen(true)}
            >
              New Session
            </Button>
          </Box>

          <PreferenceSessionList
            sessions={preferenceSessions}
            onOpenSession={handleOpenSession}
            onExport={handleExportSession}
            onDelete={(id) => dispatch(deletePreferenceSession(id))}
          />
        </>
      )}

      <CreatePreferenceSessionDialog
        open={createSessionOpen}
        onClose={() => setCreateSessionOpen(false)}
        sessionForm={sessionForm}
        setSessionForm={setSessionForm}
        dialogRuns={dialogRuns}
        evaluationList={evaluationList}
        onCreate={handleCreateSession}
      />

      <AddManualPairDialog
        open={addPairOpen}
        onClose={() => setAddPairOpen(false)}
        session={activePreferenceSession}
        form={manualPairForm}
        setForm={setManualPairForm}
        onSubmit={handleAddManualPair}
      />

      <AutoAnnotateDialog
        open={autoAnnotateOpen}
        onClose={() => setAutoAnnotateOpen(false)}
        criterion={autoAnnotateCriterion}
        setCriterion={setAutoAnnotateCriterion}
        overwrite={autoAnnotateOverwrite}
        setOverwrite={setAutoAnnotateOverwrite}
        autoAnnotating={autoAnnotating}
        autoAnnotateResult={autoAnnotateResult}
        onRun={handleRunAutoAnnotate}
      />
    </>
  );
}
