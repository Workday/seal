"""Shared UTC time helpers.

``datetime.utcnow()`` is deprecated since Python 3.12 (Sonar python:S6903).
``utc_now()`` replaces it without changing behaviour: it returns the current
UTC time as a *naive* datetime, exactly like ``utcnow()`` did, so stored
values, comparisons with existing naive timestamps, and
``.isoformat() + "Z"`` strings stay the same.
"""
from datetime import datetime, timezone


def utc_now() -> datetime:
    """Current UTC time as a naive datetime (drop-in for ``datetime.utcnow()``)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
