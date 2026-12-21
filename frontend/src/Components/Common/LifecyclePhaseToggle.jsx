import React from "react";
import {
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Box,
  Typography,
} from "@mui/material";
import PropTypes from "prop-types";

// ADR-028 Phase 1 §4 — surface the backend `lifecycle_phase` filter
// (shipped in iter 81) in the UI. Three values:
//   - "development" : hide production-promoted evaluations (dev workspaces)
//   - "production"  : hide in-development evaluations (observability / prod)
//   - "all"         : show everything (escape hatch)
//
// Suggestive, not restrictive — toggle default is set by the caller.
export const LIFECYCLE_PHASES = ["development", "production", "all"];

export default function LifecyclePhaseToggle({
  value,
  onChange,
  size = "small",
  showLabel = true,
}) {
  const handleChange = (_event, next) => {
    if (!next) return;
    onChange(next);
  };
  return (
    <Box
      data-testid="lifecycle-phase-toggle"
      sx={{ display: "inline-flex", alignItems: "center", gap: 1 }}
    >
      {showLabel && (
        <Typography variant="caption" color="text.secondary">
          Lifecycle
        </Typography>
      )}
      <ToggleButtonGroup
        value={value}
        exclusive
        size={size}
        onChange={handleChange}
        aria-label="lifecycle phase filter"
      >
        <Tooltip title="In-development evaluations only">
          <ToggleButton
            value="development"
            aria-label="development"
            data-testid="lifecycle-toggle-development"
          >
            Dev
          </ToggleButton>
        </Tooltip>
        <Tooltip title="Production-deployed evaluations only">
          <ToggleButton
            value="production"
            aria-label="production"
            data-testid="lifecycle-toggle-production"
          >
            Prod
          </ToggleButton>
        </Tooltip>
        <Tooltip title="Show all evaluations regardless of phase">
          <ToggleButton
            value="all"
            aria-label="all"
            data-testid="lifecycle-toggle-all"
          >
            All
          </ToggleButton>
        </Tooltip>
      </ToggleButtonGroup>
    </Box>
  );
}

LifecyclePhaseToggle.propTypes = {
  value: PropTypes.string,
  onChange: PropTypes.func,
  size: PropTypes.string,
  showLabel: PropTypes.bool,
};
