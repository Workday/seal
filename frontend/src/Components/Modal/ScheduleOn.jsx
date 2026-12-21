
import React, { useEffect, useState } from "react";
import {
    Dialog, DialogTitle, DialogContent, DialogActions,
    TextField, Select, MenuItem, Button, IconButton,
    ToggleButton, ToggleButtonGroup, Box, Typography,FormControlLabel,FormControl,RadioGroup,Radio
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";

const WEEKDAY_ABBR_TO_TOGGLE_VALUE = { sun: "Sun", mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat" };
const WEEKDAY_ABBR_TO_FULL_NAME = {
    sun: "Sunday", mon: "Monday", tue: "Tuesday", wed: "Wednesday",
    thu: "Thursday", fri: "Friday", sat: "Saturday",
};
const ORDINAL_TO_WEEK_ORDER = { "1st": "First", "2nd": "Second", "3rd": "Third", "4th": "Fourth", last: "Last" };
const WEEK_ORDER_TO_ORDINAL = { First: "1st", Second: "2nd", Third: "3rd", Fourth: "4th", Last: "last" };
const MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
];

// Inverse of buildCronExpression — recovers the recurrence dialog's
// field values from a previously saved 6-field cron string, so reopening
// an existing schedule reflects what was actually saved instead of
// resetting to defaults.
export function parseScheduleCron(cronStr) {
    if (!cronStr) return null;
    const parts = cronStr.trim().split(/\s+/);
    if (parts.length !== 6) return null;
    const [, , , day, month, dow] = parts;
    const positionMatch = /^(1st|2nd|3rd|4th|last)-(\w+)$/i.exec(day);

    if (month === "*" && dow === "*" && (day === "*" || /^\*\/\d+$/.test(day))) {
        return { repeatUnit: "Day", repeatValue: day === "*" ? 1 : parseInt(day.split("/")[1], 10) };
    }
    if (day === "*" && month === "*" && dow !== "*") {
        const selectedDays = dow
            .split(",")
            .map((abbr) => WEEKDAY_ABBR_TO_TOGGLE_VALUE[abbr.toLowerCase()])
            .filter(Boolean);
        return { repeatUnit: "Week", selectedDays: selectedDays.length ? selectedDays : undefined };
    }
    if (month === "*" && dow === "*" && /^\d+$/.test(day)) {
        return { repeatUnit: "Month", option: "onDay", dayOfMonth: parseInt(day, 10) };
    }
    if (month === "*" && positionMatch) {
        return {
            repeatUnit: "Month",
            option: "onThe",
            weekOrder: ORDINAL_TO_WEEK_ORDER[positionMatch[1].toLowerCase()],
            weekDay: WEEKDAY_ABBR_TO_FULL_NAME[positionMatch[2].toLowerCase()],
        };
    }
    if (dow === "*" && /^\d+$/.test(day) && /^\d+$/.test(month)) {
        return {
            repeatUnit: "Year",
            option: "onDay",
            dayOfMonth: parseInt(day, 10),
            onDaysMonth: MONTH_NAMES[parseInt(month, 10) - 1],
        };
    }
    if (positionMatch && /^\d+$/.test(month)) {
        return {
            repeatUnit: "Year",
            option: "onThe",
            weekOrder: ORDINAL_TO_WEEK_ORDER[positionMatch[1].toLowerCase()],
            weekDay: WEEKDAY_ABBR_TO_FULL_NAME[positionMatch[2].toLowerCase()],
            onTheMonth: MONTH_NAMES[parseInt(month, 10) - 1],
        };
    }
    return null;
}

export const UNIT_TO_SCHEDULE_ON = { Day: "daily", Week: "weekly", Month: "monthly", Year: "yearly" };

const SetRecurrenceModal = ({ recurrence, handleClose, onSave, initialUnit, initialCron, initialStartDate, initialEndDate }) => {
    const days = [
        { label: "S", value: "Sun" },
        { label: "M", value: "Mon" },
        { label: "T", value: "Tue" },
        { label: "W", value: "Wed" },
        { label: "T", value: "Thu" },
        { label: "F", value: "Fri" },
        { label: "S", value: "Sat" }
    ];
    const currentDate = new Date().toISOString().split('T')[0];
    const [repeatValue, setRepeatValue] = useState(1);
    const [repeatUnit, setRepeatUnit] = useState("Week");
    // ToggleButtonGroup matches on `value` ("Mon", "Tue", ...), not `label`
    // ("M", "T", ...) — keep the default in the same shape so Mon-Fri render
    // as pre-selected instead of silently matching nothing.
    const [selectedDays, setSelectedDays] = useState(["Mon", "Tue", "Wed", "Thu", "Fri"]);

    const [option, setOption] = useState("onThe");
    const [dayOfMonth, setDayOfMonth] = useState(1);
    const [weekOrder, setWeekOrder] = useState("First");
    const [weekDay, setWeekDay] = useState("Monday");
    const [onDaysMonth, setOnDaysMonth] = useState("February");
    const [onTheMonth, setOnTheMonth] = useState("February");
    const [startDate, setStartDate] = useState(initialStartDate || currentDate);
    const [endDate, setEndDate] = useState(initialEndDate || "");

    // Re-hydrate every field from the saved schedule whenever the dialog is
    // (re)opened, instead of only ever reacting to the outer dropdown's
    // default unit. Falls back to initialUnit when there's no saved cron
    // yet (first time scheduling).
    useEffect(() => {
        if (!recurrence) return;
        const parsed = parseScheduleCron(initialCron);
        if (parsed) {
            setRepeatUnit(parsed.repeatUnit);
            if (parsed.repeatValue !== undefined) setRepeatValue(parsed.repeatValue);
            if (parsed.selectedDays) setSelectedDays(parsed.selectedDays);
            if (parsed.option) setOption(parsed.option);
            if (parsed.dayOfMonth !== undefined) setDayOfMonth(parsed.dayOfMonth);
            if (parsed.weekOrder) setWeekOrder(parsed.weekOrder);
            if (parsed.weekDay) setWeekDay(parsed.weekDay);
            if (parsed.onDaysMonth) setOnDaysMonth(parsed.onDaysMonth);
            if (parsed.onTheMonth) setOnTheMonth(parsed.onTheMonth);
        } else if (initialUnit) {
            setRepeatUnit(initialUnit);
        }
        setStartDate(initialStartDate || currentDate);
        setEndDate(initialEndDate || "");
    }, [recurrence, initialCron, initialUnit, initialStartDate, initialEndDate]);

    const weekOrders = ["First", "Second", "Third", "Fourth", "Last"];
    const weekDays= [
      "Sunday",
      "Monday",
      "Tuesday",
      "Wednesday",
      "Thursday",
      "Friday",
      "Saturday"
    ];
    const months= MONTH_NAMES;
    const handleDayToggle = (event, newDays) => {
        setSelectedDays(newDays);
    };

    const dowAbbr = (fullDayName) => fullDayName.slice(0, 3).toLowerCase();
    const monthNumber = (monthName) => months.indexOf(monthName) + 1;

    // Builds the 6-field cron string (second minute hour day month
    // day_of_week) expected by the backend's APScheduler CronTrigger.
    // Runs at midnight; there's no time-of-day picker in this dialog.
    // "On the Nth weekday" is encoded as a single "<ordinal>-<dow>" token
    // (e.g. "2nd-fri") in the day field with day_of_week left as "*" —
    // the backend decodes this back into APScheduler's native "2nd fri"
    // weekday-position syntax, which fires on exactly the Nth occurrence.
    const buildCronExpression = () => {
        if (repeatUnit === "Day") {
            const interval = Number(repeatValue) || 1;
            const day = interval > 1 ? `*/${interval}` : "*";
            return `0 0 0 ${day} * *`;
        }
        if (repeatUnit === "Week") {
            const dow = selectedDays.length ? selectedDays.map(dowAbbr).join(",") : "*";
            return `0 0 0 * * ${dow}`;
        }
        if (repeatUnit === "Month") {
            return option === "onDay"
                ? `0 0 0 ${dayOfMonth} * *`
                : `0 0 0 ${WEEK_ORDER_TO_ORDINAL[weekOrder]}-${dowAbbr(weekDay)} * *`;
        }
        // Year
        return option === "onDay"
            ? `0 0 0 ${dayOfMonth} ${monthNumber(onDaysMonth)} *`
            : `0 0 0 ${WEEK_ORDER_TO_ORDINAL[weekOrder]}-${dowAbbr(weekDay)} ${monthNumber(onTheMonth)} *`;
    };

    const handleSave = () => {
        onSave?.({ cron: buildCronExpression(), startDate, endDate });
        handleClose();
    };

    return (
        <Dialog open={recurrence} onClose={handleClose} maxWidth="sm" fullWidth >
            <DialogTitle
                sx={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    pb: 0
                }}
            >
                <Typography variant="h6">Set Recurrence</Typography>
                <IconButton onClick={handleClose}>
                    <CloseIcon sx={{ color: "red" }} />
                </IconButton>
            </DialogTitle>

            <DialogContent>
                <Box display="flex" flexDirection="column" gap={2} mt={1}>

                    <Box display="flex" alignItems="center" gap={2}>
                        <Typography fontSize="14px" mb={0.5} width={"100px"} textAlign={"end"}>Start</Typography>
                        <TextField size="small" type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} />
                    </Box>

                    <Box display="flex" alignItems="center" gap={2}>
                        <Typography fontSize="14px" width={"100px"} textAlign={"end"} >Repeat every</Typography>
                        <TextField
                            size="small"
                            type="number"
                            value={repeatValue}
                            onChange={(e) => setRepeatValue(e.target.value)}
                            sx={{ width: "60px" }}
                        />
                        <Select
                            size="small"
                            value={repeatUnit}
                            onChange={(e) => setRepeatUnit(e.target.value)}
                            sx={{ minWidth: 100 }}
                        >
                            <MenuItem value="Day">Day</MenuItem>
                            <MenuItem value="Week">Week</MenuItem>
                            <MenuItem value="Month">Month</MenuItem>
                            <MenuItem value="Year">Year</MenuItem>
                        </Select>
                    </Box>

                    {repeatUnit === "Week" &&
                        <Box display="flex" justifyContent="center" mt={1}>

                            <ToggleButtonGroup
                                value={selectedDays}
                                onChange={handleDayToggle}
                                aria-label="weekdays"
                                sx={{ flexWrap: "wrap", justifyContent: "center" }}
                            >
                                {days.map((day) => (
                                    <ToggleButton
                                        key={day.value}
                                        value={day.value}
                                        sx={{
                                            width: 36,
                                            height: 36,
                                            margin: "0 10px",
                                            borderRadius: "50% !important",
                                            border: 0,
                                            backgroundColor: selectedDays.includes(day.value)
                                                ? "#1876d2 !important"
                                                : "grey.200",
                                            color: selectedDays.includes(day.value) ? "#fff !important" : "black",
                                            "&:hover": {
                                                backgroundColor: selectedDays.includes(day.value)
                                                    ? "primary.dark"
                                                    : "grey.300"
                                            }
                                        }}
                                    >
                                        {day.label}
                                    </ToggleButton>
                                ))}
                            </ToggleButtonGroup>

                        </Box>
                    }
                    {repeatUnit === "Month" &&
                          <Box display="flex" flexDirection="column" gap={1} mt={1} ml={14}>

                          <FormControl component="fieldset">
                            <RadioGroup
                              value={option}
                              onChange={(e) => setOption(e.target.value)}
                            >
                              <FormControlLabel
                                value="onDay"
                                control={<Radio />}
                                label={
                                  <Box display="flex" alignItems="center" gap={1}>
                                    <Typography>On day</Typography>
                                    <TextField
                                      size="small"
                                      type="number"
                                      value={dayOfMonth}
                                      onChange={(e) => {
                                        const val=parseInt(e.target.value);
                                        if(val>=1 && val<=31)
                                        setDayOfMonth(val)}}

                                      sx={{ width: 60 }}
                                      disabled={option !== "onDay"}
                                    />
                                  </Box>
                                }
                              />
                              <FormControlLabel
                                value="onThe"
                                control={<Radio />}
                                label={
                                  <Box display="flex" alignItems="center" gap={1} mt={2}>
                                    <Typography>On the</Typography>
                                    <Select
                                      size="small"
                                      value={weekOrder}
                                      onChange={(e) => setWeekOrder(e.target.value)}
                                      disabled={option !== "onThe"}
                                    >
                                      {weekOrders.map((order) => (
                                        <MenuItem key={order} value={order}>
                                          {order}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                    <Select
                                      size="small"
                                      value={weekDay}
                                      onChange={(e) => setWeekDay(e.target.value)}
                                      disabled={option !== "onThe"}
                                    >
                                      {weekDays.map((day) => (
                                        <MenuItem key={day} value={day}>
                                          {day}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                  </Box>
                                }
                              />
                            </RadioGroup>
                          </FormControl>
                        </Box>
                    }
                    {repeatUnit === "Year" &&
                          <Box display="flex" flexDirection="column" gap={1} mt={1} ml={14}>

                          <FormControl component="fieldset">
                            <RadioGroup
                              value={option}
                              onChange={(e) => setOption(e.target.value)}
                            >
                              <FormControlLabel
                                value="onDay"
                                control={<Radio />}
                                label={
                                  <Box display="flex" alignItems="center" gap={1}>
                                    <Typography>On day</Typography>
                                    <Select
                                      size="small"
                                      value={onDaysMonth}
                                      onChange={(e) => setOnDaysMonth(e.target.value)}
                                      disabled={option !== "onDay"}
                                    >
                                      {months.map((day) => (
                                        <MenuItem key={day} value={day}>
                                          {day}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                    <TextField
                                      size="small"
                                      type="number"
                                      value={dayOfMonth}
                                      onChange={(e) => {
                                        const val=parseInt(e.target.value);
                                        if(val>=1 && val<=31)
                                        setDayOfMonth(val)}}

                                      sx={{ width: 60 }}
                                      disabled={option !== "onDay"}
                                    />
                                  </Box>
                                }
                              />
                              <FormControlLabel
                                value="onThe"
                                control={<Radio />}
                                label={
                                  <Box display="flex" alignItems="center" gap={1} mt={2}>
                                    <Typography>On the</Typography>
                                    <Select
                                      size="small"
                                      value={weekOrder}
                                      onChange={(e) => setWeekOrder(e.target.value)}
                                      disabled={option !== "onThe"}
                                    >
                                      {weekOrders.map((order) => (
                                        <MenuItem key={order} value={order}>
                                          {order}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                    <Select
                                      size="small"
                                      value={weekDay}
                                      onChange={(e) => setWeekDay(e.target.value)}
                                      disabled={option !== "onThe"}
                                    >
                                      {weekDays.map((day) => (
                                        <MenuItem key={day} value={day}>
                                          {day}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                    <Typography>of</Typography>
                                    <Select
                                      size="small"
                                      value={onTheMonth}
                                      onChange={(e) => setOnTheMonth(e.target.value)}
                                      disabled={option !== "onThe"}
                                    >
                                      {months.map((day) => (
                                        <MenuItem key={day} value={day}>
                                          {day}
                                        </MenuItem>
                                      ))}
                                    </Select>
                                  </Box>
                                }
                              />
                            </RadioGroup>
                          </FormControl>
                        </Box>
                    }
                    <Box display="flex" alignItems="center" gap={2}>
                        <Typography fontSize="14px" mb={0.5} width={"100px"} textAlign={"end"}>End</Typography>
                        <TextField size="small" type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} />
                    </Box>
                </Box>
            </DialogContent>

            <DialogActions sx={{ mb: 1 }}>
                <Button onClick={handleClose} variant="outlined" size="small">Cancel</Button>
                <Button variant="contained" color="primary" size="small" onClick={handleSave}>Save</Button>
            </DialogActions>
        </Dialog>
    );
};

export default SetRecurrenceModal;
