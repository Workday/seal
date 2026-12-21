#!/usr/bin/env python
"""Run a read-only SQL query against the SEAL PostgreSQL (credentials from .env).

    python scripts/pg_query.py --tables            # list collections + row counts
    python scripts/pg_query.py "SELECT _id, doc->>'name' AS name FROM generated_qna LIMIT 5"
    python scripts/pg_query.py --json "SELECT doc FROM alerts LIMIT 1"

Unqualified table names resolve to the SEAL schema (POSTGRES_SCHEMA, default seal_dev).
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402

from core import config  # noqa: E402
from core.pg_store import build_conninfo  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?", help="SQL to run (read-only transaction)")
    ap.add_argument("--tables", action="store_true", help="list tables with row counts")
    ap.add_argument("--json", action="store_true", help="print rows as JSON")
    ap.add_argument("--max-width", type=int, default=60, help="truncate cell text (default 60)")
    args = ap.parse_args()
    if not args.query and not args.tables:
        ap.error("give a query or --tables")

    conninfo = build_conninfo(
        url=config.postgres_url, host=config.postgres_host, port=config.postgres_port,
        user=config.postgres_user, password=config.postgres_password,
        dbname=config.postgres_db, sslmode=config.postgres_sslmode,
    )
    try:
        with psycopg.connect(conninfo, connect_timeout=config.postgres_connect_timeout) as conn:
            conn.read_only = True  # this helper can never modify data
            conn.execute(sql.Composed([
                sql.SQL("SET search_path TO "),
                sql.Identifier(config.postgres_schema),
                sql.SQL(", public"),
            ]))
            if args.tables:
                names = [r[0] for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema=%s ORDER BY 1",
                    (config.postgres_schema,))]
                rows = [
                    (n, conn.execute(sql.Composed([sql.SQL("SELECT count(*) FROM "), sql.Identifier(n)])).fetchone()[0])
                    for n in names
                ]
                cols = ["table", "rows"]
            else:
                cur = conn.execute(args.query)
                cols = [d.name for d in cur.description] if cur.description else []
                rows = cur.fetchall() if cur.description else []
    except psycopg.Error as exc:
        print(f"ERROR: {str(exc).strip().splitlines()[0]}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps([dict(zip(cols, r)) for r in rows], default=str, indent=2))
        return 0

    def cell(v):
        text = json.dumps(v, default=str) if isinstance(v, (dict, list)) else str(v)
        return text.replace("\n", " ")[: args.max_width]

    table = [[cell(v) for v in r] for r in rows]
    widths = [max([len(c)] + [len(r[i]) for r in table]) for i, c in enumerate(cols)]
    print(" | ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("-+-".join("-" * w for w in widths))
    for r in table:
        print(" | ".join(v.ljust(w) for v, w in zip(r, widths)))
    print(f"({len(rows)} row{'s' if len(rows) != 1 else ''})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
