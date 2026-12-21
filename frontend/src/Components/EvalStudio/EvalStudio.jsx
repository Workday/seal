import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import { Delete as DeleteIcon, Edit as EditIcon } from "@mui/icons-material";
import SettingsOutlinedIcon from "@mui/icons-material/SettingsOutlined";
import ShareIcon from "@mui/icons-material/Share";
import {
  Box,
  Button,
  Checkbox,
  Chip,
  Tooltip,
  FormControl,
  IconButton,
  InputLabel,
  List,
  ListItem,
  ListItemText,
  MenuItem,
  Paper,
  Select,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Typography,
} from "@mui/material";
import moment from "moment";
import Swal from "sweetalert2";
import React, { useEffect, useState } from "react";
import { useDispatch, useSelector } from "react-redux";
import usePageTitle from "../../utils/usePageTitle";
import { DEFAULT_USER_EMAIL, getConnectionLabel } from "../../utils/constants";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  createEvaluationSuite,
  deleteEvaluation,
  deleteEvaluationSuite,
  fetchEvaluation,
  fetchEvalutionSuiteList,
  fetchLifecycleDefault,
  fetchQuestionSet,
  fetchConnections,
  saveEvaluation,
  testSavedConnection,
  deleteConnection,
  fetchConnectionDetails,
  saveConnection,
} from "../../Redux/Slice/EvalStudioSlice";
import CommonModel from "../Modal/CommonModel";
import EditSuite from "../Modal/EditSuite";
import ScheduleOn from "../Modal/ScheduleOn";
import ConnectionTest, { DEFAULT_BODY_TEMPLATE, validateBodyJson } from "./ServingConnectionForm";
import EvaluationStudio from "./EvaluationList";
import SimulationDashboard from "../Simulation/SimulationDashboard";
import AgentforceDailyEval from "./AgentforceDailyEval";
import ShareEvaluationDialog from "./ShareEvaluationDialog";
import ErrorBoundary from "../Common/ErrorBoundary";

// iter-192: top-level error boundary specifically around the simulation
// dashboard. Captures any mount-time error (state-deconstruction crash,
// thunk rejection, render exception) and surfaces an actionable message
// in place rather than blanking the entire EvalStudio tab.
function SimDashboardErrorBoundary({ children }) {
  return (
    <ErrorBoundary label="Simulation dashboard failed to mount">
      {children}
    </ErrorBoundary>
  );
}
import LifecyclePhaseToggle from "../Common/LifecyclePhaseToggle";
import PropTypes from "prop-types";
// MonitoringDashboard moved to standalone /monitoring route

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function getEvalRowBackgroundColor(isSelected, index) {
  if (isSelected) return "rgba(25, 118, 210, 0.1)";
  if (index % 2 === 0) return "rgba(245, 245, 245, 1)";
  return "white";
}

// Add item if absent, remove it if present (selection toggle).
function toggleListItem(list, item) {
  return list.includes(item)
    ? list.filter((existing) => existing !== item)
    : [...list, item];
}

const EvalStudio = () => {
  usePageTitle("Evaluation");
  const dispatch = useDispatch();
  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { matrics } = location.state || {};
  const [tabIndex, setTabIndex] = useState(() => {
    const t = parseInt(searchParams.get("tab"), 10);
    return Number.isFinite(t) && t >= 0 && t <= 3 ? t : 0;
  });
  const [selectedEvaluations, setSelectedEvaluations] = useState([]);
  const [createSuite, setCreateSuite] = useState(false);
  const [viewSuiteList, setViewSuiteList] = useState(false);
  const [suiteRun, setSuiteRun] = useState(false);
  const [questionSets, setQuestionSets] = useState("");
  const [selectedRow, setSelectedRow] = useState(null);
  const [selectedSuiteEvalRow, setSelectedSuiteEvalRow] = useState(null);
  const [evaluationName, setEvaluationName] = useState("");
  const [suiteName, setSuiteName] = useState("");
  const [selectedConnection, setSelectedConnection] = useState("");
  const [editSuite, setEditSuite] = useState(false);
  const [addEvalution, setAddEvalution] = useState(false);
  const [recurrence, setRecurrence] = useState(false);
  const [evalList, setEvalList] = useState(false);
  const [suiteEvalList, setSuiteEvalList] = useState(false);
  const [addTargetSystem, setAddTargetSystem] = useState(false);
  const [registerTargetSystem, setRegisterTargetSystem] = useState(false);
  const [isSuiteCreated, setIsSuiteCreated] = useState(false);
  // ADR-028 Phase 1 §4 — in Evaluation Studio, dev-phase is the default view.
  const [lifecyclePhase, setLifecyclePhase] = useState("development");
  // Evaluation whose Share dialog is open (null = closed).
  const [shareTarget, setShareTarget] = useState(null);
  const [errors, setErrors] = useState({
    evaluationName: "",
    connection: "",
    questionSets: "",
    selectedMetric: "",
  });

  const {
    evaluations: evaluationsRaw,
    connections,
    questionSet,
    evaluationSuiteList: suiteListRaw,
    loading,
    error,
  } = useSelector((state) => state.evaluation);
  const evaluations = Array.isArray(evaluationsRaw) ? evaluationsRaw : [];
  const evaluationSuiteList = Array.isArray(suiteListRaw) ? suiteListRaw : [];

  // name -> invocation URL, shown under each Registered Connection.
  const [connectionUrls, setConnectionUrls] = useState({});
  // name -> saved request body JSON (empty = default body).
  const [connectionBodies, setConnectionBodies] = useState({});

  useEffect(() => {
    dispatch(fetchEvaluation(lifecyclePhase));
  }, [dispatch, lifecyclePhase]);

  // Reload URLs whenever the list is opened or the connection names change
  // (add / delete refresh `connections`).
  useEffect(() => {
    if (!addTargetSystem || registerTargetSystem) return;
    let cancelled = false;
    dispatch(fetchConnectionDetails())
      .unwrap()
      .then((rows) => {
        if (cancelled) return;
        const map = {};
        const bodies = {};
        (Array.isArray(rows) ? rows : []).forEach((r) => {
          if (r && r.name) {
            map[r.name] = r.url || "";
            bodies[r.name] = r.body_template || "";
          }
        });
        setConnectionUrls(map);
        setConnectionBodies(bodies);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dispatch, addTargetSystem, registerTargetSystem, connections]);

  // TEST on a registered connection: the backend calls its invocation URL
  // with the fixed sample agent_inputs and we show the response.
  // DELETE on a registered connection: confirm, delete by name, refresh list.
  // EDIT on a registered connection: change its invocation URL and/or the
  // request body JSON. Saving by the same name updates the existing
  // connection (upsert); the body is sent as-is on Test and evaluations.
  const handleEditConnection = async (name) => {
    const currentUrl = connectionUrls[name] || "";
    const currentBody = connectionBodies[name] || DEFAULT_BODY_TEMPLATE;
    const { value, isConfirmed } = await Swal.fire({
      title: `Edit ${getConnectionLabel(name)}`,
      html:
        '<div style="text-align:left">' +
        '<label for="swal-conn-url" style="font-size:14px">Invocation URL</label>' +
        '<input id="swal-conn-url" data-testid="edit-connection-url" class="swal2-input" style="width:100%;margin:4px 0 12px" placeholder="https://&lt;workspace&gt;/serving-endpoints/&lt;endpoint&gt;/invocations">' +
        '<label for="swal-conn-body" style="font-size:14px">Request Body (JSON)</label>' +
        '<textarea id="swal-conn-body" data-testid="edit-connection-body" class="swal2-textarea" rows="14" style="width:100%;margin:4px 0;font-family:monospace;font-size:12px"></textarea>' +
        '<div style="font-size:12px;color:#666">Placeholders: {{question}}, {{groundtruth}}, {{question_number}}, {{topic_name}}, any ground-truth column, {{request_id}}, {{source}}, {{text_assessments}}, {{retrieval_assessments}}, {{agent_inputs}}, {{agent_inputs_json}}.</div>' +
        "</div>",
      didOpen: (popup) => {
        // Set values via the DOM so URLs/JSON are never parsed as HTML.
        const u = popup?.querySelector?.("#swal-conn-url");
        const b = popup?.querySelector?.("#swal-conn-body");
        if (u) u.value = currentUrl;
        if (b) b.value = currentBody;
      },
      preConfirm: () => {
        const popup = Swal.getPopup();
        const url = (popup.querySelector("#swal-conn-url").value || "").trim();
        const body = popup.querySelector("#swal-conn-body").value || "";
        if (!/^https:\/\/.+/i.test(url)) {
          Swal.showValidationMessage("Enter an https:// invocation URL");
          return false;
        }
        const bodyErr = validateBodyJson(body);
        if (bodyErr) {
          Swal.showValidationMessage(bodyErr);
          return false;
        }
        return { url, body_template: body };
      },
      showCancelButton: true,
      confirmButtonText: "Save",
      width: "56rem",
    });
    if (!isConfirmed || !value) return;
    const newUrl = (value.url || "").trim();
    const newBody = value.body_template;
    if (newUrl === currentUrl && newBody === currentBody) return;
    const action = await dispatch(saveConnection({ name, url: newUrl, body_template: newBody }));
    if (saveConnection.fulfilled.match(action)) {
      setConnectionUrls((prev) => ({ ...prev, [name]: newUrl }));
      setConnectionBodies((prev) => ({
        ...prev,
        [name]: action.payload?.connection?.params?.body_template || newBody,
      }));
      Swal.fire({ icon: "success", title: "Connection updated", timer: 1500, showConfirmButton: false });
    } else {
      Swal.fire({
        icon: "error",
        title: "Update failed",
        text: String(action.payload || action.error?.message || "Unknown error"),
      });
    }
  };

  const handleDeleteConnection = async (name) => {
    const { isConfirmed } = await Swal.fire({
      icon: "warning",
      title: `Delete ${getConnectionLabel(name)}?`,
      text: "Existing evaluation results are kept, but new runs can't use this connection.",
      showCancelButton: true,
      confirmButtonText: "Delete",
      confirmButtonColor: "#d32f2f",
    });
    if (!isConfirmed) return;
    const action = await dispatch(deleteConnection({ name }));
    if (deleteConnection.fulfilled.match(action)) {
      dispatch(fetchConnections());
      if (selectedConnection === name) setSelectedConnection("");
      Swal.fire({ icon: "success", title: "Connection deleted", timer: 1500, showConfirmButton: false });
    } else {
      Swal.fire({
        icon: "error",
        title: "Delete failed",
        text: String(action.payload || action.error?.message || "Unknown error"),
      });
    }
  };

  const handleTestSavedConnection = async (name) => {
    Swal.fire({
      title: `Testing ${getConnectionLabel(name)}...`,
      allowOutsideClick: false,
      didOpen: () => Swal.showLoading(),
    });
    const action = await dispatch(testSavedConnection({ name }));
    if (testSavedConnection.fulfilled.match(action)) {
      const r = action.payload || {};
      const ok = r.status === "ok";
      const body = ok ? r.response : r.error || r.response;
      const meta = [
        r.http_status ? `HTTP ${r.http_status}` : null,
        r.latency_ms ? `${Math.round(r.latency_ms)} ms` : null,
      ].filter(Boolean);
      Swal.fire({
        icon: ok ? "success" : "error",
        title: `${ok ? "Connection test successful" : "Connection test failed"}${meta.length ? ` (${meta.join(", ")})` : ""}`,
        html: `<pre style="text-align:left;white-space:pre-wrap;max-height:60vh;overflow:auto;font-size:12px">${escapeHtml(
          body || JSON.stringify(r.raw, null, 2)
        )}</pre>`,
        width: "60rem",
      });
    } else {
      Swal.fire({
        icon: "error",
        title: "Test failed",
        text: String(action.payload || action.error?.message || "Unknown error"),
      });
    }
  };

  // Open on the phase this deployment writes to, so evaluations created on the
  // prod app are visible without switching the toggle. Falls back to the
  // "development" default already in state if the lookup fails.
  useEffect(() => {
    let cancelled = false;
    dispatch(fetchLifecycleDefault())
      .unwrap()
      .then((phase) => {
        if (!cancelled) setLifecyclePhase(phase);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dispatch]);

  useEffect(() => {
    if (
      ((tabIndex === 1 || tabIndex === 2) && evaluationSuiteList.length === 0) ||
      (tabIndex === 1 && isSuiteCreated)
    ) {
      dispatch(fetchEvalutionSuiteList());
      setIsSuiteCreated(false);
    }
  }, [tabIndex]);

  const handleAddEvaluationButtonClick = () => {
    setAddEvalution(true);
    dispatch(fetchConnections());
    dispatch(fetchQuestionSet());
  };

  const handleAddEvaluation = async () => {
    const newErrors = {
      evaluationName: evaluationName ? "" : "Evaluation name is required",
      connection: selectedConnection ? "" : "Connection is required",
      questionSets: questionSets ? "" : "Question set is required",
      // selectedMetric: selectedMetric ? "" : "Metric is required",
    };

    setErrors(newErrors);

    const hasError = Object.values(newErrors).some((msg) => msg !== "");
    if (hasError) return;

    const payload = {
      connection: selectedConnection,
      evaluation_name: evaluationName,
      user_name: DEFAULT_USER_EMAIL,
      // metrics_type: selectedMetric,
      question_set_id: questionSets,
    };
    const res = await dispatch(saveEvaluation(payload));

    setEvaluationName("");
    setSelectedConnection("");
    setQuestionSets("");

    if (res?.payload?.status === 200) {
      setAddEvalution(false);
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "success",
        title: res?.payload?.data?.message || "Add Evaluation successfully",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
      dispatch(fetchEvaluation(lifecyclePhase));
    } else {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "error",
        title: "Failed to Update collection",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    }
  };

  const handleDeleteEvaluation = async () => {
    const filteredEvalIds = selectedEvaluations.map((item) => item._id);
    const payload = {
      object_id: filteredEvalIds,
    };

    const res = await dispatch(deleteEvaluation(payload));

    if (res.payload.status === "success") {
      setSelectedEvaluations((prev) =>
        prev.filter((item) => !filteredEvalIds.includes(item._id))
      );
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "success",
        title:
          res?.payload?.data?.message || "Deleted Evaluation(s) successfully",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    }
  };

  const handleDeleteEvalSuite = async (item) => {
    const payload = {
      object_id: [item._id],
    };
    const res = await dispatch(deleteEvaluationSuite(payload));

    if (res.payload.data.status === "success") {
      Swal.fire({
        toast: true,
        position: "top-end",
        icon: "success",
        title: res?.payload?.data?.message || "Deleted Eval Suite successfully",
        showConfirmButton: false,
        timer: 3000,
        timerProgressBar: true,
      });
    }
  };

  // iter-192 v2 fix: the previous `!hasEvaluations` guard wasn't enough —
  // when the user lands on tab=2 with an empty evaluations list (legit on
  // a fresh dev phase, or while fetchEvaluation is still pending), the
  // shared state.evaluation.loading flag toggled by *any* thunk in the
  // slice (including fetchEvalutionSuiteList dispatched from
  // SimulationDashboard's mount effect) flipped this branch and
  // unmounted the dashboard. Remount → mount-effect fires 7 fetches →
  // pending sets loading=true again → unmount → loop.
  //
  // The placeholder is only meaningful for the Evaluation tab (tab 0).
  // Tabs 1 (Eval Suite) and 2 (Simulation) own their own loading UI and
  // must NOT be torn down when sibling thunks toggle the shared flag.
  const hasEvaluations = evaluations.length > 0;

  const handleStudioTabChange = (_e, newIndex) => {
    setTabIndex(newIndex);
    const params = new URLSearchParams(searchParams);
    params.set("tab", String(newIndex));
    navigate({ pathname: "/evaluation", search: params.toString() }, { replace: true });
  };

  const suiteWiseEvalutionList = [
    {
      name: "HR Evaluation",
      date: "26/03/2025, 16:00:00",
      system: "LLM Production v1.0",
      questionSet: "Question set 1",
    },
    {
      name: "Marketing Evaluation",
      date: "19/03/2025, 16:00:00",
      system: "LLM QA v2.1",
      questionSet: "Question set 2",
    },
    {
      name: "Product Evaluation",
      date: "15/03/2025, 16:00:00",
      system: "LLM Production v1.0",
      questionSet: "Question set 3",
    },
    {
      name: "Project Evaluation",
      date: "12/03/2025, 16:00:00",
      system: "LLM Production v1.0",
      questionSet: "Question set 4",
    },
  ];

  return (
    <Box>
      <div className=" mx-auto p-6">
        {!viewSuiteList &&
          !suiteRun &&
          !evalList &&
          !addEvalution &&
          !suiteEvalList && (
            <React.Fragment>
              <Box
                sx={{
                  display: "flex",
                  flexDirection: { xs: "column", sm: "column", md: "row" },
                  justifyContent: "space-between",
                  gap: 2,
                }}
              >
                <Box>
                  <Tabs
                    data-testid="tabchange"
                    value={tabIndex}
                    onChange={handleStudioTabChange}
                    variant="scrollable"
                    scrollButtons="auto"
                    className="!min-h-[30px] border border-gray-300 !inline-block rounded-[10px] mt-1.5"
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
                        border: "3px solid #3672a1",
                        borderRadius: "10px",
                        backgroundColor: "#1976d240",
                        color: "#3672a1",
                        fontWeight: "bold",
                      },
                    }}
                  >
                    <Tab label="Evaluation" />
                    <Tab label="Eval Suite" data-testid="eval" />
                    <Tab label="Simulation" />
                    <Tab label="Agentforce Daily Eval" />
                  </Tabs>
                </Box>
                <Box className="mt-1.5" sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                  {tabIndex === 0 && (
                    <LifecyclePhaseToggle
                      value={lifecyclePhase}
                      onChange={setLifecyclePhase}
                    />
                  )}
                  {selectedEvaluations.length > 0 && tabIndex === 0 && (
                    <Button
                      variant="outlined"
                      data-testid="createEvalSuite"
                      className="!me-2"
                      onClick={() => {
                        setCreateSuite(true);
                      }}
                    >
                      Create Eval Suite
                    </Button>
                  )}
                  {tabIndex === 0 && (
                    <Button
                      variant="outlined"
                      className="!me-2"
                      data-testid="createEvaluation"
                      onClick={() => handleAddEvaluationButtonClick()}
                    >
                      Add Evaluation
                    </Button>
                  )}
                  {selectedEvaluations.length > 0 && tabIndex === 0 && (
                    <Button
                      variant="outlined"
                      data-testid="deleteEvaluation"
                      className="!me-2"
                      onClick={() => {
                        handleDeleteEvaluation();
                      }}
                    >
                      Delete Evaluation(s)
                    </Button>
                  )}
                </Box>
              </Box>

              <Box>
                {tabIndex === 0 ? (
                  <Box
                    className="text-center mt-5 flex justify-center "
                    data-testid="evaluation-tab"
                  >
                    <TableContainer component={Paper}>
                      <Table
                        sx={{ minWidth: 650 }}
                        aria-label="evaluation table"
                      >
                        <TableHead>
                          <TableRow>
                            <TableCell className="!font-bold !text-lg" />
                            <TableCell className="!font-bold !text-lg">
                              Evaluation Name
                            </TableCell>
                            <TableCell
                              className="!font-bold !text-lg"
                              align="left"
                            >
                              Date
                            </TableCell>
                            <TableCell
                              className="!font-bold !text-lg"
                              align="left"
                            >
                              Connection
                            </TableCell>
                            <TableCell
                              className="!font-bold !text-lg"
                              align="left"
                            >
                              Question Set Name
                            </TableCell>
                            <TableCell
                              className="!font-bold !text-lg"
                              align="left"
                            >
                              Action
                            </TableCell>
                          </TableRow>
                        </TableHead>

                        <TableBody data-testid="showsuite">
                          {tabIndex === 0 && loading && !hasEvaluations ? (
                            <TableRow>
                              <TableCell colSpan={6}>
                                Loading evaluations...
                              </TableCell>
                            </TableRow>
                          ) : null}
                          {tabIndex === 0 && error && !hasEvaluations ? (
                            <TableRow>
                              <TableCell colSpan={6}>
                                Error:{" "}
                                {typeof error === "string"
                                  ? error
                                  : JSON.stringify(error)}
                              </TableCell>
                            </TableRow>
                          ) : null}
                          {evaluations.map((evalItem, index) => (
                            <TableRow
                              key={evalItem._id || evalItem.evaluation_name}
                              hover
                              onClick={() => {
                                setEvalList(true);
                                setSelectedRow(evalItem);
                              }}
                              sx={{
                                backgroundColor: getEvalRowBackgroundColor(
                                  selectedRow === index,
                                  index
                                ),
                              }}
                              className="cursor-pointer"
                            >
                              <TableCell component="th" scope="row">
                                <Checkbox
                                  data-testid="checkboxChecked"
                                  checked={selectedEvaluations.includes(
                                    evalItem
                                  )}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={() => {
                                    setSelectedEvaluations((prev) =>
                                      toggleListItem(prev, evalItem)
                                    );
                                  }}
                                  sx={{ padding: 0 }}
                                />
                              </TableCell>
                              <TableCell
                                component="th"
                                scope="row"
                                className="capitalize"
                              >
                                {evalItem.evaluation_name}
                              </TableCell>
                              <TableCell align="left">
                                {moment(evalItem.creation_date).format(
                                  "DD/MM/YYYY, h:mm:ss"
                                )}
                              </TableCell>
                              <TableCell align="left" className="capitalize">
                                {getConnectionLabel(evalItem.connection || evalItem.target_system || "")}
                              </TableCell>
                              <TableCell align="left">
                                {evalItem.question_set_id}
                              </TableCell>
                              <TableCell align="left" sx={{ whiteSpace: "nowrap" }}>
                                <Button
                                  variant="contained"
                                  onClick={() => {
                                    setEvalList(true);
                                    setSelectedRow(evalItem);
                                  }}
                                >
                                  Run
                                </Button>
                                {evalItem.access === "shared" ? (
                                  <Tooltip title={`Shared with you by ${evalItem.user_name || "another user"}`}>
                                    <Chip
                                      label="Shared"
                                      size="small"
                                      color="info"
                                      sx={{ ml: 1 }}
                                      data-testid={`shared-chip-${evalItem._id}`}
                                    />
                                  </Tooltip>
                                ) : (
                                  <Tooltip title="Share with users or teams">
                                    <IconButton
                                      size="small"
                                      sx={{ ml: 1 }}
                                      data-testid={`share-evaluation-${evalItem._id}`}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        setShareTarget(evalItem);
                                      }}
                                    >
                                      <ShareIcon fontSize="small" />
                                    </IconButton>
                                  </Tooltip>
                                )}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  </Box>
                ) : (
                  <Box />
                )}
                {/* Monitoring moved to standalone /monitoring route */}
                {tabIndex === 1 ? (
                  <Box sx={{ maxHeight: 450, overflowY: "auto", mt: 5 }}>
                    {evaluationSuiteList?.length > 0 ? (
                      <Table sx={{ width: "100%" }}>
                        <TableHead>
                          <TableRow>
                            <TableCell className="!text-lg !font-semibold">
                              Eval Suite Name
                            </TableCell>
                            <TableCell className="!text-lg !font-semibold ">
                              Action
                            </TableCell>
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {evaluationSuiteList?.map((item, index) => (
                            <TableRow
                              key={item._id || item.suite_name}
                              onClick={() => {
                                setSelectedRow(item);
                              }}
                              sx={{
                                backgroundColor: getEvalRowBackgroundColor(
                                  selectedRow === index,
                                  index
                                ),
                              }}
                            >
                              <TableCell className="!text-base w-full">
                                {item?.suite_name}
                              </TableCell>
                              <TableCell
                                data-testid="editCollection"
                                component="th"
                                scope="row"
                                className="!text-base cursor-pointer w-full !flex justify-center items-center"
                              >
                                <EditIcon
                                  className="mx-2"
                                  onClick={() => {
                                    setEditSuite(true);
                                    setSelectedRow(item);
                                  }}
                                />
                                <Button
                                  variant="outlined"
                                  onClick={() => {
                                    setSuiteRun(true);
                                    setSelectedRow(item);
                                  }}
                                >
                                  Run
                                </Button>
                                <DeleteIcon
                                  className="!text-red-500 text-2xl mx-2"
                                  onClick={() => handleDeleteEvalSuite(item)}
                                />
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    ) : (
                      <Typography sx={{ padding: 2, color: "gray" }}>
                        No Eval Suite found
                      </Typography>
                    )}
                  </Box>
                ) : (
                  <Box />
                )}
              </Box>
            </React.Fragment>
          )}
        {viewSuiteList && !suiteRun && (
          <>
            <Box className="flex items-center my-8">
              <ArrowBackIcon
                onClick={() => {
                  setViewSuiteList(false);
                }}
              />{" "}
              <Typography variant="h5" className="!ms-3">
                {selectedRow?.evaluation_name} Details{" "}
              </Typography>
            </Box>
            <Box className="text-center mt-5 flex justify-center ">
              <TableContainer component={Paper}>
                <Table sx={{ minWidth: 650 }} aria-label="evaluation table">
                  <TableHead>
                    <TableRow>
                      <TableCell className="!font-bold !text-lg">
                        Evaluation Name
                      </TableCell>
                      <TableCell className="!font-bold !text-lg" align="left">
                        Date
                      </TableCell>
                      <TableCell className="!font-bold !text-lg" align="left">
                        Connection
                      </TableCell>
                      <TableCell className="!font-bold !text-lg" align="left">
                        Question Set Name
                      </TableCell>
                      <TableCell className="!font-bold !text-lg" align="left">
                        Action
                      </TableCell>
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {suiteWiseEvalutionList.map((evalItem, index) => (
                      <TableRow
                        key={evalItem._id || evalItem.name || evalItem.evaluation_name}
                        hover
                        onClick={() => {
                          setSuiteEvalList(true);
                          setSelectedSuiteEvalRow(evalItem);
                        }}
                        sx={{
                          backgroundColor: getEvalRowBackgroundColor(
                            selectedRow === index,
                            index
                          ),
                        }}
                        className="cursor-pointer"
                      >
                        <TableCell component="th" scope="row">
                          {evalItem.name}
                        </TableCell>
                        <TableCell align="left">{evalItem.date}</TableCell>
                        <TableCell align="left">{evalItem.system}</TableCell>
                        <TableCell align="left">
                          {evalItem.questionSet}
                        </TableCell>
                        <TableCell align="left">
                          <Button
                            variant="contained"
                            onClick={() => {
                              setSuiteEvalList(true);
                              setSelectedSuiteEvalRow(evalItem);
                              setViewSuiteList(false);
                              setEvalList(false);
                            }}
                          >
                            Run
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            </Box>
            <Box className="text-end my-10">
              <Button variant="outlined" onClick={() => setSuiteRun(true)}>
                Run Eval Suite
              </Button>
            </Box>
          </>
        )}
        {tabIndex === 2 && (
          <Box sx={{ mt: 2 }}>
            {/* iter-192 dbg: outer ErrorBoundary catches mount-time errors
                in SimulationDashboard (e.g. state.simulation deconstruct
                crash, fetch-thunk reducer error) so the panel reports
                what broke instead of going blank. */}
            <SimDashboardErrorBoundary>
              <SimulationDashboard />
            </SimDashboardErrorBoundary>
          </Box>
        )}
        {tabIndex === 3 && (
          <Box sx={{ mt: 2 }}>
            <ErrorBoundary label="Agentforce daily eval failed to mount">
              <AgentforceDailyEval />
            </ErrorBoundary>
          </Box>
        )}
      </div>

      {addEvalution && !addTargetSystem && !registerTargetSystem && (
        <Box
          display="flex"
          data-testid="addEvaluationForm"
          flexDirection="column"
          gap={2}
          mt={1}
          className="mx-50 !mt-8"
        >
          <Box className="flex items-center mb-4">
            <ArrowBackIcon
              onClick={() => setAddEvalution(false)}
              className="cursor-pointer"
            />
            <Typography className="pl-1.5 text-2xl !font-semibold" variant="h6">
              Add Evaluation
            </Typography>
          </Box>
          <FormControl
            size="small"
            sx={{ width: { xs: "100%", sm: "100%" } }}
            my={2}
          >
            <InputLabel id="user-intent-label">Select Question set</InputLabel>
            <Select
              className="!w-full !me-2"
              labelId="user-intent-label"
              value={questionSets}
              label="Select Question set"
              onChange={(e) => {
                setQuestionSets(e.target.value);
                if (errors.questionSets) {
                  setErrors((prev) => ({ ...prev, questionSets: "" }));
                }
              }}
            >
              {questionSet?.map((item) => (
                <MenuItem key={item} value={item}>{item}</MenuItem>
              ))}
            </Select>
            {errors.questionSets && (
              <Typography variant="caption" color="error">
                {errors.questionSets}
              </Typography>
            )}
          </FormControl>
          <TextField
            label="Evaluation Name"
            fullWidth
            size="small"
            value={evaluationName}
            onChange={(e) => {
              setEvaluationName(e.target.value);
              if (errors.evaluationName) {
                setErrors((prev) => ({ ...prev, evaluationName: "" }));
              }
            }}
            error={!!errors.evaluationName}
            helperText={errors.evaluationName}
          />
          <Box display="flex" alignItems="center" gap={1}>
            <FormControl
              size="small"
              sx={{ width: { xs: "100%", sm: "100%" } }}
            >
              <InputLabel id="user-intent-label">
                Select Connection
              </InputLabel>
              <Select
                className="!w-full !me-2"
                labelId="user-intent-label"
                value={selectedConnection}
                label="Select Connection"
                onChange={(e) => {
                  setSelectedConnection(e.target.value);
                  if (errors.connection) {
                    setErrors((prev) => ({ ...prev, connection: "" }));
                  }
                }}
              >
                {connections?.map((item) => (
                  <MenuItem key={item} value={item}>{getConnectionLabel(item)}</MenuItem>
                ))}
              </Select>
              {errors.connection && (
                <Typography variant="caption" color="error">
                  {errors.connection}
                </Typography>
              )}
            </FormControl>

            <IconButton
              data-testid="openRegisteredConnections"
              onClick={() => setAddTargetSystem(true)}
            >
              <SettingsOutlinedIcon />
            </IconButton>
          </Box>

          <Box className="text-end" my={2}>
            <Button
              variant="outlined"
              color="primary"
              onClick={() => handleAddEvaluation()}
            >
              Add Evaluation
            </Button>
          </Box>
        </Box>
      )}
      {addTargetSystem && !registerTargetSystem && (
        <Box sx={{ mx: "auto", mt: 2 }}>
          <Box
            display="flex"
            alignItems="center"
            justifyContent="space-between"
            mb={1.5}
          >
            <IconButton
              onClick={() => setAddTargetSystem(false)}
              className="cursor-pointer"
            >
              <ArrowBackIcon />
            </IconButton>
            <Typography
              variant="h6"
              flexGrow={1}
              className="pl-1.5 !text-2xl !font-semibold"
            >
              Registered Connections
            </Typography>
            <Button
              variant="outlined"
              onClick={() => setRegisterTargetSystem(true)}
            >
              Add
            </Button>
          </Box>

          <List className="border-gray-200 border-2 rounded-2xl !mt-10">
            {connections.length === 0 && (
              <ListItem data-testid="no-connections">
                <ListItemText primary="No connections yet. Click Add and paste a connection name and invocation URL." />
              </ListItem>
            )}
            {connections.map((system, i) => (
              <ListItem
                key={system}
                sx={{
                  bgcolor: i % 2 ? "grey.300" : "transparent",
                }}
              >
                <ListItemText
                  primary={getConnectionLabel(system)}
                  secondary={connectionUrls[system] || null}
                  secondaryTypographyProps={{
                    "data-testid": `connection-url-${system}`,
                    title: connectionUrls[system] || "",
                    sx: { wordBreak: "break-all", fontFamily: "monospace", fontSize: 12 },
                  }}
                  sx={{ mr: 2, minWidth: 0 }}
                />
                <Button
                  variant="contained"
                  size="small"
                  data-testid={`test-connection-${system}`}
                  onClick={() => handleTestSavedConnection(system)}
                >
                  Test
                </Button>
                <IconButton
                  aria-label={`edit ${system}`}
                  color="primary"
                  size="small"
                  sx={{ ml: 1 }}
                  data-testid={`edit-connection-${system}`}
                  onClick={() => handleEditConnection(system)}
                >
                  <EditIcon />
                </IconButton>
                <IconButton
                  aria-label={`delete ${system}`}
                  color="error"
                  size="small"
                  sx={{ ml: 1 }}
                  data-testid={`delete-connection-${system}`}
                  onClick={() => handleDeleteConnection(system)}
                >
                  <DeleteIcon />
                </IconButton>
              </ListItem>
            ))}
          </List>
        </Box>
      )}
      {suiteRun && (
        <EvaluationStudio
          type={"suite"}
          selectedRow={selectedRow}
          setSuiteRun={setSuiteRun}
        />
      )}
      {evalList &&
        !registerTargetSystem &&
        !addTargetSystem &&
        !addEvalution &&
        !viewSuiteList && (
          <EvaluationStudio
            selectedRow={selectedRow}
            matrics={matrics}
            setEvalList={setEvalList}
            type={"EvalutionList"}
          />
        )}

      {suiteEvalList &&
        !evalList &&
        !registerTargetSystem &&
        !addTargetSystem &&
        !addEvalution &&
        !viewSuiteList && (
          <EvaluationStudio
            type={"suiteByEval"}
            selectedRow={selectedSuiteEvalRow}
            setSuiteEvalList={setSuiteEvalList}
          />
        )}

      {registerTargetSystem && (
        <ConnectionTest setRegisterTargetSystem={setRegisterTargetSystem} />
      )}
      {/* Add suite */}
      <CommonModel
        title="Add Suite"
        data-testid="createSuiteModal"
        open={createSuite}
        handleClose={() => setCreateSuite(false)}
        handleSave={async () => {
          const payload = {
            suite_name: suiteName,
            data: selectedEvaluations,
          };
          const res = await dispatch(createEvaluationSuite(payload));
          if (res?.payload?.status === 200) {
            setCreateSuite(false);
            setIsSuiteCreated(true);
            Swal.fire({
              toast: true,
              position: "top-end",
              icon: "success",
              title: "Eval Suite Created Successfully",
              showConfirmButton: false,
              timer: 3000,
              timerProgressBar: true,
            });
          }
        }}
        content={
          <Box className="w-sm">
            <TextField
              placeholder="Suite Name"
              fullWidth
              size="small"
              className="!my-5"
              onChange={(e) => setSuiteName(e.target.value)}
            />
          </Box>
        }
      />
      {/* Edit suite */}
      <EditSuite
        handleClose={() => setEditSuite(false)}
        open={editSuite}
        selectedRow={selectedRow}
      />

      <ScheduleOn
        recurrence={recurrence}
        handleClose={() => setRecurrence(false)}
      />

      <ShareEvaluationDialog
        open={!!shareTarget}
        evaluation={shareTarget}
        onClose={() => setShareTarget(null)}
        onShared={(res) => {
          const n = (res?.shared_with_users?.length || 0) + (res?.shared_with_teams?.length || 0);
          Swal.fire({
            toast: true,
            position: "top-end",
            icon: "success",
            title: n ? `Shared with ${n} user(s)/team(s)` : "Sharing removed",
            showConfirmButton: false,
            timer: 3000,
          });
          dispatch(fetchEvaluation(lifecyclePhase));
        }}
      />
    </Box>
  );
};

export default EvalStudio;

SimDashboardErrorBoundary.propTypes = {
  children: PropTypes.node,
};
