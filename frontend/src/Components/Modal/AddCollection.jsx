import React, { useState } from "react";
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Paper,
  TextField,
  Typography,
} from "@mui/material";
import { Delete as DeleteIcon, Close as CloseIcon } from "@mui/icons-material";
import { styled } from "@mui/material/styles";
import { useDropzone } from "react-dropzone";
import upload from "../../assets/images/upload.png";
import PropTypes from "prop-types";

const BootstrapDialog = styled(Dialog)(({ theme }) => ({
  "& .MuiDialog-paper": {
    minWidth: 700,
  },
  "& .MuiDialogContent-root": {
    padding: theme.spacing(2),
  },
  "& .MuiDialogActions-root": {
    padding: theme.spacing(1),
  },
}));

const AddCollection = ({
  open,
  handleClose,
  handleAddFiles,
  collectionNames,
}) => {
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [fileError, setFileError] = useState(false);
  const [collectionName, setCollectionName] = useState("");

  const onDrop = (acceptedFiles) => {
    if (acceptedFiles.length > 0) {
      setSelectedFiles((prev) => [...prev, ...acceptedFiles]);
      setFileError(false);
    }
  };

  const { getRootProps, getInputProps } = useDropzone({
    onDrop,
    accept: {
      "text/plain": [".txt"],
      "application/pdf": [".pdf"],
      "application/msword": [".doc"],
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        [".docx"],
      "application/vnd.ms-powerpoint": [".ppt"],
      "application/vnd.openxmlformats-officedocument.presentationml.presentation":
        [".pptx"],
      "text/csv": [".csv"],
    },
    multiple: true,
  });

  const handleCollectionName = (e) => {
    const name = e.target.value;
    setCollectionName(name);
    if (collectionNames.includes(name.toLocaleLowerCase())) {
      setFileError("Collection Name already exists. Please try a new one.");
    } else {
      setFileError("");
    }
  };

  const handleDeleteFile = (file) => {
    const data = selectedFiles.filter((item) => item.name !== file.name);
    setSelectedFiles(data);
  };

  return (
    <div>
      <BootstrapDialog
        onClose={handleClose}
        aria-labelledby="customized-dialog-title"
        open={open}
      >
        <DialogTitle sx={{ m: 0, p: 2 }} id="customized-dialog-title">
          Add Collection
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
        <DialogContent
          dividers
          className="!p-10"
          data-testid="addCollectionModal"
        >
          <TextField
            label="Enter New Collection"
            size="small"
            fullWidth
            variant="outlined"
            value={collectionName}
            onChange={(e) => handleCollectionName(e)}
          />
          {fileError && (
            <Typography color="error" mt={1}>
              {fileError}
            </Typography>
          )}
          <Paper
            {...getRootProps()}
            sx={{
              p: 10,
              textAlign: "center",
              border: "2px dashed #ccc",
              mt: 2,
              boxShadow: "none",
              display: "flex",
              justifyContent: "center",
              flexDirection: "column",
              alignItems: "center",
            }}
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
              Limit 200MB per file • TXT, PDF, DOCX, CSV, PPT
            </Typography>
          </Paper>

          {selectedFiles.length > 0 && (
            <Box sx={{ py: 2 }}>
              <Typography sx={{ fontWeight: "bold" }}>
                File Selected :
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
                  />
                </Box>
              ))}
            </Box>
          )}
        </DialogContent>
        <DialogActions>
          <Button
            variant="outlined"
            onClick={() => {
              if (
                collectionNames.includes(collectionName.toLocaleLowerCase())
              ) {
                setFileError(
                  "Collection Name already exists. Please try a new one."
                );
                return;
              }
              if (!collectionName) {
                setFileError("Please enter collection name.");
                return;
              }

              if (selectedFiles.length === 0) {
                setFileError("Please select at least 1 file.");
                return;
              }

              const formData = new FormData();
              formData.append("collectionName", collectionName);

              selectedFiles.forEach((file) => {
                formData.append("files", file);
              });

              handleAddFiles(formData);
              setSelectedFiles([]);
              setCollectionName("");
              handleClose();
            }}
            className="!my-2.5 !me-3.5"
          >
            Save
          </Button>
        </DialogActions>
      </BootstrapDialog>
    </div>
  );
};

export default AddCollection;

AddCollection.propTypes = {
  open: PropTypes.bool,
  handleClose: PropTypes.func,
  handleAddFiles: PropTypes.func,
  collectionNames: PropTypes.array,
};
