"""SEAL connector layer.

A connector is the adapter that lets SEAL drive an external agent —
sending a prompt, capturing the response, and persisting a trace
in the same shape as imported_traces. Each connector implements
:class:`Connector` so the rest of SEAL (eval runner, simulation,
red-team) doesn't have to know which protocol it's talking.

Connection types supported:
  - ``a2a``  — Google Agent-to-Agent protocol (HTTP+JSON)
  - ``mcp``  — Model Context Protocol (stdio/sse/http transports)
    - ``openai_compatible`` — OpenAI chat-completions gateways, including Intel EAT
    - ``custom_http`` — configurable plain HTTP agent endpoints
  - ``aisera``/``pnp``/``wex``/``cx`` — legacy hardcoded connectors
    (left intact; see :mod:`services.evaluation_service`)
"""

from services.connectors.base import (
    AgentResponse,
    ConnectionConfig,
    Connector,
    ConnectorError,
)
from services.connectors.registry import (
    SUPPORTED_CONNECTOR_TYPES,
    get_connector,
)

__all__ = [
    "AgentResponse",
    "ConnectionConfig",
    "Connector",
    "ConnectorError",
    "SUPPORTED_CONNECTOR_TYPES",
    "get_connector",
]
