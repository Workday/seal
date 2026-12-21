import React, { useState } from "react";
import {
  Typography,
  TextField,
  Button,
  Paper,
  Box,
  CircularProgress,
  IconButton,
  Alert,
  AlertTitle,
} from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import { useDispatch } from "react-redux";
import {
  testConnection,
  saveConnection,
  fetchConnections,
  fetchConnectionSchema,
} from "../../Redux/Slice/EvalStudioSlice";
import PropTypes from "prop-types";

// Add connection = name + Model Serving invocation URL + request body JSON.
// The JSON the user enters is stored with the connection and sent as-is
// (same shape) on Test and on every evaluation call; only {{placeholders}}
// are filled in. Auth is Bearer <seal-databricks-secrets/databricks-api-key>,
// resolved on the server.
export const SAMPLE_AGENT_INPUTS = {
  request_id: "1",
  source: "random_source",
  text_assessments: "text_assessments",
  retrieval_assessments: "retrieval_assessments",
};

// Mirrors serving_endpoint_client.DEFAULT_BODY_TEMPLATE.
export const DEFAULT_BODY_TEMPLATE = JSON.stringify(
  {
    dataframe_split: {
      index: [0],
      columns: ["input", "custom_inputs"],
      data: [
        [
          [{ role: "user", content: "{{agent_inputs_json}}" }],
          {
            request_id: "{{request_id}}",
            source: "{{source}}",
            text_assessments: "{{text_assessments}}",
            retrieval_assessments: "{{retrieval_assessments}}",
          },
        ],
      ],
    },
  },
  null,
  2
);

export const validateBodyJson = (text) => {
  if (!text || !text.trim()) return "Request body JSON is required";
  try {
    const parsed = JSON.parse(text);
    if (parsed === null || typeof parsed !== "object")
      return "Request body must be a JSON object or array";
    return null;
  } catch (e) {
    return `Invalid JSON: ${e.message}`;
  }
};

// A body without {{placeholders}} sends identical data for every GT row.
export const isStaticBody = (text) => !/\{\{\s*[A-Za-z0-9_.-]+\s*(\|[^}]*)?\}\}/.test(text || "");

// {{...}} that is not a variable name (e.g. {{what is the product}}) is sent as plain text.
export const literalBraces = (text) =>
  ((text || "").match(/\{\{[^{}]*\}\}/g) || []).filter(
    (m) => !/^\{\{\s*[A-Za-z0-9_.-]+\s*(\|[^}]*)?\}\}$/.test(m)
  );

const URL_PATTERN = /^https:\/\/.+/i;

const ServingConnectionForm = ({ setRegisterTargetSystem }) => {
  const navigateBack = setRegisterTargetSystem
    ? () => setRegisterTargetSystem(false)
    : () => window.history.back();
  const dispatch = useDispatch();
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [bodyTemplate, setBodyTemplate] = useState(DEFAULT_BODY_TEMPLATE);
  const [testQuestion, setTestQuestion] = useState("");
  const [errors, setErrors] = useState({});
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState(null);
  const [message, setMessage] = useState(null);
  const [schemaInfo, setSchemaInfo] = useState(null);
  const [loadingSchema, setLoadingSchema] = useState(false);

  // Read the endpoint's input fields and pre-fill a body with the required
  // fields and {{question}} in the text field.
  const handleGenerate = async () => {
    if (!URL_PATTERN.test(url.trim())) {
      setErrors((e) => ({ ...e, url: "Paste the endpoint invocation URL first" }));
      return;
    }
    setLoadingSchema(true);
    const action = await dispatch(fetchConnectionSchema({ url: url.trim() }));
    setLoadingSchema(false);
    const data = fetchConnectionSchema.fulfilled.match(action) ? action.payload : null;
    if (data?.found && data.suggested_template) {
      setBodyTemplate(data.suggested_template);
      setSchemaInfo(data);
    } else {
      setSchemaInfo({ found: false, message: data?.message || String(action.payload || "Schema not available") });
    }
  };

  const validate = (needName) => {
    const next = {};
    if (needName && !name.trim()) next.name = "Connection name is required";
    if (!URL_PATTERN.test(url.trim()))
      next.url = "Paste the endpoint invocation URL (https://.../serving-endpoints/<name>/invocations)";
    const bodyErr = validateBodyJson(bodyTemplate);
    if (bodyErr) next.body = bodyErr;
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleTest = async () => {
    if (!validate(false)) return;
    setTesting(true);
    setResult(null);
    setMessage(null);
    const payload = { name: name.trim(), url: url.trim(), body_template: bodyTemplate };
    if (testQuestion.trim()) payload.test_question = testQuestion.trim();
    const action = await dispatch(testConnection(payload));
    setTesting(false);
    if (testConnection.fulfilled.match(action)) {
      setResult(action.payload?.data || {});
    } else {
      const p = action.payload;
      const detail = p && typeof p === "object" ? p.detail || JSON.stringify(p) : p;
      setResult({ status: "error", error: String(detail || action.error?.message || "Request failed") });
    }
  };

  const handleSave = async () => {
    if (!validate(true)) return;
    setSaving(true);
    setMessage(null);
    const action = await dispatch(
      saveConnection({ name: name.trim(), url: url.trim(), body_template: bodyTemplate })
    );
    setSaving(false);
    if (saveConnection.fulfilled.match(action)) {
      dispatch(fetchConnections());
      const warns = action.payload?.warnings || [];
      setMessage({
        ok: true,
        text: `Connection "${name.trim()}" saved.${warns.length ? " Warning: " + warns.join(" ") : ""}`,
      });
    } else {
      setMessage({ ok: false, text: String(action.payload || "Save failed") });
    }
  };

  const ok = result?.status === "ok";

  return (
    <Box sx={{ mx: "auto", mt: 2 }}>
      <Box display="flex" alignItems="center" mb={2}>
        <IconButton onClick={navigateBack} aria-label="back">
          <ArrowBackIcon />
        </IconButton>
        <Typography variant="h6" className="pl-1.5 !text-2xl !font-semibold">
          Add Connection
        </Typography>
      </Box>

      <Paper variant="outlined" sx={{ p: 3, borderRadius: 3 }}>
        <Box display="flex" flexDirection="column" gap={2}>
          <TextField
            label="Connection Name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            error={!!errors.name}
            helperText={errors.name}
            inputProps={{ "data-testid": "connection-name" }}
            fullWidth
          />
          <TextField
            label="Invocation URL"
            placeholder="https://<workspace>/serving-endpoints/<endpoint>/invocations"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            error={!!errors.url}
            helperText={errors.url}
            inputProps={{ "data-testid": "connection-url" }}
            fullWidth
          />
          <TextField
            label="Request Body (JSON)"
            value={bodyTemplate}
            onChange={(e) => setBodyTemplate(e.target.value)}
            error={!!errors.body}
            helperText={
              errors.body ||
              "This exact JSON is sent to the endpoint on Test and during evaluations. Use {{question}}, {{groundtruth}}, {{question_number}}, {{topic_name}}, any ground-truth column, {{request_id}}, {{source}}, {{text_assessments}}, {{retrieval_assessments}}, {{agent_inputs}} or {{agent_inputs_json}} as placeholders; {{name|fallback}} sets a default."
            }
            multiline
            minRows={8}
            maxRows={24}
            inputProps={{ "data-testid": "connection-body", style: { fontFamily: "monospace", fontSize: 12 } }}
            fullWidth
          />
          {isStaticBody(bodyTemplate) && !validateBodyJson(bodyTemplate) && (
            <Alert severity="warning" data-testid="static-body-warning">
              This body has no placeholders. Test sends it exactly as written; during
              evaluations each row&apos;s question is put into the endpoint&apos;s text field
              automatically and all other values stay fixed. Put &quot;{"{{question}}"}&quot; in the
              field that should carry the question (for example &quot;query&quot;) to choose it yourself.
            </Alert>
          )}
          {literalBraces(bodyTemplate).length > 0 && (
            <Alert severity="info" data-testid="literal-braces-info">
              {literalBraces(bodyTemplate).join(", ")} is not a placeholder, so it is sent as plain
              text without the braces. Placeholders are variable names such as {"{{question}}"}; to
              ask a fixed question, write it without braces.
            </Alert>
          )}
          <Box display="flex" justifyContent="space-between" alignItems="center">
            <Typography variant="body2" color="text.secondary">
              Auth: Authorization: Bearer token from secret
              seal-databricks-secrets/databricks-api-key. Test fills
              placeholders with the sample values below.
            </Typography>
            <Box display="flex" gap={1}>
              <Button size="small" onClick={handleGenerate} disabled={loadingSchema} data-testid="generate-body">
                {loadingSchema ? <CircularProgress size={16} /> : "Generate from endpoint"}
              </Button>
              <Button size="small" onClick={() => setBodyTemplate(DEFAULT_BODY_TEMPLATE)} data-testid="reset-body">
                Reset to default
              </Button>
            </Box>
          </Box>
          {schemaInfo && (
            <Alert severity={schemaInfo.found ? "info" : "warning"} data-testid="schema-info">
              {schemaInfo.found
                ? `Endpoint inputs: ${(schemaInfo.fields || [])
                    .map((f) => `${f.name} (${f.type}${f.required ? ", required" : ""})`)
                    .join(", ")}`
                : schemaInfo.message}
            </Alert>
          )}
          <Typography variant="caption" color="text.secondary">
            Required endpoint fields missing from the body are filled from each ground-truth row
            automatically; a body without placeholders gets the row&apos;s question in its text field.
          </Typography>
          <Box
            component="pre"
            sx={{ m: 0, p: 1.5, bgcolor: "grey.100", borderRadius: 1, fontSize: 12 }}
          >
            {JSON.stringify(SAMPLE_AGENT_INPUTS, null, 2)}
          </Box>
          <TextField
            label="Test question"
            placeholder="e.g. What is the product?"
            value={testQuestion}
            onChange={(e) => setTestQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") handleTest();
            }}
            helperText="Sent as {{question}} when you click Test (if the body has no placeholders, it goes into the endpoint's text field). Only used for Test, not saved. Leave empty to use the sample value."
            inputProps={{ "data-testid": "test-question" }}
            fullWidth
          />
          <Box display="flex" gap={2} justifyContent="flex-end">
            <Button
              variant="outlined"
              onClick={handleTest}
              disabled={testing}
              data-testid="test-new-connection"
            >
              {testing ? <CircularProgress size={20} /> : "Test"}
            </Button>
            <Button
              variant="contained"
              onClick={handleSave}
              disabled={saving}
              data-testid="save-connection"
            >
              {saving ? <CircularProgress size={20} color="inherit" /> : "Save Connection"}
            </Button>
          </Box>
          {message && (
            <Typography color={message.ok ? "success.main" : "error"} data-testid="save-message">
              {message.text}
            </Typography>
          )}
          {result && (
            <Alert
              severity={ok ? "success" : "error"}
              data-testid="test-result"
              sx={{ "& .MuiAlert-message": { width: "100%", minWidth: 0 } }}
            >
              <AlertTitle data-testid="test-result-title">
                {ok ? "Connection test successful" : "Connection test failed"}
                {[
                  result.http_status ? `HTTP ${result.http_status}` : null,
                  result.latency_ms ? `${Math.round(result.latency_ms)} ms` : null,
                ].filter(Boolean).length
                  ? ` (${[
                      result.http_status ? `HTTP ${result.http_status}` : null,
                      result.latency_ms ? `${Math.round(result.latency_ms)} ms` : null,
                    ].filter(Boolean).join(", ")})`
                  : ""}
              </AlertTitle>
              {(result.adjustments || []).map((a) => (
                <Typography key={a} variant="caption" display="block" color="info.main" data-testid="test-result-adjustment">
                  Auto-filled: {a}
                </Typography>
              ))}
              {(result.warnings || []).map((w) => (
                <Typography key={w} variant="caption" display="block" color="warning.main" data-testid="test-result-warning">
                  Warning: {w}
                </Typography>
              ))}
              <Typography variant="caption" display="block">
                Sent request body:
              </Typography>
              <Box component="pre" data-testid="test-result-request" sx={{ m: 0, mb: 1, fontSize: 12, whiteSpace: "pre-wrap", maxHeight: "30vh", overflow: "auto" }}>
                {result.request ? JSON.stringify(result.request, null, 2) : "(not sent)"}
              </Box>
              <Typography variant="caption" display="block">
                {ok ? "Endpoint response:" : "Error:"}
              </Typography>
              <Box
                component="pre"
                data-testid="test-result-body"
                sx={{ m: 0, whiteSpace: "pre-wrap", wordBreak: "break-word", maxHeight: "50vh", overflow: "auto", fontSize: 12 }}
              >
                {ok
                  ? result.response || JSON.stringify(result.raw, null, 2)
                  : result.error || JSON.stringify(result.raw, null, 2)}
              </Box>
            </Alert>
          )}
        </Box>
      </Paper>
    </Box>
  );
};

export default ServingConnectionForm;

ServingConnectionForm.propTypes = {
  setRegisterTargetSystem: PropTypes.func,
};
