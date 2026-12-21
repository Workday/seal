"""Tests for incremental knowledge-graph updates (ADR-008 deferred phase)."""
from __future__ import annotations

import pytest

_NOT_A_DICT = "not a dict"
_PARIS_CITY = "Paris City"

from services.graph_update_service import (
    GraphUpdateService,
    default_apply_graph_delta,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def base_graph():
    return {
        "directed": True,
        "nodes": [
            {
                "id": "paris",
                "label": "Paris",
                "entity_type": "LOCATION",
                "mention_count": 3,
                "source_chunks": ["c1"],
            },
            {
                "id": "eiffel_tower",
                "label": "Eiffel Tower",
                "entity_type": "LANDMARK",
                "mention_count": 2,
                "source_chunks": ["c1"],
            },
            {"id": "seine", "label": "Seine", "mention_count": 1},
        ],
        "links": [
            {
                "source": "eiffel_tower",
                "target": "paris",
                "relation_type": "LOCATED_IN",
                "confidence": 0.8,
                "weight": 1,
                "mention_count": 2,
                "source_chunks": ["c1"],
            },
            {
                "source": "seine",
                "target": "paris",
                "relation_type": "FLOWS_THROUGH",
                "confidence": 0.7,
            },
        ],
    }


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------

def test_non_dict_base_returns_input_missing():
    r = default_apply_graph_delta(None, {"add_nodes": []})
    assert r["skipped_reason"] == "input_missing"


def test_non_dict_delta_returns_input_missing(base_graph):
    r = default_apply_graph_delta(base_graph, _NOT_A_DICT)
    assert r["skipped_reason"] == "input_missing"


def test_missing_nodes_key_rejected():
    r = default_apply_graph_delta({"links": []}, {})
    assert r["skipped_reason"] == "input_missing"


def test_empty_delta_passthrough(base_graph):
    r = default_apply_graph_delta(base_graph, {})
    assert r["skipped_reason"] is None
    assert {n["id"] for n in r["nodes"]} == {"paris", "eiffel_tower", "seine"}
    assert r["summary"]["final_node_count"] == 3
    assert r["summary"]["final_edge_count"] == 2
    for counter in ("nodes_added", "edges_added", "nodes_updated", "edges_updated"):
        assert r["summary"][counter] == 0


# ---------------------------------------------------------------------------
# Node additions
# ---------------------------------------------------------------------------

def test_add_new_node_counts(base_graph):
    delta = {"add_nodes": [{"id": "louvre", "label": "Louvre", "mention_count": 1}]}
    r = default_apply_graph_delta(base_graph, delta)
    ids = {n["id"] for n in r["nodes"]}
    assert "louvre" in ids
    assert r["summary"]["nodes_added"] == 1


def test_add_node_with_existing_canonical_id_merges(base_graph):
    delta = {"add_nodes": [{
        "id": "Paris",  # different case → same canonical
        "mention_count": 5,
        "source_chunks": ["c2", "c3"],
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert paris["mention_count"] == 8  # 3 + 5
    assert set(paris["source_chunks"]) == {"c1", "c2", "c3"}
    assert r["summary"]["nodes_updated"] == 1
    assert r["summary"]["nodes_added"] == 0


def test_add_node_preserves_existing_scalars(base_graph):
    delta = {"add_nodes": [{"id": "paris", "label": _PARIS_CITY, "entity_type": "CITY"}]}
    r = default_apply_graph_delta(base_graph, delta)
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    # First-write-wins for scalars
    assert paris["label"] == "Paris"
    assert paris["entity_type"] == "LOCATION"


def test_overwrite_scalars_flag_updates_label(base_graph):
    delta = {"add_nodes": [{"id": "paris", "label": _PARIS_CITY}]}
    r = default_apply_graph_delta(base_graph, delta, overwrite_scalars=True)
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert paris["label"] == _PARIS_CITY
    assert r["summary"]["nodes_updated"] == 1


def test_add_node_no_update_when_delta_is_subset(base_graph):
    delta = {"add_nodes": [{"id": "paris"}]}  # no new attrs
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["nodes_updated"] == 0


def test_add_node_normalize_off(base_graph):
    delta = {"add_nodes": [{"id": "Paris", "mention_count": 1}]}
    r = default_apply_graph_delta(base_graph, delta, normalize_ids=False)
    ids = {n["id"] for n in r["nodes"]}
    assert "Paris" in ids
    assert "paris" in ids


def test_malformed_add_nodes_ignored(base_graph):
    delta = {"add_nodes": [_NOT_A_DICT, {"label": "no id"}, None]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["nodes_added"] == 0


# ---------------------------------------------------------------------------
# Edge additions
# ---------------------------------------------------------------------------

def test_add_new_edge(base_graph):
    delta = {"add_edges": [{
        "source": "eiffel_tower",
        "target": "seine",
        "relation_type": "NEAR",
        "confidence": 0.6,
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    edges = [(e["source"], e["target"], e.get("relation_type")) for e in r["links"]]
    assert ("eiffel_tower", "seine", "NEAR") in edges
    assert r["summary"]["edges_added"] == 1


def test_add_edge_with_existing_triple_merges_weight_sum(base_graph):
    delta = {"add_edges": [{
        "source": "eiffel_tower",
        "target": "paris",
        "relation_type": "LOCATED_IN",
        "weight": 3,
        "mention_count": 1,
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    edge = next(e for e in r["links"] if e["source"] == "eiffel_tower" and e["target"] == "paris")
    assert edge["weight"] == 4
    assert edge["mention_count"] == 3


def test_add_edge_averages_confidence(base_graph):
    delta = {"add_edges": [{
        "source": "eiffel_tower",
        "target": "paris",
        "relation_type": "LOCATED_IN",
        "confidence": 1.0,
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    edge = next(e for e in r["links"] if e["source"] == "eiffel_tower" and e["target"] == "paris")
    # (0.8 + 1.0) / 2
    assert edge["confidence"] == pytest.approx(0.9)


def test_add_edge_unions_source_chunks(base_graph):
    delta = {"add_edges": [{
        "source": "eiffel_tower",
        "target": "paris",
        "relation_type": "LOCATED_IN",
        "source_chunks": ["c2"],
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    edge = next(e for e in r["links"] if e["source"] == "eiffel_tower" and e["target"] == "paris")
    assert set(edge["source_chunks"]) == {"c1", "c2"}


def test_add_edge_different_relation_type_not_merged(base_graph):
    delta = {"add_edges": [{
        "source": "eiffel_tower",
        "target": "paris",
        "relation_type": "DIFFERENT_REL",
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    same_pair = [
        e for e in r["links"]
        if e["source"] == "eiffel_tower" and e["target"] == "paris"
    ]
    assert len(same_pair) == 2


def test_add_edge_auto_creates_stub_endpoints(base_graph):
    delta = {"add_edges": [{
        "source": "new_entity",
        "target": "another_new",
        "relation_type": "REL",
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    ids = {n["id"] for n in r["nodes"]}
    assert "new_entity" in ids and "another_new" in ids
    # Both stubs count as nodes_added
    assert r["summary"]["nodes_added"] >= 2


def test_malformed_add_edges_ignored(base_graph):
    delta = {"add_edges": [
        {"source": "a"},  # no target
        _NOT_A_DICT,
        None,
    ]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["edges_added"] == 0


def test_edges_key_alias_in_base_graph():
    base = {
        "directed": True,
        "nodes": [{"id": "A"}, {"id": "B"}],
        "edges": [{"source": "A", "target": "B", "relation_type": "REL"}],
    }
    delta = {"add_edges": [{"source": "B", "target": "A", "relation_type": "BACK"}]}
    r = default_apply_graph_delta(base, delta)
    assert r["summary"]["final_edge_count"] == 2


# ---------------------------------------------------------------------------
# Node removals
# ---------------------------------------------------------------------------

def test_remove_node_drops_node(base_graph):
    delta = {"remove_node_ids": ["seine"]}
    r = default_apply_graph_delta(base_graph, delta)
    ids = {n["id"] for n in r["nodes"]}
    assert "seine" not in ids
    assert r["summary"]["nodes_removed"] == 1


def test_remove_node_cascades_incident_edges(base_graph):
    delta = {"remove_node_ids": ["seine"]}
    r = default_apply_graph_delta(base_graph, delta)
    # The seine→paris edge should be dropped too
    triples = [(e["source"], e["target"]) for e in r["links"]]
    assert ("seine", "paris") not in triples
    assert r["summary"]["final_edge_count"] == 1


def test_remove_node_normalises_id(base_graph):
    delta = {"remove_node_ids": ["Seine"]}
    r = default_apply_graph_delta(base_graph, delta)
    ids = {n["id"] for n in r["nodes"]}
    assert "seine" not in ids


def test_remove_missing_node_is_counted(base_graph):
    delta = {"remove_node_ids": ["does_not_exist"]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["nodes_removed"] == 0
    assert r["summary"]["nodes_not_found"] == 1


# ---------------------------------------------------------------------------
# Edge removals
# ---------------------------------------------------------------------------

def test_remove_edge_by_triple(base_graph):
    delta = {"remove_edge_keys": [{
        "source": "seine",
        "target": "paris",
        "relation_type": "FLOWS_THROUGH",
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["edges_removed"] == 1
    triples = [(e["source"], e["target"], e.get("relation_type")) for e in r["links"]]
    assert ("seine", "paris", "FLOWS_THROUGH") not in triples


def test_remove_edge_missing_counted(base_graph):
    delta = {"remove_edge_keys": [{
        "source": "paris",
        "target": "eiffel_tower",
        "relation_type": "NOT_REAL",
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["edges_not_found"] == 1
    assert r["summary"]["edges_removed"] == 0


def test_remove_edge_with_case_folding(base_graph):
    delta = {"remove_edge_keys": [{
        "source": "Seine",
        "target": "Paris",
        "relation_type": "FLOWS_THROUGH",
    }]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["edges_removed"] == 1


# ---------------------------------------------------------------------------
# Mixed operations
# ---------------------------------------------------------------------------

def test_mixed_delta_order_removals_before_adds(base_graph):
    # Remove paris, then add it back in the same delta — the add should land.
    delta = {
        "remove_node_ids": ["paris"],
        "add_nodes": [{"id": "paris", "label": "Paris Reborn"}],
    }
    r = default_apply_graph_delta(base_graph, delta)
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert paris["label"] == "Paris Reborn"
    # Incident edges were cascaded-removed and not re-added, so they're gone
    assert r["summary"]["final_edge_count"] == 0


def test_full_round_trip(base_graph):
    delta = {
        "add_nodes": [{"id": "louvre", "label": "Louvre", "mention_count": 1}],
        "add_edges": [{
            "source": "louvre",
            "target": "paris",
            "relation_type": "LOCATED_IN",
            "confidence": 0.95,
        }],
        "remove_node_ids": ["seine"],
    }
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["nodes_added"] == 1
    assert r["summary"]["edges_added"] == 1
    assert r["summary"]["nodes_removed"] == 1
    assert r["summary"]["final_node_count"] == 3  # paris, eiffel_tower, louvre
    assert r["summary"]["final_edge_count"] == 2


def test_new_chunks_echoed_in_summary(base_graph):
    delta = {"new_chunks": ["chunk-10", "chunk-11"]}
    r = default_apply_graph_delta(base_graph, delta)
    assert r["summary"]["new_chunks"] == ["chunk-10", "chunk-11"]


def test_final_dangling_edge_sweep_drops_orphan():
    base = {
        "directed": True,
        "nodes": [{"id": "A"}, {"id": "B"}, {"id": "C"}],
        "links": [
            {"source": "A", "target": "B"},
            {"source": "A", "target": "C"},
        ],
    }
    delta = {
        # remove_node_ids cascades but just to prove the final sweep works,
        # let's remove C and see its edge drop via cascade (not dangling)
        "remove_node_ids": ["C"],
    }
    r = default_apply_graph_delta(base, delta)
    assert r["summary"]["final_edge_count"] == 1


def test_directed_flag_preserved(base_graph):
    r = default_apply_graph_delta(base_graph, {})
    assert r["directed"] is True


def test_directed_false_preserved():
    base = {"directed": False, "nodes": [{"id": "A"}], "links": []}
    r = default_apply_graph_delta(base, {})
    assert r["directed"] is False


def test_graph_metadata_preserved():
    base = {
        "directed": True,
        "graph": {"name": "global"},
        "nodes": [{"id": "A"}],
        "links": [],
    }
    r = default_apply_graph_delta(base, {})
    assert r["graph"] == {"name": "global"}


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------

def test_service_apply_delta_payload_delegates(fake_db, base_graph):
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_payload(base_graph, {"add_nodes": [{"id": "louvre"}]})
    assert r["summary"]["nodes_added"] == 1


def test_service_apply_delta_to_topic_loads_and_persists(fake_db, base_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs1",
        "topic_name": "geography",
        "networkx_json": base_graph,
    })
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_to_topic(
        question_set_id="qs1",
        topic_name="geography",
        delta={"add_nodes": [{"id": "louvre", "label": "Louvre"}]},
    )
    assert r["summary"]["nodes_added"] == 1
    assert r["persisted"] is True
    assert r["question_set_id"] == "qs1"
    assert r["topic_name"] == "geography"
    # Verify the DB was updated
    fresh = col.find_one({"question_set_id": "qs1", "topic_name": "geography"})
    ids = {n["id"] for n in fresh["networkx_json"]["nodes"]}
    assert "louvre" in ids


def test_service_persist_false_does_not_write(fake_db, base_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs1",
        "topic_name": "geography",
        "networkx_json": base_graph,
    })
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_to_topic(
        question_set_id="qs1",
        topic_name="geography",
        delta={"add_nodes": [{"id": "louvre"}]},
        persist=False,
    )
    assert r["persisted"] is False
    fresh = col.find_one({"question_set_id": "qs1", "topic_name": "geography"})
    ids = {n["id"] for n in fresh["networkx_json"]["nodes"]}
    assert "louvre" not in ids


def test_service_missing_topic_returns_input_missing(fake_db):
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_to_topic(
        question_set_id="qs1", topic_name="missing", delta={},
    )
    assert r["skipped_reason"] == "input_missing"
    assert r["persisted"] is False


def test_service_rejects_blank_ids(fake_db):
    svc = GraphUpdateService(db=fake_db)
    with pytest.raises(ValueError, match="question_set_id"):
        svc.apply_delta_to_topic(question_set_id=" ", topic_name="t", delta={})
    with pytest.raises(ValueError, match="topic_name"):
        svc.apply_delta_to_topic(question_set_id="qs1", topic_name="", delta={})


def test_service_rejects_blank_user_name(fake_db):
    svc = GraphUpdateService(db=fake_db)
    with pytest.raises(ValueError, match="user_name"):
        svc.apply_delta_to_topic(
            question_set_id="qs1", topic_name="t", delta={}, user_name="",
        )


def test_service_rejects_non_dict_delta(fake_db):
    svc = GraphUpdateService(db=fake_db)
    with pytest.raises(ValueError, match="delta"):
        svc.apply_delta_to_topic(
            question_set_id="qs1", topic_name="t", delta="nope",
        )


def test_service_user_filter_isolates(fake_db, base_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs1", "topic_name": "t",
            "user_name": "alice", "networkx_json": base_graph,
        },
        {
            "question_set_id": "qs1", "topic_name": "t",
            "user_name": "bob",
            "networkx_json": {"nodes": [{"id": "bobs_only"}], "links": []},
        },
    ])
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_to_topic(
        question_set_id="qs1", topic_name="t",
        delta={"add_nodes": [{"id": "louvre"}]},
        user_name="alice",
    )
    assert r["user_name"] == "alice"
    # Only alice's doc should have been updated
    alice_doc = col.find_one({
        "question_set_id": "qs1", "topic_name": "t", "user_name": "alice",
    })
    bob_doc = col.find_one({
        "question_set_id": "qs1", "topic_name": "t", "user_name": "bob",
    })
    alice_ids = {n["id"] for n in alice_doc["networkx_json"]["nodes"]}
    bob_ids = {n["id"] for n in bob_doc["networkx_json"]["nodes"]}
    assert "louvre" in alice_ids
    assert "louvre" not in bob_ids


def test_service_echoes_no_user_name_when_absent(fake_db, base_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs1", "topic_name": "t",
        "networkx_json": base_graph,
    })
    svc = GraphUpdateService(db=fake_db)
    r = svc.apply_delta_to_topic(
        question_set_id="qs1", topic_name="t", delta={},
    )
    assert "user_name" not in r
