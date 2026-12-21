import React, { useMemo } from "react";
import { Paper, Typography } from "@mui/material";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
} from "recharts";
import PropTypes from "prop-types";

const COLORS = {
  waiting: "#ff7043",
  streaming: "#42a5f5",
};

const CustomTooltip = ({ active, payload }) => {
  if (!active || !payload?.length) return null;
  const d = payload[0]?.payload;
  if (!d) return null;
  return (
    <div
      style={{
        background: "#fff",
        border: "1px solid #ccc",
        borderRadius: 4,
        padding: "8px 12px",
        fontSize: 13,
      }}
    >
      <strong>{d.label}</strong>
      <div>Start offset: {d.offset.toFixed(2)}s</div>
      <div style={{ color: COLORS.waiting }}>
        Waiting (TTFT): {d.waiting.toFixed(2)}s
      </div>
      <div style={{ color: COLORS.streaming }}>
        Streaming: {d.streaming.toFixed(2)}s
      </div>
      <div>Total: {(d.waiting + d.streaming).toFixed(2)}s</div>
    </div>
  );
};

const LifecycleGantt = ({ results }) => {
  const data = useMemo(() => {
    const valid = results.filter(
      (r) => r.t_send_epoch != null && r.ttft_ms != null && r.total_time_ms != null
    );
    if (valid.length === 0) return [];

    const t0 = Math.min(...valid.map((r) => r.t_send_epoch));

    return valid
      .map((r) => ({
        label: `U${(r.user ?? 0) + 1} R${(r.request ?? 0) + 1}`,
        offset: r.t_send_epoch - t0,
        waiting: r.ttft_ms / 1000,
        streaming: (r.total_time_ms - r.ttft_ms) / 1000,
      }))
      .sort((a, b) => a.offset - b.offset);
  }, [results]);

  if (data.length === 0) return null;

  const chartHeight = Math.max(data.length * 40 + 80, 200);

  return (
    <Paper sx={{ p: 3, mb: 2 }}>
      <Typography variant="subtitle2" color="text.secondary" gutterBottom>
        Request Lifecycle
      </Typography>
      <ResponsiveContainer width="100%" height={chartHeight}>
        <BarChart
          data={data}
          layout="vertical"
          margin={{ top: 10, right: 30, bottom: 30, left: 10 }}
          barSize={18}
        >
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis
            type="number"
            label={{
              value: "Time from test start (s)",
              position: "insideBottom",
              offset: -5,
              style: { fontSize: 12 },
            }}
          />
          <YAxis
            type="category"
            dataKey="label"
            width={70}
            tick={{ fontSize: 12 }}
          />
          <Tooltip content={<CustomTooltip />} />
          <Legend
            verticalAlign="top"
            align="right"
            payload={[
              { value: "Waiting (TTFT)", type: "square", color: COLORS.waiting },
              { value: "Streaming", type: "square", color: COLORS.streaming },
            ]}
          />
          <Bar dataKey="offset" stackId="timeline" fill="transparent" legendType="none" />
          <Bar
            dataKey="waiting"
            stackId="timeline"
            fill={COLORS.waiting}
            name="Waiting (TTFT)"
            radius={[0, 0, 0, 0]}
          />
          <Bar
            dataKey="streaming"
            stackId="timeline"
            fill={COLORS.streaming}
            name="Streaming"
            radius={[0, 4, 4, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
    </Paper>
  );
};

export default LifecycleGantt;

CustomTooltip.propTypes = {
  active: PropTypes.any,
  payload: PropTypes.array,
};

LifecycleGantt.propTypes = {
  results: PropTypes.array,
};
