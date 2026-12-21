"""Registry models can be deleted only by the user who registered them or an admin.

Uses in-memory collections, so no database is needed.
"""

import pytest

from services.model_management_service import ModelManagementService, ModelVersion


class _InsertResult:
    def __init__(self, _id):
        self.inserted_id = _id


class _Collection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    def _matches(self, doc, flt):
        return all(doc.get(k) == v for k, v in flt.items())

    def find_one(self, flt, projection=None):
        return next((dict(d) for d in self.docs if self._matches(d, flt)), None)

    def insert_one(self, doc):
        doc = dict(doc)
        doc.setdefault("_id", f"id{len(self.docs) + 1}")
        self.docs.append(doc)
        return _InsertResult(doc["_id"])

    def update_one(self, flt, update):
        for d in self.docs:
            if self._matches(d, flt):
                d.update(update.get("$set", {}))
                return

    def delete_one(self, flt):
        self.docs = [d for d in self.docs if not self._matches(d, flt)]


class _DB:
    def __init__(self, **collections):
        self.collections = collections

    def get_collection(self, name):
        return self.collections.setdefault(name, _Collection())


@pytest.fixture()
def svc():
    registry = _Collection([
        {"_id": "a", "model_name": "mine", "version": "1", "registered_by": "Owner-User"},
        {"_id": "b", "model_name": "legacy", "version": "5"},  # registered before owners were recorded
    ])
    return ModelManagementService(_DB(model_registry=registry)), registry


def _keys(registry):
    return [(d["model_name"], d["version"]) for d in registry.docs]


def test_owner_can_delete_case_insensitively(svc):
    s, registry = svc
    assert s.delete_model("mine", "1", "owner-user") == {"status": "deleted", "model": "mine:1"}
    assert _keys(registry) == [("legacy", "5")]


def test_other_user_is_refused_and_nothing_is_deleted(svc):
    s, registry = svc
    for caller in ("someone-user", "", None):
        with pytest.raises(PermissionError):
            s.delete_model("mine", "1", caller)
    assert _keys(registry) == [("mine", "1"), ("legacy", "5")]


def test_ownerless_model_can_be_deleted_by_anyone(svc):
    s, registry = svc
    s.delete_model("legacy", "5", "someone-user")
    assert _keys(registry) == [("mine", "1")]


def test_admin_can_delete_other_users_model(svc):
    s, registry = svc
    s.delete_model(" mine ", " 1 ", "admin-user", is_admin=True)  # whitespace is trimmed
    assert ("mine", "1") not in _keys(registry)


def test_missing_model(svc):
    s, _ = svc
    with pytest.raises(LookupError):
        s.delete_model("nope", "1", "admin-user", is_admin=True)


def test_register_records_owner_and_reregister_keeps_it(svc):
    s, registry = svc
    model = ModelVersion(model_name="new", version="2", endpoint="e")
    assert s.register_model(model, user_id="alice-user")["status"] == "registered"
    assert registry.find_one({"model_name": "new"})["registered_by"] == "alice-user"
    assert s.register_model(model, user_id="bob-user")["status"] == "updated"
    assert registry.find_one({"model_name": "new"})["registered_by"] == "alice-user"
    # Re-registering a legacy row does not let the caller claim it.
    s.register_model(ModelVersion(model_name="legacy", version="5", endpoint="e"), user_id="bob-user")
    assert "registered_by" not in registry.find_one({"model_name": "legacy"})


def test_can_delete_flag():
    doc = {"registered_by": "owner-user"}
    assert ModelManagementService.can_delete(doc, "OWNER-user") is True
    assert ModelManagementService.can_delete(doc, "x-user") is False
    assert ModelManagementService.can_delete(doc, "x-user", is_admin=True) is True
    assert ModelManagementService.can_delete({}, "x-user") is True
    assert ModelManagementService.can_delete({"registered_by": ""}, "x-user") is True
