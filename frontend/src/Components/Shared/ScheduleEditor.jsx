// Shared scheduling editor — replaces EvalStudio + EvaluationList
// recurrence dialogs and supersedes RedTeamPanel's raw cron presets
// (iter-191.5). Two modes:
//   - "recurrence": user-friendly Daily/Weekly/Monthly/Yearly + time
//                   picker. Translates to a cron expression at save.
//   - "cron":       raw cron-string input for advanced users.
//   Toggle is exposed; defaults to recurrence.
//
// API:
//   <ScheduleEditor
//     value={{ cron: "0 9 * * 1", timezone: "America/Los_Angeles", is_active: true }}
//     onChange={(next) => setSchedule(next)}
//     allowDisable={true}
//     compact={false}
//   />

import React, { useState, useMemo } from "react";
import {
  Box,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  TextField,
  Switch,
  FormControlLabel,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
  Tooltip,
} from "@mui/material";

const TIMEZONES = [
  "America/Los_Angeles",
  "America/Denver",
  "America/Chicago",
  "America/New_York",
  "UTC",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Singapore",
  "Australia/Sydney",
];

const RECURRENCE_OPTIONS = [
  { key: "hourly", label: "Hourly" },
  { key: "daily", label: "Daily" },
  { key: "weekly", label: "Weekly" },
  { key: "monthly", label: "Monthly" },
];

const DAYS_OF_WEEK = [
  { key: 1, label: "Mon" },
  { key: 2, label: "Tue" },
  { key: 3, label: "Wed" },
  { key: 4, label: "Thu" },
  { key: 5, label: "Fri" },
  { key: 6, label: "Sat" },
  { key: 0, label: "Sun" },
];

// Recurrence + (HH, MM, dow, dom) → 5-field cron
function buildCron({ recurrence, hour, minute, dow, dom }) {
  switch (recurrence) {
    case "hourly":
      return `${minute} * * * *`;
    case "daily":
      return `${minute} ${hour} * * *`;
    case "weekly":
      return `${minute} ${hour} * * ${dow}`;
    case "monthly":
      return `${minute} ${hour} ${dom} * *`;
    default:
      return `${minute} ${hour} * * *`;
  }
}

// Best-effort cron-string → recurrence parse. Unrecognized → cron mode.
function parseCron(cronStr) {
  if (!cronStr) return null;
  const parts = cronStr.trim().split(/\s+/);
  if (parts.length !== 5) return null;
  const [m, h, dom, mon, dow] = parts;
  const isInt = (s) => /^\d+$/.test(s);
  if (mon !== "*") return null;
  if (h === "*" && dow === "*" && dom === "*" && isInt(m)) {
    return { recurrence: "hourly", minute: parseInt(m), hour: 0, dow: 0, dom: 1 };
  }
  if (isInt(m) && isInt(h) && dow === "*" && dom === "*") {
    return { recurrence: "daily", minute: parseInt(m), hour: parseInt(h), dow: 0, dom: 1 };
  }
  if (isInt(m) && isInt(h) && dom === "*" && isInt(dow)) {
    return { recurrence: "weekly", minute: parseInt(m), hour: parseInt(h), dow: parseInt(dow), dom: 1 };
  }
  if (isInt(m) && isInt(h) && isInt(dom) && dow === "*") {
    return { recurrence: "monthly", minute: parseInt(m), hour: parseInt(h), dow: 0, dom: parseInt(dom) };
  }
  return null;
}

export default function ScheduleEditor({
  value = { cron: "", timezone: "America/Los_Angeles", is_active: true },
  onChange,
  allowDisable = true,
  compact = false,
}) {
  const initialParsed = useMemo(() => parseCron(value.cron) || {
    recurrence: "daily", minute: 0, hour: 9, dow: 1, dom: 1,
  }, [value.cron]);

  const [mode, setMode] = useState(parseCron(value.cron) ? "recurrence" : "cron");
  const [recurrence, setRecurrence] = useState(initialParsed.recurrence);
  const [hour, setHour] = useState(initialParsed.hour);
  const [minute, setMinute] = useState(initialParsed.minute);
  const [dow, setDow] = useState(initialParsed.dow);
  const [dom, setDom] = useState(initialParsed.dom);
  const [cronText, setCronText] = useState(value.cron || "0 9 * * 1");

  const update = (next) => {
    onChange?.({ ...value, ...next });
  };

  const handleRecurrenceChange = (patch) => {
    const merged = { recurrence, hour, minute, dow, dom, ...patch };
    if ("recurrence" in patch) setRecurrence(patch.recurrence);
    if ("hour" in patch) setHour(patch.hour);
    if ("minute" in patch) setMinute(patch.minute);
    if ("dow" in patch) setDow(patch.dow);
    if ("dom" in patch) setDom(patch.dom);
    update({ cron: buildCron(merged) });
  };

  return (
    <Box display="flex" flexDirection={compact ? "row" : "column"} gap={2} flexWrap="wrap">
      <ToggleButtonGroup
        exclusive
        size="small"
        value={mode}
        onChange={(_, v) => v && setMode(v)}
      >
        <ToggleButton value="recurrence">Recurrence</ToggleButton>
        <ToggleButton value="cron">Cron</ToggleButton>
      </ToggleButtonGroup>

      {mode === "recurrence" ? (
        <Box display="flex" gap={2} flexWrap="wrap">
          <FormControl size="small" sx={{ minWidth: 140 }}>
            <InputLabel>Frequency</InputLabel>
            <Select
              value={recurrence}
              label="Frequency"
              onChange={(e) => handleRecurrenceChange({ recurrence: e.target.value })}
            >
              {RECURRENCE_OPTIONS.map((r) => (
                <MenuItem key={r.key} value={r.key}>{r.label}</MenuItem>
              ))}
            </Select>
          </FormControl>
          {recurrence !== "hourly" && (
            <TextField
              size="small"
              type="number"
              label="Hour (0-23)"
              value={hour}
              onChange={(e) => handleRecurrenceChange({ hour: Math.max(0, Math.min(23, parseInt(e.target.value) || 0)) })}
              sx={{ width: 110 }}
            />
          )}
          <TextField
            size="small"
            type="number"
            label="Minute (0-59)"
            value={minute}
            onChange={(e) => handleRecurrenceChange({ minute: Math.max(0, Math.min(59, parseInt(e.target.value) || 0)) })}
            sx={{ width: 110 }}
          />
          {recurrence === "weekly" && (
            <FormControl size="small" sx={{ minWidth: 120 }}>
              <InputLabel>Day</InputLabel>
              <Select
                value={dow}
                label="Day"
                onChange={(e) => handleRecurrenceChange({ dow: parseInt(e.target.value) })}
              >
                {DAYS_OF_WEEK.map((d) => (
                  <MenuItem key={d.key} value={d.key}>{d.label}</MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          {recurrence === "monthly" && (
            <TextField
              size="small"
              type="number"
              label="Day of month (1-28)"
              value={dom}
              onChange={(e) => handleRecurrenceChange({ dom: Math.max(1, Math.min(28, parseInt(e.target.value) || 1)) })}
              sx={{ width: 160 }}
            />
          )}
        </Box>
      ) : (
        <TextField
          size="small"
          label="Cron expression (5 fields)"
          value={cronText}
          onChange={(e) => {
            setCronText(e.target.value);
            update({ cron: e.target.value });
          }}
          helperText="m h dom mon dow — e.g. 0 9 * * 1 = Mondays at 09:00"
          sx={{ minWidth: 320 }}
        />
      )}

      <FormControl size="small" sx={{ minWidth: 200 }}>
        <InputLabel>Timezone</InputLabel>
        <Select
          value={value.timezone || "America/Los_Angeles"}
          label="Timezone"
          onChange={(e) => update({ timezone: e.target.value })}
        >
          {TIMEZONES.map((tz) => (
            <MenuItem key={tz} value={tz}>{tz}</MenuItem>
          ))}
        </Select>
      </FormControl>

      {allowDisable && (
        <FormControlLabel
          control={
            <Switch
              checked={!!value.is_active}
              onChange={(e) => update({ is_active: e.target.checked })}
            />
          }
          label="Active"
        />
      )}

      <Tooltip title={`Resolved cron: ${value.cron || "—"}`}>
        <Typography variant="caption" color="text.secondary" sx={{ alignSelf: "center" }}>
          {value.cron || "no schedule"}
        </Typography>
      </Tooltip>
    </Box>
  );
}
