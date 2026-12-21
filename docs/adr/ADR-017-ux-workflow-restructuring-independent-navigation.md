# ADR-017: UX Workflow Restructuring — Independent Navigation & Ground Truth Decoupling

## Status
Implemented

## Context
The SEAL platform's frontend enforces a strict linear workflow: Data Store → Ground Truth → Eval Studio → Report. This is achieved through two mechanisms:

1. **Navigation gating** — `Navbar.jsx` uses `pointerEvents: 'none'` on nav links whose paths are not in the Redux `activeItems` array, preventing users from clicking disabled routes.
2. **Data coupling via `location.state`** — The Ground Truth page (`Review.jsx`) depends on `collection_id`, `matrics`, and `isFromBulkUpload` being passed via React Router's `navigate()` state from DataStudio. Without this state, the page shows "Collection Name : undefined" and fails to load data.

This linear flow makes sense during initial onboarding (first-time setup: upload docs → generate Q&A → review → evaluate → report). However, after the initial data pipeline is established, the underlying document collections rarely change. Users need to repeatedly access Ground Truth to review/edit Q&A data, run evaluations, and generate reports — all without re-uploading documents each time.

The existing design creates these problems:
- **Ground Truth is unreachable** without first visiting Data Store, because `/ground-truth` was missing from the initial `activeItems` array and the page crashes without `location.state`.
- **Bookmarks and direct URLs break** — navigating to `http://localhost:8004/ground-truth` shows an empty/broken page.
- **TreeMap visualization has poor UX** — default nivo color palette has no semantic meaning, emoji-based icons render inconsistently across platforms, and the feedback modal uses `document.getElementById` instead of React refs.

## Decision

### 1. Unlock All Navigation Routes
Remove the navigation gating mechanism entirely. All four routes are always accessible:

**NavSlice.js** — Include all routes in `activeItems` by default:
```js
activeItems: ['/', '/ground-truth', '/eval-studio', '/report']
```

**Navbar.jsx** — Remove `pointerEvents` conditional from both desktop and mobile nav buttons. All buttons are always clickable.

### 2. Decouple Ground Truth from DataStudio Navigation State
Make `Review.jsx` work independently via a 3-tier collection resolution strategy:

| Priority | Source | When Used |
|----------|--------|-----------|
| 1 | `location.state.collection_id` | User navigated from DataStudio (preserves existing flow) |
| 2 | `sessionStorage.collection_id` | Page refresh or tab re-open |
| 3 | API: `GET /groundtruth_generation/get_question_set` | Direct URL access — shows collection picker |

When no collection ID is available from tiers 1 or 2, the page:
- Fetches all available question sets from the API
- Displays a collection selector dropdown
- Loads data for the selected collection
- Persists the selection in `sessionStorage` for future visits

An inline collection switcher is also shown in the header when the user arrived via direct URL, allowing them to change collections without returning to Data Store.

### 3. Improve TreeMap Visualization UX

| Issue | Before | After |
|-------|--------|-------|
| Color scheme | `colors={{ scheme: "nivo" }}` (muted pastels, no meaning) | Semantic green→yellow→red scale based on metric value |
| Feedback icons | Emoji `👍`/`👎` in SVG `<tspan>` (inconsistent cross-platform) | Unicode triangles `▲`/`▼` with color-coded fills (green/red) |
| Breadcrumb separator | `➤` character | `/` (standard path separator) |
| Feedback modal title | "Thumbs Down" | "Provide Feedback" |
| DOM access | `document.getElementById("outlined-multiline-static")` | React `useRef` via `inputRef` prop |
| Metrics typo | "Gramatical Accruracy" | "Grammatical Accuracy" |

### 4. Fix Minor UX Issues

| Component | Issue | Fix |
|-----------|-------|-----|
| EvalStudio tab label | "Evalution" | "Evaluation" |
| EvalStudio button | "Add Evalution" | "Add Evaluation" |
| EvalStudio suite empty state | "No Collection found" | "No Eval Suite found" |

## DDD Bounded Context Analysis

### Affected Bounded Contexts

**BC1: Document Management Context (Data Store)**
- **Change**: No code changes. This context remains the entry point for document upload and collection management.
- **Impact**: The `navigate('/ground-truth', { state: {...} })` call still works as before for users completing the initial flow.

**BC3: Ground Truth Review Context**
- **Change**: Review.jsx now self-resolves its data dependencies rather than requiring BC1 to push state.
- **New dependency**: Imports `fetchQuestionSet` from EvalStudioSlice (crosses context boundary).
- **Pattern**: This follows the "autonomous bounded context" pattern — each context should be able to operate independently with its own data access path, not rely on another context's navigation state as a data pipeline.
- **Trade-off**: The `fetchQuestionSet` thunk lives in `EvalStudioSlice` because EvalStudio also needs it. Ideally, a shared `QuestionSetService` would be extracted to a shared domain service, but for now the cross-slice import is pragmatic.

**BC5: Evaluation Context (Eval Studio)**
- **Change**: Typo fixes only. No behavioral changes.
- **Shared service**: `fetchQuestionSet` is now consumed by both EvalStudio and Review contexts.

**BC6: Reporting Context**
- **Change**: None. Report.jsx already follows the independent access pattern (fetches its own data on mount).
- **Note**: Report.jsx is the reference implementation for how all bounded contexts should handle data loading.

### Context Map (After Changes)

```
┌─────────────────┐     navigates with state     ┌─────────────────────┐
│  BC1: Document   │ ─────────────────────────────>│  BC3: Ground Truth  │
│  Management      │     (optional, initial flow)  │  Review             │
│  (DataStudio)    │                               │  (Review.jsx)       │
└─────────────────┘                               └─────────┬───────────┘
                                                            │
                                                   fetches question sets
                                                   independently via API
                                                            │
                                                            v
                                                  ┌─────────────────────┐
                                                  │  Shared: Question   │
                                                  │  Set API            │
                                                  │  (GET /get_question_│
                                                  │   set)              │
                                                  └─────────────────────┘
                                                            ^
                                                            │
                                                  ┌─────────┴───────────┐
                                                  │  BC5: Evaluation    │
                                                  │  (EvalStudio.jsx)   │
                                                  └─────────────────────┘
```

### Anti-Corruption Layer Consideration
The cross-slice import (`Review.jsx` importing `fetchQuestionSet` from `EvalStudioSlice`) creates a direct dependency between BC3 and BC5's Redux slice. A future refactor should:
1. Extract `fetchQuestionSet` into a shared `questionSetApi.js` service
2. Both `EvalStudioSlice` and `Review.jsx` import from the shared service
3. This eliminates the cross-context coupling

## Consequences

### Positive
- Users can bookmark and directly access `/ground-truth` without going through Data Store
- Ground Truth page gracefully handles missing navigation state
- TreeMap colors now convey metric quality at a glance (green = good, red = poor)
- Feedback icons render consistently across all platforms
- React best practices followed (useRef instead of getElementById)

### Negative
- Cross-slice import creates a temporary coupling between Ground Truth and Eval Studio Redux slices
- The semantic color scale uses fixed thresholds (80/60/40/20) which may not match all metric distributions

### Risks
- `fetchQuestionSet` API may return a large list of collections — should add pagination if collection count exceeds ~100
- `sessionStorage` is per-tab; opening Ground Truth in a new tab without prior context requires the API-based picker flow

## v3 Updates: Navigation Cleanup & Stepper Removal

### 5. Remove PipelineStepper
The global 6-stage stepper bar (Upload Data → Generate Q&A → Review & Quality → Evaluate → Monitor → Report) was removed from `App.jsx`. It duplicated navigation already provided by the navbar, displayed stale/misleading completion states, and added visual noise without providing clear value.

### 6. Remove WorkflowBreadcrumbs
The breadcrumb bar below the stepper was removed. It displayed raw MongoDB IDs (e.g., `e2e-qna-1774630446887_20260327095408`) which were not user-friendly. The navbar provides sufficient location context.

### 7. Fix Data Navigation
"Data" was rendering as a dropdown menu with a single child item "Collections". Changed to a direct navigation link since there is only one destination.

### 8. Rename "Select Evaluation" → "Select Metric Type"
The dropdown on the Data page was labeled "Select Evaluation" but actually selects a metric type (Accuracy, Toxicity, Bias) for Q&A generation. Renamed to "Select Metric Type" to match its actual purpose.

### 9. Merge Connection Testing into Models
The standalone "Target Systems" page was merged into ModelRegistry as a 4th "Connections" tab. "Target Systems" was removed from the Evaluation nav group. "Models" nav item changed from a direct link to a dropdown with "Registry" and "Connections" children.

### 10. Rename target_system → connection
All references to `target_system` across backend (4 Python files), frontend (10+ JS/JSX files), and documentation (13 markdown files) were renamed to `connection`. Deprecated aliases maintained for backward compatibility. See ADR-018 for full details.

## Files Changed

| File | Change |
|------|--------|
| `frontend/src/Redux/Slice/Navslice.js` | Added `/ground-truth` to initial `activeItems` |
| `frontend/src/Components/Navbar.jsx` | Removed `pointerEvents` gating; restructured nav groups (Data as direct link, Models as dropdown) |
| `frontend/src/Components/GroundTruth/Review.jsx` | Added independent data loading, collection picker, loading states |
| `frontend/src/Components/GroundTruth/TreeMap.jsx` | Semantic colors, SVG icons, useRef, breadcrumb fix, typo fix |
| `frontend/src/Components/EvalStudio/EvalStudio.jsx` | Fixed "Evalution" typos, suite empty state text, renamed target_system → connection |
| `frontend/src/App.jsx` | Removed PipelineStepper and WorkflowBreadcrumbs imports/rendering |
| `frontend/src/Components/DataStudio.jsx` | Renamed "Select Evaluation" → "Select Metric Type" |
| `frontend/src/Components/Models/ModelRegistry.jsx` | Added 4th "Connections" tab with ConnectionTest component |
| `frontend/src/Redux/Slice/AdminSlice.js` | Fixed response unwrapping for users/teams/auditLog API responses |

## v4 Update — 2026-05-01: Collection-First Ground Truth Landing

### 11. Problem — The "Upload Documents" Tab Confuses First-Time Users

After v3 made Ground Truth directly navigable, the landing page still embedded the legacy `DataStudio` screen inside an "Upload Documents" tab. That screen had three structural problems:

1. **Tab name lied.** "Upload Documents" implied upload-is-here, but uploading was hidden behind a pencil icon inside `ADD COLLECTION`.
2. **Orphan toolbar.** A top bar (`Bulk question set upload`, `Select Metric Type`, `Generate Question Set`) operated on the row selected via radio button — but rendered *above* the table, so users hit global-looking controls before choosing a target.
3. **Unlabeled row verbs.** Each row had a radio, a pencil icon, and a `VIEW` button with no labels. The interaction model ("select row, then use toolbar") was invisible.

### 12. Decision — One Collection-First Tab With Inline Actions

The three Ground Truth tabs become:

```
┌──────────────────────────────────────────────────────┐
│  Collections  │  Bulk Q&A Upload  │  Import Traces   │
└──────────────────────────────────────────────────────┘
```

**Collections tab** is the default landing and owns all collection-level actions:

- Top bar: search input + `+ New Collection` button (no hidden modals triggered from row icons).
- Table columns: `Name | Source | Date | Actions`. Source chip is derived from `{flag, file_name}`:
  - `flag === "bulk"` → **Bulk CSV**
  - `file_name === "imported_from_databricks_traces"` → **Traces**
  - otherwise → **Documents**
- **One primary action per row**, chosen by source:
  - Documents → **Generate Q&A** (opens the new `GenerateQnaModal`).
  - Bulk CSV / Traces → **Review** (Q&A already exists, go straight to the grid).
- **Overflow `⋯` menu** per row:
  - `Upload Files` (Documents only — opens `EditCollection`)
  - `Review` (always — matches the existing "fetch excel sheet data; toast if empty" behavior)
  - `Delete` (destructive, error-colored)

**Bulk Q&A Upload tab** renders the existing `BulkUpload` component in a new `inline` mode — no Dialog shell — so the form sits directly in the tab. On successful upload, it refreshes collections and flips back to the Collections tab.

**Import Traces tab** is unchanged.

### 13. New `GenerateQnaModal` Replaces `SelectUserIntentModel`

The old flow was two hops: pick a metric type from the toolbar dropdown, then fill a second modal with sub-options. The new modal folds both hops into one dialog opened from the row's `Generate Q&A` button:

- Top: `Select Metric Type` (Accuracy / Toxicity / Bias)
- Q&A (Accuracy) branch → LLM / Rule checkboxes (default LLM)
- Toxic branch → Hate / Personal Attacks dropdown
- Bias branch → Gender / Political / Racial / Geographical dropdown
- `Generate` button validates and emits `{userIntent, selectedValue, qaOptions}` to the caller

`SelectUserIntentModel.jsx` is deleted. It was only imported by `DataStudio.jsx`.

### 14. Q&A Generation Lifecycle Migrates to Review.jsx

The generate-and-poll state machine (dispatch `generateQna` → receive `run_id` → poll `fetchQnaStatus` every 3s → navigate to review on SUCCESS) and its `sessionStorage`-based resume (`data_qna`, `selectedDataFile`) move from `DataStudio.jsx` into `Review.jsx`. The sessionStorage schema gains a `userIntent` field on `selectedDataFile` so a resumed job can navigate with the right `matrics` in route state.

An inline "Generating…" button with a spinner replaces the ambiguous toolbar-wide disabled state. The spinner only appears on the row whose generation is in flight — other rows remain interactive.

### 15. Deliberate Non-Goal — No "Q&A Ready" Status Bucket in v1

We considered a per-row state bucket (`Documents with Q&A` vs `Documents without Q&A`) to drive the primary action label. Rejected for v1: the only way to know Q&A exists today is to call `fetchExcelSheetData([collection_id])` per row, which would issue N parallel requests on every list render. Instead, the primary action is source-driven, and `⋯ → Review` is always available on every row as the escape hatch when Q&A already exists on a Documents collection. A future ADR can add a cheap status field if the backend exposes one.

### 16. Deleted Files

- `frontend/src/Components/DataStudio.jsx` — no standalone route; embedded use goes away.
- `frontend/src/Components/DataStudio.test.jsx` — replaced by `Review.collections.test.jsx`.
- `frontend/src/Components/Modal/SelectUserIntentModel.jsx` — replaced by `GenerateQnaModal.jsx`.

### 17. Files Added / Changed

| File | Change |
|------|--------|
| `frontend/src/Components/Modal/GenerateQnaModal.jsx` | **New** — combined metric-type + sub-option picker with `onGenerate({userIntent, selectedValue, qaOptions})` callback |
| `frontend/src/Components/Modal/BulkUpload.jsx` | Added `inline` + `onUploaded` props — renders form body without Dialog shell when inline; added test IDs for the new tab usage |
| `frontend/src/Components/GroundTruth/Review.jsx` | Rewrote `renderCollectionsTab` with per-row primary action + overflow menu; absorbed Q&A generate/poll + sessionStorage resume lifecycle from DataStudio; renamed "Upload Documents" tab to "Bulk Q&A Upload" using inline `BulkUpload`; added new state for AddCollection / EditCollection / GenerateQnaModal triggers |
| `frontend/src/Components/GroundTruth/Review.collections.test.jsx` | **New** — 19 tests covering tab structure, source-driven primary action, overflow menu, Add/Edit modals, Generate flow, session-storage resume, delete, search, empty state |

### 18. Test Results

- `npx vitest run`: 112 tests pass across 9 files (19 new Review collections-tab tests + 93 existing).
- `npx vite build`: clean, no broken imports from the deletions.

### 19. Consequences

**Positive**
- First-time users see a labeled table with an explicit `+ New Collection` CTA. No orphan toolbar.
- Every row's primary action is visible and labeled (`Generate Q&A` or `Review`). Secondary actions live in `⋯`.
- Bulk upload is its own tab, not a modal triggered from a toolbar button — consistent with how users mentally model it as a distinct entry path.
- In-flight generation gets a per-row spinner instead of globally disabling the screen.
- Component count drops: one screen (`Review.jsx`) owns the entire Ground Truth landing.

**Negative**
- `Review.jsx` grew to ~750 lines. A future refactor could extract `useQnaGeneration` hook and a `CollectionsTab` component.
- The generate-poll lifecycle remains a `setTimeout` + sessionStorage contraption. Switching to SSE or WebSocket push would remove the polling, but that's a backend change out of scope for this UX fix.

**Risks**
- `sessionStorage.selectedDataFile` schema changed (added `userIntent`). Users with an in-flight job across the v3→v4 upgrade will see the resume succeed but navigate without the `matrics` route-state field. Low impact — the Q&A review works without it.

