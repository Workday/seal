"""
Alert Service for SEAL Eval Platform (ADR-007 + ADR-012)
Handles webhook dispatch, alert logging to MongoDB, alert history retrieval,
and lifecycle management (acknowledgment, resolution, escalation, cooldown).
"""

from typing import Dict, Any, List, Optional
from datetime import timedelta
from core.time_utils import utc_now
from bson import ObjectId
import logging
import requests

logger = logging.getLogger(__name__)

ALERT_STATUS_OPEN = "open"
ALERT_STATUS_ACKNOWLEDGED = "acknowledged"
ALERT_STATUS_RESOLVED = "resolved"
ALERT_STATUS_ESCALATED = "escalated"


class AlertService:
    """Service for sending, logging, and retrieving alerts."""

    def __init__(self, db):
        """
        Args:
            db: MongoDB instance (has get_collection method)
        """
        self.db = db
        self.alerts_collection = db.get_collection("alerts")

    def send_webhook(self, url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Send an alert via HTTP POST to a webhook URL.

        Args:
            url: Webhook endpoint URL.
            payload: JSON-serialisable payload dict.

        Returns:
            Dict with status_code and response body or error.
        """
        try:
            response = requests.post(
                url,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=10,
            )
            return {
                "status": "sent",
                "status_code": response.status_code,
                "response": response.text[:500],
            }
        except requests.exceptions.Timeout:
            logger.error("Webhook timeout for URL: %s", url)
            return {"status": "error", "error": "timeout"}
        except requests.exceptions.ConnectionError as e:
            logger.error("Webhook connection error for URL %s: %s", url, e)
            return {"status": "error", "error": "connection_error"}
        except Exception as e:
            logger.error("Webhook error for URL %s: %s", url, e)
            return {"status": "error", "error": str(e)}

    def log_alert(self, alert: Dict[str, Any]) -> str:
        """
        Log an alert to the MongoDB alerts collection.

        Args:
            alert: Alert document to store.

        Returns:
            Inserted document ID as string.
        """
        if "timestamp" not in alert:
            alert["timestamp"] = utc_now()
        alert.setdefault("status", ALERT_STATUS_OPEN)
        alert.setdefault("escalation_count", 0)

        result = self.alerts_collection.insert_one(alert)
        logger.info(
            "Alert logged [%s]: %s",
            alert.get("alert_type", "unknown"),
            alert.get("details", {}).get("policy_name", "N/A"),
        )
        return str(result.inserted_id)

    def get_alert_history(
        self,
        time_range: int = 24,
        alert_type: Optional[str] = None,
        severity: Optional[str] = None,
        evaluation_name: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[dict]:
        """
        Retrieve past alerts from MongoDB.

        Args:
            time_range: Number of hours to look back (default 24).
            alert_type: Optional filter (e.g. "policy_violation", "drift_detected").
            severity: Optional severity filter.
            evaluation_name: Optional evaluation name filter.
            status: Optional status filter (open, acknowledged, resolved, escalated).
            limit: Maximum number of alerts to return.

        Returns:
            List of alert documents (with stringified _id for lifecycle actions).
        """
        cutoff = utc_now() - timedelta(hours=time_range)
        query: Dict[str, Any] = {"timestamp": {"$gte": cutoff}}

        if alert_type:
            query["alert_type"] = alert_type
        if severity:
            query["severity"] = severity
        if evaluation_name:
            query["evaluation_name"] = evaluation_name
        if status:
            query["status"] = status

        alerts = list(
            self.alerts_collection.find(query)
            .sort("timestamp", -1)
            .limit(limit)
        )
        for alert in alerts:
            alert["_id"] = str(alert["_id"])
            alert.setdefault("status", ALERT_STATUS_OPEN)
        return alerts

    # ------------------------------------------------------------------
    # Lifecycle management: acknowledge / resolve
    # ------------------------------------------------------------------

    def _update_alert(self, alert_id: str, update: Dict[str, Any]) -> Optional[dict]:
        try:
            oid = ObjectId(alert_id)
        except Exception:
            logger.error("Invalid alert_id: %s", alert_id)
            return None
        result = self.alerts_collection.find_one_and_update(
            {"_id": oid},
            {"$set": update},
            return_document=True,
        )
        if result:
            result["_id"] = str(result["_id"])
        return result

    def acknowledge_alert(
        self, alert_id: str, user_id: Optional[str] = None, notes: Optional[str] = None
    ) -> Optional[dict]:
        """Mark an alert as acknowledged by a user."""
        update = {
            "status": ALERT_STATUS_ACKNOWLEDGED,
            "acknowledged_by": user_id,
            "acknowledged_at": utc_now(),
        }
        if notes:
            update["acknowledgment_notes"] = notes
        return self._update_alert(alert_id, update)

    def resolve_alert(
        self, alert_id: str, user_id: Optional[str] = None, notes: Optional[str] = None
    ) -> Optional[dict]:
        """Mark an alert as resolved by a user."""
        update = {
            "status": ALERT_STATUS_RESOLVED,
            "resolved_by": user_id,
            "resolved_at": utc_now(),
        }
        if notes:
            update["resolution_notes"] = notes
        return self._update_alert(alert_id, update)

    # ------------------------------------------------------------------
    # Cooldown / deduplication
    # ------------------------------------------------------------------

    def check_cooldown(
        self,
        *,
        alert_type: str,
        policy_name: Optional[str] = None,
        metric_name: Optional[str] = None,
        cooldown_minutes: int = 0,
    ) -> bool:
        """
        Return True if a recent non-resolved alert exists for the same policy/metric
        within the cooldown window (i.e. the new alert should be suppressed).
        """
        if not cooldown_minutes or cooldown_minutes <= 0:
            return False
        cutoff = utc_now() - timedelta(minutes=cooldown_minutes)
        query: Dict[str, Any] = {
            "alert_type": alert_type,
            "timestamp": {"$gte": cutoff},
            "status": {"$ne": ALERT_STATUS_RESOLVED},
        }
        if policy_name:
            query["details.policy_name"] = policy_name
        if metric_name:
            query["details.metric_name"] = metric_name
        return self.alerts_collection.count_documents(query, limit=1) > 0

    # ------------------------------------------------------------------
    # Escalation
    # ------------------------------------------------------------------

    SEVERITY_ORDER = ["info", "warning", "critical"]

    def _bump_severity(self, severity: Optional[str]) -> str:
        try:
            idx = self.SEVERITY_ORDER.index((severity or "warning").lower())
        except ValueError:
            idx = 1
        return self.SEVERITY_ORDER[min(idx + 1, len(self.SEVERITY_ORDER) - 1)]

    def escalate_stale_alerts(
        self, escalate_after_minutes: int = 60
    ) -> List[dict]:
        """
        Find open alerts older than `escalate_after_minutes` that have not been
        acknowledged or resolved, mark them as escalated, bump severity one step,
        and re-notify on escalation_channels / escalation_webhook_url if present.

        Returns the list of escalated alert documents (post-update).
        """
        cutoff = utc_now() - timedelta(minutes=max(escalate_after_minutes, 1))
        query = {
            "status": ALERT_STATUS_OPEN,
            "timestamp": {"$lt": cutoff},
        }
        stale = list(self.alerts_collection.find(query))
        escalated: List[dict] = []
        for alert in stale:
            new_severity = self._bump_severity(alert.get("severity"))
            details = alert.get("details", {}) or {}
            escalation_channels = (
                details.get("escalation_channels")
                or alert.get("escalation_channels")
                or ["log"]
            )
            escalation_webhook = (
                details.get("escalation_webhook_url")
                or alert.get("escalation_webhook_url")
            )

            update = {
                "status": ALERT_STATUS_ESCALATED,
                "escalated_at": utc_now(),
                "severity": new_severity,
                "escalation_count": (alert.get("escalation_count", 0) or 0) + 1,
                "details.severity": new_severity,
            }
            self.alerts_collection.update_one({"_id": alert["_id"]}, {"$set": update})
            alert_after = self.alerts_collection.find_one({"_id": alert["_id"]})
            if alert_after:
                alert_after["_id"] = str(alert_after["_id"])

                if "webhook" in escalation_channels and escalation_webhook:
                    self.send_webhook(
                        escalation_webhook,
                        {
                            "alert_type": "escalation",
                            "original_alert_type": alert.get("alert_type"),
                            "severity": new_severity,
                            "details": details,
                            "timestamp": utc_now().isoformat(),
                            "escalation_count": alert_after.get("escalation_count", 1),
                        },
                    )
                if "log" in escalation_channels:
                    logger.warning(
                        "ALERT ESCALATED [%s -> %s] policy=%s metric=%s",
                        alert.get("severity"),
                        new_severity,
                        details.get("policy_name", "N/A"),
                        details.get("metric_name", "N/A"),
                    )
                escalated.append(alert_after)
        return escalated
