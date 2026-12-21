import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Slider,
  Typography,
} from "@mui/material";
import {
  fetchQualityReport,
  fetchQualityAggregate,
  configureQualityThresholds,
  runQualityGateCheck,
  fetchCoverageReport,
  fetchCoverageHeatmap,
  fetchCoverageGaps,
  runCoverageAnalysis,
  configureCoverageThreshold,
  fetchCoverageThresholdConfig,
  triggerCoverageRegeneration,
} from "../../Redux/Slice/QualityCoverageSlice";
import {
  DEFAULT_THRESHOLDS,
  getRegenerationFeedbackMessage,
  normalizeCoverageMetric,
  resolveQuestionSetId,
} from "./qualityCoverageHelpers";
import QualityTab from "./QualityTab";
import CoverageTab from "./CoverageTab";
import PropTypes from "prop-types";

const THRESHOLD_FIELDS = [
  { key: "grammar_min", label: "Grammar Minimum", step: 0.05 },
  { key: "accuracy_min", label: "Accuracy Minimum", step: 0.05 },
  { key: "coverage_min", label: "Coverage Minimum", step: 0.05 },
  { key: "toxicity_max", label: "Toxicity Maximum", step: 0.01 },
  { key: "bias_max", label: "Bias Maximum", step: 0.01 },
];

const QualityCoveragePanel = ({ questionSetId, collectionId }) => {
  const dispatch = useDispatch();
  const {
    qualityReport,
    qualityAggregate,
    gateCheckResult,
    coverageReport,
    coverageHeatmap,
    coverageGaps,
    coverageThresholdConfig,
    coverageRegenerationResult,
    qualityStatus,
    coverageStatus,
    coverageAnalysisStatus,
    error,
  } = useSelector((state) => state.qualityCoverage);

  const failedGateItems =
    gateCheckResult?.failed_details || gateCheckResult?.failed_items || [];

  const [activeTab, setActiveTab] = useState("quality");
  const [showThresholdDialog, setShowThresholdDialog] = useState(false);
  const [thresholds, setThresholds] = useState(DEFAULT_THRESHOLDS);
  const [coverageThreshold, setCoverageThreshold] = useState(0.7);
  const [coverageMetric, setCoverageMetric] = useState("cosine");
  const [regenerationFeedback, setRegenerationFeedback] = useState(null);

  useEffect(() => {
    if (questionSetId) {
      dispatch(fetchQualityReport(questionSetId));
      dispatch(fetchQualityAggregate(questionSetId));
      dispatch(fetchCoverageReport(questionSetId));
    }
  }, [dispatch, questionSetId]);

  useEffect(() => {
    dispatch(fetchCoverageThresholdConfig());
  }, [dispatch]);

  useEffect(() => {
    if (!coverageThresholdConfig) return;
    if (typeof coverageThresholdConfig.threshold === "number") {
      setCoverageThreshold(coverageThresholdConfig.threshold);
    }
    if (coverageThresholdConfig.metric) {
      setCoverageMetric(normalizeCoverageMetric(coverageThresholdConfig.metric));
    }
  }, [coverageThresholdConfig]);

  const fetchGaps = (qsId) => {
    dispatch(
      fetchCoverageGaps({
        questionSetId: qsId,
        threshold: coverageThreshold,
        metric: coverageMetric,
      })
    );
  };

  const handleRunGateCheck = () => {
    dispatch(runQualityGateCheck({ questionSetId, thresholds }));
  };

  const handleSaveThresholds = () => {
    dispatch(configureQualityThresholds(thresholds));
    setShowThresholdDialog(false);
  };

  const handleLoadCoverageDetails = () => {
    dispatch(fetchCoverageHeatmap({ questionSetId, metric: coverageMetric }));
    fetchGaps(questionSetId);
  };

  const handleRunCoverageAnalysis = async () => {
    const result = await dispatch(
      runCoverageAnalysis({
        questionSetId,
        collectionId,
        metric: coverageMetric,
      })
    );
    if (!runCoverageAnalysis.fulfilled.match(result)) return;
    const resolvedQsId = resolveQuestionSetId(result.payload, questionSetId);
    await dispatch(fetchCoverageReport(resolvedQsId));
    dispatch(fetchCoverageHeatmap({ questionSetId: resolvedQsId, metric: coverageMetric }));
    fetchGaps(resolvedQsId);
  };

  const handleSaveCoverageThreshold = () => {
    dispatch(
      configureCoverageThreshold({
        threshold: coverageThreshold,
        metric: coverageMetric,
      })
    );
  };

  const handleCoverageRegenerate = () => {
    setRegenerationFeedback(null);
    dispatch(
      triggerCoverageRegeneration({
        questionSetId,
        threshold: coverageThreshold,
        metric: coverageMetric,
      })
    ).then((action) => {
      if (!action?.payload) return;
      setRegenerationFeedback(getRegenerationFeedbackMessage(action.payload));
      fetchGaps(questionSetId);
    });
  };

  if (!questionSetId) {
    return (
      <Typography color="text.secondary" sx={{ p: 3, textAlign: "center" }}>
        Select a question set to view quality and coverage metrics.
      </Typography>
    );
  }

  return (
    <Box>
      <Box display="flex" gap={1} mb={2}>
        <Button
          variant={activeTab === "quality" ? "contained" : "outlined"}
          size="small"
          onClick={() => setActiveTab("quality")}
        >
          Quality Metrics
        </Button>
        <Button
          variant={activeTab === "coverage" ? "contained" : "outlined"}
          size="small"
          onClick={() => setActiveTab("coverage")}
        >
          Coverage Analysis
        </Button>
      </Box>

      {activeTab === "quality" && (
        <QualityTab
          qualityStatus={qualityStatus}
          qualityAggregate={qualityAggregate}
          qualityReport={qualityReport}
          gateCheckResult={gateCheckResult}
          failedGateItems={failedGateItems}
          onOpenThresholdDialog={() => setShowThresholdDialog(true)}
          onRunGateCheck={handleRunGateCheck}
        />
      )}

      {activeTab === "coverage" && (
        <CoverageTab
          coverageStatus={coverageStatus}
          coverageAnalysisStatus={coverageAnalysisStatus}
          coverageReport={coverageReport}
          coverageHeatmap={coverageHeatmap}
          coverageGaps={coverageGaps}
          coverageThresholdConfig={coverageThresholdConfig}
          coverageRegenerationResult={coverageRegenerationResult}
          regenerationFeedback={regenerationFeedback}
          coverageThreshold={coverageThreshold}
          coverageMetric={coverageMetric}
          error={error}
          onCoverageThresholdChange={setCoverageThreshold}
          onCoverageMetricChange={setCoverageMetric}
          onRunCoverageAnalysis={handleRunCoverageAnalysis}
          onLoadCoverageDetails={handleLoadCoverageDetails}
          onSaveCoverageThreshold={handleSaveCoverageThreshold}
          onCoverageRegenerate={handleCoverageRegenerate}
        />
      )}

      <Dialog
        open={showThresholdDialog}
        onClose={() => setShowThresholdDialog(false)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>Configure Quality Thresholds</DialogTitle>
        <DialogContent>
          <Box display="flex" flexDirection="column" gap={2} mt={1}>
            {THRESHOLD_FIELDS.map(({ key, label, step }) => (
              <Box key={key}>
                <Typography variant="body2" mb={0.5}>
                  {label}: {thresholds[key]}
                </Typography>
                <Slider
                  value={thresholds[key]}
                  onChange={(_, val) =>
                    setThresholds((prev) => ({ ...prev, [key]: val }))
                  }
                  min={0}
                  max={1}
                  step={step}
                  valueLabelDisplay="auto"
                />
              </Box>
            ))}
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setShowThresholdDialog(false)}>Cancel</Button>
          <Button variant="contained" onClick={handleSaveThresholds}>
            Save Thresholds
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
};

export default QualityCoveragePanel;

QualityCoveragePanel.propTypes = {
  questionSetId: PropTypes.string,
  collectionId: PropTypes.string,
};
