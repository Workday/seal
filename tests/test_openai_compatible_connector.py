"""Tests for the Intel/OpenAI-compatible gateway connector."""

from __future__ import annotations

import unittest
from unittest.mock import Mock

from services.connectors.base import ConnectionConfig
from services.connectors.openai_compatible_connector import OpenAICompatibleConnector
from services.connectors.registry import SUPPORTED_CONNECTOR_TYPES, get_connector


class TestOpenAICompatibleConnector(unittest.TestCase):
    def _connection(self, **params):
        return ConnectionConfig(
            name="intel-eat",
            connection_type="openai_compatible",
            base_url="https://intel.example",
            auth_type="bearer",
            auth_value="secret",
            params={"model": "intel-model", **params},
            timeout_s=5,
        )

    def test_registry_supports_intel_connector(self):
        self.assertIn("openai_compatible", SUPPORTED_CONNECTOR_TYPES)
        connector = get_connector({
            "name": "intel-eat",
            "connection_type": "openai_compatible",
            "base_url": "https://intel.example",
            "params": {"model": "intel-model"},
        })
        self.assertIsInstance(connector, OpenAICompatibleConnector)

    def test_send_builds_chat_completion_request(self):
        http = Mock()
        http.post.return_value = Mock(
            status_code=200,
            json=lambda: {
                "id": "chat-1",
                "model": "intel-model",
                "choices": [{"message": {"role": "assistant", "content": "hello"}}],
                "usage": {"total_tokens": 3},
            },
        )
        connector = OpenAICompatibleConnector(self._connection(), http=http)

        response = connector.send("hi", context={"tenant": "dev"})

        self.assertEqual(response.status, "ok")
        self.assertEqual(response.text, "hello")
        args, kwargs = http.post.call_args
        self.assertEqual(args[0], "https://intel.example/v1/chat/completions")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret")
        self.assertEqual(kwargs["json"]["model"], "intel-model")
        self.assertEqual(kwargs["json"]["messages"][-1], {"role": "user", "content": "hi"})
        self.assertIn("Request context", kwargs["json"]["messages"][-2]["content"])

    def test_health_uses_models_endpoint(self):
        http = Mock()
        http.get.return_value = Mock(status_code=200)
        connector = OpenAICompatibleConnector(self._connection(), http=http)

        result = connector.health_check()

        self.assertEqual(result["ok"], True)
        http.get.assert_called_once_with(
            "https://intel.example/v1/models",
            headers=unittest.mock.ANY,
            timeout=5,
        )

    def test_missing_model_is_rejected(self):
        connector = OpenAICompatibleConnector(self._connection(model=""))
        with self.assertRaisesRegex(ValueError, "params.model"):
            connector.send("hello")


if __name__ == "__main__":
    unittest.main()
