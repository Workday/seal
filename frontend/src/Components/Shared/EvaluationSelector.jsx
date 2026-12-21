// Shared evaluation/collection selector — replaces three separate
// fetchEvaluation+dropdown loops across EvalStudio, MonitoringDashboard,
// and Report (iter-191.3). Single Redux fetch, consistent lifecycle-
// phase handling, identical UX everywhere this control appears.
//
// API:
//   <EvaluationSelector
//     value={selectedEvalName}
//     onChange={(name, fullDoc) => ...}
//     phase="development" | "production" | "all"
//     label="Evaluation"
//     allowAll={false}
//     fullWidth={true}
//   />

import React, { useEffect, useMemo } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  CircularProgress,
} from "@mui/material";
import { fetchEvaluation } from "../../Redux/Slice/EvalStudioSlice";

export default function EvaluationSelector({
  value,
  onChange,
  phase = "all",
  label = "Evaluation",
  allowAll = false,
  fullWidth = true,
  size = "small",
  sx = {},
  disabled = false,
}) {
  const dispatch = useDispatch();
  const evalState = useSelector((s) => s.evaluation);
  const evaluations = evalState?.evaluations || [];
  const loading = evalState?.loading;

  useEffect(() => {
    // Each invocation requests its preferred phase; the slice caches the
    // most recent fetch's results. Three panels using `phase=all` will
    // produce one fetch + 3 reads. If they ask for different phases the
    // last writer wins — historical behavior preserved from before this
    // shared component.
    dispatch(fetchEvaluation(phase));
  }, [dispatch, phase]);

  const items = useMemo(() => {
    const out = [];
    if (allowAll) out.push({ value: "", label: "All" });
    for (const e of evaluations || []) {
      const name = e?.evaluation_name || e?.name;
      if (name) out.push({ value: name, label: name, doc: e });
    }
    return out;
  }, [evaluations, allowAll]);

  const handleChange = (e) => {
    const v = e.target.value;
    const item = items.find((i) => i.value === v);
    onChange?.(v, item?.doc);
  };

  return (
    <FormControl fullWidth={fullWidth} size={size} sx={sx} disabled={disabled || loading}>
      <InputLabel>{label}</InputLabel>
      <Select value={value || ""} label={label} onChange={handleChange}>
        {loading && (
          <MenuItem disabled value="">
            <CircularProgress size={14} sx={{ mr: 1 }} /> Loading…
          </MenuItem>
        )}
        {!loading &&
          items.map((it) => (
            <MenuItem key={it.value || "__all__"} value={it.value}>
              {it.label}
            </MenuItem>
          ))}
      </Select>
    </FormControl>
  );
}
