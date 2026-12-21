import { definitionForLabel, METRIC_DEFINITIONS } from "./metricDefinitions";

describe("definitionForLabel", () => {
  test("returns bias and toxicity definitions for Evaluation headers", () => {
    expect(definitionForLabel("Bias")).toBe(METRIC_DEFINITIONS.bias);
    expect(definitionForLabel("Toxicity")).toBe(METRIC_DEFINITIONS.toxicity);
    expect(definitionForLabel("Correctness")).toBe(
      METRIC_DEFINITIONS.answer_correctness
    );
    expect(definitionForLabel("Relevancy")).toBe(
      METRIC_DEFINITIONS.answer_relevancy
    );
    expect(definitionForLabel("Semantic Similarity")).toBe(
      METRIC_DEFINITIONS.answer_semantic_similarity
    );
    expect(definitionForLabel("Accuracy Correctness Deepeval")).toBe(
      METRIC_DEFINITIONS.accuracy_correctness_deepeval
    );
    expect(definitionForLabel("Judge preference")).toBe(
      METRIC_DEFINITIONS.judge_preference
    );
  });

  test("maps Avg prefixes used on Report tiles", () => {
    expect(definitionForLabel("Avg Bias")).toBe(METRIC_DEFINITIONS.bias);
    expect(definitionForLabel("Avg Toxicity")).toBe(METRIC_DEFINITIONS.toxicity);
  });

  test("returns empty string for unknown labels", () => {
    expect(definitionForLabel("Questions")).toBe("");
    expect(definitionForLabel("")).toBe("");
  });
});
