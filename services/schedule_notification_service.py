"""Schedule failure notifications (ADR-014 deferred phase).

Consumes iter 64's ``schedule_history`` summary (``consecutive_failures``,
``failure_rate``, ``recent_failures``) and evaluates a per-schedule
policy to decide whether to emit a notification. Persists both the
policy configuration and the notification log so the monitoring
dashboard can render "last triggered at / which schedules are
currently alerting" without recomputing from history every time.

Module is stdlib-only and import-safe without ``apscheduler`` /
``databricks_langchain`` / NetworkX. The pure evaluator takes a
history-summary dict (the shape produced by
``schedule_history_service.default_summarize_history``) plus a policy
dict so it can be exercised without a Mongo connection.
"""
from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from services.schedule_history_service import (
    ScheduleHistoryService,
    VALID_KINDS,
    _iso,
    _to_utc,
)

__all__ = [
    "default_evaluate_failure_policy",
    "ScheduleNotificationService",
    "VALID_SEVERITIES",
    "PolicyThresholdConfig",
    "PolicyNotificationConfig",
]


VALID_SEVERITIES = ("info", "warning", "critical")
_DEFAULT_SEVERITY = "warning"


@dataclass
class PolicyThresholdConfig:
    consecutive_failures_threshold: Any = None
    failure_rate_threshold: Any = None
    horizon_hours: Any = None
    cooldown_minutes: Any = 0
    min_sample_size: Any = 1


@dataclass
class PolicyNotificationConfig:
    channels: Any = None
    default_severity: Any = None
    severity_map: Any = None


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _coerce_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def _coerce_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None:
        return default
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _policy_inactive_result(empty_metrics: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "triggered": False, "severity": None, "reasons": [],
        "suppressed": True, "suppressed_reason": reason,
        "cooldown_minutes_remaining": None, "metrics": dict(empty_metrics),
    }


def _build_policy_metrics(summary: Dict[str, Any]) -> Dict[str, Any]:
    consec = _coerce_int(summary.get("consecutive_failures"), default=0) or 0
    fail_count = _coerce_int(summary.get("failure_count"), default=0) or 0
    considered = _coerce_int(summary.get("considered_count"), default=0) or 0
    success_rate = _coerce_float(summary.get("success_rate"))
    failure_rate: Optional[float] = None
    if considered > 0:
        failure_rate = round(fail_count / considered, 6)
    return {
        "consecutive_failures": consec,
        "failure_count": fail_count,
        "total_considered": considered,
        "success_rate": success_rate,
        "failure_rate": failure_rate,
    }


def _evaluate_policy_thresholds(
    policy: Dict[str, Any],
    metrics: Dict[str, Any],
    severity_map: Dict[str, str],
    default_severity: str,
) -> Tuple[List[str], List[str]]:
    reasons: List[str] = []
    severities: List[str] = []
    consec = metrics["consecutive_failures"] or 0
    considered = metrics["total_considered"] or 0
    failure_rate = metrics["failure_rate"]
    consec_threshold = _coerce_int(policy.get("consecutive_failures_threshold"))
    failure_rate_threshold = _coerce_float(policy.get("failure_rate_threshold"))
    min_sample_size = _coerce_int(policy.get("min_sample_size"), default=1) or 1

    if consec_threshold is not None and consec_threshold > 0 and consec >= consec_threshold:
        reasons.append(
            f"consecutive_failures {consec} >= threshold {consec_threshold}"
        )
        severities.append(severity_map.get("consecutive_failures", default_severity))

    if (
        failure_rate_threshold is not None
        and failure_rate_threshold > 0.0
        and considered >= min_sample_size
        and failure_rate is not None
        and failure_rate >= failure_rate_threshold
    ):
        reasons.append(
            f"failure_rate {failure_rate:.4f} >= threshold {failure_rate_threshold:.4f} "
            f"over {considered} runs"
        )
        severities.append(severity_map.get("failure_rate", default_severity))
    return reasons, severities


def _check_policy_cooldown(
    policy: Dict[str, Any],
    *,
    now_dt: dt.datetime,
    last_notification_at: Any,
    triggered: bool,
) -> Tuple[bool, Optional[str], Optional[float]]:
    cooldown_minutes = _coerce_float(policy.get("cooldown_minutes"), default=0.0) or 0.0
    if not triggered or cooldown_minutes <= 0:
        return False, None, None
    last_dt = _to_utc(last_notification_at) if last_notification_at is not None else None
    if last_dt is None:
        return False, None, None
    elapsed = (now_dt - last_dt).total_seconds() / 60.0
    if elapsed >= cooldown_minutes:
        return False, None, None
    return True, "cooldown_active", round(cooldown_minutes - elapsed, 3)


def _parse_policy_severity_config(
    policy: Dict[str, Any],
) -> Tuple[Dict[str, str], str]:
    severity_map: Dict[str, str] = {}
    severity_map_raw = policy.get("severity_map")
    if isinstance(severity_map_raw, dict):
        for k, v in severity_map_raw.items():
            if isinstance(v, str) and v.strip().lower() in VALID_SEVERITIES:
                severity_map[str(k).strip()] = v.strip().lower()
    default_severity_raw = policy.get("default_severity")
    if isinstance(default_severity_raw, str) and default_severity_raw.strip().lower() in VALID_SEVERITIES:
        default_severity = default_severity_raw.strip().lower()
    else:
        default_severity = _DEFAULT_SEVERITY
    return severity_map, default_severity


def _highest_policy_severity(severities: List[str]) -> Optional[str]:
    if not severities:
        return None
    order = {s: i for i, s in enumerate(VALID_SEVERITIES)}
    return max(severities, key=lambda s: order.get(s, 0))


def default_evaluate_failure_policy(
    summary: Any,
    policy: Any,
    *,
    now: Optional[dt.datetime] = None,
    last_notification_at: Any = None,
) -> Dict[str, Any]:
    """Decide whether a policy should fire given a history summary.

    Returns::

        {
            "triggered": bool,
            "severity": "info" | "warning" | "critical" | None,
            "reasons": [str, ...],
            "suppressed": bool,
            "suppressed_reason": None | "cooldown_active" | "policy_inactive" | "summary_missing",
            "cooldown_minutes_remaining": float | None,
            "metrics": {
                "consecutive_failures": int | None,
                "failure_count": int | None,
                "total_considered": int | None,
                "success_rate": float | None,
                "failure_rate": float | None,
            },
        }

    A policy with no thresholds (neither ``consecutive_failures_threshold``
    nor ``failure_rate_threshold``) never triggers — operators use
    this to deliberately disable a policy without deleting it.
    """
    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    empty_metrics = {
        "consecutive_failures": None,
        "failure_count": None,
        "total_considered": None,
        "success_rate": None,
        "failure_rate": None,
    }

    if not isinstance(policy, dict):
        return _policy_inactive_result(empty_metrics, "policy_inactive")
    if policy.get("active") is False:
        return _policy_inactive_result(empty_metrics, "policy_inactive")

    if not isinstance(summary, dict):
        return _policy_inactive_result(empty_metrics, "summary_missing")

    metrics = _build_policy_metrics(summary)
    severity_map, default_severity = _parse_policy_severity_config(policy)

    reasons, severities = _evaluate_policy_thresholds(
        policy, metrics, severity_map, default_severity,
    )
    triggered = len(reasons) > 0
    suppressed, suppressed_reason, cooldown_remaining = _check_policy_cooldown(
        policy, now_dt=now_dt, last_notification_at=last_notification_at, triggered=triggered,
    )

    severity = _highest_policy_severity(severities)

    return {
        "triggered": triggered,
        "severity": severity if triggered else None,
        "reasons": reasons,
        "suppressed": suppressed,
        "suppressed_reason": suppressed_reason,
        "cooldown_minutes_remaining": cooldown_remaining,
        "metrics": metrics,
    }


def _validate_policy_thresholds(
    consecutive_failures_threshold: Any,
    failure_rate_threshold: Any,
    horizon_hours: Any,
    cooldown_minutes: Any,
    min_sample_size: Any,
) -> Tuple[Optional[int], Optional[float], Optional[int], float, int]:
    consec = _coerce_int(consecutive_failures_threshold)
    rate = _coerce_float(failure_rate_threshold)
    if consec is None and rate is None:
        raise ValueError(
            "at least one of consecutive_failures_threshold or "
            "failure_rate_threshold must be supplied"
        )
    if consec is not None and consec <= 0:
        raise ValueError("consecutive_failures_threshold must be positive")
    if rate is not None and not (0.0 < rate <= 1.0):
        raise ValueError("failure_rate_threshold must be in (0, 1]")

    horizon = _coerce_int(horizon_hours)
    if horizon is not None and horizon <= 0:
        raise ValueError("horizon_hours must be positive when supplied")

    cooldown = _coerce_float(cooldown_minutes, default=0.0) or 0.0
    if cooldown < 0:
        raise ValueError("cooldown_minutes must be non-negative")

    min_sample = _coerce_int(min_sample_size, default=1) or 1
    if min_sample <= 0:
        raise ValueError("min_sample_size must be positive")
    return consec, rate, horizon, cooldown, min_sample


def _resolve_policy_threshold_config(
    threshold_config: Optional[PolicyThresholdConfig],
    legacy_kwargs: Dict[str, Any],
) -> PolicyThresholdConfig:
    if threshold_config is not None:
        return threshold_config
    return PolicyThresholdConfig(
        consecutive_failures_threshold=legacy_kwargs.get(
            "consecutive_failures_threshold"
        ),
        failure_rate_threshold=legacy_kwargs.get("failure_rate_threshold"),
        horizon_hours=legacy_kwargs.get("horizon_hours"),
        cooldown_minutes=legacy_kwargs.get("cooldown_minutes", 0),
        min_sample_size=legacy_kwargs.get("min_sample_size", 1),
    )


def _resolve_policy_notification_config(
    notification_config: Optional[PolicyNotificationConfig],
    legacy_kwargs: Dict[str, Any],
) -> PolicyNotificationConfig:
    if notification_config is not None:
        return notification_config
    return PolicyNotificationConfig(
        channels=legacy_kwargs.get("channels"),
        default_severity=legacy_kwargs.get("default_severity"),
        severity_map=legacy_kwargs.get("severity_map"),
    )


def _normalize_policy_channels(channels: Any) -> List[str]:
    channels_list: List[str] = []
    if not isinstance(channels, (list, tuple, set)):
        return channels_list
    for channel in channels:
        if isinstance(channel, str) and channel.strip():
            channels_list.append(channel.strip().lower())
    return channels_list


def _normalize_policy_severity(
    default_severity: Any,
    severity_map: Any,
) -> tuple[str, Dict[str, str]]:
    sev_clean: Dict[str, str] = {}
    if isinstance(severity_map, dict):
        for key, value in severity_map.items():
            if isinstance(value, str) and value.strip().lower() in VALID_SEVERITIES:
                sev_clean[str(key).strip()] = value.strip().lower()
    default_sev = _DEFAULT_SEVERITY
    if (
        isinstance(default_severity, str)
        and default_severity.strip().lower() in VALID_SEVERITIES
    ):
        default_sev = default_severity.strip().lower()
    return default_sev, sev_clean


def _coerce_list_limit(limit: Any, *, default: int = 100, max_limit: int = 1000) -> int:
    try:
        limit_n = int(limit)
    except (TypeError, ValueError):
        limit_n = default
    if limit_n <= 0:
        limit_n = default
    if limit_n > max_limit:
        limit_n = max_limit
    return limit_n


class ScheduleNotificationService:
    """Persist policies + notification log, evaluate a policy against
    the current schedule history."""

    DEFAULT_POLICY_COLLECTION = "schedule_policies"
    DEFAULT_NOTIFICATION_COLLECTION = "schedule_notifications"

    def __init__(
        self,
        db=None,
        *,
        policy_collection_name: Optional[str] = None,
        notification_collection_name: Optional[str] = None,
        history_service: Optional[ScheduleHistoryService] = None,
    ):
        self.policy_collection_name = (
            policy_collection_name or self.DEFAULT_POLICY_COLLECTION
        )
        self.notification_collection_name = (
            notification_collection_name or self.DEFAULT_NOTIFICATION_COLLECTION
        )
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db
        self._history = history_service or ScheduleHistoryService(db=self._db)

    @property
    def db(self):
        return self._db

    def _policies(self):
        return self._db.get_collection(self.policy_collection_name)

    def _notifications(self):
        return self._db.get_collection(self.notification_collection_name)

    # -------------------- policy lifecycle --------------------

    def save_policy(
        self,
        *,
        schedule_id: Any,
        kind: Any,
        user_name: Any = None,
        active: Any = True,
        policy_id: Optional[str] = None,
        now: Optional[dt.datetime] = None,
        threshold_config: Optional[PolicyThresholdConfig] = None,
        notification_config: Optional[PolicyNotificationConfig] = None,
        **legacy_kwargs: Any,
    ) -> Dict[str, Any]:
        threshold_config = _resolve_policy_threshold_config(
            threshold_config, legacy_kwargs,
        )
        notification_config = _resolve_policy_notification_config(
            notification_config, legacy_kwargs,
        )

        consecutive_failures_threshold = threshold_config.consecutive_failures_threshold
        failure_rate_threshold = threshold_config.failure_rate_threshold
        horizon_hours = threshold_config.horizon_hours
        cooldown_minutes = threshold_config.cooldown_minutes
        min_sample_size = threshold_config.min_sample_size
        channels = notification_config.channels
        default_severity = notification_config.default_severity
        severity_map = notification_config.severity_map

        if _blank(schedule_id):
            raise ValueError("schedule_id must be a non-blank string")
        kind_str = str(kind).strip().lower() if isinstance(kind, str) else ""
        if kind_str not in VALID_KINDS:
            raise ValueError(f"kind must be one of {VALID_KINDS}")

        consec, rate, horizon, cooldown, min_sample = _validate_policy_thresholds(
            consecutive_failures_threshold,
            failure_rate_threshold,
            horizon_hours,
            cooldown_minutes,
            min_sample_size,
        )

        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        channels_list = _normalize_policy_channels(channels)
        default_sev, sev_clean = _normalize_policy_severity(
            default_severity, severity_map,
        )

        pid = policy_id or str(uuid.uuid4())
        policy_doc: Dict[str, Any] = {
            "policy_id": pid,
            "schedule_id": str(schedule_id).strip(),
            "kind": kind_str,
            "consecutive_failures_threshold": consec,
            "failure_rate_threshold": rate,
            "horizon_hours": horizon,
            "cooldown_minutes": cooldown,
            "min_sample_size": min_sample,
            "channels": channels_list,
            "default_severity": default_sev,
            "severity_map": sev_clean,
            "active": bool(active) if active is not None else True,
            "updated_at": _iso(now_dt),
        }
        if not _blank(user_name):
            policy_doc["user_name"] = str(user_name).strip()

        col = self._policies()
        existing = col.find_one({"policy_id": pid})
        if existing is not None:
            col.update_one({"policy_id": pid}, {"$set": policy_doc})
            upserted = False
        else:
            policy_doc["created_at"] = _iso(now_dt)
            col.insert_one(policy_doc)
            upserted = True

        stored = col.find_one({"policy_id": pid}) or policy_doc
        clean = {k: v for k, v in stored.items() if k != "_id"}
        return {"policy": clean, "created": upserted}

    def list_policies(
        self,
        *,
        schedule_id: Optional[str] = None,
        kind: Optional[str] = None,
        user_name: Optional[str] = None,
        active: Optional[bool] = None,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(schedule_id):
            query["schedule_id"] = str(schedule_id).strip()
        if not _blank(kind):
            kk = str(kind).strip().lower()
            if kk not in VALID_KINDS:
                raise ValueError(f"kind must be one of {VALID_KINDS}")
            query["kind"] = kk
        if not _blank(user_name):
            query["user_name"] = str(user_name).strip()
        if active is not None:
            query["active"] = bool(active)

        docs: List[Dict[str, Any]] = []
        for doc in self._policies().find(query):
            docs.append({k: v for k, v in doc.items() if k != "_id"})
        docs.sort(key=lambda d: d.get("updated_at") or "", reverse=True)
        return {"policies": docs, "count": len(docs)}

    def delete_policy(self, policy_id: str) -> Dict[str, Any]:
        if _blank(policy_id):
            raise ValueError("policy_id must be a non-blank string")
        res = self._policies().delete_one({"policy_id": policy_id})
        return {"deleted": getattr(res, "deleted_count", 0) > 0, "policy_id": policy_id}

    # -------------------- evaluation --------------------

    def _load_policy(
        self,
        *,
        policy_id: Optional[str],
        schedule_id: Optional[str],
        kind: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        col = self._policies()
        if not _blank(policy_id):
            doc = col.find_one({"policy_id": policy_id})
            return dict(doc) if doc else None
        if _blank(schedule_id) or _blank(kind):
            raise ValueError("either policy_id, or (schedule_id + kind), is required")
        kk = str(kind).strip().lower()
        if kk not in VALID_KINDS:
            raise ValueError(f"kind must be one of {VALID_KINDS}")
        doc = col.find_one({"schedule_id": str(schedule_id).strip(), "kind": kk})
        return dict(doc) if doc else None

    def _last_notification_at(self, policy_id: str) -> Optional[str]:
        col = self._notifications()
        latest: Optional[str] = None
        for doc in col.find({"policy_id": policy_id}):
            ts = doc.get("triggered_at")
            if not isinstance(ts, str):
                continue
            if latest is None or ts > latest:
                latest = ts
        return latest

    def evaluate(
        self,
        *,
        policy_id: Optional[str] = None,
        schedule_id: Optional[str] = None,
        kind: Optional[str] = None,
        dry_run: bool = False,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        policy = self._load_policy(
            policy_id=policy_id, schedule_id=schedule_id, kind=kind,
        )
        if policy is None:
            return {
                "evaluated": False,
                "policy_missing": True,
                "triggered": False,
                "notification": None,
                "policy_id": policy_id,
                "schedule_id": schedule_id,
                "kind": kind,
            }

        summary = self._history.summarize(
            schedule_id=policy.get("schedule_id"),
            kind=policy.get("kind"),
            horizon_hours=policy.get("horizon_hours"),
            now=now_dt,
        )

        last_at = self._last_notification_at(policy["policy_id"])
        verdict = default_evaluate_failure_policy(
            summary, policy, now=now_dt, last_notification_at=last_at,
        )

        notification: Optional[Dict[str, Any]] = None
        if verdict["triggered"] and not verdict["suppressed"] and not dry_run:
            notification = {
                "notification_id": str(uuid.uuid4()),
                "policy_id": policy["policy_id"],
                "schedule_id": policy["schedule_id"],
                "kind": policy["kind"],
                "triggered_at": _iso(now_dt),
                "severity": verdict["severity"],
                "reasons": list(verdict["reasons"]),
                "channels": list(policy.get("channels") or []),
                "metrics": dict(verdict["metrics"]),
                "summary_snapshot": {
                    "considered_count": summary.get("considered_count"),
                    "success_count": summary.get("success_count"),
                    "failure_count": summary.get("failure_count"),
                    "success_rate": summary.get("success_rate"),
                    "consecutive_failures": summary.get("consecutive_failures"),
                    "last_success_at": summary.get("last_success_at"),
                    "last_failure_at": summary.get("last_failure_at"),
                },
            }
            if policy.get("user_name"):
                notification["user_name"] = policy["user_name"]
            self._notifications().insert_one(dict(notification))

        return {
            "evaluated": True,
            "policy_missing": False,
            "triggered": verdict["triggered"],
            "suppressed": verdict["suppressed"],
            "suppressed_reason": verdict["suppressed_reason"],
            "cooldown_minutes_remaining": verdict["cooldown_minutes_remaining"],
            "severity": verdict["severity"],
            "reasons": verdict["reasons"],
            "metrics": verdict["metrics"],
            "policy_id": policy["policy_id"],
            "schedule_id": policy["schedule_id"],
            "kind": policy["kind"],
            "last_notification_at": last_at,
            "notification": notification,
            "dry_run": bool(dry_run),
        }

    # -------------------- notification log --------------------

    def _build_notifications_query(
        self,
        *,
        schedule_id: Optional[str],
        policy_id: Optional[str],
        kind: Optional[str],
        severity: Optional[str],
        since: Any,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(schedule_id):
            query["schedule_id"] = str(schedule_id).strip()
        if not _blank(policy_id):
            query["policy_id"] = str(policy_id).strip()
        if not _blank(kind):
            kk = str(kind).strip().lower()
            if kk not in VALID_KINDS:
                raise ValueError(f"kind must be one of {VALID_KINDS}")
            query["kind"] = kk
        if not _blank(severity):
            ss = str(severity).strip().lower()
            if ss not in VALID_SEVERITIES:
                raise ValueError(f"severity must be one of {VALID_SEVERITIES}")
            query["severity"] = ss
        since_dt = _to_utc(since) if since is not None else None
        if since_dt is not None:
            query["triggered_at"] = {"$gte": _iso(since_dt)}
        return query

    def list_notifications(
        self,
        *,
        schedule_id: Optional[str] = None,
        policy_id: Optional[str] = None,
        kind: Optional[str] = None,
        severity: Optional[str] = None,
        since: Any = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        query = self._build_notifications_query(
            schedule_id=schedule_id,
            policy_id=policy_id,
            kind=kind,
            severity=severity,
            since=since,
        )
        limit_n = _coerce_list_limit(limit)

        cursor = self._notifications().find(query)
        try:
            cursor = cursor.sort("triggered_at", -1).limit(limit_n)
        except Exception:  # pragma: no cover
            pass
        out: List[Dict[str, Any]] = []
        for doc in cursor:
            clean = {k: v for k, v in doc.items() if k != "_id"}
            if "_id" in doc:
                clean["_id"] = str(doc["_id"])
            out.append(clean)
        return {"notifications": out, "count": len(out)}
