"""DATABRICKS_API_KEY (PAT) is the only Databricks auth used."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from core.databricks_auth import serving_access_token


class TestServingAccessToken(unittest.TestCase):
    def test_returns_databricks_api_key(self):
        with patch("core.databricks_auth.config") as cfg:
            cfg.api_key = "dapi-test-key"
            self.assertEqual(serving_access_token(), "dapi-test-key")

    def test_raises_when_api_key_missing(self):
        with patch("core.databricks_auth.config") as cfg:
            cfg.api_key = ""
            with self.assertRaises(RuntimeError):
                serving_access_token()


if __name__ == "__main__":
    unittest.main()
