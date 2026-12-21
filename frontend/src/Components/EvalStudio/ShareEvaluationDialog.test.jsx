import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import thunk from "redux-thunk";
import configureMockStore from "redux-mock-store";
import axios from "axios";
import ShareEvaluationDialog from "./ShareEvaluationDialog";

vi.mock("axios");

const mockStore = configureMockStore([thunk]);
const EVAL = {
  _id: "65f000000000000000000001",
  evaluation_name: "hr eval",
  shared_with_users: ["bob@example.com"],
  shared_with_teams: ["hr-team"],
};

function renderDialog(props = {}) {
  const onShared = vi.fn();
  const onClose = vi.fn();
  render(
    <Provider store={mockStore({ evaluation: {} })}>
      <ShareEvaluationDialog open evaluation={EVAL} onShared={onShared} onClose={onClose} {...props} />
    </Provider>
  );
  return { onShared, onClose };
}

describe("ShareEvaluationDialog", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    axios.get.mockResolvedValue({
      data: { users: [{ user_id: "bob@example.com", email: "bob@example.com" }], teams: ["hr-team", "finance"] },
    });
  });

  test("loads share options and pre-fills current sharing", async () => {
    renderDialog();
    await waitFor(() => expect(axios.get).toHaveBeenCalled());
    expect(axios.get.mock.calls[0][0]).toMatch(/\/evaluation\/share_options$/);
    expect(screen.getByTestId("share-user-bob@example.com")).toBeInTheDocument();
    expect(screen.getByTestId("share-team-hr-team")).toBeInTheDocument();
  });

  test("Save posts users and teams to /evaluation/share_evaluation", async () => {
    axios.post.mockResolvedValue({
      data: { status: "success", shared_with_users: ["bob@example.com"], shared_with_teams: ["hr-team"] },
    });
    const { onShared, onClose } = renderDialog();
    await waitFor(() => expect(axios.get).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("share-save"));
    await waitFor(() => expect(onShared).toHaveBeenCalled());
    const [url, body] = axios.post.mock.calls[0];
    expect(url).toMatch(/\/evaluation\/share_evaluation$/);
    expect(body).toEqual({ evaluation_id: EVAL._id, users: ["bob@example.com"], teams: ["hr-team"] });
    expect(onClose).toHaveBeenCalled();
  });

  test("shows the backend error when sharing is refused", async () => {
    axios.post.mockRejectedValue({ response: { data: { detail: "Only the evaluation owner can share it" } } });
    const { onShared } = renderDialog();
    await waitFor(() => expect(axios.get).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId("share-save"));
    await waitFor(() =>
      expect(screen.getByTestId("share-error")).toHaveTextContent("Only the evaluation owner can share it")
    );
    expect(onShared).not.toHaveBeenCalled();
  });
});
