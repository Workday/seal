import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EvaluationResultsTable } from "./EvaluationList";

const longGroundTruth = Array.from({ length: 40 }, (_, index) => `Ground truth line ${index + 1}`).join("\n");

describe("EvaluationResultsTable hover text", () => {
  test("ground truth hover stays in a scrollable box", async () => {
    const user = userEvent.setup();
    render(
      <EvaluationResultsTable
        tableData={[
          {
            question_id: "q1",
            question: "What is the policy?",
            topic_name: "billing",
            groundtruth: longGroundTruth,
            rag_response: "Short answer",
          },
        ]}
      />
    );

    expect(screen.getByText("Topic")).toBeInTheDocument();
    expect(screen.getByText("billing")).toBeInTheDocument();

    await user.hover(screen.getByText(/Ground truth line 1/));

    const tooltip = await screen.findByRole("tooltip");
    const box = tooltip.querySelector("[style*='max-height']");
    expect(box).toHaveTextContent("Ground truth line 40");
    expect(box.getAttribute("style")).toContain("max-height: 400px");
    expect(box.getAttribute("style")).toContain("overflow: auto");
  });
});
