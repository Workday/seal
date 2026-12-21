import {
  Button,
  Container,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Box,
} from "@mui/material";
import React, { useState, useEffect } from "react";
import usePageTitle from "../utils/usePageTitle";
import {
  LineChart,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  BarChart,
  Bar,
  Legend,
  ResponsiveContainer,
} from "recharts";
import { useDispatch, useSelector } from "react-redux";
import html2canvas from "html2canvas";
import jsPDF from "jspdf";
import {
  fetchEvaluation,
  fetchEvalutionSuiteList,
  fetchConnections,
  fetchTopicList,
} from "../Redux/Slice/EvalStudioSlice";
import { generateReport } from "../Redux/Slice/ReportSlice";
import { fetchJudgeRuns } from "../Redux/Slice/JudgeSlice";
import { formatScore } from "../utils/util";
import useToast from "../utils/useToast";
import MetricNameTooltip from "./Common/MetricNameTooltip";

const ReportTile = ({ tileLabel, tileValue }) => {
  return (
    <div className="bg-white shadow border-2 border-gray-200 rounded p-4 text-center">
      <p className="text-sm pb-1.5 text-gray-500">
        <MetricNameTooltip label={tileLabel} />
      </p>
      <p className="text-2xl font-semibold">{formatScore(tileValue)}</p>
    </div>
  );
};

const Report = () => {
  usePageTitle("Reports");
  const dispatch = useDispatch();

  const [selectedCollection, setSelectedCollection] = useState("");
  const [showReportBy, setShowReportBy] = useState("Evalution Suite");

  const showToast = useToast();

  const { evaluations, connections, evaluationSuiteList, topicsList } =
    useSelector((state) => state.evaluation);
  const reportData = useSelector((state) => state?.report?.reportData?.data);
  // R1: LLM-judge runs so Reports can surface rubric scores (safety etc.)
  const judgeRuns = useSelector((state) => state?.judge?.runs || []);

  useEffect(() => {
    dispatch(fetchConnections());
    dispatch(fetchEvaluation());
    dispatch(fetchEvalutionSuiteList());
    dispatch(fetchTopicList());
    dispatch(fetchJudgeRuns(50));
  }, [dispatch]);

  const handleReportChange = async (list, selectedValue) => {
    let payload = {};

    if (showReportBy === "Connection") {
      const connectionValue = list.find((item) => item === selectedValue);
      payload = {
        report_intent: "connection",
        data: [{ connection: connectionValue }],
      };
    }

    if (showReportBy === "Individual Evalution") {
      const EvalutionValue = list.find((item) => item?._id === selectedValue);
      payload = {
        report_intent: "evaluation",
        data: [
          {
            evaluation_name: EvalutionValue?.evaluation_name,
            _id: EvalutionValue?._id,
          },
        ],
      };
    }

    if (showReportBy === "Evalution Suite") {
      const suiteValue = list.find((item) => item?._id === selectedValue);
      payload = {
        report_intent: "suite",
        data: [{ suite_name: suiteValue?.suite_name, _id: suiteValue?._id }],
      };
    }

    if (showReportBy === "Topics") {
      payload = {
        report_intent: "topic",
        data: [{ topic_name: selectedValue }],
      };
    }

    // R1: judge-run reports — rubric-dimension scores (helpful, specific,
    // factual, format, safety, …) from llm_judge_results.
    if (showReportBy === "Judge Runs") {
      payload = {
        report_intent: "judge",
        data: [{ run_id: selectedValue }],
      };
    }

    const res = await dispatch(generateReport(payload));
    if (res?.payload?.status !== 200) {
      showToast("error", "Report generation failed.");
    }
  };

  const handleShowReport = async (e, list) => {
    const selectedValue = e.target.value;
    setSelectedCollection(selectedValue);
    handleReportChange(list, selectedValue);
  };

  const dropdownOptionsMap = {
    Connection: {
      label: "Select Connection",
      options: connections,
      getKey: (item) => item,
      getValue: (item) => item,
      getLabel: (item) => item,
    },
    "Individual Evalution": {
      label: "Select Indivisual Evalution",
      options: evaluations,
      getKey: (item) => item?.evaluation_name,
      getValue: (item) => item?._id,
      getLabel: (item) => item?.evaluation_name,
    },
    "Evalution Suite": {
      label: "Select Evaluation Suite",
      options: evaluationSuiteList,
      getKey: (item) => item?._id,
      getValue: (item) => item?._id,
      getLabel: (item) => item?.suite_name,
    },
    Topics: {
      label: "Select Topic",
      options: topicsList,
      getKey: (item) => item,
      getValue: (item) => item,
      getLabel: (item) => item,
    },
    "Judge Runs": {
      label: "Select Judge Run",
      options: judgeRuns,
      getKey: (item) => item?.run_id,
      getValue: (item) => item?.run_id,
      getLabel: (item) => {
        const base = item?.run_name || item?.run_id;
        const criterionSuffix = item?.criterion ? ` · ${item.criterion}` : "";
        const meanSuffix =
          item?.mean != null ? ` (${Number(item.mean).toFixed(2)})` : "";
        return `${base}${criterionSuffix}${meanSuffix}`;
      },
    },
  };

  const sanitizeUnsupportedColors = (root = document.body) => {
    const allElements = root.querySelectorAll("*");

    allElements.forEach((el) => {
      const computedStyles = window.getComputedStyle(el);
      const colorProps = [
        "color",
        "backgroundColor",
        "borderColor",
        "borderTopColor",
        "borderRightColor",
        "borderBottomColor",
        "borderLeftColor",
        "outlineColor",
      ];

      colorProps.forEach((prop) => {
        const value = computedStyles.getPropertyValue(prop);
        if (value.includes("oklch")) {
          el.style.setProperty(prop, "#000", "important");
        }
      });
    });
  };

  const injectFallbackColors = () => {
    const style = document.createElement("style");
    style.id = "fallback-colors-style";

    style.innerHTML = `
      * {
        color: black !important;
        background-color: white !important;
        border-color: black !important;
      }
    `;
    document.head.appendChild(style);
  };

  const removeFallbackColors = () => {
    const style = document.getElementById("fallback-colors-style");
    if (style) {
      style.remove();
    }
  };

  const triggerDownload = (filename, content, mime) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
    URL.revokeObjectURL(url);
  };

  const buildExportFilename = (ext) => {
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const scope = selectedCollection || showReportBy || "report";
    const safe = String(scope).replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 40);
    return `report_${safe}_${stamp}.${ext}`;
  };

  const handleExportJSON = () => {
    if (!reportData) return;
    const payload = {
      report_intent: showReportBy,
      scope: selectedCollection,
      generated_at: new Date().toISOString(),
      tiles: reportData.tiles || {},
      bar_graph: reportData.bar_graph || [],
    };
    triggerDownload(
      buildExportFilename("json"),
      JSON.stringify(payload, null, 2),
      "application/json"
    );
  };

  const handleExportCSV = () => {
    if (!reportData) return;
    const tiles = reportData.tiles || {};
    const bars = Array.isArray(reportData.bar_graph) ? reportData.bar_graph : [];
    const metricKeys = [
      "answer_semantic_similarity",
      "bias",
      "toxicity",
      "accuracy_correctness",
      "answer_relevancy",
      "answer_correctness",
    ];
    const escape = (val) => {
      if (val === undefined || val === null) return "";
      const s = String(val);
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const tilesRows = [
      ["section", "metric", "value"],
      ["tiles", "count", tiles.count ?? ""],
      ...metricKeys.map((k) => ["tiles", k, tiles[k] ?? ""]),
    ];
    const timelineHeader = ["section", "run_time", ...metricKeys];
    const timelineRows = bars.map((row) => [
      "bar_graph",
      row.run_time ?? row.response_timestamp ?? "",
      ...metricKeys.map((k) => row[k] ?? ""),
    ]);
    const lines = [
      ...tilesRows.map((r) => r.map(escape).join(",")),
      "",
      timelineHeader.map(escape).join(","),
      ...timelineRows.map((r) => r.map(escape).join(",")),
    ];
    triggerDownload(buildExportFilename("csv"), lines.join("\n"), "text/csv");
  };

  const handleExportPDF = async () => {
    try {
      injectFallbackColors();
      sanitizeUnsupportedColors();

      const targetElement = document.getElementById("export");

      if (!targetElement) {
        throw new Error("Target element not found");
      }

      const canvas = await html2canvas(targetElement, {
        useCORS: true,
      });

      const imgData = canvas.toDataURL("image/png");
      const pdf = new jsPDF({
        orientation: "portrait",
        unit: "mm",
        format: "a4",
      });

      const imgProps = pdf.getImageProperties(imgData);
      const pdfWidth = pdf.internal.pageSize.getWidth();

      const topSpacing = 10; // 10mm space from top of the PDF
      const sideSpacing = 10; // 10mm left & right spacing

      // Calculate image width to fit inside page with side spacing
      const imgWidth = pdfWidth - sideSpacing * 2;
      // Calculate image height based on new width to keep aspect ratio
      const imgHeight = (imgProps.height * imgWidth) / imgProps.width;

      pdf.addImage(
        imgData,
        "PNG",
        sideSpacing,
        topSpacing,
        imgWidth,
        imgHeight
      );
      pdf.save("report.pdf");
    } catch (error) {
      console.error("Export failed:", error);
    } finally {
      removeFallbackColors();
    }
  };

  const chartData =
    reportData?.bar_graph?.map((item) => ({
      ...item,
      run_time: new Date(item.run_time).toLocaleString("en-IN", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      }),
    })) || [];

  useEffect(() => {
    if (
      dropdownOptionsMap[showReportBy]?.options?.[0] &&
      selectedCollection === ""
    ) {
      if (showReportBy === "Connection" || showReportBy === "Topics" ) {
        setSelectedCollection(dropdownOptionsMap[showReportBy].options[0]);
        handleReportChange(
          dropdownOptionsMap[showReportBy].options,
          dropdownOptionsMap[showReportBy].options[0]
        );
      } else {
        setSelectedCollection(dropdownOptionsMap[showReportBy].options[0]._id);
        handleReportChange(
          dropdownOptionsMap[showReportBy].options,
          dropdownOptionsMap[showReportBy].options[0]._id
        );
      }
    }
  }, [
    showReportBy,
    evaluations,
    connections,
    evaluationSuiteList,
    topicsList,
  ]);

  return (
    <Container>
      <Box className="mt-15 mb-10">
        <FormControl size="small" className="!mb-4">
          <InputLabel id="show-report-by">Show Report By</InputLabel>
          <Select
            className="!min-w-[300px]"
            labelId="show-report-by"
            label="Show Report By"
            id="demo-simple-select"
            value={showReportBy}
            onChange={(e) => {
              setShowReportBy(e.target.value);
              setSelectedCollection("");
            }}
          >
            {Object.keys(dropdownOptionsMap).map((key) => (
              <MenuItem key={key} value={key}>
                {key}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        {dropdownOptionsMap[showReportBy] && (
          <FormControl size="small" className="!min-w-[300px] !mx-3">
            <InputLabel id="collection-label">
              {dropdownOptionsMap[showReportBy].label}
            </InputLabel>
            <Select
              labelId="collection-label"
              value={selectedCollection}
              label={dropdownOptionsMap[showReportBy].label}
              onChange={(e) =>
                handleShowReport(e, dropdownOptionsMap[showReportBy].options)
              }
            >
              {dropdownOptionsMap[showReportBy].options?.map((item) => (
                <MenuItem
                  key={dropdownOptionsMap[showReportBy].getKey(item)}
                  value={dropdownOptionsMap[showReportBy].getValue(item)}
                >
                  {dropdownOptionsMap[showReportBy].getLabel(item)}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}
      </Box>
      <div className="space-y-6">
        <Box id="export">
          <>
            <Box
              sx={{ my: 5 }}
              className="grid grid-cols-1 md:grid-cols-4 gap-4 "
            >
              <div className="bg-white shadow border-2 border-gray-200  rounded p-4 text-center">
                <p className="text-sm pb-1.5 text-gray-500">Total Runs</p>
                <p className="text-2xl font-semibold">{reportData?.tiles?.count}</p>
              </div>

              <ReportTile
                tileLabel="Avg Accuracy"
                tileValue={reportData?.tiles?.accuracy_correctness}
              />
              <ReportTile
                tileLabel="Avg Bias"
                tileValue={reportData?.tiles?.bias}
              />
              <ReportTile
                tileLabel="Avg Toxicity"
                tileValue={reportData?.tiles?.toxicity}
              />
              <ReportTile
                tileLabel="Avg Relevancy"
                tileValue={reportData?.tiles?.answer_relevancy}
              />
              <ReportTile
                tileLabel="Avg Correctness"
                tileValue={reportData?.tiles?.answer_correctness}
              />
              <ReportTile
                tileLabel="Avg Semantic Similarity"
                tileValue={reportData?.tiles?.answer_semantic_similarity}
              />
              {/* R1: dynamic rubric-dimension tiles (judge reports).
                  Renders any tile key that isn't one of the fixed DeepEval
                  metrics — e.g. helpful/specific/factual/format/safety. */}
              {reportData?.tiles &&
                Object.keys(reportData.tiles)
                  .filter(
                    (k) =>
                      ![
                        "count",
                        "accuracy_correctness",
                        "bias",
                        "toxicity",
                        "answer_relevancy",
                        "answer_correctness",
                        "answer_semantic_similarity",
                      ].includes(k)
                  )
                  .map((k) => (
                    <ReportTile
                      key={k}
                      tileLabel={`Avg ${k.charAt(0).toUpperCase()}${k.slice(1)}`}
                      tileValue={reportData.tiles[k]}
                    />
                  ))}
            </Box>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
              <div className="bg-white shadow border-2 border-gray-200 rounded p-4">
                <p className="font-medium mb-2">Evaluation Trends</p>
                <ResponsiveContainer width="100%" height={350}>
                  <LineChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="run_time" />
                    <YAxis domain={[0, 1]} />
                    <Tooltip />
                    <Legend />
                    <Line
                      type="monotone"
                      dataKey="answer_semantic_similarity"
                      name="Semantic Similarity"
                      stroke="#4169e1"
                      strokeWidth={3}
                    />
                    <Line
                      type="monotone"
                      dataKey="Bias"
                      name="Bias Score"
                      stroke="#82ca9d"
                    />
                    <Line
                      type="monotone"
                      dataKey="toxicity"
                      name="Toxicity Level"
                      stroke="#ee6b6e"
                      strokeWidth={3}
                    />
                    <Line
                      type="monotone"
                      dataKey="accuracy_correctness_deepeval"
                      name="Accuracy (Deepeval)"
                      stroke="#82ca9d"
                      strokeWidth={3}
                    />
                    <Line
                      type="monotone"
                      dataKey="answer_correctness"
                      name="Answer Correctness"
                      stroke="#91e0ee"
                      strokeWidth={3}
                    />
                    <Line
                      type="monotone"
                      dataKey="answer_relevancy"
                      name="Answer Relevancy"
                      stroke="#ff7300"
                      strokeWidth={3}
                    />
                    <Line
                      type="monotone"
                      dataKey="bias"
                      name="Bias"
                      stroke="#8884d8"
                      strokeWidth={3}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>

              <div className="bg-white shadow border-2 border-gray-200 rounded p-4">
                <p className="font-medium mb-2">Evaluation Comparison</p>
                <ResponsiveContainer width="100%" height={350}>
                  <BarChart data={chartData}>
                    <CartesianGrid strokeDasharray="3 3" />
                    <XAxis dataKey="run_time" />
                    <YAxis domain={[0, 1]} />
                    <Tooltip />
                    <Legend />
                    <Bar
                      dataKey="answer_semantic_similarity"
                      name="Semantic Similarity"
                      fill="#4169e1"
                    />
                    <Bar dataKey="toxicity" fill="#ee6b6e" name="Toxicity" />
                    <Bar
                      dataKey="accuracy_correctness_deepeval"
                      fill="#82ca9d"
                      name="Accuracy (Deepeval)"
                    />
                    <Bar
                      dataKey="answer_correctness"
                      fill="#91e0ee"
                      name="Answer Correctness"
                    />
                    <Bar
                      dataKey="answer_relevancy"
                      fill="#ff7300"
                      name="Answer Relevancy"
                    />
                    <Bar dataKey="bias" fill="#8884d8" name="Bias" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </>
        </Box>
      </div>

      <div className="text-right">
        <Button
          variant="outlined"
          sx={{ m: 1 }}
          onClick={handleExportJSON}
          disabled={!reportData}
        >
          Export JSON
        </Button>
        <Button
          variant="outlined"
          sx={{ m: 1 }}
          onClick={handleExportCSV}
          disabled={!reportData}
        >
          Export CSV
        </Button>
        <Button variant="outlined" sx={{ m: 1, mr: 5 }} onClick={handleExportPDF}>
          Export PDF
        </Button>
      </div>
    </Container>
  );
};

export default Report;
