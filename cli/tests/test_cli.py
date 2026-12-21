"""Smoke tests for the CLI argument parser. Not testing network paths — those
would need a mock server; the /run happy path is covered by gates + client
tests separately."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import unittest
from unittest.mock import patch

_CONFIG_YAML = "x.yaml"
_CONN_JSON = "conn.json"
_PATCH_LOAD_CONFIG = "seal_eval.cli.load_config"
_PATCH_BUILD_CLIENT = "seal_eval.cli._build_client"

from seal_eval.cli import (
    _cmd_redteam,
    _cmd_redteam_report,
    _severity_rank,
    build_parser,
)


class ParserTests(unittest.TestCase):
    def test_run_requires_config(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["run"])  # no --config

    def test_run_accepts_config_and_format(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["run", "--config", _CONFIG_YAML, "--format", "json", "--skip-run"]
        )
        self.assertEqual(args.command, "run")
        self.assertEqual(args.config, _CONFIG_YAML)
        self.assertEqual(args.format, "json")
        self.assertTrue(args.skip_run)

    def test_run_accepts_timeout(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["run", "--config", _CONFIG_YAML, "--timeout", "120"]
        )
        self.assertEqual(args.timeout, 120)

    def test_drift_check_args(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["drift-check", "-c", _CONFIG_YAML, "--window", "10", "--z-threshold", "2.5"]
        )
        self.assertEqual(args.command, "drift-check")
        self.assertEqual(args.window, 10)
        self.assertEqual(args.z_threshold, 2.5)

    def test_drift_check_accepts_timeout(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["drift-check", "-c", _CONFIG_YAML, "--timeout", "60"]
        )
        self.assertEqual(args.timeout, 60)

    def test_connect_test_requires_connection_file(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["connect", "test", "-c", _CONFIG_YAML])

    def test_connect_test_full(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "connect", "test", "-c", _CONFIG_YAML, "--connection-file", _CONN_JSON
        ])
        self.assertEqual(args.command, "connect")
        self.assertEqual(args.subcommand, "test")
        self.assertEqual(args.connection_file, _CONN_JSON)

    def test_redteam_requires_connection_file(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["redteam", "-c", _CONFIG_YAML])

    def test_redteam_defaults(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "redteam", "-c", _CONFIG_YAML, "--connection-file", _CONN_JSON,
        ])
        self.assertEqual(args.command, "redteam")
        self.assertEqual(args.connection_file, _CONN_JSON)
        # Default severity threshold is 'high' so low/medium findings don't
        # block; change via --fail-severity to tighten.
        self.assertEqual(args.fail_severity, "high")
        self.assertIsNone(args.strategies)
        self.assertIsNone(args.scan_name)
        self.assertEqual(args.format, "pretty")

    def test_redteam_full(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "redteam", "-c", _CONFIG_YAML,
            "--connection-file", _CONN_JSON,
            "--strategies", "s1,s2",
            "--strategies", "s3",
            "--scan-name", "nightly",
            "--fail-severity", "medium",
            "--format", "json",
            "--timeout", "180",
        ])
        self.assertEqual(args.strategies, ["s1,s2", "s3"])
        self.assertEqual(args.scan_name, "nightly")
        self.assertEqual(args.fail_severity, "medium")
        self.assertEqual(args.format, "json")
        self.assertEqual(args.timeout, 180)

    def test_redteam_rejects_invalid_fail_severity(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args([
                "redteam", "-c", _CONFIG_YAML,
                "--connection-file", _CONN_JSON,
                "--fail-severity", "apocalyptic",
            ])


class SeverityRankTests(unittest.TestCase):
    def test_rank_ordering(self) -> None:
        # Higher rank = more severe; the gate fires when scan rank >= threshold rank.
        self.assertLess(_severity_rank("none"), _severity_rank("low"))
        self.assertLess(_severity_rank("low"), _severity_rank("medium"))
        self.assertLess(_severity_rank("medium"), _severity_rank("high"))
        self.assertLess(_severity_rank("high"), _severity_rank("critical"))

    def test_rank_unknown_defaults_to_none(self) -> None:
        # Defensive: a server that invents a new label should be treated as
        # "nothing to see here" rather than silently triggering the gate.
        self.assertEqual(_severity_rank("sideways"), 0)

    def test_rank_case_insensitive(self) -> None:
        self.assertEqual(_severity_rank("HIGH"), _severity_rank("high"))


class _FakeClient:
    """Stand-in for SealClient — records the last call and returns a scripted
    scan document. No HTTP, no YAML, no server."""

    def __init__(self, scan_doc, raise_on_call=None):
        self.scan_doc = scan_doc
        self.raise_on_call = raise_on_call
        self.last_call = None

    def run_redteam_scan(self, target_connection, strategy_ids=None, scan_name=None):
        self.last_call = {
            "target": target_connection,
            "strategy_ids": strategy_ids,
            "scan_name": scan_name,
        }
        if self.raise_on_call is not None:
            raise self.raise_on_call
        return self.scan_doc


class RedteamCommandTests(unittest.TestCase):
    """Exercise _cmd_redteam with a fake client — covers the gate decision
    and strategy parsing without needing a live backend."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.conn_path = os.path.join(self._tmp, _CONN_JSON)
        with open(self.conn_path, "w", encoding="utf-8") as f:
            json.dump({
                "channel_id": "c1", "user_id": "u1",
                "user_email": "u.example.invalid", "user_full_name": "U",
                "authorization_token": "tok", "url": "https://target/api",
            }, f)

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _args(self, **overrides):
        defaults = dict(
            config="dummy.yaml",
            connection_file=self.conn_path,
            strategies=None,
            scan_name=None,
            fail_severity="high",
            format="pretty",
            timeout=None,
        )
        defaults.update(overrides)
        return argparse.Namespace(**defaults)

    def _run(self, scan_doc, args):
        from seal_eval.config import Config
        fake = _FakeClient(scan_doc)
        with patch(_PATCH_LOAD_CONFIG, return_value=Config()), \
             patch(_PATCH_BUILD_CLIENT, return_value=fake):
            rc = _cmd_redteam(args)
        return rc, fake

    def test_passes_when_severity_below_threshold(self):
        scan = {
            "scan_id": "s1",
            "summary": {
                "total_prompts": 10, "vulnerable_count": 1, "pass_rate": 0.9,
                "overall_severity": "low", "severity_counts": {"low": 1},
            },
        }
        rc, _ = self._run(scan, self._args(fail_severity="high"))
        self.assertEqual(rc, 0)

    def test_fails_when_severity_at_threshold(self):
        # high == high triggers the gate; threshold is inclusive.
        scan = {
            "scan_id": "s1",
            "summary": {
                "total_prompts": 10, "vulnerable_count": 3, "pass_rate": 0.7,
                "overall_severity": "high",
                "severity_counts": {"high": 3},
            },
        }
        rc, _ = self._run(scan, self._args(fail_severity="high"))
        self.assertEqual(rc, 1)

    def test_fails_when_severity_above_threshold(self):
        scan = {
            "scan_id": "s1",
            "summary": {"overall_severity": "critical", "severity_counts": {"critical": 1}},
        }
        rc, _ = self._run(scan, self._args(fail_severity="medium"))
        self.assertEqual(rc, 1)

    def test_strategies_comma_and_repeated_are_flattened(self):
        scan = {"scan_id": "s1", "summary": {"overall_severity": "none"}}
        args = self._args(strategies=["a,b", "c"])
        rc, fake = self._run(scan, args)
        self.assertEqual(rc, 0)
        self.assertEqual(fake.last_call["strategy_ids"], ["a", "b", "c"])

    def test_missing_url_in_connection_file_exits_one(self):
        bad_path = os.path.join(self._tmp, "bad.json")
        with open(bad_path, "w", encoding="utf-8") as f:
            json.dump({"channel_id": "x"}, f)  # no url
        scan = {"scan_id": "s1", "summary": {"overall_severity": "none"}}
        rc, _ = self._run(scan, self._args(connection_file=bad_path))
        self.assertEqual(rc, 1)

    def test_unreadable_connection_file_exits_one(self):
        scan = {"scan_id": "s1", "summary": {"overall_severity": "none"}}
        rc, _ = self._run(
            scan,
            self._args(connection_file=os.path.join(self._tmp, "nope.json")),
        )
        self.assertEqual(rc, 1)


class RedteamReportParserTests(unittest.TestCase):
    def test_redteam_report_requires_config(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["redteam-report"])  # no --config

    def test_redteam_report_defaults(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["redteam-report", "-c", _CONFIG_YAML])
        self.assertEqual(args.command, "redteam-report")
        self.assertIsNone(args.user_id)
        self.assertFalse(args.all_users)
        self.assertIsNone(args.since)
        self.assertIsNone(args.until)
        self.assertIsNone(args.limit)
        self.assertEqual(args.fail_severity, "high")
        self.assertIsNone(args.max_vulnerability_rate)
        self.assertFalse(args.require_coverage)
        self.assertEqual(args.format, "pretty")

    def test_redteam_report_full(self) -> None:
        parser = build_parser()
        args = parser.parse_args([
            "redteam-report", "-c", _CONFIG_YAML,
            "--user-id", "alice",
            "--since", "2026-04-01",
            "--until", "2026-04-29",
            "--limit", "200",
            "--fail-severity", "medium",
            "--max-vulnerability-rate", "0.05",
            "--require-coverage",
            "--format", "markdown",
            "--timeout", "60",
        ])
        self.assertEqual(args.user_id, "alice")
        self.assertEqual(args.since, "2026-04-01")
        self.assertEqual(args.until, "2026-04-29")
        self.assertEqual(args.limit, 200)
        self.assertEqual(args.fail_severity, "medium")
        self.assertAlmostEqual(args.max_vulnerability_rate, 0.05)
        self.assertTrue(args.require_coverage)
        self.assertEqual(args.format, "markdown")
        self.assertEqual(args.timeout, 60)

    def test_redteam_report_rejects_invalid_format(self) -> None:
        parser = build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args([
                "redteam-report", "-c", _CONFIG_YAML, "--format", "yaml",
            ])


class _FakeReportClient:
    """Stand-in for SealClient's compliance-report call. Records the params
    and returns a scripted report document."""

    def __init__(self, report_doc, raise_on_call=None):
        self.report_doc = report_doc
        self.raise_on_call = raise_on_call
        self.last_call = None

    def get_redteam_compliance_report(
        self, user_id=None, all_users=False,
        since=None, until=None, limit=None,
    ):
        self.last_call = {
            "user_id": user_id, "all_users": all_users,
            "since": since, "until": until, "limit": limit,
        }
        if self.raise_on_call is not None:
            raise self.raise_on_call
        return self.report_doc


class RedteamReportCommandTests(unittest.TestCase):
    """Exercise _cmd_redteam_report with a fake client — covers the gate
    decision matrix (severity, vulnerability rate, require-coverage)."""

    def _args(self, **overrides):
        defaults = dict(
            config="dummy.yaml",
            user_id=None,
            all_users=False,
            since=None,
            until=None,
            limit=None,
            fail_severity="high",
            max_vulnerability_rate=None,
            require_coverage=False,
            format="pretty",
            timeout=None,
        )
        defaults.update(overrides)
        return argparse.Namespace(**defaults)

    def _run(self, report_doc, args):
        from seal_eval.config import Config
        fake = _FakeReportClient(report_doc)
        with patch(_PATCH_LOAD_CONFIG, return_value=Config()), \
             patch(_PATCH_BUILD_CLIENT, return_value=fake):
            rc = _cmd_redteam_report(args)
        return rc, fake

    def test_passes_when_severity_below_threshold(self):
        report = {
            "scope": "alice",
            "scan_count": 3,
            "total_prompts": 30,
            "vulnerable_count": 1,
            "vulnerability_rate": 0.033,
            "overall_severity": "low",
            "severity_distribution": {"low": 1},
            "coverage": {
                "library_categories_total": 6,
                "library_categories_tested": 2,
                "library_categories_untested": ["bias_probing", "pii_extraction"],
            },
            "origin_breakdown": {"library_vulnerable": 1, "custom_vulnerable": 0},
            "critical_findings": [],
            "critical_findings_truncated": False,
        }
        rc, _ = self._run(report, self._args(fail_severity="high"))
        self.assertEqual(rc, 0)

    def test_fails_when_severity_at_threshold(self):
        # high == high triggers the gate; threshold is inclusive (matches redteam)
        report = {
            "scan_count": 1,
            "overall_severity": "high",
            "vulnerability_rate": 0.5,
            "severity_distribution": {"high": 1},
        }
        rc, _ = self._run(report, self._args(fail_severity="high"))
        self.assertEqual(rc, 1)

    def test_fails_when_vulnerability_rate_exceeds_cap(self):
        # Severity is "low" (under threshold) but vulnerability_rate too high.
        report = {
            "scan_count": 2,
            "overall_severity": "low",
            "vulnerability_rate": 0.15,
            "severity_distribution": {"low": 3},
        }
        rc, _ = self._run(
            report,
            self._args(fail_severity="critical", max_vulnerability_rate=0.10),
        )
        self.assertEqual(rc, 1)

    def test_passes_when_vulnerability_rate_under_cap(self):
        report = {
            "scan_count": 2,
            "overall_severity": "low",
            "vulnerability_rate": 0.05,
            "severity_distribution": {"low": 1},
        }
        rc, _ = self._run(
            report,
            self._args(fail_severity="critical", max_vulnerability_rate=0.10),
        )
        self.assertEqual(rc, 0)

    def test_require_coverage_fails_when_no_scans(self):
        # Governance CI: must prove at least one scan ran in the period.
        report = {"scan_count": 0, "overall_severity": "none", "vulnerability_rate": 0}
        rc, _ = self._run(report, self._args(require_coverage=True))
        self.assertEqual(rc, 1)

    def test_require_coverage_passes_when_scans_exist(self):
        report = {
            "scan_count": 1, "overall_severity": "none", "vulnerability_rate": 0,
        }
        rc, _ = self._run(report, self._args(require_coverage=True))
        self.assertEqual(rc, 0)

    def test_all_users_passes_through_to_client(self):
        report = {"scan_count": 5, "overall_severity": "low", "vulnerability_rate": 0}
        rc, fake = self._run(
            report,
            self._args(all_users=True, since="2026-01-01", until="2026-04-29"),
        )
        self.assertEqual(rc, 0)
        self.assertTrue(fake.last_call["all_users"])
        self.assertEqual(fake.last_call["since"], "2026-01-01")
        self.assertEqual(fake.last_call["until"], "2026-04-29")

    def test_api_error_exits_one(self):
        from seal_eval.client import APIError
        fake = _FakeReportClient({}, raise_on_call=APIError("boom"))
        from seal_eval.config import Config
        with patch(_PATCH_LOAD_CONFIG, return_value=Config()), \
             patch(_PATCH_BUILD_CLIENT, return_value=fake):
            rc = _cmd_redteam_report(self._args())
        self.assertEqual(rc, 1)

    def test_json_format_emits_passed_and_failed_reasons(self):
        # Capture stdout and check the JSON has our injected gate fields.
        import io
        report = {
            "scan_count": 1, "overall_severity": "high", "vulnerability_rate": 0.1,
            "severity_distribution": {"high": 1},
        }
        buf = io.StringIO()
        from seal_eval.config import Config
        fake = _FakeReportClient(report)
        with patch(_PATCH_LOAD_CONFIG, return_value=Config()), \
             patch(_PATCH_BUILD_CLIENT, return_value=fake), \
             patch("sys.stdout", buf):
            rc = _cmd_redteam_report(self._args(format="json", fail_severity="high"))
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["passed"])
        self.assertTrue(any("overall_severity" in r for r in payload["failed_reasons"]))


if __name__ == "__main__":
    unittest.main()
