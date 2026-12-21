import React from "react";
import { Box, Stepper, Step, StepLabel, StepButton } from "@mui/material";
import { useSelector } from "react-redux";
import { useNavigate } from "react-router-dom";

const STAGE_CONFIG = [
  { key: "data_upload", label: "Upload Data", path: "/" },
  { key: "qna_generation", label: "Generate Q&A", path: "/" },
  { key: "ground_truth_review", label: "Review & Quality", path: "/ground-truth" },
  { key: "evaluation", label: "Evaluate", path: "/evaluation" },
  { key: "monitoring", label: "Monitor", path: "/monitoring" },
  { key: "report", label: "Report", path: "/reports" },
];

const PipelineStepper = () => {
  const navigate = useNavigate();
  const { pipelineStage, completedStages, activeCollectionId } = useSelector(
    (state) => state.workflow
  );

  if (!activeCollectionId) return null;

  const activeStep = STAGE_CONFIG.findIndex((s) => s.key === pipelineStage);

  const handleStep = (index) => {
    const stage = STAGE_CONFIG[index];
    if (stage) {
      navigate(stage.path);
    }
  };

  return (
    <Box
      sx={{
        px: 3,
        py: 1.5,
        backgroundColor: "#f8fafc",
        borderBottom: "1px solid #e2e8f0",
      }}
    >
      <Stepper activeStep={activeStep} alternativeLabel nonLinear>
        {STAGE_CONFIG.map((stage, index) => {
          const completed = completedStages.includes(stage.key);
          return (
            <Step key={stage.key} completed={completed}>
              <StepButton onClick={() => handleStep(index)}>
                <StepLabel
                  sx={{
                    "& .MuiStepLabel-label": {
                      fontSize: "0.75rem",
                      fontWeight: pipelineStage === stage.key ? 700 : 400,
                    },
                  }}
                >
                  {stage.label}
                </StepLabel>
              </StepButton>
            </Step>
          );
        })}
      </Stepper>
    </Box>
  );
};

export default PipelineStepper;
