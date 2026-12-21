// Shared file-upload modal — replaces BulkUpload (Q&A CSV) and
// TraceBrowser's inline file-input modal (trace JSON) per iter-191.6.
// One component, one upload UX, two formats:
//
//   <FileUploadModal
//     open={open}
//     onClose={() => setOpen(false)}
//     format="collection"   // "collection" | "trace"
//     onSubmit={async ({ file, name, extra }) => { ... }}
//     extraFields={[{ key: "intent", label: "Intent", type: "text" }]}
//     accept=".csv,.xlsx,.json"
//     maxBytes={50 * 1024 * 1024}
//   />
//
// Behavior:
//   - Drag-and-drop or click-to-browse.
//   - Preview filename + size before submit.
//   - Format-specific defaults: collection accepts .csv/.xlsx, trace
//     accepts .json. extra fields render as a column of TextField/Select
//     inputs above the dropzone.
//   - Submit shows progress + reports errors inline.

import React, { useCallback, useRef, useState } from "react";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Box,
  Button,
  TextField,
  Typography,
  CircularProgress,
  Alert,
  MenuItem,
} from "@mui/material";
import CloudUploadIcon from "@mui/icons-material/CloudUpload";

const DEFAULT_ACCEPT = {
  collection: ".csv,.xlsx,.xls",
  trace: ".json",
};

const FORMAT_LABELS = {
  collection: "Upload bulk Q&A collection",
  trace: "Upload trace JSON",
};

function readableBytes(b) {
  if (!b) return "0 B";
  const k = 1024;
  if (b < k) return `${b} B`;
  if (b < k * k) return `${(b / k).toFixed(1)} KB`;
  return `${(b / k / k).toFixed(2)} MB`;
}

export default function FileUploadModal({
  open,
  onClose,
  format = "collection",
  title,
  onSubmit,
  extraFields = [],
  accept,
  maxBytes = 50 * 1024 * 1024, // 50 MB default
  submitLabel = "Upload",
}) {
  const fileInputRef = useRef(null);
  const [file, setFile] = useState(null);
  const [name, setName] = useState("");
  const [extras, setExtras] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [dragActive, setDragActive] = useState(false);

  const acceptStr = accept || DEFAULT_ACCEPT[format] || "";

  const reset = useCallback(() => {
    setFile(null);
    setName("");
    setExtras({});
    setError(null);
    setSubmitting(false);
  }, []);

  const handleClose = () => {
    if (submitting) return;
    reset();
    onClose?.();
  };

  const validateAndSet = (f) => {
    setError(null);
    if (!f) return;
    if (maxBytes && f.size > maxBytes) {
      setError(`File ${readableBytes(f.size)} exceeds ${readableBytes(maxBytes)} cap.`);
      return;
    }
    setFile(f);
    if (!name) setName(f.name.replace(/\.(csv|xlsx?|json)$/i, ""));
  };

  const handleDrop = (e) => {
    e.preventDefault();
    setDragActive(false);
    const f = e.dataTransfer.files?.[0];
    validateAndSet(f);
  };

  const handleSubmit = async () => {
    if (!file) {
      setError("Pick a file first.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await onSubmit?.({ file, name, extras });
      reset();
      onClose?.();
    } catch (e) {
      setError(e?.message || String(e));
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={!!open} onClose={handleClose} maxWidth="sm" fullWidth>
      <DialogTitle>{title || FORMAT_LABELS[format] || "Upload file"}</DialogTitle>
      <DialogContent dividers>
        <Box display="flex" flexDirection="column" gap={2}>
          <TextField
            fullWidth
            size="small"
            label={format === "collection" ? "Collection name" : "Import name"}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          {extraFields.map((f) => (
            <TextField
              key={f.key}
              fullWidth
              size="small"
              label={f.label}
              type={f.type || "text"}
              value={extras[f.key] || ""}
              select={!!f.options}
              onChange={(e) => setExtras({ ...extras, [f.key]: e.target.value })}
            >
              {(f.options || []).map((o) => (
                <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>
              ))}
            </TextField>
          ))}

          <Box
            onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            sx={{
              border: "2px dashed",
              borderColor: dragActive ? "primary.main" : "divider",
              borderRadius: 2,
              p: 4,
              textAlign: "center",
              cursor: "pointer",
              bgcolor: dragActive ? "action.hover" : "background.default",
              transition: "all 0.15s",
            }}
          >
            <CloudUploadIcon sx={{ fontSize: 36, color: "text.secondary", mb: 1 }} />
            {file ? (
              <>
                <Typography variant="body2">{file.name}</Typography>
                <Typography variant="caption" color="text.secondary">
                  {readableBytes(file.size)}
                </Typography>
              </>
            ) : (
              <>
                <Typography variant="body2">
                  Drag a file here or click to browse
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Accepted: {acceptStr || "any"}
                </Typography>
              </>
            )}
            <input
              type="file"
              ref={fileInputRef}
              accept={acceptStr}
              hidden
              onChange={(e) => validateAndSet(e.target.files?.[0])}
            />
          </Box>

          {error && <Alert severity="error">{error}</Alert>}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={handleClose} disabled={submitting}>Cancel</Button>
        <Button
          variant="contained"
          onClick={handleSubmit}
          disabled={submitting || !file}
          startIcon={submitting ? <CircularProgress size={16} color="inherit" /> : null}
        >
          {submitting ? "Uploading…" : submitLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
