"""Trace-adapter registry + detection."""
from __future__ import annotations

from .base import BaseTraceAdapter

_REGISTRY: list[BaseTraceAdapter] = []


def register(adapter: BaseTraceAdapter) -> None:
    """Register an adapter. Detection tries in registration order;
    put the most-specific adapter first, generic fallback last."""
    _REGISTRY.append(adapter)


def detect_adapter(raw_request: str, raw_response: str) -> BaseTraceAdapter | None:
    """Return the first adapter whose detect() matches, or None.

    None is usable: callers can treat it as "no supported extraction"
    and fall back to raw string preview. In practice GenericLangChain
    is registered last so most traces get something.
    """
    for adapter in _REGISTRY:
        try:
            if adapter.detect(raw_request, raw_response):
                return adapter
        except Exception:
            continue
    return None


def list_adapters() -> list[str]:
    return [a.name for a in _REGISTRY]
