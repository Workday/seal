/**
 * MUI and app-specific selectors for Puppeteer E2E tests.
 */

const BASE_URL = 'http://localhost:8004';

// Navigation
const NAV = {
  dataStudio: 'a[href="/"]',
  groundTruth: 'a[href="/ground-truth"]',
  evalTarget: 'a[href="/eval-target-system"]',
  evalStudio: 'a[href="/eval-studio"]',
  report: 'a[href="/report"]',
};

// DataStudio page
const DATA_STUDIO = {
  addCollectionBtn: 'button:has-text("Add Collection")',
  bulkUploadBtn: 'button:has-text("Bulk Upload")',
  generateBtn: 'button:has-text("Generate")',
  searchInput: 'input[placeholder*="Search"]',
  collectionTable: 'table',
  collectionRow: 'table tbody tr',
  radioButton: 'input[type="radio"]',
  editIcon: '[data-testid="EditIcon"]',
  deleteIcon: '[data-testid="DeleteIcon"]',
};

// AddCollection modal
const ADD_COLLECTION = {
  dialog: '[role="dialog"]',
  nameInput: 'input[placeholder*="collection"]',
  dropzone: '[class*="dropzone"], [role="presentation"]',
  fileInput: 'input[type="file"]',
  submitBtn: 'button:has-text("Upload"), button:has-text("Submit"), button:has-text("Add")',
  closeBtn: '[data-testid="CloseIcon"]',
  fileList: '[class*="fileList"], ul',
};

// BulkUpload modal
const BULK_UPLOAD = {
  dialog: '[role="dialog"]',
  fileInput: 'input[type="file"]',
  uploadBtn: 'button:has-text("Upload")',
  processBtn: 'button:has-text("Process")',
};

// EditCollection modal
const EDIT_COLLECTION = {
  dialog: '[role="dialog"]',
  nameInput: 'input',
  saveBtn: 'button:has-text("Save"), button:has-text("Update")',
};

// SelectUserIntent modal
const USER_INTENT = {
  dialog: '[role="dialog"]',
  intentInput: 'input, textarea',
  qaTypeCheckbox: 'input[type="checkbox"]',
  confirmBtn: 'button:has-text("Confirm"), button:has-text("OK"), button:has-text("Select")',
};

// Ground Truth / Review page
const GROUND_TRUTH = {
  questionSetSelect: '[class*="MuiSelect"]',
  questionSetOption: '[role="option"]',
  excelTable: 'table, [class*="spreadsheet"], [class*="excel"]',
  cellInput: 'input, textarea, [contenteditable="true"]',
  finalizeBtn: 'button:has-text("Finalize")',
  treemapTab: 'button:has-text("Treemap"), [role="tab"]',
  feedbackInput: 'textarea',
  feedbackSubmitBtn: 'button:has-text("Submit")',
};

// EvalTargetSystem page
const EVAL_TARGET = {
  targetSystemSelect: '[class*="MuiSelect"]',
  targetSystemOption: '[role="option"]',
  testBtn: 'button:has-text("Test")',
  statusText: '[class*="status"], [class*="result"]',
};

// EvalStudio page
const EVAL_STUDIO = {
  questionSetSelect: '#question-set-select, [class*="MuiSelect"]',
  targetSystemSelect: '#target-system-select',
  evalTypeSelect: '#eval-type-select',
  saveEvalBtn: 'button:has-text("Save")',
  runEvalBtn: 'button:has-text("Run")',
  evalList: 'table, [class*="list"]',
  evalRow: 'table tbody tr, [class*="listItem"]',
  scoreDisplay: '[class*="score"], [class*="result"]',
  deleteBtn: 'button:has-text("Delete"), [data-testid="DeleteIcon"]',
  // Suites
  createSuiteBtn: 'button:has-text("Create Suite")',
  suiteNameInput: 'input[placeholder*="suite"], input[name*="suite"]',
  addToSuiteBtn: 'button:has-text("Add to Suite"), button:has-text("Add")',
  runSuiteBtn: 'button:has-text("Run Suite")',
  suiteList: '[class*="suite"]',
  // Schedule
  scheduleBtn: 'button:has-text("Schedule")',
};

// Report page
const REPORT = {
  generateBtn: 'button:has-text("Generate")',
  reportContent: '[class*="report"], table, [class*="chart"]',
};

// Common MUI selectors
const MUI = {
  select: '[class*="MuiSelect-select"]',
  option: '[role="option"]',
  menuItem: '[role="menuitem"], li[class*="MuiMenuItem"]',
  dialog: '[role="dialog"]',
  dialogTitle: '[class*="MuiDialogTitle"]',
  dialogActions: '[class*="MuiDialogActions"]',
  checkbox: 'input[type="checkbox"]',
  textField: '[class*="MuiTextField"] input, [class*="MuiOutlinedInput"] input',
  button: 'button[class*="MuiButton"]',
  circularProgress: '[class*="MuiCircularProgress"]',
  snackbar: '[class*="MuiSnackbar"]',
  alert: '[role="alert"]',
  tab: '[role="tab"]',
  tabPanel: '[role="tabpanel"]',
};

module.exports = {
  BASE_URL,
  NAV,
  DATA_STUDIO,
  ADD_COLLECTION,
  BULK_UPLOAD,
  EDIT_COLLECTION,
  USER_INTENT,
  GROUND_TRUTH,
  EVAL_TARGET,
  EVAL_STUDIO,
  REPORT,
  MUI,
};
