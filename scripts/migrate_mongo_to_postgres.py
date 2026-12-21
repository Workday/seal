#!/usr/bin/env python
"""Copy existing SEAL data from MongoDB (incl. GridFS files) into PostgreSQL.

Reads Mongo via MONGO_URI / MONGODB_* and SEAL_MONGODB_DATABASE_NAME, writes to the
PostgreSQL configured by POSTGRES_* (see .env.example).  Safe to re-run: documents are
upserted by ``_id``.

    python scripts/migrate_mongo_to_postgres.py [--dry-run] [--collections a,b]
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.mongo_db import mongo_client  # noqa: E402

from core import config  # noqa: E402
from core.mongo_db import _pg_database  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("migrate")

BATCH = 500


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="count documents only, write nothing")
    ap.add_argument("--collections", help="comma separated subset (default: all)")
    args = ap.parse_args()

    mongo = mongo_client(config.mongo_uri, serverSelectionTimeoutMS=8000)
    try:
        mongo.admin.command("ping")
    except Exception as exc:
        log.error("Cannot reach MongoDB (%s): %s", config.database_name, exc)
        return 2
    src = mongo[config.database_name]
    pg = _pg_database()
    if not args.dry_run and not pg.ping():
        log.error("Cannot reach PostgreSQL - check POSTGRES_* settings")
        return 2

    names = [n for n in src.list_collection_names() if not n.startswith("fs.") and not n.startswith("system.")]
    if args.collections:
        wanted = {c.strip() for c in args.collections.split(",")}
        names = [n for n in names if n in wanted]
    failures = 0
    for name in sorted(names):
        total = src[name].estimated_document_count()
        log.info("%s: %d documents", name, total)
        if args.dry_run:
            continue
        dst = pg[name]
        done = 0
        try:
            for doc in src[name].find({}):
                dst.replace_one({"_id": doc["_id"]}, doc, upsert=True)
                done += 1
                if done % BATCH == 0:
                    log.info("  %s: %d/%d", name, done, total)
        except Exception:
            failures += 1
            log.exception("  %s: FAILED after %d documents (continuing)", name, done)
            continue
        log.info("  %s: copied %d", name, done)

    # GridFS -> fs_files (ids preserved so folder_name references keep working)
    files = list(src["fs.files"].find({})) if "fs.files" in src.list_collection_names() else []
    log.info("GridFS files: %d", len(files))
    if files and not args.dry_run:
        import gridfs
        from psycopg import sql

        fs = gridfs.GridFS(src)
        from core.pg_store import PgGridFS, _dumps

        store = PgGridFS(pg)
        tbl = store._table()
        for f in files:
            try:
                data = fs.get(f["_id"]).read()
                with pg.connection() as conn:
                    conn.execute(
                        sql.Composed([
                            sql.SQL("INSERT INTO "),
                            tbl,
                            sql.SQL(
                                " (_id, filename, metadata, length, content) VALUES (%s,%s,%s::jsonb,%s,%s) "
                                "ON CONFLICT (_id) DO UPDATE SET content = EXCLUDED.content, filename = EXCLUDED.filename"
                            ),
                        ]),
                        (str(f["_id"]), f.get("filename", ""), _dumps(f.get("metadata") or {}), len(data), data),
                    )
            except Exception:
                failures += 1
                log.exception("  file %s FAILED", f.get("_id"))
    log.info("Done%s. %d failure(s).", " (dry run)" if args.dry_run else "", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
