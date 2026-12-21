"""Load tests can be deleted only by their owner or an admin.

Uses in-memory collections, so no database is needed.
"""

import pytest

from core import config
from services import load_test_service as lts
from services.load_test_service import LoadTestService
from services.rbac_service import RBACService


class _Collection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    def _matches(self, doc, flt):
        return all(doc.get(k) == v for k, v in flt.items())

    def find_one(self, flt, projection=None):
        return next((dict(d) for d in self.docs if self._matches(d, flt)), None)

    def delete_one(self, flt):
        for i, d in enumerate(self.docs):
            if self._matches(d, flt):
                del self.docs[i]
                return


class _DB:
    def __init__(self, **collections):
        self.collections = collections

    def get_collection(self, name):
        return self.collections.setdefault(name, _Collection())


@pytest.fixture()
def setup(monkeypatch):
    monkeypatch.setattr(config, "load_tests_collection", "load_tests", raising=False)
    tests = _Collection([
        {"load_test_id": "done", "status": "COMPLETED", "created_by": "Owner-User"},
        {"load_test_id": "running", "status": "RUNNING", "created_by": "owner-user"},
        {"load_test_id": "legacy", "status": "FAILED"},  # no recorded owner
    ])
    users = _Collection([
        {"user_id": "admin-user", "role": "admin", "is_active": True},
        {"user_id": "former-admin-user", "role": "admin", "is_active": False},
        {"user_id": "manager-user", "role": "manager"},
    ])
    db = _DB(load_tests=tests, users=users)
    return LoadTestService(db), tests, RBACService(db)


def _ids(tests):
    return [d["load_test_id"] for d in tests.docs]


def test_owner_can_delete_case_insensitively(setup):
    svc, tests, _ = setup
    lts._CANCEL_EVENTS["done"] = object()
    assert svc.delete_load_test("done", "owner-user") == {"status": "deleted", "load_test_id": "done"}
    assert _ids(tests) == ["running", "legacy"]
    assert "done" not in lts._CANCEL_EVENTS


def test_other_user_is_refused_and_nothing_is_deleted(setup):
    svc, tests, _ = setup
    for caller in ("someone-user", "", None):
        with pytest.raises(PermissionError):
            svc.delete_load_test("done", caller)
    assert _ids(tests) == ["done", "running", "legacy"]


def test_admin_can_delete_any_test_including_ownerless(setup):
    svc, tests, _ = setup
    svc.delete_load_test("done", "admin-user", is_admin=True)
    svc.delete_load_test("legacy", "admin-user", is_admin=True)
    assert _ids(tests) == ["running"]


def test_ownerless_test_is_admin_only(setup):
    svc, tests, _ = setup
    with pytest.raises(PermissionError):
        svc.delete_load_test("legacy", "someone-user")
    assert "legacy" in _ids(tests)


def test_running_test_must_be_terminated_first(setup):
    svc, tests, _ = setup
    with pytest.raises(ValueError):
        svc.delete_load_test("running", "owner-user")
    with pytest.raises(ValueError):
        svc.delete_load_test("running", "admin-user", is_admin=True)
    assert "running" in _ids(tests)


def test_missing_test(setup):
    svc, _, _ = setup
    with pytest.raises(LookupError):
        svc.delete_load_test("nope", "admin-user", is_admin=True)


def test_non_owner_check_runs_before_status_check(setup):
    """A stranger learns nothing about a running test's state."""
    svc, _, _ = setup
    with pytest.raises(PermissionError):
        svc.delete_load_test("running", "someone-user")


def test_is_admin(setup):
    _, _, rbac = setup
    assert rbac.is_admin("admin-user") is True
    assert rbac.is_admin("Admin-User") is True  # header case differs from stored id
    assert rbac.is_admin("former-admin-user") is False  # deactivated
    assert rbac.is_admin("manager-user") is False
    assert rbac.is_admin("unknown-user") is False
    assert rbac.is_admin("") is False
    assert rbac.is_admin(None) is False


def test_can_delete_flag_matches_rules():
    doc = {"created_by": "owner-user"}
    assert LoadTestService.can_delete(doc, "OWNER-user") is True
    assert LoadTestService.can_delete(doc, "someone-user") is False
    assert LoadTestService.can_delete(doc, "someone-user", is_admin=True) is True
    assert LoadTestService.can_delete({}, "someone-user") is False
    assert LoadTestService.can_delete({}, "") is False
