"""
RBAC & Multi-tenancy Service for SEAL Eval Platform (ADR-013)
Handles role-based access control, team/org grouping, resource quotas, and audit logging.
"""

from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional
from core.time_utils import utc_now
from enum import Enum
import logging

logger = logging.getLogger(__name__)

MONGO_SET = "$set"


class Role(str, Enum):
    ADMIN = "admin"
    MANAGER = "manager"
    EVALUATOR = "evaluator"
    VIEWER = "viewer"


# Permission string constants (shared across role definitions)
PERM_COLLECTION_READ = "collection:read"
PERM_EVALUATION_READ = "evaluation:read"
PERM_SUITE_READ = "suite:read"
PERM_REPORT_READ = "report:read"
PERM_MONITORING_READ = "monitoring:read"
PERM_QUALITY_READ = "quality:read"
PERM_COVERAGE_READ = "coverage:read"

# Permission matrix: role -> list of allowed actions
ROLE_PERMISSIONS = {
    Role.ADMIN: [
        "collection:*", "evaluation:*", "suite:*", "report:*",
        "monitoring:*", "quality:*", "coverage:*", "models:*",
        "users:*", "teams:*", "settings:*", "audit:read",
    ],
    Role.MANAGER: [
        "collection:create", PERM_COLLECTION_READ, "collection:update", "collection:delete",
        "evaluation:create", PERM_EVALUATION_READ, "evaluation:run", "evaluation:delete",
        "suite:create", PERM_SUITE_READ, "suite:update", "suite:run", "suite:delete",
        PERM_REPORT_READ, "report:generate",
        PERM_MONITORING_READ, "monitoring:configure",
        PERM_QUALITY_READ, "quality:configure",
        PERM_COVERAGE_READ,
        "models:read", "models:register",
        "users:read", "teams:read", "teams:update",
    ],
    Role.EVALUATOR: [
        PERM_COLLECTION_READ,
        "evaluation:create", PERM_EVALUATION_READ, "evaluation:run",
        PERM_SUITE_READ, "suite:run",
        PERM_REPORT_READ,
        PERM_MONITORING_READ,
        PERM_QUALITY_READ,
        PERM_COVERAGE_READ,
        "models:read",
    ],
    Role.VIEWER: [
        PERM_COLLECTION_READ,
        PERM_EVALUATION_READ,
        PERM_SUITE_READ,
        PERM_REPORT_READ,
        PERM_MONITORING_READ,
        PERM_QUALITY_READ,
        PERM_COVERAGE_READ,
    ],
}


class UserProfile(BaseModel):
    # user_id defaults to the (lower-cased) email so admins can create a user
    # from the Admin panel with just an email address.
    user_id: Optional[str] = None
    email: str
    display_name: str = ""
    role: Role = Role.VIEWER
    team_id: Optional[str] = None
    org_id: Optional[str] = None
    is_active: bool = True


class Team(BaseModel):
    team_name: str
    org_id: Optional[str] = None
    description: str = ""
    members: List[str] = []  # user_ids
    shared_collections: List[str] = []


class ResourceQuota(BaseModel):
    entity_id: str  # user_id or team_id
    entity_type: str = "user"  # "user" or "team"
    max_collections: int = 50
    max_evaluations_per_day: int = 100
    max_storage_mb: int = 5000
    max_api_calls_per_hour: int = 1000


class RBACService:
    """Service for role-based access control and multi-tenancy."""

    def __init__(self, db):
        self.db = db
        self.users_collection = db.get_collection("users")
        self.teams_collection = db.get_collection("teams")
        self.quotas_collection = db.get_collection("resource_quotas")
        self.audit_collection = db.get_collection("audit_log")

    # ------------------------------------------------------------------
    # User Management
    # ------------------------------------------------------------------

    def create_or_update_user(self, profile: UserProfile) -> Dict[str, Any]:
        """Create or update a user profile."""
        email = (profile.email or "").strip().lower()
        if not email:
            return {"error": "Email is required"}
        profile.email = email
        profile.user_id = (profile.user_id or "").strip().lower() or email
        doc = profile.model_dump()
        doc["updated_at"] = utc_now()

        existing = self.users_collection.find_one({"user_id": profile.user_id})
        if existing:
            self.users_collection.update_one(
                {"user_id": profile.user_id},
                {MONGO_SET: doc},
            )
            self._log_audit(profile.user_id, "user_updated", {"user_id": profile.user_id})
            return {"status": "updated", "user_id": profile.user_id}

        doc["created_at"] = utc_now()
        self.users_collection.insert_one(doc)
        self._log_audit(profile.user_id, "user_created", {"user_id": profile.user_id})
        return {"status": "created", "user_id": profile.user_id}

    def get_user(self, user_id: str) -> Dict[str, Any]:
        """Get user profile by user_id."""
        doc = self.users_collection.find_one({"user_id": user_id}, {"_id": 0})
        return doc or {"error": f"User '{user_id}' not found"}

    def list_users(self, team_id: str = None, role: str = None) -> List[Dict[str, Any]]:
        """List users, optionally filtered by team or role."""
        query = {}
        if team_id:
            query["team_id"] = team_id
        if role:
            query["role"] = role
        return list(self.users_collection.find(query, {"_id": 0}).sort("user_id", 1))

    def assign_role(self, user_id: str, role: str, assigned_by: str) -> Dict[str, Any]:
        """Assign a role to a user."""
        if role not in [r.value for r in Role]:
            return {"error": f"Invalid role: {role}"}

        result = self.users_collection.update_one(
            {"user_id": user_id},
            {MONGO_SET: {"role": role, "updated_at": utc_now()}},
        )
        if result.modified_count == 0:
            return {"error": f"User '{user_id}' not found"}

        self._log_audit(assigned_by, "role_assigned", {
            "target_user": user_id, "role": role,
        })
        return {"status": "role_assigned", "user_id": user_id, "role": role}

    def deactivate_user(self, user_id: str, deactivated_by: str) -> Dict[str, Any]:
        """Deactivate a user account."""
        result = self.users_collection.update_one(
            {"user_id": user_id},
            {MONGO_SET: {"is_active": False, "updated_at": utc_now()}},
        )
        if result.modified_count == 0:
            return {"error": f"User '{user_id}' not found"}
        self._log_audit(deactivated_by, "user_deactivated", {"target_user": user_id})
        return {"status": "deactivated", "user_id": user_id}

    # ------------------------------------------------------------------
    # Permission Checks
    # ------------------------------------------------------------------

    def is_admin(self, user_id: str) -> bool:
        """True when ``user_id`` is an active user with the admin role.

        User ids are stored lower-cased (see ``UserProfile``), so the id from
        the request header is matched as given and lower-cased.
        """
        if not user_id:
            return False
        for candidate in dict.fromkeys([user_id, user_id.strip().lower()]):
            user = self.users_collection.find_one(
                {"user_id": candidate}, {"role": 1, "is_active": 1, "_id": 0},
            )
            if user:
                return bool(user.get("is_active", True)) and user.get("role") == Role.ADMIN.value
        return False

    def check_permission(self, user_id: str, action: str) -> bool:
        """Check if a user has permission for a given action.

        Actions are in format 'resource:action' e.g. 'evaluation:create'.
        """
        user = self.users_collection.find_one({"user_id": user_id})
        if not user or not user.get("is_active", True):
            return False

        role = user.get("role", Role.VIEWER.value)
        permissions = ROLE_PERMISSIONS.get(Role(role), [])

        # Check exact match or wildcard
        resource = action.split(":")[0] if ":" in action else action
        return action in permissions or f"{resource}:*" in permissions

    def get_user_permissions(self, user_id: str) -> Dict[str, Any]:
        """Get the full permission set for a user."""
        user = self.users_collection.find_one({"user_id": user_id}, {"_id": 0})
        if not user:
            return {"error": f"User '{user_id}' not found"}

        role = user.get("role", Role.VIEWER.value)
        permissions = ROLE_PERMISSIONS.get(Role(role), [])

        return {
            "user_id": user_id,
            "role": role,
            "permissions": permissions,
            "is_active": user.get("is_active", True),
        }

    # ------------------------------------------------------------------
    # Team Management
    # ------------------------------------------------------------------

    def create_team(self, team: Team, created_by: str) -> Dict[str, Any]:
        """Create a new team."""
        team.team_name = (team.team_name or "").strip()
        if not team.team_name:
            return {"error": "Team name is required"}
        team.members = sorted({(m or "").strip().lower() for m in team.members if (m or "").strip()})
        doc = team.model_dump()
        doc["created_at"] = utc_now()
        doc["created_by"] = created_by

        existing = self.teams_collection.find_one({"team_name": team.team_name})
        if existing:
            return {"error": f"Team '{team.team_name}' already exists"}

        result = self.teams_collection.insert_one(doc)
        self._log_audit(created_by, "team_created", {"team_name": team.team_name})
        return {"status": "created", "team_id": str(result.inserted_id), "team_name": team.team_name}

    def get_team(self, team_name: str) -> Dict[str, Any]:
        """Get team details."""
        doc = self.teams_collection.find_one({"team_name": team_name}, {"_id": 0})
        return doc or {"error": f"Team '{team_name}' not found"}

    def list_teams(self, org_id: str = None) -> List[Dict[str, Any]]:
        """List all teams, optionally filtered by org."""
        query = {}
        if org_id:
            query["org_id"] = org_id
        return list(self.teams_collection.find(query, {"_id": 0}))

    def add_team_member(self, team_name: str, user_id: str, added_by: str) -> Dict[str, Any]:
        """Add a user to a team."""
        user_id = (user_id or "").strip().lower()
        if not user_id:
            return {"error": "User is required"}
        result = self.teams_collection.update_one(
            {"team_name": team_name},
            {"$addToSet": {"members": user_id}},
        )
        if result.modified_count == 0:
            return {"error": f"Team '{team_name}' not found or user already a member"}

        # Also update user's team_id
        self.users_collection.update_one(
            {"user_id": user_id},
            {MONGO_SET: {"team_id": team_name, "updated_at": utc_now()}},
        )
        self._log_audit(added_by, "team_member_added", {
            "team_name": team_name, "user_id": user_id,
        })
        return {"status": "added", "team_name": team_name, "user_id": user_id}

    def remove_team_member(self, team_name: str, user_id: str, removed_by: str) -> Dict[str, Any]:
        """Remove a user from a team."""
        user_id = (user_id or "").strip().lower()
        result = self.teams_collection.update_one(
            {"team_name": team_name},
            {"$pull": {"members": user_id}},
        )
        if result.modified_count == 0:
            return {"error": f"Team '{team_name}' not found or user not a member"}

        self.users_collection.update_one(
            {"user_id": user_id},
            {MONGO_SET: {"team_id": None, "updated_at": utc_now()}},
        )
        self._log_audit(removed_by, "team_member_removed", {
            "team_name": team_name, "user_id": user_id,
        })
        return {"status": "removed", "team_name": team_name, "user_id": user_id}

    def get_user_teams(self, user_id: str) -> List[str]:
        """Names of every team the user is a member of."""
        user_id = (user_id or "").strip().lower()
        if not user_id:
            return []
        return sorted(
            t["team_name"]
            for t in self.teams_collection.find({"members": user_id}, {"team_name": 1})
            if t.get("team_name")
        )

    def share_collection_with_team(
        self, team_name: str, collection_id: str, shared_by: str
    ) -> Dict[str, Any]:
        """Share a collection with a team."""
        result = self.teams_collection.update_one(
            {"team_name": team_name},
            {"$addToSet": {"shared_collections": collection_id}},
        )
        if result.modified_count == 0:
            return {"error": f"Team '{team_name}' not found or collection already shared"}
        self._log_audit(shared_by, "collection_shared", {
            "team_name": team_name, "collection_id": collection_id,
        })
        return {"status": "shared", "team_name": team_name, "collection_id": collection_id}

    # ------------------------------------------------------------------
    # Resource Quotas
    # ------------------------------------------------------------------

    def set_quota(self, quota: ResourceQuota) -> Dict[str, Any]:
        """Set or update resource quotas for a user or team."""
        doc = quota.model_dump()
        doc["updated_at"] = utc_now()
        self.quotas_collection.update_one(
            {"entity_id": quota.entity_id, "entity_type": quota.entity_type},
            {MONGO_SET: doc},
            upsert=True,
        )
        return {"status": "quota_set", "entity_id": quota.entity_id}

    def get_quota(self, entity_id: str) -> Dict[str, Any]:
        """Get resource quotas for a user or team."""
        doc = self.quotas_collection.find_one({"entity_id": entity_id}, {"_id": 0})
        return doc or ResourceQuota(entity_id=entity_id).model_dump()

    def check_quota(self, entity_id: str, resource: str, current_usage: int) -> Dict[str, Any]:
        """Check if a resource usage is within quota limits."""
        quota = self.get_quota(entity_id)
        limit_map = {
            "collections": quota.get("max_collections", 50),
            "evaluations_per_day": quota.get("max_evaluations_per_day", 100),
            "storage_mb": quota.get("max_storage_mb", 5000),
            "api_calls_per_hour": quota.get("max_api_calls_per_hour", 1000),
        }
        limit = limit_map.get(resource)
        if limit is None:
            return {"allowed": True, "reason": "No quota for this resource"}

        allowed = current_usage < limit
        return {
            "allowed": allowed,
            "resource": resource,
            "current_usage": current_usage,
            "limit": limit,
            "remaining": max(0, limit - current_usage),
        }

    # ------------------------------------------------------------------
    # Audit Logging
    # ------------------------------------------------------------------

    def _log_audit(self, user_id: str, action: str, details: Dict[str, Any] = None):
        """Log an audit event."""
        self.audit_collection.insert_one({
            "user_id": user_id,
            "action": action,
            "details": details or {},
            "timestamp": utc_now(),
        })

    def get_audit_log(
        self,
        user_id: str = None,
        action: str = None,
        hours: int = 24,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Retrieve audit log entries."""
        from datetime import timedelta
        cutoff = utc_now() - timedelta(hours=hours)
        query = {"timestamp": {"$gte": cutoff}}
        if user_id:
            query["user_id"] = user_id
        if action:
            query["action"] = action
        return list(
            self.audit_collection.find(query, {"_id": 0})
            .sort("timestamp", -1)
            .limit(limit)
        )
