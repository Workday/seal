"""Unit tests for the YAML config loader. Uses tempfile so the tests never
touch the repo's real config."""
from __future__ import annotations

import os
import tempfile
import textwrap
import unittest
from pathlib import Path

from seal_eval.config import ConfigError, load_config


def _write(tmp: Path, body: str) -> Path:
    p = tmp / "config.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


class LoadConfigTests(unittest.TestCase):
    def test_minimal_valid_config(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal:
                  base_url: http://seal.local:8004
                  user: alice.example.invalid
                evaluation:
                  id: abc123
                thresholds:
                  accuracy:
                    min: 0.8
            """)
            cfg = load_config(p)
        self.assertEqual(cfg.seal.base_url, "http://seal.local:8004")
        self.assertEqual(cfg.seal.user, "alice.example.invalid")
        self.assertEqual(cfg.evaluation.id, "abc123")
        self.assertIn("accuracy", cfg.thresholds)
        self.assertEqual(cfg.thresholds["accuracy"].min, 0.8)

    def test_env_var_expansion(self) -> None:
        os.environ["SEAL_BASE_URL_TEST"] = "https://env-seal.example.com"
        try:
            with tempfile.TemporaryDirectory() as d:
                p = _write(Path(d), """
                    seal:
                      base_url: ${SEAL_BASE_URL_TEST}
                      user: bot.example.invalid
                    evaluation:
                      name: my-eval
                    thresholds:
                      accuracy: {min: 0.5}
                """)
                cfg = load_config(p)
            self.assertEqual(cfg.seal.base_url, "https://env-seal.example.com")
        finally:
            del os.environ["SEAL_BASE_URL_TEST"]

    def test_api_key_resolved_from_env(self) -> None:
        os.environ["SEAL_KEY_TEST"] = "secret-xyz"
        try:
            with tempfile.TemporaryDirectory() as d:
                p = _write(Path(d), """
                    seal:
                      base_url: http://seal.local
                      user: bot.example.invalid
                      api_key_env: SEAL_KEY_TEST
                    evaluation:
                      name: n
                    thresholds:
                      accuracy: {min: 0.5}
                """)
                cfg = load_config(p)
            self.assertEqual(cfg.seal.api_key, "secret-xyz")
        finally:
            del os.environ["SEAL_KEY_TEST"]

    def test_missing_eval_id_and_name_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal:
                  base_url: http://x
                evaluation: {}
                thresholds:
                  accuracy: {min: 0.5}
            """)
            with self.assertRaises(ConfigError):
                load_config(p)

    def test_threshold_rule_without_any_constraint_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal: {}
                evaluation: {name: n}
                thresholds:
                  accuracy: {}
            """)
            with self.assertRaises(ConfigError) as cm:
                load_config(p)
            self.assertIn("at least one", str(cm.exception))

    def test_unknown_threshold_key_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal: {}
                evaluation: {name: n}
                thresholds:
                  accuracy:
                    min: 0.5
                    typo_field: 9
            """)
            with self.assertRaises(ConfigError) as cm:
                load_config(p)
            self.assertIn("unknown keys", str(cm.exception))

    def test_non_numeric_threshold_raises(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal: {}
                evaluation: {name: n}
                thresholds:
                  accuracy:
                    min: "not-a-number"
            """)
            with self.assertRaises(ConfigError):
                load_config(p)

    def test_missing_file_raises(self) -> None:
        with self.assertRaises(ConfigError):
            load_config("/nonexistent/seal-eval.yaml")

    def test_gates_defaults_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            p = _write(Path(d), """
                seal: {}
                evaluation: {name: n}
                thresholds:
                  accuracy: {min: 0.5}
                gates:
                  fail_fast: true
            """)
            cfg = load_config(p)
        self.assertTrue(cfg.gates.fail_fast)


if __name__ == "__main__":
    unittest.main()
