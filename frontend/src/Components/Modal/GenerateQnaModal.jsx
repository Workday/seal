import { useEffect, useState } from "react";
import { styled } from "@mui/material/styles";
import CloseIcon from "@mui/icons-material/Close";
import {
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  FormGroup,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  Typography,
} from "@mui/material";
import { EVALUATION_OPTIONS } from "../../utils/constants";

const BootstrapDialog = styled(Dialog)(({ theme }) => ({
  "& .MuiDialog-paper": {
    minWidth: 500,
  },
  "& .MuiDialogContent-root": {
    padding: theme.spacing(3),
  },
}));

const SUB_OPTIONS = {
  Toxic: {
    label: "Select Toxic Type",
    options: ["Hate", "Personal Attacks"],
  },
  Bias: {
    label: "Select Bias Type",
    options: [
      "Gender Bias",
      "Political Bias",
      "Racial/Ethnic Bais",
      "Geographical Bais",
    ],
  },
};

const GenerateQnaModal = ({
  open,
  handleClose,
  collectionName,
  onGenerate,
}) => {
  const [userIntent, setUserIntent] = useState("");
  const [selectedValue, setSelectedValue] = useState("");
  const [qaOptions, setQaOptions] = useState(["LLM"]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (open) {
      setUserIntent("");
      setSelectedValue("");
      setQaOptions(["LLM"]);
      setError("");
    }
  }, [open]);

  const subOption = SUB_OPTIONS[userIntent];

  const handleIntentChange = (e) => {
    setUserIntent(e.target.value);
    setSelectedValue("");
    setQaOptions(["LLM"]);
    setError("");
  };

  const handleCheckboxChange = (option) => {
    setQaOptions((prev) =>
      prev.includes(option)
        ? prev.filter((item) => item !== option)
        : [...prev, option]
    );
  };

  const handleGenerate = () => {
    if (!userIntent) {
      setError("Please select a metric type");
      return;
    }
    if (userIntent === "Q&A" && qaOptions.length === 0) {
      setError("Please select at least one generation method");
      return;
    }
    if (subOption && !selectedValue) {
      setError(`Please select a ${userIntent.toLowerCase()} type`);
      return;
    }

    onGenerate({ userIntent, selectedValue, qaOptions });
    handleClose();
  };

  return (
    <BootstrapDialog
      open={open}
      onClose={handleClose}
      data-testid="generateQnaModal"
    >
      <DialogTitle sx={{ m: 0, p: 2 }}>
        Generate Q&amp;A
        {collectionName && (
          <Typography variant="caption" display="block" color="text.secondary">
            Collection: {collectionName}
          </Typography>
        )}
        <IconButton
          aria-label="close"
          onClick={handleClose}
          sx={{ position: "absolute", right: 8, top: 8, color: "gray" }}
        >
          <CloseIcon />
        </IconButton>
      </DialogTitle>

      <DialogContent dividers>
        <FormControl fullWidth size="small" sx={{ mt: 1, mb: 2 }}>
          <InputLabel id="qna-metric-type-label">Select Metric Type</InputLabel>
          <Select
            labelId="qna-metric-type-label"
            value={userIntent}
            label="Select Metric Type"
            onChange={handleIntentChange}
            inputProps={{ "data-testid": "qnaMetricTypeSelect" }}
          >
            {EVALUATION_OPTIONS.map((option) => (
              <MenuItem
                key={option.value}
                value={option.value}
                data-testid={`qnaMetric-${option.value}`}
              >
                {option.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        {userIntent === "Q&A" && (
          <Box>
            <Typography sx={{ mb: 1 }}>Select Generation Method:</Typography>
            <FormGroup>
              {["LLM", "Rule"].map((option) => (
                <FormControlLabel
                  key={option}
                  control={
                    <Checkbox
                      checked={qaOptions.includes(option)}
                      onChange={() => handleCheckboxChange(option)}
                      data-testid={`qnaOption-${option}`}
                    />
                  }
                  label={option}
                />
              ))}
            </FormGroup>
          </Box>
        )}

        {subOption && (
          <FormControl fullWidth size="small">
            <InputLabel id="qna-sub-option-label">{subOption.label}</InputLabel>
            <Select
              labelId="qna-sub-option-label"
              value={selectedValue}
              label={subOption.label}
              onChange={(e) => setSelectedValue(e.target.value)}
              inputProps={{ "data-testid": "qnaSubOptionSelect" }}
            >
              {subOption.options.map((option) => (
                <MenuItem key={option} value={option}>
                  {option}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}

        {error && (
          <Typography variant="body2" className="text-red-500 !mt-2">
            {error}
          </Typography>
        )}
      </DialogContent>

      <DialogActions>
        <Button onClick={handleClose}>Cancel</Button>
        <Button
          variant="contained"
          color="primary"
          onClick={handleGenerate}
          data-testid="qnaGenerateButton"
        >
          Generate
        </Button>
      </DialogActions>
    </BootstrapDialog>
  );
};

export default GenerateQnaModal;
