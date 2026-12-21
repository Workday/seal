import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import MetricsTable from "./MetricsTable";
import { LOAD_TEST_DEFINITIONS } from "../../utils/loadTestDefinitions";

const results = [
  {
    success: true,
    ttft_ms: 1000,
    total_time_ms: 2000,
    inter_token_ms: [10, 20],
    chunks: 4,
  },
];

describe("MetricsTable tooltips", () => {
  test("shows TTFT definition when hovering the metric name", async () => {
    const user = userEvent.setup();
    render(<MetricsTable results={results} />);
    await user.hover(screen.getByText("TTFT (s)"));
    expect(await screen.findByText(LOAD_TEST_DEFINITIONS.ttft)).toBeInTheDocument();
  });

  test("shows p95 definition when hovering the column header", async () => {
    const user = userEvent.setup();
    render(<MetricsTable results={results} />);
    await user.hover(screen.getByText("p95"));
    expect(await screen.findByText(LOAD_TEST_DEFINITIONS.p95)).toBeInTheDocument();
  });
});
