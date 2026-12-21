import React from "react";
import {
  Box,
  Button,
  Chip,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import {
  ALERT_STATUS_COLORS,
  alertRowKey,
  SEVERITY_COLORS,
} from "./monitoringHelpers";

function PoliciesTable({ policies }) {
  return (
    <TableContainer component={Paper} sx={{ mb: 3 }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Policy Name</TableCell>
            <TableCell>Metric</TableCell>
            <TableCell>Operator</TableCell>
            <TableCell align="right">Threshold</TableCell>
            <TableCell>Severity</TableCell>
            <TableCell>Channels</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {policies.length === 0 ? (
            <TableRow>
              <TableCell colSpan={6} align="center">
                <Typography color="text.secondary" variant="body2">
                  No policies configured.
                </Typography>
              </TableCell>
            </TableRow>
          ) : (
            policies.map((p) => (
              <TableRow key={p.policy_id || p.policy_name}>
                <TableCell>{p.policy_name}</TableCell>
                <TableCell>{p.metric_name?.replace(/_/g, " ")}</TableCell>
                <TableCell>{p.operator}</TableCell>
                <TableCell align="right">{p.threshold}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={p.severity}
                    color={SEVERITY_COLORS[p.severity] || "default"}
                  />
                </TableCell>
                <TableCell>{p.alert_channels?.join(", ")}</TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
}

function AlertActions({ alert, onAcknowledge, onResolve }) {
  const status = alert.status || "open";
  const hasId = !!alert._id;
  const canAck = hasId && status === "open";
  const canResolve = hasId && status !== "resolved";

  if (!hasId) {
    return (
      <Typography variant="caption" color="text.secondary">
        —
      </Typography>
    );
  }

  return (
    <Box display="flex" gap={0.5} justifyContent="flex-end">
      <Button
        size="small"
        variant="text"
        disabled={!canAck}
        onClick={() => onAcknowledge(alert._id)}
      >
        Ack
      </Button>
      <Button
        size="small"
        variant="text"
        color="success"
        disabled={!canResolve}
        onClick={() => onResolve(alert._id)}
      >
        Resolve
      </Button>
    </Box>
  );
}

function AlertsTable({ alerts, onAcknowledge, onResolve }) {
  if (alerts.length === 0) {
    return (
      <TableRow>
        <TableCell colSpan={6} align="center">
          <Typography color="text.secondary" variant="body2">
            No recent alerts.
          </Typography>
        </TableCell>
      </TableRow>
    );
  }

  return alerts.map((alert) => {
    const status = alert.status || "open";
    return (
      <TableRow key={alertRowKey(alert)}>
        <TableCell>
          <Chip
            size="small"
            label={alert.alert_type || "violation"}
            variant="outlined"
          />
        </TableCell>
        <TableCell>
          <Chip
            size="small"
            label={alert.severity || "warning"}
            color={SEVERITY_COLORS[alert.severity] || "default"}
          />
        </TableCell>
        <TableCell>
          <Chip
            size="small"
            label={status}
            color={ALERT_STATUS_COLORS[status] || "default"}
            variant={status === "resolved" ? "filled" : "outlined"}
          />
          {alert.escalation_count > 0 && (
            <Chip
              size="small"
              label={`esc×${alert.escalation_count}`}
              color="error"
              sx={{ ml: 0.5 }}
            />
          )}
        </TableCell>
        <TableCell>
          <Tooltip title={JSON.stringify(alert.details || alert, null, 2)}>
            <Typography variant="body2" noWrap sx={{ maxWidth: 280 }}>
              {alert.details?.policy_name ||
                alert.policy_name ||
                alert.details?.metric_name ||
                "—"}
            </Typography>
          </Tooltip>
        </TableCell>
        <TableCell>
          {alert.timestamp ? new Date(alert.timestamp).toLocaleString() : "—"}
        </TableCell>
        <TableCell align="right">
          <AlertActions
            alert={alert}
            onAcknowledge={onAcknowledge}
            onResolve={onResolve}
          />
        </TableCell>
      </TableRow>
    );
  });
}

export default function MonitoringPoliciesAlerts({
  policies,
  alertHistory,
  dashboard,
  onAddPolicy,
  onEscalate,
  onAcknowledge,
  onResolve,
}) {
  const alerts =
    alertHistory.length > 0 ? alertHistory : dashboard?.recent_violations || [];

  return (
    <>
      <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
        <Typography variant="h6" fontWeight="bold">
          Monitoring Policies
        </Typography>
        <Button
          size="small"
          variant="outlined"
          startIcon={<AddIcon />}
          onClick={onAddPolicy}
        >
          Add Policy
        </Button>
      </Box>
      <PoliciesTable policies={policies} />

      <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
        <Typography variant="h6" fontWeight="bold">
          Recent Alerts
        </Typography>
        <Tooltip title="Scan and escalate stale open alerts per policy thresholds">
          <span>
            <Button size="small" variant="outlined" color="warning" onClick={onEscalate}>
              Escalate stale
            </Button>
          </span>
        </Tooltip>
      </Box>
      <TableContainer component={Paper} sx={{ mb: 3, maxHeight: 360 }}>
        <Table size="small" stickyHeader>
          <TableHead>
            <TableRow>
              <TableCell>Type</TableCell>
              <TableCell>Severity</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Details</TableCell>
              <TableCell>Timestamp</TableCell>
              <TableCell align="right">Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            <AlertsTable
              alerts={alerts}
              onAcknowledge={onAcknowledge}
              onResolve={onResolve}
            />
          </TableBody>
        </Table>
      </TableContainer>
    </>
  );
}
