import React from "react";
import {
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Typography,
} from "@mui/material";
import {
  formatMinutesAgo,
  formatSlaMinutes,
  getOpenAlertCountColor,
  getSchedulerStatusColor,
  getSlaComplianceColor,
} from "./monitoringHelpers";

function CorpusFreshnessChips({ corpusChanges }) {
  if (!corpusChanges) {
    return <Typography variant="body2">—</Typography>;
  }
  if (corpusChanges.stale_count === 0 && corpusChanges.no_qna_count === 0) {
    return <Chip size="small" color="success" label="fresh" />;
  }
  return (
    <Box display="flex" gap={0.5} alignItems="center">
      {corpusChanges.stale_count > 0 && (
        <Chip
          size="small"
          color="warning"
          label={`${corpusChanges.stale_count} stale`}
        />
      )}
      {corpusChanges.no_qna_count > 0 && (
        <Chip
          size="small"
          color="error"
          variant="outlined"
          label={`${corpusChanges.no_qna_count} no-qna`}
        />
      )}
    </Box>
  );
}

function MonitoringHealthCard({ health, corpusChanges, onCorpusScan }) {
  return (
    <Card sx={{ flex: 1, minWidth: 260 }}>
      <CardContent>
        <Typography variant="subtitle2" fontWeight={700} mb={1}>
          Monitoring Health
        </Typography>
        <Box display="flex" flexDirection="column" gap={0.5}>
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Scheduler
            </Typography>
            <Chip
              size="small"
              label={health.scheduler?.status || "unknown"}
              color={getSchedulerStatusColor(health.scheduler?.status)}
            />
          </Box>
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Policies
            </Typography>
            <Typography variant="body2" fontWeight={600}>
              {health.policy_count ?? "—"}
            </Typography>
          </Box>
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Open alerts
            </Typography>
            <Typography
              variant="body2"
              fontWeight={600}
              color={getOpenAlertCountColor(health.open_alert_count ?? 0)}
            >
              {health.open_alert_count ?? 0}
            </Typography>
          </Box>
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Escalated (7d)
            </Typography>
            <Typography variant="body2" fontWeight={600}>
              {health.escalated_alerts_last_7d ?? 0}
            </Typography>
          </Box>
          <Box display="flex" justifyContent="space-between">
            <Typography variant="body2" color="text.secondary">
              Last alert
            </Typography>
            <Typography variant="body2">
              {formatMinutesAgo(health.minutes_since_last_alert)}
            </Typography>
          </Box>
          <Box display="flex" justifyContent="space-between" alignItems="center">
            <Typography variant="body2" color="text.secondary">
              Stale ground truth
            </Typography>
            <CorpusFreshnessChips corpusChanges={corpusChanges} />
          </Box>
          <Box mt={0.5}>
            <Button size="small" variant="outlined" fullWidth onClick={onCorpusScan}>
              Run corpus scan
            </Button>
          </Box>
        </Box>
      </CardContent>
    </Card>
  );
}

function SlaMetricBlock({ label, medianSeconds, p95Seconds, compliancePct }) {
  return (
    <Box>
      <Typography variant="caption" color="text.secondary">
        {label}
      </Typography>
      <Typography variant="h6">
        {formatSlaMinutes(medianSeconds)}
        {" · "}
        {formatSlaMinutes(p95Seconds)}
      </Typography>
      {compliancePct != null && (
        <Chip
          size="small"
          label={`${compliancePct}% met`}
          color={getSlaComplianceColor(compliancePct)}
          sx={{ mt: 0.5 }}
        />
      )}
    </Box>
  );
}

function SlaCard({ sla }) {
  const ackTargetMin = Math.round((sla.targets?.ack_seconds || 0) / 60);
  const resolveTargetMin = Math.round((sla.targets?.resolve_seconds || 0) / 60);

  return (
    <Card sx={{ flex: 2, minWidth: 360 }}>
      <CardContent>
        <Box display="flex" alignItems="center" justifyContent="space-between" mb={1}>
          <Typography variant="subtitle2" fontWeight={700}>
            SLA — last {sla.time_range_hours}h
          </Typography>
          <Typography variant="caption" color="text.secondary">
            ack ≤ {ackTargetMin}m · resolve ≤ {resolveTargetMin}m
          </Typography>
        </Box>
        <Box display="flex" gap={3} flexWrap="wrap">
          <SlaMetricBlock
            label="Time to acknowledge (median · p95)"
            medianSeconds={sla.time_to_acknowledge?.median_seconds}
            p95Seconds={sla.time_to_acknowledge?.p95_seconds}
            compliancePct={sla.sla_compliance?.ack_pct}
          />
          <SlaMetricBlock
            label="Time to resolve (median · p95)"
            medianSeconds={sla.time_to_resolve?.median_seconds}
            p95Seconds={sla.time_to_resolve?.p95_seconds}
            compliancePct={sla.sla_compliance?.resolve_pct}
          />
          <Box>
            <Typography variant="caption" color="text.secondary">
              Open alert age (median · p95)
            </Typography>
            <Typography variant="h6">
              {formatSlaMinutes(sla.open_alert_age?.median_seconds)}
              {" · "}
              {formatSlaMinutes(sla.open_alert_age?.p95_seconds)}
            </Typography>
            <Typography variant="caption" color="text.secondary">
              {sla.open_alert_age?.count || 0} open
            </Typography>
          </Box>
        </Box>
        {sla.open_breaching_ack_target?.length > 0 && (
          <Box mt={1.5}>
            <Typography variant="caption" color="error.main" fontWeight={600}>
              {sla.open_breaching_ack_target.length} open alert(s) past ack target
            </Typography>
          </Box>
        )}
      </CardContent>
    </Card>
  );
}

export default function MonitoringHealthSection({ health, sla, corpusChanges, onCorpusScan }) {
  if (!health && !sla) return null;

  return (
    <Box display="flex" gap={2} mb={3} flexWrap="wrap">
      {health && (
        <MonitoringHealthCard
          health={health}
          corpusChanges={corpusChanges}
          onCorpusScan={onCorpusScan}
        />
      )}
      {sla && <SlaCard sla={sla} />}
    </Box>
  );
}
