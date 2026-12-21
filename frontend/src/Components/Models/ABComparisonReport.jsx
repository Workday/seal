import React, { useRef, useState } from "react";
import html2canvas from "html2canvas";
import jsPDF from "jspdf";
import {
  Box, Button, Collapse, IconButton, Paper, Table, TableBody, TableCell,
  TableContainer, TableHead, TableRow, Typography,
} from "@mui/material";
import DownloadIcon from "@mui/icons-material/Download";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";

const DIMENSIONS = [
  { key: "depth", label: "Depth" },
  { key: "accuracy", label: "Accuracy" },
  { key: "context_relevance", label: "Context Relevance" },
  { key: "clarity", label: "Clarity" },
];

function fmt(value) {
  if (value == null || Number.isNaN(Number(value))) return "--";
  return Number(value).toFixed(3);
}

function winnerModel(test) {
  if (test?.decision === "tie" || test?.winner === "tie") return "tie";
  return test?.winner || null;
}

async function downloadComparisonPdf(targetElement, filename) {
  const canvas = await html2canvas(targetElement, { useCORS: true, scale: 2 });
  const imgData = canvas.toDataURL("image/png");
  const pdf = new jsPDF({ orientation: "portrait", unit: "mm", format: "a4" });

  const pdfWidth = pdf.internal.pageSize.getWidth();
  const pdfHeight = pdf.internal.pageSize.getHeight();
  const sideSpacing = 8;
  const topSpacing = 8;
  const usableWidth = pdfWidth - sideSpacing * 2;
  const usableHeight = pdfHeight - topSpacing * 2;

  const imgProps = pdf.getImageProperties(imgData);
  const imgWidth = usableWidth;
  const imgHeight = (imgProps.height * imgWidth) / imgProps.width;

  // Slice the tall canvas across as many A4 pages as needed instead of
  // squashing everything onto a single page.
  const pageCanvasHeightPx = (usableHeight / imgHeight) * canvas.height;
  let renderedPx = 0;
  let pageIndex = 0;

  while (renderedPx < canvas.height) {
    const sliceHeightPx = Math.min(pageCanvasHeightPx, canvas.height - renderedPx);
    const pageCanvas = document.createElement("canvas");
    pageCanvas.width = canvas.width;
    pageCanvas.height = sliceHeightPx;
    const ctx = pageCanvas.getContext("2d");
    ctx.drawImage(
      canvas, 0, renderedPx, canvas.width, sliceHeightPx,
      0, 0, canvas.width, sliceHeightPx
    );
    const pageImgData = pageCanvas.toDataURL("image/png");
    const pageImgHeight = (sliceHeightPx * imgWidth) / canvas.width;

    if (pageIndex > 0) pdf.addPage();
    pdf.addImage(pageImgData, "PNG", sideSpacing, topSpacing, imgWidth, pageImgHeight);

    renderedPx += sliceHeightPx;
    pageIndex += 1;
  }

  pdf.save(filename);
}

const RowDetails = ({ row }) => (
  <Table size="small">
    <TableBody>
      {Object.entries(row.models || {}).map(([model, scores]) => (
        <TableRow key={model}>
          <TableCell sx={{ fontWeight: 600, whiteSpace: "nowrap", verticalAlign: "top" }}>{model}</TableCell>
          {DIMENSIONS.map((d) => (
            <TableCell key={d.key} align="right" sx={{ verticalAlign: "top" }}>{fmt(scores[d.key])}</TableCell>
          ))}
          <TableCell align="right" sx={{ fontWeight: 600, verticalAlign: "top" }}>{fmt(scores.overall)}</TableCell>
          <TableCell sx={{ maxWidth: 420 }}>
            <Typography variant="caption" color="text.secondary" sx={{ whiteSpace: "pre-wrap" }}>
              {scores.response}
            </Typography>
          </TableCell>
        </TableRow>
      ))}
    </TableBody>
  </Table>
);

const RowLine = ({ row, forceOpen }) => {
  const [open, setOpen] = useState(false);
  const isOpen = forceOpen || open;
  const models = Object.entries(row.models || {});
  return (
    <>
      <TableRow hover>
        <TableCell sx={{ verticalAlign: "top" }}>
          <IconButton size="small" onClick={() => setOpen((o) => !o)}>
            {isOpen ? <ExpandLessIcon fontSize="small" /> : <ExpandMoreIcon fontSize="small" />}
          </IconButton>
        </TableCell>
        <TableCell sx={{ maxWidth: 360, verticalAlign: "top" }}>
          <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
            {row.question}
          </Typography>
        </TableCell>
        {models.map(([model, scores]) => (
          <TableCell key={model} align="right" sx={{ verticalAlign: "top" }}>{fmt(scores.overall)}</TableCell>
        ))}
      </TableRow>
      <TableRow>
        <TableCell colSpan={2 + models.length} sx={{ p: 0, border: 0 }}>
          <Collapse in={isOpen} timeout={forceOpen ? 0 : "auto"} unmountOnExit>
            <Box sx={{ p: 1, bgcolor: "action.hover" }}>
              <RowDetails row={row} />
            </Box>
          </Collapse>
        </TableCell>
      </TableRow>
    </>
  );
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const ABComparisonReport = ({ test }) => {
  const containerRef = useRef(null);
  const [downloading, setDownloading] = useState(false);
  const [expandAllForExport, setExpandAllForExport] = useState(false);

  if (!test || !test.rubric_set) return null;

  const modelNames = test.model_names || Object.keys(test.summary || {});
  const winner = winnerModel(test);
  const rows = test.rows || [];

  const handleDownload = async () => {
    if (!containerRef.current) return;
    setDownloading(true);
    try {
      // Expand every row's per-model breakdown + response text so the
      // downloaded document is self-contained (a flattened image can't
      // carry the on-screen expand/collapse interaction or hover tooltips).
      setExpandAllForExport(true);
      await sleep(150);
      await downloadComparisonPdf(
        containerRef.current,
        `ab-comparison-${test.test_name || "report"}.pdf`
      );
    } catch (e) {
      console.error("A/B comparison PDF export failed:", e);
    } finally {
      setExpandAllForExport(false);
      setDownloading(false);
    }
  };

  return (
    <Box sx={{ mt: 2 }}>
      <Box display="flex" justifyContent="flex-end" mb={1}>
        <Button
          size="small" variant="outlined" startIcon={<DownloadIcon />}
          onClick={handleDownload} disabled={downloading}
        >
          {downloading ? "Preparing…" : "Download Comparison Report"}
        </Button>
      </Box>

      <Box ref={containerRef} sx={{ bgcolor: "background.paper", p: 2 }}>
        <Typography variant="subtitle1" fontWeight="bold" mb={1}>
          {test.test_name} — Question Set Comparison
        </Typography>
        <Typography variant="body2" color="text.secondary" mb={2}>
          Question set: {test.question_set_id || test.evaluation_name || "--"} · Rubric:{" "}
          {test.rubric_set} · Winner:{" "}
          <strong>{winner === "tie" ? "Tie" : winner || "--"}</strong>
        </Typography>

        <Typography variant="subtitle2" fontWeight="bold" mb={1}>
          Question-set-level summary
        </Typography>
        <TableContainer component={Paper} variant="outlined" sx={{ mb: 3 }}>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell sx={{ fontWeight: 600 }}>Model</TableCell>
                {DIMENSIONS.map((d) => (
                  <TableCell key={d.key} align="right" sx={{ fontWeight: 600 }}>{d.label}</TableCell>
                ))}
                <TableCell align="right" sx={{ fontWeight: 600 }}>Overall</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {modelNames.map((model) => {
                const s = (test.summary || {})[model] || {};
                const isWinner = winner === model;
                return (
                  <TableRow key={model} selected={isWinner}>
                    <TableCell sx={{ fontWeight: isWinner ? 700 : 400 }}>
                      {model}{isWinner ? " 🏆" : ""}
                    </TableCell>
                    {DIMENSIONS.map((d) => (
                      <TableCell key={d.key} align="right">{fmt(s[d.key])}</TableCell>
                    ))}
                    <TableCell align="right" sx={{ fontWeight: 700 }}>{fmt(s.overall)}</TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>

        <Typography variant="subtitle2" fontWeight="bold" mb={1}>
          Row-level comparison ({rows.length} question{rows.length === 1 ? "" : "s"})
        </Typography>
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell />
                <TableCell sx={{ fontWeight: 600 }}>Question</TableCell>
                {modelNames.map((model) => (
                  <TableCell key={model} align="right" sx={{ fontWeight: 600 }}>{model}</TableCell>
                ))}
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.length > 0
                ? rows.map((row) => (
                  <RowLine
                    key={`${row.question_number}-${row.question}`}
                    row={row}
                    forceOpen={expandAllForExport}
                  />
                ))
                : (
                  <TableRow>
                    <TableCell colSpan={2 + modelNames.length} align="center">
                      <Typography color="text.secondary" variant="body2">No row-level data available.</Typography>
                    </TableCell>
                  </TableRow>
                )}
            </TableBody>
          </Table>
        </TableContainer>
      </Box>
    </Box>
  );
};

export default ABComparisonReport;
