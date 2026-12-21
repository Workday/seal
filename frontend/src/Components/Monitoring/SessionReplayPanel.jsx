// ADR-021 Phase 3 — Session replay panel.
//
// Plays back an agent session span-by-span with per-step annotation capture.
// Reviewers can step Prev/Next/Play/Pause through the frozen step order,
// record verdicts (correct / incorrect / ambiguous / flagged) and free-text
// notes, and flip the session status to complete when done.
//
// Design: the replay stays read-only against the underlying trace doc — all
// human input lives on the session. Annotations are upserted one at a time
// so a crash mid-review preserves everything typed so far.
import React, { useEffect, useMemo, useState, useCallback } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Divider,
  IconButton,
  LinearProgress,
  Paper,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import NavigateBeforeIcon from "@mui/icons-material/NavigateBefore";
import NavigateNextIcon from "@mui/icons-material/NavigateNext";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import PauseIcon from "@mui/icons-material/Pause";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import DoneAllIcon from "@mui/icons-material/DoneAll";
import {
  annotateSessionStep,
  updateSessionStatus,
} from "../../Redux/Slice/SessionSlice";

// Verdict chip palette — kept in sync with the allowed-verdicts list on the
// backend (trace_import_service.annotate_session_step).
const VERDICTS = [
  { key: "correct", label: "Correct", color: "success" },
  { key: "incorrect", label: "Incorrect", color: "error" },
  { key: "ambiguous", label: "Ambiguous", color: "warning" },
  { key: "flagged", label: "Flagged", color: "info" },
];

const STATUS_COLORS = { in_review: "default", complete: "success", abandoned: "default" };

function truncate(s, n = 220) {
  if (!s) return "";
  const str = typeof s === "string" ? s : JSON.stringify(s);
  return str.length > n ? str.slice(0, n) + "…" : str;
}

function verdictIconColor(verdict) {
  if (verdict === "correct") return "success.main";
  if (verdict === "incorrect") return "error.main";
  if (verdict === "flagged") return "info.main";
  return "warning.main";
}

function spanById(spans, id) {
  if (!Array.isArray(spans) || !id) return null;
  return spans.find((s) => String(s.span_id ?? s.id) === String(id)) || null;
}

export default function SessionReplayPanel({ session, onBack }) {
  const dispatch = useDispatch();
  const { annotating } = useSelector((state) => state.sessions);

  const spans = session?.trace?.spans || [];
  const stepOrder = session?.step_order || [];
  const annotations = session?.annotations || {};
  const total = stepOrder.length;

  const [currentIdx, setCurrentIdx] = useState(0);
  const [noteDraft, setNoteDraft] = useState("");
  const [verdictDraft, setVerdictDraft] = useState(null);
  const [dirty, setDirty] = useState(false);
  const [playing, setPlaying] = useState(false);

  const currentSpanId = stepOrder[currentIdx] || null;
  const currentSpan = useMemo(
    () => spanById(spans, currentSpanId),
    [spans, currentSpanId]
  );
  const currentAnnotation = currentSpanId ? annotations[currentSpanId] : null;

  // Hydrate the note/verdict drafts whenever we move to a different span.
  // Without this, switching steps would appear to drop the reviewer's saved
  // verdict (because the local draft state wouldn't reflect what's on the
  // server).
  useEffect(() => {
    setNoteDraft(currentAnnotation?.note || "");
    setVerdictDraft(currentAnnotation?.verdict || null);
    setDirty(false);
  }, [currentSpanId, currentAnnotation?.note, currentAnnotation?.verdict]);

  const goto = useCallback(
    (idx) => {
      if (idx < 0 || idx >= total) return;
      setCurrentIdx(idx);
    },
    [total]
  );

  const handlePrev = () => goto(currentIdx - 1);
  const handleNext = () => goto(currentIdx + 1);
  const togglePlay = () => setPlaying((p) => !p);

  // Autoplay: advance one step per 1.2s while playing. Stops at the end so
  // playback doesn't wrap around silently.
  useEffect(() => {
    if (!playing) return undefined;
    if (currentIdx >= total - 1) {
      setPlaying(false);
      return undefined;
    }
    const t = setTimeout(() => setCurrentIdx((i) => Math.min(total - 1, i + 1)), 1200);
    return () => clearTimeout(t);
  }, [playing, currentIdx, total]);

  // Keyboard: ←/→ navigate, 1-4 pick verdict, Enter saves.
  // Guard against typing inside the notes TextField — otherwise typing the
  // digit "1" would fire the verdict shortcut.
  useEffect(() => {
    const handler = (e) => {
      if (!session) return;
      const tag = (e.target?.tagName || "").toLowerCase();
      const isInput =
        tag === "input" || tag === "textarea" || e.target?.isContentEditable;
      if (e.key === "ArrowLeft" && !isInput) {
        e.preventDefault();
        handlePrev();
      } else if (e.key === "ArrowRight" && !isInput) {
        e.preventDefault();
        handleNext();
      } else if (!isInput && ["1", "2", "3", "4"].includes(e.key)) {
        e.preventDefault();
        const v = VERDICTS[parseInt(e.key, 10) - 1];
        if (v) {
          setVerdictDraft(v.key);
          setDirty(true);
        }
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [session, currentIdx, total]);

  const handleSave = async () => {
    if (!session?.session_id || !currentSpanId) return;
    await dispatch(
      annotateSessionStep({
        sessionId: session.session_id,
        spanId: currentSpanId,
        note: noteDraft,
        verdict: verdictDraft,
      })
    );
    setDirty(false);
  };

  const handleSaveAndNext = async () => {
    await handleSave();
    handleNext();
  };

  const handleMarkComplete = async () => {
    if (!session?.session_id) return;
    await dispatch(
      updateSessionStatus({ sessionId: session.session_id, status: "complete" })
    );
  };

  if (!session) {
    return (
      <Box sx={{ p: 4, textAlign: "center" }}>
        <Typography color="text.secondary">No session selected.</Typography>
        {onBack && (
          <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mt: 2 }}>
            Back
          </Button>
        )}
      </Box>
    );
  }

  if (total === 0) {
    return (
      <Box sx={{ p: 4 }}>
        <Button startIcon={<ArrowBackIcon />} onClick={onBack} sx={{ mb: 2 }}>
          Back to sessions
        </Button>
        <Alert severity="warning">
          This session has no steps to replay. The underlying trace may have
          been re-imported without spans.
        </Alert>
      </Box>
    );
  }

  const annotatedCount = stepOrder.filter(
    (sid) => annotations[sid] && (annotations[sid].verdict || annotations[sid].note)
  ).length;
  const progress = total > 0 ? (annotatedCount / total) * 100 : 0;

  return (
    <Box sx={{ display: "flex", flexDirection: "column", height: "calc(100vh - 120px)" }}>
      {/* Header */}
      <Box
        sx={{
          display: "flex",
          alignItems: "center",
          gap: 2,
          px: 2,
          py: 1,
          borderBottom: "1px solid",
          borderColor: "divider",
          bgcolor: "background.paper",
          flexWrap: "wrap",
        }}
      >
        <Button size="small" startIcon={<ArrowBackIcon />} onClick={onBack}>
          Back to sessions
        </Button>
        <Divider orientation="vertical" flexItem />
        <Typography variant="subtitle1" fontWeight={600} noWrap sx={{ maxWidth: 400 }}>
          {session.session_name}
        </Typography>
        <Chip
          size="small"
          label={session.status}
          color={STATUS_COLORS[session.status] || "default"}
        />
        <Chip
          size="small"
          variant="outlined"
          label={`${annotatedCount} / ${total} annotated`}
        />
        <Box sx={{ flex: 1 }} />
        {session.status !== "complete" && (
          <Tooltip title="Mark session review as complete">
            <span>
              <Button
                size="small"
                startIcon={<DoneAllIcon />}
                variant="outlined"
                color="success"
                onClick={handleMarkComplete}
              >
                Mark complete
              </Button>
            </span>
          </Tooltip>
        )}
      </Box>

      <LinearProgress
        variant="determinate"
        value={progress}
        sx={{ height: 4 }}
      />

      {/* Body: left = step navigator, right = step detail + annotation */}
      <Box sx={{ display: "flex", flex: 1, overflow: "hidden" }}>
        {/* Step navigator */}
        <Box
          sx={{
            width: 320,
            borderRight: "1px solid",
            borderColor: "divider",
            display: "flex",
            flexDirection: "column",
            overflow: "hidden",
          }}
        >
          <Box
            sx={{
              px: 1.5,
              py: 0.5,
              borderBottom: "1px solid",
              borderColor: "divider",
              bgcolor: "#fafbfc",
            }}
          >
            <Typography variant="caption" fontWeight={600} color="text.secondary">
              STEPS
            </Typography>
          </Box>
          <Box sx={{ flex: 1, overflow: "auto" }}>
            {stepOrder.map((sid, idx) => {
              const s = spanById(spans, sid);
              const ann = annotations[sid];
              const isCurrent = idx === currentIdx;
              return (
                <Box
                  key={sid}
                  onClick={() => goto(idx)}
                  sx={{
                    px: 1.5,
                    py: 0.75,
                    cursor: "pointer",
                    bgcolor: isCurrent ? "action.selected" : "transparent",
                    borderBottom: "1px solid",
                    borderColor: "divider",
                    "&:hover": { bgcolor: "action.hover" },
                  }}
                >
                  <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                    <Typography
                      variant="caption"
                      sx={{
                        minWidth: 28,
                        color: "text.secondary",
                        fontFamily: "monospace",
                      }}
                    >
                      {idx + 1}
                    </Typography>
                    <Typography
                      variant="body2"
                      fontWeight={isCurrent ? 600 : 400}
                      noWrap
                      sx={{ flex: 1 }}
                    >
                      {s?.name || sid}
                    </Typography>
                    {ann?.verdict && (
                      <CheckCircleIcon
                        sx={{
                          fontSize: 14,
                          color: verdictIconColor(ann.verdict),
                        }}
                      />
                    )}
                  </Box>
                  {s?.span_type && (
                    <Chip
                      size="small"
                      label={s.span_type}
                      variant="outlined"
                      sx={{ mt: 0.25, height: 16, fontSize: "0.65rem" }}
                    />
                  )}
                </Box>
              );
            })}
          </Box>
        </Box>

        {/* Step detail + annotation */}
        <Box sx={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden" }}>
          {/* Transport controls */}
          <Box
            sx={{
              display: "flex",
              alignItems: "center",
              gap: 1,
              px: 1.5,
              py: 0.75,
              borderBottom: "1px solid",
              borderColor: "divider",
              bgcolor: "#fafbfc",
            }}
          >
            <Tooltip title="Previous step (←)">
              <span>
                <IconButton size="small" onClick={handlePrev} disabled={currentIdx === 0}>
                  <NavigateBeforeIcon />
                </IconButton>
              </span>
            </Tooltip>
            <Tooltip title={playing ? "Pause" : "Play"}>
              <span>
                <IconButton size="small" onClick={togglePlay} disabled={currentIdx >= total - 1}>
                  {playing ? <PauseIcon /> : <PlayArrowIcon />}
                </IconButton>
              </span>
            </Tooltip>
            <Tooltip title="Next step (→)">
              <span>
                <IconButton size="small" onClick={handleNext} disabled={currentIdx >= total - 1}>
                  <NavigateNextIcon />
                </IconButton>
              </span>
            </Tooltip>
            <Typography variant="body2" color="text.secondary" sx={{ ml: 1 }}>
              Step {currentIdx + 1} of {total}
            </Typography>
            <Box sx={{ flex: 1 }} />
            <Typography variant="caption" color="text.secondary">
              Keyboard: ←/→ navigate · 1-4 pick verdict
            </Typography>
          </Box>

          <Box sx={{ flex: 1, overflow: "auto", p: 2 }}>
            {/* Span summary */}
            <Paper variant="outlined" sx={{ p: 1.5, mb: 2 }}>
              <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
                <Typography variant="subtitle2" fontWeight={700}>
                  {currentSpan?.name || currentSpanId}
                </Typography>
                {currentSpan?.span_type && (
                  <Chip size="small" label={currentSpan.span_type} variant="outlined" />
                )}
                {currentSpan?.status && (
                  <Chip
                    size="small"
                    label={String(currentSpan.status).replace("SpanStatusCode.", "")}
                    color={String(currentSpan.status).includes("OK") ? "success" : "default"}
                  />
                )}
              </Stack>
              {currentSpan?.inputs && (
                <Box sx={{ mb: 1 }}>
                  <Typography variant="caption" color="text.secondary" fontWeight={600}>
                    INPUT
                  </Typography>
                  <Box
                    component="pre"
                    sx={{
                      fontSize: "0.75rem",
                      bgcolor: "#fafbfc",
                      p: 1,
                      borderRadius: 0.5,
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-word",
                      m: 0,
                      mt: 0.5,
                    }}
                  >
                    {truncate(currentSpan.inputs, 2000)}
                  </Box>
                </Box>
              )}
              {currentSpan?.outputs && (
                <Box>
                  <Typography variant="caption" color="text.secondary" fontWeight={600}>
                    OUTPUT
                  </Typography>
                  <Box
                    component="pre"
                    sx={{
                      fontSize: "0.75rem",
                      bgcolor: "#fafbfc",
                      p: 1,
                      borderRadius: 0.5,
                      whiteSpace: "pre-wrap",
                      wordBreak: "break-word",
                      m: 0,
                      mt: 0.5,
                    }}
                  >
                    {truncate(currentSpan.outputs, 2000)}
                  </Box>
                </Box>
              )}
            </Paper>

            {/* Annotation form */}
            <Paper variant="outlined" sx={{ p: 1.5 }}>
              <Typography variant="subtitle2" fontWeight={700} gutterBottom>
                Annotation
              </Typography>
              <Stack direction="row" spacing={1} sx={{ mb: 1.5, flexWrap: "wrap" }}>
                {VERDICTS.map((v, i) => (
                  <Chip
                    key={v.key}
                    label={`${i + 1}. ${v.label}`}
                    clickable
                    color={verdictDraft === v.key ? v.color : "default"}
                    variant={verdictDraft === v.key ? "filled" : "outlined"}
                    onClick={() => {
                      setVerdictDraft(v.key);
                      setDirty(true);
                    }}
                    size="small"
                  />
                ))}
                {verdictDraft && (
                  <Chip
                    label="Clear verdict"
                    size="small"
                    variant="outlined"
                    onClick={() => {
                      setVerdictDraft(null);
                      setDirty(true);
                    }}
                  />
                )}
              </Stack>
              <TextField
                label="Notes"
                value={noteDraft}
                onChange={(e) => {
                  setNoteDraft(e.target.value);
                  setDirty(true);
                }}
                fullWidth
                multiline
                minRows={3}
                size="small"
              />
              <Stack direction="row" spacing={1} sx={{ mt: 1.5 }}>
                <Button
                  variant="contained"
                  size="small"
                  onClick={handleSave}
                  disabled={!dirty || annotating}
                  startIcon={annotating ? <CircularProgress size={14} /> : null}
                >
                  Save
                </Button>
                <Button
                  variant="outlined"
                  size="small"
                  onClick={handleSaveAndNext}
                  disabled={!dirty || annotating || currentIdx >= total - 1}
                >
                  Save &amp; Next
                </Button>
                {currentAnnotation?.annotated_at && (
                  <Typography variant="caption" color="text.secondary" sx={{ alignSelf: "center" }}>
                    Last saved: {new Date(currentAnnotation.annotated_at).toLocaleString()}
                    {currentAnnotation.annotated_by ? ` by ${currentAnnotation.annotated_by}` : ""}
                  </Typography>
                )}
              </Stack>
            </Paper>
          </Box>
        </Box>
      </Box>
    </Box>
  );
}
