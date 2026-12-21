"""Webhook callbacks for CI gate outcomes.

Each gate command (`run`, `drift-check`, `redteam`, `redteam-report`) calls
`notify_result()` right before returning its exit code. The payload shape
is versioned (`schema_version: 1`) so downstream consumers can detect a
bump without guessing.

Design choices worth calling out:

- **stdlib http.client, not requests.** Keeps the install step `pip install
  seal-eval` with no new transitive deps — matches the rationale in
  `config.py` for the hand-rolled YAML loader.
- **Webhook failures never flip the gate.** Any exception inside the
  sender is caught, a warning is printed to stderr, and the caller's
  exit code is preserved. A chat webhook being down in the middle of the
  night should not page oncall because `ci.yml` started failing.
- **Pure payload builder + thin IO wrapper.** `build_payload()` is a
  dict-in-dict-out function covered by unit tests; `post_webhook()` is
  the only place that touches the network and accepts a `sender`
  injection so tests never open a socket.
"""
from __future__ import annotations

import http.client
import json
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Optional
from urllib.parse import urlsplit

from .config import Config, WebhookConfig


SCHEMA_VERSION = 1
EVENT_NAME = "seal-eval.gate.result"

Sender = Callable[[WebhookConfig, Dict[str, Any]], bool]


def build_payload(
    command: str,
    passed: bool,
    summary: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Assemble the JSON body for a webhook post.

    `command` is the CLI verb that produced the result (e.g. "run",
    "drift-check"). `summary` is a command-specific dict — `run` passes
    the GateReport dict; `redteam-report` passes `{status, severity,
    report_path}`. It's embedded verbatim under `payload` so consumers
    can key on it.
    """
    timestamp = (now or datetime.now(timezone.utc)).isoformat()
    return {
        "event": EVENT_NAME,
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "passed": bool(passed),
        "emitted_at": timestamp,
        "payload": summary,
    }


def _default_sender(webhook: WebhookConfig, payload: Dict[str, Any]) -> bool:
    """Actually POST the payload. Returns True on 2xx, False otherwise.

    Network exceptions are caught by the caller (`notify_result`) because
    we want the warning to name the specific webhook URL; bubbling here
    keeps that code path simple.
    """
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    headers.update(webhook.headers)
    parts = urlsplit(webhook.url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("webhook url must start with http:// or https://")
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname, parts.port, timeout=webhook.timeout_seconds)
    try:
        conn.request("POST", target, body=body, headers=headers)
        resp = conn.getresponse()
        resp.read()
        return 200 <= resp.status < 300
    finally:
        conn.close()


def post_webhook(
    webhook: WebhookConfig,
    payload: Dict[str, Any],
    *,
    sender: Optional[Sender] = None,
) -> bool:
    """Send one webhook. Swallows all exceptions — returns False on failure."""
    impl = sender or _default_sender
    try:
        return bool(impl(webhook, payload))
    except Exception:
        return False


def _should_fire(webhook: WebhookConfig, passed: bool) -> bool:
    want = "pass" if passed else "fail"
    return want in webhook.on


def notify_result(
    cfg: Config,
    command: str,
    passed: bool,
    summary: Dict[str, Any],
    *,
    sender: Optional[Sender] = None,
    now: Optional[datetime] = None,
) -> int:
    """Fan the gate outcome out to every matching webhook.

    Returns the count of successful deliveries. Failures print a warning
    to stderr naming the URL and the command but do not raise — the
    caller is a CI gate that has already computed its exit code, and we
    never want a flaky chat endpoint to convert a green build to red.
    """
    webhooks: Iterable[WebhookConfig] = cfg.notifications.webhooks
    payload = build_payload(command, passed, summary, now=now)
    delivered = 0
    for webhook in webhooks:
        if not _should_fire(webhook, passed):
            continue
        ok = post_webhook(webhook, payload, sender=sender)
        if ok:
            delivered += 1
        else:
            print(
                f"seal-eval: warning — webhook delivery failed for "
                f"{webhook.url} (command={command}, passed={passed})",
                file=sys.stderr,
            )
    return delivered
