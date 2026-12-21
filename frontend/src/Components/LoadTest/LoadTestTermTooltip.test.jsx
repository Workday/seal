import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import LoadTestTermTooltip from "./LoadTestTermTooltip";
import { LOAD_TEST_DEFINITIONS } from "../../utils/loadTestDefinitions";

describe("LoadTestTermTooltip", () => {
  test("shows the term definition on hover", async () => {
    const user = userEvent.setup();
    render(<LoadTestTermTooltip term="ttft">TTFT (s)</LoadTestTermTooltip>);
    await user.hover(screen.getByText("TTFT (s)"));
    expect(await screen.findByText(LOAD_TEST_DEFINITIONS.ttft)).toBeInTheDocument();
  });

  test("renders a plain label when there is no definition", () => {
    render(<LoadTestTermTooltip term="unknown">Chunks</LoadTestTermTooltip>);
    expect(screen.getByText("Chunks")).toBeInTheDocument();
  });
});
