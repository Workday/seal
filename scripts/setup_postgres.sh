#!/usr/bin/env bash
# Install / manage a LOCAL PostgreSQL for SEAL (no Docker, no Homebrew, no sudo).
#
# Downloads official PostgreSQL binaries into ~/.local/seal-postgres, initialises a
# cluster and creates the SEAL role + database from your .env (POSTGRES_* vars).
#
# Usage:  ./scripts/setup_postgres.sh [install|start|stop|status|reset]
#   install  download binaries, init cluster, start server, create role/db  (idempotent)
#   start    start the server (installs first if needed)
#   stop     stop the server
#   status   show whether the server is running and reachable with your .env credentials
#   reset    DELETE the local cluster data directory (asks for confirmation)
#
# Already have Postgres (Homebrew, Postgres.app, RDS, ...)? Skip this script and just put
# your credentials in .env — see .env.example.

set -euo pipefail
cd "$(dirname "$0")/.."

PG_VERSION="${PG_VERSION:-16.15.0}"
PG_HOME="${SEAL_PG_HOME:-$HOME/.local/seal-postgres}"
PG_DATA="$PG_HOME/data"
PG_LOG="$PG_HOME/postgres.log"

if [ -f .env ]; then set -a; . ./.env; set +a; fi
PGHOST_="${POSTGRES_HOST:-localhost}"
PGPORT_="${POSTGRES_PORT:-5432}"
PGUSER_="${POSTGRES_USER:-seal}"
PGPASS_="${POSTGRES_PASSWORD:-}"
PGDB_="${POSTGRES_DB:-seal_dev}"

PY="python3"
[ -x ".venv/bin/python" ] && PY=".venv/bin/python"
[ -x "venv/bin/python" ] && PY="venv/bin/python"

log() { echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

case "$PGHOST_" in localhost|127.0.0.1|::1) ;; *) die "POSTGRES_HOST=$PGHOST_ is remote; this script only manages a local server." ;; esac

platform_artifact() {
  local os arch
  os=$(uname -s | tr '[:upper:]' '[:lower:]'); arch=$(uname -m)
  case "$os-$arch" in
    darwin-arm64)  echo "darwin-arm64v8" ;;
    darwin-x86_64) echo "darwin-amd64" ;;
    linux-x86_64)  echo "linux-amd64" ;;
    linux-aarch64|linux-arm64) echo "linux-arm64v8" ;;
    *) die "Unsupported platform $os-$arch. Install PostgreSQL yourself and set POSTGRES_* in .env." ;;
  esac
}

is_running() { "$PG_HOME/current/bin/pg_ctl" -D "$PG_DATA" status >/dev/null 2>&1; }

install_binaries() {
  [ -x "$PG_HOME/current/bin/postgres" ] && return 0
  command -v curl >/dev/null || die "curl is required"
  command -v unzip >/dev/null || die "unzip is required"
  local art tmp url
  art=$(platform_artifact)
  url="https://repo1.maven.org/maven2/io/zonky/test/postgres/embedded-postgres-binaries-$art/$PG_VERSION/embedded-postgres-binaries-$art-$PG_VERSION.jar"
  log "Downloading PostgreSQL $PG_VERSION ($art)..."
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  curl -fsSL -o "$tmp/pg.jar" "$url" || die "Download failed: $url (corporate proxy? set CURL_CA_BUNDLE)"
  (cd "$tmp" && unzip -oq pg.jar)
  mkdir -p "$PG_HOME/$PG_VERSION"
  tar -xJf "$tmp"/*.txz -C "$PG_HOME/$PG_VERSION" || die "Could not extract PostgreSQL archive"
  ln -sfn "$PG_VERSION" "$PG_HOME/current"
  log "Installed PostgreSQL to $PG_HOME/$PG_VERSION"
}

init_cluster() {
  [ -f "$PG_DATA/PG_VERSION" ] && return 0
  [ -n "$PGPASS_" ] || die "Set POSTGRES_PASSWORD in .env before installing (it becomes the local DB password)."
  log "Initialising cluster in $PG_DATA ..."
  local pwfile; pwfile=$(mktemp); printf '%s' "$PGPASS_" > "$pwfile"; chmod 600 "$pwfile"
  "$PG_HOME/current/bin/initdb" -D "$PG_DATA" -U "$PGUSER_" --auth=scram-sha-256 --pwfile="$pwfile" -E UTF8 >/dev/null
  rm -f "$pwfile"
}

start_server() {
  if is_running; then log "PostgreSQL already running"; return 0; fi
  if (exec 3<>/dev/tcp/127.0.0.1/"$PGPORT_") 2>/dev/null; then
    log "Port $PGPORT_ is already served by another PostgreSQL - using it as-is"; return 0
  fi
  log "Starting PostgreSQL on port $PGPORT_ ..."
  "$PG_HOME/current/bin/pg_ctl" -D "$PG_DATA" -l "$PG_LOG" -o "-p $PGPORT_" -w start >/dev/null \
    || die "Failed to start. See $PG_LOG"
}

create_database() {
  POSTGRES_HOST="$PGHOST_" POSTGRES_PORT="$PGPORT_" POSTGRES_USER="$PGUSER_" POSTGRES_PASSWORD="$PGPASS_" \
  POSTGRES_DB="$PGDB_" "$PY" - <<'PYEOF' || die "Could not create database (is psycopg installed? pip install 'psycopg[binary,pool]')"
import os, psycopg
from psycopg import sql
c = psycopg.connect(host=os.environ["POSTGRES_HOST"], port=os.environ["POSTGRES_PORT"], user=os.environ["POSTGRES_USER"],
                    password=os.environ["POSTGRES_PASSWORD"], dbname="postgres", autocommit=True)
db = os.environ["POSTGRES_DB"]
if not c.execute("SELECT 1 FROM pg_database WHERE datname=%s", (db,)).fetchone():
    c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    print(f"    created database {db}")
else:
    print(f"    database {db} already exists")
PYEOF
}

cmd="${1:-install}"
case "$cmd" in
  install|start)
    install_binaries; init_cluster; start_server; create_database
    log "Ready: postgresql://$PGUSER_:***@$PGHOST_:$PGPORT_/$PGDB_"
    ;;
  stop)
    if is_running; then "$PG_HOME/current/bin/pg_ctl" -D "$PG_DATA" -m fast stop >/dev/null; log "Stopped"; else log "Not running"; fi
    ;;
  status)
    if is_running; then log "Local server running (data: $PG_DATA)"; else log "Local server not running"; fi
    POSTGRES_HOST="$PGHOST_" POSTGRES_PORT="$PGPORT_" POSTGRES_USER="$PGUSER_" POSTGRES_PASSWORD="$PGPASS_" POSTGRES_DB="$PGDB_" \
    "$PY" -c "
import os, psycopg
try:
    psycopg.connect(host=os.environ['POSTGRES_HOST'], port=os.environ['POSTGRES_PORT'], user=os.environ['POSTGRES_USER'],
                    password=os.environ['POSTGRES_PASSWORD'], dbname=os.environ['POSTGRES_DB'], connect_timeout=3).close()
    print('    connection with .env credentials: OK')
except Exception as e:
    print('    connection with .env credentials: FAILED -', str(e).strip().splitlines()[0]); raise SystemExit(1)
"
    ;;
  reset)
    read -r -p "This DELETES all local SEAL data in $PG_DATA. Type 'yes' to continue: " ans
    [ "$ans" = "yes" ] || die "Aborted"
    is_running && "$PG_HOME/current/bin/pg_ctl" -D "$PG_DATA" -m fast stop >/dev/null
    rm -rf "$PG_DATA"; log "Data directory removed. Run '$0 install' to recreate."
    ;;
  *) die "Unknown command '$cmd'. Use: install | start | stop | status | reset" ;;
esac
