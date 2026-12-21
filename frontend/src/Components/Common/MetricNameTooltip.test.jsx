import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import MetricNameTooltip from "./MetricNameTooltip";
import { METRIC_DEFINITIONS } from "../../utils/metricDefinitions";

describe("MetricNameTooltip", () => {
  test("shows the metric definition on hover", async () => {
    const user = userEvent.setup();
    render(<MetricNameTooltip label="Bias" />);
    await user.hover(screen.getByText("Bias"));
    expect(await screen.findByText(METRIC_DEFINITIONS.bias)).toBeInTheDocument();
  });

  test("renders a plain label when there is no definition", () => {
    render(<MetricNameTooltip label="Questions" />);
    expect(screen.getByText("Questions")).toBeInTheDocument();
  });
});
