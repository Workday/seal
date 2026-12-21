import { HotTable } from "@handsontable/react";
import AddIcon from "@mui/icons-material/Add";
import CheckBoxIcon from "@mui/icons-material/CheckBox";
import CheckBoxOutlineBlankIcon from "@mui/icons-material/CheckBoxOutlineBlank";
import ThumbDownIcon from "@mui/icons-material/ThumbDown";
import ThumbUpIcon from "@mui/icons-material/ThumbUp";
import { Box, Button, Chip, TextField, Tooltip } from "@mui/material";
import Handsontable from "handsontable";
import { useEffect, useRef, useState } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import CommonModel from "../Modal/CommonModel";
import { useDispatch } from "react-redux";
import {
  fetchExcelSheetData,
  fetchFinalizeData,
} from "../../Redux/Slice/ExcelsheetSlice";
import useToast from "../../utils/useToast";
import PropTypes from "prop-types";

// Merge edited Handsontable rows into the pending-changes list
// (replace an existing entry for the row, else append).
function mergeChangedRows(prev, changes, hot, headers) {
  const updated = [...prev];
  const existingRowIndices = new Set(prev.map((r) => r.rowIndex));

  changes.forEach(([row]) => {
    const rowData = hot.getDataAtRow(row);
    const rowObject = headers.reduce((obj, key, i) => {
      obj[key] = rowData[i];
      return obj;
    }, {});

    if (existingRowIndices.has(row)) {
      // Update existing row
      const idx = updated.findIndex((r) => r.rowIndex === row);
      if (idx !== -1) updated[idx] = { rowIndex: row, rowData: rowObject };
    } else {
      // Add new changed row
      updated.push({ rowIndex: row, rowData: rowObject });
    }
  });

  return updated;
}

// Write pasted cells into the grid in place, starting at (rowStart, colStart).
// Column 0 is the checkbox column, hence the +1 offset.
function pasteIntoGrid(grid, pastedRows, rowStart, colStart) {
  pastedRows.forEach((rowData, rowIndex) => {
    rowData.forEach((cellData, colIndex) => {
      const targetRow = rowStart + rowIndex;
      const targetCol = colStart + colIndex + 1;

      // Prevent pasting outside the table bounds
      if (targetRow < grid.length && targetCol < grid[0].length) {
        grid[targetRow][targetCol] = cellData;
      }
    });
  });
}

const ExcelSheet = ({ tabIndex, data, collection_id }) => {
  const hotRef = useRef(null);
  const showToast = useToast();
  const disptch = useDispatch();

  const [openThumbsDownModel, setOpenThumbsDownModel] = useState(false);
  const [curruntSelectedRange, setCurruntSelectedRange] = useState({});
  const [getCellComments, setGetCellComments] = useState([]);
  const [tableData, setTableData] = useState(data);
  const [changedRows, setChangedRows] = useState([]);

  useEffect(() => {
    setTableData(data);
  }, [data]);

  const thumbsDownIcon = renderToStaticMarkup(
    <ThumbDownIcon style={{ fontSize: "12px" }} />
  );
  const thumbsUpIcon = renderToStaticMarkup(
    <ThumbUpIcon style={{ fontSize: "12px" }} />
  );

  const addNewRow = () => {
    const newIndex = tableData.length;
    const newRow = [newIndex, false, "", "", "", ""];
    setTableData([...tableData, newRow]);
  };

  const renderThumbsIcon = (value, isThumbsUp, isThumbsDown) => {
    const span = document.createElement("span");
    span.style.display = "flex";
    span.style.alignItems = "center";
    span.style.justifyContent = "space-between";
    let thumbIcon = "";
    if (isThumbsUp) {
      thumbIcon = thumbsUpIcon;
    } else if (isThumbsDown) {
      thumbIcon = thumbsDownIcon;
    }
    span.innerHTML = `${value || ""} ${thumbIcon}`;
    return span;
  };
  const thumbsUpRenderer = (
    instance,
    td,
    row,
    col,
    prop,
    value,
    cellProperties
  ) => {
    Handsontable.renderers.TextRenderer.apply(this, [
      instance,
      td,
      row,
      col,
      prop,
      value,
      cellProperties,
    ]);

    const cellMeta = instance.getCellMeta(row, col);
    td.innerHTML = "";

    // Find the actual row in tableData (since we sliced header before passing to HotTable)
    const actualRow = row + 1;
    const feedbackValue = tableData[actualRow]?.[7]; // column index 7 = "feedback"

    const shouldShowThumbsUp = col === 2 && feedbackValue === 1;
    const shouldShowThumbsDown = col === 2 && feedbackValue === -1;

    td.appendChild(
      renderThumbsIcon(
        value,
        shouldShowThumbsUp ? shouldShowThumbsUp : cellMeta.comment?.isThumbsUp,
        shouldShowThumbsDown
          ? shouldShowThumbsDown
          : cellMeta.comment?.isThumbsDown
      )
    );
  };

  const handleThumbsToggle = (type, comment, row, col, hotInstance) => {
    const updated = [...getCellComments];
    const index = updated.findIndex((c) => c.row === row && c.col === col);

    const currentComment = updated[index]?.comment || {};
    const updatedComment = {
      row,
      col,
      comment: {
        ...currentComment,
        isThumbsUp: type === "isThumbsUp" ? !currentComment.isThumbsUp : false,
        isThumbsDown:
          type === "isThumbsDown" ? !currentComment.isThumbsDown : false,
        value: type === "isThumbsDown" ? comment : undefined,
      },
    };

    if (index !== -1) {
      updated[index] = updatedComment;
    } else {
      updated.push(updatedComment);
    }
    setGetCellComments(updated);

    hotInstance.setCellMeta(row, col, "comment", updatedComment.comment);
    hotInstance.render();
    if (type === "isThumbsDown") setOpenThumbsDownModel(false);
  };

  const handleBulkThumbsDownWithComment = (hotInstance, comment) => {
    const updatedComments = [...getCellComments];
    const updatedTableData = [...tableData];

    tableData.forEach((row, i) => {
      if (i === 0) return;
      if (row[1] === true) {
        const hotRowIndex = i - 1;
        const colIndexToUpdate = 2;

        const existing = updatedComments.find(
          (c) => c.row === hotRowIndex && c.col === colIndexToUpdate
        );

        const updatedComment = {
          row: hotRowIndex,
          col: colIndexToUpdate,
          comment: {
            ...(existing?.comment || {}),
            isThumbsUp: false,
            isThumbsDown: true,
            value: comment,
          },
        };

        if (existing) {
          const index = updatedComments.findIndex(
            (c) => c.row === hotRowIndex && c.col === colIndexToUpdate
          );
          updatedComments[index] = updatedComment;
        } else {
          updatedComments.push(updatedComment);
        }

        hotInstance.setCellMeta(
          hotRowIndex,
          colIndexToUpdate,
          "comment",
          updatedComment.comment
        );

        updatedTableData[i][1] = false;
      }
    });

    setTableData(updatedTableData);
    setGetCellComments(updatedComments);
    hotInstance.render();
    setOpenThumbsDownModel(false);
  };

  const getSelectedCount = () => {
    let selected = 0;
    let total = 0;
    tableData.forEach((row, i) => {
      if (i === 0) return;
      total++;
      if (row[1] === true) selected++;
    });
    return { selected, total };
  };

  const handleSelectAll = () => {
    const hotInstance = hotRef.current?.hotInstance;
    if (!hotInstance) return;
    const { selected, total } = getSelectedCount();
    const shouldSelect = selected < total;
    const updated = tableData.map((row, i) => {
      if (i === 0) return row;
      const copy = [...row];
      copy[1] = shouldSelect;
      return copy;
    });
    setTableData(updated);
    hotInstance.render();
  };

  const handleBulkThumbsUp = () => {
    const hotInstance = hotRef.current.hotInstance;
    const updatedComments = [...getCellComments];
    const updatedTableData = [...tableData];

    tableData.forEach((row, i) => {
      if (i === 0) return;
      if (row[1] === true) {
        const hotRowIndex = i - 1;
        const colIndexToUpdate = 2;

        const updatedComment = {
          row: hotRowIndex,
          col: colIndexToUpdate,
          comment: {
            isThumbsUp: true,
            isThumbsDown: false,
            value: undefined,
          },
        };

        const index = updatedComments.findIndex(
          (c) => c.row === hotRowIndex && c.col === colIndexToUpdate
        );
        if (index !== -1) {
          updatedComments[index] = updatedComment;
        } else {
          updatedComments.push(updatedComment);
        }

        hotInstance.setCellMeta(
          hotRowIndex,
          colIndexToUpdate,
          "comment",
          updatedComment.comment
        );

        // Uncheck the checkbox
        updatedTableData[i][1] = false;
      }
    });

    setTableData(updatedTableData);
    setGetCellComments(updatedComments);
    hotInstance.render();
  };

  const generateFeedbackJSON = () => {
    const result = [];
    const changedRowIndices = new Set(changedRows.map((r) => r.rowIndex));
    const feedbackRowIndices = new Set(getCellComments.map((c) => c.row));

    tableData.forEach((row, i) => {
      if (i === 0) return;

      const hotRowIndex = i - 1;

      const isSelected = row[1] === true;
      const isChanged = changedRowIndices.has(hotRowIndex);
      const hasFeedback = feedbackRowIndices.has(hotRowIndex);

      if (!isSelected && !isChanged && !hasFeedback) return;

      const commentMeta = getCellComments.find(
        (c) => c.row === hotRowIndex && c.col === 2
      )?.comment;

      let feedback = 0;
      let commentText = "";

      if (commentMeta?.isThumbsUp) {
        feedback = 1;
      } else if (commentMeta?.isThumbsDown) {
        feedback = -1;
      }

      if (commentMeta?.value) {
        commentText = commentMeta.value;
      }

      result.push({
        _id: row[8],
        updates: {
          feedback: feedback,
          question: row[2],
          groundtruth: row[3],
          topic_name: row[4],
          creation_date: row[5],
          comments: commentText,
        },
      });
    });

    return result;
  };
  const handleFinalize = async () => {
    const feedbackJson = generateFeedbackJSON();
    const payload = {
      items: feedbackJson,
    };
    const res = await disptch(fetchFinalizeData(payload));

    if (res?.payload?.status === 200) {
      if (res?.payload?.status === 200) {
        const payload = [collection_id];
        disptch(fetchExcelSheetData(payload));
        showToast("success", "Data saved successfully.");
      } else {
        showToast("error", "Failed to finalize data.");
      }
    }
  };
  return (
    <Box className="!mb-10">
      <HotTable
        ref={hotRef}
        data={tableData.slice(1)}
        colHeaders={tableData[0]}
        rowHeaders={false}
        columns={[
          {
            type: "numeric",
            renderer: (instance, td, row, col, prop, value) => {
              td.style.fontSize = "14px";
              td.style.padding = "4px";
              td.style.textAlign = "center";
              td.textContent =
                value !== null && value !== undefined ? value : "";
              return td;
            },
          },
          { type: "checkbox", className: "htCenter" },
          {
            type: "text",
            width: 250,
            renderer: (instance, td, row, col, prop, value, cellProperties) => {
              td.style.fontSize = "13px";
              td.style.padding = "6px";
              td.style.whiteSpace = "normal";
              td.style.wordBreak = "break-word";
              td.style.maxHeight = "120px";
              td.style.overflow = "hidden";
              td.style.lineHeight = "1.4";
              const display = typeof value === "string" && value.length > 300
                ? value.slice(0, 300) + "..."
                : value;
              return thumbsUpRenderer(
                instance,
                td,
                row,
                col,
                prop,
                display,
                cellProperties
              );
            },
          },
          {
            type: "text",
            width: 400,
            renderer: (instance, td, row, col, prop, value, cellProperties) => {
              td.style.fontSize = "13px";
              td.style.padding = "6px";
              td.style.whiteSpace = "normal";
              td.style.wordBreak = "break-word";
              td.style.maxHeight = "120px";
              td.style.overflow = "hidden";
              td.style.lineHeight = "1.4";
              const display = typeof value === "string" && value.length > 500
                ? value.slice(0, 500) + "..."
                : value;
              return thumbsUpRenderer(
                instance,
                td,
                row,
                col,
                prop,
                display,
                cellProperties
              );
            },
          },
          {
            type: "text",
            width: 150,
            renderer: (instance, td, row, col, prop, value, cellProperties) => {
              td.style.fontSize = "13px";
              td.style.padding = "4px";
              return thumbsUpRenderer(
                instance,
                td,
                row,
                col,
                prop,
                value,
                cellProperties
              );
            },
          },
          {
            type: "text",
            width: 120,
            renderer: (instance, td, row, col, prop, value) => {
              td.style.fontSize = "13px";
              td.style.padding = "4px";
              td.style.textAlign = "center";
              td.textContent =
                value !== null && value !== undefined ? value : "";
              return td;
            },
          },
        ]}
        afterChange={(changes, source) => {
          if (source === "loadData" || !changes) return;

          const hot = hotRef.current.hotInstance;
          const headers = tableData[0];

          setChangedRows((prev) =>
            mergeChangedRows(prev, changes, hot, headers)
          );

          const updatedData = [...tableData];
          changes.forEach(([row]) => {
            const actualRow = row + 1;
            if (updatedData[actualRow] && updatedData[actualRow][1] !== true) {
              updatedData[actualRow][1] = true;
            }
          });
          setTableData(updatedData);
        }}
        contextMenu={{
          items: {
            row_above: {},
            row_below: {},
            separator1: "---------",
            cut: {
              name: "Cut",
            },
            copy: {
              name: "Copy",
            },
            paste: {
              name: "Paste",
              callback() {
                const hotInstance = hotRef.current.hotInstance;
                if (!hotInstance) return;

                navigator.clipboard.readText().then((text) => {
                  if (!text) return;

                  const newData = text
                    .split("\n")
                    .map((row) => row.split("\t"));
                  const selectedRange = hotInstance.getSelectedLast();

                  if (selectedRange) {
                    const [rowStart, colStart] = selectedRange;

                    pasteIntoGrid(tableData, newData, rowStart, colStart);

                    setTableData([...tableData]); // Update state to reflect changes
                    hotInstance.render(); // Re-render Handsontable
                  }
                });
              },
            },
            separator2: "---------",
            remove_row: {},
            separator3: "---------",
            undo: {},
            redo: {},
            separator4: "---------",
            thumbsUp: {
              name: `Thumbs Up ${thumbsUpIcon}`,
              callback() {
                const hotInstance = hotRef.current?.hotInstance;
                const selectedRange = hotInstance?.getSelectedLast();
                if (selectedRange) {
                  const [row, col] = selectedRange;
                  handleThumbsToggle(
                    "isThumbsUp",
                    undefined,
                    row,
                    col,
                    hotInstance
                  );
                  setCurruntSelectedRange({ hotInstance, selectedRange });
                }
              },
            },
            thumbsDown: {
              name: `Thumbs Down ${thumbsDownIcon}`,
              callback() {
                const hotInstance = hotRef.current?.hotInstance;
                const selectedRange = hotInstance?.getSelectedLast();
                if (selectedRange) {
                  const [row, col] = selectedRange;
                  const isThumbsDown =
                    hotInstance.getCellMeta(row, col)?.comment?.isThumbsDown ??
                    false;

                  setCurruntSelectedRange({ hotInstance, selectedRange });
                  isThumbsDown
                    ? handleThumbsToggle(
                        "isThumbsDown",
                        undefined,
                        row,
                        col,
                        hotInstance
                      )
                    : setOpenThumbsDownModel(true);
                }
              },
            },
          },
        }}
        afterGetColHeader={(col, TH) => {
          TH.style.fontSize = "16px";
          TH.style.fontWeight = "bold";
          TH.style.padding = "8px";
        }}
        cell={getCellComments}
        comments={true}
        licenseKey="non-commercial-and-evaluation"
        width="100%"
        maxHeight="712px"
        stretchH="all"
      />

      <Box className="mt-2 flex justify-between">
        <Box sx={{ display: "flex", alignItems: "center" }}>
          <Tooltip title={getSelectedCount().selected < getSelectedCount().total ? "Select All" : "Deselect All"}>
            <Button onClick={handleSelectAll} variant="outlined" className="!m-[10px]">
              {getSelectedCount().selected < getSelectedCount().total ? <CheckBoxOutlineBlankIcon /> : <CheckBoxIcon />}
            </Button>
          </Tooltip>
          <Button onClick={addNewRow} variant="outlined" className="!m-[10px]">
            <AddIcon />
          </Button>
          <Tooltip title="Approve Selected">
            <Button
              onClick={handleBulkThumbsUp}
              variant="outlined"
              className="!m-[10px]"
              disabled={getSelectedCount().selected === 0}
            >
              <ThumbUpIcon />
            </Button>
          </Tooltip>
          <Tooltip title="Reject Selected">
            <Button
              onClick={() => {
                const hotInstance = hotRef.current?.hotInstance;
                setCurruntSelectedRange({ hotInstance });
                setOpenThumbsDownModel(true);
              }}
              variant="outlined"
              className="!m-[10px]"
              disabled={getSelectedCount().selected === 0}
            >
              <ThumbDownIcon />
            </Button>
          </Tooltip>
          {getSelectedCount().selected > 0 && (
            <Chip
              label={`${getSelectedCount().selected} of ${getSelectedCount().total} selected`}
              size="small"
              variant="outlined"
              sx={{ ml: 1 }}
            />
          )}
        </Box>
        {tabIndex === 1 && (
          <Button
            variant="outlined"
            className="!my-[15px] !capitalize !border-none !px-9 !mb-20"
            sx={{
              backgroundColor: "#00b300",
              color: "white",
              "&:hover": { backgroundColor: "green" },
            }}
            onClick={() => handleFinalize()}
          >
            Finalize
          </Button>
        )}
      </Box>
      <CommonModel
        title="Thumbs Down"
        open={openThumbsDownModel}
        handleClose={() => setOpenThumbsDownModel(false)}
        handleSave={() => {
          const comment = document.getElementById(
            "outlined-multiline-static"
          ).value;
          const { hotInstance, selectedRange } = curruntSelectedRange || {};
          if (selectedRange) {
            const [row, col] = selectedRange;
            handleThumbsToggle("isThumbsDown", comment, row, col, hotInstance);
          } else if (hotInstance) {
            handleBulkThumbsDownWithComment(hotInstance, comment);
          } else {
            console.warn("HotInstance not available.");
          }
        }}
        content={
          <Box className="w-sm">
            <TextField
              id="outlined-multiline-static"
              placeholder="Enter comment"
              multiline
              rows={4}
              fullWidth
            />
          </Box>
        }
      />
    </Box>
  );
};

export default ExcelSheet;

ExcelSheet.propTypes = {
  tabIndex: PropTypes.number,
  data: PropTypes.any,
  collection_id: PropTypes.string,
};
