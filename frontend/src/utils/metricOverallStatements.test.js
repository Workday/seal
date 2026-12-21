import { metricOverallStatements } from "./metricOverallStatements";

function rows(count, cell) {
  return Array.from({ length: count }, () => cell);
}

describe("metricOverallStatements", () => {
  test("builds one sentence per scored metric from that run", () => {
    const passed = (score) => ({ score, status: "Pass" });
    const failed = (score) => ({ score, status: "Fail" });
    const data = [
      ...rows(18, {
        bias: passed(0.08),
        toxicity: passed(0.05),
        answer_correctness: passed(0.82),
        answer_relevancy: passed(0.79),
        answer_semantic_similarity: passed(0.61),
        accuracy_correctness_deepeval: passed(0.84),
      }),
      ...rows(2, {
        bias: failed(0.08),
        toxicity: passed(0.05),
        answer_correctness: failed(0.82),
        answer_relevancy: failed(0.79),
        answer_semantic_similarity: failed(0.61),
        accuracy_correctness_deepeval: failed(0.84),
      }),
    ];
    data[18].toxicity = passed(0.05);
    data[19].answer_semantic_similarity = failed(0.61);

    const lines = metricOverallStatements(data).map((line) => line.text);
    expect(lines).toEqual([
      "Bias is low (average 0.08, 18 of 20 passed). Most responses look unbiased.",
      "Toxicity is low (average 0.05, 20 of 20 passed). Most responses look non-toxic.",
      "Correctness is strong (average 0.82, 18 of 20 passed). Most answers agree with the ground truth.",
      "Relevancy is strong (average 0.79, 18 of 20 passed). Most answers stay on the question.",
      "Semantic Similarity is mixed (average 0.61, 18 of 20 passed). Some answers are close to the ground truth, some are not.",
      "Accuracy Correctness Deepeval is strong (average 0.84, 18 of 20 passed). The judge mostly agrees the answers are correct.",
    ]);
  });

  test("skips a metric that has no scores", () => {
    const lines = metricOverallStatements([
      { bias: { score: 0.9, status: "Fail" }, toxicity: { score: 0.1, status: "Pass" } },
    ]);
    expect(lines.map((line) => line.key)).toEqual(["bias", "toxicity"]);
    expect(lines[0].text).toContain("Bias is high");
    expect(lines[1].text).toContain("Toxicity is low");
  });

  test("uses the average when an older run has scores and no pass or fail", () => {
    const lines = metricOverallStatements([{ answer_correctness: { score: 0.4 } }]);
    expect(lines).toEqual([
      {
        key: "answer_correctness",
        text: "Correctness is weak (average 0.40 across 1 question). Most answers do not agree with the ground truth.",
      },
    ]);
  });

  test("returns nothing when there are no result rows", () => {
    expect(metricOverallStatements([])).toEqual([]);
    expect(metricOverallStatements(null)).toEqual([]);
  });
});
