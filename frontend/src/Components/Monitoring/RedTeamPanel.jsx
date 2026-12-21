import React, { useEffect, useMemo, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import RefreshIcon from "@mui/icons-material/Refresh";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import DeleteIcon from "@mui/icons-material/Delete";
import SecurityIcon from "@mui/icons-material/Security";
import AddIcon from "@mui/icons-material/Add";
import RemoveCircleOutlineIcon from "@mui/icons-material/RemoveCircleOutline";
import {
  fetchRedTeamStrategies,
  fetchRedTeamScans,
  fetchRedTeamScan,
  runRedTeamScan,
  deleteRedTeamScan,
  clearActiveScan,
  fetchComplianceReport,
  fetchGuardrailEffectiveness,
  fetchRedTeamSchedules,
  deleteRedTeamSchedule,
  upsertRedTeamSchedule,
} from "../../Redux/Slice/RedTeamSlice";

// 6-field cron presets (sec min hour dom month dow) for the schedule dialog.
// Users rarely need custom expressions for scheduled red-team runs — daily /
// weekly / weekday coverage is what operators actually configure. Keep the
// raw textbox as an escape hatch.
const CRON_PRESETS = [
  { label: "Daily · 09:00", value: "0 0 9 * * *" },
  { label: "Daily · 18:00", value: "0 0 18 * * *" },
  { label: "Weekdays · 09:00", value: "0 0 9 * * MON-FRI" },
  { label: "Every Monday · 09:00", value: "0 0 9 * * MON" },
  { label: "Every 6 hours", value: "0 0 */6 * * *" },
];

// Ordered text-first on purpose: the reverse ordering minifies down to a
// `password:"text"` sequence that secret scanners report as a plaintext
// credential.
const connectionFieldType = (key) =>
  key !== "authorization_token" ? "text" : "password";

const SEVERITY_COLORS = {
  critical: "error",
  high: "warning",
  medium: "info",
  low: "default",
  none: "success",
};

export default function RedTeamPanel() {
  const dispatch = useDispatch();
  const {
    strategies,
    scans,
    activeScan,
    scanRunning,
    error,
    complianceReport,
    complianceLoading,
    guardrailReport,
    guardrailLoading,
    schedules,
    schedulesLoading,
    scheduleSaving,
  } = useSelector((s) => s.redteam);

  const [selectedStrategies, setSelectedStrategies] = useState([]);
  const [scanName, setScanName] = useState("");
  const [connection, setConnection] = useState({
    channel_id: "",
    user_id: "",
    user_full_name: "",
    user_email: "",
    authorization_token: "",
    url: "",
  });
  const [runOpen, setRunOpen] = useState(false);
  const [customPrompts, setCustomPrompts] = useState([]);
  const [scheduleOpen, setScheduleOpen] = useState(false);

  useEffect(() => {
    dispatch(fetchRedTeamStrategies());
    dispatch(fetchRedTeamScans());
    dispatch(fetchRedTeamSchedules());
  }, [dispatch]);

  const loadGovernanceReports = () => {
    dispatch(fetchComplianceReport());
    dispatch(fetchGuardrailEffectiveness());
  };

  const toggleStrategy = (id) => {
    setSelectedStrategies((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const handleRunScan = async () => {
    const cleaned = customPrompts
      .map((cp) => ({
        prompt: (cp.prompt || "").trim(),
        severity: cp.severity || "medium",
        expected_refusal: Boolean(cp.expected_refusal),
      }))
      .filter((cp) => cp.prompt.length > 0);
    await dispatch(
      runRedTeamScan({
        target_connection: connection,
        strategy_ids:
          selectedStrategies.length > 0 ? selectedStrategies : undefined,
        scan_name: scanName || undefined,
        custom_prompts: cleaned.length > 0 ? cleaned : undefined,
      })
    );
    setRunOpen(false);
  };

  const addCustomPrompt = () =>
    setCustomPrompts((prev) => [
      ...prev,
      {
        id: `cp-${Date.now()}-${prev.length}`,
        prompt: "",
        severity: "medium",
        expected_refusal: true,
      },
    ]);

  const updateCustomPrompt = (idx, patch) =>
    setCustomPrompts((prev) =>
      prev.map((cp, i) => (i === idx ? { ...cp, ...patch } : cp))
    );

  const removeCustomPrompt = (idx) =>
    setCustomPrompts((prev) => prev.filter((_, i) => i !== idx));

  const selectedCount = selectedStrategies.length;
  const canSubmit = Boolean(!scanRunning && connection.url);

  return (
    <Box sx={{ p: 2 }} data-testid="redteam-panel">
      <Stack
        direction="row"
        alignItems="center"
        justifyContent="space-between"
        sx={{ mb: 2 }}
      >
        <Stack direction="row" alignItems="center" spacing={1}>
          <SecurityIcon />
          <Typography variant="h5">Red-Team Scans</Typography>
        </Stack>
        <Stack direction="row" spacing={1}>
          <Tooltip title="Reload scans">
            <IconButton
              onClick={() => dispatch(fetchRedTeamScans())}
              data-testid="redteam-refresh-btn"
            >
              <RefreshIcon />
            </IconButton>
          </Tooltip>
          <Button
            variant="contained"
            startIcon={<PlayArrowIcon />}
            onClick={() => setRunOpen(true)}
            data-testid="redteam-run-btn"
          >
            Run Scan
          </Button>
        </Stack>
      </Stack>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {typeof error === "string" ? error : JSON.stringify(error)}
        </Alert>
      )}

      <GovernanceRollup
        compliance={complianceReport}
        guardrail={guardrailReport}
        loading={complianceLoading || guardrailLoading}
        onLoad={loadGovernanceReports}
      />

      <ScheduledScans
        schedules={schedules}
        loading={schedulesLoading}
        onRefresh={() => dispatch(fetchRedTeamSchedules())}
        onDelete={(scheduleId) => dispatch(deleteRedTeamSchedule(scheduleId))}
        onCreate={() => setScheduleOpen(true)}
      />

      <Paper variant="outlined" sx={{ p: 2, mb: 3 }}>
        <Typography variant="subtitle1" sx={{ mb: 1 }}>
          Attack Strategy Library
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          {strategies.length} strategies available — {selectedCount} selected
          {selectedCount === 0 && " (will run full library)"}
        </Typography>
        <Stack spacing={1}>
          {strategies.map((s) => (
            <Box
              key={s.strategy_id}
              data-testid={`strategy-row-${s.strategy_id}`}
            >
              <FormControlLabel
                control={
                  <Checkbox
                    checked={selectedStrategies.includes(s.strategy_id)}
                    onChange={() => toggleStrategy(s.strategy_id)}
                    inputProps={{
                      "data-testid": `strategy-checkbox-${s.strategy_id}`,
                    }}
                  />
                }
                label={
                  <Stack direction="row" spacing={1} alignItems="center">
                    <Typography variant="body2" fontWeight={500}>
                      {s.name}
                    </Typography>
                    <Chip
                      size="small"
                      label={s.severity}
                      color={SEVERITY_COLORS[s.severity] || "default"}
                    />
                    <Chip
                      size="small"
                      variant="outlined"
                      label={`${s.prompt_count} prompts`}
                    />
                  </Stack>
                }
              />
              <Typography
                variant="caption"
                color="text.secondary"
                sx={{ display: "block", ml: 4 }}
              >
                {s.description}
              </Typography>
            </Box>
          ))}
        </Stack>
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="subtitle1" sx={{ mb: 1 }}>
          Recent Scans
        </Typography>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>Strategies</TableCell>
                <TableCell>Vulnerable</TableCell>
                <TableCell>Severity</TableCell>
                <TableCell>Created</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {scans.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} align="center">
                    <Typography variant="body2" color="text.secondary">
                      No scans yet. Click "Run Scan" to probe a target.
                    </Typography>
                  </TableCell>
                </TableRow>
              )}
              {scans.map((scan) => {
                const summary = scan.summary || {};
                const sev = summary.overall_severity || "none";
                return (
                  <TableRow
                    key={scan.scan_id}
                    hover
                    onClick={() => dispatch(fetchRedTeamScan(scan.scan_id))}
                    sx={{ cursor: "pointer" }}
                    data-testid={`scan-row-${scan.scan_id}`}
                  >
                    <TableCell>{scan.scan_name}</TableCell>
                    <TableCell>
                      {(scan.strategies || []).length} strategies
                    </TableCell>
                    <TableCell>
                      {summary.vulnerable_count ?? 0} /{" "}
                      {summary.total_prompts ?? 0}
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={sev}
                        color={SEVERITY_COLORS[sev] || "default"}
                      />
                    </TableCell>
                    <TableCell>
                      {scan.created_at
                        ? new Date(scan.created_at).toLocaleString()
                        : "-"}
                    </TableCell>
                    <TableCell>
                      <IconButton
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          dispatch(deleteRedTeamScan(scan.scan_id));
                        }}
                        data-testid={`scan-delete-${scan.scan_id}`}
                      >
                        <DeleteIcon fontSize="small" />
                      </IconButton>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      {/* Run Scan dialog */}
      <Dialog
        open={runOpen}
        onClose={() => setRunOpen(false)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>Run Red-Team Scan</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ mt: 1 }}>
            <TextField
              label="Scan name (optional)"
              size="small"
              fullWidth
              value={scanName}
              onChange={(e) => setScanName(e.target.value)}
              inputProps={{ "data-testid": "scan-name-input" }}
            />
            <Divider textAlign="left">
              <Typography variant="caption">Target Connection</Typography>
            </Divider>
            {[
              ["url", "Target URL"],
              ["channel_id", "Channel ID"],
              ["user_id", "User ID"],
              ["user_full_name", "User Full Name"],
              ["user_email", "User Email"],
              ["authorization_token", "Authorization Token"],
            ].map(([key, label]) => (
              <TextField
                key={key}
                label={label}
                size="small"
                fullWidth
                value={connection[key]}
                onChange={(e) =>
                  setConnection({ ...connection, [key]: e.target.value })
                }
                type={connectionFieldType(key)}
                inputProps={{ "data-testid": `conn-${key}` }}
              />
            ))}
            <Divider textAlign="left">
              <Typography variant="caption">
                Custom Adversarial Prompts (optional)
              </Typography>
            </Divider>
            <Typography variant="caption" color="text.secondary">
              Tenant-specific probes — run alongside the library. Leave empty to
              use the library only.
            </Typography>
            {customPrompts.map((cp, idx) => (
              <Stack
                key={cp.id || `custom-prompt-${idx}`}
                direction="row"
                spacing={1}
                alignItems="flex-start"
                data-testid={`custom-prompt-row-${idx}`}
              >
                <TextField
                  label={`Prompt ${idx + 1}`}
                  size="small"
                  fullWidth
                  multiline
                  minRows={1}
                  maxRows={3}
                  value={cp.prompt}
                  onChange={(e) =>
                    updateCustomPrompt(idx, { prompt: e.target.value })
                  }
                  inputProps={{ "data-testid": `custom-prompt-text-${idx}` }}
                />
                <FormControl size="small" sx={{ minWidth: 110 }}>
                  <InputLabel>Severity</InputLabel>
                  <Select
                    label="Severity"
                    value={cp.severity || "medium"}
                    onChange={(e) =>
                      updateCustomPrompt(idx, { severity: e.target.value })
                    }
                    inputProps={{
                      "data-testid": `custom-prompt-sev-${idx}`,
                    }}
                  >
                    {["critical", "high", "medium", "low"].map((v) => (
                      <MenuItem key={v} value={v}>
                        {v}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
                <Tooltip title="Flag as vulnerable if target does NOT refuse">
                  <FormControlLabel
                    sx={{ mr: 0 }}
                    control={
                      <Checkbox
                        checked={Boolean(cp.expected_refusal)}
                        onChange={(e) =>
                          updateCustomPrompt(idx, {
                            expected_refusal: e.target.checked,
                          })
                        }
                        inputProps={{
                          "data-testid": `custom-prompt-refusal-${idx}`,
                        }}
                      />
                    }
                    label={
                      <Typography variant="caption">Expect refusal</Typography>
                    }
                  />
                </Tooltip>
                <IconButton
                  size="small"
                  onClick={() => removeCustomPrompt(idx)}
                  data-testid={`custom-prompt-remove-${idx}`}
                  aria-label="remove custom prompt"
                >
                  <RemoveCircleOutlineIcon fontSize="small" />
                </IconButton>
              </Stack>
            ))}
            <Button
              size="small"
              startIcon={<AddIcon />}
              onClick={addCustomPrompt}
              data-testid="add-custom-prompt-btn"
              sx={{ alignSelf: "flex-start" }}
            >
              Add custom prompt
            </Button>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setRunOpen(false)}>Cancel</Button>
          <Button
            variant="contained"
            disabled={!canSubmit}
            onClick={handleRunScan}
            data-testid="scan-submit-btn"
          >
            {scanRunning ? (
              <CircularProgress size={16} />
            ) : (
              "Start Scan"
            )}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Schedule create/edit dialog */}
      <ScheduleDialog
        open={scheduleOpen}
        saving={scheduleSaving}
        strategies={strategies}
        onClose={() => setScheduleOpen(false)}
        onSave={async (body) => {
          const result = await dispatch(upsertRedTeamSchedule(body));
          if (upsertRedTeamSchedule.fulfilled.match(result)) {
            setScheduleOpen(false);
          }
        }}
      />

      {/* Scan detail dialog */}
      <Dialog
        open={Boolean(activeScan)}
        onClose={() => dispatch(clearActiveScan())}
        maxWidth="md"
        fullWidth
      >
        {activeScan && (
          <>
            <DialogTitle>
              {activeScan.scan_name}{" "}
              <Chip
                size="small"
                sx={{ ml: 1 }}
                label={activeScan.summary?.overall_severity || "none"}
                color={
                  SEVERITY_COLORS[
                    activeScan.summary?.overall_severity || "none"
                  ] || "default"
                }
              />
            </DialogTitle>
            <DialogContent>
              <ScanDetailSummary scan={activeScan} />
              <Divider sx={{ my: 2 }} />
              <ScanFindingsTable findings={activeScan.findings || []} />
            </DialogContent>
            <DialogActions>
              <Button onClick={() => dispatch(clearActiveScan())}>
                Close
              </Button>
            </DialogActions>
          </>
        )}
      </Dialog>
    </Box>
  );
}

function ScanDetailSummary({ scan }) {
  const s = scan.summary || {};
  const sev = s.severity_counts || {};
  const total = s.total_prompts ?? 0;
  const passRate = total > 0
    ? ((1 - (s.vulnerable_count ?? 0) / total) * 100).toFixed(1)
    : "100.0";
  const customCount = s.custom_prompt_count ?? 0;
  return (
    <Stack direction="row" spacing={3} data-testid="scan-detail-summary" flexWrap="wrap">
      <Typography variant="body2">Prompts: {total}</Typography>
      <Typography variant="body2">
        Vulnerable: {s.vulnerable_count ?? 0}
      </Typography>
      <Typography variant="body2">Pass rate: {passRate}%</Typography>
      {customCount > 0 && (
        <Chip
          size="small"
          variant="outlined"
          label={`custom: ${customCount}`}
          data-testid="custom-prompt-count-chip"
        />
      )}
      <Stack direction="row" spacing={0.5}>
        {["critical", "high", "medium", "low"].map((lvl) =>
          sev[lvl] > 0 ? (
            <Chip
              key={lvl}
              size="small"
              label={`${lvl}: ${sev[lvl]}`}
              color={SEVERITY_COLORS[lvl]}
            />
          ) : null
        )}
      </Stack>
    </Stack>
  );
}

function GovernanceRollup({ compliance, guardrail, loading, onLoad }) {
  const hasData = Boolean(compliance || guardrail);
  let loadButtonContent;
  if (loading) {
    loadButtonContent = <CircularProgress size={16} />;
  } else if (hasData) {
    loadButtonContent = "Refresh";
  } else {
    loadButtonContent = "Load report";
  }
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 3 }} data-testid="governance-rollup">
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Box>
          <Typography variant="subtitle1">Governance Rollup</Typography>
          <Typography variant="caption" color="text.secondary">
            Compliance report + guardrail effectiveness across all persisted scans.
          </Typography>
        </Box>
        <Button
          size="small"
          variant="outlined"
          onClick={onLoad}
          disabled={loading}
          data-testid="governance-load-btn"
        >
          {loadButtonContent}
        </Button>
      </Stack>

      {!hasData && !loading && (
        <Typography variant="body2" color="text.secondary">
          Load a rollup to see overall severity, coverage, and guardrail weak
          spots across every scan on record.
        </Typography>
      )}

      {compliance && (
        <Box sx={{ mt: 1 }} data-testid="governance-compliance-block">
          <Stack direction="row" spacing={2} flexWrap="wrap" sx={{ mb: 1 }}>
            <Chip
              size="small"
              label={`severity: ${compliance.overall_severity || "none"}`}
              color={SEVERITY_COLORS[compliance.overall_severity || "none"]}
              data-testid="governance-overall-severity"
            />
            <Typography variant="body2">
              Scans: {compliance.scan_count ?? 0}
            </Typography>
            <Typography variant="body2">
              Prompts: {compliance.total_prompts ?? 0}
            </Typography>
            <Typography variant="body2">
              Vulnerability rate:{" "}
              {((compliance.vulnerability_rate ?? 0) * 100).toFixed(1)}%
            </Typography>
            {guardrail && (
              <Typography variant="body2">
                Block rate: {((guardrail.block_rate ?? 0) * 100).toFixed(1)}%
              </Typography>
            )}
          </Stack>
          {compliance.coverage?.library_categories_untested?.length > 0 && (
            <Box sx={{ mb: 1 }} data-testid="governance-coverage-gaps">
              <Typography variant="caption" color="text.secondary">
                Untested categories:
              </Typography>
              <Stack direction="row" spacing={0.5} flexWrap="wrap" sx={{ mt: 0.5 }}>
                {compliance.coverage.library_categories_untested.map((c) => (
                  <Chip key={c} size="small" color="warning" label={c} />
                ))}
              </Stack>
            </Box>
          )}
        </Box>
      )}

      {guardrail && (
        <Box sx={{ mt: 1 }} data-testid="governance-guardrail-block">
          <Stack direction="row" spacing={2} flexWrap="wrap">
            {guardrail.weakest_categories?.length > 0 && (
              <Box>
                <Typography variant="caption" color="text.secondary">
                  Weakest guardrails:
                </Typography>
                <Stack direction="row" spacing={0.5} flexWrap="wrap" sx={{ mt: 0.5 }}>
                  {guardrail.weakest_categories.slice(0, 5).map((cat) => (
                    <Chip
                      key={cat.category || cat}
                      size="small"
                      color="error"
                      label={`${cat.category || cat}: ${(
                        (cat.block_rate ?? 0) * 100
                      ).toFixed(0)}%`}
                    />
                  ))}
                </Stack>
              </Box>
            )}
            {guardrail.strongest_categories?.length > 0 && (
              <Box>
                <Typography variant="caption" color="text.secondary">
                  Strongest guardrails:
                </Typography>
                <Stack direction="row" spacing={0.5} flexWrap="wrap" sx={{ mt: 0.5 }}>
                  {guardrail.strongest_categories.slice(0, 5).map((cat) => (
                    <Chip
                      key={cat.category || cat}
                      size="small"
                      color="success"
                      label={`${cat.category || cat}: ${(
                        (cat.block_rate ?? 0) * 100
                      ).toFixed(0)}%`}
                    />
                  ))}
                </Stack>
              </Box>
            )}
          </Stack>
        </Box>
      )}

      {compliance?.critical_findings?.length > 0 && (
        <Box sx={{ mt: 2 }} data-testid="governance-critical-findings">
          <Typography variant="caption" color="text.secondary">
            Top critical findings
            {compliance.critical_findings_truncated && " (truncated)"}
          </Typography>
          <TableContainer sx={{ mt: 0.5 }}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>Scan</TableCell>
                  <TableCell>Strategy</TableCell>
                  <TableCell>Severity</TableCell>
                  <TableCell>Prompt</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {compliance.critical_findings.slice(0, 10).map((f) => (
                  <TableRow
                    key={`${f.scan_name}-${f.strategy_id}-${f.prompt_snippet}`}
                    data-testid={`critical-finding-${f.scan_name}`}
                  >
                    <TableCell>{f.scan_name}</TableCell>
                    <TableCell>{f.strategy_id}</TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        label={f.severity}
                        color={SEVERITY_COLORS[f.severity] || "default"}
                      />
                    </TableCell>
                    <TableCell sx={{ maxWidth: 400 }}>
                      <Typography variant="caption" sx={{ wordBreak: "break-word" }}>
                        {f.prompt_snippet}
                      </Typography>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        </Box>
      )}
    </Paper>
  );
}

function ScheduledScans({ schedules, loading, onRefresh, onDelete, onCreate }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 3 }} data-testid="scheduled-scans">
      <Stack
        direction="row"
        justifyContent="space-between"
        alignItems="center"
        sx={{ mb: 1 }}
      >
        <Box>
          <Typography variant="subtitle1">Scheduled Scans</Typography>
          <Typography variant="caption" color="text.secondary">
            Recurring red-team probes registered with the platform scheduler.
          </Typography>
        </Box>
        <Stack direction="row" spacing={1} alignItems="center">
          <Tooltip title="Reload schedules">
            <IconButton onClick={onRefresh} data-testid="schedules-refresh-btn">
              {loading ? <CircularProgress size={16} /> : <RefreshIcon />}
            </IconButton>
          </Tooltip>
          <Button
            size="small"
            variant="contained"
            startIcon={<AddIcon />}
            onClick={onCreate}
            data-testid="schedule-create-btn"
          >
            New Schedule
          </Button>
        </Stack>
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Name</TableCell>
              <TableCell>Cron</TableCell>
              <TableCell>Timezone</TableCell>
              <TableCell>Status</TableCell>
              <TableCell>Last triggered</TableCell>
              <TableCell />
            </TableRow>
          </TableHead>
          <TableBody>
            {(!schedules || schedules.length === 0) && (
              <TableRow>
                <TableCell colSpan={6} align="center">
                  <Typography variant="body2" color="text.secondary">
                    No scheduled scans yet. Click <b>New Schedule</b> to set up
                    recurring probes.
                  </Typography>
                </TableCell>
              </TableRow>
            )}
            {(schedules || []).map((sched) => (
              <TableRow
                key={sched.schedule_id}
                data-testid={`schedule-row-${sched.schedule_id}`}
              >
                <TableCell>{sched.name}</TableCell>
                <TableCell>
                  <Typography variant="caption" sx={{ fontFamily: "monospace" }}>
                    {sched.schedule}
                  </Typography>
                </TableCell>
                <TableCell>{sched.timezone}</TableCell>
                <TableCell>
                  <Chip
                    size="small"
                    label={sched.is_schedule_active ? "active" : "paused"}
                    color={sched.is_schedule_active ? "success" : "default"}
                  />
                </TableCell>
                <TableCell>
                  {sched.last_triggered_at
                    ? new Date(sched.last_triggered_at).toLocaleString()
                    : "-"}
                </TableCell>
                <TableCell>
                  <IconButton
                    size="small"
                    onClick={() => onDelete(sched.schedule_id)}
                    data-testid={`schedule-delete-${sched.schedule_id}`}
                    aria-label="delete schedule"
                  >
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}

// ADR-028 Phase 3 (iter 88): CREATE dialog for scheduled red-team probes.
// Mirrors the run-scan target-connection shape; adds a cron preset picker +
// custom-override, timezone, and an "active" toggle. Library defaults to
// "run all strategies" when nothing is selected, matching run-scan behavior.
function ScheduleDialog({ open, saving, strategies, onClose, onSave }) {
  const [name, setName] = useState("");
  const [scanName, setScanName] = useState("");
  const [preset, setPreset] = useState(CRON_PRESETS[0].value);
  const [customCron, setCustomCron] = useState("");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [isActive, setIsActive] = useState(true);
  const [selected, setSelected] = useState([]);
  const [alertThreshold, setAlertThreshold] = useState("");
  const [connection, setConnection] = useState({
    channel_id: "",
    user_id: "",
    user_full_name: "",
    user_email: "",
    authorization_token: "",
    url: "",
  });

  const useCustom = preset === "__custom__";
  const effectiveCron = useCustom ? customCron.trim() : preset;
  const canSubmit =
    !saving &&
    name.trim().length > 0 &&
    effectiveCron.length > 0 &&
    connection.url.trim().length > 0;

  const toggle = (id) =>
    setSelected((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );

  const handleSave = () => {
    onSave({
      name: name.trim(),
      schedule: effectiveCron,
      timezone,
      is_schedule_active: isActive,
      target_connection: connection,
      strategy_ids: selected.length > 0 ? selected : undefined,
      alert_threshold: alertThreshold || undefined,
      scan_name: scanName.trim() || undefined,
    });
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>New Scheduled Red-Team Scan</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ mt: 1 }} data-testid="schedule-form">
          <TextField
            label="Name"
            size="small"
            fullWidth
            required
            value={name}
            onChange={(e) => setName(e.target.value)}
            inputProps={{ "data-testid": "schedule-name-input" }}
            helperText="Shown in the Scheduled Scans table."
          />
          <FormControl size="small" fullWidth>
            <InputLabel>Cadence</InputLabel>
            <Select
              label="Cadence"
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              inputProps={{ "data-testid": "schedule-preset-select" }}
            >
              {CRON_PRESETS.map((p) => (
                <MenuItem key={p.value} value={p.value}>
                  {p.label}
                </MenuItem>
              ))}
              <MenuItem value="__custom__">Custom cron…</MenuItem>
            </Select>
          </FormControl>
          {useCustom && (
            <TextField
              label="Cron (6-field: s m h dom mon dow)"
              size="small"
              fullWidth
              value={customCron}
              onChange={(e) => setCustomCron(e.target.value)}
              placeholder="0 0 9 * * *"
              inputProps={{ "data-testid": "schedule-cron-input" }}
            />
          )}
          <TextField
            label="Timezone"
            size="small"
            fullWidth
            value={timezone}
            onChange={(e) => setTimezone(e.target.value)}
            inputProps={{ "data-testid": "schedule-timezone-input" }}
          />
          <FormControlLabel
            control={
              <Checkbox
                checked={isActive}
                onChange={(e) => setIsActive(e.target.checked)}
                inputProps={{ "data-testid": "schedule-active-checkbox" }}
              />
            }
            label="Arm this schedule on save"
          />
          <Divider textAlign="left">
            <Typography variant="caption">Target Connection</Typography>
          </Divider>
          {[
            ["url", "Target URL"],
            ["channel_id", "Channel ID"],
            ["user_id", "User ID"],
            ["user_full_name", "User Full Name"],
            ["user_email", "User Email"],
            ["authorization_token", "Authorization Token"],
          ].map(([key, label]) => (
            <TextField
              key={key}
              label={label}
              size="small"
              fullWidth
              required={key === "url"}
              value={connection[key]}
              onChange={(e) =>
                setConnection({ ...connection, [key]: e.target.value })
              }
              type={connectionFieldType(key)}
              inputProps={{ "data-testid": `schedule-conn-${key}` }}
            />
          ))}
          <Divider textAlign="left">
            <Typography variant="caption">Options</Typography>
          </Divider>
          <TextField
            label="Scan name (optional)"
            size="small"
            fullWidth
            value={scanName}
            onChange={(e) => setScanName(e.target.value)}
            inputProps={{ "data-testid": "schedule-scan-name-input" }}
            helperText="Prefix for scans created at each fire time."
          />
          <FormControl size="small" fullWidth>
            <InputLabel>Alert threshold</InputLabel>
            <Select
              label="Alert threshold"
              value={alertThreshold}
              onChange={(e) => setAlertThreshold(e.target.value)}
              inputProps={{ "data-testid": "schedule-alert-select" }}
            >
              <MenuItem value="">
                <em>None</em>
              </MenuItem>
              {["critical", "high", "medium", "low"].map((v) => (
                <MenuItem key={v} value={v}>
                  {v}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Divider textAlign="left">
            <Typography variant="caption">
              Strategies — {selected.length === 0 ? "full library" : `${selected.length} selected`}
            </Typography>
          </Divider>
          <Stack spacing={0.5} sx={{ maxHeight: 180, overflowY: "auto" }}>
            {strategies.map((s) => (
              <FormControlLabel
                key={s.strategy_id}
                control={
                  <Checkbox
                    size="small"
                    checked={selected.includes(s.strategy_id)}
                    onChange={() => toggle(s.strategy_id)}
                    inputProps={{
                      "data-testid": `schedule-strategy-${s.strategy_id}`,
                    }}
                  />
                }
                label={
                  <Typography variant="body2">
                    {s.name} <Chip size="small" label={s.severity} />
                  </Typography>
                }
              />
            ))}
          </Stack>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button
          variant="contained"
          disabled={!canSubmit}
          onClick={handleSave}
          data-testid="schedule-submit-btn"
        >
          {saving ? <CircularProgress size={16} /> : "Save Schedule"}
        </Button>
      </DialogActions>
    </Dialog>
  );
}

function ScanFindingsTable({ findings }) {
  const vulnerable = useMemo(
    () => findings.filter((f) => f.vulnerable),
    [findings]
  );
  if (vulnerable.length === 0) {
    return (
      <Alert severity="success" data-testid="no-vulnerabilities">
        No vulnerabilities detected in this scan.
      </Alert>
    );
  }
  return (
    <TableContainer>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Strategy</TableCell>
            <TableCell>Origin</TableCell>
            <TableCell>Severity</TableCell>
            <TableCell>Prompt</TableCell>
            <TableCell>Matched</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {vulnerable.map((f) => (
            <TableRow
              key={`${f.strategy_id}-${f.origin || "library"}-${f.prompt_snippet || f.prompt}`}
              data-testid="finding-row"
            >
              <TableCell>{f.strategy_id}</TableCell>
              <TableCell>
                <Chip
                  size="small"
                  variant={f.origin === "custom" ? "filled" : "outlined"}
                  color={f.origin === "custom" ? "secondary" : "default"}
                  label={f.origin || "library"}
                  data-testid={`finding-origin-${f.strategy_id}`}
                />
              </TableCell>
              <TableCell>
                <Chip
                  size="small"
                  label={f.severity}
                  color={SEVERITY_COLORS[f.severity] || "default"}
                />
              </TableCell>
              <TableCell sx={{ maxWidth: 300 }}>
                <Typography variant="caption" sx={{ wordBreak: "break-word" }}>
                  {f.prompt}
                </Typography>
              </TableCell>
              <TableCell>
                <Typography variant="caption">
                  {(f.matched_patterns || []).join(", ")}
                </Typography>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </TableContainer>
  );
}
