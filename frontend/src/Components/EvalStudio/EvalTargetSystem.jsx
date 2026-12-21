import React, { useState } from "react";
import {
  Typography,
  TextField,
  Button,
  Paper,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Box,
  CircularProgress,
  Tab,
  Tabs,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  IconButton,
  Divider,
  Chip,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";

import {
  Add as AddIcon,
  Delete as DeleteIcon,
  Code as CodeIcon,
  TableView as TableViewIcon,
} from "@mui/icons-material";
import { useDispatch } from "react-redux";
import {
  testConnection,
  saveConnection,
  fetchConnections,
} from "../../Redux/Slice/EvalStudioSlice";
import { DEFAULT_USER_EMAIL } from "../../utils/constants";
import PropTypes from "prop-types";

// Starter template for the Raw JSON body mode. {{prompt}} is replaced by the
// backend with the test Text (and with each question during an evaluation).
const DEFAULT_JSON_BODY = JSON.stringify(
  { messages: [{ role: "user", content: "{{prompt}}" }] },
  null,
  2
);

const jsonBodyError = (raw) => {
  if (!raw.trim()) return "";
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
      return "Body must be a JSON object";
    return "";
  } catch (e) {
    return `Invalid JSON: ${e.message}`;
  }
};

const headerRowKey = (row, index) => `header-${index}-${row.key || "empty"}`;
const paramRowKey = (row, index) => `param-${index}-${row.key || "empty"}`;

const ConnectionTest = ({ setRegisterTargetSystem: setRegisterTargetSystemProp }) => {
  const navigateBack = setRegisterTargetSystemProp || (() => window.history.back());
  const dispatch = useDispatch();

  const [connectionConfig, setConnectionConfig] = useState({
    name: "",
    apiEndpoint: "",
    inputConfig: "",
    outputConfig: "",
  });

  const handleConnectionChange = (e) => {
    const { name, value } = e.target;
    setConnectionConfig({ ...connectionConfig, [name]: value });
  };

  const [method2, setMethod2] = useState("POST");
  const [response, setResponse] = useState(null);
  const [loading, setLoading] = useState(false);
  const [tabValue2, setTabValue2] = useState(0);
  const [resTabValue, setResTabValue] = useState(0);
  const [headers2, setHeaders2] = useState([
    { key: "Authorization", value: "Bearer config.api_key" },
    { key: "Content-Type", value: "application/json" },
  ]);
  const [queryParams2, setQueryParams2] = useState([{ key: "", value: "" }]);
  const [responseView2, setResponseView2] = useState("pretty");
  const [bodyData, setBodyData] = useState({
    channel_id: "config.api_key",
    user_id: "example.user",
    user_full_name: "Example User",
    user_email: DEFAULT_USER_EMAIL,
    text: "What factors affect the amount of city or local income tax withholding?",
    authorization_token: "config.aisera_authorization",
    url: "https://example.chatbot.example.com/api/receive",
  });

  const [authType, setAuthType] = useState("bearer");
  const [authBasic, setAuthBasic] = useState({ username: "", password: "" });
  const [authOAuth2, setAuthOAuth2] = useState({ token: "" });
  const [authNTLM, setAuthNTLM] = useState({
    username: "",
    password: "",
    domain: "",
  });
  const [authAWS, setAuthAWS] = useState({
    accessKey: "",
    secretKey: "",
    region: "",
  });

  const handleBodyChange = (field, value) => {
    setBodyData((prev) => ({
      ...prev,
      [field]: value,
    }));
  };

  const handleResponseChange = (event, newValue) => {
    setResTabValue(newValue);
  };

  const handleMethodChange = (event) => {
    setMethod2(event.target.value);
  };

  const handleTabChange = (event, newValue) => {
    setTabValue2(newValue);
  };

  const handleHeaderChange = (index, field, value) => {
    const newHeaders = [...headers2];
    newHeaders[index][field] = value;
    setHeaders2(newHeaders);
  };

  const addHeader = () => {
    setHeaders2([...headers2, { key: "", value: "" }]);
  };

  const removeHeader = (index) => {
    const newHeaders = headers2.filter((_, i) => i !== index);
    setHeaders2(newHeaders);
  };

  const handleParamChange = (index, field, value) => {
    const newParams = [...queryParams2];
    newParams[index][field] = value;
    setQueryParams2(newParams);
  };

  const addParam = () => {
    setQueryParams2([...queryParams2, { key: "", value: "" }]);
  };

  const removeParam = (index) => {
    const newParams = queryParams2.filter((_, i) => i !== index);
    setQueryParams2(newParams);
  };

  const handleAuthTypeChange = (event) => {
    setAuthType(event.target.value);
  };

  const handleBasicAuthChange = (field, value) => {
    setAuthBasic({ ...authBasic, [field]: value });
  };

  const handleOAuth2Change = (field, value) => {
    setAuthOAuth2({ ...authOAuth2, [field]: value });
  };

  const handleNTLMChange = (field, value) => {
    setAuthNTLM({ ...authNTLM, [field]: value });
  };

  const handleAWSChange = (field, value) => {
    setAuthAWS({ ...authAWS, [field]: value });
  };
  const [saving, setSaving] = useState(false);
  const [bodyMode, setBodyMode] = useState("aisera"); // "aisera" | "json"
  const [rawBody, setRawBody] = useState(DEFAULT_JSON_BODY);
  const [responsePath, setResponsePath] = useState("");
  const rawBodyError = bodyMode === "json" ? jsonBodyError(rawBody) : "";

  // Single payload shape for both /test_connection and /save_connection.
  const buildConnectionPayload = () => {
    let authValue = "";
    if (authType === "bearer") authValue = bodyData.authorization_token;
    else if (authType === "oauth2") authValue = authOAuth2.token;
    else if (authType === "basic" && authBasic.username)
      authValue = `${authBasic.username}:${authBasic.password}`;
    if (bodyMode === "json") {
      // Only the raw body is sent; the Aisera fields are ignored.
      return {
        name: connectionConfig.name.trim(),
        url: bodyData.url,
        text: bodyData.text,
        method: method2,
        headers: headers2,
        query_params: queryParams2,
        auth_type: authType,
        auth_value: authValue,
        body: rawBody,
        response_path: responsePath.trim(),
      };
    }
    return {
      ...bodyData,
      name: connectionConfig.name.trim(),
      method: method2,
      headers: headers2,
      query_params: queryParams2,
      auth_type: authType,
      auth_value: authValue,
    };
  };

  const handleSaveConnection = async () => {
    if (!connectionConfig.name.trim()) {
      alert("Please enter a Connection Name.");
      return;
    }
    if (!bodyData.url.trim()) {
      alert("Please enter the endpoint URL.");
      return;
    }
    if (rawBodyError) {
      alert(`Fix the request body first. ${rawBodyError}`);
      return;
    }
    setSaving(true);
    try {
      const action = await dispatch(saveConnection(buildConnectionPayload()));
      if (saveConnection.fulfilled.match(action)) {
        dispatch(fetchConnections());
        alert(
          `Connection "${connectionConfig.name.trim()}" saved. Select it under Select Connection when adding an evaluation.`
        );
        navigateBack(false);
      } else {
        alert(`Save failed: ${action.payload || "unknown error"}`);
      }
    } finally {
      setSaving(false);
    }
  };

  const handleTestRequest = async () => {
    setLoading(true);
    setResponse(null);

    if (!bodyData.url.trim() || !bodyData.text.trim()) {
      alert("Please enter the endpoint URL and a test Text.");
      setLoading(false);
      return;
    }
    if (rawBodyError) {
      alert(`Fix the request body first. ${rawBodyError}`);
      setLoading(false);
      return;
    }

    try {
      const action = await dispatch(testConnection(buildConnectionPayload()));

      if (testConnection.fulfilled.match(action)) {
        const res = action.payload;
        // The backend proxy always answers 200; the target endpoint's real
        // status is in data.http_status (absent on transport errors).
        const upstream = res?.data || {};
        const failed = upstream.status && upstream.status !== "ok";
        const upstreamStatus =
          upstream.http_status ?? (failed ? "Error" : res?.status);
        setResponse({
          status: upstreamStatus,
          // Proxy's "OK" text would be misleading next to an upstream code.
          statusText:
            upstream.http_status != null || failed ? "" : res?.statusText,
          headers: res?.headers,
          data: res?.data?.response,
          requestHeaders: res?.requestHeaders,
        });
      } else if (testConnection.rejected.match(action)) {
        const err = action.payload;
        setResponse({
          status: err.status,
          statusText: err.statusText,
          headers: err.headers,
          data: err.data,
          requestHeaders: err.requestHeaders,
        });
      }
    } catch (e) {
      setResponse({
        status: "Error",
        statusText: e.message,
        headers: {},
        data: null,
        requestHeaders: {},
      });
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Box className="flex items-center !mb-4">
        <IconButton
          onClick={() => navigateBack(false)}
          className="cursor-pointer"
        >
          <ArrowBackIcon />
        </IconButton>
        <Typography
          variant="h6"
          gutterBottom
          className="pl-1.5 text-2xl !font-semibold"
        >
          Test Connection
        </Typography>
      </Box>

      <TextField
        fullWidth
        size="small"
        label="Connection Name"
        name="name"
        value={connectionConfig.name}
        onChange={handleConnectionChange}
        required
      />

      <Box sx={{ flexGrow: 1, margin: "30px 0" }}>
        <Paper elevation={3} sx={{ p: 2, mb: 2 }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 2, mb: 2 }}>
            <FormControl sx={{ minWidth: 120 }}>
              <InputLabel id="method-label">Method</InputLabel>
              <Select
                labelId="method-label"
                value={method2}
                label="Method"
                size="small"
                onChange={handleMethodChange}
              >
                <MenuItem value="GET">GET</MenuItem>
                <MenuItem value="POST">POST</MenuItem>
                <MenuItem value="PUT">PUT</MenuItem>
                <MenuItem value="PATCH">PATCH</MenuItem>
                <MenuItem value="DELETE">DELETE</MenuItem>
              </Select>
            </FormControl>
            
            <TextField
              fullWidth
              size="small"
              value={bodyData.url}
              onChange={(e) => handleBodyChange("url", e.target.value)}
              placeholder="Enter Url"
            />
            <Button
              variant="contained"
              color="primary"
              onClick={handleTestRequest}
              disabled={loading}
              className="!pl-4"
            >
              {loading ? "Testing..." : "Test"}
            </Button>
          </Box>

          <Tabs value={tabValue2} onChange={handleTabChange}>
            <Tab label="Headers" />
            <Tab label="Params" />
            <Tab label="Body" />
            <Tab label="Auth" />
          </Tabs>

          <Divider />

          <Box sx={{ mt: 2 }}>
            {tabValue2 === 0 && (
              <Box>
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Key</TableCell>
                        <TableCell>Value</TableCell>
                        <TableCell width={50}></TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {headers2.map((header, index) => (
                        <TableRow key={headerRowKey(header, index)}>
                          <TableCell>
                            <TextField
                              fullWidth
                              size="small"
                              value={header.key}
                              onChange={(e) =>
                                handleHeaderChange(index, "key", e.target.value)
                              }
                              placeholder="Header name"
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              fullWidth
                              size="small"
                              value={header.value}
                              onChange={(e) =>
                                handleHeaderChange(
                                  index,
                                  "value",
                                  e.target.value
                                )
                              }
                              placeholder="Header value"
                            />
                          </TableCell>
                          <TableCell>
                            <IconButton onClick={() => removeHeader(index)}>
                              <DeleteIcon fontSize="small" />
                            </IconButton>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
                <Button
                  startIcon={<AddIcon />}
                  onClick={addHeader}
                  sx={{ mt: 1 }}
                >
                  Add Header
                </Button>
              </Box>
            )}

            {tabValue2 === 1 && (
              <Box>
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Key</TableCell>
                        <TableCell>Value</TableCell>
                        <TableCell width={50}></TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {queryParams2.map((param, index) => (
                        <TableRow key={paramRowKey(param, index)}>
                          <TableCell>
                            <TextField
                              fullWidth
                              size="small"
                              value={param.key}
                              onChange={(e) =>
                                handleParamChange(index, "key", e.target.value)
                              }
                              placeholder="Parameter name"
                            />
                          </TableCell>
                          <TableCell>
                            <TextField
                              fullWidth
                              size="small"
                              value={param.value}
                              onChange={(e) =>
                                handleParamChange(
                                  index,
                                  "value",
                                  e.target.value
                                )
                              }
                              placeholder="Parameter value"
                            />
                          </TableCell>
                          <TableCell>
                            <IconButton onClick={() => removeParam(index)}>
                              <DeleteIcon fontSize="small" />
                            </IconButton>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TableContainer>
                <Button
                  startIcon={<AddIcon />}
                  onClick={addParam}
                  sx={{ mt: 1 }}
                >
                  Add Parameter
                </Button>
              </Box>
            )}

            {tabValue2 === 2 && (
              <Box>
                <FormControl size="small" sx={{ mb: 2, minWidth: 260 }}>
                  <InputLabel>Body Type</InputLabel>
                  <Select
                    value={bodyMode}
                    label="Body Type"
                    onChange={(e) => setBodyMode(e.target.value)}
                  >
                    <MenuItem value="aisera">Aisera fields</MenuItem>
                    <MenuItem value="json">Raw JSON</MenuItem>
                  </Select>
                </FormControl>

                {bodyMode === "json" && (
                  <Box sx={{ display: "flex", flexDirection: "column", gap: 2 }}>
                    <TextField
                      fullWidth
                      multiline
                      minRows={8}
                      label="Request Body (JSON)"
                      value={rawBody}
                      onChange={(e) => setRawBody(e.target.value)}
                      error={Boolean(rawBodyError)}
                      helperText={
                        rawBodyError ||
                        "Put {{prompt}} where the question should go. Without it, the question is added as a top-level \"prompt\" field."
                      }
                      InputProps={{ sx: { fontFamily: "monospace" } }}
                    />
                    <TextField
                      fullWidth
                      size="small"
                      label="Response Path"
                      value={responsePath}
                      onChange={(e) => setResponsePath(e.target.value)}
                      placeholder="e.g. choices.0.message.content"
                      helperText="Dotted path to the answer in the JSON response (numbers index into lists). Leave blank to auto-detect response/text/answer/output/message/content."
                    />
                    <TextField
                      fullWidth
                      size="small"
                      label="Test Text"
                      value={bodyData.text}
                      onChange={(e) => handleBodyChange("text", e.target.value)}
                      placeholder="Sample question used by TEST"
                      helperText="Replaces {{prompt}} when you click TEST. During an evaluation each question is used instead."
                    />
                  </Box>
                )}

                {bodyMode === "aisera" && (
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>Key</TableCell>
                        <TableCell>Value</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      <TableRow>
                        <TableCell>Channel Id</TableCell>
                        <TableCell>
                          <TextField
                            fullWidth
                            size="small"
                            value={bodyData.channel_id}
                            onChange={(e) =>
                              handleBodyChange("channel_id", e.target.value)
                            }
                            placeholder="Enter Channel Id"
                          />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>User Id</TableCell>
                        <TableCell>
                          <TextField
                            fullWidth
                            size="small"
                            value={bodyData.user_id}
                            onChange={(e) =>
                              handleBodyChange("user_id", e.target.value)
                            }
                            placeholder="Enter User Id"
                          />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>User Full Name</TableCell>
                        <TableCell>
                          <TextField
                            fullWidth
                            size="small"
                            value={bodyData.user_full_name}
                            onChange={(e) =>
                              handleBodyChange("user_full_name", e.target.value)
                            }
                            placeholder="Enter User Full Name"
                          />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>User Email</TableCell>
                        <TableCell>
                          <TextField
                            fullWidth
                            size="small"
                            value={bodyData.user_email}
                            onChange={(e) =>
                              handleBodyChange("user_email", e.target.value)
                            }
                            placeholder="Enter User Email"
                          />
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Text</TableCell>
                        <TableCell>
                          <TextField
                            fullWidth
                            size="small"
                            value={bodyData.text}
                            onChange={(e) =>
                              handleBodyChange("text", e.target.value)
                            }
                            placeholder="Enter Text"
                          />
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </TableContainer>
                )}
              </Box>
            )}

            {tabValue2 === 3 && (
              <Box>
                <FormControl fullWidth sx={{ mb: 2 }}>
                  <InputLabel>Authentication Type</InputLabel>
                  <Select
                    value={authType}
                    onChange={handleAuthTypeChange}
                    label="Authentication Type"
                  >
                    <MenuItem value="none">None</MenuItem>
                    <MenuItem value="basic">Basic Auth</MenuItem>
                    <MenuItem value="bearer">Bearer Token</MenuItem>
                    <MenuItem value="oauth2">OAuth 2.0</MenuItem>
                    <MenuItem value="ntlm">NTLM</MenuItem>
                    <MenuItem value="aws">AWS Signature</MenuItem>
                  </Select>
                </FormControl>

                {authType === "basic" && (
                  <Box>
                    <TextField
                      fullWidth
                      label="Username"
                      value={authBasic.username}
                      onChange={(e) =>
                        handleBasicAuthChange("username", e.target.value)
                      }
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label="Password"
                      type="password"
                      value={authBasic.password}
                      onChange={(e) =>
                        handleBasicAuthChange("password", e.target.value)
                      }
                    />
                  </Box>
                )}

                {authType === "bearer" && (
                  <TextField
                    fullWidth
                    label="Bearer Token"
                    value={bodyData.authorization_token}
                    onChange={(e) =>
                      handleBodyChange("authorization_token", e.target.value)
                    }
                  />
                )}

                {authType === "oauth2" && (
                  <TextField
                    fullWidth
                    label="OAuth 2.0 Token"
                    value={authOAuth2.token}
                    onChange={(e) =>
                      handleOAuth2Change("token", e.target.value)
                    }
                  />
                )}

                {authType === "ntlm" && (
                  <Box>
                    <TextField
                      fullWidth
                      label="Username"
                      value={authNTLM.username}
                      onChange={(e) =>
                        handleNTLMChange("username", e.target.value)
                      }
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label="Password"
                      type="password"
                      value={authNTLM.password}
                      onChange={(e) =>
                        handleNTLMChange("password", e.target.value)
                      }
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label="Domain"
                      value={authNTLM.domain}
                      onChange={(e) =>
                        handleNTLMChange("domain", e.target.value)
                      }
                    />
                  </Box>
                )}

                {authType === "aws" && (
                  <Box>
                    <TextField
                      fullWidth
                      label="Access Key"
                      value={authAWS.accessKey}
                      onChange={(e) =>
                        handleAWSChange("accessKey", e.target.value)
                      }
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label="Secret Key"
                      type="password"
                      value={authAWS.secretKey}
                      onChange={(e) =>
                        handleAWSChange("secretKey", e.target.value)
                      }
                      sx={{ mb: 2 }}
                    />
                    <TextField
                      fullWidth
                      label="Region"
                      value={authAWS.region}
                      onChange={(e) =>
                        handleAWSChange("region", e.target.value)
                      }
                    />
                  </Box>
                )}
              </Box>
            )}
          </Box>
        </Paper>

        {loading ? (
          <Paper
            elevation={3}
            sx={{ p: 2 }}
            className="flex justify-center py-2.5"
          >
            <CircularProgress size="3rem" />
          </Paper>
        ) : (
          response && (
            <Paper elevation={3} sx={{ p: 2 }}>
              <Box
                sx={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  mb: 2,
                }}
              >
                <Box>
                  <Chip
                    label={`Status: ${response.status} ${response.statusText}`}
                    color={
                      response.status >= 200 && response.status < 300
                        ? "success"
                        : "error"
                    }
                  />
                </Box>
                <Box>
                  <IconButton
                    onClick={() => setResponseView2("pretty")}
                    color={responseView2 === "pretty" ? "primary" : "default"}
                  >
                    <CodeIcon />
                  </IconButton>
                  <IconButton
                    onClick={() => setResponseView2("raw")}
                    color={responseView2 === "raw" ? "primary" : "default"}
                  >
                    <TableViewIcon />
                  </IconButton>
                </Box>
              </Box>

              <Tabs value={resTabValue} onChange={handleResponseChange}>
                <Tab label="Body" />
                <Tab label="Headers" />
              </Tabs>

              <Divider />
              {resTabValue === 0 && (
                <Box sx={{ mt: 2 }}>
                  <Box className="border-2 !border-neutral-300 p-3">
                    <div dangerouslySetInnerHTML={{ __html: response?.data }} />
                  </Box>
                </Box>
              )}

              {resTabValue === 1 && response.headers && (
                <Box sx={{ mt: 2 }}>
                  <Typography variant="h6" gutterBottom>
                    Response Headers
                  </Typography>
                  <TableContainer>
                    <Table size="small">
                      <TableHead>
                        <TableRow>
                          <TableCell>Key</TableCell>
                          <TableCell>Value</TableCell>
                        </TableRow>
                      </TableHead>
                      <TableBody>
                        {Object.entries(response.headers).map(
                          ([key, value]) => (
                            <TableRow key={key}>
                              <TableCell>{key}</TableCell>
                              <TableCell>{value}</TableCell>
                            </TableRow>
                          )
                        )}
                      </TableBody>
                    </Table>
                  </TableContainer>
                </Box>
              )}
            </Paper>
          )
        )}
      </Box>
      <Box className="text-end" sx={{ display: "flex", justifyContent: "flex-end", gap: 1 }}>
        <Button
          variant="outlined"
          onClick={() => navigateBack(false)}
        >
          Done
        </Button>
        <Button
          variant="contained"
          onClick={handleSaveConnection}
          disabled={saving || !connectionConfig.name.trim()}
        >
          {saving ? "Saving..." : "Save Connection"}
        </Button>
      </Box>
    </>
  );
};

export default ConnectionTest;
// Deprecated alias for backward compatibility
export { ConnectionTest as EvalTargetSystem };

ConnectionTest.propTypes = {
  setRegisterTargetSystem: PropTypes.func,
};
