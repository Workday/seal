"""Outbound URL guard for server-side HTTP calls to user-supplied URLs.

Used before SEAL makes a request to a URL that came from a connection form,
a saved connection, or an API payload (SSRF mitigation).

Policy (chosen so existing connectors keep working):
- Only ``http`` and ``https`` URLs are allowed.
- Hosts that resolve to link-local addresses (cloud metadata services such as
  169.254.169.254), the unspecified address, multicast, or reserved ranges are
  refused, as are the well-known metadata hostnames.
- Loopback and private-network hosts are still allowed, because internal agent
  endpoints are a supported use case.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeOutboundURL(ValueError):
    """Raised when a URL must not be requested by the server."""


_BLOCKED_HOSTNAMES = {
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
}


def _is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved)


def validate_outbound_url(url: str) -> str:
    """Return ``url`` (stripped) if it is safe to request, else raise
    :class:`UnsafeOutboundURL`."""
    text = (url or "").strip()
    try:
        parsed = urlparse(text)
        parsed.port  # raises ValueError for malformed ports
    except ValueError as exc:
        raise UnsafeOutboundURL(f"invalid url: {exc}") from exc

    if parsed.scheme.lower() not in ("http", "https"):
        raise UnsafeOutboundURL("url must start with http:// or https://")
    host = (parsed.hostname or "").lower()
    if not host:
        raise UnsafeOutboundURL("url has no host")
    if host in _BLOCKED_HOSTNAMES:
        raise UnsafeOutboundURL(f"host {host!r} is not allowed")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_blocked_ip(literal):
            raise UnsafeOutboundURL(f"address {host} is not allowed")
        return text

    try:
        infos = socket.getaddrinfo(host, parsed.port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        # Unresolvable host: the request itself will fail, nothing to protect.
        return text
    for info in infos:
        address = info[4][0].split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if _is_blocked_ip(ip):
            raise UnsafeOutboundURL(f"host {host!r} resolves to a blocked address")
    return text


__all__ = ["UnsafeOutboundURL", "validate_outbound_url"]
