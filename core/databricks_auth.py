"""Databricks Bearer token: DATABRICKS_API_KEY (PAT) only."""
from __future__ import annotations

from core import config


def serving_access_token(*, force_refresh: bool = False) -> str:
    """Return DATABRICKS_API_KEY for serving endpoints and WorkspaceClient."""
    token = (config.api_key or "").strip()
    if not token:
        raise RuntimeError(
            "DATABRICKS_API_KEY is not set. Add it to .env and restart the server."
        )
    return token


def reset_serving_token_cache() -> None:
    """No-op; PAT is read from config on each call."""
    return None
