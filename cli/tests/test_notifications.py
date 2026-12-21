"""Unit tests for webhook callbacks on CI gate outcomes.

Network is never touched — tests inject a `sender` callable that records
the calls or raises. That keeps the suite hermetic and fast, and proves
that the failure-swallowing path in `post_webhook` does what it claims.
"""
from __future__ import annotations

import os
import tempfile
import textwrap
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from seal_eval.config import (
    Config,
    ConfigError,
    EvalConfig,
    NotificationsConfig,
    WebhookConfig,
    load_config,
)
from seal_eval.notifications import (
    EVENT_NAME,
    SCHEMA_VERSION,
    build_payload,
    notify_result,
    post_webhook,
)


def _write_cfg(tmp: Path, body: str) -> Path:
    p = tmp / "config.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


def _cfg_with_webhooks(*webhooks: WebhookConfig) -> Config:
    return Config(
        evaluation=EvalConfig(id="abc"),
        notifications=NotificationsConfig(webhooks=list(webhooks)),
    )


class BuildPayloadTests(unittest.TestCase):
    def test_payload_shape_and_schema_version(self) -> None:
        frozen = datetime(2026, 4, 29, 12, 0, 0, tzinfo=timezone.utc)
        payload = build_payload(
            "run", True, {"evaluation_id": "abc"}, now=frozen
        )
        self.assertEqual(payload["event"], EVENT_NAME)
        self.assertEqual(payload["schema_version"], SCHEMA_VERSION)
        self.assertEqual(payload["command"], "run")
        self.assertTrue(payload["passed"])
        self.assertEqual(payload["emitted_at"], "2026-04-29T12:00:00+00:00")
        self.assertEqual(payload["payload"], {"evaluation_id": "abc"})

    def test_passed_false_preserved(self) -> None:
        payload = build_payload("drift-check", False, {"has_drift": True})
        self.assertFalse(payload["passed"])


class NotifyResultFilteringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: List[Tuple[str, Dict[str, Any]]] = []

        def sender(webhook: WebhookConfig, payload: Dict[str, Any]) -> bool:
            self.calls.append((webhook.url, payload))
            return True

        self.sender = sender

    def test_pass_only_filter_suppresses_failure(self) -> None:
        cfg = _cfg_with_webhooks(
            WebhookConfig(url="https://hook/pass-only", on=("pass",))
        )
        delivered = notify_result(
            cfg, "run", False, {"failed_metrics": ["accuracy"]}, sender=self.sender
        )
        self.assertEqual(delivered, 0)
        self.assertEqual(self.calls, [])

    def test_fail_only_filter_fires_on_failure(self) -> None:
        cfg = _cfg_with_webhooks(
            WebhookConfig(url="https://hook/fail-only", on=("fail",))
        )
        delivered = notify_result(
            cfg, "run", False, {"failed_metrics": ["accuracy"]}, sender=self.sender
        )
        self.assertEqual(delivered, 1)
        self.assertEqual(self.calls[0][0], "https://hook/fail-only")
        self.assertFalse(self.calls[0][1]["passed"])

    def test_default_fires_on_both_outcomes(self) -> None:
        cfg = _cfg_with_webhooks(WebhookConfig(url="https://hook/both"))
        notify_result(cfg, "run", True, {"ok": 1}, sender=self.sender)
        notify_result(cfg, "run", False, {"ok": 0}, sender=self.sender)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(self.calls[0][1]["passed"])
        self.assertFalse(self.calls[1][1]["passed"])

    def test_multiple_webhooks_fan_out(self) -> None:
        cfg = _cfg_with_webhooks(
            WebhookConfig(url="https://hook/a"),
            WebhookConfig(url="https://hook/b", on=("fail",)),
        )
        notify_result(cfg, "run", True, {}, sender=self.sender)
        # Only the "pass,fail" default webhook should fire on a pass outcome.
        self.assertEqual([c[0] for c in self.calls], ["https://hook/a"])


class NotifyResultFailureIsolationTests(unittest.TestCase):
    """The core contract: a dead webhook must never flip the gate outcome."""

    def test_sender_exception_does_not_raise(self) -> None:
        def boom(webhook: WebhookConfig, payload: Dict[str, Any]) -> bool:
            raise RuntimeError("network down")

        cfg = _cfg_with_webhooks(WebhookConfig(url="https://hook/flaky"))
        # Must not raise even though the sender explodes.
        delivered = notify_result(cfg, "run", True, {}, sender=boom)
        self.assertEqual(delivered, 0)

    def test_sender_false_counts_as_undelivered(self) -> None:
        def rejected(webhook: WebhookConfig, payload: Dict[str, Any]) -> bool:
            return False

        cfg = _cfg_with_webhooks(WebhookConfig(url="https://hook/500"))
        delivered = notify_result(cfg, "run", True, {}, sender=rejected)
        self.assertEqual(delivered, 0)

    def test_post_webhook_catches_exceptions(self) -> None:
        def boom(webhook: WebhookConfig, payload: Dict[str, Any]) -> bool:
            raise ValueError("bad payload")

        ok = post_webhook(
            WebhookConfig(url="https://hook/x"), {"x": 1}, sender=boom
        )
        self.assertFalse(ok)


class NotifyResultNoWebhooksTests(unittest.TestCase):
    def test_empty_webhook_list_is_noop(self) -> None:
        cfg = Config(evaluation=EvalConfig(id="abc"))
        # Must not raise and must return 0 — users who skip the section
        # shouldn't pay any cost.
        self.assertEqual(notify_result(cfg, "run", True, {}), 0)


class ConfigNotificationsParsingTests(unittest.TestCase):
    def test_absent_section_is_empty_list(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
            """)
            cfg = load_config(p)
        self.assertEqual(cfg.notifications.webhooks, [])

    def test_valid_webhooks_section(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
                notifications:
                  webhooks:
                    - url: https://chat.example.com/hook
                      on: [fail]
                      timeout_seconds: 5
                      headers:
                        X-Token: secret
                    - url: https://metrics.example.com/hook
            """)
            cfg = load_config(p)
        self.assertEqual(len(cfg.notifications.webhooks), 2)
        first, second = cfg.notifications.webhooks
        self.assertEqual(first.url, "https://chat.example.com/hook")
        self.assertEqual(first.on, ("fail",))
        self.assertEqual(first.timeout_seconds, 5.0)
        self.assertEqual(first.headers, {"X-Token": "secret"})
        # Default event filter is both pass and fail when omitted.
        self.assertEqual(second.on, ("pass", "fail"))
        self.assertEqual(second.timeout_seconds, 10.0)
        self.assertEqual(second.headers, {})

    def test_webhook_env_var_expansion(self) -> None:
        os.environ["SEAL_TEST_WEBHOOK"] = "https://env.example.com/hook"
        try:
            with tempfile.TemporaryDirectory() as d:
                p = _write_cfg(Path(d), """
                    seal:
                      base_url: http://seal.local
                    evaluation:
                      id: abc
                    thresholds:
                      accuracy:
                        min: 0.8
                    notifications:
                      webhooks:
                        - url: ${SEAL_TEST_WEBHOOK}
                """)
                cfg = load_config(p)
        finally:
            del os.environ["SEAL_TEST_WEBHOOK"]
        self.assertEqual(
            cfg.notifications.webhooks[0].url, "https://env.example.com/hook"
        )

    def test_missing_url_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
                notifications:
                  webhooks:
                    - on: [fail]
            """)
            with self.assertRaises(ConfigError) as ctx:
                load_config(p)
        self.assertIn("url", str(ctx.exception))

    def test_unknown_event_name_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
                notifications:
                  webhooks:
                    - url: https://hook
                      on: [pass, explode]
            """)
            with self.assertRaises(ConfigError) as ctx:
                load_config(p)
        self.assertIn("explode", str(ctx.exception))

    def test_unknown_webhook_key_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
                notifications:
                  webhooks:
                    - url: https://hook
                      retries: 3
            """)
            with self.assertRaises(ConfigError) as ctx:
                load_config(p)
        self.assertIn("retries", str(ctx.exception))

    def test_empty_on_list_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write_cfg(Path(d), """
                seal:
                  base_url: http://seal.local
                evaluation:
                  id: abc
                thresholds:
                  accuracy:
                    min: 0.8
                notifications:
                  webhooks:
                    - url: https://hook
                      on: []
            """)
            with self.assertRaises(ConfigError):
                load_config(p)


if __name__ == "__main__":
    unittest.main()
