import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import LoadTestForm from "./LoadTestForm";
import { LOAD_TEST_DEFINITIONS } from "../../utils/loadTestDefinitions";

const mockStore = configureMockStore([thunk]);

function renderForm() {
  const store = mockStore({
    loadTest: {
      questionSets: [{ question_set_id: "qs-1", name: "Set A", count: 3 }],
      questionSetsStatus: "succeeded",
      createStatus: "idle",
    },
  });
  return render(
    <Provider store={store}>
      <LoadTestForm onClose={() => {}} />
    </Provider>
  );
}

describe("LoadTestForm tooltips", () => {
  test("shows what Host URL is when hovering the field", async () => {
    const user = userEvent.setup();
    renderForm();
    const host = screen.getByLabelText(/host url/i);
    expect(host).not.toBeRequired();
    await user.hover(host);
    expect(await screen.findByText(LOAD_TEST_DEFINITIONS.host)).toBeInTheDocument();
  });

  test("shows what ramp-up means when hovering the field", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.hover(screen.getByRole("spinbutton", { name: /ramp-up/i }));
    expect(await screen.findByText(LOAD_TEST_DEFINITIONS.rampUp)).toBeInTheDocument();
  });
});
