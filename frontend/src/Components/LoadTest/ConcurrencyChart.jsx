import React, { useMemo } from "react";
import { Paper, Typography } from "@mui/material";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from "recharts";
import PropTypes from "prop-types";

const ConcurrencyChart = ({ results }) => {
  const data = useMemo(() => {
    const points = results
      .filter((r) => r.ttft_ms != null)
      .map((r) => ({
        user: (r.user ?? 0) + 1,
        ttft: +(r.ttft_ms / 1000).toFixed(2),
      }));
    points.sort((a, b) => a.user - b.user);
    return points;
  }, [results]);

  return (
    <Paper sx={{ p: 3, mb: 2 }}>
      <Typography variant="subtitle2" color="text.secondary" gutterBottom>
        Concurrency vs TTFT
      </Typography>
      <ResponsiveContainer width="100%" height={350}>
        <LineChart data={data} margin={{ top: 10, right: 20, bottom: 20, left: 10 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis
            dataKey="user"
            label={{ value: "User (concurrency)", position: "insideBottom", offset: -10 }}
            allowDecimals={false}
          />
          <YAxis
            label={{ value: "TTFT (s)", angle: -90, position: "insideLeft" }}
          />
          <Tooltip formatter={(value) => [`${value} s`, "TTFT"]} />
          <Legend verticalAlign="top" align="right" />
          <Line
            type="monotone"
            dataKey="ttft"
            name="TTFT (s)"
            stroke="#42a5f5"
            strokeWidth={2}
            dot={{ r: 4, fill: "#42a5f5" }}
            activeDot={{ r: 6 }}
          />
        </LineChart>
      </ResponsiveContainer>
    </Paper>
  );
};

export default ConcurrencyChart;

ConcurrencyChart.propTypes = {
  results: PropTypes.array,
};
