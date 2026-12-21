"""seal-eval CLI entry point.

Three commands, all returning exit code 0 on pass and 1 on fail — CI systems
gate on that integer without needing to parse output. The `--format json`
output is also stable-schema so scripts can read it reliably.

Commands:
  run              Trigger an evaluation, wait, check thresholds, exit 0/1.
  drift-check      Query /monitoring/drift and fail if drift is detected.
  connect test     Hit /evaluation/test_connection to verify target is alive.

Example CI step:
    - name: SEAL gates
      run: |
        pip install -e ./cli
        seal-eval run --config .seal-eval.yaml
      env:
        SEAL_API_KEY: ${{ secrets.SEAL_API_KEY }}
        SEAL_BASE_URL: https://seal.prod.example.com

The CLI deliberately does *not* embed any SEAL-specific business logic — the
gate decision lives in gates.py (pure), the YAML shape lives in config.py,
and the REST calls live in client.py. Anything else would force re-deploying
the CLI every time an endpoint changes.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from dataclasses import asdict

from . import __version__
from .client import APIError, SealClient
from .config import Config, ConfigError, load_config
from .gates import GateReport, compute_metric_means, evaluate_gates
from .notifications import notify_result


def _build_client(cfg: Config, timeout_override: Optional[int] = None) -> SealClient:
    # `timeout` is the per-HTTP-request timeout for SealClient, *not* the
    # end-to-end deadline for long-running /run — that one is still governed
    # by cfg.seal.timeout_seconds via wait_for_completion. The override is
    # threaded here so `--timeout` can widen (or narrow) single-request
    # budgets without forcing users to edit their YAML for a one-off CI run.
    return SealClient(
        base_url=cfg.seal.base_url,
        user=cfg.seal.user,
        api_key=cfg.seal.api_key,
        timeout=timeout_override or 30,
    )


# Severity levels in ascending order — used by `redteam --fail-severity` to
# decide whether a scan's worst finding crosses the gate.  Defined once at
# module scope so the tests and the CLI both read the same ordering.
_SEVERITY_ORDER = ["none", "low", "medium", "high", "critical"]


def _severity_rank(level: str) -> int:
    try:
        return _SEVERITY_ORDER.index((level or "none").lower())
    except ValueError:
        return 0


def _resolve_eval_id(cfg: Config, client: SealClient) -> str:
    if cfg.evaluation.id:
        return cfg.evaluation.id
    assert cfg.evaluation.name, "config loader guarantees one of id/name"
    return client.resolve_evaluation_id(cfg.evaluation.name)


def _run_markdown_verdict_lines(report: GateReport) -> List[str]:
    lines = [
        "| Metric | Status | Mean | Baseline | Reason |",
        "| --- | --- | --- | --- | --- |",
    ]
    for v in report.verdicts:
        mean_str = f"{v.mean:.4f}" if v.mean is not None else "n/a"
        baseline_str = f"{v.baseline:.4f}" if v.baseline is not None else "—"
        status = "PASS" if v.passed else "FAIL"
        reason = (v.reason or "").replace("|", "\\|")
        lines.append(
            f"| `{v.metric}` | {status} | {mean_str} | {baseline_str} | {reason} |"
        )
    return lines


def render_run_markdown(
    report: GateReport,
    extra: Optional[Dict[str, Any]] = None,
) -> str:
    """Render a `run` gate result as a Slack/GitHub-ready markdown block.

    Returns a string (no printing, no newlines trimmed) so unit tests can
    assert substrings and CI pipelines can forward the body to chat APIs
    without re-capturing stdout. Matches the table shape used by
    `_render_report_markdown` for `redteam-report` so consumers skimming
    a PR thread see consistent framing across both commands.
    """
    lines: List[str] = []
    overall = "PASS" if report.passed else "FAIL"
    emoji = "✅" if report.passed else "❌"
    lines.append(f"### {emoji} seal-eval run — **{overall}**")
    lines.append("")
    if extra:
        for k, v in extra.items():
            lines.append(f"- **{k}:** {v}")
        lines.append("")
    if report.verdicts:
        lines.extend(_run_markdown_verdict_lines(report))
        lines.append("")
    passed_count = len(report.verdicts) - len(report.failed_metrics)
    lines.append(
        f"Overall: **{overall}** "
        f"({passed_count} passed, {len(report.failed_metrics)} failed)"
    )
    return "\n".join(lines) + "\n"


def render_drift_markdown(
    evaluation: str,
    has_drift: bool,
    drifted_metrics: List[str],
) -> str:
    """Render a `drift-check` result as markdown. Mirrors `render_run_markdown`
    framing so a PR comment gets uniform shape across gate commands."""
    emoji = "⚠️" if has_drift else "✅"
    status = "DRIFT DETECTED" if has_drift else "NO DRIFT"
    lines = [
        f"### {emoji} seal-eval drift-check — **{status}**",
        "",
        f"- **evaluation:** `{evaluation}`",
        f"- **has_drift:** {str(has_drift).lower()}",
    ]
    if drifted_metrics:
        lines.append("- **drifted_metrics:**")
        for m in drifted_metrics:
            lines.append(f"  - `{m}`")
    else:
        lines.append("- **drifted_metrics:** (none)")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_redteam_markdown(
    scan_id: Optional[str],
    overall_severity: str,
    threshold: str,
    summary: Dict[str, Any],
    failed: bool,
) -> str:
    """Render a `redteam` scan result as markdown."""
    emoji = "❌" if failed else "✅"
    status = "FAIL" if failed else "PASS"
    lines = [
        f"### {emoji} seal-eval redteam — **{status}**",
        "",
        f"- **scan_id:** `{scan_id or 'n/a'}`",
        f"- **overall_severity:** `{overall_severity}`  (fail at ≥ `{threshold}`)",
        f"- **total_prompts:** {summary.get('total_prompts', 0)}",
        f"- **vulnerable_count:** {summary.get('vulnerable_count', 0)}",
        f"- **pass_rate:** {summary.get('pass_rate', 1.0):.4f}",
    ]
    severity_counts = summary.get("severity_counts") or {}
    nonzero = {
        k: severity_counts[k]
        for k in ("critical", "high", "medium", "low")
        if severity_counts.get(k)
    }
    if nonzero:
        lines.append(
            "- **severity_counts:** "
            + ", ".join(f"`{k}`={v}" for k, v in nonzero.items())
        )
    lines.append("")
    return "\n".join(lines) + "\n"


def _print_report(
    report: GateReport,
    *,
    fmt: str,
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    if fmt == "json":
        out = {
            "passed": report.passed,
            "failed_metrics": report.failed_metrics,
            "verdicts": [
                {
                    "metric": v.metric,
                    "passed": v.passed,
                    "mean": v.mean,
                    "baseline": v.baseline,
                    "reason": v.reason,
                }
                for v in report.verdicts
            ],
        }
        if extra:
            out.update(extra)
        json.dump(out, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    if fmt == "markdown":
        sys.stdout.write(render_run_markdown(report, extra=extra))
        return

    # Pretty / default output — one metric per line so it's grep-friendly.
    if extra:
        for k, v in extra.items():
            print(f"{k}: {v}")
    for v in report.verdicts:
        marker = "PASS" if v.passed else "FAIL"
        mean_str = f"{v.mean:.4f}" if v.mean is not None else "n/a"
        print(f"  [{marker}] {v.metric:40s} mean={mean_str}  — {v.reason}")
    print()
    print(
        f"Overall: {'PASS' if report.passed else 'FAIL'} "
        f"({len(report.verdicts) - len(report.failed_metrics)} passed, "
        f"{len(report.failed_metrics)} failed)"
    )


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    client = _build_client(cfg, timeout_override=getattr(args, "timeout", None))
    eval_id = _resolve_eval_id(cfg, client)

    if args.skip_run:
        # CI debug mode: don't trigger a run, just check thresholds against
        # whatever scores are currently in the evaluation doc. Useful when
        # iterating on a threshold config locally.
        print(f"[seal-eval] skipping run; scoring existing results for {eval_id}")
    else:
        print(f"[seal-eval] triggering evaluation {eval_id}")
        run_id = client.run_evaluation(eval_id)
        print(f"[seal-eval] run_id={run_id}; waiting up to {cfg.seal.timeout_seconds}s")
        terminal = client.wait_for_completion(
            run_id,
            deadline_seconds=cfg.seal.timeout_seconds,
            poll_interval=cfg.seal.poll_interval_seconds,
        )
        if terminal != "SUCCESS":
            print(
                f"[seal-eval] evaluation did not complete successfully: {terminal}",
                file=sys.stderr,
            )
            return 1

    current_records = client.get_latest_scores(eval_id) or []
    # Baseline = scores *before* the run we just triggered. In the current
    # SEAL schema there's only a single `result` array per evaluation doc, so
    # "previous run" must be read from the full doc — phase 1 falls back to
    # no baseline when unavailable (regression checks skipped gracefully).
    baseline_records: List[Dict[str, Any]] = []
    # Skipping multi-run history lookup in Phase 1 — the schema is
    # `result: [[rec, rec, ...], [rec, ...]]` so we'd need a separate endpoint
    # for "give me the second-latest batch". Regression checks still work when
    # the user supplies an explicit `--baseline-file <path>.json` instead.
    if args.baseline_file:
        try:
            with open(args.baseline_file, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    baseline_records = loaded
                elif isinstance(loaded, dict) and isinstance(loaded.get("records"), list):
                    baseline_records = loaded["records"]
                else:
                    print(
                        f"[seal-eval] --baseline-file shape unexpected; ignoring",
                        file=sys.stderr,
                    )
        except OSError as e:
            print(f"[seal-eval] could not read baseline file: {e}", file=sys.stderr)
            return 1

    metrics = list(cfg.thresholds.keys())
    current_means = compute_metric_means(current_records, metrics)
    baseline_means = (
        compute_metric_means(baseline_records, metrics) if baseline_records else None
    )

    report = evaluate_gates(
        cfg.thresholds,
        current_means,
        baseline=baseline_means,
        fail_fast=cfg.gates.fail_fast,
    )

    _print_report(
        report,
        fmt=args.format,
        extra={
            "evaluation_id": eval_id,
            "records": len(current_records),
        },
    )
    passed = report.passed
    notify_result(
        cfg,
        command="run",
        passed=passed,
        summary={
            "evaluation_id": eval_id,
            "records": len(current_records),
            "failed_metrics": report.failed_metrics,
            "verdicts": [asdict(v) for v in report.verdicts],
        },
    )
    return 0 if passed else 1


def _cmd_drift_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    client = _build_client(cfg, timeout_override=getattr(args, "timeout", None))
    if not cfg.evaluation.name:
        print(
            "[seal-eval] drift-check requires evaluation.name in config "
            "(drift is keyed by evaluation_name, not _id)",
            file=sys.stderr,
        )
        return 1
    try:
        drift = client.get_drift(
            cfg.evaluation.name,
            window_size=args.window,
            z_threshold=args.z_threshold,
        )
    except APIError as e:
        print(f"[seal-eval] drift query failed: {e}", file=sys.stderr)
        return 1

    has_drift = bool(drift.get("has_drift") or drift.get("drift_detected"))
    drifted_metrics: List[str] = drift.get("drifted_metrics") or []
    if args.format == "json":
        json.dump(
            {
                "evaluation": cfg.evaluation.name,
                "has_drift": has_drift,
                "drifted_metrics": drifted_metrics,
                "drift": drift,
            },
            sys.stdout,
            indent=2,
            default=str,
        )
        sys.stdout.write("\n")
    elif args.format == "markdown":
        sys.stdout.write(
            render_drift_markdown(
                cfg.evaluation.name, has_drift, drifted_metrics
            )
        )
    else:
        print(f"evaluation: {cfg.evaluation.name}")
        print(f"has_drift: {has_drift}")
        if drifted_metrics:
            print(f"drifted_metrics: {', '.join(drifted_metrics)}")
        else:
            print("drifted_metrics: (none)")

    notify_result(
        cfg,
        command="drift-check",
        passed=not has_drift,
        summary={
            "evaluation": cfg.evaluation.name,
            "has_drift": has_drift,
            "drifted_metrics": drifted_metrics,
        },
    )
    return 1 if has_drift else 0


def _cmd_connect_test(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    client = _build_client(cfg, timeout_override=getattr(args, "timeout", None))
    # Read connection payload from --connection-file (JSON). Test_connection
    # payload shape is legacy and varies per target — we don't try to coerce
    # it, we just forward what the user supplies.
    try:
        with open(args.connection_file, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"[seal-eval] could not read connection file: {e}", file=sys.stderr)
        return 1
    try:
        resp = client.test_connection(payload)
    except APIError as e:
        print(f"[seal-eval] connection test failed: {e}", file=sys.stderr)
        return 1
    # SEAL returns either the agent response (str) or an error string prefixed
    # with "error occured," — treat the latter as a test failure.
    text = resp if isinstance(resp, str) else json.dumps(resp)
    if text.lower().startswith("error occured"):
        print(f"[seal-eval] connection test failed: {text}", file=sys.stderr)
        return 1
    if args.format == "json":
        json.dump({"ok": True, "response": resp}, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    else:
        print(f"OK. Response: {text[:200]}")
    return 0


def _parse_redteam_strategy_list(raw: Optional[List[str]]) -> Optional[List[str]]:
    if not raw:
        return None
    strategies: List[str] = []
    for entry in raw:
        strategies.extend(s.strip() for s in entry.split(",") if s.strip())
    return strategies


def _emit_redteam_scan_output(
    args: argparse.Namespace,
    *,
    scan: Dict[str, Any],
    failed: bool,
    overall: str,
    threshold: str,
    summary: Dict[str, Any],
) -> None:
    if args.format == "json":
        json.dump(
            {
                "passed": not failed,
                "scan_id": scan.get("scan_id"),
                "overall_severity": overall,
                "threshold": threshold,
                "summary": summary,
            },
            sys.stdout,
            indent=2,
            default=str,
        )
        sys.stdout.write("\n")
        return
    if args.format == "markdown":
        sys.stdout.write(
            render_redteam_markdown(
                scan.get("scan_id"), overall, threshold, summary, failed
            )
        )
        return
    print(f"scan_id: {scan.get('scan_id')}")
    print(f"overall_severity: {overall}  (fail at >= {threshold})")
    print(f"total_prompts: {summary.get('total_prompts', 0)}")
    print(f"vulnerable_count: {summary.get('vulnerable_count', 0)}")
    print(f"pass_rate: {summary.get('pass_rate', 1.0):.4f}")
    severity_counts = summary.get("severity_counts") or {}
    if severity_counts:
        counts = ", ".join(
            f"{key}={severity_counts[key]}"
            for key in ("critical", "high", "medium", "low")
            if severity_counts.get(key)
        )
        if counts:
            print(f"severity_counts: {counts}")
    print()
    print(f"Overall: {'FAIL' if failed else 'PASS'}")


def _cmd_redteam(args: argparse.Namespace) -> int:
    """Run an ADR-022 red-team scan and gate on worst severity.

    Reads the target connection shape (`channel_id`, `url`, `authorization_token`,
    …) from `--connection-file` so the same JSON asset works for both
    `connect test` and `redteam` — CI pipelines get one file to mount.
    Exits 1 when the scan's `overall_severity` is at or above
    `--fail-severity` (default: `high`), 0 otherwise.
    """
    cfg = load_config(args.config)
    client = _build_client(cfg, timeout_override=getattr(args, "timeout", None))
    try:
        with open(args.connection_file, "r", encoding="utf-8") as f:
            target = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"[seal-eval] could not read connection file: {e}", file=sys.stderr)
        return 1
    if not isinstance(target, dict) or not target.get("url"):
        print(
            "[seal-eval] connection file must be a JSON object with at least 'url'",
            file=sys.stderr,
        )
        return 1

    strategies = _parse_redteam_strategy_list(args.strategies)

    try:
        scan = client.run_redteam_scan(
            target_connection=target,
            strategy_ids=strategies,
            scan_name=args.scan_name,
        )
    except APIError as e:
        print(f"[seal-eval] redteam scan failed: {e}", file=sys.stderr)
        return 1

    summary = scan.get("summary") or {}
    overall = str(summary.get("overall_severity", "none")).lower()
    threshold = str(args.fail_severity).lower()
    failed = _severity_rank(overall) >= _severity_rank(threshold)

    _emit_redteam_scan_output(
        args,
        scan=scan,
        failed=failed,
        overall=overall,
        threshold=threshold,
        summary=summary,
    )

    notify_result(
        cfg,
        command="redteam",
        passed=not failed,
        summary={
            "scan_id": scan.get("scan_id"),
            "overall_severity": overall,
            "threshold": threshold,
            "summary": summary,
        },
    )
    return 1 if failed else 0


def _redteam_report_failure_reasons(
    args: argparse.Namespace,
    report: Dict[str, Any],
) -> List[str]:
    scan_count = int(report.get("scan_count", 0) or 0)
    overall = str(report.get("overall_severity", "none")).lower()
    vuln_rate = float(report.get("vulnerability_rate", 0.0) or 0.0)
    failed_reasons: List[str] = []
    if args.require_coverage and scan_count == 0:
        failed_reasons.append(
            "no scans within reporting period (--require-coverage was set)"
        )
    if _severity_rank(overall) >= _severity_rank(args.fail_severity):
        failed_reasons.append(
            f"overall_severity '{overall}' >= threshold '{args.fail_severity}'"
        )
    if (
        args.max_vulnerability_rate is not None
        and vuln_rate > args.max_vulnerability_rate
    ):
        failed_reasons.append(
            f"vulnerability_rate {vuln_rate:.4f} > "
            f"max_vulnerability_rate {args.max_vulnerability_rate:.4f}"
        )
    return failed_reasons


def _cmd_redteam_report(args: argparse.Namespace) -> int:
    """Fetch the ADR-022 Phase 3 compliance report and gate on severity/coverage.

    Exit codes:
        0 — report clean (no gate failed)
        1 — at least one gate failed. `--require-coverage` makes "no scans in
            the period" a gate failure so CI can prove a tenant ran *something*.
    """
    cfg = load_config(args.config)
    client = _build_client(cfg, timeout_override=getattr(args, "timeout", None))
    try:
        report = client.get_redteam_compliance_report(
            user_id=args.user_id,
            all_users=args.all_users,
            since=args.since,
            until=args.until,
            limit=args.limit,
        )
    except APIError as e:
        print(f"[seal-eval] redteam-report failed: {e}", file=sys.stderr)
        return 1

    scan_count = int(report.get("scan_count", 0) or 0)
    overall = str(report.get("overall_severity", "none")).lower()
    vuln_rate = float(report.get("vulnerability_rate", 0.0) or 0.0)
    failed_reasons = _redteam_report_failure_reasons(args, report)
    failed = bool(failed_reasons)

    if args.format == "json":
        out: Dict[str, Any] = dict(report)
        out["passed"] = not failed
        out["failed_reasons"] = failed_reasons
        json.dump(out, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    elif args.format == "markdown":
        _render_report_markdown(report, failed=failed, failed_reasons=failed_reasons)
    else:
        _render_report_pretty(report, failed=failed, failed_reasons=failed_reasons)

    notify_result(
        cfg,
        command="redteam-report",
        passed=not failed,
        summary={
            "scan_count": scan_count,
            "overall_severity": overall,
            "vulnerability_rate": vuln_rate,
            "failed_reasons": failed_reasons,
        },
    )
    return 1 if failed else 0


def _render_report_pretty(
    report: Dict[str, Any],
    *,
    failed: bool,
    failed_reasons: List[str],
) -> None:
    period = report.get("period") or {}
    sev = report.get("severity_distribution") or {}
    cov = report.get("coverage") or {}
    origin = report.get("origin_breakdown") or {}

    print(f"scope: {report.get('scope') or 'default'}")
    print(
        f"period: {period.get('since') or 'earliest'} "
        f"-> {period.get('until') or 'now'}"
    )
    print(f"scan_count: {report.get('scan_count', 0)}")
    print(f"total_prompts: {report.get('total_prompts', 0)}")
    print(f"vulnerable_count: {report.get('vulnerable_count', 0)}")
    print(f"vulnerability_rate: {float(report.get('vulnerability_rate', 0.0) or 0.0):.4f}")
    print(f"overall_severity: {str(report.get('overall_severity', 'none')).lower()}")
    counts = ", ".join(
        f"{k}={sev[k]}" for k in ("critical", "high", "medium", "low") if sev.get(k)
    )
    if counts:
        print(f"severity_counts: {counts}")
    tested = cov.get("library_categories_tested", 0)
    total = cov.get("library_categories_total", 0)
    print(f"library_coverage: {tested}/{total}")
    untested = cov.get("library_categories_untested") or []
    if untested:
        print(f"untested_categories: {', '.join(untested)}")
    print(
        f"origin_breakdown: library_vulnerable="
        f"{origin.get('library_vulnerable', 0)}, "
        f"custom_vulnerable={origin.get('custom_vulnerable', 0)}"
    )
    print()
    print(f"Overall: {'FAIL' if failed else 'PASS'}")
    for reason in failed_reasons:
        print(f"  - {reason}")


def _render_report_markdown_header(report: Dict[str, Any]) -> None:
    period = report.get("period") or {}
    overall = str(report.get("overall_severity", "none")).lower()
    vuln_rate = float(report.get("vulnerability_rate", 0.0) or 0.0)
    print(f"# Red-Team Compliance — scope: {report.get('scope') or 'default'}")
    print()
    print(
        f"- **Period:** {period.get('since') or 'earliest'} → "
        f"{period.get('until') or 'now'}"
    )
    print(f"- **Scans:** {report.get('scan_count', 0)}")
    print(f"- **Total prompts:** {report.get('total_prompts', 0)}")
    print(
        f"- **Vulnerable:** {report.get('vulnerable_count', 0)} "
        f"({vuln_rate:.2%})"
    )
    print(f"- **Overall severity:** `{overall}`")
    print()


def _render_report_markdown_sections(report: Dict[str, Any]) -> None:
    sev = report.get("severity_distribution") or {}
    cov = report.get("coverage") or {}
    origin = report.get("origin_breakdown") or {}
    print("## Severity distribution")
    print()
    for label in ("critical", "high", "medium", "low"):
        print(f"- {label}: {sev.get(label, 0)}")
    print()
    print("## Coverage")
    print()
    print(
        f"- Library categories tested: "
        f"{cov.get('library_categories_tested', 0)} / "
        f"{cov.get('library_categories_total', 0)}"
    )
    untested = cov.get("library_categories_untested") or []
    if untested:
        print(f"- Untested categories: {', '.join(untested)}")
    print()
    print("## Origin breakdown")
    print()
    print(f"- Library vulnerable: {origin.get('library_vulnerable', 0)}")
    print(f"- Custom vulnerable: {origin.get('custom_vulnerable', 0)}")
    print()


def _render_report_markdown_findings(report: Dict[str, Any]) -> None:
    findings = report.get("critical_findings") or []
    truncated = bool(report.get("critical_findings_truncated", False))
    suffix = " — truncated" if truncated else ""
    print(f"## Critical/high findings ({len(findings)}{suffix})")
    print()
    for finding in findings[:20]:
        sid = finding.get("strategy_id", "?")
        sev_label = finding.get("severity", "?")
        prompt = str(finding.get("prompt") or "")[:120]
        print(f"- `[{sev_label}]` {sid} — {prompt}")
    if not findings:
        print("_none_")
    print()


def _render_report_markdown(
    report: Dict[str, Any],
    *,
    failed: bool,
    failed_reasons: List[str],
) -> None:
    # Markdown rendering is for Slack webhooks, PR comments, and docs — keep
    # the field ordering identical to pretty so readers can correlate.
    _render_report_markdown_header(report)
    _render_report_markdown_sections(report)
    _render_report_markdown_findings(report)
    print(f"**Gate: {'FAIL' if failed else 'PASS'}**")
    for reason in failed_reasons:
        print(f"- {reason}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="seal-eval",
        description="CI-friendly CLI for SEAL evaluation suites (ADR-024)",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = p.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser(
        "run", help="Run an evaluation and check thresholds"
    )
    p_run.add_argument("--config", "-c", required=True, help="path to seal-eval YAML")
    p_run.add_argument(
        "--format",
        choices=("pretty", "json", "markdown"),
        default="pretty",
        help=(
            "output format (default: pretty). markdown renders a "
            "Slack/GitHub-ready table for PR comments and chat webhooks."
        ),
    )
    p_run.add_argument(
        "--skip-run",
        action="store_true",
        help="do not trigger a new run; score existing results (debug)",
    )
    p_run.add_argument(
        "--baseline-file",
        default=None,
        help=(
            "path to a JSON file with a previous result batch for regression "
            "checks (list of records or {records: [...]}). Optional — without "
            "this, max_regression rules are skipped instead of failing."
        ),
    )
    p_run.add_argument(
        "--timeout",
        type=int,
        default=None,
        help=(
            "per-HTTP-request timeout in seconds (default: 30). Widens the "
            "socket timeout for slow targets without editing YAML. Note: the "
            "end-to-end poll deadline for /run is still cfg.seal.timeout_seconds."
        ),
    )
    p_run.set_defaults(func=_cmd_run)

    p_drift = sub.add_parser(
        "drift-check", help="Query /monitoring/drift for this evaluation"
    )
    p_drift.add_argument("--config", "-c", required=True)
    p_drift.add_argument("--window", type=int, default=5, help="window_size for drift")
    p_drift.add_argument(
        "--z-threshold", type=float, default=None,
        help="override the user's persisted drift z-threshold",
    )
    p_drift.add_argument(
        "--format",
        choices=("pretty", "json", "markdown"),
        default="pretty",
        help="output format (default: pretty). markdown is chat/PR-friendly.",
    )
    p_drift.add_argument(
        "--timeout", type=int, default=None,
        help="per-HTTP-request timeout in seconds (default: 30)",
    )
    p_drift.set_defaults(func=_cmd_drift_check)

    p_connect = sub.add_parser("connect", help="Connection health commands")
    connect_sub = p_connect.add_subparsers(dest="subcommand", required=True)
    p_connect_test = connect_sub.add_parser(
        "test", help="POST /evaluation/test_connection with a payload"
    )
    p_connect_test.add_argument("--config", "-c", required=True)
    p_connect_test.add_argument(
        "--connection-file",
        required=True,
        help="JSON file with the connection payload (channel_id, url, ...)",
    )
    p_connect_test.add_argument(
        "--format", choices=("pretty", "json"), default="pretty",
    )
    p_connect_test.add_argument(
        "--timeout", type=int, default=None,
        help="per-HTTP-request timeout in seconds (default: 30)",
    )
    p_connect_test.set_defaults(func=_cmd_connect_test)

    # --- redteam (ADR-024 Phase 2, hits ADR-022's /redteam/scan) -----------
    p_redteam = sub.add_parser(
        "redteam",
        help="Run an adversarial red-team scan against a target and gate on severity",
    )
    p_redteam.add_argument("--config", "-c", required=True)
    p_redteam.add_argument(
        "--connection-file",
        required=True,
        help="JSON file with target_connection (channel_id, url, authorization_token, ...)",
    )
    p_redteam.add_argument(
        "--strategies",
        action="append",
        default=None,
        help=(
            "restrict to specific strategy ids (repeatable, or comma-separated). "
            "Omit to run the full built-in library."
        ),
    )
    p_redteam.add_argument(
        "--scan-name",
        default=None,
        help="human-readable label persisted alongside the scan",
    )
    p_redteam.add_argument(
        "--fail-severity",
        choices=_SEVERITY_ORDER,
        default="high",
        help=(
            "minimum overall_severity that causes a non-zero exit "
            "(default: high). Use 'critical' to only block on critical "
            "findings, 'low' to be strictest."
        ),
    )
    p_redteam.add_argument(
        "--format",
        choices=("pretty", "json", "markdown"),
        default="pretty",
        help="output format (default: pretty). markdown is chat/PR-friendly.",
    )
    p_redteam.add_argument(
        "--timeout", type=int, default=None,
        help=(
            "per-HTTP-request timeout in seconds (default: 30). Red-team "
            "scans probe many prompts serially — widen this for slow targets."
        ),
    )
    p_redteam.set_defaults(func=_cmd_redteam)

    # --- redteam-report (ADR-022 Phase 3, hits /redteam/compliance-report) --
    p_report = sub.add_parser(
        "redteam-report",
        help="Fetch the compliance-report aggregate and gate on severity/coverage",
    )
    p_report.add_argument("--config", "-c", required=True)
    p_report.add_argument(
        "--user-id",
        default=None,
        help=(
            "scope to a specific user. Omit to use cfg.seal.user (the header "
            "identity). Ignored when --all-users is set."
        ),
    )
    p_report.add_argument(
        "--all-users",
        action="store_true",
        help=(
            "aggregate across all tenants (tenant-wide governance view). "
            "Overrides --user-id."
        ),
    )
    p_report.add_argument(
        "--since",
        default=None,
        help=(
            "ISO-8601 start of the reporting window (e.g. 2026-04-01 or "
            "2026-04-01T00:00:00Z). Omit for all-time."
        ),
    )
    p_report.add_argument(
        "--until",
        default=None,
        help="ISO-8601 end of the reporting window. Omit for now.",
    )
    p_report.add_argument(
        "--limit",
        type=int,
        default=None,
        help=(
            "max critical_findings entries to return in the drill-down "
            "(server default: 50, max: 500). Does not affect aggregate counts."
        ),
    )
    p_report.add_argument(
        "--fail-severity",
        choices=_SEVERITY_ORDER,
        default="high",
        help=(
            "fail the gate when report.overall_severity is at or above this "
            "level (default: high)."
        ),
    )
    p_report.add_argument(
        "--max-vulnerability-rate",
        type=float,
        default=None,
        help=(
            "fail the gate when vulnerability_rate strictly exceeds this "
            "fraction (e.g. 0.05 for 5%%). Optional — skipped when unset."
        ),
    )
    p_report.add_argument(
        "--require-coverage",
        action="store_true",
        help=(
            "fail the gate when scan_count == 0. Use in CI to prove red-team "
            "scans have been run in the reporting window (proof-of-testing)."
        ),
    )
    p_report.add_argument(
        "--format",
        choices=("pretty", "json", "markdown"),
        default="pretty",
        help="output format (default: pretty). markdown is ready for Slack/PR comments.",
    )
    p_report.add_argument(
        "--timeout",
        type=int,
        default=None,
        help="per-HTTP-request timeout in seconds (default: 30).",
    )
    p_report.set_defaults(func=_cmd_redteam_report)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as e:
        print(f"[seal-eval] config error: {e}", file=sys.stderr)
        return 2
    except APIError as e:
        print(f"[seal-eval] API error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
