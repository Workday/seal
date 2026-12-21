"""Agentforce chat-import service for SEAL.

Reads Salesforce / Agentforce messaging-session transcripts from
Unity Catalog and maps each session into the `imported_traces` MongoDB
document shape SEAL uses everywhere else — so an Agentforce chat is
judgeable, drift-trackable, and browsable through the exact same
pipeline as an MLflow-imported Magneto trace.

Source table (default):
  <catalog>.salesforce.parent_messaging_session
  key columns: Id, Chat_Transcript__c, CreatedDate, LastModifiedDate,
  _ingested_at_utc.

Design mirrors `services/databricks_query_service.py` (ADR-030):
  - OAuth auth via the configured Databricks CLI profile.
  - A `_row_to_trace_doc()` mapper that produces the same doc shape as
    `DatabricksQueryService._sql_row_to_trace_doc`, so downstream code
    (Judge, Trace Browser, drift) can't tell where a trace came from.
  - Extraction delegated to `AgentforceChatAdapter` via the shared
    trace-adapter registry: the `Chat_Transcript__c` value goes in as
    `response`, a small envelope JSON goes in as `request` (so the
    adapter's detect() fires on the explicit source marker), and
    `render_for_judge()` produces the judge-ready text.

Auth note (2026-07): the databricks-sql-connector's SDK auth can't
locate tokens minted by CLI v1.7 when an older CLI shadows it on PATH.
This service accepts an explicit `access_token` (mint via
`databricks auth token -p <profile>`) OR falls back to the SDK path
used by DatabricksQueryService. Passing a token is the reliable path
on the current laptop setup.
"""
from __future__ import annotations

import hashlib
import json
import re
import os
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from core.time_utils import utc_now
from typing import Any, Iterator, Optional

from core import config as _cfg

_TABLE = _cfg.agentforce_uc_table
_HTTPS_PREFIX = "https://"
_HTTP_PREFIX = "http://"


def _strip_url_scheme(host: str) -> str:
    return host.replace(_HTTPS_PREFIX, "").replace(_HTTP_PREFIX, "")


def mint_cli_token(profile: Optional[str] = None) -> str:
    """Mint a short-lived OAuth token via the Databricks CLI.

    Uses a clean env (strips DATABRICKS_AUTH_STORAGE, which breaks the
    v1.7 CLI's keychain lookup) and the explicit new-CLI binary so an
    older CLI on PATH doesn't shadow it. Raises on failure with the CLI
    stderr surfaced.
    """
    profile = profile or getattr(_cfg, "databricks_sql_profile", "DEFAULT")
    cli = os.getenv("DATABRICKS_CLI_PATH", "databricks")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("DATABRICKS_AUTH")}
    try:
        out = subprocess.check_output(
            [cli, "auth", "token", "-p", profile],
            env=clean, stderr=subprocess.PIPE,
        )
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"Databricks CLI token mint failed for profile {profile!r}: "
            f"{e.stderr.decode('utf-8', 'replace')[:300]}. "
            f"Run `databricks auth login -p {profile}` and complete the browser step."
        ) from e
    return json.loads(out)["access_token"]


class AgentforceChatImportService:
    """SQL reader + row→trace-doc mapper for Agentforce messaging sessions."""

    def __init__(
        self,
        profile: Optional[str] = None,
        http_path: Optional[str] = None,
        access_token: Optional[str] = None,
    ) -> None:
        # getattr-with-default: robust if `config` resolves to a stub
        # module on some path layouts (seen under pytest rootdir).
        self.profile = profile or getattr(_cfg, "databricks_sql_profile", "DEFAULT")
        self.http_path = http_path or getattr(_cfg, "databricks_sql_http_path", "")
        if not self.http_path:
            raise RuntimeError(
                "DATABRICKS_SQL_HTTP_PATH is not set. "
                "Databricks UI → SQL Warehouses → Connection details → HTTP path."
            )
        self._access_token = access_token
        self._connection = None

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _token(self) -> str:
        if self._access_token:
            return self._access_token
        # PAT from .env — local dev + Databricks Apps (no CLI login).
        pat = getattr(_cfg, "api_key", "") or ""
        if pat:
            self._access_token = pat
            return self._access_token
        # Laptop fallback: OAuth via Databricks CLI profile.
        self._access_token = mint_cli_token(self.profile)
        return self._access_token

    def _host(self) -> str:
        pat = getattr(_cfg, "api_key", "") or ""
        if pat:
            host = getattr(_cfg, "databricks_host", "") or ""
            if host:
                return _strip_url_scheme(host)
        import configparser
        c = configparser.ConfigParser()
        c.read(os.path.expanduser("~/.databrickscfg"))
        host = c.get(self.profile, "host", fallback="")
        if host:
            return _strip_url_scheme(host)
        return _strip_url_scheme(getattr(_cfg, "databricks_host", ""))

    def _open(self):
        if self._connection is not None:
            return self._connection
        from databricks import sql  # lazy import
        self._connection = sql.connect(
            server_hostname=self._host(),
            http_path=self.http_path,
            access_token=self._token(),
            use_cloud_fetch=False,  # corp-network S3 egress throttle (ADR-030 iter-185)
        )
        return self._connection

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.close()
            except Exception:
                pass
            self._connection = None

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        cur = self._open().cursor()
        try:
            yield cur
        finally:
            cur.close()

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    @staticmethod
    def _safe_table(table: str) -> str:
        """Validate a 1-3 part Unity Catalog table identifier."""
        parts = [p.strip().strip("`") for p in (table or "").split(".")]
        if not parts or len(parts) > 3 or not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", p) for p in parts):
            raise ValueError(f"Invalid Unity Catalog table identifier: {table!r}")
        return ".".join(f"`{p}`" for p in parts)

    @staticmethod
    def _safe_ident(name: str) -> str:
        """Validate a SQL column identifier."""
        cleaned = (name or "").strip().strip("`")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", cleaned):
            raise ValueError(f"Invalid SQL column identifier: {name!r}")
        return f"`{cleaned}`"

    def ping(self) -> dict:
        with self.cursor() as cur:
            cur.execute("SELECT 1 AS ok, current_user() AS u")
            r = cur.fetchone()
            return {"ok": int(r[0]), "user": str(r[1])}

    def describe(self, table: str = _TABLE) -> list[tuple[str, str]]:
        safe_table = self._safe_table(table)
        query = " ".join(["DESCRIBE", safe_table])
        with self.cursor() as cur:
            cur.execute(query)
            return [(c[0], c[1]) for c in cur.fetchall()
                    if c[0] and not str(c[0]).startswith("#")]

    def count(self, table: str = _TABLE, where: str = "Chat_Transcript__c IS NOT NULL") -> int:
        safe_table = self._safe_table(table)
        parts = ["SELECT COUNT(*) FROM", safe_table]
        if where:
            m = re.fullmatch(r"\s*(`?[A-Za-z_][A-Za-z0-9_]*`?)\s+IS\s+NOT\s+NULL\s*", where, re.IGNORECASE)
            if not m:
                raise ValueError(f"Unsupported WHERE clause for count(): {where!r}")
            parts.extend(["WHERE", self._safe_ident(m.group(1)), "IS NOT NULL"])
        query = " ".join(parts)
        with self.cursor() as cur:
            cur.execute(query)
            return int(cur.fetchone()[0])

    def fetch_sessions(
        self,
        limit: int = 100,
        table: str = _TABLE,
        since: Optional[str] = None,
        transcript_col: str = "Chat_Transcript__c",
        id_col: str = "Id",
        created_col: str = "CreatedDate",
        modified_col: str = "LastModifiedDate",
        ingested_col: str = "_ingested_at_utc",
    ) -> list[dict]:
        """Fetch up to `limit` sessions with a non-null transcript.

        `since` (ISO date/timestamp) filters on CreatedDate. Column names
        are parameterized so the same reader survives a schema rename
        without a code change — pin them from the DESCRIBE output.
        """
        where = [f"{transcript_col} IS NOT NULL"]
        if since:
            # Bind-free but safe: since is validated as ISO-ish upstream.
            where.append(f"{created_col} >= '{since}'")
        clause = " AND ".join(where)
        q = (
            f"SELECT {id_col}, {transcript_col}, {created_col}, "
            f"{modified_col}, {ingested_col} "
            f"FROM {table} WHERE {clause} "
            f"ORDER BY {created_col} DESC LIMIT {int(limit)}"
        )
        with self.cursor() as cur:
            cur.execute(q)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # ------------------------------------------------------------------
    # Row → trace doc
    # ------------------------------------------------------------------
    @staticmethod
    def row_to_trace_doc(
        row: dict,
        *,
        import_id: str = "agentforce-import",
        source_tag: str = "agentforce",
        collection_id: Optional[str] = None,
        transcript_col: str = "Chat_Transcript__c",
        id_col: str = "Id",
        created_col: str = "CreatedDate",
    ) -> dict:
        """Map one messaging-session row to the `imported_traces` shape.

        The transcript goes in as `response`; a small envelope with
        `source: "agentforce_messaging_session"` goes in as `request` so
        AgentforceChatAdapter.detect() fires on the explicit marker even
        when the transcript encoding is ambiguous. Extraction + judge
        rendering are delegated to the shared adapter registry, so this
        produces the identical doc shape DatabricksQueryService does.
        """
        from services.trace_adapters import detect_adapter

        session_id = str(row.get(id_col) or "")
        transcript = row.get(transcript_col)
        transcript_str = transcript if isinstance(transcript, str) else json.dumps(transcript, default=str)

        envelope = json.dumps({
            "source": "agentforce_messaging_session",
            "session_id": session_id,
            "created": str(row.get(created_col) or ""),
        })

        adapter = detect_adapter(envelope, transcript_str)
        if adapter is not None:
            user_q = adapter.extract_user_question(envelope, transcript_str)
            agent_out = adapter.extract_agent_output(envelope, transcript_str)
            rendered = agent_out.render_for_judge(max_chars=12000)
            adapter_name = adapter.name
        else:
            user_q = ""
            rendered = transcript_str[:12000]
            adapter_name = "fallback"

        created = row.get(created_col)
        if isinstance(created, datetime):
            ts_ms = int(created.replace(tzinfo=created.tzinfo or timezone.utc).timestamp() * 1000)
        else:
            ts_ms = None

        # Deterministic trace_id from the SFDC session Id so re-imports are
        # idempotent (same session → same trace_id → upsert, no dupes).
        trace_id = "af:" + hashlib.sha256(
            f"{source_tag}:{session_id}".encode("utf-8")
        ).hexdigest()[:32]

        # collection_id is the "folder" a dataset lives in (shared with Eval
        # Studio Collections); defaults to source_tag so an unassigned dataset
        # still groups.
        collection_id = collection_id or source_tag

        return {
            "trace_id": trace_id,
            "unified_message_id": None,
            "record_id": session_id,
            "experiment_id": f"agentforce:{source_tag}",
            "status": "OK",
            "timestamp": ts_ms,
            "execution_duration_ms": None,
            "request_preview": (user_q or "")[:500],
            "response_preview": (rendered or transcript_str or "")[:500],
            "extracted_input": user_q or "",
            "extracted_response": rendered or "",
            "token_usage": None,
            "cost": None,
            "collection_id": collection_id,
            "tags": {
                "source": "agentforce_messaging_session",
                "source_tag": source_tag,
                "collection_id": collection_id,
                "sfdc_session_id": session_id,
            },
            "request": envelope,
            "response": transcript_str,
            "spans": [],
            "_adapter": adapter_name,
            "import_id": import_id,
            "import_name": f"agentforce-{source_tag}",
            "imported_at": utc_now().isoformat() + "Z",
            "human_feedback": None,
            "otel": {
                "trace_id": trace_id,
                "span_id": trace_id[3:19],
                "status": "OK",
                "start_time_ns": (ts_ms * 1_000_000) if ts_ms else None,
                "resource": {"service.name": "agentforce-service-agent"},
                "attributes": {
                    "salesforce.messaging_session_id": session_id,
                    "agentforce.source_tag": source_tag,
                },
            },
        }

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------
    def import_sessions(
        self,
        db,
        limit: int = 100,
        since: Optional[str] = None,
        source_tag: str = "agentforce",
        import_id: Optional[str] = None,
        collection_id: Optional[str] = None,
        user_name: str = "",
        collection: str = "imported_traces",
        **col_overrides,
    ) -> dict:
        """Read up to `limit` sessions and upsert them into Mongo.

        Idempotent on `trace_id` (deterministic from the SFDC session Id).
        `col_overrides` forwards transcript_col/id_col/etc. to fetch +
        map so a schema rename is a call-site tweak, not a code edit.

        Returns {import_id, fetched, upserted, skipped_empty, adapters}.
        """
        if not import_id:
            import_id = f"imp-agentforce-{utc_now().strftime('%Y%m%d%H%M%S')}"
        # collection_id = folder the dataset lives in; default to source_tag.
        collection_id = collection_id or source_tag
        fetch_kwargs = {k: v for k, v in col_overrides.items()
                        if k in {"transcript_col", "id_col", "created_col",
                                 "modified_col", "ingested_col", "table"}}
        rows = self.fetch_sessions(limit=limit, since=since, **fetch_kwargs)

        col = db.get_collection(collection) if hasattr(db, "get_collection") else db[collection]
        upserted, skipped, adapters = 0, 0, {}
        for row in rows:
            doc = self.row_to_trace_doc(
                row, import_id=import_id, source_tag=source_tag,
                collection_id=collection_id,
                transcript_col=col_overrides.get("transcript_col", "Chat_Transcript__c"),
                id_col=col_overrides.get("id_col", "Id"),
                created_col=col_overrides.get("created_col", "CreatedDate"),
            )
            if not doc.get("extracted_response"):
                skipped += 1
                continue
            adapters[doc["_adapter"]] = adapters.get(doc["_adapter"], 0) + 1
            col.replace_one({"trace_id": doc["trace_id"]}, doc, upsert=True)
            upserted += 1

        # Register the collection folder (idempotent; reuses convert's marker key).
        if upserted:
            from services.trace_import_service import _register_collection_marker
            _register_collection_marker(db, collection_id=collection_id,
                                        import_id=import_id, source_tag=source_tag,
                                        user_name=user_name)

        return {
            "import_id": import_id,
            "source_tag": source_tag,
            "collection_id": collection_id,
            "fetched": len(rows),
            "upserted": upserted,
            "skipped_empty": skipped,
            "adapters": adapters,
        }
