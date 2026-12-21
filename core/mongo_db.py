"""Database access layer.

The storage backend is chosen by ``SEAL_DB_BACKEND`` (``mongo`` = default/legacy,
``postgres`` = PostgreSQL plug-in).  Both are fully supported and each is imported only
when selected.
Class names are unchanged so existing services keep working: with the Postgres
backend, ``MongoDB().get_collection(name)`` returns a pymongo-compatible
collection backed by PostgreSQL (see ``core/pg_store.py``).
"""

import logging
import tempfile

from core import config

logger = logging.getLogger("seal.db")


def mongo_client(uri: str, **kwargs):
    """MongoClient that verifies TLS against certifi's CA bundle.

    The interpreter's default trust store can miss the Atlas issuer chain
    ("unable to get local issuer certificate"); certifi is always available.
    """
    import certifi
    from pymongo import MongoClient

    if uri.startswith("mongodb+srv://") or "tls=true" in uri.lower():
        kwargs.setdefault("tlsCAFile", certifi.where())
    return MongoClient(uri, **kwargs)


def _use_postgres(uri) -> bool:
    # An explicit Mongo URI (scripts / tests) always means Mongo.
    return config.db_backend == "postgres" and uri is None


def _pg_database(schema=None):
    """Postgres backend plug-in. Imported lazily: psycopg is only needed when it is selected."""
    from core.pg_store import database_from_config

    return database_from_config(schema)


class MongoDB:
    def __init__(self, uri: str = None, db_name: str = None):
        self.backend = "postgres" if _use_postgres(uri) else "mongo"
        if self.backend == "postgres":
            # Shared, pooled connection per process; never opened until first use.
            self.client = None
            self.db = _pg_database(db_name)
        else:
            self.client = mongo_client(uri or config.mongo_uri)
            self.db = self.client[db_name or config.database_name]

    def get_collection(self, collection_name: str):
        return self.db[collection_name]

    def ping(self) -> bool:
        """True when the backing database is reachable."""
        if self.backend == "postgres":
            return self.db.ping()
        try:
            self.client.admin.command("ping")
            return True
        except Exception as exc:  # pragma: no cover - depends on live server
            logger.error("MongoDB ping failed: %s", exc)
            return False

    def close(self):
        # The Postgres pool is shared process-wide, so individual instances must not close it.
        if self.client is not None:
            self.client.close()


class MongoUploader:
    def __init__(self, environment, data_base, collection):
        self.uri = self._get_uri(environment)
        self.data_base = data_base
        self.collection = collection

    def _get_uri(self, environment):
        if environment == "DEV":
            return config.mongo_uri
        else:
            raise ValueError("Invalid environment. Choose ONLY 'PROD Mongo Environment'.")

    def upload_documents(self, df):
        """Insert a dataframe / list of records into the configured store."""
        records = df.to_dict(orient="records") if hasattr(df, "to_dict") else df
        if not records:
            return
        if config.db_backend == "postgres":
            _pg_database(self.data_base).get_collection(self.collection).insert_many(records)
            logger.info("Uploaded %d documents to Postgres collection %s", len(records), self.collection)
            return
        client = mongo_client(self.uri)
        try:
            client[self.data_base][self.collection].insert_many(records)
        finally:
            client.close()


class MongoFileStore:
    """File storage for uploaded documents (GridFS on Mongo, ``bytea`` table on Postgres)."""

    def __init__(self, db_instance=None):
        from bson import ObjectId  # noqa: F401  (kept importable for callers)

        if db_instance is None and config.db_backend == "postgres":
            db_instance = _pg_database()
        if type(db_instance).__name__ == "PgDatabase":  # Postgres plug-in (imported only when in use)
            from core.pg_store import PgGridFS

            self.db = db_instance
            self.fs = PgGridFS(db_instance)
            return
        import gridfs
        if db_instance is None:
            client = mongo_client(config.mongo_uri)
            db_instance = client[config.database_name]
        self.db = db_instance
        self.fs = gridfs.GridFS(self.db)

    def store(self, filename: str, content: bytes, **metadata) -> str:
        """Store file, return file_id as string."""
        file_id = self.fs.put(content, filename=filename, **metadata)
        return str(file_id)

    def get(self, file_id: str) -> bytes:
        """Read file bytes by file_id."""
        from bson import ObjectId

        return self.fs.get(ObjectId(file_id)).read()

    def get_to_tempfile(self, file_id: str, suffix: str = "") -> str:
        """Read file to a temp file, return path. Caller must delete."""
        data = self.get(file_id)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.write(data)
        tmp.close()
        return tmp.name

    def delete(self, file_id: str):
        """Delete file."""
        from bson import ObjectId

        self.fs.delete(ObjectId(file_id))

    def exists(self, file_id: str) -> bool:
        """Check if a file exists."""
        from bson import ObjectId

        return self.fs.exists(ObjectId(file_id))
