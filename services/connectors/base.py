"""Connector protocol + shared types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol


class ConnectorError(RuntimeError):
    """Raised when a connector fails to reach or talk to its agent."""

    def __init__(self, message: str, *, status: Optional[int] = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass
class ConnectionConfig:
    """Persisted shape for an external-agent connection.

    Stored in the ``connections`` Mongo collection. ``connection_type``
    selects the connector implementation; ``params`` carries protocol-
    specific config (e.g. an A2A agent_id, an MCP transport choice).
    """

    name: str
    connection_type: str
    base_url: str = ""
    auth_type: str = "none"          # none | bearer | oauth | header
    auth_value: str = ""             # token / key (NOT logged)
    headers: Dict[str, str] = field(default_factory=dict)
    params: Dict[str, Any] = field(default_factory=dict)
    description: str = ""
    tags: List[str] = field(default_factory=list)
    created_by: Optional[str] = None
    timeout_s: float = 60.0

    @classmethod
    def from_doc(cls, doc: Dict[str, Any]) -> "ConnectionConfig":
        return cls(
            name=str(doc.get("name") or ""),
            connection_type=str(doc.get("connection_type") or ""),
            base_url=str(doc.get("base_url") or ""),
            auth_type=str(doc.get("auth_type") or "none"),
            auth_value=str(doc.get("auth_value") or ""),
            headers=dict(doc.get("headers") or {}),
            params=dict(doc.get("params") or {}),
            description=str(doc.get("description") or ""),
            tags=list(doc.get("tags") or []),
            created_by=doc.get("created_by"),
            timeout_s=float(doc.get("timeout_s") or 60.0),
        )

    def to_doc(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "connection_type": self.connection_type,
            "base_url": self.base_url,
            "auth_type": self.auth_type,
            "auth_value": self.auth_value,
            "headers": dict(self.headers),
            "params": dict(self.params),
            "description": self.description,
            "tags": list(self.tags),
            "created_by": self.created_by,
            "timeout_s": self.timeout_s,
        }


@dataclass
class AgentResponse:
    """What a connector returns after invoking an external agent.

    Shape mirrors the relevant subset of an OTel-normalized trace doc
    so the eval runner can drop it straight into ``imported_traces``.
    """

    text: str
    raw: Any = None
    latency_ms: float = 0.0
    status: str = "ok"               # ok | timeout | error
    error: Optional[str] = None
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def as_trace_payload(self, *, prompt: str, connection_name: str) -> Dict[str, Any]:
        """Render as a partial imported_traces doc.

        Caller is responsible for adding `_id`, `import_id`, timestamps,
        and any cross-system join keys.
        """
        return {
            "extracted_input": prompt,
            "extracted_response": self.text,
            "request_preview": (prompt or "")[:500],
            "response_preview": (self.text or "")[:500],
            "execution_duration_ms": self.latency_ms,
            "status": self.status.upper() if self.status != "ok" else "OK",
            "tool_calls": list(self.tool_calls),
            "tags": {
                "source": "live_connector",
                "connection_name": connection_name,
            },
            "metadata": dict(self.metadata),
        }


class Connector(Protocol):
    """Minimal protocol every external-agent connector implements."""

    config: ConnectionConfig

    def send(self, prompt: str, *, context: Optional[Dict[str, Any]] = None) -> AgentResponse:
        """Send a prompt; return the agent's final response."""
        ...

    def health_check(self) -> Dict[str, Any]:
        """Probe the connection. Return ``{"ok": bool, "detail": str}``."""
        ...
