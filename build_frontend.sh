#!/bin/sh
# Databricks Apps deploy hook, called by the root package.json "build" script.
# Rebuilds frontend/dist from frontend/src.
#
# Test gate: runs the Eval Studio vitest suite first; if any test fails the
# new bundle is NOT built and the committed frontend/dist keeps serving.
# Fail-safe: builds into frontend/dist_new and swaps it in only on success.
# On failure the committed frontend/dist is kept and the deploy still starts.
# The full npm/vite log tail is printed to stdout so it shows up in /logz,
# and is also left in frontend-build.log (served at /debug/frontend-build-log).

set -u
cd "$(dirname "$0")/frontend" || { echo "SEAL FRONTEND BUILD FAILED - no frontend dir"; exit 0; }
LOG=../frontend-build.log

echo "SEAL frontend build starting"
echo "SEAL env: node $(node -v 2>&1) | npm $(npm -v 2>&1) | registry $(npm config get registry 2>&1) | NODE_ENV=${NODE_ENV:-unset}"
free -m 2>/dev/null || true

rc=0
echo "===== npm install =====" > "$LOG"
npm install --include=dev --legacy-peer-deps --no-audit --no-fund >> "$LOG" 2>&1 || rc=$?
if [ "$rc" -eq 0 ]; then
  VITEST_JS=node_modules/vitest/vitest.mjs
  echo "===== vitest (src/Components/EvalStudio) =====" >> "$LOG"
  if [ -f "$VITEST_JS" ]; then
    node "$VITEST_JS" run src/Components/EvalStudio >> "$LOG" 2>&1 || rc=$?
  else
    echo "vitest not installed by npm install (node_modules/vitest missing)" >> "$LOG"
    rc=3
  fi
  if [ "$rc" -eq 0 ]; then
    echo "SEAL frontend tests PASSED"
  else
    echo "SEAL FRONTEND TESTS FAILED (exit $rc) - skipping build"
  fi
fi
if [ "$rc" -eq 0 ]; then
  # Call vite's JS entry with node directly: `npx vite` exited 127
  # (command not found) in the Databricks Apps build environment.
  VITE_JS=node_modules/vite/bin/vite.js
  {
    echo "===== vite build ====="
    echo "vite entry: $(ls -la "$VITE_JS" 2>&1)"
    echo "vite version: $(node -p "require('./node_modules/vite/package.json').version" 2>&1)"
  } >> "$LOG"
  if [ -f "$VITE_JS" ]; then
    VITE_API_URL= node "$VITE_JS" build --outDir dist_new --emptyOutDir >> "$LOG" 2>&1 || rc=$?
  else
    echo "vite not installed by npm install (node_modules/vite missing)" >> "$LOG"
    rc=2
  fi
fi

echo "----- SEAL frontend build log (last 150 lines) -----"
tail -n 150 "$LOG"
echo "----- SEAL end of build log -----"

if [ "$rc" -eq 0 ] && [ -f dist_new/index.html ]; then
  rm -rf dist && mv dist_new dist
  echo "SEAL frontend build OK"
  status=OK
else
  echo "SEAL FRONTEND BUILD FAILED (exit $rc) - serving committed dist"
  rm -rf dist_new
  status=FAILED
fi

# Use the app's virtualenv python (has databricks-sdk); `python` is not on
# PATH during the build and the system python3 lacks the SDK.
PY=""
for cand in ../.venv/bin/python python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then PY="$cand"; break; fi
done
if [ -n "$PY" ]; then "$PY" ../build_log_upload.py "$LOG" "$status" 2>&1 || true; fi
exit 0
