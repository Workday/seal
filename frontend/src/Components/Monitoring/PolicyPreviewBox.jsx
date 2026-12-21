import React from "react";
import { Box, Chip, Typography } from "@mui/material";
import { getPolicyPreviewMessage, getPolicyTriggerPreview, SEVERITY_COLORS } from "./monitoringHelpers";

export default function PolicyPreviewBox({ policy, dashboard }) {
  if (!policy.metric_name || !policy.operator || policy.threshold == null) {
    return null;
  }

  const { metricLabel, direction } = getPolicyPreviewMessage(policy);
  const preview = getPolicyTriggerPreview(dashboard, policy);

  return (
    <Box
      sx={{
        mt: 1,
        p: 1.5,
        bgcolor: "grey.50",
        borderRadius: 1,
        border: "1px solid",
        borderColor: "grey.200",
      }}
    >
      <Typography variant="caption" fontWeight={600} color="text.secondary">
        Preview
      </Typography>
      <Typography variant="body2" sx={{ mt: 0.5 }}>
        Alert when <strong>{metricLabel}</strong> is {direction}{" "}
        <strong>{policy.threshold}</strong>
        {policy.severity && (
          <>
            {" "}
            (severity:{" "}
            <Chip
              label={policy.severity}
              size="small"
              color={SEVERITY_COLORS[policy.severity] || "default"}
              sx={{ ml: 0.5 }}
            />
            )
          </>
        )}
      </Typography>
      {preview.kind === "no-dashboard" && (
        <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: "block" }}>
          No evaluation data available for preview.
        </Typography>
      )}
      {preview.kind === "no-metric" && (
        <Typography variant="caption" color="text.secondary" sx={{ mt: 0.5, display: "block" }}>
          No historical data for this metric.
        </Typography>
      )}
      {preview.kind === "preview" && (
        <Typography
          variant="caption"
          sx={{
            mt: 0.5,
            display: "block",
            color: preview.wouldTrigger ? "error.main" : "success.main",
          }}
        >
          Current mean: {preview.current.toFixed(4)} &mdash;{" "}
          {preview.wouldTrigger ? "would trigger now" : "would NOT trigger now"}
        </Typography>
      )}
    </Box>
  );
}
