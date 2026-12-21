// Dropdown of Ground Truth Q&A datasets (question_set_id).
// Same source as Eval Studio's "Select Question set".

import React, { useEffect, useMemo } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  CircularProgress,
} from "@mui/material";
import { fetchQuestionSet } from "../../Redux/Slice/EvalStudioSlice";

function datasetId(entry) {
  if (typeof entry === "string") return entry;
  return entry?.question_set_id || entry?.name || "";
}

function datasetLabel(entry) {
  if (typeof entry === "string") return entry;
  const id = datasetId(entry);
  const count = entry?.count ?? entry?.pairs;
  return count != null ? `${id} (${count})` : id;
}

export default function QuestionSetSelector({
  value,
  onChange,
  label = "Q&A Dataset",
  fullWidth = true,
  size = "small",
  sx = {},
  disabled = false,
}) {
  const dispatch = useDispatch();
  const evalState = useSelector((s) => s.evaluation);
  const questionSet = evalState?.questionSet;
  const loading = evalState?.loading && (!Array.isArray(questionSet) || questionSet.length === 0);

  useEffect(() => {
    dispatch(fetchQuestionSet());
  }, [dispatch]);

  const items = useMemo(() => {
    const raw = Array.isArray(questionSet) ? questionSet : [];
    return raw
      .map((entry) => {
        const id = datasetId(entry);
        return id ? { value: id, label: datasetLabel(entry) } : null;
      })
      .filter(Boolean);
  }, [questionSet]);

  return (
    <FormControl
      fullWidth={fullWidth}
      size={size}
      sx={sx}
      disabled={disabled || loading}
      data-testid="qa-dataset-select"
    >
      <InputLabel>{label}</InputLabel>
      <Select
        value={value || ""}
        label={label}
        onChange={(e) => onChange?.(e.target.value)}
      >
        {loading && (
          <MenuItem disabled value="">
            <CircularProgress size={14} sx={{ mr: 1 }} /> Loading…
          </MenuItem>
        )}
        {!loading && items.length === 0 && (
          <MenuItem disabled value="">
            No Q&A datasets yet — generate Q&A in Ground Truth
          </MenuItem>
        )}
        {!loading &&
          items.map((it) => (
            <MenuItem key={it.value} value={it.value}>
              {it.label}
            </MenuItem>
          ))}
      </Select>
    </FormControl>
  );
}
