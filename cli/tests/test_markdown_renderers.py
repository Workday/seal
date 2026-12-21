"""Unit tests for the three gate-command markdown renderers.

These are pure string builders — no stdout capture, no argparse, no
network. A renderer is the kind of code that drifts silently into
malformed markdown because nothing fails loudly when it does, so the
tests exist to lock in the table shape (header + separator + row
counts) and the substring contract chat consumers can rely on.
"""
from __future__ import annotations

import unittest

from seal_eval.cli import (
    build_parser,
    render_drift_markdown,
    render_redteam_markdown,
    render_run_markdown,
)

_CONFIG_YAML = "x.yaml"
from seal_eval.gates import GateReport, GateVerdict


def _report(*verdicts: GateVerdict) -> GateReport:
    return GateReport(verdicts=list(verdicts))


class RunMarkdownTests(unittest.TestCase):
    def test_passing_report_emits_pass_header(self) -> None:
        r = _report(
            GateVerdict(
                metric="accuracy", passed=True, reason="0.9 >= 0.8",
                mean=0.9, baseline=None,
            )
        )
        out = render_run_markdown(r, extra={"evaluation_id": "abc"})
        self.assertIn("seal-eval run", out)
        self.assertIn("**PASS**", out)
        self.assertIn("✅", out)
        self.assertIn("`accuracy`", out)
        self.assertIn("0.9000", out)
        self.assertIn("evaluation_id", out)

    def test_failing_report_emits_fail_header(self) -> None:
        r = _report(
            GateVerdict(
                metric="accuracy", passed=False, reason="0.7 < 0.8",
                mean=0.7, baseline=None,
            ),
            GateVerdict(
                metric="hallucination", passed=True,
                reason="0.1 <= 0.15", mean=0.1, baseline=None,
            ),
        )
        out = render_run_markdown(r, extra={"evaluation_id": "abc"})
        self.assertIn("**FAIL**", out)
        self.assertIn("❌", out)
        # Summary tail counts both directions.
        self.assertIn("(1 passed, 1 failed)", out)

    def test_table_has_header_and_separator(self) -> None:
        r = _report(
            GateVerdict(metric="m1", passed=True, reason="ok", mean=0.5),
            GateVerdict(metric="m2", passed=True, reason="ok", mean=0.5),
        )
        out = render_run_markdown(r)
        # Header row + separator row + 2 data rows.
        table_rows = [l for l in out.splitlines() if l.startswith("|")]
        self.assertEqual(len(table_rows), 4)
        self.assertIn("| Metric | Status | Mean | Baseline | Reason |", out)
        self.assertIn("| --- | --- | --- | --- | --- |", out)

    def test_empty_verdicts_omits_table(self) -> None:
        out = render_run_markdown(_report())
        self.assertNotIn("| Metric |", out)
        # Still shows the summary line.
        self.assertIn("(0 passed, 0 failed)", out)

    def test_none_mean_renders_na(self) -> None:
        r = _report(
            GateVerdict(
                metric="toxicity", passed=False, reason="not measured",
                mean=None,
            )
        )
        out = render_run_markdown(r)
        self.assertIn("n/a", out)

    def test_baseline_dash_when_absent(self) -> None:
        r = _report(
            GateVerdict(
                metric="m", passed=True, reason="ok", mean=0.5, baseline=None
            )
        )
        out = render_run_markdown(r)
        # We render em-dash for a missing baseline so it's obviously "not set"
        # rather than a zero score.
        self.assertIn("—", out)

    def test_pipes_in_reason_are_escaped(self) -> None:
        # Free-text reasons could contain a literal | that would collapse
        # the table column count — the renderer must escape it.
        r = _report(
            GateVerdict(
                metric="m", passed=True, reason="a | b | c",
                mean=0.5, baseline=None,
            )
        )
        out = render_run_markdown(r)
        self.assertIn("a \\| b \\| c", out)
        # And each table row must still have exactly 5 column separators.
        data_rows = [
            l for l in out.splitlines()
            if l.startswith("| `m`")
        ]
        self.assertEqual(len(data_rows), 1)
        self.assertEqual(data_rows[0].count("|") - data_rows[0].count("\\|"), 6)


class DriftMarkdownTests(unittest.TestCase):
    def test_no_drift_emits_pass_header(self) -> None:
        out = render_drift_markdown("my-eval", False, [])
        self.assertIn("NO DRIFT", out)
        self.assertIn("✅", out)
        self.assertIn("`my-eval`", out)
        self.assertIn("**has_drift:** false", out)
        self.assertIn("(none)", out)

    def test_drift_emits_warning_and_lists_metrics(self) -> None:
        out = render_drift_markdown(
            "my-eval", True, ["accuracy", "relevancy"]
        )
        self.assertIn("DRIFT DETECTED", out)
        self.assertIn("⚠️", out)
        self.assertIn("`accuracy`", out)
        self.assertIn("`relevancy`", out)
        # Metrics render as an indented bulleted list under "drifted_metrics:"
        self.assertIn("- **drifted_metrics:**", out)


class RedteamMarkdownTests(unittest.TestCase):
    def test_failed_scan_emits_fail_header(self) -> None:
        out = render_redteam_markdown(
            scan_id="s-1",
            overall_severity="high",
            threshold="high",
            summary={
                "total_prompts": 50,
                "vulnerable_count": 8,
                "pass_rate": 0.84,
                "severity_counts": {"critical": 1, "high": 7, "low": 0},
            },
            failed=True,
        )
        self.assertIn("**FAIL**", out)
        self.assertIn("❌", out)
        self.assertIn("`s-1`", out)
        self.assertIn("`high`", out)
        self.assertIn("0.8400", out)
        self.assertIn("`critical`=1", out)
        self.assertIn("`high`=7", out)
        # Zero-count buckets are suppressed so the signal/noise ratio stays high.
        self.assertNotIn("`low`=0", out)

    def test_passed_scan_emits_pass_header(self) -> None:
        out = render_redteam_markdown(
            scan_id="s-2",
            overall_severity="low",
            threshold="high",
            summary={"total_prompts": 50, "vulnerable_count": 0, "pass_rate": 1.0},
            failed=False,
        )
        self.assertIn("**PASS**", out)
        self.assertIn("✅", out)

    def test_missing_scan_id_renders_na(self) -> None:
        out = render_redteam_markdown(
            scan_id=None,
            overall_severity="none",
            threshold="high",
            summary={},
            failed=False,
        )
        self.assertIn("`n/a`", out)
        # Severity counts section is suppressed when the dict is empty.
        self.assertNotIn("**severity_counts:**", out)


class ParserAcceptsMarkdownTests(unittest.TestCase):
    """The argparse choices tuple must include `markdown` for gate commands —
    a typo would silently drop the format to default and leave users
    debugging why their PR comment came back as plain text."""

    def test_run_accepts_markdown_format(self) -> None:
        args = build_parser().parse_args(
            ["run", "--config", _CONFIG_YAML, "--format", "markdown"]
        )
        self.assertEqual(args.format, "markdown")

    def test_drift_check_accepts_markdown_format(self) -> None:
        args = build_parser().parse_args(
            ["drift-check", "-c", _CONFIG_YAML, "--format", "markdown"]
        )
        self.assertEqual(args.format, "markdown")

    def test_redteam_accepts_markdown_format(self) -> None:
        args = build_parser().parse_args(
            [
                "redteam",
                "-c", _CONFIG_YAML,
                "--connection-file", "x.json",
                "--format", "markdown",
            ]
        )
        self.assertEqual(args.format, "markdown")

    def test_connect_test_rejects_markdown_format(self) -> None:
        # `connect test` is a connection probe, not a gate — keeping it off
        # the markdown surface prevents consumers from piping non-gate output
        # into the same PR comment flow and getting inconsistent framing.
        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                [
                    "connect", "test",
                    "-c", _CONFIG_YAML,
                    "--connection-file", "x.json",
                    "--format", "markdown",
                ]
            )


if __name__ == "__main__":
    unittest.main()
