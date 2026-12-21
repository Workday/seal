import { Delete as DeleteIcon } from "@mui/icons-material";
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
  IconButton,
  InputLabel,
  MenuItem,
  Paper,
  Select,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
} from "@mui/material";
import Swal from "sweetalert2";
import { styled } from "@mui/material/styles";
import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import {
  addEvaluationSuite,
  fetchEvalutionSuiteList,
  updateEvaluationListSuite,
} from "../../Redux/Slice/EvalStudioSlice";
import { getConnectionLabel } from "../../utils/constants";

const BootstrapDialog = styled(Dialog)(({ theme }) => ({
  "& .MuiDialog-paper": {
    minWidth: 900,
  },
  "& .MuiDialogContent-root": {
    padding: theme.spacing(2),
  },
  "& .MuiDialogActions-root": {
    padding: theme.spacing(1),
  },
}));

const EditSuite = ({ open, handleClose, selectedRow }) => {
  const dispatch = useDispatch();
  const [evaluationName, setEvaluationName] = useState([]);
  const [suiteWiseEvalutionList, setSuiteWiseEvalutionList] = useState([]);
  const [getsuitebyEval, setgetsuitebyEval] = useState([]);
  const [removedEvaluations, setRemovedEvaluations] = useState([]);
  const [addEvaluations, setAddEvaluations] = useState([]);

  const { evaluations } = useSelector((state) => state.evaluation);

  useEffect(() => {
    const defaultSelected = selectedRow?.data || [];
    setgetsuitebyEval(defaultSelected);
    const selectedNames = defaultSelected.map((item) => item.evaluation_name);

    setEvaluationName(selectedNames);

    const initialList = defaultSelected.map((item) => ({
      _id: item?._id,
      evaluation_name: item?.evaluation_name,
      creation_date: item?.creation_date,
      connection: item?.connection || item?.target_system,
      question_set_id: item?.question_set_id,
      user_name: item?.user_name,
      metrics_type: item?.metrics_type,
    }));

    
    setSuiteWiseEvalutionList(initialList);
  }, [selectedRow, open]);

  const handleDropdownChange = (e) => {
    const selectedValues = e.target.value;
    setEvaluationName(selectedValues);

    const selectedEvaluationObjects = evaluations.filter((item) =>
      selectedValues.includes(item.evaluation_name)
    );
    setAddEvaluations(selectedEvaluationObjects);

    setSuiteWiseEvalutionList(selectedEvaluationObjects);
  };

  const handleEditSuite = async () => {
    const payload = {
      suite_id: selectedRow?._id,
      data: addEvaluations,
    };
    const res = await dispatch(addEvaluationSuite(payload));

    if (res?.payload?.status === 200) {
      const rmvEval = removedEvaluations.map((item) => item._id);
      const payload = {
        suite_id: selectedRow?._id,
        evaluation_id: rmvEval,
      };
      const response = await dispatch(updateEvaluationListSuite(payload));
      if (response?.payload?.status === 200) {
        dispatch(fetchEvalutionSuiteList());
        Swal.fire({
          toast: true,
          position: "top-end",
          icon: "success",
          title: res?.payload?.data?.status || " Update Suite successfully",
          showConfirmButton: false,
          timer: 3000,
          timerProgressBar: true,
        });
      } else {
        Swal.fire({
          toast: true,
          position: "top-end",
          icon: "error",
          title: "Failed to Update Suite",
          showConfirmButton: false,
          timer: 3000,
          timerProgressBar: true,
        });
      }
      handleClose();
    }
  };


  const handleRemoveEvalution = (evalItem) => {
    setRemovedEvaluations((prev) => [...prev, evalItem]);
  
    const filteredList = suiteWiseEvalutionList.filter(
      (item) => item._id !== evalItem._id
    );
    setSuiteWiseEvalutionList(filteredList);
  
    const updatedEvalNames = evaluationName.filter(
      (name) => name !== evalItem.evaluation_name
    );
    setEvaluationName(updatedEvalNames);
  
    const updatedAddEvaluations = addEvaluations.filter(
      (item) => item._id !== evalItem._id
    );
    setAddEvaluations(updatedAddEvaluations);
  };
  
  const merged = [...evaluations, ...getsuitebyEval];

  const uniqueEvalutionSorted = [
    ...new Map(merged.map((item) => [item._id, item])).values(),
  ];

  return (
    <div>
      <BootstrapDialog
        onClose={handleClose}
        aria-labelledby="customized-dialog-title"
        open={open}
      >
        <DialogTitle sx={{ m: 0, p: 2 }} id="customized-dialog-title">
          Edit {selectedRow?.suite_name}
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
        <DialogContent dividers className="!p-10">
          <FormControl size="small" sx={{ width: "100%", mb: 4 }}>
            <InputLabel id="user-intent-label">Select Evaluation</InputLabel>
            <Select
              labelId="user-intent-label"
              multiple
              value={evaluationName}
              onChange={handleDropdownChange}
              renderValue={(selected) => selected.join(", ")}
              label="Select Evaluation"
            >
              {uniqueEvalutionSorted?.map((item, i) => (
                <MenuItem
                key={item.evaluation_name}
                value={item.evaluation_name}
                >
                  <Checkbox
                    checked={evaluationName.includes(item.evaluation_name)}
                    />
                  {item.evaluation_name}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Box className="text-center mt-5 flex justify-center">
            <TableContainer component={Paper}>
              <Table sx={{ minWidth: 650 }} aria-label="evaluation table">
                <TableHead>
                  <TableRow>
                    <TableCell className="!font-bold !text-lg">
                      Evaluation Name
                    </TableCell>
                    <TableCell className="!font-bold !text-lg">Date</TableCell>
                    <TableCell className="!font-bold !text-lg">
                      Connection
                    </TableCell>
                    <TableCell className="!font-bold !text-lg">
                      Question Set Name
                    </TableCell>
                    <TableCell colSpan={2} className="!font-bold !text-lg">
                      Action
                    </TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {suiteWiseEvalutionList.map((evalItem, index) => (
                    <TableRow
                      key={evalItem._id || evalItem.evaluation_name}
                      sx={{
                        backgroundColor:
                          index % 2 === 0 ? "rgba(245, 245, 245, 1)" : "white",
                      }}
                    >
                      <TableCell>{evalItem.evaluation_name}</TableCell>
                      <TableCell>{evalItem.creation_date}</TableCell>
                      <TableCell>{getConnectionLabel(evalItem.connection || evalItem.target_system || "")}</TableCell>
                      <TableCell>{evalItem.question_set_id}</TableCell>
                      <TableCell>
                        <Button variant="contained">Run</Button>
                      </TableCell>
                      <TableCell>
                        <IconButton
                          onClick={() => handleRemoveEvalution(evalItem)}
                        >
                          <DeleteIcon className="!text-red-500 text-2xl" />
                        </IconButton>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          </Box>
        </DialogContent>
        <DialogActions>
          <Button
            variant="outlined"
            onClick={() => handleEditSuite()}
            className="!my-2.5 !me-3.5"
          >
            Save
          </Button>
        </DialogActions>
      </BootstrapDialog>
    </div>
  );
};

export default EditSuite;
