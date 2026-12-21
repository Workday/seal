import React, { useMemo } from "react";
import {
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import LoadTestTermTooltip from "./LoadTestTermTooltip";
import PropTypes from "prop-types";

function percentile(sorted, p) {
  if (sorted.length === 0) return 0;
  const idx = Math.ceil((p / 100) * sorted.length) - 1;
  return sorted[Math.max(0, idx)];
}

function buildRow(term, label, values) {
  if (values.length === 0)
    return { term, label, min: "—", avg: "—", p50: "—", p95: "—", p99: "—", max: "—", count: 0 };
  const sorted = [...values].sort((a, b) => a - b);
  const avg = values.reduce((s, v) => s + v, 0) / values.length;
  return {
    term,
    label,
    min: sorted[0].toFixed(2),
    avg: avg.toFixed(2),
    p50: percentile(sorted, 50).toFixed(2),
    p95: percentile(sorted, 95).toFixed(2),
    p99: percentile(sorted, 99).toFixed(2),
    max: sorted[sorted.length - 1].toFixed(2),
    count: values.length,
  };
}

const MetricsTable = ({ results }) => {
  const rows = useMemo(() => {
    const ok = results.filter((r) => r.success);

    const ttft = ok.filter((r) => r.ttft_ms != null).map((r) => r.ttft_ms / 1000);
    const total = ok.filter((r) => r.total_time_ms != null).map((r) => r.total_time_ms / 1000);
    const interToken = ok
      .filter((r) => r.inter_token_ms?.length > 0)
      .map((r) => r.inter_token_ms.reduce((s, v) => s + v, 0) / r.inter_token_ms.length);
    const tps = ok
      .filter((r) => r.chunks > 0 && r.total_time_ms > 0)
      .map((r) => r.chunks / (r.total_time_ms / 1000));

    return [
      buildRow("ttft", "TTFT (s)", ttft),
      buildRow("totalResponse", "Total Response (s)", total),
      buildRow("interToken", "Avg Inter-Token (ms)", interToken),
      buildRow("tokensPerSec", "Tokens / sec", tps),
    ];
  }, [results]);

  const COLS = [
    { key: "min", label: "Min" },
    { key: "avg", label: "Avg" },
    { key: "p50", label: "p50" },
    { key: "p95", label: "p95" },
    { key: "p99", label: "p99" },
    { key: "max", label: "Max" },
    { key: "count", label: "Count" },
  ];

  return (
    <Paper sx={{ p: 3, mb: 2 }}>
      <Typography variant="subtitle2" color="text.secondary" gutterBottom>
        Performance Percentiles
      </Typography>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell sx={{ fontWeight: 600 }}>Metric</TableCell>
              {COLS.map((c) => (
                <TableCell key={c.key} align="right" sx={{ fontWeight: 600 }}>
                  <LoadTestTermTooltip term={c.key}>{c.label}</LoadTestTermTooltip>
                </TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.label}>
                <TableCell sx={{ fontWeight: 500 }}>
                  <LoadTestTermTooltip term={row.term}>{row.label}</LoadTestTermTooltip>
                </TableCell>
                <TableCell align="right">{row.min}</TableCell>
                <TableCell align="right">{row.avg}</TableCell>
                <TableCell align="right">{row.p50}</TableCell>
                <TableCell align="right">{row.p95}</TableCell>
                <TableCell align="right">{row.p99}</TableCell>
                <TableCell align="right">{row.max}</TableCell>
                <TableCell align="right">{row.count}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
};

export default MetricsTable;

MetricsTable.propTypes = {
  results: PropTypes.array,
};
