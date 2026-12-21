import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import {
  Box,
  Button,
  Checkbox,
  FormControl,
  FormHelperText,
  Grid,
  InputLabel,
  ListItemText,
  MenuItem,
  Paper,
  Select,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import Swal from "sweetalert2";
import * as XLSX from "xlsx";
import { Fragment, useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import { useNavigate } from "react-router-dom";
import {
  addEvaluationSchedule,
  addSuiteSchedule,
  fetchEvalutionJobRunStatus,
  compareAnswers,
  judgeRuns,
  fetchGtmCompanionModels,
  fetchSuccessCompanionModels,
  fetchDealCompanionModels,
  getEvalutionScore,
  listEvaluationRuns,
  getSuiteEvalutionScore,
  runEvaluation,
  runEvaluationSuite,
} from "../../Redux/Slice/EvalStudioSlice";
import ScheduleOn, { parseScheduleCron, UNIT_TO_SCHEDULE_ON } from "../Modal/ScheduleOn";
import { getConnectionLabel } from "../../utils/constants";
import { formatScore } from "../../utils/util";
import { metricOverallStatements } from "../../utils/metricOverallStatements";
import { DEFAULT_USER_EMAIL } from "../../utils/constants";
import MetricNameTooltip from "../Common/MetricNameTooltip";
import PropTypes from "prop-types";

function companionModelKind(connection) {
  if (connection === "gtm_companion" || connection === "gtm_companion_dev") return "gtm";
  if (connection === "success_companion") return "success";
  if (connection === "deal_companion") return "deal";
  return null;
}

const COMPANION_MODEL_LABELS = {
  gtm: "Companion model",
  success: "Success model",
  deal: "Deal model",
};

const COMPANION_MODEL_FETCHERS = {
  gtm: fetchGtmCompanionModels,
  success: fetchSuccessCompanionModels,
  deal: fetchDealCompanionModels,
};

function formatResponseTime(ms) {
  return typeof ms === "number" ? `${(ms / 1000).toFixed(1)}s` : "NA";
}

const WINNER_LABELS = {
  groundtruth: "Ground truth",
  rag_response: "RAG response",
  tie: "Tie",
};

const COMPARE_ANSWERS_HELP =
  "Compares the ground truth with the RAG response for each question using databricks-claude-sonnet-4-6. The model chooses which answer is better for that question. Metric scores are not used.";

const JUDGE_RUNS_HELP =
  "Compares the selected runs' answers for each question using databricks-claude-sonnet-4-6. The model chooses which run's answer is better for that question. Metric scores are not used.";

function questionCount(count) {
  return `${count} ${count === 1 ? "question" : "questions"}`;
}

function readableComparisonReason(reason) {
  if (!reason) return "";
  return String(reason)
    .replace(/\bAnswer A\b/gi, "Ground truth")
    .replace(/\bAnswer B\b/gi, "RAG response");
}

function comparisonExportText(row) {
  const comparison = row?.answer_comparison;
  if (!comparison) return "";
  const label = WINNER_LABELS[comparison.winner] || "";
  const reason = readableComparisonReason(comparison.reason);
  if (!label) return reason;
  return reason ? `${label}: ${reason}` : label;
}

function comparisonSummaryText(rows, connection) {
  const counts = { groundtruth: 0, rag_response: 0, tie: 0 };
  (rows || []).forEach((row) => {
    const winner = row?.answer_comparison?.winner;
    if (counts[winner] !== undefined) counts[winner] += 1;
  });
  const total = counts.groundtruth + counts.rag_response + counts.tie;
  if (!total) return "";
  const ties = `${counts.tie} ${counts.tie === 1 ? "tie" : "ties"}`;
  const source = String(connection || "").split(":")[0] || "the connection";
  return `Ground truth is better for ${questionCount(counts.groundtruth)}. RAG response is better for ${questionCount(counts.rag_response)}. ${ties}. Ground truth is the expected answer. RAG response is the answer ${source} gave.`;
}

function judgeRunsSummaryText(rows, runLabels) {
  const counts = Object.fromEntries(runLabels.map((label) => [label, 0]));
  let notJudged = 0;
  (rows || []).forEach((row) => {
    const winner = row?.winner;
    if (winner && counts[winner] !== undefined) {
      counts[winner] += 1;
    } else {
      notJudged += 1;
    }
  });
  const parts = runLabels.map((label) => `${label} is better for ${questionCount(counts[label])}.`);
  parts.push(`${notJudged} ${notJudged === 1 ? "question" : "questions"} not judged.`);
  return parts.join(" ");
}

const COMPARE_METRICS = [
  { key: "bias", label: "Bias" },
  { key: "toxicity", label: "Toxicity" },
  { key: "answer_correctness", label: "Correctness" },
  { key: "answer_relevancy", label: "Relevancy" },
  { key: "answer_semantic_similarity", label: "Semantic Similarity" },
  { key: "accuracy_correctness_deepeval", label: "Accuracy Correctness" },
];

function modelUsedName(run) {
  return run?.gtm_model || "Default";
}

function formatRunLabel(run, withModel = false) {
  if (!run) return "Run";
  let when = `Run ${Number(run.index) + 1}`;
  if (run.ran_at) {
    const date = new Date(run.ran_at);
    if (!Number.isNaN(date.getTime())) {
      when = date.toLocaleString("en-GB", {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
        hour12: true,
      });
    }
  }
  if (run.gtm_model) return `${when} — ${run.gtm_model}`;
  if (withModel) return `${when} — Default`;
  return when;
}

function questionKey(row) {
  if (row?.question_number !== undefined && row?.question_number !== null) {
    return `n:${row.question_number}`;
  }
  return `q:${row?.question || ""}`;
}

function scoresFromResponse(scoreRes) {
  if (Array.isArray(scoreRes?.payload)) return scoreRes.payload;
  if (Array.isArray(scoreRes?.payload?.evaluation_scores)) {
    return scoreRes.payload.evaluation_scores;
  }
  return null;
}

function metricNumber(value) {
  if (typeof value === "number") return value;
  if (value && typeof value.score === "number") return value.score;
  return null;
}

function averageOf(values) {
  const nums = values.filter((value) => typeof value === "number");
  if (!nums.length) return null;
  return nums.reduce((sum, value) => sum + value, 0) / nums.length;
}

function metricLabel(key) {
  return COMPARE_METRICS.find((metric) => metric.key === key)?.label || key;
}

function comparisonRunName(run, selectedRuns) {
  if (!run?.gtm_model) return formatRunLabel(run);
  const sameModel = selectedRuns.filter((item) => item?.gtm_model === run.gtm_model);
  return sameModel.length > 1 ? formatRunLabel(run) : run.gtm_model;
}

function comparisonSummaryLine(ordered, runByIndex, selectedMetrics) {
  const selectedRuns = ordered.map((batch) => runByIndex[batch.index]);
  return ordered
    .map((batch) => {
      const rows = batch.rows || [];
      const name = comparisonRunName(runByIndex[batch.index], selectedRuns);
      const parts = [`avg time ${formatResponseTime(averageOf(rows.map((row) => row.response_time_ms)))}`];
      selectedMetrics.forEach((key) => {
        parts.push(
          `avg ${metricLabel(key).toLowerCase()} ${formatScore(averageOf(rows.map((row) => metricNumber(row[key]))))}`
        );
      });
      return `${name}: ${parts.join(", ")}`;
    })
    .join(". ");
}

const RESULT_EXPORT_COLUMNS = [
  ["Questions", "question"],
  ["Topic", "topic_name"],
  ["Groundtruth", "groundtruth"],
  ["Rag Response", "rag_response"],
  ["Judge preference", "answer_comparison"],
  ["Bias", "bias"],
  ["Toxicity", "toxicity"],
  ["Correctness", "answer_correctness"],
  ["Relevancy", "answer_relevancy"],
  ["Semantic Similarity", "answer_semantic_similarity"],
  ["Accuracy Correctness Deepeval", "accuracy_correctness_deepeval"],
];

function safeDownloadPart(value) {
  return String(value ?? "")
    .replace(/[\u202f\u00a0]/g, " ")
    .replace(/:/g, ".")
    .replace(/[\\/*?"<>|]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function excelFilename(evaluationName, runPart, fallback) {
  let base = [safeDownloadPart(evaluationName), safeDownloadPart(runPart)]
    .filter(Boolean)
    .join(" - ");
  if (!base) base = fallback;
  if (base.length > 180) base = base.slice(0, 180).trim();
  return `${base}.xlsx`;
}

function downloadWorkbook(filename, rows) {
  const sheet = XLSX.utils.aoa_to_sheet(rows);
  const book = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(book, sheet, "Results");
  XLSX.writeFile(book, filename);
}

function downloadResultsExcel(tableData, filename) {
  const header = RESULT_EXPORT_COLUMNS.map(([label]) => label);
  const body = (tableData || []).map((row) =>
    RESULT_EXPORT_COLUMNS.map(([, key]) => {
      if (key === "question" || key === "groundtruth" || key === "rag_response" || key === "topic_name") {
        return topicOrText(key, row);
      }
      if (key === "answer_comparison") {
        return comparisonExportText(row);
      }
      const score = metricNumber(row?.[key]);
      return score === null ? "NA" : score;
    })
  );
  downloadWorkbook(filename || "evaluation-results.xlsx", [header, ...body]);
}

function downloadComparisonExcel(ordered, runByIndex, selectedMetrics, summary, filename) {
  const header = ["Question"];
  ordered.forEach((batch) => {
    const label = formatRunLabel(runByIndex[batch.index]);
    header.push(`${label} answer`, `${label} time`);
    selectedMetrics.forEach((key) => header.push(`${label} ${metricLabel(key)}`));
  });
  const rowKeys = [];
  const seen = new Set();
  ordered.forEach((batch) => {
    (batch.rows || []).forEach((row) => {
      const key = questionKey(row);
      if (!seen.has(key)) {
        seen.add(key);
        rowKeys.push(key);
      }
    });
  });
  const body = rowKeys.map((key) => {
    const cells = ordered.map(
      (batch) => (batch.rows || []).find((row) => questionKey(row) === key) || {}
    );
    const line = [cells.map((cell) => cell.question).find(Boolean) || ""];
    cells.forEach((cell) => {
      line.push(cell.rag_response ?? "", formatResponseTime(cell.response_time_ms));
      selectedMetrics.forEach((metricKey) => {
        const score = metricNumber(cell[metricKey]);
        line.push(score === null ? "NA" : score);
      });
    });
    return line;
  });
  downloadWorkbook(filename || "evaluation-comparison.xlsx", [[summary], [], header, ...body]);
}

function ClampedHoverText({ text }) {
  return (
    <Tooltip
      title={text || ""}
      arrow
      placement="top"
      slotProps={{
        tooltip: {
          sx: {
            fontSize: "1rem",
            maxWidth: "400px",
            maxHeight: "400px",
            overflow: "auto",
            whiteSpace: "pre-wrap",
          },
        },
      }}
    >
      <span
        style={{
          fontSize: "14px",
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
          overflow: "hidden",
          maxWidth: "200px",
        }}
      >
        {text}
      </span>
    </Tooltip>
  );
}

function RunComparison({
  runs,
  batches,
  selectedIndexes,
  onChangeIndexes,
  selectedMetrics,
  onChangeMetrics,
  evaluationId,
  evaluationName,
}) {
  const dispatch = useDispatch();
  const [judging, setJudging] = useState(false);
  const [judgeResult, setJudgeResult] = useState(null);

  if (!runs?.length || runs.length < 2) return null;
  const runByIndex = Object.fromEntries(runs.map((run) => [run.index, run]));
  const ordered = [...(batches || [])].sort((a, b) => a.index - b.index);
  const showTable = selectedIndexes.length >= 2 && ordered.length >= 2;
  const selectedRuns = ordered.map((batch) => runByIndex[batch.index]);
  const currentJudgeKey = `${selectedIndexes.join(",")}|${selectedMetrics.join(",")}`;
  const judgeData = judgeResult?.key === currentJudgeKey ? judgeResult.data : null;
  const verdictByKey = judgeData
    ? Object.fromEntries((judgeData.rows || []).map((row) => [questionKey(row), row]))
    : null;
  const rowKeys = [];
  const seen = new Set();
  if (showTable) {
    ordered.forEach((batch) => {
      (batch.rows || []).forEach((row) => {
        const key = questionKey(row);
        if (!seen.has(key)) {
          seen.add(key);
          rowKeys.push(key);
        }
      });
    });
  }

  const handleJudgeRuns = async () => {
    if (judging || !showTable || !evaluationId) return;
    setJudging(true);
    try {
      const runsPayload = ordered.map((batch) => ({
        result_index: batch.index,
        label: comparisonRunName(runByIndex[batch.index], selectedRuns),
      }));
      const res = await dispatch(judgeRuns({ _id: evaluationId, runs: runsPayload }));
      if (res?.error) {
        showEvaluationToast("error", res?.payload?.detail || "Judge failed", 4000);
        return;
      }
      setJudgeResult({ key: currentJudgeKey, data: res.payload });
    } catch {
      showEvaluationToast("error", "Judge failed", 4000);
    } finally {
      setJudging(false);
    }
  };

  return (
    <Box mt={4}>
      <Typography className="!text-lg !font-semibold" gutterBottom>
        Compare runs
      </Typography>
      <Box display="flex" gap={2} flexWrap="wrap" mb={2}>
        <FormControl size="small" sx={{ minWidth: 320 }}>
          <InputLabel id="compare-runs-label">Runs to compare</InputLabel>
          <Select
            labelId="compare-runs-label"
            multiple
            value={selectedIndexes}
            label="Runs to compare"
            onChange={(e) => {
              const value = e.target.value;
              const indexes = (typeof value === "string" ? value.split(",") : value)
                .map(Number)
                .sort((a, b) => a - b);
              onChangeIndexes(indexes);
            }}
            renderValue={(selected) =>
              selected.map((index) => formatRunLabel(runByIndex[index])).join(", ")
            }
          >
            {runs.map((run) => (
              <MenuItem key={run.index} value={run.index}>
                <Checkbox checked={selectedIndexes.includes(run.index)} />
                <ListItemText primary={formatRunLabel(run)} />
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControl size="small" sx={{ minWidth: 280 }}>
          <InputLabel id="compare-metrics-label">Metrics</InputLabel>
          <Select
            labelId="compare-metrics-label"
            multiple
            value={selectedMetrics}
            label="Metrics"
            onChange={(e) => {
              const value = e.target.value;
              onChangeMetrics(typeof value === "string" ? value.split(",") : value);
            }}
            renderValue={(selected) =>
              selected
                .map((key) => COMPARE_METRICS.find((metric) => metric.key === key)?.label || key)
                .join(", ")
            }
          >
            {COMPARE_METRICS.map((metric) => (
              <MenuItem key={metric.key} value={metric.key}>
                <Checkbox checked={selectedMetrics.includes(metric.key)} />
                <ListItemText primary={metric.label} />
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        {showTable && (
          <Button
            variant="outlined"
            onClick={() =>
              downloadComparisonExcel(
                ordered,
                runByIndex,
                selectedMetrics,
                comparisonSummaryLine(ordered, runByIndex, selectedMetrics),
                excelFilename(
                  evaluationName,
                  ordered
                    .map((batch) => formatRunLabel(runByIndex[batch.index]))
                    .join(" vs "),
                  "evaluation-comparison"
                )
              )
            }
          >
            Download Excel
          </Button>
        )}
        {showTable && (
          <Tooltip title={JUDGE_RUNS_HELP} arrow placement="top">
            <span>
              <Button variant="outlined" onClick={handleJudgeRuns} disabled={judging}>
                {judging ? "Judging..." : "Judge these runs"}
              </Button>
            </span>
          </Tooltip>
        )}
      </Box>
      {showTable && (
        <Typography variant="body2" color="text.secondary" gutterBottom>
          {comparisonSummaryLine(ordered, runByIndex, selectedMetrics)}
        </Typography>
      )}
      {showTable && judgeData && (
        <Typography className="!text-sm" mb={1}>
          {judgeRunsSummaryText(
            judgeData.rows,
            ordered.map((batch) => comparisonRunName(runByIndex[batch.index], selectedRuns))
          )}
        </Typography>
      )}
      {showTable && (
        <Table size="small" className="mt-2">
          <TableHead>
            <TableRow>
              <TableCell className="!font-semibold">Question</TableCell>
              {ordered.map((batch) => {
                const label = formatRunLabel(runByIndex[batch.index]);
                return (
                  <Fragment key={batch.index}>
                    <TableCell className="!font-semibold">{label} answer</TableCell>
                    <TableCell className="!font-semibold">{label} time</TableCell>
                    {selectedMetrics.map((key) => (
                      <TableCell key={`${batch.index}-${key}`} className="!font-semibold">
                        {label}{" "}
                        {COMPARE_METRICS.find((metric) => metric.key === key)?.label || key}
                      </TableCell>
                    ))}
                  </Fragment>
                );
              })}
              {verdictByKey && <TableCell className="!font-semibold">Judge verdict</TableCell>}
            </TableRow>
          </TableHead>
          <TableBody>
            {rowKeys.map((key) => {
              const cells = ordered.map(
                (batch) => (batch.rows || []).find((row) => questionKey(row) === key) || {}
              );
              const question = cells.map((cell) => cell.question).find(Boolean) || "";
              const verdict = verdictByKey ? verdictByKey[key] : null;
              return (
                <TableRow key={key}>
                  <TableCell className="!py-3">
                    <ClampedHoverText text={question} />
                  </TableCell>
                  {cells.map((cell, cellIndex) => {
                    const runIndex = ordered[cellIndex].index;
                    return (
                      <Fragment key={`${key}-${runIndex}`}>
                        <TableCell className="!py-3">
                          <ClampedHoverText text={cell.rag_response} />
                        </TableCell>
                        <TableCell className="!py-3">
                          {formatResponseTime(cell.response_time_ms)}
                        </TableCell>
                        {selectedMetrics.map((metricKey) => (
                          <EvalRowScoreCell
                            key={`${key}-${runIndex}-${metricKey}`}
                            rowValue={cell[metricKey]}
                          />
                        ))}
                      </Fragment>
                    );
                  })}
                  {verdictByKey && (
                    <TableCell className="!py-3">
                      {verdict?.winner ? (
                        <ClampedHoverText text={`${verdict.winner} — ${verdict.reason}`} />
                      ) : (
                        <span style={{ fontSize: "14px" }}>Not judged</span>
                      )}
                    </TableCell>
                  )}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
    </Box>
  );
}

function runButtonLabel(runEvaluationStatus, type) {
  if (runEvaluationStatus) return "Evaluation in Progress";
  return type === "suite" ? "Run Eval Suite" : "Run Evaluation";
}

function evaluationRowKey(row) {
  return row?.question_id || row?._id || row?.question;
}

function showEvaluationToast(icon, title, timer = 3000) {
  Swal.fire({
    toast: true,
    position: "top-end",
    icon,
    title,
    showConfirmButton: false,
    timer,
    timerProgressBar: true,
  });
}

function startEvaluationJobPoller(dispatch, runId, { interval, onSuccess, onFail }) {
  let timeout;
  let isCancelled = false;

  const poll = async () => {
    const res = await dispatch(fetchEvalutionJobRunStatus(runId));
    const resultState = res?.payload?.state?.result_state;
    if (isCancelled) return;

    if (resultState === "FAILED") {
      onFail?.(res);
      return;
    }
    if (resultState !== "SUCCESS") {
      timeout = setTimeout(poll, interval);
      return;
    }
    onSuccess?.(res);
  };

  poll();
  return () => {
    clearTimeout(timeout);
    isCancelled = true;
  };
}

function showEvaluationFailureToast() {
  showEvaluationToast("success", "Evaluation failed. Please try again.");
}

function syncEvaluationRunStatus(
  selectedRowId,
  evaluationInProgressData,
  evaluationRunStatus,
  setRunEvaluationStatus
) {
  if (!(selectedRowId in evaluationInProgressData)) return;

  setRunEvaluationStatus(false);
  const lifeCycle = evaluationRunStatus?.state?.life_cycle_state;

  if (lifeCycle === "TERMINATED") {
    if (evaluationRunStatus.state?.result_state === "SUCCESS") {
      showEvaluationToast("success", "Evaluation success");
    } else {
      showEvaluationFailureToast();
    }
    return;
  }

  if (lifeCycle === "INTERNAL_ERROR" || lifeCycle === "SKIPPED") {
    showEvaluationFailureToast();
    return;
  }

  setRunEvaluationStatus(true);
}

const scheduleOptions = [
  {
    id: "doesNotRepeat",
    value: "doesNotRepeat",
    label: "Does not repeat",
  },
  {
    id: "daily",
    value: "daily",
    label: "Daily",
  },
  {
    id: "weekly",
    value: "weekly",
    label: "Weekly",
  },
  {
    id: "monthly",
    value: "monthly",
    label: "Monthly",
  },
  {
    id: "yearly",
    value: "yearly",
    label: "Yearly",
  },
];

// Maps the outer "Select Schedule on" choice to the recurrence dialog's
// internal repeat-unit state, so opening the dialog reflects what was
// just picked instead of always defaulting to "Week".
const SCHEDULE_TO_UNIT = {
  daily: "Day",
  weekly: "Week",
  monthly: "Month",
  yearly: "Year",
};

const EvalRowScoreCell = ({ rowValue }) => {
  return (
    <TableCell
      className="!py-3"
      style={{
        color: rowValue?.status === "Fail" ? "red" : "green",
      }}
    >
      <Tooltip
        title={rowValue?.reason || ""}
        arrow
        placement="top"
        slotProps={{
          tooltip: {
            sx: {
              fontSize: "1rem",
              maxWidth: 300,
            },
          },
        }}
      >
        {formatScore(rowValue?.score)}
      </Tooltip>
    </TableCell>
  );
};

function topicOrText(key, row) {
  if (key !== "topic_name") return row?.[key] ?? "";
  const value = row?.topic_name;
  if (value === null || value === undefined) return "";
  const text = String(value).trim();
  if (!text || text.toLowerCase() === "nan" || text === "None") return "";
  return text;
}

const EvalHeaderOptions = [
  "Questions",
  "Topic",
  "Groundtruth",
  "Rag Response",
  "Judge preference",
  "Bias",
  "Toxicity",
  "Correctness",
  "Relevancy",
  "Semantic Similarity",
  "Accuracy Correctness Deepeval",
];

function BetterAnswerCell({ comparison }) {
  if (!comparison) {
    return <span style={{ fontSize: "14px" }}>Not compared</span>;
  }
  const label = WINNER_LABELS[comparison.winner];
  const reason = readableComparisonReason(comparison.reason);
  if (!label) {
    return (
      <Tooltip title={reason || "Comparison failed"} arrow placement="top">
        <span style={{ fontSize: "14px" }}>Failed</span>
      </Tooltip>
    );
  }
  return (
    <Tooltip title={reason || label} arrow placement="top">
      <span
        style={{
          fontSize: "14px",
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
          overflow: "hidden",
          maxWidth: "180px",
        }}
      >
        {label}
        {reason ? ` — ${reason}` : ""}
      </span>
    </Tooltip>
  );
}

export function EvaluationResultsTable({ tableData }) {
  return (
    <Table size="small" className="mt-2">
      <TableHead>
        <TableRow>
          {EvalHeaderOptions.map((headerItem) => (
            <TableCell key={headerItem} className="!font-semibold">
              <MetricNameTooltip label={headerItem} />
            </TableCell>
          ))}
        </TableRow>
      </TableHead>
      <TableBody>
        {tableData ? (
          tableData.map((row) => (
            <TableRow key={evaluationRowKey(row)}>
              <TableCell className="!py-3">
                <Tooltip
                  title={row?.question || ""}
                  arrow
                  placement="top"
                  slotProps={{
                    tooltip: {
                      sx: {
                        fontSize: "1rem",
                        maxWidth: "300px",
                      },
                    },
                  }}
                >
                  <span
                    style={{
                      fontSize: "14px",
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      maxWidth: "300px",
                      width: "250px",
                      height: "3em",
                    }}
                  >
                    {row?.question}
                  </span>
                </Tooltip>
              </TableCell>
              <TableCell className="!py-3">
                <span style={{ fontSize: "14px" }}>{topicOrText("topic_name", row)}</span>
              </TableCell>
              <TableCell
                className="!py-3"
                style={{
                  cursor: "pointer",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  maxWidth: "250px",
                }}
              >
                <Tooltip
                  title={
                    <div
                      style={{
                        fontSize: "1rem",
                        maxWidth: 300,
                        maxHeight: "400px",
                        overflow: "auto",
                        whiteSpace: "pre-wrap",
                      }}
                    >
                      {row?.groundtruth || ""}
                    </div>
                  }
                  arrow
                  placement="top"
                >
                  <span
                    style={{
                      fontSize: "14px",
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      maxWidth: "200px",
                      height: "3em",
                    }}
                  >
                    {row?.groundtruth}
                  </span>
                </Tooltip>
              </TableCell>
              <TableCell className="!py-3">
                <Tooltip
                  title={
                    <div
                      dangerouslySetInnerHTML={{
                        __html: row?.rag_response || "",
                      }}
                      style={{
                        fontSize: "1rem",
                        maxWidth: 300,
                        maxHeight: "400px",
                        overflow: "auto",
                      }}
                    />
                  }
                  arrow
                  placement="top"
                >
                  <div
                    dangerouslySetInnerHTML={{
                      __html: row?.rag_response,
                    }}
                    style={{
                      fontSize: "14px",
                      display: "-webkit-box",
                      WebkitLineClamp: 2,
                      WebkitBoxOrient: "vertical",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      maxWidth: "200px",
                      height: "3em",
                    }}
                  />
                </Tooltip>
              </TableCell>
              <TableCell className="!py-3">
                <BetterAnswerCell comparison={row?.answer_comparison} />
              </TableCell>
              <EvalRowScoreCell rowValue={row?.bias} />
              <EvalRowScoreCell rowValue={row?.toxicity} />
              <EvalRowScoreCell rowValue={row?.answer_correctness} />
              <EvalRowScoreCell rowValue={row?.answer_relevancy} />
              <EvalRowScoreCell rowValue={row?.answer_semantic_similarity} />
              <EvalRowScoreCell rowValue={row?.accuracy_correctness_deepeval} />
            </TableRow>
          ))
        ) : (
          <TableRow>
            <TableCell colSpan={EvalHeaderOptions.length} className="!py-3 ">
              No Data Found
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  );
}

const EvaluationStudio = ({
  selectedRow,
  setEvalList,
  setSuiteRun,
  type,
  matrics,
  setSuiteEvalList,
}) => {
  const navigate = useNavigate();
  const dispatch = useDispatch();
  const [scheduleOn, setScheduleOn] = useState("doesNotRepeat");
  const [evalId, setEvalId] = useState("");
  // Mirrors whatever is actually saved on the record so the dropdown (and
  // the recurrence dialog it opens) reflect the real schedule instead of
  // always resetting to "Does not repeat" on open/refresh.
  useEffect(() => {
    if (selectedRow?.is_schedule_active && selectedRow?.schedule) {
      const parsed = parseScheduleCron(selectedRow.schedule);
      setScheduleOn(parsed ? UNIT_TO_SCHEDULE_ON[parsed.repeatUnit] : "doesNotRepeat");
    } else {
      setScheduleOn("doesNotRepeat");
    }
  }, [selectedRow?._id, selectedRow?.schedule, selectedRow?.is_schedule_active]);
  const [runEvaluationStatus, setRunEvaluationStatus] = useState(false);
  const [recurrence, setRecurrence] = useState(false);
  const [displaySuiteEval, setDisplaySuiteEval] = useState(false);
  const [tableData, setTableData] = useState(selectedRow?.result?.at(-1));

  useEffect(() => {
    if (selectedRow?.result?.length) {
      setTableData(selectedRow.result.at(-1));
    }
  }, [selectedRow]);
  const { evaluationRunStatus, evaluationInProgressData } = useSelector(
    (state) => state.evaluation
  );

  useEffect(() => {
    syncEvaluationRunStatus(
      selectedRow?._id,
      evaluationInProgressData,
      evaluationRunStatus,
      setRunEvaluationStatus
    );
  }, [evaluationInProgressData, evaluationRunStatus, selectedRow?._id]);

  useEffect(() => {
    if (type === "suite") {
      setDisplaySuiteEval(true);
      setEvalId(selectedRow?.data[0]?._id);
      setTableData(selectedRow?.data[0]?.result?.at(-1));
    }
  }, []);

  const [formData, setFormData] = useState({
    connection: selectedRow?.connection || selectedRow?.target_system,
    questionSet: selectedRow?.question_set_id,
    evaluationName: selectedRow?.evaluation_name,
    suiteName: selectedRow?.suite_name,
    schedule: "",
  });
  const [gtmModel, setGtmModel] = useState("");
  const [gtmModels, setGtmModels] = useState([]);
  const [evaluationRuns, setEvaluationRuns] = useState([]);
  const [selectedRunIndex, setSelectedRunIndex] = useState("");
  const [compareRunIndexes, setCompareRunIndexes] = useState([]);
  const [compareMetrics, setCompareMetrics] = useState([]);
  const [compareBatches, setCompareBatches] = useState([]);
  const [comparingAnswers, setComparingAnswers] = useState(false);
  const connectionName = selectedRow?.connection || selectedRow?.target_system || "";
  const modelKind = type !== "suite" ? companionModelKind(connectionName) : null;
  const showGtmModel = Boolean(modelKind);
  const showRunHistory = type !== "suite";

  const handleCompareAnswers = async () => {
    if (!selectedRow?._id || comparingAnswers) return;
    setComparingAnswers(true);
    try {
      const payload = { _id: selectedRow._id };
      if (selectedRunIndex !== "" && selectedRunIndex !== null && selectedRunIndex !== undefined) {
        payload.result_index = selectedRunIndex;
      }
      const res = await dispatch(compareAnswers(payload));
      if (res?.error) {
        const detail = res?.payload?.detail || "Answer comparison failed";
        showEvaluationToast("error", detail, 4000);
        return;
      }
      if (Array.isArray(res?.payload?.rows)) {
        setTableData(res.payload.rows);
      }
      const summary = comparisonSummaryText(res?.payload?.rows, connectionName);
      showEvaluationToast("success", summary || "Comparison saved", 8000);
    } catch (error) {
      showEvaluationToast("error", "Answer comparison failed", 4000);
    } finally {
      setComparingAnswers(false);
    }
  };

  const loadRunScores = async (index) => {
    const scoreRes = await dispatch(
      getEvalutionScore({ _id: selectedRow._id, result_index: index })
    );
    const scores = scoresFromResponse(scoreRes);
    if (Array.isArray(scores)) setTableData(scores);
  };

  const refreshRuns = async () => {
    const res = await dispatch(listEvaluationRuns({ _id: selectedRow._id }));
    const runs = Array.isArray(res?.payload) ? res.payload : [];
    setEvaluationRuns(runs);
    const last = runs[runs.length - 1];
    if (!last) return runs;
    setSelectedRunIndex(last.index);
    await loadRunScores(last.index);
    return runs;
  };

  useEffect(() => {
    if (!modelKind) return undefined;
    let cancelled = false;
    const fetchModels = COMPANION_MODEL_FETCHERS[modelKind] || fetchGtmCompanionModels;
    dispatch(fetchModels())
      .then((res) => {
        if (!cancelled && Array.isArray(res?.payload?.models)) {
          setGtmModels(res.payload.models);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [modelKind]);

  useEffect(() => {
    if (!showRunHistory || !selectedRow?._id) return undefined;
    setCompareRunIndexes([]);
    setCompareMetrics([]);
    setCompareBatches([]);
    refreshRuns().catch(() => {});
    return undefined;
  }, [showRunHistory, selectedRow?._id]);

  useEffect(() => {
    if (!showRunHistory || compareRunIndexes.length < 2 || !selectedRow?._id) {
      setCompareBatches([]);
      return undefined;
    }
    let cancelled = false;
    Promise.all(
      compareRunIndexes.map(async (index) => {
        const res = await dispatch(
          getEvalutionScore({ _id: selectedRow._id, result_index: index })
        );
        return { index, rows: scoresFromResponse(res) || [] };
      })
    )
      .then((batches) => {
        if (!cancelled) setCompareBatches(batches);
      })
      .catch(() => {
        if (!cancelled) setCompareBatches([]);
      });
    return () => {
      cancelled = true;
    };
  }, [compareRunIndexes, selectedRow?._id, showRunHistory]);

  const handleRun = async () => {
    if (type === "suite") {
      const payload = {
        suite_name: selectedRow?.suite_name,
        _id: selectedRow?._id,
      };

      const res = await dispatch(runEvaluationSuite(payload));
      const runId = res?.payload?.data?.run_id;

      if (runId) {
        showEvaluationToast("success", "Evaluation is in progress");
        startEvaluationJobPoller(dispatch, runId, {
          interval: 60000,
          onSuccess: async () => {
            const pld = { _id: selectedRow?._id };
            const scoreRes = await dispatch(getSuiteEvalutionScore(pld));
            setEvalId(scoreRes.payload[0]?.evaluation_id);
            setTableData(scoreRes?.payload[0]?.result);
            setDisplaySuiteEval(true);
          },
        });
      }
      return;
    }

    const payload = {
      _id: selectedRow?._id,
      connection: selectedRow?.connection || selectedRow?.target_system,
      evaluation_name: selectedRow?.evaluation_name,
      user_name: DEFAULT_USER_EMAIL,
      metrics_type: matrics ? matrics : "",
      question_set_id: selectedRow?.question_set_id,
      creation_date: selectedRow?.creation_date,
    };
    if (showGtmModel && gtmModel) {
      payload.gtm_model = gtmModel;
    }
    const res = await dispatch(runEvaluation(payload));
    const runId = res?.payload?.data?.run_id;
    if (!runId) return;

    setRunEvaluationStatus(true);
    showEvaluationToast("success", "Evaluation is in progress");
    startEvaluationJobPoller(dispatch, runId, {
      interval: 5000,
      onFail: (failRes) => {
        setRunEvaluationStatus(false);
        showEvaluationToast(
          "error",
          failRes?.payload?.error || "Evaluation failed. Check server logs.",
          4000
        );
      },
      onSuccess: async () => {
        setRunEvaluationStatus(false);
        await refreshRuns();
        showEvaluationToast("success", "Evaluation complete");
      },
    });
  };

  const handleSuitebyEvalutionGetScore = async (selectedEvalId) => {
    const data = selectedRow.data.filter((item) => item._id === selectedEvalId);
    setTableData(data[0]?.result?.at(-1));
  };

  const handleChange = (key, value) => {
    setFormData((prev) => ({ ...prev, [key]: value }));
  };

  const dispatchSchedule = async (payload, onSuccess) => {
    const action = type === "suite" ? addSuiteSchedule : addEvaluationSchedule;
    const res = await dispatch(action(payload));
    if (res.meta.requestStatus === "fulfilled") {
      showEvaluationToast("success", "Schedule updated");
      onSuccess?.();
    } else {
      showEvaluationToast(
        "error",
        res.payload?.detail || "Failed to update schedule",
        4000
      );
      // Revert the dropdown to the last known-good state instead of
      // leaving it showing a selection that failed to persist.
      if (selectedRow?.is_schedule_active && selectedRow?.schedule) {
        const parsed = parseScheduleCron(selectedRow.schedule);
        setScheduleOn(parsed ? UNIT_TO_SCHEDULE_ON[parsed.repeatUnit] : "doesNotRepeat");
      } else {
        setScheduleOn("doesNotRepeat");
      }
    }
  };

  const handleScheduleSave = ({ cron, startDate, endDate }) => {
    const unit = parseScheduleCron(cron)?.repeatUnit;
    dispatchSchedule(
      {
        _id: selectedRow?._id,
        cron,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        is_schedule_active: true,
        start_date: startDate || null,
        end_date: endDate || null,
      },
      () => {
        if (unit) setScheduleOn(UNIT_TO_SCHEDULE_ON[unit]);
      }
    );
  };

  const handleScheduleOff = () => {
    dispatchSchedule(
      {
        _id: selectedRow?._id,
        cron: null,
        timezone: null,
        is_schedule_active: false,
        start_date: null,
        end_date: null,
      },
      () => setScheduleOn("doesNotRepeat")
    );
  };

  const handleScheduleOnChange = (value) => {
    if (value === "doesNotRepeat") {
      handleScheduleOff();
    } else {
      setScheduleOn(value);
      setRecurrence(true);
    }
  };

  const handleBack = () => {
    if (type === "suite") {
      setSuiteRun(false);
    } else if (type === "EvalutionList") {
      setEvalList(false);
    } else if (type === "suiteByEval") {
      setSuiteEvalList(false);
    }
  };

  const overallStatements = metricOverallStatements(tableData);
  const downloadEvaluationName =
    type === "suite"
      ? selectedRow?.data?.find((item) => item._id === evalId)?.evaluation_name ||
        selectedRow?.suite_name ||
        ""
      : selectedRow?.evaluation_name || "";
  const selectedRun =
    evaluationRuns.find((run) => run.index === selectedRunIndex) ||
    evaluationRuns[evaluationRuns.length - 1];
  const resultsExcelName = excelFilename(
    downloadEvaluationName,
    selectedRun ? formatRunLabel(selectedRun, showGtmModel) : "",
    "evaluation-results"
  );

  return (
    <Box py={3}>
      <Box className="flex !items-center mb-4">
        <ArrowBackIcon onClick={handleBack} className="cursor-pointer" />
        <Typography className="!text-2xl !font-semibold" pl={2}>
          Evaluation Studio
        </Typography>
      </Box>

      <Grid container spacing={3}>
        <Grid item xs={12} md={3}>
          <Paper
            variant="outlined"
            className="flex justify-between flex-col h-[700px] overflow-y-auto p-4"
          >
            {type === "suite" ? (
              <Box>
                <Typography variant="subtitle1" gutterBottom pb={2}>
                  Eval Suite Configuration
                </Typography>
                <TextField
                  label="Eval Suite Name"
                  fullWidth
                  disabled
                  size="small"
                  margin="normal"
                  value={formData.suiteName}
                  onChange={(e) => handleChange("suiteName", e.target.value)}
                />

                <FormControl
                  size="small"
                  sx={{ width: { xs: "100%", sm: "100%" }, mt: 2 }}
                >
                  <InputLabel id="user-intent-label">
                    Select Schedule on
                  </InputLabel>
                  <Select
                    className="!w-full !me-2"
                    labelId="user-intent-label"
                    value={scheduleOn}
                    label="Select Schedule on"
                    onChange={(e) => handleScheduleOnChange(e.target.value)}
                  >
                    <MenuItem value="" disabled>
                      Schedule on
                    </MenuItem>
                    {scheduleOptions.map((scheduleItem) => (
                      <MenuItem key={scheduleItem.id} value={scheduleItem.value}>
                        {scheduleItem.label}
                      </MenuItem>
                    ))}
                  </Select>
                  <FormHelperText>
                    Daily/Weekly/Monthly/Yearly runs this automatically on its
                    own — no need to click Run Evaluation. Pick "Does not
                    repeat" to stop it. Run Evaluation always runs
                    immediately, right now, regardless of the schedule.
                  </FormHelperText>
                </FormControl>
              </Box>
            ) : (
              <Box>
                <Typography variant="subtitle1" gutterBottom pb={2}>
                  Evaluation Configuration
                </Typography>
                <TextField
                  label="Evaluation Name"
                  fullWidth
                  disabled
                  size="small"
                  margin="normal"
                  value={formData.evaluationName}
                  onChange={(e) =>
                    handleChange("evaluationName", e.target.value)
                  }
                />
                <TextField
                  label="Connection"
                  select
                  fullWidth
                  size="small"
                  disabled
                  margin="normal"
                  value={formData.connection}
                  onChange={(e) => handleChange("connection", e.target.value)}
                >
                  <MenuItem value={formData.connection}>
                    {getConnectionLabel(formData.connection || "")}
                  </MenuItem>
                </TextField>

                <TextField
                  label="Question Set"
                  select
                  fullWidth
                  size="small"
                  disabled
                  margin="normal"
                  value={formData.questionSet}
                  onChange={(e) => handleChange("questionSet", e.target.value)}
                >
                  <MenuItem value={formData.questionSet}>
                    {formData.questionSet}
                  </MenuItem>
                </TextField>

                {showGtmModel && (
                  <TextField
                    label={COMPANION_MODEL_LABELS[modelKind] || "Model"}
                    select
                    fullWidth
                    size="small"
                    margin="normal"
                    value={gtmModel}
                    onChange={(e) => setGtmModel(e.target.value)}
                    helperText="Leave empty to run as today. Pick a model, then run again with a second model to compare answers, time, and relevancy."
                  >
                    <MenuItem value="">Default</MenuItem>
                    {gtmModels.map((name) => (
                      <MenuItem key={name} value={name}>
                        {name}
                      </MenuItem>
                    ))}
                  </TextField>
                )}

                <FormControl
                  size="small"
                  sx={{ width: { xs: "100%", sm: "100%" }, mt: 2 }}
                >
                  <InputLabel id="user-intent-label">
                    Select Schedule on
                  </InputLabel>
                  <Select
                    className="!w-full !me-2"
                    labelId="user-intent-label"
                    value={scheduleOn}
                    label="Select Schedule on"
                    onChange={(e) => handleScheduleOnChange(e.target.value)}
                  >
                    <MenuItem value="" disabled>
                      Schedule on
                    </MenuItem>
                    {scheduleOptions.map((scheduleItem) => (
                      <MenuItem key={scheduleItem.id} value={scheduleItem.value}>
                        {scheduleItem.label}
                      </MenuItem>
                    ))}
                  </Select>
                  <FormHelperText>
                    Daily/Weekly/Monthly/Yearly runs this automatically on its
                    own — no need to click Run Evaluation. Pick "Does not
                    repeat" to stop it. Run Evaluation always runs
                    immediately, right now, regardless of the schedule.
                  </FormHelperText>
                </FormControl>
              </Box>
            )}
            <Button
              fullWidth
              variant="outlined"
              sx={{ mt: 2 }}
              onClick={() => handleRun()}
              disabled={runEvaluationStatus}
            >
              {runButtonLabel(runEvaluationStatus, type)}
            </Button>
          </Paper>
        </Grid>

        <Grid item xs={12} md={9}>
          <Paper
            variant="outlined"
            className="flex justify-between flex-col h-[700px] overflow-y-auto p-4"
          >
            <Box>
              <Box className="flex justify-between"></Box>
              {type === "suite" && displaySuiteEval ? (
                <Box sx={{ borderBottom: 1, borderColor: "divider", my: 3 }}>
                  <Tabs
                    value={evalId}
                    onChange={(e, newValue) => {
                      handleSuitebyEvalutionGetScore(newValue);
                      setEvalId(newValue);
                    }}
                    variant="scrollable"
                    scrollButtons="auto"
                    aria-label="evaluation tabs"
                  >
                    {selectedRow?.data?.map((item) => (
                      <Tab
                        key={item._id}
                        label={item.evaluation_name}
                        value={item._id}
                      />
                    ))}
                  </Tabs>
                </Box>
              ) : (
                <Box />
              )}
              {showGtmModel && evaluationRuns.length > 0 && (
                <Typography className="!text-base !font-semibold" mb={1}>
                  Model:{" "}
                  {modelUsedName(
                    evaluationRuns.find((run) => run.index === selectedRunIndex) ||
                      evaluationRuns[evaluationRuns.length - 1]
                  )}
                </Typography>
              )}
              {showRunHistory && evaluationRuns.length > 1 && (
                <FormControl size="small" sx={{ minWidth: 320, mb: 2 }}>
                  <InputLabel id="evaluation-run-label">Evaluation run</InputLabel>
                  <Select
                    labelId="evaluation-run-label"
                    value={selectedRunIndex}
                    label="Evaluation run"
                    onChange={(e) => {
                      const index = Number(e.target.value);
                      setSelectedRunIndex(index);
                      loadRunScores(index).catch(() => {});
                    }}
                  >
                    {evaluationRuns.map((run) => (
                      <MenuItem key={run.index} value={run.index}>
                        {formatRunLabel(run, showGtmModel)}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              <Box display="flex" justifyContent="flex-end" gap={1} mb={1}>
                {type !== "suite" && (
                  <Tooltip title={COMPARE_ANSWERS_HELP} arrow placement="top">
                    <span>
                      <Button
                        variant="contained"
                        disabled={
                          comparingAnswers ||
                          !Array.isArray(tableData) ||
                          tableData.length === 0
                        }
                        onClick={() => handleCompareAnswers()}
                      >
                        {comparingAnswers ? "Comparing..." : "Compare answers"}
                      </Button>
                    </span>
                  </Tooltip>
                )}
                <Button
                  variant="outlined"
                  disabled={!Array.isArray(tableData) || tableData.length === 0}
                  onClick={() => downloadResultsExcel(tableData, resultsExcelName)}
                >
                  Download Excel
                </Button>
              </Box>
              {comparisonSummaryText(tableData, connectionName) && (
                <Typography className="!text-sm" mb={1}>
                  {comparisonSummaryText(tableData, connectionName)}
                </Typography>
              )}
              {overallStatements.length > 0 && (
                <Box mb={1} data-testid="metric-overall-statements">
                  {overallStatements.map((line) => (
                    <Typography key={line.key} className="!text-sm" mb={0.5}>
                      {line.text}
                    </Typography>
                  ))}
                </Box>
              )}
              <EvaluationResultsTable tableData={tableData} />
              {showRunHistory && (
                <RunComparison
                  runs={evaluationRuns}
                  batches={compareBatches}
                  selectedIndexes={compareRunIndexes}
                  onChangeIndexes={setCompareRunIndexes}
                  selectedMetrics={compareMetrics}
                  onChangeMetrics={setCompareMetrics}
                  evaluationId={selectedRow?._id}
                  evaluationName={downloadEvaluationName}
                />
              )}
            </Box>

            <Box textAlign="right" mt={4}>
              <Button variant="outlined" onClick={() => navigate("/report")}>
                Show Report
              </Button>
            </Box>
          </Paper>
        </Grid>
      </Grid>
      <ScheduleOn
        recurrence={recurrence}
        handleClose={() => {
          setRecurrence(false);
          // Discard any optimistic dropdown change if the user closes
          // without saving — fall back to what's actually persisted.
          if (selectedRow?.is_schedule_active && selectedRow?.schedule) {
            const parsed = parseScheduleCron(selectedRow.schedule);
            setScheduleOn(parsed ? UNIT_TO_SCHEDULE_ON[parsed.repeatUnit] : "doesNotRepeat");
          } else {
            setScheduleOn("doesNotRepeat");
          }
        }}
        initialUnit={SCHEDULE_TO_UNIT[scheduleOn]}
        initialCron={selectedRow?.is_schedule_active ? selectedRow?.schedule : null}
        initialStartDate={selectedRow?.start_date}
        initialEndDate={selectedRow?.end_date}
        onSave={handleScheduleSave}
      />
    </Box>
  );
};

export default EvaluationStudio;

ClampedHoverText.propTypes = {
  text: PropTypes.string,
};

RunComparison.propTypes = {
  runs: PropTypes.array,
  batches: PropTypes.any,
  selectedIndexes: PropTypes.array,
  onChangeIndexes: PropTypes.func,
  selectedMetrics: PropTypes.array,
  onChangeMetrics: PropTypes.func,
  evaluationId: PropTypes.string,
  evaluationName: PropTypes.string,
};

EvalRowScoreCell.propTypes = {
  rowValue: PropTypes.object,
};

BetterAnswerCell.propTypes = {
  comparison: PropTypes.object,
};

EvaluationResultsTable.propTypes = {
  tableData: PropTypes.array,
};

EvaluationStudio.propTypes = {
  selectedRow: PropTypes.object,
  setEvalList: PropTypes.func,
  setSuiteRun: PropTypes.func,
  type: PropTypes.string,
  matrics: PropTypes.any,
  setSuiteEvalList: PropTypes.func,
};
