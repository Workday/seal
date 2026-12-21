"""Databricks Lakebase (managed Postgres) OAuth credentials for the Postgres backend.

Lakebase does not use static passwords: each login uses a short-lived OAuth token
minted with ``w.postgres.generate_database_credential(endpoint=...)`` (valid ~1 hour).
Tokens are only checked at login, so open pooled connections keep working after the
token expires; new connections always get a fresh (cached) token.

The Postgres user is the Databricks identity the SDK authenticates as
(``w.current_user.me().user_name``) - a user e-mail locally, the service principal's
application id inside the Databricks App. That identity needs a Postgres role on the
Lakebase branch.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

logger = logging.getLogger("seal.lakebase")

# Refresh well before the ~60 minute expiry.
_TOKEN_TTL_SECONDS = 45 * 60


class LakebaseCredentials:
    """Resolves the Lakebase endpoint/user and hands out cached OAuth tokens."""

    def __init__(self, host: str, endpoint_name: str = "", user: str = ""):
        self.host = host.strip()
        self._endpoint_name = endpoint_name.strip()
        self._user = user.strip()
        self._token: Optional[str] = None
        self._token_ts = 0.0
        self._lock = threading.Lock()
        self._client = None

    # -- SDK ----------------------------------------------------------------
    @property
    def client(self):
        if self._client is None:
            from databricks.sdk import WorkspaceClient

            self._client = WorkspaceClient()
        return self._client

    @property
    def user(self) -> str:
        if not self._user:
            self._user = self.client.current_user.me().user_name
            logger.info("Lakebase Postgres user resolved to %s", self._user)
        return self._user

    @property
    def endpoint_name(self) -> str:
        if not self._endpoint_name:
            self._endpoint_name = self._find_endpoint()
        return self._endpoint_name

    def _find_endpoint(self) -> str:
        """Find ``projects/<p>/branches/<b>/endpoints/<e>`` whose host matches ``self.host``."""
        w = self.client
        for project in w.postgres.list_projects(page_size=50):
            for branch in w.postgres.list_branches(parent=project.name):
                for ep in w.postgres.list_endpoints(parent=branch.name):
                    if ep.status and ep.status.hosts and ep.status.hosts.host == self.host:
                        logger.info("Lakebase endpoint found: %s", ep.name)
                        return ep.name
        raise RuntimeError(
            f"Could not find a Lakebase endpoint with host {self.host}. "
            "Set LAKEBASE_ENDPOINT_NAME=projects/<project>/branches/<branch>/endpoints/<endpoint>."
        )

    # -- tokens -------------------------------------------------------------
    def token(self) -> str:
        with self._lock:
            if self._token is None or time.time() - self._token_ts > _TOKEN_TTL_SECONDS:
                cred = self.client.postgres.generate_database_credential(endpoint=self.endpoint_name)
                self._token = cred.token
                self._token_ts = time.time()
                logger.info("Refreshed Lakebase OAuth session for %s", self.endpoint_name)
            return self._token

    def invalidate(self) -> None:
        with self._lock:
            self._token = None


_shared: Optional[LakebaseCredentials] = None
_shared_lock = threading.Lock()


def lakebase_credentials_from_config() -> LakebaseCredentials:
    """Process-wide credentials object built from ``core.config`` (LAKEBASE_* env vars)."""
    global _shared
    from core import config

    with _shared_lock:
        if _shared is None:
            _shared = LakebaseCredentials(
                host=config.lakebase_host,
                endpoint_name=config.lakebase_endpoint_name,
                user=config.lakebase_user,
            )
        return _shared
