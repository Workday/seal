"""Connector registry — maps connection_type → connector class."""

from __future__ import annotations

from typing import Any, Dict

from services.connectors.base import ConnectionConfig, Connector
from services.connectors.a2a_connector import A2AConnector
from services.connectors.mcp_connector import MCPConnector
from services.connectors.custom_http_connector import CustomHTTPConnector
from services.connectors.openai_compatible_connector import OpenAICompatibleConnector


SUPPORTED_CONNECTOR_TYPES = ("a2a", "mcp", "custom_http", "openai_compatible")


def get_connector(config: ConnectionConfig | Dict[str, Any], *, http: Any = None) -> Connector:
    """Build a connector for the given config.

    Accepts either a :class:`ConnectionConfig` or a raw Mongo doc.
    Raises ``ValueError`` for unknown ``connection_type``.
    """
    if isinstance(config, dict):
        config = ConnectionConfig.from_doc(config)
    ctype = config.connection_type.lower()
    if ctype == "a2a":
        return A2AConnector(config, http=http)
    if ctype == "mcp":
        return MCPConnector(config, http=http)
    if ctype == "custom_http":
        return CustomHTTPConnector(config, http=http)
    if ctype == "openai_compatible":
        return OpenAICompatibleConnector(config, http=http)
    raise ValueError(
        f"Unknown connection_type {ctype!r}; "
        f"supported: {SUPPORTED_CONNECTOR_TYPES}"
    )
