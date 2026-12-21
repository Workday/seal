"""Generic Unity Catalog table importer with a per-format row mapper.

Unifies the platform's SQL-warehouse import paths behind one surface:
pick a UC table + a `format`, and each row is mapped to the canonical
`imported_traces` document shape by the format's mapper — so the trace
is judgeable / drift-trackable / browsable exactly like an MLflow import.

Supported formats (FORMAT_REGISTRY):
  - "agentforce"      → Salesforce/Agentforce messaging sessions
                        (Chat_Transcript__c), mapped by
                        AgentforceChatImportService.row_to_trace_doc.
  - "mlflow_unified"  → the mlflow_experiment_trace_unified view (and any
                        table with the same trace_id/request/response/…
                        columns), mapped by
                        DatabricksQueryService._sql_row_to_trace_doc.

Two entry points per format:
  - import_from_sql(...)  — live UC-table read (SQL warehouse).
  - import_from_rows(...) — already-parsed rows (CSV upload path); no
                            network, so it works today even when the UC
                            grant is missing.

Connection + auth reuse AgentforceChatImportService (CLI-token mint,
use_cloud_fetch=False) so there's one place that path is maintained.
"""
from __future__ import annotations

from core.time_utils import utc_now
from typing import Any, Callable, Dict, List, Optional

from services.agentforce_chat_import_service import (
    AgentforceChatImportService,
    mint_cli_token,
)
from core import config as _cfg


# --- per-format row mappers -----------------------------------------

def _map_agentforce(row: dict, *, import_id: str, source_tag: str,
                    collection_id: str, cols: Dict[str, str]) -> Optional[dict]:
    doc = AgentforceChatImportService.row_to_trace_doc(
        row, import_id=import_id, source_tag=source_tag,
        collection_id=collection_id,
        transcript_col=cols["transcript_col"],
        id_col=cols["id_col"], created_col=cols["created_col"],
    )
    # skip empty transcripts (nothing to score)
    return doc if doc.get("extracted_response") else None


def _map_mlflow_unified(row: dict, *, import_id: str, source_tag: str,
                        collection_id: str, cols: Dict[str, str]) -> Optional[dict]:
    from services.databricks_query_service import DatabricksQueryService
    doc = DatabricksQueryService._sql_row_to_trace_doc(row)
    if not doc.get("trace_id"):
        return None
    # Stamp the import-batch identity the mapper leaves to the caller
    # (matches how ADR-030 monthly-sampling stamps its docs).
    now = utc_now().isoformat() + "Z"
    doc.setdefault("import_id", import_id)
    doc.setdefault("import_name", f"uc-{source_tag}")
    doc.setdefault("imported_at", now)
    # collection_id is the "folder" a dataset lives in (shared with Eval
    # Studio Collections); defaults to source_tag so a dataset with no
    # explicit collection still groups. Stamped top-level + on tags.
    doc["collection_id"] = collection_id
    tags = dict(doc.get("tags") or {})
    tags.setdefault("source", "databricks_sql")
    tags["source_tag"] = source_tag
    tags["collection_id"] = collection_id
    doc["tags"] = tags
    if not doc.get("spans"):
        from services.trace_import_service import synthesize_spans_from_messages
        doc["spans"] = synthesize_spans_from_messages(doc)
    return doc


# --- format registry ------------------------------------------------
# Each format declares: label, default table, the SELECT column set (keyed
# by the role each column plays), and its row→doc mapper.

FORMAT_REGISTRY: Dict[str, dict] = {
    "agentforce": {
        "label": "Agentforce chat (Salesforce messaging sessions)",
        "default_table": _cfg.agentforce_uc_table,
        "columns": {
            "id_col": "Id",
            "transcript_col": "Chat_Transcript__c",
            "created_col": "CreatedDate",
            "modified_col": "LastModifiedDate",
            "ingested_col": "_ingested_at_utc",
        },
        "select_cols": lambda c: [c["id_col"], c["transcript_col"],
                                  c["created_col"], c["modified_col"], c["ingested_col"]],
        "where": lambda c: f"{c['transcript_col']} IS NOT NULL",
        "order_col": "created_col",
        "mapper": _map_agentforce,
    },
    "mlflow_unified": {
        "label": "MLflow unified traces (experiment_trace_unified view)",
        "default_table": _cfg.mlflow_unified_uc_table,
        "columns": {
            "trace_id_col": "trace_id",
            "request_time_col": "request_time",
        },
        "select_cols": lambda c: [
            "trace_id", "client_request_id", "request_time", "state",
            "execution_duration_ms", "request", "response",
            "trace_metadata", "tags",
        ],
        "where": lambda c: "request IS NOT NULL",
        "order_col": "request_time_col",
        "mapper": _map_mlflow_unified,
    },
}


def list_formats() -> List[dict]:
    """UI-facing format catalog for the dropdown."""
    return [
        {
            "format": key,
            "label": spec["label"],
            "default_table": spec["default_table"],
            "columns": spec["columns"],
        }
        for key, spec in FORMAT_REGISTRY.items()
    ]


class UCTableImportService:
    def __init__(self, http_path: Optional[str] = None,
                 access_token: Optional[str] = None,
                 profile: Optional[str] = None):
        # Reuse the agentforce reader for connection + auth (one place).
        # http_path=None → AgentforceChatImportService reads
        # DATABRICKS_SQL_HTTP_PATH from config, then prod default.
        self._reader = AgentforceChatImportService(
            profile=profile,
            http_path=http_path,
            access_token=access_token,
        )

    def close(self):
        self._reader.close()

    def ping(self) -> dict:
        return self._reader.ping()

    def latest_value(self, table: str, column: str = "CreatedDate") -> Optional[str]:
        """MAX(column) currently present in `table`.

        Data-driven watermark check: lets a caller compare "latest date in
        the table right now" against what it saw last time, instead of
        relying on wall-clock time as the import cutoff (which would be
        wrong if the source table hasn't been touched since the last run).
        """
        safe_col = self._reader._safe_ident(column)
        safe_table = self._reader._safe_table(table)
        query = " ".join(["SELECT MAX(", safe_col, ") FROM", safe_table])
        with self._reader.cursor() as cur:
            cur.execute(query)
            row = cur.fetchone()
            return str(row[0]) if row and row[0] is not None else None

    def earliest_value(self, table: str, column: str = "CreatedDate") -> Optional[str]:
        """MIN(column) currently present in `table`."""
        safe_col = self._reader._safe_ident(column)
        safe_table = self._reader._safe_table(table)
        query = " ".join(["SELECT MIN(", safe_col, ") FROM", safe_table])
        with self._reader.cursor() as cur:
            cur.execute(query)
            row = cur.fetchone()
            return str(row[0]) if row and row[0] is not None else None

    def list_distinct_dates(self, table: str, column: str = "CreatedDate",
                            limit: int = 60) -> List[str]:
        """Distinct calendar days present in `column`, newest first.

        Powers a date-picker UI so a user only ever picks a day that
        actually has data, instead of a free-form calendar control.
        """
        with self._reader.cursor() as cur:
            cur.execute(
                f"SELECT DISTINCT CAST({column} AS DATE) AS d FROM {table} "
                f"ORDER BY d DESC LIMIT {int(limit)}"
            )
            rows = cur.fetchall()
            return [str(r[0]) for r in rows if r[0] is not None]

    def describe(self, table: str) -> list:
        rows = self._reader.describe(table)
        return [{"name": n, "type": t} for n, t in rows]

    # -- SQL import --------------------------------------------------
    def import_from_sql(
        self,
        db,
        *,
        fmt: str,
        table: Optional[str] = None,
        limit: int = 100,
        since: Optional[str] = None,
        until: Optional[str] = None,
        source_tag: str = "uc-import",
        import_id: Optional[str] = None,
        collection_id: Optional[str] = None,
        user_name: str = "",
        col_overrides: Optional[Dict[str, str]] = None,
        collection: str = "imported_traces",
    ) -> dict:
        spec = self._spec(fmt)
        cols = {**spec["columns"], **(col_overrides or {})}
        table = table or spec["default_table"]
        safe_table = self._reader._safe_table(table)
        order_col = cols.get(spec["order_col"], "")
        safe_order_col = self._reader._safe_ident(order_col) if order_col else ""
        select_cols = [self._reader._safe_ident(c) for c in spec["select_cols"](cols)]
        select = ", ".join(select_cols)
        where_parts = [spec["where"](cols)]
        params: Dict[str, Any] = {}
        if since and safe_order_col:
            where_parts.append(" ".join([safe_order_col, ">= %(since)s"]))
            params["since"] = since
        # `until` (upper bound) makes a bounded window — e.g. one week —
        # so weekly slices are exact rather than "N most-recent since X".
        if until and safe_order_col:
            where_parts.append(" ".join([safe_order_col, "< %(until)s"]))
            params["until"] = until
        query_parts = ["SELECT", select, "FROM", safe_table, "WHERE", " AND ".join(where_parts)]
        if safe_order_col:
            query_parts.extend(["ORDER BY", safe_order_col, "DESC"])
        # limit <= 0 means "no cap" — needed for bounded since/until windows
        # where the caller wants every row in the window, not the newest N.
        if int(limit) > 0:
            query_parts.append("LIMIT %(limit)s")
            params["limit"] = int(limit)
        q = " ".join(query_parts)

        with self._reader.cursor() as cur:
            cur.execute(q, params)
            colnames = [d[0] for d in cur.description]
            rows = [dict(zip(colnames, r)) for r in cur.fetchall()]

        return self._write(db, rows, fmt=fmt, cols=cols,
                           source_tag=source_tag, collection=collection,
                           read_via="sql", import_id=import_id,
                           collection_id=collection_id, user_name=user_name)

    # -- CSV / already-parsed rows ----------------------------------
    def import_from_rows(
        self,
        db,
        rows: List[dict],
        *,
        fmt: str,
        source_tag: str = "uc-csv",
        import_id: Optional[str] = None,
        collection_id: Optional[str] = None,
        user_name: str = "",
        col_overrides: Optional[Dict[str, str]] = None,
        collection: str = "imported_traces",
    ) -> dict:
        spec = self._spec(fmt)
        cols = {**spec["columns"], **(col_overrides or {})}
        return self._write(db, rows, fmt=fmt, cols=cols,
                           source_tag=source_tag, collection=collection,
                           read_via="rows", import_id=import_id,
                           collection_id=collection_id, user_name=user_name)

    # -- shared write path ------------------------------------------
    def _write(self, db, rows, *, fmt, cols, source_tag, collection, read_via,
               import_id: Optional[str] = None,
               collection_id: Optional[str] = None,
               user_name: str = "") -> dict:
        spec = self._spec(fmt)
        mapper: Callable = spec["mapper"]
        # Caller may pin import_id (e.g. a week-encoded batch id for
        # trajectory bucketing); otherwise auto-generate a unique one.
        if not import_id:
            import_id = f"imp-uc-{fmt}-{utc_now().strftime('%Y%m%d%H%M%S')}"
        # collection_id is the folder the dataset lives in; default to the
        # dataset key (source_tag) so an unassigned dataset still groups.
        collection_id = collection_id or source_tag
        col = db.get_collection(collection) if hasattr(db, "get_collection") else db[collection]
        upserted, skipped, adapters = 0, 0, {}
        for row in rows:
            doc = mapper(row, import_id=import_id, source_tag=source_tag,
                         collection_id=collection_id, cols=cols)
            if not doc:
                skipped += 1
                continue
            adapters[doc.get("_adapter", fmt)] = adapters.get(doc.get("_adapter", fmt), 0) + 1
            col.replace_one({"trace_id": doc["trace_id"]}, doc, upsert=True)
            upserted += 1
        # Collection registration happens at convert time
        # (TraceImportService.convert_to_ground_truth), not here — importing
        # alone no longer creates a second, empty-of-Q&A collection.
        return {
            "import_id": import_id,
            "format": fmt,
            "source_tag": source_tag,
            "collection_id": collection_id,
            "read_via": read_via,
            "fetched": len(rows),
            "upserted": upserted,
            "skipped": skipped,
            "adapters": adapters,
        }

    @staticmethod
    def _spec(fmt: str) -> dict:
        spec = FORMAT_REGISTRY.get(fmt)
        if not spec:
            raise ValueError(
                f"unknown format {fmt!r}; supported: {sorted(FORMAT_REGISTRY)}"
            )
        return spec
