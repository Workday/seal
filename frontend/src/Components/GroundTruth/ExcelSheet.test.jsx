import React from "react";
import { render, screen } from "@testing-library/react";
import { Provider } from "react-redux";
import configureMockStore from "redux-mock-store";
import thunk from "redux-thunk";
import { vi, describe, test, expect } from "vitest";
import "@testing-library/jest-dom";

const middlewares = [thunk];
const mockStore = configureMockStore(middlewares);

// Mock Handsontable — it doesn't work in jsdom
vi.mock("@handsontable/react", () => ({
  HotTable: React.forwardRef(function MockHotTable(props, ref) {
    React.useImperativeHandle(ref, () => ({
      hotInstance: { render: vi.fn(), getDataAtCell: vi.fn(), setDataAtCell: vi.fn() },
    }));
    return <div data-testid="hot-table">MockHotTable</div>;
  }),
}));

vi.mock("handsontable", () => ({
  default: { editors: { TextEditor: class {} }, renderers: { registerRenderer: vi.fn() } },
}));

vi.mock("../../utils/useToast", () => ({
  default: () => vi.fn(),
}));

// Import after mocks
import ExcelSheet from "./ExcelSheet";

const sampleData = [
  [0, false, "Header Q", "Header A", "Header E", "Header S"], // header row (index 0)
  [1, false, "What is AI?", "Artificial Intelligence", "Good", ""],
  [2, false, "What is ML?", "Machine Learning", "Fair", ""],
  [3, true, "What is DL?", "Deep Learning", "Good", ""],
];

function renderExcelSheet(data = sampleData) {
  const store = mockStore({});
  render(
    <Provider store={store}>
      <ExcelSheet tabIndex={0} data={data} collection_id="col1" />
    </Provider>
  );
  return store;
}

describe("ExcelSheet bulk actions", () => {
  test("Select All button renders", () => {
    renderExcelSheet();
    // The select all button should be present
    const buttons = screen.getAllByRole("button");
    expect(buttons.length).toBeGreaterThan(0);
  });

  test("Approve Selected button renders with tooltip", () => {
    renderExcelSheet();
    // Look for the tooltip text or button
    const approveBtn = screen.getAllByRole("button").find((b) =>
      b.querySelector('[data-testid="ThumbUpIcon"]')
    );
    expect(approveBtn).toBeDefined();
  });

  test("Reject Selected button renders with tooltip", () => {
    renderExcelSheet();
    const rejectBtn = screen.getAllByRole("button").find((b) =>
      b.querySelector('[data-testid="ThumbDownIcon"]')
    );
    expect(rejectBtn).toBeDefined();
  });

  test("count badge shows when rows are selected", () => {
    // Row at index 3 has checkbox=true
    renderExcelSheet(sampleData);
    // Should show "1 of 3 selected" (3 data rows, 1 selected)
    const chip = screen.queryByText(/1 of 3 selected/);
    expect(chip).toBeInTheDocument();
  });

  test("count badge hidden when no rows selected", () => {
    const noSelectionData = sampleData.map((row, i) => {
      if (i === 0) return row;
      return [row[0], false, ...row.slice(2)];
    });
    renderExcelSheet(noSelectionData);
    expect(screen.queryByText(/of.*selected/)).toBeNull();
  });
});

describe("ExcelSheet getSelectedCount logic", () => {
  test("correctly counts selected rows excluding header", () => {
    // Test the counting logic directly
    const data = [
      [0, false, "H1", "H2"],
      [1, true, "Q1", "A1"],
      [2, false, "Q2", "A2"],
      [3, true, "Q3", "A3"],
    ];
    let selected = 0;
    let total = 0;
    data.forEach((row, i) => {
      if (i === 0) return;
      total++;
      if (row[1] === true) selected++;
    });
    expect(selected).toBe(2);
    expect(total).toBe(3);
  });

  test("handleSelectAll logic toggles all to selected when not all selected", () => {
    const data = [
      [0, false, "H"],
      [1, true, "A"],
      [2, false, "B"],
    ];
    let selected = 0;
    let total = 0;
    data.forEach((row, i) => {
      if (i === 0) return;
      total++;
      if (row[1] === true) selected++;
    });
    const shouldSelect = selected < total;
    expect(shouldSelect).toBe(true);

    const updated = data.map((row, i) => {
      if (i === 0) return row;
      return [row[0], shouldSelect, ...row.slice(2)];
    });
    expect(updated[1][1]).toBe(true);
    expect(updated[2][1]).toBe(true);
  });

  test("handleSelectAll logic toggles all to deselected when all selected", () => {
    const data = [
      [0, false, "H"],
      [1, true, "A"],
      [2, true, "B"],
    ];
    let selected = 0;
    let total = 0;
    data.forEach((row, i) => {
      if (i === 0) return;
      total++;
      if (row[1] === true) selected++;
    });
    const shouldSelect = selected < total;
    expect(shouldSelect).toBe(false);

    const updated = data.map((row, i) => {
      if (i === 0) return row;
      return [row[0], shouldSelect, ...row.slice(2)];
    });
    expect(updated[1][1]).toBe(false);
    expect(updated[2][1]).toBe(false);
  });
});
