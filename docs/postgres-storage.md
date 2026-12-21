# PostgreSQL storage backend

SEAL can store its data in **MongoDB** (default) or **PostgreSQL**. Both are supported; you pick one
with a single environment variable. The Postgres code lives in its own module
(`core/pg_store.py`) and is only imported when selected, so Mongo-only setups never need `psycopg`.

## Switching backends

| `SEAL_DB_BACKEND` | Storage |
|---|---|
| `mongo` (default) | MongoDB / Atlas, GridFS for files |
| `postgres` | PostgreSQL, `bytea` table for files |

All settings live in `.env` (gitignored). **Never commit credentials**; `.env.example` only holds
placeholders. Real values go in `.env` or your shell / deployment secret store.

```bash
SEAL_DB_BACKEND=postgres
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_USER=<user>
POSTGRES_PASSWORD=<password>
POSTGRES_DB=<database>
POSTGRES_SSLMODE=prefer        # "require" for remote/managed servers

# or one URL instead of the individual settings:
# POSTGRES_URL=postgresql://<user>:<password>@<host>:5432/<database>

# optional
POSTGRES_SCHEMA=seal_dev       # default: SEAL_MONGODB_DATABASE_NAME or seal_dev
POSTGRES_POOL_MIN=1
POSTGRES_POOL_MAX=10
POSTGRES_CONNECT_TIMEOUT=10
SEAL_LOG_LEVEL=INFO
```

Note: `.env` takes precedence over variables exported in your shell.
Passwords are masked in all log output.

## Local PostgreSQL (no Docker / sudo)

```bash
./scripts/setup_postgres.sh install   # download binaries, init cluster, create role + database from .env
./scripts/setup_postgres.sh status    # running? can .env credentials connect?
./scripts/setup_postgres.sh stop | start
./scripts/setup_postgres.sh reset     # DELETE the local data (asks for confirmation)
```

Binaries and data live in `~/.local/seal-postgres/` (override with `SEAL_PG_HOME`). The server log is
`~/.local/seal-postgres/postgres.log`. `./scripts/dev.sh` and `./scripts/dev-local.sh` start it
automatically when `SEAL_DB_BACKEND=postgres` and the host is local.

Using your own server (Homebrew, Postgres.app, RDS, ...)? Skip the script and fill in `.env`. The
database must exist; SEAL creates its schema and tables on first use (the user needs `CREATE` on the
database).

## How data is stored

SEAL's services use a document (Mongo-style) API, so Postgres holds **documents in JSONB**:

* **One schema** per environment (`POSTGRES_SCHEMA`, default `seal_dev`).
* **One table per collection** (`generated_qna`, `eval_collection`, `alerts`, ...), created on demand:

  ```sql
  CREATE TABLE <schema>.<collection> (
      _id text PRIMARY KEY,   -- type-prefixed key, e.g. 'o:6ad9f8...' (ObjectId) or 's:my-id' (string)
      doc jsonb NOT NULL      -- the full document, including its own "_id"
  );
  CREATE INDEX <collection>_doc_gin ON <schema>.<collection> USING gin (doc jsonb_path_ops);
  ```
* **Files** (uploaded documents) go to `<schema>.fs_files`
  (`_id, filename, metadata jsonb, length, upload_date, content bytea`), the replacement for GridFS.
* **Special types** are tagged inside the JSON so they round-trip exactly:

  | Python / Mongo value | Stored in `doc` as |
  |---|---|
  | `ObjectId` | `{"$oid": "<24 hex>"}` |
  | `datetime` (UTC, naive) | `{"$date": "2026-01-02T03:04:05.000000"}` |
  | `bytes` | `{"$bin": "<base64>"}` |
  | `NaN` / `Infinity` | `{"$num": "nan"}` / `"inf"` / `"-inf"` |
  | everything else | plain JSON |

* **Queries**: the app's filters (`$gte`, `$in`, `$or`, `$elemMatch`, ...) and aggregation pipelines
  are evaluated in Python. Simple equality filters are first narrowed in SQL using the GIN index.
  Updates run in a transaction with row locks, so they are atomic.

## Querying the data

### 1. The bundled helper (read-only, uses `.env`)

```bash
python scripts/pg_query.py --tables
python scripts/pg_query.py "SELECT _id, doc->>'question' AS question FROM generated_qna LIMIT 5"
python scripts/pg_query.py --json "SELECT doc FROM alerts ORDER BY doc->'timestamp'->>'\$date' DESC LIMIT 1"
```

It runs in a read-only transaction and sets the search path to the SEAL schema, so table names need
no prefix.

### 2. A GUI (recommended for browsing)

PyCharm *Database* tool window, DBeaver, DataGrip, TablePlus or pgAdmin: create a PostgreSQL data
source with the host, port, database, user and password from your `.env`, and make sure the schema
(`seal_dev`) is selected. The local server has no `psql` binary; to get one run
`brew install libpq` or use any GUI above.

### 3. psql (if installed)

```bash
psql "host=$POSTGRES_HOST port=$POSTGRES_PORT dbname=$POSTGRES_DB user=$POSTGRES_USER" \
     -c "SET search_path TO seal_dev" -c "SELECT count(*) FROM generated_qna"
# password: export PGPASSWORD from .env or use ~/.pgpass (never put it on the command line)
```

### Handy SQL

```sql
SET search_path TO seal_dev;

-- field access: ->> returns text, -> returns JSON, #>> follows a path
SELECT _id, doc->>'question', doc#>>'{meta,user}' FROM generated_qna LIMIT 10;

-- filter on a field (use ::numeric to compare numbers)
SELECT count(*) FROM generated_qna WHERE doc->>'question_set_id' = 'my-set';
SELECT * FROM eval_collection WHERE (doc->>'score')::numeric >= 0.8;

-- containment: uses the GIN index; also matches array members
SELECT * FROM generated_qna WHERE doc @> '{"question_set_id": "my-set"}';
SELECT * FROM alerts WHERE doc @> '{"status": "open"}';

-- dates are tagged objects
SELECT doc->'created_at'->>'$date' FROM alerts ORDER BY 1 DESC LIMIT 5;
SELECT * FROM alerts WHERE (doc->'timestamp'->>'$date')::timestamp > now() - interval '1 day';

-- arrays and nested documents
SELECT _id, jsonb_array_length(doc->'response') FROM eval_collection;
SELECT e._id, r->>'question' FROM eval_collection e, jsonb_array_elements(e.doc->'response') r;

-- group / count
SELECT doc->>'status' AS status, count(*) FROM alerts GROUP BY 1;

-- speed up a hot field with an expression index
CREATE INDEX ON generated_qna ((doc->>'question_set_id'));
```

### From Python

```python
from core.mongo_db import MongoDB            # honours SEAL_DB_BACKEND
col = MongoDB().get_collection("alerts")
col.find({"status": "open"}).sort("timestamp", -1).limit(10)   # same API for both backends
```

## Migrating existing MongoDB data

```bash
python scripts/migrate_mongo_to_postgres.py --dry-run     # counts only
python scripts/migrate_mongo_to_postgres.py               # copy collections + GridFS files (re-runnable)
```

It reads Mongo using the existing `MONGO_URI` / `MONGODB_*` settings and writes to the Postgres from
`.env`. Documents are upserted by `_id`, so it is safe to repeat.

## Errors you may see

| Message | Meaning / fix |
|---|---|
| `Cannot connect to PostgreSQL (...)` | Server down or wrong host/port/credentials. Check `.env`, run `./scripts/setup_postgres.sh status`. |
| `User lacks permission to create schema` | Create the schema yourself or set `POSTGRES_SCHEMA` to an existing one. |
| `DuplicateKeyError` | A document with the same `_id` already exists in that collection. |
| `... is not supported by the PostgreSQL backend` | A Mongo operator the adapter doesn't implement; use the Mongo backend or add support in `core/pg_store.py`. |

## Tests

```bash
python -m pytest tests/test_pg_store.py     # runs against the Postgres in .env; skipped if unreachable
```
