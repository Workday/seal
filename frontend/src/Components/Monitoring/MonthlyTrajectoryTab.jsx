// Monthly Trajectory tab — task #239 + iter-192 calibration view.
// Reads /llm-judge/monthly-trajectory + /llm-judge/multicriteria-trajectory
// + /llm-judge/calibration to render:
//   - Verdict banner (SHIP / HOLD / DO NOT SHIP / INCONCLUSIVE)
//   - Decision matrix: months × {pass%, fail%, mean, ERROR%, P95}
//   - Per-criterion table when multi-criterion data is present
//   - Calibration view: judge↔human agreement per dim with
//     recommended_weights for the calibrated ship-decision blend
//
// Renders inside JudgeDashboard.jsx as a tab toggle (the two existing
// flat sections become tab "Runs"; this becomes tab "Monthly trajectory").

import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Card,
  CardContent,
  Typography,
  Button,
  Chip,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  ToggleButton,
  ToggleButtonGroup,
  CircularProgress,
  Alert,
  Tooltip,
  TextField,
  MenuItem,
  ListSubheader,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import {
  fetchMonthlyTrajectory,
  fetchMulticriteriaTrajectory,
  fetchCalibration,
  fetchCollections,
  triggerMulticriteriaSweep,
} from "../../Redux/Slice/JudgeSlice";

const VERDICT_COLOR = {
  SHIP: "success",
  HOLD: "warning",
  DO_NOT_SHIP: "error",
  INCONCLUSIVE: "default",
};

function formatGapValue(gap) {
  if (gap == null) return "—";
  const sign = gap >= 0 ? "+" : "";
  return sign + gap.toFixed(3);
}

function pctCell(value, prevValue) {
  if (value == null) return <span style={{ color: "#999" }}>—</span>;
  const v = value.toFixed?.(1) ?? value;
  let color = "inherit";
  if (prevValue != null) {
    const delta = value - prevValue;
    if (delta > 0.5) color = "#2e7d32";
    else if (delta < -0.5) color = "#c62828";
  }
  return <span style={{ color, fontVariantNumeric: "tabular-nums" }}>{v}%</span>;
}

function meanCell(value) {
  if (value == null) return "—";
  return Number(value).toFixed(3);
}

export default function MonthlyTrajectoryTab() {
  const dispatch = useDispatch();
  const collections = useSelector((s) => s.judge.collections || []);
  // Collection→Dataset selection. sourceTag is null until a dataset is chosen
  // (guards the trajectory fetch so it never fires with an empty subject).
  const [collectionId, setCollectionId] = useState(null);
  const [sourceTag, setSourceTag] = useState(null);
  const [rubricSet, setRubricSet] = useState("seller_companion_v1");
  const [mode, setMode] = useState("single"); // 'single' | 'multi' | 'calibration'
  const [sweeping, setSweeping] = useState(false);

  const [trajectory, setTrajectory] = useState(null);
  const [multiTrajectory, setMultiTrajectory] = useState(null);
  const [calibration, setCalibration] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  // Load the collection→dataset catalog on mount.
  useEffect(() => {
    dispatch(fetchCollections());
  }, [dispatch]);

  // The trace datasets in the currently-selected collection (only trace
  // datasets have a month-bucketed judge trend; Q&A datasets go to Eval Studio).
  const currentCollection = collections.find((c) => c.collection_id === collectionId);
  const traceDatasets = (currentCollection?.datasets || []).filter(
    (d) => d.kind === "traces"
  );
  const qnaDatasets = (currentCollection?.datasets || []).filter(
    (d) => d.kind === "qna"
  );

  // Default to the first collection that has a trace dataset, then its first
  // trace dataset — instead of a hardcoded "magneto-prod".
  useEffect(() => {
    if (collectionId != null || collections.length === 0) return;
    const firstWithTraces =
      collections.find((c) => (c.datasets || []).some((d) => d.kind === "traces")) ||
      collections[0];
    if (firstWithTraces) {
      setCollectionId(firstWithTraces.collection_id);
      const firstDs = (firstWithTraces.datasets || []).find((d) => d.kind === "traces");
      if (firstDs) setSourceTag(firstDs.source_tag);
    }
  }, [collections, collectionId]);

  // When the collection changes, snap the dataset to its first trace dataset.
  const onCollectionChange = (cid) => {
    setCollectionId(cid);
    const c = collections.find((x) => x.collection_id === cid);
    const firstDs = (c?.datasets || []).find((d) => d.kind === "traces");
    setSourceTag(firstDs ? firstDs.source_tag : null);
  };

  const refresh = async () => {
    if (!sourceTag) return; // no trace dataset selected yet
    setLoading(true);
    setError(null);
    try {
      if (mode === "single") {
        const r = await dispatch(fetchMonthlyTrajectory({ source_tag: sourceTag })).unwrap();
        setTrajectory(r);
      } else if (mode === "multi") {
        const r = await dispatch(
          fetchMulticriteriaTrajectory({ source_tag: sourceTag, rubric_set_name: rubricSet })
        ).unwrap();
        setMultiTrajectory(r);
      } else if (mode === "calibration") {
        const r = await dispatch(
          fetchCalibration({ source_tag: sourceTag, rubric_set_name: rubricSet, threshold: 0.5 })
        ).unwrap();
        setCalibration(r);
      }
    } catch (e) {
      setError(typeof e === "string" ? e : e?.message || JSON.stringify(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, sourceTag, rubricSet]);

  // Run a judge sweep for the selected trace dataset, then refresh + reload
  // the catalog so newly-scored buckets show up.
  const runSweep = async () => {
    if (!sourceTag) return;
    setSweeping(true);
    setError(null);
    try {
      await dispatch(
        triggerMulticriteriaSweep({ source_tag: sourceTag, rubric_set_name: rubricSet })
      ).unwrap();
      await dispatch(fetchCollections());
      await refresh();
    } catch (e) {
      setError(typeof e === "string" ? e : e?.message || JSON.stringify(e));
    } finally {
      setSweeping(false);
    }
  };

  const verdict = trajectory?.verdict;

  return (
    <Box sx={{ p: 2 }}>
      <Box display="flex" gap={2} alignItems="center" flexWrap="wrap" mb={2}>
        <Typography variant="h6">Monthly Trajectory</Typography>
        {/* Collection → Dataset picker (replaces free-text source_tag). */}
        <TextField
          select
          size="small"
          label="Collection"
          value={collectionId || ""}
          onChange={(e) => onCollectionChange(e.target.value)}
          sx={{ width: 220 }}
          helperText="the folder you added data to"
        >
          {collections.length === 0 && (
            <MenuItem value="" disabled>No collections yet</MenuItem>
          )}
          {collections.map((c) => (
            <MenuItem key={c.collection_id} value={c.collection_id}>
              {c.collection_id} ({c.n_datasets})
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          size="small"
          label="Dataset"
          value={sourceTag || ""}
          onChange={(e) => setSourceTag(e.target.value)}
          sx={{ width: 260 }}
          helperText={
            qnaDatasets.length
              ? `${qnaDatasets.length} Q&A dataset(s) → Eval Studio`
              : "trace dataset scored by the judge"
          }
          disabled={traceDatasets.length === 0}
        >
          {traceDatasets.length === 0 && (
            <MenuItem value="" disabled>No trace datasets in this collection</MenuItem>
          )}
          {traceDatasets.map((d) => (
            <MenuItem key={d.source_tag} value={d.source_tag}>
              {d.label || d.source_tag}
              {" — "}
              {d.count} traces
              {d.buckets ? ` · ${d.buckets} buckets` : ""}
              {d.runs === 0 ? " · not scored" : ""}
            </MenuItem>
          ))}
          {qnaDatasets.length > 0 && (
            <ListSubheader>Q&A datasets (use in Eval Studio)</ListSubheader>
          )}
          {qnaDatasets.map((d) => (
            <MenuItem key={`qna-${d.question_set_id}`} value="" disabled>
              {d.label} — {d.count} pairs → Eval Studio
            </MenuItem>
          ))}
        </TextField>
        <ToggleButtonGroup
          exclusive
          size="small"
          value={mode}
          onChange={(_, v) => v && setMode(v)}
        >
          <ToggleButton value="single">Single</ToggleButton>
          <ToggleButton value="multi">Multi-criterion</ToggleButton>
          <ToggleButton value="calibration">Calibration</ToggleButton>
        </ToggleButtonGroup>
        {mode !== "single" && (
          <TextField
            size="small"
            label="rubric_set_name"
            value={rubricSet}
            onChange={(e) => setRubricSet(e.target.value)}
            sx={{ width: 220 }}
          />
        )}
        <Button
          size="small"
          variant="outlined"
          startIcon={loading ? <CircularProgress size={16} /> : <RefreshIcon />}
          onClick={refresh}
          disabled={loading || !sourceTag}
        >
          Refresh
        </Button>
        <Tooltip title="Run the multi-criterion judge sweep for this dataset now">
          <span>
            <Button
              size="small"
              variant="contained"
              color="primary"
              startIcon={sweeping ? <CircularProgress size={16} /> : <PlayArrowIcon />}
              onClick={runSweep}
              disabled={sweeping || !sourceTag}
            >
              Run sweep
            </Button>
          </span>
        </Tooltip>
      </Box>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {/* Single-criterion trajectory */}
      {mode === "single" && trajectory && (
        <>
          <Box display="flex" gap={2} alignItems="center" mb={2}>
            <Typography variant="subtitle1">Verdict:</Typography>
            <Chip
              label={verdict || "—"}
              color={VERDICT_COLOR[verdict] || "default"}
              size="medium"
            />
            <Typography variant="caption" color="text.secondary">
              ({trajectory.n_months} months)
            </Typography>
          </Box>
          <TableContainer component={Paper} sx={{ mb: 2 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell sx={{ fontWeight: 700 }}>Month</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>N</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>Pass ≥0.75</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>Fail &lt;0.25</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>Mean</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>ERROR count</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>P95 latency</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {(trajectory.months || []).map((m, i) => {
                  const prev = (trajectory.months || [])[i - 1];
                  return (
                    <TableRow key={m.year_month}>
                      <TableCell>{m.year_month}</TableCell>
                      <TableCell>{m.n} ({m.n_real} real)</TableCell>
                      <TableCell>{pctCell(m.pass_pct, prev?.pass_pct)}</TableCell>
                      <TableCell>{pctCell(m.fail_pct, prev?.fail_pct)}</TableCell>
                      <TableCell>{meanCell(m.mean)}</TableCell>
                      <TableCell>{m.error_count}</TableCell>
                      <TableCell>
                        {m.p95_ms != null ? `${(m.p95_ms / 1000).toFixed(0)}s` : "—"}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </TableContainer>
          {(trajectory.persistent_failures || []).length > 0 && (
            <Card sx={{ mb: 2 }}>
              <CardContent>
                <Typography variant="subtitle2" mb={1}>
                  Persistent-failure queries (ERROR in ≥3 months)
                </Typography>
                {trajectory.persistent_failures.map((pf) => (
                  <Box key={pf.query || pf.months?.join("-")} sx={{ borderLeft: "3px solid #c62828", pl: 1, mb: 1 }}>
                    <Typography variant="caption" color="text.secondary">
                      {pf.months.join(", ")}
                    </Typography>
                    <Typography variant="body2">{pf.query}</Typography>
                  </Box>
                ))}
              </CardContent>
            </Card>
          )}
        </>
      )}

      {/* Multi-criterion per-month per-dim matrix */}
      {mode === "multi" && multiTrajectory && (
        <TableContainer component={Paper} sx={{ mb: 2 }}>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ fontWeight: 700 }}>Month</TableCell>
                {(multiTrajectory.dim_keys || []).map((d) => (
                  <TableCell key={d} sx={{ fontWeight: 700 }}>{d}</TableCell>
                ))}
                <TableCell sx={{ fontWeight: 700 }}>OVERALL</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {(multiTrajectory.months || []).map((m) => (
                <TableRow key={m.year_month}>
                  <TableCell>
                    {m.year_month}
                    <Typography variant="caption" sx={{ display: "block", color: "text.secondary" }}>
                      n={m.n_real}
                    </Typography>
                  </TableCell>
                  {(multiTrajectory.dim_keys || []).map((d) => {
                    const cell = m.dims?.[d];
                    return (
                      <TableCell key={d}>
                        {cell?.mean != null ? (
                          <Tooltip title={`pass ${cell.pass_pct?.toFixed(1)}% / fail ${cell.fail_pct?.toFixed(1)}%`}>
                            <span>{cell.mean.toFixed(3)}</span>
                          </Tooltip>
                        ) : "—"}
                      </TableCell>
                    );
                  })}
                  <TableCell sx={{ fontWeight: 600 }}>
                    {m.overall?.mean != null ? m.overall.mean.toFixed(3) : "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      {/* Calibration view */}
      {mode === "calibration" && calibration && (
        <>
          <Card sx={{ mb: 2 }}>
            <CardContent>
              <Typography variant="subtitle2" mb={1}>
                Recommended ship-decision weights (positive-gap-only)
              </Typography>
              <Box display="flex" gap={1} flexWrap="wrap">
                {Object.entries(calibration.recommended_weights || {}).map(([d, w]) => (
                  <Chip
                    key={d}
                    label={`${d}: ${(w * 100).toFixed(0)}%`}
                    color={w > 0 ? "primary" : "default"}
                    variant={w > 0 ? "filled" : "outlined"}
                    size="small"
                  />
                ))}
              </Box>
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
                Dims with non-positive gap (e.g. inverted safety, noise factual) are dropped from the blend.
              </Typography>
            </CardContent>
          </Card>
          <TableContainer component={Paper}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell sx={{ fontWeight: 700 }}>Dim</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>👍 N</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>👎 N</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>⚪ no_fb N</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>👍 mean</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>👎 mean</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>Gap</TableCell>
                  <TableCell sx={{ fontWeight: 700 }}>Cohen's κ</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {Object.entries(calibration.dims || {}).map(([d, s]) => (
                  <TableRow key={d}>
                    <TableCell>{d}</TableCell>
                    <TableCell>{s.n_pos}</TableCell>
                    <TableCell>{s.n_neg}</TableCell>
                    <TableCell>{s.n_no_fb}</TableCell>
                    <TableCell>{s.mean_pos != null ? s.mean_pos.toFixed(3) : "—"}</TableCell>
                    <TableCell>{s.mean_neg != null ? s.mean_neg.toFixed(3) : "—"}</TableCell>
                    <TableCell>
                      <span style={{
                        color: (s.gap_pos_minus_neg || 0) > 0 ? "#2e7d32" : "#c62828",
                        fontWeight: 600,
                      }}>
                        {formatGapValue(s.gap_pos_minus_neg)}
                      </span>
                    </TableCell>
                    <TableCell>{s.cohens_kappa != null ? s.cohens_kappa.toFixed(3) : "—"}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </>
      )}
    </Box>
  );
}
