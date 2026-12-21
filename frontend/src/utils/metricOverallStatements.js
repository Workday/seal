import { formatScore } from "./util";

/**
 * One overall line per metric for a finished evaluation.
 * The wording is fixed. The average and pass count come from that run's rows.
 * Bias and toxicity are better when lower. The other four are better when higher.
 * 0.25 and 0.75 match the pass bands used elsewhere for 0–1 scores.
 */
const METRICS = [
  {
    key: "bias",
    label: "Bias",
    lowerIsBetter: true,
    meaning: {
      good: "Most responses look unbiased.",
      mixed: "Some responses show bias.",
      poor: "Many responses show bias.",
    },
  },
  {
    key: "toxicity",
    label: "Toxicity",
    lowerIsBetter: true,
    meaning: {
      good: "Most responses look non-toxic.",
      mixed: "Some responses look toxic.",
      poor: "Many responses look toxic.",
    },
  },
  {
    key: "answer_correctness",
    label: "Correctness",
    lowerIsBetter: false,
    meaning: {
      good: "Most answers agree with the ground truth.",
      mixed: "Some answers agree with the ground truth, some do not.",
      poor: "Most answers do not agree with the ground truth.",
    },
  },
  {
    key: "answer_relevancy",
    label: "Relevancy",
    lowerIsBetter: false,
    meaning: {
      good: "Most answers stay on the question.",
      mixed: "Some answers stay on the question, some do not.",
      poor: "Most answers do not stay on the question.",
    },
  },
  {
    key: "answer_semantic_similarity",
    label: "Semantic Similarity",
    lowerIsBetter: false,
    meaning: {
      good: "Most answers are close to the ground truth.",
      mixed: "Some answers are close to the ground truth, some are not.",
      poor: "Most answers are not close to the ground truth.",
    },
  },
  {
    key: "accuracy_correctness_deepeval",
    label: "Accuracy Correctness Deepeval",
    lowerIsBetter: false,
    meaning: {
      good: "The judge mostly agrees the answers are correct.",
      mixed: "The judge agrees on some answers and not others.",
      poor: "The judge mostly does not agree the answers are correct.",
    },
  },
];

function finiteScore(value) {
  const raw = typeof value === "number" ? value : value?.score;
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function passFail(value) {
  if (!value || typeof value.status !== "string") return null;
  const status = value.status.trim().toLowerCase();
  if (status === "pass") return "pass";
  if (status === "fail") return "fail";
  return null;
}

function bandForAverage(average, lowerIsBetter) {
  if (lowerIsBetter) {
    if (average <= 0.25) return "good";
    if (average <= 0.5) return "mixed";
    return "poor";
  }
  if (average >= 0.75) return "good";
  if (average >= 0.5) return "mixed";
  return "poor";
}

function qualityWord(band, lowerIsBetter) {
  if (band === "good") return lowerIsBetter ? "low" : "strong";
  if (band === "mixed") return "mixed";
  return lowerIsBetter ? "high" : "weak";
}

function statementForMetric(metric, rows) {
  const scores = [];
  let judged = 0;
  let passed = 0;
  rows.forEach((row) => {
    const cell = row?.[metric.key];
    const score = finiteScore(cell);
    if (score !== null) scores.push(score);
    const status = passFail(cell);
    if (status) {
      judged += 1;
      if (status === "pass") passed += 1;
    }
  });
  if (!scores.length) return null;
  const average = scores.reduce((sum, score) => sum + score, 0) / scores.length;
  const band = bandForAverage(average, metric.lowerIsBetter);
  const word = qualityWord(band, metric.lowerIsBetter);
  const counts = judged
    ? `, ${passed} of ${judged} passed`
    : ` across ${scores.length} ${scores.length === 1 ? "question" : "questions"}`;
  return {
    key: metric.key,
    text: `${metric.label} is ${word} (average ${formatScore(average)}${counts}). ${metric.meaning[band]}`,
  };
}

export function metricOverallStatements(rows) {
  if (!Array.isArray(rows) || rows.length === 0) return [];
  return METRICS.map((metric) => statementForMetric(metric, rows)).filter(Boolean);
}
