import { useState } from "react";
import { Delete as DeleteIcon, Close as CloseIcon } from "@mui/icons-material";
import {
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  TextField,
  Typography,
} from "@mui/material";
import { styled } from "@mui/material/styles";
import { useDropzone } from "react-dropzone";
import { useDispatch, useSelector } from "react-redux";
import Swal from "sweetalert2";
import upload from "../../assets/images/upload.png";
import {
  addBulkCollection,
  fetchCollections,
  readBulkUpload,
} from "../../Redux/Slice/DatastoreSlice";
import { BULK_EVALUATION_OPTIONS } from "../../utils/constants";
import PropTypes from "prop-types";

const BootstrapDialog = styled(Dialog)(({ theme }) => ({
  "& .MuiDialog-paper": {
    minWidth: 700,
    [theme.breakpoints.down("sm")]: {
      minWidth: 400,
    },
  },
  "& .MuiDialogContent-root": {
    padding: theme.spacing(2),
  },
  "& .MuiDialogActions-root": {
    padding: theme.spacing(1),
  },
}));

const BulkUpload = ({
  open,
  collectionNames,
  handleClose,
  inline = false,
  onUploaded,
}) => {
  const dispatch = useDispatch();
  const collectionList = useSelector((state) => state.collection?.list || []);
  const [collectionError, setCollectionError] = useState("");
  const [collectionName, setCollectionName] = useState("");
  const [uploadFileerr, setUploadFileerr] = useState(false);
  const [userIntent, setUserIntent] = useState("");
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [uploading, setUploading] = useState(false);

  const effectiveCollectionNames =
    collectionNames ||
    collectionList.map((c) => c?.collection_id?.toLowerCase?.() || "");

  const resetForm = () => {
    setCollectionName("");
    setUserIntent("");
    setSelectedFiles([]);
    setCollectionError("");
    setUploadFileerr(false);
  };

  const onDrop = async (acceptedFiles) => {
    setSelectedFiles(acceptedFiles);
    if (acceptedFiles.length > 0) {
      setUploadFileerr(false);
    } else {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "warning",
        title: "Please upload only CSV files...",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    }
  };

  const handleUpload = async () => {
    if (uploading) return;
    if (!collectionName) {
      setCollectionError("Please enter collection name");
      return;
    }
    if (effectiveCollectionNames.includes(collectionName.toLocaleLowerCase())) {
      setCollectionError(
        "Collection Name already exists. Please try a new one."
      );
      return;
    }
    if (selectedFiles.length === 0) {
      setUploadFileerr(true);
      return;
    }
    if (userIntent === "") {
      setCollectionError("Select Evaluation");
      return;
    }

    const formData = new FormData();
    formData.append("collectionName", collectionName);
    formData.append("eval_collection", userIntent);
    selectedFiles.forEach((file) => {
      formData.append("files", file);
    });

    setUploading(true);
    try {
      const res = await dispatch(addBulkCollection(formData));

      if (res?.payload?.status === 200) {
        const ingest = await dispatch(
          readBulkUpload({ collection_id: collectionName })
        );
        if (ingest?.payload?.result_state !== "SUCCESS") {
          Swal.fire({
            icon: "error",
            title: "CSV ingest failed",
            text:
              ingest?.payload?.message ||
              ingest?.error?.message ||
              "Could not parse Q&A rows from the uploaded CSV.",
          });
          return;
        }
        dispatch(fetchCollections());
        resetForm();
        if (onUploaded) onUploaded();
        if (!inline && handleClose) handleClose();
      }
    } finally {
      setUploading(false);
    }
  };

  const { getRootProps, getInputProps, acceptedFiles } = useDropzone({
    onDrop,
    accept: {
      "text/csv": [".csv"],
    },
    multiple: false,
    disabled: selectedFiles.length >= 1,
  });

  const handleBulkUploadName = (e) => {
    const name = e.target.value;
    setCollectionName(name);

    if (effectiveCollectionNames.includes(name.toLocaleLowerCase())) {
      setCollectionError(
        "Collection Name already exists. Please try a new one."
      );
    } else {
      setCollectionError("");
    }
  };

  const handleDeleteFile = (file) => {
    const data = acceptedFiles.filter((item) => item.name !== file.name);
    setSelectedFiles(data);
  };

  const formBody = (
    <>
      {collectionError && (
        <Typography variant="body2" className="text-red-500 !my-1">
          {collectionError}
        </Typography>
      )}
      <Box
        sx={{
          display: { xs: "grid", sm: "flex" },
          justifyContent: "space-between",
          gap: 2,
        }}
      >
        <TextField
          label="Enter New Collection"
          size="small"
          fullWidth
          variant="outlined"
          value={collectionName}
          inputProps={{ "data-testid": "bulkCollectionName" }}
          onChange={(e) => {
            handleBulkUploadName(e);
          }}
          sx={{ width: { xs: "100%", sm: "60%" }, my: { xs: 0, sm: 2 } }}
        />
        <FormControl
          size="small"
          sx={{ width: { xs: "100%", sm: "60%" }, my: { xs: 0, sm: 2 } }}
        >
          <InputLabel id="user-evaluation-label">Select Evaluation</InputLabel>
          <Select
            labelId="user-evaluation-label"
            value={userIntent}
            className="!min-w-3xs !me-2"
            label="Select Evaluation"
            inputProps={{ "data-testid": "bulkEvalSelect" }}
            onChange={(e) => {
              setUserIntent(e.target.value);
              setCollectionError("");
            }}
          >
            {BULK_EVALUATION_OPTIONS.map((evalOption) => (
              <MenuItem
                key={evalOption.value}
                data-testid="menutest"
                value={evalOption.value}
              >
                {evalOption.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      </Box>
      {selectedFiles.length === 0 && (
        <Paper
          {...getRootProps()}
          sx={{
            p: 10,
            textAlign: "center",
            border: "2px dashed #ccc",
            mt: 2,
            display: "flex",
            justifyContent: "center",
            flexDirection: "column",
            alignItems: "center",
            boxShadow: "none",
            opacity: acceptedFiles.length > 0 ? 0.6 : 1,
            cursor: acceptedFiles.length > 0 ? "not-allowed" : "auto",
          }}
          data-testid="bulkDropzone"
        >
          <input {...getInputProps()} />
          <img
            src={upload}
            alt="cloud"
            width="95px"
            height="70px"
            style={{ marginBottom: "29px" }}
          />
          <Typography>Drag and drop file here</Typography>
          <Typography variant="caption">
            Limit 200MB per file • Upload only CSV files
          </Typography>
          {uploadFileerr && (
            <Typography variant="body2" className="text-red-500 !my-1">
              Please upload csv file
            </Typography>
          )}
        </Paper>
      )}
      {selectedFiles.length > 0 && (
        <Box sx={{ py: 2 }}>
          <Typography sx={{ fontWeight: "bold" }} component="div">
            File Selected:
          </Typography>
          {selectedFiles.map((file) => (
            <Box
              key={file.path || file.name}
              sx={{
                py: 1,
                display: "flex",
                justifyContent: "space-between",
              }}
            >
              <Typography>{file.name}</Typography>
              <DeleteIcon
                data-testid="deleteCollection"
                className="!text-red-500 text-2xl mx-2"
                onClick={() => handleDeleteFile(file)}
                sx={{ cursor: "pointer" }}
              />
            </Box>
          ))}
        </Box>
      )}
    </>
  );

  if (inline) {
    return (
      <Box
        sx={{ maxWidth: 800, mx: "auto", mt: 2, p: 2 }}
        data-testid="bulkUploadInline"
      >
        <Typography variant="h6" sx={{ mb: 2 }}>
          Bulk Q&A Upload
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Upload a pre-built question &amp; answer CSV for a new collection — no
          document indexing required.
        </Typography>
        {formBody}
        <Box sx={{ mt: 2, display: "flex", justifyContent: "flex-end" }}>
          <Button
            variant="contained"
            disabled={uploading}
            startIcon={
              uploading ? <CircularProgress size={16} color="inherit" /> : null
            }
            onClick={() => {
              if (uploading || collectionError) return;
              handleUpload();
            }}
            data-testid="bulkUploadSubmit"
          >
            {uploading ? "Uploading..." : "Upload"}
          </Button>
        </Box>
      </Box>
    );
  }

  return (
    <BootstrapDialog
      onClose={handleClose}
      aria-labelledby="customized-dialog-title"
      open={open}
    >
      <DialogTitle sx={{ m: 0, p: 2 }} id="customized-dialog-title">
        Bulk Upload
      </DialogTitle>
      <IconButton
        aria-label="close"
        onClick={handleClose}
        sx={(theme) => ({
          position: "absolute",
          right: 8,
          top: 8,
          color: theme.palette.grey[500],
        })}
      >
        <CloseIcon />
      </IconButton>
      <DialogContent dividers>{formBody}</DialogContent>
      <DialogActions>
        <Button
          variant="outlined"
          disabled={uploading}
          onClick={() => {
            if (uploading || collectionError) return;
            handleUpload();
          }}
        >
          {uploading ? "Uploading..." : "Upload"}
        </Button>
      </DialogActions>
    </BootstrapDialog>
  );
};

export default BulkUpload;

BulkUpload.propTypes = {
  open: PropTypes.bool,
  collectionNames: PropTypes.any,
  handleClose: PropTypes.func,
  inline: PropTypes.bool,
  onUploaded: PropTypes.func,
};
