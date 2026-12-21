import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import thunk from "redux-thunk";
import { MemoryRouter } from "react-router-dom";
import configureMockStore from "redux-mock-store";
import axios from "axios";
import Swal from "sweetalert2";
import EvalStudio from "./EvalStudio";
import { getConnectionLabel } from "../../utils/constants";
import { testSavedConnection } from "../../Redux/Slice/EvalStudioSlice";

vi.mock("axios");
vi.mock("sweetalert2", () => ({
  default: {
    fire: vi.fn(() => Promise.resolve({ isConfirmed: false })),
    showLoading: vi.fn(),
  },
}));

const SERVING_CONNECTIONS = [
  "aa-discovery-agent",
  "orchestrator-agent",
  "partner-agent",
  "classification-agent",
  "design-agent",
  "discovery-agent",
  "deepeval_metrics_new",
];

const mockStore = configureMockStore([thunk]);

function renderStudio() {
  const store = mockStore({
    evaluation: {
      evaluations: [],
      connections: SERVING_CONNECTIONS,
      questionSet: [],
      suiteList: [],
      evaluationSuiteList: [],
      runEvaluationData: [],
      createSuiteList: [],
      testSystem: null,
    },
  });
  render(
    <Provider store={store}>
      <MemoryRouter>
        <EvalStudio matrics={[]} />
      </MemoryRouter>
    </Provider>
  );
}

function openRegisteredConnections() {
  fireEvent.click(screen.getByTestId("createEvaluation"));
  fireEvent.click(screen.getByTestId("openRegisteredConnections"));
}

describe("Registered Connections", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    axios.get.mockResolvedValue({ data: [] });
  });

  test("legacy LLM response / Agentforce labels are gone", () => {
    expect(getConnectionLabel("gtm_companion")).toBe("gtm_companion");
    expect(
      getConnectionLabel("agentforce_evaluation_calculate_toxicity&bias")
    ).toBe("agentforce_evaluation_calculate_toxicity&bias");
    expect(getConnectionLabel("aa-discovery-agent")).toBe("aa-discovery-agent");
  });

  test("lists all serving endpoint connections with a TEST button each", () => {
    renderStudio();
    openRegisteredConnections();
    expect(screen.getByText("Registered Connections")).toBeInTheDocument();
    SERVING_CONNECTIONS.forEach((name) => {
      expect(screen.getByTestId(`test-connection-${name}`)).toBeInTheDocument();
    });
    expect(screen.queryByText("LLM response")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Agentforce Toxicity & Bias")
    ).not.toBeInTheDocument();
  });

  test("TEST calls the backend directly without asking for a prompt", async () => {
    axios.post.mockResolvedValue({ data: { status: "ok", response: "ok" } });
    renderStudio();
    openRegisteredConnections();
    fireEvent.click(screen.getByTestId("test-connection-design-agent"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    expect(Swal.fire.mock.calls[0][0].title).toBe("Testing design-agent...");
    expect(Swal.fire.mock.calls[0][0].input).toBeUndefined();
  });

  test("TEST sends only the name to /evaluation/test_saved_connection and shows the reply", async () => {
    Swal.fire.mockResolvedValue({});
    axios.post.mockResolvedValue({
      data: { status: "ok", response: "SEAL is an eval platform", http_status: 200, latency_ms: 812.4 },
    });
    renderStudio();
    openRegisteredConnections();
    fireEvent.click(screen.getByTestId("test-connection-deepeval_metrics_new"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    const [url, body] = axios.post.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/test_saved_connection$/);
    expect(body).toEqual({ name: "deepeval_metrics_new" });
    await waitFor(() => {
      const last = Swal.fire.mock.calls[Swal.fire.mock.calls.length - 1][0];
      expect(last.icon).toBe("success");
      expect(last.title).toBe("Connection test successful (HTTP 200, 812 ms)");
      expect(last.html).toContain("SEAL is an eval platform");
    });
  });

  test("shows each connection's invocation URL from /evaluation/get_connection_details", async () => {
    const designUrl = "https://ws.cloud.databricks.com/serving-endpoints/design-agent/invocations";
    axios.get.mockImplementation((url) =>
      Promise.resolve({
        data: /get_connection_details$/.test(url)
          ? [{ name: "design-agent", url: designUrl, connection_type: "serving_endpoint" }]
          : [],
      })
    );
    renderStudio();
    openRegisteredConnections();
    await waitFor(() =>
      expect(screen.getByTestId("connection-url-design-agent")).toHaveTextContent(designUrl)
    );
    expect(screen.queryByTestId("connection-url-partner-agent")).not.toBeInTheDocument();
  });

  test("EDIT prefills the current URL and body and saves both via /evaluation/save_connection", async () => {
    const oldUrl = "https://ws.cloud.databricks.com/serving-endpoints/design-agent/invocations";
    const newUrl = "https://ws.cloud.databricks.com/serving-endpoints/design-agent-v2/invocations";
    const oldBody = '{"inputs": {"q": "{{question}}"}}';
    const newBody = '{"inputs": {"q": "{{question}}", "gt": "{{groundtruth}}"}}';
    axios.get.mockImplementation((url) =>
      Promise.resolve({
        data: /get_connection_details$/.test(url)
          ? [{ name: "design-agent", url: oldUrl, body_template: oldBody }]
          : [],
      })
    );
    Swal.fire
      .mockResolvedValueOnce({ isConfirmed: true, value: { url: newUrl, body_template: newBody } })
      .mockResolvedValue({});
    axios.post.mockResolvedValue({ data: { saved: true, updated: true } });
    renderStudio();
    openRegisteredConnections();
    await waitFor(() =>
      expect(screen.getByTestId("connection-url-design-agent")).toHaveTextContent(oldUrl)
    );
    fireEvent.click(screen.getByTestId("edit-connection-design-agent"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    // didOpen pre-fills the current URL and saved body.
    const popup = document.createElement("div");
    popup.innerHTML = Swal.fire.mock.calls[0][0].html;
    Swal.fire.mock.calls[0][0].didOpen(popup);
    expect(popup.querySelector("#swal-conn-url").value).toBe(oldUrl);
    expect(popup.querySelector("#swal-conn-body").value).toBe(oldBody);
    const [url, body] = axios.post.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/save_connection$/);
    expect(body).toEqual({ name: "design-agent", url: newUrl, body_template: newBody });
    await waitFor(() =>
      expect(screen.getByTestId("connection-url-design-agent")).toHaveTextContent(newUrl)
    );
  });

  test("EDIT cancelled makes no request", async () => {
    renderStudio();
    openRegisteredConnections();
    fireEvent.click(screen.getByTestId("edit-connection-partner-agent"));
    await waitFor(() => expect(Swal.fire).toHaveBeenCalled());
    expect(axios.post).not.toHaveBeenCalled();
  });

  test("DELETE asks for confirmation and does nothing when cancelled", async () => {
    renderStudio();
    openRegisteredConnections();
    fireEvent.click(screen.getByTestId("delete-connection-design-agent"));
    await waitFor(() => expect(Swal.fire).toHaveBeenCalled());
    expect(Swal.fire.mock.calls[0][0].title).toBe("Delete design-agent?");
    expect(axios.post).not.toHaveBeenCalled();
  });

  test("DELETE posts the name to /evaluation/delete_connection and refreshes the list", async () => {
    Swal.fire.mockResolvedValueOnce({ isConfirmed: true }).mockResolvedValue({});
    axios.post.mockResolvedValue({ data: { deleted: true, name: "partner-agent" } });
    renderStudio();
    openRegisteredConnections();
    axios.get.mockClear();
    fireEvent.click(screen.getByTestId("delete-connection-partner-agent"));
    await waitFor(() => expect(axios.post).toHaveBeenCalled());
    const [url, body] = axios.post.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/delete_connection$/);
    expect(body).toEqual({ name: "partner-agent" });
    await waitFor(() =>
      expect(axios.get.mock.calls.some(([u]) => /\/evaluation\/get_connections$/.test(u))).toBe(true)
    );
  });

  test("testSavedConnection thunk rejects with backend detail", async () => {
    axios.post.mockRejectedValue({ response: { data: { detail: "connection 'x' not found" } } });
    const dispatch = vi.fn();
    const action = await testSavedConnection({ name: "x" })(dispatch, () => ({}), undefined);
    expect(testSavedConnection.rejected.match(action)).toBe(true);
    expect(action.payload).toBe("connection 'x' not found");
  });
});
