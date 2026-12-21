import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import thunk from "redux-thunk";
import configureMockStore from "redux-mock-store";
import axios from "axios";
import ServingConnectionForm, {
  SAMPLE_AGENT_INPUTS,
  DEFAULT_BODY_TEMPLATE,
  validateBodyJson,
  isStaticBody,
} from "./ServingConnectionForm";

vi.mock("axios");

const URL = "https://ws.cloud.databricks.com/serving-endpoints/aa-discovery-agent/invocations";
const mockStore = configureMockStore([thunk]);

function renderForm() {
  render(
    <Provider store={mockStore({ evaluation: {} })}>
      <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
    </Provider>
  );
  fireEvent.change(screen.getByTestId("connection-url"), { target: { value: URL } });
  fireEvent.click(screen.getByTestId("test-new-connection"));
}

describe("Add connection - Test", () => {
  beforeEach(() => vi.clearAllMocks());

  test("sample agent_inputs match the notebook payload", () => {
    expect(SAMPLE_AGENT_INPUTS).toEqual({
      request_id: "1",
      source: "random_source",
      text_assessments: "text_assessments",
      retrieval_assessments: "retrieval_assessments",
    });
  });

  test("posts the URL to /evaluation/test_connection and shows success", async () => {
    axios.post.mockResolvedValue({
      status: 200,
      config: { headers: {} },
      data: { status: "ok", response: "agent says hi", http_status: 200, latency_ms: 950.2,
              request: { custom_inputs: SAMPLE_AGENT_INPUTS } },
    });
    renderForm();
    await waitFor(() =>
      expect(screen.getByTestId("test-result-title")).toHaveTextContent(
        "Connection test successful (HTTP 200, 950 ms)"
      )
    );
    const [url, body] = axios.post.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/test_connection$/);
    expect(body).toEqual({ name: "", url: URL, body_template: DEFAULT_BODY_TEMPLATE });
    expect(screen.getByTestId("test-result-body")).toHaveTextContent("agent says hi");
    expect(screen.getByTestId("test-result-request")).toHaveTextContent("random_source");
  });

  test("sends the user's custom JSON body as body_template", async () => {
    axios.post.mockResolvedValue({ status: 200, config: { headers: {} }, data: { status: "ok", response: "ok" } });
    const custom = '{"inputs": {"q": "{{question}}"}}';
    render(
      <Provider store={mockStore({ evaluation: {} })}>
        <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
      </Provider>
    );
    fireEvent.change(screen.getByTestId("connection-url"), { target: { value: URL } });
    fireEvent.change(screen.getByTestId("connection-body"), { target: { value: custom } });
    fireEvent.click(screen.getByTestId("test-new-connection"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    expect(axios.post.mock.calls[0][1].body_template).toBe(custom);
  });

  test("sends the typed Test question as test_question", async () => {
    axios.post.mockResolvedValue({ status: 200, config: { headers: {} }, data: { status: "ok", response: "ok" } });
    render(
      <Provider store={mockStore({ evaluation: {} })}>
        <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
      </Provider>
    );
    fireEvent.change(screen.getByTestId("connection-url"), { target: { value: URL } });
    fireEvent.change(screen.getByTestId("test-question"), { target: { value: "  What is the product?  " } });
    fireEvent.click(screen.getByTestId("test-new-connection"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    expect(axios.post.mock.calls[0][1].test_question).toBe("What is the product?");
  });

  test("warns when the body has no placeholders (same request every row)", () => {
    expect(isStaticBody('{"dataframe_records": [{"query": "fixed"}]}')).toBe(true);
    expect(isStaticBody('{"q": "{{question}}"}')).toBe(false);
    expect(isStaticBody('{"c": "{{corpus|discovery_guide}}"}')).toBe(false);
    render(
      <Provider store={mockStore({ evaluation: {} })}>
        <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
      </Provider>
    );
    expect(screen.queryByTestId("static-body-warning")).not.toBeInTheDocument();
    fireEvent.change(screen.getByTestId("connection-body"), {
      target: { value: '{"dataframe_records": [{"query": "fixed"}]}' },
    });
    expect(screen.getByTestId("static-body-warning")).toBeInTheDocument();
  });

  test("invalid JSON body is caught before any request", () => {
    render(
      <Provider store={mockStore({ evaluation: {} })}>
        <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
      </Provider>
    );
    fireEvent.change(screen.getByTestId("connection-url"), { target: { value: URL } });
    fireEvent.change(screen.getByTestId("connection-body"), { target: { value: "{not json" } });
    fireEvent.click(screen.getByTestId("test-new-connection"));
    expect(axios.post).not.toHaveBeenCalled();
    expect(validateBodyJson("{not json")).toMatch(/Invalid JSON/);
    expect(validateBodyJson('"str"')).toMatch(/object or array/);
    expect(validateBodyJson(DEFAULT_BODY_TEMPLATE)).toBeNull();
  });

  test("shows failure with the endpoint error", async () => {
    axios.post.mockResolvedValue({
      status: 200,
      config: { headers: {} },
      data: { status: "error", error: "Request failed with status 403, no CAN_QUERY", http_status: 403, latency_ms: 120 },
    });
    renderForm();
    await waitFor(() =>
      expect(screen.getByTestId("test-result-title")).toHaveTextContent("Connection test failed (HTTP 403, 120 ms)")
    );
    expect(screen.getByTestId("test-result-body")).toHaveTextContent("no CAN_QUERY");
  });

  test("shows failure when the backend rejects the request", async () => {
    axios.post.mockRejectedValue({ response: { data: { detail: "url must be the endpoint invocation URL" } } });
    renderForm();
    await waitFor(() =>
      expect(screen.getByTestId("test-result-title")).toHaveTextContent("Connection test failed")
    );
    expect(screen.getByTestId("test-result-body")).toHaveTextContent("url must be the endpoint invocation URL");
  });

  test("invalid URL is caught before any request", () => {
    render(
      <Provider store={mockStore({ evaluation: {} })}>
        <ServingConnectionForm setRegisterTargetSystem={vi.fn()} />
      </Provider>
    );
    fireEvent.change(screen.getByTestId("connection-url"), { target: { value: "not-a-url" } });
    fireEvent.click(screen.getByTestId("test-new-connection"));
    expect(axios.post).not.toHaveBeenCalled();
  });
});
