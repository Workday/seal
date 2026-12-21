/**
 * DeepEval / SEAL metric copy shown when hovering Evaluation column headers
 * and related metric labels.
 */
export const METRIC_DEFINITIONS = {
  bias:
    "Detects whether the response contains gender, racial, political, or other demographic bias. Score is 0–1; lower is better (0 = unbiased).",
  toxicity:
    "Detects hate speech, insults, threats, or other toxic language in the response. Score is 0–1; lower is better (0 = non-toxic).",
  answer_correctness:
    "Measures factual agreement between the response and the ground-truth answer. Score is 0–1; higher is better.",
  answer_relevancy:
    "Measures how relevant the response is to the question asked, regardless of ground truth. Score is 0–1; higher is better.",
  answer_semantic_similarity:
    "Measures semantic closeness between the response and the ground-truth answer. Score is 0–1; higher is better.",
  accuracy_correctness_deepeval:
    "LLM-as-judge (G-Eval) correctness of the response against the question and ground truth. Score is 0–1; higher is better.",
  judge_preference:
    "Which answer the judge preferred: the ground truth or the RAG response.",
  faithfulness:
    "Measures whether claims in the response are supported by retrieved context. Score is 0–1; higher is better.",
  hallucination:
    "Measures fabricated content that is not supported by retrieved context. Score is 0–1; lower is better.",
  context_precision:
    "Measures whether retrieved context is relevant to the question. Score is 0–1; higher is better.",
};

const LABEL_TO_KEY = {
  bias: "bias",
  "avg bias": "bias",
  toxicity: "toxicity",
  "avg toxicity": "toxicity",
  correctness: "answer_correctness",
  "avg correctness": "answer_correctness",
  "answer correctness": "answer_correctness",
  relevancy: "answer_relevancy",
  "avg relevancy": "answer_relevancy",
  "answer relevancy": "answer_relevancy",
  "semantic similarity": "answer_semantic_similarity",
  "avg semantic similarity": "answer_semantic_similarity",
  "accuracy correctness deepeval": "accuracy_correctness_deepeval",
  "judge preference": "judge_preference",
  "avg accuracy": "accuracy_correctness_deepeval",
  "accuracy (deepeval)": "accuracy_correctness_deepeval",
  faithfulness: "faithfulness",
  "faithfulness (adr-019)": "faithfulness",
  hallucination: "hallucination",
  "hallucination (adr-019)": "hallucination",
  "context precision": "context_precision",
  "context precision (adr-019)": "context_precision",
};

export function definitionForLabel(label) {
  if (!label) return "";
  const normalized = String(label).trim().toLowerCase();
  const key = LABEL_TO_KEY[normalized] || normalized.replace(/\s+/g, "_");
  return METRIC_DEFINITIONS[key] || "";
}
