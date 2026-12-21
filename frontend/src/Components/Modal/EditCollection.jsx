import { useEffect, useState } from "react";
import { styled } from "@mui/material/styles";
import CloseIcon from "@mui/icons-material/Close";
import {
  DialogContent,
  DialogActions,
  DialogTitle,
  Dialog,
  Button,
  IconButton,
  Box,
  Typography,
  Checkbox,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Paper,
} from "@mui/material";
import { useDropzone } from "react-dropzone";
import upload from "../../assets/images/upload.png";
import { useDispatch } from "react-redux";
import {
  addCollections,
  editCollections,
  fetchCollections,
} from "../../Redux/Slice/DatastoreSlice";
import useToast from "../../utils/useToast";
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

const EditCollection = ({ open, handleClose, fileListData }) => {
  const dispatch = useDispatch();
  const showToast = useToast();

  const [fileList, setFileList] = useState([]);
  const [isChange, setIsChange] = useState(false);
  const [uploadFile, setUploadFile] = useState(false);
  const [notSelectedFiles, setNotSelectedFiles] = useState([]);

  useEffect(() => {
    setFileList([fileListData]);
  }, [fileListData, open]);

  const displayName = fileListData?.collection_id?.split(".")[0];

  const onDrop = async (acceptedFiles) => {
    if (acceptedFiles.length > 0) {
      const newFileNames = acceptedFiles.map((file) => file);

      const formData = new FormData();
      formData.append("collectionName", displayName);

      let newList = [];

      newFileNames.forEach((file) => {
        newList.push({ file_name: file?.name });
      });

      newFileNames.forEach((file) => {
        formData.append("files", file);
      });

      const res = await dispatch(addCollections(formData));
      if (res?.payload?.status === 200) {
        showToast("success", "File uploaded successfully");
      } else {
        showToast("error", "Failed to upload file");
      }
      setFileList((pre) => [...pre, ...newList]);
      setUploadFile(false);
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

  const toggleSelect = (file) => {
    setIsChange(true);
    if (!isChange) {
      setNotSelectedFiles(
        fileList
          .filter((f) => f.file_name === file.file_name)
          ?.map((item) => item?.file_name)
      );
    } else {
      setNotSelectedFiles((prevSelected) =>
        prevSelected.includes(file.file_name)
          ? prevSelected.filter((f) => f === file.file_name)
          : [...prevSelected, file.file_name]
      );
    }
  };

  const handleEditNewCollection = async (newFiles) => {
    const res = await dispatch(editCollections(newFiles));
    if (res?.payload?.status === 200) {
      dispatch(fetchCollections());
      showToast("success", "Updated Collection successfully.");
    } else {
      showToast("error", "Failed to Update collection.");
    }
    handleClose();
  };

  const handleEditClose = () => {
    setUploadFile(false);
    handleClose();
  };

  return (
    <div>
      <BootstrapDialog
        onClose={() => handleEditClose()}
        aria-labelledby="customized-dialog-title"
        open={open}
      >
        <DialogTitle sx={{ m: 0, p: 2 }} id="customized-dialog-title">
          Edit {displayName}
        </DialogTitle>
        <IconButton
          aria-label="close"
          onClick={() => handleEditClose()}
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
          data-testid="editCollectionModal"
        >
          <Typography variant="h5">Select Files</Typography>
          <Box sx={{ maxHeight: 400, overflowY: "auto", mt: 2 }}>
            {fileList.length > 0 ? (
              <Table className="!w-full relative">
                <TableHead>
                  <TableRow className="sticky top-0 bg-white z-10">
                    <TableCell
                      className="!text-lg !font-semibold"
                      sx={{ width: 50 }}
                      align="center"
                    >
                      Select
                    </TableCell>
                    <TableCell className="!text-lg !font-semibold">
                      File Name
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {fileList.map((file, index) => (
                    <TableRow
                      key={file?._id || file?.file_name}
                      onClick={() => toggleSelect(file)}
                      sx={{
                        backgroundColor:
                          index % 2 === 0 ? "#f9f9f9" : "#ffffff",
                        "&:hover": {
                          backgroundColor: "#f1f1f1",
                        },
                      }}
                    >
                      <TableCell align="center">
                        <Checkbox
                          onClick={(e) => e.stopPropagation()}
                          defaultChecked
                          onChange={() => toggleSelect(file)}
                          sx={{ padding: 0 }}
                        />
                      </TableCell>
                      <TableCell className="!text-base">
                        {file?.file_name}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <Typography sx={{ padding: 2, color: "gray" }}>
                No files found
              </Typography>
            )}
          </Box>
          {fileListData?.flag !== "bulk" && (
            <Button
              variant="outlined"
              className="!my-2 !mt-5"
              onClick={() => setUploadFile(true)}
              data-testid="addNewFile"
            >
              Add New File
            </Button>
          )}

          {uploadFile && (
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
          )}
        </DialogContent>
        <DialogActions>
          <Button
            variant="outlined"
            data-testid="saveCollection"
            onClick={() => {
              const payload = {
                collection_id: fileListData?.collection_id,
                file_list: notSelectedFiles,
              };

              handleEditNewCollection(payload);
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

export default EditCollection;

EditCollection.propTypes = {
  open: PropTypes.bool,
  handleClose: PropTypes.func,
  fileListData: PropTypes.object,
};
