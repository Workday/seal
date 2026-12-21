"""YAML config loader for seal-eval.

A CI config shape (`eval-config.yaml`):

    seal:
      base_url: http://localhost:8004     # or $SEAL_BASE_URL
      user: ci.example.invalid            # x-forwarded-preferred-username header
      api_key_env: SEAL_API_KEY           # optional: bearer token from env
      timeout_seconds: 900                # poll deadline for run commands

    evaluation:
      id: "66c1abc..."                    # evaluation _id  (preferred)
      name: "my-eval"                     # fallback: looked up by name if id missing

    thresholds:
      accuracy_correctness_deepeval:
        min: 0.80
      answer_relevancy:
        min: 0.75
        max_regression: 0.05              # fail if drop > 5% vs previous run
      hallucination:
        max: 0.15

    gates:
      fail_fast: false                    # report all failures; still exit 1 if any

Reasons this loader is hand-rolled rather than pydantic:
- zero third-party dep beyond PyYAML keeps the install step for CI a single
  `pip install seal-eval` with no transitive explosion.
- a CI tool that dies at YAML-load time with an unhelpful `ValidationError`
  frustrates pipelines; we want "which key is wrong, at which path" errors.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

try:
    import yaml  # type: ignore
except Exception as exc:  # pragma: no cover - surfaced at CLI start
    raise RuntimeError(
        "PyYAML is required. Install with `pip install pyyaml`."
    ) from exc


_ENV_VAR_RE = re.compile(r"\$\{([A-Z_][A-Z0-9_]*)\}|\$([A-Z_][A-Z0-9_]*)")


class ConfigError(ValueError):
    """Raised when the YAML config is malformed or missing required keys."""


@dataclass
class ThresholdRule:
    """Per-metric threshold. Any field can be None; the rule is applied only for
    the fields that are set, so users can mix absolute and regression checks."""
    metric: str
    min: Optional[float] = None
    max: Optional[float] = None
    max_regression: Optional[float] = None  # absolute drop vs previous run


@dataclass
class SealConfig:
    base_url: str = "http://localhost:8004"
    user: str = "ci.example.invalid"
    api_key: Optional[str] = None
    timeout_seconds: int = 900
    poll_interval_seconds: float = 3.0


@dataclass
class EvalConfig:
    id: Optional[str] = None
    name: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.id and not self.name:
            raise ConfigError(
                "evaluation.id or evaluation.name must be set in the config"
            )


@dataclass
class GatesConfig:
    fail_fast: bool = False


@dataclass
class WebhookConfig:
    """One webhook destination.

    `on` is the list of gate outcomes that fire the webhook; defaults to both
    `pass` and `fail` because the typical CI chat channel wants a visible
    "gate green" message as much as a red one. Shrink to `["fail"]` for
    noise-sensitive channels.
    """
    url: str
    on: tuple = ("pass", "fail")
    timeout_seconds: float = 10.0
    # Arbitrary headers (auth tokens, signature secrets) forwarded verbatim.
    headers: Dict[str, str] = field(default_factory=dict)


@dataclass
class NotificationsConfig:
    webhooks: list = field(default_factory=list)


@dataclass
class Config:
    seal: SealConfig = field(default_factory=SealConfig)
    evaluation: EvalConfig = field(default_factory=lambda: EvalConfig(name="default"))
    thresholds: Dict[str, ThresholdRule] = field(default_factory=dict)
    gates: GatesConfig = field(default_factory=GatesConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)


def _expand_env(value: Any) -> Any:
    """Recursively expand ${VAR} / $VAR in string values against os.environ.
    Missing variables resolve to an empty string — CI systems often use this
    pattern to disable fields conditionally."""
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            name = m.group(1) or m.group(2)
            return os.environ.get(name, "")
        return _ENV_VAR_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _parse_thresholds(raw: Any) -> Dict[str, ThresholdRule]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError("thresholds must be a mapping of metric -> rule")
    out: Dict[str, ThresholdRule] = {}
    for metric, rule in raw.items():
        if not isinstance(rule, dict):
            raise ConfigError(
                f"thresholds.{metric} must be a mapping (got {type(rule).__name__})"
            )
        allowed = {"min", "max", "max_regression"}
        unknown = set(rule) - allowed
        if unknown:
            raise ConfigError(
                f"thresholds.{metric}: unknown keys {sorted(unknown)} "
                f"(allowed: {sorted(allowed)})"
            )
        if not rule:
            raise ConfigError(
                f"thresholds.{metric} must declare at least one of "
                f"{sorted(allowed)}"
            )
        out[metric] = ThresholdRule(
            metric=metric,
            min=_coerce_float(rule.get("min"), f"thresholds.{metric}.min"),
            max=_coerce_float(rule.get("max"), f"thresholds.{metric}.max"),
            max_regression=_coerce_float(
                rule.get("max_regression"), f"thresholds.{metric}.max_regression"
            ),
        )
    return out


def _coerce_float(value: Any, path: str) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{path} must be a number, got {value!r}") from exc


def _parse_seal_config(seal_raw: Any) -> SealConfig:
    if not isinstance(seal_raw, dict):
        raise ConfigError("seal section must be a mapping")
    api_key = seal_raw.get("api_key")
    api_key_env = seal_raw.get("api_key_env")
    if not api_key and api_key_env:
        api_key = os.environ.get(api_key_env)
    return SealConfig(
        base_url=str(seal_raw.get("base_url") or "http://localhost:8004"),
        user=str(seal_raw.get("user") or "ci.example.invalid"),
        api_key=api_key or None,
        timeout_seconds=int(seal_raw.get("timeout_seconds") or 900),
        poll_interval_seconds=float(seal_raw.get("poll_interval_seconds") or 3.0),
    )


def _parse_eval_config(eval_raw: Any) -> EvalConfig:
    if not isinstance(eval_raw, dict):
        raise ConfigError("evaluation section must be a mapping")
    return EvalConfig(
        id=(str(eval_raw["id"]) if eval_raw.get("id") else None),
        name=(str(eval_raw["name"]) if eval_raw.get("name") else None),
    )


def load_config(path: str | Path) -> Config:
    """Load and validate the YAML config. Env vars are expanded before parsing
    so `${SEAL_BASE_URL}` works for CI secret injection."""
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"config file not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict):
        raise ConfigError(f"config root must be a mapping, got {type(raw).__name__}")
    raw = _expand_env(raw)

    seal = _parse_seal_config(raw.get("seal") or {})
    evaluation = _parse_eval_config(raw.get("evaluation") or {})

    thresholds = _parse_thresholds(raw.get("thresholds"))

    gates_raw = raw.get("gates") or {}
    if not isinstance(gates_raw, dict):
        raise ConfigError("gates section must be a mapping")
    gates = GatesConfig(fail_fast=bool(gates_raw.get("fail_fast", False)))

    notifications = _parse_notifications(raw.get("notifications"))

    return Config(
        seal=seal,
        evaluation=evaluation,
        thresholds=thresholds,
        gates=gates,
        notifications=notifications,
    )


_ALLOWED_WEBHOOK_EVENTS = ("pass", "fail")


def _normalize_webhook_entry_keys(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        ("on" if key is True else "off" if key is False else key): value
        for key, value in entry.items()
    }


def _parse_webhook_on_events(on_raw: Any, path: str) -> tuple:
    if on_raw is None:
        return tuple(_ALLOWED_WEBHOOK_EVENTS)
    if not isinstance(on_raw, (list, tuple)):
        raise ConfigError(
            f"{path}.on must be a list of event names "
            f"(any of {list(_ALLOWED_WEBHOOK_EVENTS)})"
        )
    invalid = [event for event in on_raw if event not in _ALLOWED_WEBHOOK_EVENTS]
    if invalid:
        raise ConfigError(
            f"{path}.on contains unknown events {invalid} "
            f"(allowed: {list(_ALLOWED_WEBHOOK_EVENTS)})"
        )
    if not on_raw:
        raise ConfigError(
            f"{path}.on must contain at least one of "
            f"{list(_ALLOWED_WEBHOOK_EVENTS)}"
        )
    return tuple(on_raw)


def _parse_webhook_entry(entry: Any, path: str) -> WebhookConfig:
    if not isinstance(entry, dict):
        raise ConfigError(f"{path} must be a mapping")
    entry = _normalize_webhook_entry_keys(entry)
    allowed = {"url", "on", "timeout_seconds", "headers"}
    extra = set(entry) - allowed
    if extra:
        raise ConfigError(
            f"{path}: unknown keys {sorted(extra)} (allowed: {sorted(allowed)})"
        )
    url = entry.get("url")
    if not isinstance(url, str) or not url.strip():
        raise ConfigError(f"{path}.url must be a non-empty string")

    on = _parse_webhook_on_events(entry.get("on"), path)
    timeout = entry.get("timeout_seconds")
    timeout_val = 10.0 if timeout is None else _coerce_float(
        timeout, f"{path}.timeout_seconds"
    ) or 10.0
    headers_raw = entry.get("headers") or {}
    if not isinstance(headers_raw, dict):
        raise ConfigError(f"{path}.headers must be a mapping")
    headers = {str(key): str(value) for key, value in headers_raw.items()}
    return WebhookConfig(
        url=url.strip(),
        on=on,
        timeout_seconds=timeout_val,
        headers=headers,
    )


def _parse_notifications(raw: Any) -> NotificationsConfig:
    """Parse the optional `notifications` section.

    Each webhook requires a non-empty `url` (after env-var expansion);
    `on` accepts a subset of {"pass", "fail"} and defaults to both so the
    channel sees the green gate as loudly as the red one. Unknown keys
    raise ConfigError with the offending path so CI logs point at the typo.
    """
    if raw is None:
        return NotificationsConfig()
    if not isinstance(raw, dict):
        raise ConfigError("notifications must be a mapping")

    unknown = set(raw) - {"webhooks"}
    if unknown:
        raise ConfigError(
            f"notifications: unknown keys {sorted(unknown)} (allowed: ['webhooks'])"
        )

    webhooks_raw = raw.get("webhooks") or []
    if not isinstance(webhooks_raw, list):
        raise ConfigError("notifications.webhooks must be a list")

    webhooks: list = []
    for idx, entry in enumerate(webhooks_raw):
        path = f"notifications.webhooks[{idx}]"
        webhooks.append(_parse_webhook_entry(entry, path))
    return NotificationsConfig(webhooks=webhooks)
