"""Databricks Unity Catalog SQL reader for SEAL (ADR-030).

Queries a Unity Catalog trace table (set ``MLFLOW_UNIFIED_UC_TABLE``)
via a SQL warehouse using OAuth auth sourced from the user's
``~/.databrickscfg`` profile. Purpose-built for the
monthly-reservoir-sampling validation workflow in ADR-030;
not a generic-purpose Databricks client.

Auth model
----------
The connector uses `databricks.sdk.core.Config(profile=...)` to resolve
host + token from the CLI profile (``DATABRICKS_SQL_PROFILE``, default
``DEFAULT``). This matches the auth path the
user already has working for `databricks warehouses list` etc., and
avoids plumbing a separate PAT through env vars. The underlying
`databricks-sql-connector` is handed a `credentials_provider` callable
that re-authenticates on token expiry, so long-running imports don't
break when OAuth tokens rotate.

Warehouse selection
-------------------
The warehouse HTTP path (e.g. `/sql/1.0/warehouses/<warehouse-id>`)
is NOT derivable from the profile alone — a Databricks workspace has
many warehouses and the caller picks. Resolution order:
1. `http_path` kwarg passed to the constructor / method call
2. `DATABRICKS_SQL_HTTP_PATH` env var
3. If neither is set, raises `RuntimeError` before any network call.

ADR-030 row adapter
-------------------
`_sql_row_to_trace_doc` maps a row from the Unity Catalog view
(column set fetched 2026-05-11 via `databricks tables get`: trace_id,
client_request_id, request_time, state, execution_duration_ms,
request, response, trace_metadata, tags, spans, assessments) into
the `imported_traces` MongoDB document shape produced by the existing
`TraceImportService._trace_to_dict_raw()` at
`services/trace_import_service.py:1411-1447`. Equivalent field
semantics are preserved so downstream code (Judge page, Trace
Browser, etc.) doesn't know whether a trace was ingested via MLflow
API or via SQL.
"""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from core.time_utils import utc_now
from typing import Any, Iterator, Optional

from core import config as _cfg

_TABLE = _cfg.mlflow_unified_uc_table
_LABELS_TABLE = _cfg.gtm_labels_uc_table
_DASHBOARD_EXCLUDED_USERS = tuple(
    getattr(_cfg, "gtm_dashboard_excluded_users", ())
)


class DatabricksQueryService:
    """SQL-warehouse reader for prod MLflow trace unified views."""

    def __init__(
        self,
        profile: Optional[str] = None,
        http_path: Optional[str] = None,
    ) -> None:
        self.profile = profile or _cfg.databricks_sql_profile
        self.http_path = http_path or _cfg.databricks_sql_http_path
        self._connection = None

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def _require_http_path(self) -> str:
        if not self.http_path:
            raise RuntimeError(
                "No Databricks SQL warehouse HTTP path configured. "
                "Set DATABRICKS_SQL_HTTP_PATH env var, or pass "
                "http_path= when calling. "
                "Find yours via `databricks warehouses list --profile "
                f"{self.profile}`."
            )
        return self.http_path

    def _open(self, force: bool = False):
        """Lazy-open the SQL connection. Reused across calls unless
        `force=True` (used by `_reauth()` to refresh OAuth tokens on
        long-running sweeps — access tokens from the Databricks CLI
        profile expire ~1hr, so a 12-month import that spans that
        boundary needs a mid-run reconnect).
        """
        if self._connection is not None and not force:
            return self._connection
        if force and self._connection is not None:
            try:
                self._connection.close()
            except Exception:
                pass
            self._connection = None
        # Import inside method so `import services.databricks_query_service`
        # at module load doesn't fail when databricks-sql-connector isn't
        # installed in environments that never need it (e.g. fast CI).
        from databricks import sql  # type: ignore
        from databricks.sdk.core import Config  # type: ignore

        # Explicit host from the profile file to defeat env-var pollution.
        # core/config.py's load_dotenv() injects DATABRICKS_HOST (set to the
        # DEV host in this repo's .env) into the process env, and the SDK's
        # Config() precedence is env > profile file — so without this
        # override, a profile='prod' Config silently resolves
        # `.host` to the DEV host and auth tokens bind to DEV, which then
        # fails against the prod warehouse with an opaque thrift error.
        profile_host = _read_profile_host(self.profile)
        cfg = Config(host=profile_host, profile=self.profile) if profile_host else Config(profile=self.profile)
        self._cfg = cfg
        server_hostname = cfg.host.replace("https://", "").replace("http://", "")

        # v4 of databricks-sql-connector reworked the credentials_provider
        # protocol — the v3-style nested callable now gets short-circuited
        # by an attempted federated-token exchange. Using `access_token=`
        # directly from `cfg.authenticate()` is both simpler and v4-stable.
        # We refresh the token per-cursor-open for sweeps that cross the
        # ~1hr OAuth expiry.
        headers = cfg.authenticate()
        token = headers.get("Authorization", "").split(" ", 1)[-1]
        self._token_issued_at = utc_now()

        # ADR-030 iter-185: disable CloudFetch. By default v4 has the
        # result-set served from a pre-signed AWS S3 URL, which the
        # connector polls over HTTPS directly (bypassing the warehouse
        # thrift stream). In corp-network / VPN setups that throttle or
        # block direct S3 egress, CloudFetch downloads at ~7 KB/s and
        # the connector's 300s retry-duration cap fires before any
        # meaningful data transfers. use_cloud_fetch=False routes row
        # data through the warehouse thrift connection instead — slower
        # on a perfectly-open network but not rate-limited by S3 egress
        # policy, and the only path that reliably works from this laptop.
        self._connection = sql.connect(
            server_hostname=server_hostname,
            http_path=self._require_http_path(),
            access_token=token,
            use_cloud_fetch=False,
        )
        return self._connection

    def _reauth_if_stale(self, max_age_minutes: int = 45) -> None:
        """Rotate the connection if the cached OAuth token is older
        than `max_age_minutes`. Keeps ~15 min headroom before the ~1hr
        expiry so in-flight queries don't hit 401."""
        if self._connection is None or not hasattr(self, "_token_issued_at"):
            return
        age = (utc_now() - self._token_issued_at).total_seconds() / 60.0
        if age >= max_age_minutes:
            self._open(force=True)

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.close()
            except Exception:
                pass
            self._connection = None

    @contextmanager
    def cursor(self) -> Iterator[Any]:
        self._reauth_if_stale()
        conn = self._open()
        cur = conn.cursor()
        try:
            yield cur
        finally:
            cur.close()

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def ping(self) -> dict:
        """Cheap query to verify the warehouse + auth is reachable."""
        with self.cursor() as cur:
            cur.execute("SELECT 1 AS ok, current_timestamp() AS ts")
            row = cur.fetchone()
            return {"ok": int(row[0]), "server_time": str(row[1])}

    def count_traces_by_month(
        self, table: str = _TABLE, limit_months: int = 24
    ) -> dict[str, int]:
        """Return {YYYY-MM: count} for recent months — sanity-checks that
        we have the 12 months we're about to sample against before
        committing the full import.
        """
        safe_table = self._safe_table(table)
        sql_query = " ".join([
            "SELECT date_format(date_trunc('MONTH', request_time), 'yyyy-MM') AS ym, COUNT(*) AS n",
            "FROM", safe_table,
            "WHERE request_time IS NOT NULL",
            "GROUP BY ym ORDER BY ym DESC LIMIT %(limit_months)s",
        ])
        with self.cursor() as cur:
            cur.execute(sql_query, {"limit_months": int(limit_months)})
            rows = cur.fetchall()
            return {str(r[0]): int(r[1]) for r in rows}

    @staticmethod
    def _safe_table(table: str) -> str:
        parts = [p.strip().strip("`") for p in (table or "").split(".")]
        if not parts or len(parts) > 3 or not all(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", p) for p in parts):
            raise ValueError(f"Invalid Unity Catalog table identifier: {table!r}")
        return ".".join(f"`{p}`" for p in parts)

    def fetch_human_labels_for_month(
        self,
        year_month: str,
        labels_table: str = _LABELS_TABLE,
    ) -> dict[tuple[str, str], dict]:
        """Pull every Sales-Companion-Dashboard row for the given month
        into a lookup keyed by (conversation_id, question[:60].strip()).

        This is the join key SEAL traces match against (91.7% hit rate
        verified iter-188). Stamping the result onto each imported trace
        at ingest time eliminates the post-hoc fuzzy-join step.

        Returns: {(conv_id, q_head_60): {unified_message_id, record_id,
                                         positive_feedback, negative_feedback,
                                         no_feedback, feedback}}
        """
        if len(year_month) != 7 or year_month[4] != "-":
            raise ValueError(f"year_month must be YYYY-MM, got {year_month!r}")
        safe_table = self._safe_table(labels_table)
        params: dict[str, Any] = {"ym": year_month}
        where_parts = [
            "date_format(date_trunc('MONTH', created_at_formatted), 'yyyy-MM') = %(ym)s",
            "conversation_id IS NOT NULL",
            "question IS NOT NULL",
        ]
        for idx, u in enumerate(_DASHBOARD_EXCLUDED_USERS):
            key = f"excl_{idx}"
            where_parts.append("LOWER(user_id) <> %(" + key + ")s")
            params[key] = u
        sql_query = " ".join([
            "SELECT conversation_id, LEFT(TRIM(question), 60) AS q_head,",
            "unified_message_id, record_id, positive_feedback,",
            "negative_feedback, no_feedback, feedback",
            "FROM", safe_table,
            "WHERE", " AND ".join(where_parts),
        ])
        with self.cursor() as cur:
            cur.execute(sql_query, params)
            cols = [d[0] for d in cur.description]
            out: dict[tuple[str, str], dict] = {}
            for row in cur.fetchall():
                rec = dict(zip(cols, row))
                key = (rec["conversation_id"], (rec["q_head"] or "").strip())
                out[key] = {
                    "unified_message_id": rec["unified_message_id"],
                    "record_id": rec["record_id"],
                    "positive_feedback": int(rec["positive_feedback"] or 0),
                    "negative_feedback": int(rec["negative_feedback"] or 0),
                    "no_feedback": int(rec["no_feedback"] or 0),
                    "feedback": rec["feedback"],
                }
            return out

    def sample_traces_by_month(
        self,
        year_month: str,
        n: int,
        seed: int = 42,
        table: str = _TABLE,
        include_spans: bool = False,
    ) -> list[dict]:
        """Return up to `n` random rows from `table` where
        date_trunc('MONTH', request_time) = `year_month`-01.

        Sampling uses ORDER BY hash + seed (deterministic) rather than
        TABLESAMPLE because TABLESAMPLE on a VIEW doesn't propagate
        cleanly through the underlying query plan in Databricks SQL.
        The `hash(trace_id, seed)` approach is stable across re-runs
        (same seed → same rows) and covers the reservoir-sampling
        semantic we need.

        include_spans=False by default — the ADR-030 monthly-sampling
        use case reads only top-level request/response/status/duration
        for judge scoring + trajectory aggregation, and the full OTel
        span array (+ assessments) is multi-KB per row and adds minutes
        of download time per 1,500-row batch over a Small warehouse
        without benefit. Set include_spans=True for the rare trace-
        detail-drilldown path that needs per-span attributes.
        """
        if len(year_month) != 7 or year_month[4] != "-":
            raise ValueError(f"year_month must be YYYY-MM, got {year_month!r}")

        if include_spans:
            col_list = (
                "trace_id, client_request_id, request_time, state, "
                "execution_duration_ms, request, response, "
                "trace_metadata, tags, spans, assessments"
            )
        else:
            col_list = (
                "trace_id, client_request_id, request_time, state, "
                "execution_duration_ms, request, response, "
                "trace_metadata, tags"
            )

        # Deterministic reservoir-style sample without a full sort.
        #
        # `ORDER BY hash(...) LIMIT N` is deterministic but requires a
        # full sort over the month's population (10k-80k rows), which
        # on a Small Starter Endpoint takes 180-200s for N=100 — right
        # at the default thrift socket timeout. For production sweeps
        # over multiple months the sort cost dominates and runs hit
        # RequestError intermittently.
        #
        # Instead, estimate the population first via a cheap COUNT(*)
        # then filter on pmod(hash(trace_id, seed), divisor) where
        # divisor = max(1, month_total / (n * oversample)). This yields
        # roughly `n * oversample` candidates the warehouse can return
        # unordered (no sort), and we take the first `n` at the client.
        # Deterministic: same seed + same month + same population size
        # → same divisor → same hash buckets selected. Fast: each row
        # is evaluated independently in a scan; no sort stage.
        safe_table = self._safe_table(table)
        count_sql = " ".join([
            "SELECT COUNT(*) FROM", safe_table,
            "WHERE date_format(date_trunc('MONTH', request_time), 'yyyy-MM') = %(ym)s",
        ])
        with self.cursor() as cur:
            cur.execute(count_sql, {"ym": year_month})
            month_total = int(cur.fetchone()[0])

        if month_total == 0:
            return []
        oversample = 1.5  # 50% headroom so LIMIT n usually hits n
        divisor = max(1, int(month_total / (n * oversample)))

        sql_query = " ".join([
            "SELECT", col_list,
            "FROM", safe_table,
            "WHERE date_format(date_trunc('MONTH', request_time), 'yyyy-MM') = %(ym)s",
            "AND pmod(abs(hash(trace_id, %(seed)s)), %(div)s) = 0",
            "LIMIT %(n)s",
        ])
        with self.cursor() as cur:
            cur.execute(sql_query, {
                "ym": year_month,
                "seed": int(seed),
                "div": int(divisor),
                "n": int(n),
            })
            cols = [d[0] for d in cur.description]
            # Stream results in 100-row batches rather than one fetchall().
            # With the include_spans=False path the response column is
            # still 10-200KB per row (full agent HTML survives for the
            # judge); a single fetchall() of 500+ rows exceeds the v4
            # connector's internal 300s retry-policy max on any network
            # hiccup. fetchmany(100) keeps each round trip short enough
            # that retries fit inside the policy window.
            out: list[dict] = []
            BATCH = 100
            while True:
                batch = cur.fetchmany(BATCH)
                if not batch:
                    break
                out.extend(dict(zip(cols, row)) for row in batch)
            return out

    # ------------------------------------------------------------------
    # Row → imported_traces adapter
    # ------------------------------------------------------------------

    @staticmethod
    def _sql_row_to_trace_doc(
        row: dict,
        human_labels: Optional[dict] = None,
    ) -> dict:
        """Map a unified-view SQL row to the `imported_traces` Mongo doc
        shape produced by TraceImportService._trace_to_dict_raw().

        Alignment notes:
        - `state` → `status` (MLflow uses "status"; view calls it "state")
        - `request_time` (timestamp) → `timestamp` (int ms since epoch)
        - `execution_duration_ms` (decimal) → `execution_duration_ms` (int)
        - `trace_metadata` carries `mlflow.experiment.id` when present —
          mapped to top-level `experiment_id` for UI parity.
        - `spans` array<struct> flattened to the same dict-of-dicts shape
          the MLflow Python client produces, keyed by our existing schema
          (span_id, parent_id, name, span_type, start_time_ns, end_time_ns,
          attributes, inputs/outputs derived from attributes).
        - Request/response kept as raw strings. `request_preview` and
          `response_preview` are NOT just `raw[:500]` — for MLflow-LangChain
          chat traces the raw field is `{"messages":[user, ..., assistant]}`
          JSON, and the first 500 chars is the user's prompt on BOTH sides.
          We parse and set preview to the LAST user message (request) and
          LAST assistant message (response) so the judge and UI see the
          actual agent output, including HTML dashboards that stream as
          assistant.content. `extracted_input` / `extracted_response` mirror
          the full parsed content, bypassing the span-dependent
          TraceImportService extractor that doesn't work on SQL-sourced
          traces (no spans under include_spans=False).
        """
        trace_metadata = dict(row.get("trace_metadata") or {})
        tags = dict(row.get("tags") or {})
        raw_request = row.get("request") or ""
        raw_response = row.get("response") or ""
        # iter-187: adapter-based extraction. Replaces the prior "last
        # message content" approach that captured only 20-30% of the
        # agent's output on multi-tool traces (the tool:task response
        # can be 18KB of research the judge never saw because we took
        # just the 8KB final ai synthesis). See services/trace_adapters/
        # for the protocol and per-system subclasses.
        from services.trace_adapters import detect_adapter
        last_user_content, last_assistant_content, adapter_name = _adapter_extracted_previews(
            raw_request, raw_response
        )

        request_time = row.get("request_time")
        ts_ms = _row_timestamp_ms(request_time)
        duration_int = _row_duration_int(row.get("execution_duration_ms"))
        experiment_id = _resolve_experiment_id(trace_metadata, tags)

        spans_out = [
            _sql_span_to_dict(s) for s in (row.get("spans") or [])
            if isinstance(s, dict)
        ]

        unified_message_id, record_id, human_label_block = _lookup_human_label(
            human_labels, raw_response, last_user_content,
        )

        row_state = row.get("state")
        otel_status = _map_row_state_to_otel(row_state)
        magneto_conversation_id = _parse_conversation_id(raw_response)
        otel = _build_sql_trace_otel(
            row,
            experiment_id=experiment_id,
            ts_ms=ts_ms,
            duration_int=duration_int,
            unified_message_id=unified_message_id,
            record_id=record_id,
            magneto_conversation_id=magneto_conversation_id,
            otel_status=otel_status,
        )

        return {
            "trace_id": row.get("trace_id"),
            # Top-level mirrors of the cross-store join keys for direct
            # querying without descending into the otel sub-doc.
            "unified_message_id": unified_message_id,
            "record_id": record_id,
            "experiment_id": experiment_id,
            "status": row.get("state"),
            "timestamp": ts_ms,
            "execution_duration_ms": duration_int,
            # Previews — if messages-array parse succeeded, these contain the
            # actual user/agent content; otherwise fall back to raw-head.
            "request_preview": (last_user_content or raw_request or "")[:500],
            "response_preview": (last_assistant_content or raw_response or "")[:500],
            # Full extracted content — consumed by the judge and the UI drill-
            # down; bypasses TraceImportService._extract_agent_response which
            # requires span data we don't fetch on the SQL path.
            "extracted_input": last_user_content or "",
            "extracted_response": last_assistant_content or "",
            "token_usage": _safe_json(trace_metadata.get("mlflow.trace.tokenUsage")),
            "cost": None,
            "tags": tags,
            "request": raw_request,
            "response": raw_response,
            "spans": spans_out,
            # Assessments aren't part of the imported_traces shape today;
            # stash them under tags so nothing is lost and future UI can
            # surface them without a schema migration.
            "_assessments_count": len(row.get("assessments") or []),
            "_adapter": adapter_name,
            # iter-189: structured labels + OTel envelope.
            "human_feedback": human_label_block or None,
            "otel": otel,
        }


def _build_sql_trace_otel(
    row: dict,
    *,
    experiment_id: Any,
    ts_ms: Optional[int],
    duration_int: Optional[int],
    unified_message_id: Any,
    record_id: Any,
    magneto_conversation_id: Any,
    otel_status: str,
) -> dict:
    return {
        "trace_id": row.get("trace_id"),
        "span_id": (row.get("trace_id") or "")[:16] or None,
        "status": otel_status,
        "start_time_ns": (ts_ms * 1_000_000) if ts_ms else None,
        "end_time_ns": (
            ts_ms * 1_000_000 + (duration_int or 0) * 1_000_000
        ) if ts_ms else None,
        "resource": {
            "service.name": "magneto-companion",
            "experiment.id": experiment_id,
        },
        "attributes": {
            "mlflow.trace_id": row.get("trace_id"),
            "mlflow.client_request_id": row.get("client_request_id"),
            "magneto.unified_message_id": unified_message_id,
            "magneto.record_id": record_id,
            "magneto.conversation_id": magneto_conversation_id,
        },
    }


def _row_timestamp_ms(request_time) -> Optional[int]:
    if isinstance(request_time, datetime):
        return int(request_time.replace(
            tzinfo=request_time.tzinfo or timezone.utc,
        ).timestamp() * 1000)
    return None


def _row_duration_int(duration) -> Optional[int]:
    try:
        return int(duration) if duration is not None else None
    except (ValueError, TypeError):
        return None


def _resolve_experiment_id(trace_metadata: dict, tags: dict) -> str:
    return (
        trace_metadata.get("mlflow.experiment.id")
        or trace_metadata.get("experiment_id")
        or tags.get("mlflow.experiment.id")
        or "databricks_sql_unified"
    )


def _sql_span_to_dict(s: dict) -> dict:
    span_attrs = dict(s.get("attributes") or {})
    status = s.get("status")
    status_code = (status or {}).get("code") if isinstance(status, dict) else None
    return {
        "span_id": s.get("span_id"),
        "parent_id": s.get("parent_span_id"),
        "name": s.get("name"),
        "span_type": s.get("kind"),
        "status": status_code,
        "start_time_ns": s.get("start_time_unix_nano"),
        "end_time_ns": s.get("end_time_unix_nano"),
        "inputs": span_attrs.get("mlflow.spanInputs"),
        "outputs": span_attrs.get("mlflow.spanOutputs"),
        "attributes": span_attrs,
        "model_name": span_attrs.get("mlflow.modelName") or span_attrs.get("llm.model_name"),
    }


def _parse_conversation_id(raw_response: str) -> Optional[str]:
    if not _is_json_obj(raw_response) or not raw_response:
        return None
    try:
        return json.loads(raw_response).get("conversation_id")
    except json.JSONDecodeError:
        return None


def _map_row_state_to_otel(row_state: Any) -> str:
    if row_state == "OK":
        return "OK"
    if row_state == "ERROR":
        return "ERROR"
    return "UNSET"


def _lookup_human_label(
    human_labels: Optional[dict],
    raw_response: str,
    last_user_content: str,
) -> tuple:
    if not human_labels:
        return None, None, {}
    conv_id = _parse_conversation_id(raw_response)
    if not conv_id or not last_user_content:
        return None, None, {}
    hit = human_labels.get((conv_id, last_user_content.strip()[:60]))
    if not hit:
        return None, None, {}
    return (
        hit.get("unified_message_id"),
        hit.get("record_id"),
        {
            "positive_feedback": hit.get("positive_feedback", 0),
            "negative_feedback": hit.get("negative_feedback", 0),
            "no_feedback": hit.get("no_feedback", 0),
            "feedback_text": hit.get("feedback"),
            "source": "sales_chat_history_prod_metrics",
        },
    )


def _safe_json(value: Any) -> Any:
    """Parse a JSON-string value to dict/list; otherwise return as-is."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _is_json_obj(raw: Any) -> bool:
    if not isinstance(raw, str) or not raw:
        return False
    try:
        return isinstance(json.loads(raw), dict)
    except json.JSONDecodeError:
        return False


def _adapter_extracted_previews(
    raw_request: str,
    raw_response: str,
) -> tuple[str, str, str]:
    """Return (user_content, assistant_content, adapter_name) via trace adapters."""
    from services.trace_adapters import detect_adapter

    adapter = detect_adapter(raw_request, raw_response)
    if adapter is not None:
        last_user_content = adapter.extract_user_question(raw_request, raw_response)
        agent_out = adapter.extract_agent_output(raw_request, raw_response)
        return (
            last_user_content,
            agent_out.render_for_judge(max_chars=12000),
            adapter.name,
        )
    return (
        _extract_last_message_content(raw_request, roles=("user", "human")),
        _extract_last_message_content(raw_response, roles=("assistant", "ai")),
        "fallback",
    )


def _stringify_content_list(content: list) -> str:
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            btype = block.get("type")
            if btype == "text" and "text" in block:
                parts.append(str(block["text"]))
            else:
                parts.append(json.dumps(block, default=str))
        else:
            parts.append(str(block))
    return "\n".join(parts)


def _stringify_content(content: Any) -> str:
    """Flatten a LangChain-style `content` field to a plain string.

    LangChain messages accept content as either:
      - a string (simple text)
      - a list of blocks: `[{"type": "text", "text": "..."}]`,
        `[{"type": "image", ...}]`, etc.

    We join text blocks with newlines and JSON-dump anything else so no
    content is silently lost. HTML dashboards ship as a single text
    block, so the common case is trivial.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _stringify_content_list(content)
    if isinstance(content, dict):
        return json.dumps(content, default=str)
    return str(content)


def _extract_last_message_content(raw: str, roles: tuple[str, ...]) -> str:
    """Given the raw `{"messages":[...]}` JSON a LangChain/MLflow trace
    stores in `request` or `response`, return the LAST message whose
    role matches one of `roles` — that's the one the judge should see
    and the UI should preview.

    Returns "" if the blob doesn't parse, isn't shaped like a messages
    array, or contains no matching role. Callers should fall back to
    the raw string in that case.

    `roles` accepts both the OpenAI convention (`"user"`, `"assistant"`)
    and LangChain's alternates (`"human"`, `"ai"`) — callers pass the
    set they care about, e.g. `roles=("assistant", "ai")` for agent
    output.
    """
    if not raw or not isinstance(raw, str):
        return ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ""
    messages = None
    if isinstance(parsed, dict):
        messages = parsed.get("messages")
    if not isinstance(messages, list) or not messages:
        return ""
    role_set = {r.lower() for r in roles}
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        role = (msg.get("role") or msg.get("type") or "").lower()
        if role in role_set:
            return _stringify_content(msg.get("content"))
    # No role-matched message — fall back to the last message's content
    # so something non-empty is returned for traces that don't tag roles.
    last = messages[-1]
    if isinstance(last, dict):
        return _stringify_content(last.get("content"))
    return ""


def _read_profile_host(profile: str) -> Optional[str]:
    """Extract `host = ...` from `~/.databrickscfg` for a named profile.

    Used to defeat env-var pollution: this repo's .env sets DATABRICKS_HOST
    to the DEV workspace, and the Databricks SDK's Config resolution gives
    env precedence over the .databrickscfg profile file. Passing `host=`
    explicitly to `Config(...)` forces it to respect the profile's host.
    """
    import configparser
    cfgfile = os.path.expanduser("~/.databrickscfg")
    if not os.path.exists(cfgfile):
        return None
    parser = configparser.ConfigParser()
    try:
        parser.read(cfgfile)
    except configparser.Error:
        return None
    if not parser.has_section(profile):
        return None
    return parser[profile].get("host")
