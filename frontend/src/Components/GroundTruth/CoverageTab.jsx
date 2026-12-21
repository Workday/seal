import React from "react";
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  FormControl,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Slider,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  BAND_COLORS,
  formatCoverageMetricLabel,
  getRegenerationFeedbackColor,
  getThresholdScoreColor,
  getCoverageErrorMessage,
} from "./qualityCoverageHelpers";
import PropTypes from "prop-types";

export default function CoverageTab({
  coverageStatus,
  coverageAnalysisStatus,
  coverageReport,
  coverageHeatmap,
  coverageGaps,
  coverageThresholdConfig,
  coverageRegenerationResult,
  regenerationFeedback,
  coverageThreshold,
  coverageMetric,
  error,
  onCoverageThresholdChange,
  onCoverageMetricChange,
  onRunCoverageAnalysis,
  onLoadCoverageDetails,
  onSaveCoverageThreshold,
  onCoverageRegenerate,
}) {
  const loading = coverageStatus === "loading" || coverageAnalysisStatus === "loading";

  if (loading) {
    return (
      <Box display="flex" justifyContent="center" p={3}>
        <CircularProgress size={32} />
      </Box>
    );
  }

  const showError = coverageReport?.error || coverageAnalysisStatus === "failed";
  const showEmpty =
    !coverageReport?.error &&
    coverageAnalysisStatus !== "failed" &&
    !coverageReport;

  return (
    <>
      {coverageReport && !coverageReport.error && (
        <Box display="flex" gap={2} mb={3} flexWrap="wrap">
          <Card sx={{ flex: 1, minWidth: 200 }}>
            <CardContent sx={{ textAlign: "center" }}>
              <Typography color="text.secondary" variant="body2">
                Overall Coverage
              </Typography>
              <Typography
                variant="h3"
                fontWeight="bold"
                color={getThresholdScoreColor(coverageReport.overall_coverage)}
              >
                {((coverageReport.overall_coverage || 0) * 100).toFixed(1)}%
              </Typography>
            </CardContent>
          </Card>
          <Card sx={{ flex: 0.5, minWidth: 140 }}>
            <CardContent sx={{ textAlign: "center" }}>
              <Typography color="text.secondary" variant="body2">
                Q/A Pairs
              </Typography>
              <Typography variant="h4">{coverageReport.num_qa_pairs || 0}</Typography>
            </CardContent>
          </Card>
          <Card sx={{ flex: 0.5, minWidth: 140 }}>
            <CardContent sx={{ textAlign: "center" }}>
              <Typography color="text.secondary" variant="body2">
                Corpus Chunks
              </Typography>
              <Typography variant="h4">{coverageReport.num_corpus_chunks || 0}</Typography>
            </CardContent>
          </Card>
        </Box>
      )}

      {showError && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Typography color="text.secondary">
            {getCoverageErrorMessage(coverageReport, error)}
          </Typography>
        </Paper>
      )}

      {showEmpty && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Typography color="text.secondary">
            No embedding-based coverage data yet. Select a metric below and run
            coverage analysis to compare Q/A pairs against your corpus chunks.
          </Typography>
        </Paper>
      )}

      <Paper sx={{ p: 2, mb: 3 }}>
        <Box display="flex" alignItems="center" gap={2} flexWrap="wrap">
          <Typography variant="body2" fontWeight={500}>
            Coverage Threshold:
          </Typography>
          <Slider
            value={coverageThreshold}
            onChange={(_, val) => onCoverageThresholdChange(val)}
            min={0}
            max={1}
            step={0.05}
            valueLabelDisplay="auto"
            valueLabelFormat={(v) => `${(v * 100).toFixed(0)}%`}
            sx={{ width: 200 }}
          />
          <FormControl size="small" sx={{ minWidth: 160 }}>
            <InputLabel id="coverage-metric-label">Distance Metric</InputLabel>
            <Select
              labelId="coverage-metric-label"
              label="Distance Metric"
              value={coverageMetric}
              onChange={(e) => onCoverageMetricChange(e.target.value)}
            >
              <MenuItem value="cosine">Cosine</MenuItem>
              <MenuItem value="euclidean">Euclidean</MenuItem>
              <MenuItem value="manhattan">Manhattan</MenuItem>
            </Select>
          </FormControl>
          <Button
            variant="contained"
            size="small"
            onClick={onRunCoverageAnalysis}
            disabled={coverageAnalysisStatus === "loading"}
          >
            Run Coverage Analysis
          </Button>
          <Button variant="outlined" size="small" onClick={onLoadCoverageDetails}>
            Analyze Gaps
          </Button>
          <Button variant="text" size="small" onClick={onSaveCoverageThreshold}>
            Save as Default
          </Button>
          {coverageThresholdConfig && !coverageThresholdConfig.is_default && (
            <Typography variant="caption" color="text.secondary">
              Saved: {(coverageThresholdConfig.threshold * 100).toFixed(0)}% ·{" "}
              {formatCoverageMetricLabel(coverageThresholdConfig.metric)}
            </Typography>
          )}
        </Box>
      </Paper>

      {coverageHeatmap?.heatmap && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Typography variant="subtitle1" fontWeight="bold" mb={1}>
            Per-Chunk Coverage Heatmap
          </Typography>
          <Box display="flex" flexWrap="wrap" gap={0.5}>
            {coverageHeatmap.heatmap.map((chunk) => (
              <Tooltip
                key={chunk.chunk_index}
                title={`Chunk ${chunk.chunk_index}: ${(chunk.score * 100).toFixed(1)}% (${chunk.band})`}
              >
                <Box
                  sx={{
                    width: 28,
                    height: 28,
                    borderRadius: 1,
                    backgroundColor: BAND_COLORS[chunk.band] || "#ccc",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: 10,
                    fontWeight: 600,
                    color: "#fff",
                    cursor: "pointer",
                  }}
                >
                  {chunk.chunk_index}
                </Box>
              </Tooltip>
            ))}
          </Box>
          <Box display="flex" gap={2} mt={1}>
            {Object.entries(BAND_COLORS).map(([band, color]) => (
              <Box key={band} display="flex" alignItems="center" gap={0.5}>
                <Box
                  sx={{
                    width: 12,
                    height: 12,
                    borderRadius: "50%",
                    backgroundColor: color,
                  }}
                />
                <Typography variant="caption">{band}</Typography>
              </Box>
            ))}
          </Box>
        </Paper>
      )}

      {coverageGaps && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Box display="flex" justifyContent="space-between" alignItems="center" mb={1}>
            <Typography variant="subtitle1" fontWeight="bold">
              Coverage Gaps
            </Typography>
            <Button
              variant="contained"
              size="small"
              color="warning"
              disabled={coverageGaps.passed || !coverageGaps.failing_chunks?.length}
              onClick={onCoverageRegenerate}
            >
              Regenerate Low-Coverage Q/A
            </Button>
          </Box>
          <Box display="flex" gap={2} mb={2}>
            <Chip
              label={coverageGaps.passed ? "PASSED" : "BELOW THRESHOLD"}
              color={coverageGaps.passed ? "success" : "error"}
            />
            <Chip
              label={`${coverageGaps.num_failing || 0} / ${coverageGaps.num_total || 0} chunks failing`}
              variant="outlined"
            />
            {coverageGaps.metric && (
              <Chip
                label={`Metric: ${formatCoverageMetricLabel(coverageGaps.metric)}`}
                variant="outlined"
              />
            )}
          </Box>
          {regenerationFeedback && (
            <Typography
              variant="body2"
              color={getRegenerationFeedbackColor(coverageRegenerationResult)}
              mb={1}
            >
              {regenerationFeedback}
            </Typography>
          )}
          {coverageGaps.failing_chunks?.length > 0 && (
            <TableContainer sx={{ maxHeight: 250 }}>
              <Table size="small" stickyHeader>
                <TableHead>
                  <TableRow>
                    <TableCell>Chunk Index</TableCell>
                    <TableCell align="right">Score</TableCell>
                    <TableCell>Status</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {coverageGaps.failing_chunks.map((chunk) => (
                    <TableRow key={chunk.chunk_index}>
                      <TableCell>{chunk.chunk_index}</TableCell>
                      <TableCell align="right">
                        {(chunk.score * 100).toFixed(1)}%
                      </TableCell>
                      <TableCell>
                        <Chip
                          size="small"
                          label="Below threshold"
                          color="error"
                          variant="outlined"
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          )}
        </Paper>
      )}
    </>
  );
}

CoverageTab.propTypes = {
  coverageStatus: PropTypes.any,
  coverageAnalysisStatus: PropTypes.any,
  coverageReport: PropTypes.object,
  coverageHeatmap: PropTypes.object,
  coverageGaps: PropTypes.object,
  coverageThresholdConfig: PropTypes.object,
  coverageRegenerationResult: PropTypes.any,
  regenerationFeedback: PropTypes.any,
  coverageThreshold: PropTypes.any,
  coverageMetric: PropTypes.any,
  error: PropTypes.any,
  onCoverageThresholdChange: PropTypes.func,
  onCoverageMetricChange: PropTypes.func,
  onRunCoverageAnalysis: PropTypes.func,
  onLoadCoverageDetails: PropTypes.func,
  onSaveCoverageThreshold: PropTypes.func,
  onCoverageRegenerate: PropTypes.func,
};
