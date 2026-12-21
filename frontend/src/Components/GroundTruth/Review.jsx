import MoreVertIcon from "@mui/icons-material/MoreVert";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import SearchIcon from "@mui/icons-material/Search";
import AddIcon from "@mui/icons-material/Add";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  FormControl,
  IconButton,
  InputAdornment,
  InputLabel,
  Menu,
  MenuItem,
  OutlinedInput,
  Select,
  Tab,
  Tabs,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Paper,
  Typography,
} from "@mui/material";
import "handsontable/dist/handsontable.full.css";
import React, { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import * as XLSX from "xlsx";
import moment from "moment";

import BulkUpload from "../Modal/BulkUpload";
import AddCollection from "../Modal/AddCollection";
import EditCollection from "../Modal/EditCollection";
import GenerateQnaModal from "../Modal/GenerateQnaModal";
import ExcelSheet from "./ExcelSheet";
import TreeMap from "./TreeMap";
import QualityCoveragePanel from "./QualityCoveragePanel";
import TraceBrowser from "../Monitoring/TraceBrowser";

import { fetchExcelSheetData } from "../../Redux/Slice/ExcelsheetSlice";
import {
  addCollections,
  editCollections,
  fetchCollections,
  fetchQnaStatus,
  generateQna,
  readBulkUpload,
} from "../../Redux/Slice/DatastoreSlice";
import { scoreGroundTruth } from "../../Redux/Slice/QualityCoverageSlice";
import {
  setActiveCollection,
  setPipelineStage,
} from "../../Redux/Slice/WorkflowSlice";
import { fetchTreeMapData } from "../../Redux/Slice/Treemap";
import useToast from "../../utils/useToast";

// ── Top-Level Tabs ──
const TOP_TAB_COLLECTIONS = 0;
const TOP_TAB_BULK = 1;
const TOP_TAB_TRACES = 2;

function renderCollectionPrimaryAction(
  col,
  isGenerating,
  primaryIsGenerate,
  setGenerateTarget,
  handleReviewClick,
  isReviewing
) {
  if (isGenerating) {
    return (
      <Button
        size="small"
        variant="outlined"
        disabled
        startIcon={<CircularProgress size={14} />}
        sx={{ textTransform: "none" }}
        data-testid={`generating-${col.collection_id}`}
      >
        Generating...
      </Button>
    );
  }
  if (primaryIsGenerate) {
    return (
      <Button
        size="small"
        variant="contained"
        sx={{ textTransform: "none" }}
        onClick={() => setGenerateTarget(col)}
        data-testid={`generateQna-${col.collection_id}`}
      >
        Generate Q&amp;A
      </Button>
    );
  }
  if (isReviewing) {
    return (
      <Button
        size="small"
        variant="outlined"
        disabled
        startIcon={<CircularProgress size={14} />}
        sx={{ textTransform: "none" }}
        data-testid={`review-${col.collection_id}`}
      >
        Opening...
      </Button>
    );
  }
  return (
    <Button
      size="small"
      variant="contained"
      sx={{ textTransform: "none" }}
      onClick={() => handleReviewClick(col)}
      data-testid={`review-${col.collection_id}`}
    >
      Review
    </Button>
  );
}

const Review = () => {
  usePageTitle("Ground Truth");
  const location = useLocation();
  const navigate = useNavigate();
  const dispatch = useDispatch();
  const showToast = useToast();
  const { collection_id: navCollectionId, matrics, isFromBulkUpload } =
    location.state || {};

  // Top-level tab state
  const [topTab, setTopTab] = useState(TOP_TAB_COLLECTIONS);

  // Review mode: when a collection is selected for Q&A review
  const [reviewCollectionId, setReviewCollectionId] = useState(
    navCollectionId || ""
  );

  // Collection list (from Redux)
  const collectionList = useSelector((state) => state.collection?.list || []);

  // Collections-tab state
  const [searchQuery, setSearchQuery] = useState("");
  const [overflowAnchor, setOverflowAnchor] = useState(null);
  const [overflowRow, setOverflowRow] = useState(null);
  const [addCollectionOpen, setAddCollectionOpen] = useState(false);
  const [editTarget, setEditTarget] = useState(null);
  const [generateTarget, setGenerateTarget] = useState(null);

  // Q&A generation lifecycle
  const [generatingCollectionId, setGeneratingCollectionId] = useState("");
  const [reviewingIds, setReviewingIds] = useState(() => new Set());
  const [qnaRunId, setQnaRunId] = useState("");
  const [qnaContext, setQnaContext] = useState(null);

  // Q&A review state (existing)
  const [questionSet, setQuestionSet] = useState([]);
  const [filterTopics, setFilterTopics] = useState([]);
  const [selectedMetric, setSelectedMetric] = useState("quality_average");
  const [openSetting, setOpenSetting] = useState(null);
  const [selectedTopic, setSelectedTopic] = useState([]);
  const [reviewTabIndex, setReviewTabIndex] = useState(
    isFromBulkUpload ? 1 : 0
  );
  const [treeMapQuestionSet, setTreeMapQuestionSet] = useState("");

  const ApiTableData = useSelector((state) => state?.excelsheet?.data);
  const excelSheetStatus = useSelector((state) => state?.excelsheet?.status);
  const scoringStatus = useSelector(
    (state) => state?.qualityCoverage?.scoringStatus
  );
  const scoringResult = useSelector(
    (state) => state?.qualityCoverage?.scoringResult
  );

  const uniqueTopics = [
    ...new Set(ApiTableData.map((item) => item.topic_name)),
  ];
  const uniqueQuestionSet = React.useMemo(
    () => [...new Set(ApiTableData.map((item) => item.question_set_id))],
    [ApiTableData]
  );

  // Fetch collections on mount
  useEffect(() => {
    dispatch(fetchCollections());
  }, [dispatch]);

  // If navigated with a collection_id, go straight to review
  useEffect(() => {
    if (navCollectionId) {
      setReviewCollectionId(navCollectionId);
    }
  }, [navCollectionId]);

  // Fetch Q&A data when reviewing a collection
  useEffect(() => {
    if (reviewCollectionId) {
      dispatch(fetchExcelSheetData([reviewCollectionId]));
      dispatch(setActiveCollection(reviewCollectionId));
      dispatch(setPipelineStage("ground_truth_review"));
    }
  }, [dispatch, reviewCollectionId]);

  useEffect(() => {
    if (uniqueQuestionSet.length > 0) {
      setTreeMapQuestionSet(uniqueQuestionSet[0]);
    }
  }, [uniqueQuestionSet]);

  // ── Q&A generation resume on mount ──
  useEffect(() => {
    const storedRunId = sessionStorage.getItem("data_qna");
    const storedFileRaw = sessionStorage.getItem("selectedDataFile");
    if (storedRunId && storedFileRaw) {
      try {
        const storedFile = JSON.parse(storedFileRaw);
        if (storedFile?.collection_id) {
          setGeneratingCollectionId(storedFile.collection_id);
          setQnaRunId(storedRunId);
          setQnaContext({
            collection_id: storedFile.collection_id,
            userIntent: storedFile.userIntent || "",
          });
        }
      } catch {
        sessionStorage.removeItem("data_qna");
        sessionStorage.removeItem("selectedDataFile");
      }
    }
  }, []);

  // ── Poll Q&A generation job ──
  useEffect(() => {
    if (!qnaRunId) return;
    let timeout;
    let isCancelled = false;

    const poll = async () => {
      const res = await dispatch(fetchQnaStatus(qnaRunId));
      if (isCancelled) return;

      const state = res?.payload?.state?.result_state;
      const isSuccess = state === "SUCCESS";
      const isFailed = state === "FAILED";

      if (isFailed) {
        setGeneratingCollectionId("");
        setQnaRunId("");
        setQnaContext(null);
        sessionStorage.removeItem("data_qna");
        sessionStorage.removeItem("selectedDataFile");
        showToast("error", "Generation failed. Please try again.");
        return;
      }
      if (!isSuccess) {
        timeout = setTimeout(poll, 3000);
        return;
      }

      const completedId = qnaContext?.collection_id;
      const completedMatrics = qnaContext?.userIntent;
      setGeneratingCollectionId("");
      setQnaRunId("");
      setQnaContext(null);
      sessionStorage.removeItem("data_qna");
      sessionStorage.removeItem("selectedDataFile");
      if (completedId) {
        setReviewCollectionId(completedId);
        sessionStorage.setItem("collection_id", completedId);
        navigate("/ground-truth", {
          state: {
            collection_id: completedId,
            matrics: completedMatrics,
          },
        });
      }
    };

    poll();

    return () => {
      clearTimeout(timeout);
      isCancelled = true;
    };
  }, [qnaRunId]); // eslint-disable-line react-hooks/exhaustive-deps

  const [tableData, setTableData] = useState(ApiTableData);
  const [filteredData, setFilteredData] = useState();

  const columnHeaders = [
    "Index",
    "Select",
    "Question",
    "Groundtruth",
    "Topic",
    "Creation Date",
    "question_set_id",
    "feedback",
    "_id",
  ];

  const convertToTableData = (data) => {
    const header = columnHeaders;
    const rows = data.map((item, index) => [
      index + 1,
      false,
      item.question,
      item?.groundtruth,
      item?.topic_name,
      moment(item?.creation_date).format("DD-MMM-YYYY"),
      item?.question_set_id,
      item?.feedback,
      item?._id,
    ]);
    return [header, ...rows];
  };

  useEffect(() => {
    setTableData(convertToTableData(ApiTableData));
  }, [ApiTableData]);

  useEffect(() => {
    const headers = tableData[0];
    const rows = tableData.slice(1);
    const filtered = rows.filter((row) => {
      const topicMatch =
        filterTopics.length === 0 || filterTopics.includes(row[4]);
      const questionSetMatch =
        questionSet.length === 0 || questionSet.includes(row[6]);
      return topicMatch && questionSetMatch;
    });
    setFilteredData([headers, ...filtered]);
  }, [filterTopics, questionSet, tableData]);

  const handleOpenUserMenu = (event) => {
    setOpenSetting(event.currentTarget);
  };
  const handleCloseUserMenu = () => {
    setOpenSetting(null);
  };

  const addNewRow = () => {
    const newIndex = tableData.length;
    const newRow = [false, newIndex, "", "", ""];
    setTableData([...tableData, newRow]);
  };

  const handleExport = () => {
    const ws = XLSX.utils.aoa_to_sheet(tableData);
    const csv = XLSX.utils.sheet_to_csv(ws);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);
    link.setAttribute("href", url);
    link.setAttribute("download", "table_data.csv");
    link.style.visibility = "hidden";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  // ── Callbacks ──

  const handleBackToCollections = () => {
    setReviewCollectionId("");
    sessionStorage.removeItem("collection_id");
    dispatch(fetchCollections());
  };

  const handleConvertComplete = () => {
    setTopTab(TOP_TAB_COLLECTIONS);
    dispatch(fetchCollections());
  };

  const handleScoreMetrics = async () => {
    if (!treeMapQuestionSet && uniqueQuestionSet.length === 0) return;
    const qsId = treeMapQuestionSet || uniqueQuestionSet[0];
    await dispatch(scoreGroundTruth(qsId));
    dispatch(fetchExcelSheetData([reviewCollectionId]));
    dispatch(fetchTreeMapData([qsId]));
  };

  // ── Source inference ──

  const getSourceType = (collection) => {
    if (collection?.flag === "bulk") return "Bulk CSV";
    // Trace imports: legacy marker, convert_to_ground_truth marker, or UC import.
    if (
      collection?.source === "trace_import" ||
      collection?.file_id?.startsWith?.("trace:") ||
      collection?.file_name === "imported_from_databricks_traces" ||
      collection?.file_name?.endsWith?.("(traces)")
    ) {
      return "Traces";
    }
    return "Documents";
  };

  const getSourceColor = (source) => {
    switch (source) {
      case "Traces":
        return "primary";
      case "Bulk CSV":
        return "secondary";
      default:
        return "default";
    }
  };

  // ── Filtered + sorted list for display ──
  const filteredCollections = React.useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const base = q
      ? collectionList.filter((c) =>
          c?.collection_id?.toLowerCase?.().includes(q)
        )
      : collectionList;
    return [...base].sort(
      (a, b) => new Date(b.file_timestamp) - new Date(a.file_timestamp)
    );
  }, [collectionList, searchQuery]);

  const collectionNames = React.useMemo(
    () =>
      collectionList.map(
        (c) => c?.collection_id?.toLocaleLowerCase?.() || ""
      ),
    [collectionList]
  );

  // ── Row action handlers ──

  const openOverflow = (event, row) => {
    event.stopPropagation();
    setOverflowAnchor(event.currentTarget);
    setOverflowRow(row);
  };

  const closeOverflow = () => {
    setOverflowAnchor(null);
    setOverflowRow(null);
  };

  const handleReviewClick = async (collection) => {
    const collectionId = collection?.collection_id;
    if (!collectionId || reviewingIds.has(collectionId)) return;
    setReviewingIds((current) => new Set(current).add(collectionId));
    try {
      let res = await dispatch(
        fetchExcelSheetData([collection.collection_id])
      );
      if (
        (!res?.payload || res.payload.length === 0) &&
        collection?.flag === "bulk"
      ) {
        const ingest = await dispatch(
          readBulkUpload({ collection_id: collection.collection_id })
        );
        if (ingest?.payload?.result_state === "SUCCESS") {
          res = await dispatch(
            fetchExcelSheetData([collection.collection_id])
          );
        } else if (ingest?.payload?.result_state === "FAILED") {
          showToast(
            "error",
            ingest?.payload?.message || "Bulk CSV ingest failed."
          );
          return;
        }
      }
      if (res?.payload?.length > 0) {
        sessionStorage.setItem("collection_id", collection.collection_id);
        if (collection?.file_id) {
          sessionStorage.setItem("file_id", collection.file_id);
        }
        setReviewCollectionId(collection.collection_id);
      } else {
        showToast("warning", "Ground Truth is not generated yet.");
      }
    } finally {
      setReviewingIds((current) => {
        const next = new Set(current);
        next.delete(collectionId);
        return next;
      });
    }
  };

  const handleDelete = async (collection) => {
    const payload = {
      collection_id: collection?.collection_id,
      file_list: [collection.file_name],
    };
    const storedDataFileId = sessionStorage.getItem("file_id");
    if (storedDataFileId === collection.file_id) {
      sessionStorage.removeItem("file_id");
      sessionStorage.removeItem("collection_id");
    }
    const res = await dispatch(editCollections(payload));
    if (
      res?.payload?.status === 200 &&
      res?.payload?.data?.deleted_count > 0
    ) {
      showToast("success", "Collection deleted successfully.");
      dispatch(fetchCollections());
    } else {
      showToast("error", "Failed to delete collection.");
    }
  };

  const handleAddCollectionFiles = async (newFiles) => {
    const res = await dispatch(addCollections(newFiles));
    if (res?.payload?.status === 200) {
      dispatch(fetchCollections());
      showToast("success", "Collection created successfully.");
    } else {
      showToast("error", "Failed to create collection.");
    }
  };

  const handleGenerateStart = async ({
    userIntent,
    selectedValue,
    qaOptions,
  }) => {
    if (!generateTarget?.collection_id) return;

    const notebookParams = {
      collection_id: [generateTarget.collection_id],
      question_type: userIntent,
      question_generation_type: qaOptions,
      sub_type: selectedValue || "",
    };

    setGeneratingCollectionId(generateTarget.collection_id);

    const res = await dispatch(generateQna(notebookParams));

    if (res?.payload?.data?.status === "Data exist") {
      setGeneratingCollectionId("");
      setReviewCollectionId(generateTarget.collection_id);
      sessionStorage.setItem("collection_id", generateTarget.collection_id);
      navigate("/ground-truth", {
        state: {
          collection_id: generateTarget.collection_id,
          matrics: userIntent,
        },
      });
      setGenerateTarget(null);
      return;
    }

    const runId = res?.payload?.data?.run_id;
    if (runId) {
      sessionStorage.setItem("data_qna", runId);
      sessionStorage.setItem(
        "selectedDataFile",
        JSON.stringify({
          collection_id: generateTarget.collection_id,
          file_id: generateTarget.file_id,
          userIntent,
        })
      );
      setQnaContext({
        collection_id: generateTarget.collection_id,
        userIntent,
      });
      setQnaRunId(runId);
    } else {
      setGeneratingCollectionId("");
      showToast("error", "Failed to start generation. Please try again.");
    }
    setGenerateTarget(null);
  };

  // ── Collections Tab ──

  const renderCollectionsTab = () => (
    <Box sx={{ mt: 2 }}>
      <Box
        sx={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 2,
          mb: 2,
          flexDirection: { xs: "column", sm: "row" },
        }}
      >
        <FormControl
          size="small"
          variant="outlined"
          sx={{ width: { xs: "100%", sm: 360 } }}
        >
          <InputLabel htmlFor="collections-search">
            Search collections
          </InputLabel>
          <OutlinedInput
            id="collections-search"
            label="Search collections"
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            inputProps={{ "data-testid": "collectionsSearch" }}
            endAdornment={
              <InputAdornment position="end">
                <SearchIcon fontSize="small" />
              </InputAdornment>
            }
          />
        </FormControl>
        <Button
          variant="contained"
          startIcon={<AddIcon />}
          onClick={() => setAddCollectionOpen(true)}
          data-testid="newCollectionButton"
          sx={{ textTransform: "none" }}
        >
          New Collection
        </Button>
      </Box>

      <TableContainer component={Paper} variant="outlined">
        <Table size="small">
          <TableHead>
            <TableRow sx={{ backgroundColor: "#f5f5f5" }}>
              <TableCell sx={{ fontWeight: 600 }}>Collection Name</TableCell>
              <TableCell sx={{ fontWeight: 600 }}>Source</TableCell>
              <TableCell sx={{ fontWeight: 600 }}>Date</TableCell>
              <TableCell sx={{ fontWeight: 600 }} align="right">
                Actions
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {filteredCollections.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={4}
                  align="center"
                  sx={{ py: 4, color: "text.secondary" }}
                  data-testid="collectionsEmpty"
                >
                  {collectionList.length === 0
                    ? "No collections yet. Create one to upload documents, or try Bulk Q&A Upload / Import Traces."
                    : "No collections match your search."}
                </TableCell>
              </TableRow>
            ) : (
              filteredCollections.map((col) => {
                const source = getSourceType(col);
                const isGenerating =
                  generatingCollectionId === col.collection_id;
                const isReviewing = reviewingIds.has(col.collection_id);
                const primaryIsGenerate = source === "Documents";
                return (
                  <TableRow
                    key={col.file_id || col.collection_id}
                    hover
                    data-testid={`collectionRow-${col.collection_id}`}
                  >
                    <TableCell>
                      <Typography variant="body2" fontWeight={500}>
                        {col.collection_id}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      <Chip
                        label={source}
                        size="small"
                        color={getSourceColor(source)}
                        variant="outlined"
                      />
                    </TableCell>
                    <TableCell>
                      <Typography variant="body2" color="text.secondary">
                        {col.file_timestamp
                          ? moment(col.file_timestamp).format("DD-MMM-YYYY")
                          : "—"}
                      </Typography>
                    </TableCell>
                    <TableCell align="right">
                      <Box
                        sx={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 1,
                        }}
                      >
                        {renderCollectionPrimaryAction(
                          col,
                          isGenerating,
                          primaryIsGenerate,
                          setGenerateTarget,
                          handleReviewClick,
                          isReviewing
                        )}
                        <IconButton
                          size="small"
                          onClick={(e) => openOverflow(e, col)}
                          data-testid={`overflow-${col.collection_id}`}
                          aria-label="more"
                        >
                          <MoreVertIcon fontSize="small" />
                        </IconButton>
                      </Box>
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </TableContainer>

      <Menu
        anchorEl={overflowAnchor}
        open={Boolean(overflowAnchor)}
        onClose={closeOverflow}
      >
        {overflowRow && getSourceType(overflowRow) === "Documents" && (
          <MenuItem
            onClick={() => {
              setEditTarget(overflowRow);
              closeOverflow();
            }}
            data-testid="overflow-upload-files"
          >
            Upload Files
          </MenuItem>
        )}
        <MenuItem
          disabled={Boolean(overflowRow && reviewingIds.has(overflowRow.collection_id))}
          onClick={() => {
            if (overflowRow) handleReviewClick(overflowRow);
            closeOverflow();
          }}
          data-testid="overflow-review"
        >
          Review
        </MenuItem>
        <MenuItem
          onClick={() => {
            if (overflowRow) handleDelete(overflowRow);
            closeOverflow();
          }}
          data-testid="overflow-delete"
          sx={{ color: "error.main" }}
        >
          Delete
        </MenuItem>
      </Menu>
    </Box>
  );

  // ── Q&A Review View (existing) ──

  const renderReviewView = () => (
    <div className="mt-4">
      <Box>
        <Box className="flex gap-2 justify-between items-center">
          <Box className="flex items-center gap-2">
            <IconButton onClick={handleBackToCollections} size="small">
              <ArrowBackIcon />
            </IconButton>
            <Typography className="!font-bold">
              Collection: {reviewCollectionId?.toUpperCase()}
            </Typography>
            {scoringResult?.status === "scored" &&
              scoringStatus === "succeeded" && (
                <Chip
                  size="small"
                  color="success"
                  variant="outlined"
                  label={`Scored ${scoringResult.scored} pairs — Q: ${(scoringResult.avg_quality * 100).toFixed(0)}% C: ${(scoringResult.avg_coverage * 100).toFixed(0)}% G: ${(scoringResult.avg_grammar * 100).toFixed(0)}%`}
                  sx={{ ml: 1 }}
                />
              )}
          </Box>
          <Box className="flex">
            <Tabs
              value={reviewTabIndex}
              onChange={(e, newIndex) => setReviewTabIndex(newIndex)}
              variant="scrollable"
              scrollButtons="auto"
              className="!min-h-[30px] border border-gray-300 !inline-block rounded-[10px]"
              sx={{
                "& .MuiTabs-indicator": { display: "none" },
                "& .MuiTab-root": {
                  textTransform: "none",
                  fontWeight: 500,
                  padding: "0px 16px",
                },
                "& .MuiTabs-scroller": {
                  display: "block",
                },
                "& .Mui-selected": {
                  border: "1px solid #3672a1",
                  borderRadius: "10px",
                  backgroundColor: "#1976d240",
                  color: "#3672a1",
                  fontWeight: "bold",
                },
              }}
            >
              <Tab label="Tree Map" />
              <Tab label="Grid" />
              <Tab label="Quality & Coverage" />
            </Tabs>
            <Button
              variant="outlined"
              size="small"
              sx={{ ml: 2, textTransform: "none", whiteSpace: "nowrap" }}
              onClick={handleScoreMetrics}
              disabled={scoringStatus === "loading"}
            >
              {scoringStatus === "loading" ? (
                <>
                  <CircularProgress size={14} sx={{ mr: 1 }} />
                  Scoring...
                </>
              ) : (
                "Score Quality"
              )}
            </Button>
            <Box className="ms-2">
              <IconButton
                color="inherit"
                aria-label="open drawer"
                onClick={handleOpenUserMenu}
                edge="start"
              >
                <MoreVertIcon />
              </IconButton>
              <Menu
                sx={{ mt: "45px" }}
                id="menu-appbar"
                anchorEl={openSetting}
                anchorOrigin={{
                  vertical: "top",
                  horizontal: "right",
                }}
                keepMounted
                transformOrigin={{
                  vertical: "top",
                  horizontal: "right",
                }}
                open={Boolean(openSetting)}
                onClose={handleCloseUserMenu}
              >
                <MenuItem onClick={handleExport}>
                  <Typography sx={{ textAlign: "center" }}> Export</Typography>
                </MenuItem>
              </Menu>
            </Box>
          </Box>
        </Box>
        <Box className="flex gap-2 justify-between my-5 items-center">
          <Box
            sx={{
              display: "flex",
              flexDirection: { xs: "column", sm: "column", md: "row" },
              justifyContent: "flex-start",
              gap: 2,
            }}
            className="flex gap-2 justify-start items-end"
          >
            {reviewTabIndex === 1 && (
              <FormControl size="small">
                <InputLabel id="question-set-label">
                  Select Ground Truth Question Set
                </InputLabel>
                <Select
                  multiple
                  className="!min-w-[300px]"
                  labelId="question-set-label"
                  label="Select Ground Truth Question Set"
                  id="demo-simple-select"
                  value={questionSet}
                  onChange={(e) => setQuestionSet(e.target.value)}
                  renderValue={(selected) => {
                    const displayedValues = selected.slice(0, 2);
                    const additionalCount = selected.length - 2;
                    return (
                      <Box className="flex">
                        {displayedValues.join(", ")}
                        {additionalCount > 0 && (
                          <span className="ml-2"> ...+{additionalCount}</span>
                        )}
                      </Box>
                    );
                  }}
                >
                  {uniqueQuestionSet?.map((item) => (
                    <MenuItem value={item} key={item}>
                      {item}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}
            {reviewTabIndex === 1 && (
              <FormControl size="small">
                <InputLabel>Filter Topics</InputLabel>
                <Select
                  multiple
                  className="!min-w-[300px]"
                  labelId="filter-topics"
                  label="Filter Topics"
                  value={filterTopics}
                  onChange={(e) => setFilterTopics(e.target.value)}
                  renderValue={(selected) => {
                    const displayedValues = selected.slice(0, 2);
                    const additionalCount = selected.length - 2;
                    return (
                      <Box className="flex">
                        {displayedValues.join(", ")}
                        {additionalCount > 0 && (
                          <span className="ml-2"> ...+{additionalCount}</span>
                        )}
                      </Box>
                    );
                  }}
                >
                  {uniqueTopics?.map((item) => (
                    <MenuItem value={item} key={item}>
                      {item}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}
            {reviewTabIndex === 2 && (
              <FormControl size="small">
                <InputLabel id="coverage-question-set-label">
                  Select Ground Truth Question Set
                </InputLabel>
                <Select
                  className="!min-w-[300px]"
                  labelId="coverage-question-set-label"
                  label="Select Ground Truth Question Set"
                  value={treeMapQuestionSet || uniqueQuestionSet[0] || ""}
                  onChange={(e) => setTreeMapQuestionSet(e.target.value)}
                >
                  {uniqueQuestionSet?.map((item) => (
                    <MenuItem value={item} key={item}>
                      {item}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}
            {reviewTabIndex === 0 && (
              <FormControl size="small">
                <InputLabel id="question-set-label">
                  Select Ground Truth Question Set
                </InputLabel>
                <Select
                  className="!min-w-[300px]"
                  labelId="question-set-label"
                  label="Select Ground Truth Question Set"
                  id="demo-simple-select"
                  value={treeMapQuestionSet}
                  onChange={(e) => setTreeMapQuestionSet(e.target.value)}
                >
                  {uniqueQuestionSet?.map((item) => (
                    <MenuItem value={item} key={item}>
                      {item}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}
            {reviewTabIndex === 0 && (
              <FormControl size="small">
                <InputLabel id="question-set-label">Select Metrics</InputLabel>
                <Select
                  className="!min-w-[300px]"
                  labelId="question-set-label"
                  label="Select Metrics"
                  id="demo-simple-select"
                  value={selectedMetric}
                  onChange={(e) => setSelectedMetric(e.target.value)}
                >
                  <MenuItem value={"quality_average"}>Quality</MenuItem>
                  <MenuItem value={"gramatical_accuracy_average"}>
                    Grammatical Accuracy
                  </MenuItem>
                  <MenuItem value={"coverage_average"}>Coverage</MenuItem>
                </Select>
              </FormControl>
            )}
          </Box>
        </Box>
      </Box>

      <Box className="mb-2"></Box>
      {excelSheetStatus === "loading" && (
        <Box className="flex justify-center items-center py-8">
          <CircularProgress size={24} />
          <Typography className="!ml-2" color="text.secondary">
            Loading data...
          </Typography>
        </Box>
      )}
      <Box>
        {reviewTabIndex === 1 && excelSheetStatus !== "loading" && (
          <ExcelSheet
            tabIndex={reviewTabIndex}
            collection_id={reviewCollectionId}
            matrics={matrics}
            data={filteredData ? filteredData : tableData}
            setTableData={setTableData}
            addNewRow={addNewRow}
            selectedTopic={selectedTopic}
            setSelectedTopic={setSelectedTopic}
          />
        )}
        {reviewTabIndex === 0 &&
          treeMapQuestionSet !== "" &&
          excelSheetStatus !== "loading" && (
            <TreeMap
              selectedMetric={selectedMetric}
              treeMapQuestionSet={treeMapQuestionSet}
            />
          )}
        {reviewTabIndex === 2 && (treeMapQuestionSet || uniqueQuestionSet[0]) && (
          <QualityCoveragePanel
            questionSetId={treeMapQuestionSet || uniqueQuestionSet[0]}
            collectionId={reviewCollectionId}
          />
        )}
      </Box>
    </div>
  );

  // ── Main Render ──

  if (reviewCollectionId) {
    return (
      <Box className="mt-8" sx={{ px: { xs: 1, sm: 2 } }}>
        {renderReviewView()}
      </Box>
    );
  }

  return (
    <Box className="mt-8" sx={{ px: { xs: 1, sm: 2 } }}>
      <Typography variant="h5" className="!font-bold !mb-4">
        Ground Truth
      </Typography>
      <Tabs
        value={topTab}
        onChange={(e, newVal) => setTopTab(newVal)}
        sx={{
          borderBottom: 1,
          borderColor: "divider",
          "& .MuiTab-root": { textTransform: "none", fontWeight: 500 },
        }}
      >
        <Tab label="Collections" data-testid="tabCollections" />
        <Tab label="Bulk Q&A Upload" data-testid="tabBulkUpload" />
        <Tab label="Import Traces" data-testid="tabImportTraces" />
      </Tabs>

      {topTab === TOP_TAB_COLLECTIONS && renderCollectionsTab()}

      {topTab === TOP_TAB_BULK && (
        <BulkUpload
          inline
          collectionNames={collectionNames}
          onUploaded={() => {
            dispatch(fetchCollections());
            setTopTab(TOP_TAB_COLLECTIONS);
          }}
        />
      )}

      {topTab === TOP_TAB_TRACES && (
        <Box sx={{ mt: 2 }}>
          <TraceBrowser onConvertComplete={handleConvertComplete} />
        </Box>
      )}

      {addCollectionOpen && (
        <AddCollection
          open={addCollectionOpen}
          handleClose={() => setAddCollectionOpen(false)}
          handleAddFiles={handleAddCollectionFiles}
          collectionNames={collectionNames}
        />
      )}
      {editTarget && (
        <EditCollection
          open={Boolean(editTarget)}
          fileListData={editTarget}
          handleClose={() => setEditTarget(null)}
        />
      )}
      {generateTarget && (
        <GenerateQnaModal
          open={Boolean(generateTarget)}
          handleClose={() => setGenerateTarget(null)}
          collectionName={generateTarget.collection_id}
          onGenerate={handleGenerateStart}
        />
      )}
    </Box>
  );
};

export default Review;
