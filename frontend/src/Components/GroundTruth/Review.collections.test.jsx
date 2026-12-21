import React from "react";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { MemoryRouter } from "react-router-dom";
import { vi, describe, test, expect, beforeEach, afterEach } from "vitest";
import "@testing-library/jest-dom";

// Heavy/irrelevant children are mocked so we can focus on the Collections tab
vi.mock("./ExcelSheet", () => ({ default: () => <div data-testid="excel-sheet" /> }));
vi.mock("./TreeMap", () => ({ default: () => <div data-testid="tree-map" /> }));
vi.mock("./QualityCoveragePanel", () => ({
  default: () => <div data-testid="quality-coverage" />,
}));
vi.mock("../Monitoring/TraceBrowser", () => ({
  default: () => <div data-testid="trace-browser" />,
}));
vi.mock("@handsontable/react", () => ({
  HotTable: React.forwardRef(function MockHotTable(_props, _ref) {
    return <div data-testid="hot-table" />;
  }),
}));
vi.mock("handsontable", () => ({
  default: {
    editors: { TextEditor: class {} },
    renderers: { registerRenderer: vi.fn() },
  },
}));
vi.mock("../../utils/useToast", () => ({
  default: () => vi.fn(),
}));

import * as datastoreSlice from "../../Redux/Slice/DatastoreSlice";
import * as excelSlice from "../../Redux/Slice/ExcelsheetSlice";
import Review from "./Review";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

const SAMPLE_COLLECTIONS = [
  {
    file_id: "f1",
    collection_id: "docs-project",
    file_name: "spec.pdf",
    flag: null,
    file_timestamp: "2026-04-10T12:00:00Z",
  },
  {
    file_id: "f2",
    collection_id: "bulk-qa-set",
    file_name: "qa_2026.csv",
    flag: "bulk",
    file_timestamp: "2026-04-11T12:00:00Z",
  },
  {
    file_id: "f3",
    collection_id: "trace-import",
    file_name: "imported_from_databricks_traces",
    flag: null,
    file_timestamp: "2026-04-12T12:00:00Z",
  },
  {
    file_id: "trace:imp-20260727130210",
    collection_id: "imp-20260727130210",
    file_name: "imp-20260727130210 (traces)",
    source: "trace_import",
    flag: null,
    file_timestamp: "2026-07-27T13:02:10Z",
  },
];

function buildStore(overrides = {}) {
  return mockStore({
    collection: {
      list: SAMPLE_COLLECTIONS,
      qnaStatus: {},
      ...(overrides.collection || {}),
    },
    excelsheet: {
      data: [],
      status: "idle",
      ...(overrides.excelsheet || {}),
    },
    qualityCoverage: {
      scoringStatus: "idle",
      scoringResult: null,
      ...(overrides.qualityCoverage || {}),
    },
    workflow: { activeCollection: "", pipelineStage: "" },
    treemap: { data: [], status: "idle" },
    evalStudio: { questionSet: [] },
  });
}

function renderReview(overrides) {
  const store = buildStore(overrides);
  render(
    <Provider store={store}>
      <MemoryRouter>
        <Review />
      </MemoryRouter>
    </Provider>
  );
  return store;
}

beforeEach(() => {
  sessionStorage.clear();
  vi.restoreAllMocks();
  // Default: fetchCollections is a no-op thunk
  vi.spyOn(datastoreSlice, "fetchCollections").mockReturnValue(() =>
    Promise.resolve({ payload: [] })
  );
});

afterEach(() => {
  sessionStorage.clear();
});

describe("Review — Collections tab", () => {
  test("renders the three top-level tabs with new labels", () => {
    renderReview();
    expect(screen.getByTestId("tabCollections")).toBeInTheDocument();
    expect(screen.getByTestId("tabBulkUpload")).toBeInTheDocument();
    expect(screen.getByTestId("tabImportTraces")).toBeInTheDocument();
    // Old tab label should NOT exist
    expect(screen.queryByText("Upload Documents")).not.toBeInTheDocument();
  });

  test("defaults to the Collections tab and shows a row per collection", () => {
    renderReview();
    expect(
      screen.getByTestId("collectionRow-docs-project")
    ).toBeInTheDocument();
    expect(
      screen.getByTestId("collectionRow-bulk-qa-set")
    ).toBeInTheDocument();
    expect(
      screen.getByTestId("collectionRow-trace-import")
    ).toBeInTheDocument();
  });

  test("Documents row shows Generate Q&A as the primary action", () => {
    renderReview();
    expect(
      screen.getByTestId("generateQna-docs-project")
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId("review-docs-project")
    ).not.toBeInTheDocument();
  });

  test("Bulk CSV row shows Review as the primary action", () => {
    renderReview();
    expect(screen.getByTestId("review-bulk-qa-set")).toBeInTheDocument();
    expect(
      screen.queryByTestId("generateQna-bulk-qa-set")
    ).not.toBeInTheDocument();
  });

  test("Traces row shows Review as the primary action", () => {
    renderReview();
    expect(screen.getByTestId("review-trace-import")).toBeInTheDocument();
  });

  test("convert_to_ground_truth trace marker shows Review, not Generate Q&A", () => {
    renderReview();
    expect(
      screen.getByTestId("review-imp-20260727130210")
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId("generateQna-imp-20260727130210")
    ).not.toBeInTheDocument();
    const row = screen.getByTestId("collectionRow-imp-20260727130210");
    expect(within(row).getByText("Traces")).toBeInTheDocument();
  });

  test("overflow menu on a Traces row hides Upload Files", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("overflow-imp-20260727130210"));
    expect(
      screen.queryByTestId("overflow-upload-files")
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("overflow-review")).toBeInTheDocument();
  });

  test("Source chips reflect the collection shape", () => {
    renderReview();
    const docsRow = screen.getByTestId("collectionRow-docs-project");
    const bulkRow = screen.getByTestId("collectionRow-bulk-qa-set");
    const traceRow = screen.getByTestId("collectionRow-trace-import");
    expect(within(docsRow).getByText("Documents")).toBeInTheDocument();
    expect(within(bulkRow).getByText("Bulk CSV")).toBeInTheDocument();
    expect(within(traceRow).getByText("Traces")).toBeInTheDocument();
  });

  test("'New Collection' button opens the AddCollection modal", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("newCollectionButton"));
    expect(screen.getByTestId("addCollectionModal")).toBeInTheDocument();
  });

  test("overflow menu on a Documents row exposes Upload Files / Review / Delete", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("overflow-docs-project"));
    expect(screen.getByTestId("overflow-upload-files")).toBeInTheDocument();
    expect(screen.getByTestId("overflow-review")).toBeInTheDocument();
    expect(screen.getByTestId("overflow-delete")).toBeInTheDocument();
  });

  test("overflow menu on a Bulk CSV row hides Upload Files", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("overflow-bulk-qa-set"));
    expect(
      screen.queryByTestId("overflow-upload-files")
    ).not.toBeInTheDocument();
    expect(screen.getByTestId("overflow-review")).toBeInTheDocument();
    expect(screen.getByTestId("overflow-delete")).toBeInTheDocument();
  });

  test("clicking Upload Files in overflow opens the EditCollection modal", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("overflow-docs-project"));
    fireEvent.click(screen.getByTestId("overflow-upload-files"));
    expect(screen.getByTestId("editCollectionModal")).toBeInTheDocument();
  });

  test("Generate Q&A opens the new GenerateQnaModal with collection pre-selected", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("generateQna-docs-project"));
    const modal = screen.getByTestId("generateQnaModal");
    expect(modal).toBeInTheDocument();
    expect(within(modal).getByText(/docs-project/)).toBeInTheDocument();
  });

  test("GenerateQnaModal dispatches generateQna with the right payload on submit", async () => {
    const generateSpy = vi
      .spyOn(datastoreSlice, "generateQna")
      .mockReturnValue(() =>
        Promise.resolve({
          payload: { data: { status: "Generating", run_id: "run-1" } },
        })
      );

    renderReview();
    fireEvent.click(screen.getByTestId("generateQna-docs-project"));

    const modal = screen.getByTestId("generateQnaModal");
    fireEvent.mouseDown(within(modal).getByRole("combobox"));
    fireEvent.click(screen.getByTestId("qnaMetric-Q&A"));

    fireEvent.click(screen.getByTestId("qnaGenerateButton"));

    await waitFor(() => {
      expect(generateSpy).toHaveBeenCalledWith({
        collection_id: ["docs-project"],
        question_type: "Q&A",
        question_generation_type: ["LLM"],
        sub_type: "",
      });
    });
  });

  test("GenerateQnaModal sends the sub-type as the toxic type, not the generation method", async () => {
    const generateSpy = vi
      .spyOn(datastoreSlice, "generateQna")
      .mockReturnValue(() =>
        Promise.resolve({
          payload: { data: { status: "Generating", run_id: "run-1" } },
        })
      );

    renderReview();
    fireEvent.click(screen.getByTestId("generateQna-docs-project"));

    const modal = screen.getByTestId("generateQnaModal");
    fireEvent.mouseDown(within(modal).getByRole("combobox"));
    fireEvent.click(screen.getByTestId("qnaMetric-Toxic"));

    fireEvent.mouseDown(within(modal).getByLabelText("Select Toxic Type"));
    fireEvent.click(screen.getByRole("option", { name: "Hate" }));

    fireEvent.click(screen.getByTestId("qnaGenerateButton"));

    await waitFor(() => {
      expect(generateSpy).toHaveBeenCalledWith({
        collection_id: ["docs-project"],
        question_type: "Toxic",
        question_generation_type: ["LLM"],
        sub_type: "Hate",
      });
    });
  });

  test("Generate Q&A shows an inline spinner on the row while running", async () => {
    vi.spyOn(datastoreSlice, "generateQna").mockReturnValue(() =>
      Promise.resolve({
        payload: { data: { status: "Generating", run_id: "run-1" } },
      })
    );
    vi.spyOn(datastoreSlice, "fetchQnaStatus").mockReturnValue(() =>
      Promise.resolve({ payload: { state: { result_state: "RUNNING" } } })
    );

    renderReview();
    fireEvent.click(screen.getByTestId("generateQna-docs-project"));
    const modal = screen.getByTestId("generateQnaModal");
    fireEvent.mouseDown(within(modal).getByRole("combobox"));
    fireEvent.click(screen.getByTestId("qnaMetric-Q&A"));
    fireEvent.click(screen.getByTestId("qnaGenerateButton"));

    await waitFor(() => {
      expect(
        screen.getByTestId("generating-docs-project")
      ).toBeInTheDocument();
    });
  });

  test("in-flight Q&A generation resumes from sessionStorage on mount", () => {
    vi.spyOn(datastoreSlice, "fetchQnaStatus").mockReturnValue(() =>
      Promise.resolve({ payload: { state: { result_state: "RUNNING" } } })
    );
    sessionStorage.setItem("data_qna", "run-42");
    sessionStorage.setItem(
      "selectedDataFile",
      JSON.stringify({
        collection_id: "docs-project",
        file_id: "f1",
        userIntent: "Q&A",
      })
    );

    renderReview();
    expect(screen.getByTestId("generating-docs-project")).toBeInTheDocument();
  });

  test("delete action dispatches editCollections", async () => {
    const editSpy = vi
      .spyOn(datastoreSlice, "editCollections")
      .mockReturnValue(() =>
        Promise.resolve({ payload: { status: 200, data: { deleted_count: 1 } } })
      );

    renderReview();
    fireEvent.click(screen.getByTestId("overflow-docs-project"));
    fireEvent.click(screen.getByTestId("overflow-delete"));

    await waitFor(() => {
      expect(editSpy).toHaveBeenCalledWith({
        collection_id: "docs-project",
        file_list: ["spec.pdf"],
      });
    });
  });

  test("search input filters the collections list", () => {
    renderReview();
    const search = screen.getByTestId("collectionsSearch");
    fireEvent.change(search, { target: { value: "bulk" } });
    expect(screen.getByTestId("collectionRow-bulk-qa-set")).toBeInTheDocument();
    expect(
      screen.queryByTestId("collectionRow-docs-project")
    ).not.toBeInTheDocument();
  });

  test("empty state shows the onboarding hint when no collections exist", () => {
    renderReview({ collection: { list: [] } });
    expect(screen.getByTestId("collectionsEmpty").textContent).toMatch(
      /No collections yet/i
    );
  });

  test("Bulk Q&A Upload tab renders the inline BulkUpload form (not a dialog)", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("tabBulkUpload"));
    expect(screen.getByTestId("bulkUploadInline")).toBeInTheDocument();
    expect(screen.getByTestId("bulkUploadSubmit")).toBeInTheDocument();
  });

  test("Import Traces tab renders the TraceBrowser", () => {
    renderReview();
    fireEvent.click(screen.getByTestId("tabImportTraces"));
    expect(screen.getByTestId("trace-browser")).toBeInTheDocument();
  });

  test("Upload stays frozen until the CSV upload finishes, then collections open", async () => {
    let resolveUpload;
    vi.spyOn(datastoreSlice, "addBulkCollection").mockReturnValue(
      () =>
        new Promise((resolve) => {
          resolveUpload = resolve;
        })
    );
    vi.spyOn(datastoreSlice, "readBulkUpload").mockReturnValue(() =>
      Promise.resolve({ payload: { result_state: "SUCCESS" } })
    );

    const user = userEvent.setup();
    renderReview();
    await user.click(screen.getByTestId("tabBulkUpload"));
    await user.type(screen.getByTestId("bulkCollectionName"), "new-set");
    await user.click(screen.getByLabelText("Select Evaluation"));
    await user.click(screen.getByRole("option", { name: "Accuracy" }));

    const input = screen.getByTestId("bulkDropzone").querySelector("input");
    const file = new File(["question,groundtruth\na,b\n"], "qa.csv", {
      type: "text/csv",
    });
    await user.upload(input, file);
    expect(screen.getByText("qa.csv")).toBeInTheDocument();

    await user.click(screen.getByTestId("bulkUploadSubmit"));

    await waitFor(() => {
      expect(screen.getByTestId("bulkUploadSubmit")).toBeDisabled();
    });
    expect(screen.getByTestId("bulkUploadSubmit")).toHaveTextContent("Uploading...");

    resolveUpload({ payload: { status: 200 } });

    await waitFor(() => {
      expect(screen.getByTestId("collectionRow-docs-project")).toBeInTheDocument();
    });
    expect(screen.queryByTestId("bulkUploadSubmit")).not.toBeInTheDocument();
  });

  test("Review stays frozen until it opens", async () => {
    let resolveRows;
    const pending = new Promise((resolve) => {
      resolveRows = resolve;
    });
    vi.spyOn(excelSlice, "fetchExcelSheetData").mockReturnValue(() => pending);

    renderReview();
    fireEvent.click(screen.getByTestId("review-bulk-qa-set"));

    await waitFor(() => {
      expect(screen.getByTestId("review-bulk-qa-set")).toHaveTextContent("Opening...");
    });
    expect(screen.getByTestId("review-bulk-qa-set")).toBeDisabled();
    expect(screen.getByTestId("review-trace-import")).toBeEnabled();

    resolveRows({
      payload: [{ question: "What is leave?", groundtruth: "Ten days" }],
    });

    await waitFor(() => {
      expect(screen.getByText(/Collection: BULK-QA-SET/i)).toBeInTheDocument();
    });
  });
});
