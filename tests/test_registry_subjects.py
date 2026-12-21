"""Test the unified registry-subjects projection (models + agents).

Exercises the normalization logic against a fake DB — mirrors the
join the GET /registry/subjects endpoint performs.
"""
from __future__ import annotations

import unittest


class _FakeCol:
    def __init__(self, docs):
        self._docs = docs
    def find(self, q=None):
        return iter(self._docs)


class _FakeDB:
    def __init__(self, models, connections):
        self._cols = {"model_registry": _FakeCol(models), "connections": _FakeCol(connections)}
    def get_collection(self, name):
        return self._cols[name]


def _subjects(db, kind=None):
    """Reproduces app.registry_subjects normalization (kept in sync)."""
    subjects = []
    if kind in (None, "model"):
        for m in db.get_collection("model_registry").find({}):
            subjects.append({
                "id": str(m.get("_id")),
                "kind": "model",
                "name": f"{m.get('model_name')}:{m.get('version')}" if m.get("version") else m.get("model_name"),
                "subtype": m.get("provider") or "model",
                "status": m.get("status") or "active",
                "endpoint": m.get("endpoint") or "",
            })
    if kind in (None, "agent"):
        for c in db.get_collection("connections").find({}):
            subjects.append({
                "id": str(c.get("_id")),
                "kind": "agent",
                "name": c.get("name"),
                "subtype": c.get("connection_type") or "agent",
                "status": "active",
                "endpoint": c.get("base_url") or "",
            })
    return subjects


MODELS = [
    {"_id": "m1", "model_name": "claude-haiku", "version": "4.5", "provider": "anthropic", "status": "active", "endpoint": "https://a"},
    {"_id": "m2", "model_name": "gpt-4o-mini", "version": "2024-07-18", "provider": "openai", "status": "active"},
]
CONNS = [
    {"_id": "c1", "name": "dev-gtm-a2a", "connection_type": "a2a", "base_url": "http://x:9000"},
    {"_id": "c2", "name": "dev-gtm-mcp", "connection_type": "mcp", "base_url": "http://x:9998"},
    {"_id": "c3", "name": "my-custom", "connection_type": "custom_http", "base_url": "http://x/api"},
]


class TestRegistrySubjects(unittest.TestCase):
    def test_unified_list_has_both_kinds(self):
        s = _subjects(_FakeDB(MODELS, CONNS))
        kinds = [x["kind"] for x in s]
        self.assertEqual(kinds.count("model"), 2)
        self.assertEqual(kinds.count("agent"), 3)

    def test_model_name_includes_version(self):
        s = _subjects(_FakeDB(MODELS, CONNS), kind="model")
        names = {x["name"] for x in s}
        self.assertIn("claude-haiku:4.5", names)
        self.assertIn("gpt-4o-mini:2024-07-18", names)

    def test_agent_subtype_is_connection_type(self):
        s = _subjects(_FakeDB(MODELS, CONNS), kind="agent")
        by_name = {x["name"]: x for x in s}
        self.assertEqual(by_name["dev-gtm-a2a"]["subtype"], "a2a")
        self.assertEqual(by_name["dev-gtm-mcp"]["subtype"], "mcp")
        self.assertEqual(by_name["my-custom"]["subtype"], "custom_http")

    def test_kind_filter(self):
        self.assertTrue(all(x["kind"] == "model" for x in _subjects(_FakeDB(MODELS, CONNS), "model")))
        self.assertTrue(all(x["kind"] == "agent" for x in _subjects(_FakeDB(MODELS, CONNS), "agent")))

    def test_ab_comparison_keys_resolve_across_kinds(self):
        # A/B and Comparison key off subject `name`; a model and an agent
        # must both be selectable by their name string.
        s = _subjects(_FakeDB(MODELS, CONNS))
        names = {x["name"] for x in s}
        # A cross-cutting A/B: model_a=a model, model_b=an agent.
        self.assertIn("claude-haiku:4.5", names)
        self.assertIn("dev-gtm-a2a", names)


if __name__ == "__main__":
    unittest.main()
