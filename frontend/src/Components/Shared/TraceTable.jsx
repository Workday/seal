// Shared trace table — replaces 8 separate trace-list implementations
// across JudgeDashboard.jsx (4 tables) and TraceBrowser.jsx (4 tables)
// per iter-191.4. Configurable columns, row click handler, optional
// pagination + score chip rendering for judge contexts.
//
// API:
//   <TraceTable
//     traces={[{trace_id, request_preview, response_preview, score, ...}]}
//     columns={[
//       { key: "trace_id", label: "Trace ID", render: (t) => t.trace_id.slice(0,12) },
//       { key: "request_preview", label: "Question", flex: 2 },
//       { key: "score", label: "Score", render: scoreChip },
//     ]}
//     onRowClick={(trace) => openDetail(trace)}
//     emptyMessage="No traces yet"
//     paged={true}             // false to disable
//     pageSize={25}
//     dense={false}
//     stickyHeader={true}
//   />
//
// Built-in cell renderers exported for reuse:
//   - traceIdCell(trace, length=12)
//   - previewCell(text, length=120)
//   - scoreChipCell(score)        // colour-coded chip 0-1
//   - feedbackCell(human_feedback)// 👍/👎/⚪
//   - timestampCell(ts)

import React, { useState, useMemo } from "react";
import {
  Box,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TablePagination,
  TableRow,
  Tooltip,
  Typography,
  Chip,
  Paper,
} from "@mui/material";

export function traceIdCell(trace, length = 12) {
  const id = trace?.trace_id || "";
  return (
    <Tooltip title={id}>
      <Typography variant="caption" sx={{ fontFamily: "monospace" }}>
        {id.slice(0, length)}
        {id.length > length ? "…" : ""}
      </Typography>
    </Tooltip>
  );
}

export function previewCell(text, length = 120) {
  const t = (text || "").replace(/\n/g, " ");
  if (!t) return <Typography variant="body2" color="text.disabled">—</Typography>;
  return (
    <Tooltip title={t}>
      <Typography variant="body2" sx={{ maxWidth: 320, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
        {t.length > length ? t.slice(0, length) + "…" : t}
      </Typography>
    </Tooltip>
  );
}

export function scoreChipColor(score) {
  const s = Number(score);
  if (s >= 0.75) {
    return "success";
  }
  if (s >= 0.50) {
    return "info";
  }
  if (s >= 0.25) {
    return "warning";
  }
  return "error";
}

export function scoreChipCell(score) {
    if (score == null || isNaN(score)) {
      return <Chip size="small" label="—" />;
    }
    const s = Number(score);
    const color = scoreChipColor(s);
    return <Chip size="small" color={color} label={s.toFixed(2)} />;
  }

export function feedbackCell(hf) {
  if (!hf) return <Typography variant="caption" color="text.disabled">—</Typography>;
  if (hf.positive_feedback === 1) return <span title="thumbs up">👍</span>;
  if (hf.negative_feedback === 1) return <span title="thumbs down">👎</span>;
  if (hf.no_feedback === 1) return <span title="no feedback">⚪</span>;
  return <Typography variant="caption" color="text.disabled">—</Typography>;
}

export function timestampCell(ts) {
  if (!ts) return <Typography variant="caption" color="text.disabled">—</Typography>;
  try {
    const d = typeof ts === "string" ? new Date(ts) : new Date(Number(ts));
    if (isNaN(d.getTime())) return <Typography variant="caption">{String(ts)}</Typography>;
    return (
      <Typography variant="caption" sx={{ fontFamily: "monospace" }}>
        {d.toISOString().replace("T", " ").slice(0, 19)}
      </Typography>
    );
  } catch (e) {
    return <Typography variant="caption">{String(ts)}</Typography>;
  }
}

export default function TraceTable({
  traces = [],
  columns = [],
  onRowClick,
  emptyMessage = "No traces.",
  paged = true,
  pageSize: initialPageSize = 25,
  dense = false,
  stickyHeader = true,
  maxHeight,
}) {
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(initialPageSize);

  const rows = useMemo(() => {
    if (!paged) return traces;
    const start = page * pageSize;
    return traces.slice(start, start + pageSize);
  }, [traces, paged, page, pageSize]);

  if (!traces || traces.length === 0) {
    return (
      <Box sx={{ p: 3, textAlign: "center" }}>
        <Typography variant="body2" color="text.secondary">
          {emptyMessage}
        </Typography>
      </Box>
    );
  }

  return (
    <Box>
      <TableContainer component={Paper} sx={{ maxHeight: maxHeight || "auto" }}>
        <Table size={dense ? "small" : "medium"} stickyHeader={stickyHeader}>
          <TableHead>
            <TableRow>
              {columns.map((c) => (
                <TableCell key={c.key} align={c.align || "left"} sx={{ fontWeight: 700 }}>
                  {c.label}
                </TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((t) => (
              <TableRow
                key={t.trace_id || t._id || `trace-${t.session_id || t.request_preview?.slice(0, 32) || "unknown"}`}
                hover={!!onRowClick}
                onClick={onRowClick ? () => onRowClick(t) : undefined}
                sx={{ cursor: onRowClick ? "pointer" : "default" }}
              >
                {columns.map((c) => (
                  <TableCell key={c.key} align={c.align || "left"}>
                    {c.render ? c.render(t) : t[c.key]}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      {paged && traces.length > pageSize && (
        <TablePagination
          component="div"
          count={traces.length}
          page={page}
          rowsPerPage={pageSize}
          onPageChange={(_, p) => setPage(p)}
          onRowsPerPageChange={(e) => {
            setPageSize(Number(e.target.value));
            setPage(0);
          }}
          rowsPerPageOptions={[10, 25, 50, 100]}
        />
      )}
    </Box>
  );
}
