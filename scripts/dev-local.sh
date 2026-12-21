#!/usr/bin/env bash
# Local dev server (no Docker / Colima). Uses PostgreSQL from .env (local server auto-started).
# Builds the React frontend and starts FastAPI on port 8004.
#
# Prerequisites:
#   - .env configured (POSTGRES_*, Databricks keys, etc.)
#   - Python venv with requirements installed
#   - Node.js + npm (only to rebuild the frontend; falls back to existing frontend/dist/)
#
# Usage: ./scripts/dev-local.sh
#   --skip-build   Use existing frontend/dist/ (skip npm run build)
#   --skip-install Skip npm install when node_modules is missing

set -e
cd "$(dirname "$0")/.."
ROOT=$(pwd)

SKIP_BUILD=false
SKIP_INSTALL=false
for arg in "$@"; do
  case $arg in
    --skip-build) SKIP_BUILD=true ;;
    --skip-install) SKIP_INSTALL=true ;;
  esac
done

# Activate venv if present
if [ -d "venv" ]; then
  # shellcheck disable=SC1091
  source venv/bin/activate
elif [ -d ".venv" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

# Corporate TLS inspection (e.g. Zscaler) re-signs HTTPS with a CA that is in the macOS keychain
# but not in certifi, which breaks requests/httpx ("CERTIFICATE_VERIFY_FAILED"). Trust certifi + keychain.
if [ "$(uname)" = "Darwin" ] && [ -z "${SSL_CERT_FILE:-}" ] && [ -z "${REQUESTS_CA_BUNDLE:-}" ]; then
  CA_BUNDLE="${TMPDIR:-/tmp}/seal-ca-bundle.pem"
  {
    python -c "import certifi; print(open(certifi.where()).read())" 2>/dev/null
    security find-certificate -a -p /Library/Keychains/System.keychain \
      /System/Library/Keychains/SystemRootCertificates.keychain \
      "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null
  } > "$CA_BUNDLE"
  if grep -q BEGIN "$CA_BUNDLE"; then
    export SSL_CERT_FILE="$CA_BUNDLE" REQUESTS_CA_BUNDLE="$CA_BUNDLE"
  fi
fi

# Database: start the local PostgreSQL unless using a remote one / legacy Mongo
if [ -f .env ]; then set -a; . ./.env; set +a; fi
if [ "${SEAL_DB_BACKEND:-mongo}" = "postgres" ]; then
  case "${POSTGRES_HOST:-localhost}" in
    localhost|127.0.0.1|::1)
      if [ -z "${POSTGRES_URL:-}${DATABASE_URL:-}" ]; then
        ./scripts/setup_postgres.sh start || echo "    WARNING: could not start local PostgreSQL"
      fi ;;
  esac
fi

# No npm? Fall back to the prebuilt frontend instead of failing.
if [ "$SKIP_BUILD" = false ] && ! command -v npm >/dev/null 2>&1; then
  if [ -f frontend/dist/index.html ]; then
    echo "==> npm not found - using existing frontend/dist/ (install Node.js to rebuild the UI)"
    SKIP_BUILD=true
  else
    echo "ERROR: npm not found and frontend/dist/ is missing. Install Node.js (https://nodejs.org) and retry." >&2
    exit 1
  fi
fi

# Build React frontend
if [ "$SKIP_BUILD" = false ]; then
  echo "==> Building React frontend..."
  cd "$ROOT/frontend"

  if [ ! -d "node_modules" ] && [ "$SKIP_INSTALL" = false ]; then
    echo "    Installing npm packages..."
    npm install --legacy-peer-deps --silent
  fi

  VITE_API_URL="" npm run build
  echo "==> Frontend built to frontend/dist/"
  cd "$ROOT"
else
  echo "==> Skipping frontend build (--skip-build)"
fi

# Free port 8004 if something is already listening
if lsof -ti :8004 >/dev/null 2>&1; then
  echo "==> Port 8004 in use. Stopping existing process..."
  lsof -ti :8004 | xargs kill -9 2>/dev/null || true
  sleep 1
fi

echo "==> Starting FastAPI on http://localhost:8004"
echo "    (database backend: ${SEAL_DB_BACKEND:-mongo})"
echo ""

exec uvicorn app:app --host 0.0.0.0 --port 8004 --reload
