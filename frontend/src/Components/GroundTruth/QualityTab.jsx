import React from "react";
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
  LinearProgress,
} from "@mui/material";
import {
  getInvertedBarColor,
  getThresholdScoreColor,
  QUALITY_DIMENSIONS,
} from "./qualityCoverageHelpers";
import PropTypes from "prop-types";

const ScoreBar = ({ label, value, color, inverted }) => {
  const displayValue = value != null ? (value * 100).toFixed(1) : 0;
  const barColor = getInvertedBarColor(inverted, value, color);

  return (
    <Box mb={1.5}>
      <Box display="flex" justifyContent="space-between" mb={0.5}>
        <Typography variant="body2" fontWeight={500}>
          {label}
          {inverted && (
            <Typography
              component="span"
              variant="caption"
              color="text.secondary"
              sx={{ ml: 0.5 }}
            >
              (lower is better)
            </Typography>
          )}
        </Typography>
        <Typography variant="body2" fontWeight={600}>
          {displayValue}%
        </Typography>
      </Box>
      <LinearProgress
        variant="determinate"
        value={Math.min(displayValue, 100)}
        sx={{
          height: 8,
          borderRadius: 4,
          backgroundColor: "#e0e0e0",
          "& .MuiLinearProgress-bar": { backgroundColor: barColor, borderRadius: 4 },
        }}
      />
    </Box>
  );
};

function FailedGateItemsTable({ items }) {
  if (!items.length) return null;
  return (
    <TableContainer sx={{ maxHeight: 250 }}>
      <Table size="small" stickyHeader>
        <TableHead>
          <TableRow>
            <TableCell>Question</TableCell>
            <TableCell>Rejection Reasons</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {items.slice(0, 20).map((item) => (
            <TableRow key={item.question_id || item.question}>
              <TableCell>
                <Tooltip title={item.question}>
                  <Typography variant="body2" noWrap sx={{ maxWidth: 300 }}>
                    {item.question}
                  </Typography>
                </Tooltip>
              </TableCell>
              <TableCell>
                {item.rejection_reasons?.map((r) => (
                  <Chip
                    key={r}
                    size="small"
                    label={r}
                    color="error"
                    variant="outlined"
                    sx={{ mr: 0.5, mb: 0.5 }}
                  />
                ))}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

export default function QualityTab({
  qualityStatus,
  qualityAggregate,
  qualityReport,
  gateCheckResult,
  failedGateItems,
  onOpenThresholdDialog,
  onRunGateCheck,
}) {
  if (qualityStatus === "loading") {
    return (
      <Box display="flex" justifyContent="center" p={3}>
        <CircularProgress size={32} />
      </Box>
    );
  }

  return (
    <>
      {qualityAggregate && (
        <Box display="flex" gap={2} mb={3} flexWrap="wrap">
          <Card sx={{ flex: 1, minWidth: 200 }}>
            <CardContent sx={{ textAlign: "center" }}>
              <Typography color="text.secondary" variant="body2">
                Aggregate Quality Score
              </Typography>
              <Typography
                variant="h3"
                fontWeight="bold"
                color={getThresholdScoreColor(qualityAggregate.aggregate_quality)}
              >
                {((qualityAggregate.aggregate_quality || 0) * 100).toFixed(1)}%
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {qualityAggregate.total || 0} questions
              </Typography>
            </CardContent>
          </Card>
          {qualityReport && (
            <>
              <Card sx={{ flex: 0.5, minWidth: 140 }}>
                <CardContent sx={{ textAlign: "center" }}>
                  <Typography color="text.secondary" variant="body2">
                    Passed Gate
                  </Typography>
                  <Typography variant="h4" color="success.main">
                    {qualityReport.passed_gate || 0}
                  </Typography>
                </CardContent>
              </Card>
              <Card sx={{ flex: 0.5, minWidth: 140 }}>
                <CardContent sx={{ textAlign: "center" }}>
                  <Typography color="text.secondary" variant="body2">
                    Failed Gate
                  </Typography>
                  <Typography variant="h4" color="error.main">
                    {qualityReport.failed_gate || 0}
                  </Typography>
                </CardContent>
              </Card>
            </>
          )}
        </Box>
      )}

      <Paper sx={{ p: 2, mb: 3 }}>
        <Box display="flex" justifyContent="space-between" alignItems="center" mb={2}>
          <Typography variant="subtitle1" fontWeight="bold">
            Quality Dimensions
          </Typography>
          <Box display="flex" gap={1}>
            <Button size="small" variant="outlined" onClick={onOpenThresholdDialog}>
              Configure Thresholds
            </Button>
            <Button size="small" variant="contained" onClick={onRunGateCheck}>
              Run Gate Check
            </Button>
          </Box>
        </Box>
        {qualityReport &&
          QUALITY_DIMENSIONS.map((dim) => (
            <ScoreBar
              key={dim.key}
              label={dim.label}
              value={qualityReport[dim.key]}
              color={dim.color}
              inverted={dim.inverted}
            />
          ))}
      </Paper>

      {gateCheckResult && (
        <Paper sx={{ p: 2, mb: 3 }}>
          <Typography variant="subtitle1" fontWeight="bold" mb={1}>
            Gate Check Results
          </Typography>
          <Box display="flex" gap={2} mb={2}>
            <Chip
              label={`Passed: ${gateCheckResult.passed || 0}`}
              color="success"
              variant="outlined"
            />
            <Chip
              label={`Failed: ${gateCheckResult.failed || 0}`}
              color="error"
              variant="outlined"
            />
            <Chip label={`Total: ${gateCheckResult.total || 0}`} variant="outlined" />
          </Box>
          {failedGateItems.length === 0 && gateCheckResult.total > 0 && (
            <Typography variant="body2" color="success.main">
              All {gateCheckResult.total} questions passed the quality gate.
            </Typography>
          )}
          {failedGateItems.length > 0 && (
            <FailedGateItemsTable items={failedGateItems} />
          )}
        </Paper>
      )}
    </>
  );
}

ScoreBar.propTypes = {
  label: PropTypes.string,
  value: PropTypes.any,
  color: PropTypes.string,
  inverted: PropTypes.any,
};

FailedGateItemsTable.propTypes = {
  items: PropTypes.array,
};

QualityTab.propTypes = {
  qualityStatus: PropTypes.any,
  qualityAggregate: PropTypes.object,
  qualityReport: PropTypes.object,
  gateCheckResult: PropTypes.object,
  failedGateItems: PropTypes.array,
  onOpenThresholdDialog: PropTypes.func,
  onRunGateCheck: PropTypes.func,
};
