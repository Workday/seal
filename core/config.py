"""SEAL application configuration.

Set ``ENV=dev`` in ``.env``. Workspace URLs, SQL paths, model names, and
Unity Catalog tables come from the environment (see ``.env.example``).
Secrets come from the process environment: ``DATABRICKS_API_KEY``,
``DATABRICKS_CLIENT_ID``, ``DATABRICKS_CLIENT_SECRET``, ``MONGODB_ENDPOINT``,
``MONGODB_USERNAME``, ``MONGODB_PASSWORD``. Mongo **database name** for SEAL
only: ``SEAL_MONGODB_DATABASE_NAME`` (optional — defaults to ``seal_dev``).
Do not reuse ``MONGODB_DATABASE_NAME``.
"""
from __future__ import annotations

import os
from typing import List, Optional

from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv(override=True)


# ============================================================================
# ENVIRONMENT CONFIGURATION
# ============================================================================

def _normalize_env(raw: str) -> str:
    key = raw.strip().lower()
    aliases = {"development": "dev", "production": "prod", "staging": "uat"}
    return aliases.get(key, key)


ENV = _normalize_env(os.getenv("ENV") or os.getenv("SEAL_ENV", "dev"))
env = ENV

GTM_COMPANION_CONNECTION_ID = "gtm_companion"
gtm_companion_connection_id = GTM_COMPANION_CONNECTION_ID
LEGACY_GTM_COMPANION_CONNECTION_IDS = ("gtm_companion_dev",)
_GTM_COMPANION_CONNECTION_BASES = (GTM_COMPANION_CONNECTION_ID, *LEGACY_GTM_COMPANION_CONNECTION_IDS)

SUCCESS_COMPANION_CONNECTION_ID = "success_companion"
success_companion_connection_id = SUCCESS_COMPANION_CONNECTION_ID
DEAL_COMPANION_CONNECTION_ID = "deal_companion"
deal_companion_connection_id = DEAL_COMPANION_CONNECTION_ID


def _gtm_companion_connection_base(connection: Optional[str]) -> str:
    """Strip an optional ``:<model>`` suffix (see `gtm_companion_model_override`)."""
    return (connection or "").split(":", 1)[0]


def is_gtm_companion_connection(connection: Optional[str]) -> bool:
    """True when *connection* targets GTM Companion (current or legacy id,
    optionally with a ``:<model>`` override suffix — see
    `gtm_companion_model_override`)."""
    if not connection:
        return False
    return _gtm_companion_connection_base(connection) in _GTM_COMPANION_CONNECTION_BASES


def gtm_companion_model_override(connection: Optional[str]) -> Optional[str]:
    """Extract the ``<model>`` id from a ``gtm_companion:<model>`` connection
    string, or None for the plain ``gtm_companion`` connection.

    Forwarded as a ``model`` field on the GTM Companion websocket payload
    (see ``EvaluationService._fetch_gtm_companion_response``); GTM
    Companion reads this to select which underlying LLM answers the
    request (ADR-032: docs/adr/ADR-032-gtm-companion-model-override.md).
    """
    if not is_gtm_companion_connection(connection) or ":" not in (connection or ""):
        return None
    _, _, model = connection.partition(":")
    return model.strip() or None


def is_success_companion_connection(connection: Optional[str]) -> bool:
    """True when *connection* targets Success Companion, optionally with a
    ``:<model>`` override suffix — see `success_companion_model_override`."""
    if not connection:
        return False
    return _gtm_companion_connection_base(connection) == SUCCESS_COMPANION_CONNECTION_ID


def success_companion_model_override(connection: Optional[str]) -> Optional[str]:
    """Extract the ``<model>`` id from a ``success_companion:<model>``
    connection string, or None for the plain ``success_companion`` connection."""
    if not is_success_companion_connection(connection) or ":" not in (connection or ""):
        return None
    _, _, model = connection.partition(":")
    return model.strip() or None


def is_deal_companion_connection(connection: Optional[str]) -> bool:
    """True when *connection* targets Deal Companion, optionally with a
    ``:<model>`` override suffix — see `deal_companion_model_override`."""
    if not connection:
        return False
    return _gtm_companion_connection_base(connection) == DEAL_COMPANION_CONNECTION_ID


def deal_companion_model_override(connection: Optional[str]) -> Optional[str]:
    """Extract the ``<model>`` id from a ``deal_companion:<model>``
    connection string, or None for the plain ``deal_companion`` connection."""
    if not is_deal_companion_connection(connection) or ":" not in (connection or ""):
        return None
    _, _, model = connection.partition(":")
    return model.strip() or None


def _gtm_companion_model_list() -> List[str]:
    """Models the Eval Studio dropdown can send to GTM Companion.

    Override with a comma-separated ``GTM_COMPANION_MODELS`` env var.
    """
    raw = os.getenv("GTM_COMPANION_MODELS", "").strip()
    if raw:
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [
        "databricks-claude-sonnet-5-5",
        "databricks-claude-sonnet-5",
        "databricks-claude-sonnet-4-6",          
        "databricks-claude-opus-5",
        "databricks-claude-opus-5-5",       
        "databricks-claude-sonnet-4-5",
        "databricks-claude-opus-4-8",
        "databricks-claude-haiku-4-5",
        "databricks-claude-fable-5-1",
        "databricks-claude-sonnet-4-5",
    ]


gtm_companion_models = _gtm_companion_model_list()
# Same model catalog is offered for Success Companion / Deal Companion.
success_companion_models = gtm_companion_models
deal_companion_models = gtm_companion_models


def _mongo_uri_from_env() -> str:
    """Build a MongoDB URI from ``MONGO_URI`` or ``MONGODB_*`` env vars."""
    explicit = os.getenv("MONGO_URI", "").strip()
    if explicit:
        return explicit
    endpoint = os.getenv("MONGODB_ENDPOINT", "").strip()
    username = os.getenv("MONGODB_USERNAME", "").strip()
    password = os.getenv("MONGODB_PASSWORD", "").strip()
    if endpoint and username and password:
        return (
            f"mongodb+srv://{username}:{password}@{endpoint}/"
            "?retryWrites=true&w=majority"
        )
    return "mongodb://localhost:27017"


class EnvironmentConfig(BaseModel):
    """Per-environment settings — URLs, tables, models (no secrets)."""

    # Databricks
    databricks_hostname: str
    databricks_sql_profile: str
    databricks_sql_http_path: str

    # Models (per environment)
    generic_model_name: str  # LLM_MODEL
    faithful_model: str      # FAITHFUL_MODEL
    embedding_model: str     # EMBEDDING_MODEL
    anthropic_llm: str       # ANTHROPIC_LLM

    # GTM Companion
    gtm_companion_app_url: str
    gtm_companion_default_user: str = "api-client@example.com"

    # Success Companion / Deal Companion (same Databricks Apps WebSocket pattern as GTM Companion)
    success_companion_app_url: str
    deal_companion_app_url: str

    # Unity Catalog tables
    mlflow_unified_uc_table: str
    gtm_labels_uc_table: str
    agentforce_uc_table: str
    deepeval_metrics_new_endpoint: str

    # Target systems
    aisera_url: str = ""
    aisera_channel_id: str = ""
    aisera_authorization: str = ""
    aisera_channel_id_pnp: str = ""
    aisera_authorization_pnp: str = ""
    aisera_pnp_url: str = ""
    cx_channel_id: str = ""
    cx_authorization: str = ""
    cx_url: str = ""

    # Shared tuning
    chunk_size: int = 512
    chunk_overlap: int = 0

    gtm_dashboard_excluded_users: List[str] = [
    ]


def _setting(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _databricks_host() -> str:
    raw = _setting("DATABRICKS_HOST", "https://your-workspace.cloud.databricks.com")
    if raw and not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    return raw.rstrip("/")


_host = _databricks_host()

ENV_CONFIGS = {
    "dev": EnvironmentConfig(
        databricks_hostname=_host,
        databricks_sql_profile=_setting("DATABRICKS_SQL_PROFILE", "DEFAULT"),
        databricks_sql_http_path=_setting("DATABRICKS_SQL_HTTP_PATH", ""),
        generic_model_name=_setting("LLM_MODEL", "databricks-meta-llama-3-3-70b-instruct"),
        faithful_model=_setting("FAITHFUL_MODEL", "databricks-meta-llama-3-3-70b-instruct"),
        embedding_model=_setting("EMBEDDING_MODEL", "databricks-bge-large-en"),
        anthropic_llm=_setting("ANTHROPIC_LLM", "databricks-claude-sonnet-4-6"),
        gtm_companion_app_url=_setting("GTM_COMPANION_APP_URL", ""),
        success_companion_app_url=_setting("SUCCESS_COMPANION_APP_URL", ""),
        deal_companion_app_url=_setting("DEAL_COMPANION_APP_URL", ""),
        mlflow_unified_uc_table=_setting("MLFLOW_UNIFIED_UC_TABLE", ""),
        gtm_labels_uc_table=_setting("GTM_LABELS_UC_TABLE", ""),
        agentforce_uc_table=_setting("AGENTFORCE_UC_TABLE", ""),
        aisera_url=_setting("AISERA_URL", ""),
        deepeval_metrics_new_endpoint=_setting(
            "DEEPEVAL_METRICS_ENDPOINT",
            f"{_host}/serving-endpoints/deepeval_metrics_new/invocations" if _host else "",
        ),
        gtm_companion_default_user=_setting(
            "GTM_COMPANION_DEFAULT_USER", "api-client@example.com"
        ),
    ),
}

if ENV not in ENV_CONFIGS:
    raise ValueError(
        f"Unknown environment {ENV!r}. Set ENV or SEAL_ENV to one of: {', '.join(ENV_CONFIGS)}"
    )

config = ENV_CONFIGS[ENV]


# ============================================================================
# APPLICATION CONFIG — ENV_CONFIGS + secrets from process environment
# ============================================================================

# Databricks (secrets from zshrc / Databricks app env)
databricks_hostname = config.databricks_hostname
databricks_host = databricks_hostname.replace("https://", "")
api_key = os.getenv("DATABRICKS_API_KEY", "") #DATABRICKS_API_KEY
databricks_client_id = os.getenv("DATABRICKS_CLIENT_ID", "")
databricks_client_secret = os.getenv("DATABRICKS_CLIENT_SECRET", "")
api_base_serving_endpoint = f"{databricks_hostname}/serving-endpoints/"
databricks_sql_profile = config.databricks_sql_profile
databricks_sql_http_path = config.databricks_sql_http_path


def _warehouse_id_from_http_path(http_path: str) -> str:
    return http_path.rstrip("/").split("/")[-1] if http_path else ""


mlflow_tracing_sql_warehouse_id = _warehouse_id_from_http_path(databricks_sql_http_path)

# Unity Catalog tables
mlflow_unified_uc_table = config.mlflow_unified_uc_table
gtm_labels_uc_table = config.gtm_labels_uc_table
agentforce_uc_table = config.agentforce_uc_table

# GTM Companion
gtm_companion_app_url = config.gtm_companion_app_url
gtm_companion_default_user = config.gtm_companion_default_user
gtm_dashboard_excluded_users = config.gtm_dashboard_excluded_users

# Success Companion / Deal Companion
success_companion_app_url = config.success_companion_app_url
deal_companion_app_url = config.deal_companion_app_url

# Models
generic_model_name = config.generic_model_name
llm_model = config.faithful_model
faithful_model = config.faithful_model
embedding_model = config.embedding_model
antropic_llm = config.anthropic_llm

# Chunking
chunk_size = config.chunk_size
chunk_overlap = config.chunk_overlap

# Serving endpoints
deepeval_metrics_new_endpoint = config.deepeval_metrics_new_endpoint

# MongoDB (URI from MONGODB_*; database name is SEAL-only)
mongo_uri = _mongo_uri_from_env()
_SEAL_DATABASE_BY_ENV = {"dev": "seal_dev", "prod": "seal_prod"}
database_name = (
    os.getenv("SEAL_MONGODB_DATABASE_NAME", "").strip()
    or _SEAL_DATABASE_BY_ENV.get(ENV, "seal_dev")
)

# ---------------------------------------------------------------------------
# Storage backend switch: SEAL_DB_BACKEND=mongo (default) | postgres | lakebase
# ``lakebase`` = the Postgres backend on Databricks Lakebase with OAuth tokens.
# ---------------------------------------------------------------------------
db_backend = os.getenv("SEAL_DB_BACKEND", "mongo").strip().lower() or "mongo"
if db_backend not in ("postgres", "mongo", "lakebase"):
    raise ValueError(f"SEAL_DB_BACKEND must be 'postgres', 'lakebase' or 'mongo', got '{db_backend}'")

# Databricks Lakebase (managed Postgres). Login uses a short-lived OAuth token minted with
# the Databricks SDK, so no POSTGRES_PASSWORD is needed.
lakebase_host = os.getenv("LAKEBASE_HOST", "").strip()
lakebase_endpoint_name = os.getenv("LAKEBASE_ENDPOINT_NAME", "").strip()  # optional; looked up from host
lakebase_user = os.getenv("LAKEBASE_USER", "").strip()  # optional; default = SDK identity
lakebase_db = os.getenv("LAKEBASE_DB", "databricks_postgres").strip()
use_lakebase = db_backend == "lakebase"
if use_lakebase:
    if not lakebase_host:
        raise ValueError("SEAL_DB_BACKEND=lakebase requires LAKEBASE_HOST")
    db_backend = "postgres"  # same pymongo-compatible Postgres store, different auth


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ValueError(f"{name} must be an integer, got '{raw}'") from None


# Either a full URL (POSTGRES_URL / DATABASE_URL) or the individual POSTGRES_* parts.
postgres_url = (os.getenv("POSTGRES_URL") or os.getenv("DATABASE_URL") or "").strip()
postgres_host = os.getenv("POSTGRES_HOST", "localhost").strip()
postgres_port = _int_env("POSTGRES_PORT", 5432)
postgres_user = os.getenv("POSTGRES_USER", "postgres").strip()
postgres_password = os.getenv("POSTGRES_PASSWORD", "")
postgres_db = os.getenv("POSTGRES_DB", "seal").strip()
postgres_sslmode = os.getenv("POSTGRES_SSLMODE", "prefer").strip()
# Schema defaults to the SEAL database name (seal_dev / seal_prod) so environments never mix.
postgres_schema = os.getenv("POSTGRES_SCHEMA", "").strip() or database_name
postgres_pool_min = _int_env("POSTGRES_POOL_MIN", 1)
postgres_pool_max = _int_env("POSTGRES_POOL_MAX", 10)
postgres_connect_timeout = _int_env("POSTGRES_CONNECT_TIMEOUT", 10)

collection_name = "generated_qna"
input_documents_collection = "input_documents"
evaluation_collection = "eval_collection"
suite_collection = "suite_collection"
extraction_results_collection = "extraction_results"
corpus_collection = "corpus"
load_tests_collection = "load_tests"

# Target systems
# databricks_api_key = api_key  # api_key is already set from os.getenv("DATABRICKS_API_KEY", "") above
aisera_channelId = config.aisera_channel_id
aisera_authorization = config.aisera_authorization
aisera_channelId_pnp = config.aisera_channel_id_pnp
aisera_authorization_pnp = config.aisera_authorization_pnp
aisera_pnp_url = config.aisera_pnp_url
aisera_url = config.aisera_url
cx_channelId = config.cx_channel_id
cx_authorization = config.cx_authorization
cx_url = config.cx_url
