"""Tests for knowledge graph diff (ADR-008 deferred phase)."""
from __future__ import annotations

import json
from typing import Any

import pytest

from services.graph_diff_service import (
    GraphDiffService,
    default_graph_diff,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def _graph(nodes=None, edges=None, *, edges_key="links", directed=True):
    """Build a minimal NetworkX node_link_data-shaped payload."""
    payload = {
        "directed": directed,
        "multigraph": False,
        "graph": {},
        "nodes": list(nodes or []),
    }
    payload[edges_key] = list(edges or [])
    return payload


def _node(node_id, **attrs):
    out = {"id": node_id}
    out.update(attrs)
    return out


def _edge(source, target, **attrs):
    out = {"source": source, "target": target}
    out.update(attrs)
    return out


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_both_none_returns_empty_with_reason():
    result = default_graph_diff(None, None)
    assert result["nodes"]["added_count"] == 0
    assert result["skipped_reason"] == "both_graphs_invalid"


def test_non_dict_inputs_return_empty_with_reason():
    assert default_graph_diff("not a graph", {})["skipped_reason"] == "graph_a_invalid"
    assert default_graph_diff({}, 42)["skipped_reason"] == "graph_b_invalid"


def test_empty_graphs_are_fully_similar():
    result = default_graph_diff(_graph(), _graph())
    assert result["nodes"]["added_count"] == 0
    assert result["nodes"]["removed_count"] == 0
    assert result["nodes"]["unchanged_count"] == 0
    # Jaccard of empty-vs-empty is defined as 1.0 (both "totally the same nothing").
    assert result["similarity"]["node_jaccard"] == 1.0
    assert result["similarity"]["edge_jaccard"] == 1.0
    assert result["similarity"]["combined"] == 1.0


def test_identical_graphs_zero_changes():
    g = _graph(
        nodes=[_node("a", label="A", entity_type="PERSON"),
               _node("b", label="B", entity_type="ORG")],
        edges=[_edge("a", "b", relation_type="WORKS_AT", confidence=0.9)],
    )
    result = default_graph_diff(g, g)
    assert result["nodes"]["added_count"] == 0
    assert result["nodes"]["removed_count"] == 0
    assert result["nodes"]["changed_count"] == 0
    assert result["nodes"]["unchanged_count"] == 2
    assert result["edges"]["changed_count"] == 0
    assert result["edges"]["unchanged_count"] == 1
    assert result["similarity"]["node_jaccard"] == 1.0
    assert result["similarity"]["edge_jaccard"] == 1.0
    assert result["similarity"]["combined"] == 1.0


def test_fully_disjoint_graphs():
    g_a = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")])
    g_b = _graph(nodes=[_node("c"), _node("d")], edges=[_edge("c", "d")])
    result = default_graph_diff(g_a, g_b)
    assert result["nodes"]["added"] == ["c", "d"]
    assert result["nodes"]["removed"] == ["a", "b"]
    assert result["nodes"]["unchanged_count"] == 0
    assert result["edges"]["added"] == ["c→d"]
    assert result["edges"]["removed"] == ["a→b"]
    assert result["similarity"]["node_jaccard"] == 0.0
    assert result["similarity"]["edge_jaccard"] == 0.0
    assert result["similarity"]["combined"] == 0.0


def test_node_added_only():
    g_a = _graph(nodes=[_node("a")])
    g_b = _graph(nodes=[_node("a"), _node("b")])
    result = default_graph_diff(g_a, g_b)
    assert result["nodes"]["added"] == ["b"]
    assert result["nodes"]["removed"] == []
    assert result["nodes"]["changed_count"] == 0
    assert result["nodes"]["unchanged_count"] == 1


def test_node_removed_only():
    g_a = _graph(nodes=[_node("a"), _node("b")])
    g_b = _graph(nodes=[_node("a")])
    result = default_graph_diff(g_a, g_b)
    assert result["nodes"]["removed"] == ["b"]
    assert result["nodes"]["added"] == []


def test_node_attribute_changed_is_flagged():
    g_a = _graph(nodes=[_node("a", label="Old", mention_count=1)])
    g_b = _graph(nodes=[_node("a", label="New", mention_count=5)])
    result = default_graph_diff(g_a, g_b)
    assert result["nodes"]["changed_count"] == 1
    change = result["nodes"]["changed"][0]
    assert change["id"] == "a"
    assert change["changes"]["label"] == ["Old", "New"]
    assert change["changes"]["mention_count"] == [1, 5]
    assert result["nodes"]["unchanged_count"] == 0


def test_node_attribute_unchanged_not_flagged():
    g_a = _graph(nodes=[_node("a", label="Same", mention_count=3)])
    g_b = _graph(nodes=[_node("a", label="Same", mention_count=3)])
    result = default_graph_diff(g_a, g_b)
    assert result["nodes"]["changed_count"] == 0
    assert result["nodes"]["unchanged_count"] == 1


def test_edge_added_only():
    g_a = _graph(nodes=[_node("a"), _node("b")])
    g_b = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")])
    result = default_graph_diff(g_a, g_b)
    assert result["edges"]["added"] == ["a→b"]
    assert result["edges"]["removed"] == []


def test_edge_removed_only():
    g_a = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")])
    g_b = _graph(nodes=[_node("a"), _node("b")])
    result = default_graph_diff(g_a, g_b)
    assert result["edges"]["removed"] == ["a→b"]
    assert result["edges"]["added"] == []


def test_edge_attribute_changed_is_flagged():
    g_a = _graph(
        nodes=[_node("a"), _node("b")],
        edges=[_edge("a", "b", relation_type="X", confidence=0.4)],
    )
    g_b = _graph(
        nodes=[_node("a"), _node("b")],
        edges=[_edge("a", "b", relation_type="Y", confidence=0.9)],
    )
    result = default_graph_diff(g_a, g_b)
    assert result["edges"]["changed_count"] == 1
    change = result["edges"]["changed"][0]
    assert change["id"] == "a→b"
    assert change["source"] == "a"
    assert change["target"] == "b"
    assert change["changes"]["relation_type"] == ["X", "Y"]
    assert change["changes"]["confidence"] == [0.4, 0.9]


def test_networkx_edges_key_supported():
    """NetworkX 3.6 defaults to "edges" instead of "links"."""
    g_a = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")], edges_key="edges")
    g_b = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")], edges_key="edges")
    result = default_graph_diff(g_a, g_b)
    assert result["edges"]["unchanged_count"] == 1
    assert result["similarity"]["edge_jaccard"] == 1.0


def test_mixed_links_vs_edges_keys_still_match():
    g_a = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")], edges_key="links")
    g_b = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")], edges_key="edges")
    result = default_graph_diff(g_a, g_b)
    # The same edge in both payloads should match regardless of key name.
    assert result["edges"]["unchanged_count"] == 1
    assert result["edges"]["added_count"] == 0
    assert result["edges"]["removed_count"] == 0


def test_custom_node_attrs_narrows_comparison():
    g_a = _graph(nodes=[_node("a", label="Old", description="short")])
    g_b = _graph(nodes=[_node("a", label="New", description="long")])
    result = default_graph_diff(g_a, g_b, node_attrs=["label"])
    change = result["nodes"]["changed"][0]
    # description diff should not be surfaced because it's not in attrs_to_compare.
    assert "description" not in change["changes"]
    assert change["changes"]["label"] == ["Old", "New"]


def test_custom_edge_attrs_narrows_comparison():
    g_a = _graph(
        nodes=[_node("a"), _node("b")],
        edges=[_edge("a", "b", relation_type="X", confidence=0.1)],
    )
    g_b = _graph(
        nodes=[_node("a"), _node("b")],
        edges=[_edge("a", "b", relation_type="X", confidence=0.99)],
    )
    result = default_graph_diff(g_a, g_b, edge_attrs=["relation_type"])
    assert result["edges"]["changed_count"] == 0
    assert result["edges"]["unchanged_count"] == 1


def test_sample_size_caps_added_and_removed():
    nodes_a = [_node(f"a{i}") for i in range(30)]
    nodes_b = [_node(f"b{i}") for i in range(25)]
    result = default_graph_diff(_graph(nodes=nodes_a), _graph(nodes=nodes_b), sample_size=5)
    assert len(result["nodes"]["added"]) == 5
    assert len(result["nodes"]["removed"]) == 5
    assert result["nodes"]["added_count"] == 25
    assert result["nodes"]["removed_count"] == 30


def test_sample_size_zero_drops_samples_but_keeps_counts():
    g_a = _graph(nodes=[_node("a"), _node("b")])
    g_b = _graph(nodes=[_node("c"), _node("d")])
    result = default_graph_diff(g_a, g_b, sample_size=0)
    assert result["nodes"]["added"] == []
    assert result["nodes"]["removed"] == []
    assert result["nodes"]["added_count"] == 2
    assert result["nodes"]["removed_count"] == 2


def test_negative_sample_size_coerced_to_zero():
    g_a = _graph(nodes=[_node("a")])
    g_b = _graph(nodes=[_node("b")])
    result = default_graph_diff(g_a, g_b, sample_size=-7)
    assert result["sample_size"] == 0
    assert result["nodes"]["added"] == []
    assert result["nodes"]["added_count"] == 1


def test_invalid_sample_size_falls_back_to_default():
    g_a = _graph(nodes=[_node("a")])
    g_b = _graph(nodes=[_node("b")])
    bad_sample_size: Any = "not-a-number"
    result = default_graph_diff(g_a, g_b, sample_size=bad_sample_size)
    assert result["sample_size"] == 20


def test_similarity_bounds_and_combined():
    # {a,b} ∩ {b,c} = {b}, union = {a,b,c} → Jaccard = 1/3
    g_a = _graph(nodes=[_node("a"), _node("b")])
    g_b = _graph(nodes=[_node("b"), _node("c")])
    result = default_graph_diff(g_a, g_b)
    assert 0.0 <= result["similarity"]["node_jaccard"] <= 1.0
    assert result["similarity"]["node_jaccard"] == round(1 / 3, 4)
    assert result["similarity"]["combined"] == round((round(1 / 3, 4) + 1.0) / 2, 4)


def test_malformed_node_without_id_is_ignored():
    g_a = _graph(nodes=[_node("a"), {"label": "no id"}, "not a dict"])
    g_b = _graph(nodes=[_node("a")])
    result = default_graph_diff(g_a, g_b)
    assert result["summary"]["a_node_count"] == 1
    assert result["nodes"]["unchanged_count"] == 1


def test_malformed_edge_without_source_or_target_is_ignored():
    g_a = _graph(nodes=[_node("a")], edges=[{"source": "a"}, {"target": "b"}, _edge("a", "b")])
    g_b = _graph(nodes=[_node("a"), _node("b")], edges=[_edge("a", "b")])
    result = default_graph_diff(g_a, g_b)
    # Only one real edge a→b should be counted on the A side.
    assert result["summary"]["a_edge_count"] == 1


def test_summary_counts_match_inputs():
    g_a = _graph(nodes=[_node(str(i)) for i in range(4)],
                 edges=[_edge("0", "1"), _edge("1", "2")])
    g_b = _graph(nodes=[_node(str(i)) for i in range(6)],
                 edges=[_edge("0", "1"), _edge("1", "2"), _edge("2", "3")])
    result = default_graph_diff(g_a, g_b)
    assert result["summary"] == {
        "a_node_count": 4,
        "b_node_count": 6,
        "a_edge_count": 2,
        "b_edge_count": 3,
    }


def test_result_is_json_serialisable():
    g_a = _graph(
        nodes=[_node("a", label="A"), _node("b", label="B")],
        edges=[_edge("a", "b", relation_type="R", confidence=0.5)],
    )
    g_b = _graph(
        nodes=[_node("a", label="A'"), _node("c", label="C")],
        edges=[_edge("a", "c", relation_type="R", confidence=0.7)],
    )
    result = default_graph_diff(g_a, g_b)
    roundtrip = json.loads(json.dumps(result))
    assert roundtrip["nodes"]["added"] == ["c"]
    assert roundtrip["nodes"]["removed"] == ["b"]


def test_changed_nodes_are_sorted_by_id():
    g_a = _graph(nodes=[_node("z", label="a"), _node("a", label="a"), _node("m", label="a")])
    g_b = _graph(nodes=[_node("z", label="Z!"), _node("a", label="A!"), _node("m", label="M!")])
    result = default_graph_diff(g_a, g_b)
    ids = [c["id"] for c in result["nodes"]["changed"]]
    assert ids == sorted(ids)


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_diff_payloads_delegates_to_pure_function(fake_db):
    svc = GraphDiffService(db=fake_db, collection_name="generated_qna")
    g = _graph(nodes=[_node("a")])
    result = svc.diff_payloads(g, g)
    assert result["nodes"]["unchanged_count"] == 1
    assert result["similarity"]["node_jaccard"] == 1.0


def test_service_diff_topic_between_sets_rejects_blank_args(fake_db):
    svc = GraphDiffService(db=fake_db, collection_name="generated_qna")
    with pytest.raises(ValueError, match="question_set_id_a"):
        svc.diff_topic_between_sets(question_set_id_a="", question_set_id_b="qs-2", topic_name="t")
    with pytest.raises(ValueError, match="question_set_id_b"):
        svc.diff_topic_between_sets(question_set_id_a="qs-1", question_set_id_b="", topic_name="t")
    with pytest.raises(ValueError, match="topic_name"):
        svc.diff_topic_between_sets(question_set_id_a="qs-1", question_set_id_b="qs-2", topic_name="")


def test_service_diff_topic_both_missing_returns_skip_reason(fake_db):
    svc = GraphDiffService(db=fake_db, collection_name="generated_qna")
    result = svc.diff_topic_between_sets(
        question_set_id_a="qs-1",
        question_set_id_b="qs-2",
        topic_name="missing-topic",
    )
    assert result["skipped_reason"] == "both_sets_missing"
    assert result["question_set_id_a"] == "qs-1"
    assert result["topic_name"] == "missing-topic"


def test_service_diff_topic_set_a_missing(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs-b",
        "topic_name": "geography",
        "networkx_json": _graph(nodes=[_node("a")]),
    })
    svc = GraphDiffService(db=fake_db, collection_name="generated_qna")
    result = svc.diff_topic_between_sets(
        question_set_id_a="qs-a",
        question_set_id_b="qs-b",
        topic_name="geography",
    )
    assert result["skipped_reason"] == "set_a_missing"


def test_service_diff_topic_end_to_end(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs-a",
            "topic_name": "geography",
            "networkx_json": _graph(
                nodes=[_node("paris", label="Paris"), _node("france", label="France")],
                edges=[_edge("paris", "france", relation_type="CAPITAL_OF")],
            ),
        },
        {
            "question_set_id": "qs-b",
            "topic_name": "geography",
            "networkx_json": _graph(
                nodes=[_node("paris", label="Paris"),
                       _node("france", label="France"),
                       _node("eiffel", label="Eiffel Tower")],
                edges=[_edge("paris", "france", relation_type="CAPITAL_OF"),
                       _edge("eiffel", "paris", relation_type="LOCATED_IN")],
            ),
        },
    ])
    svc = GraphDiffService(db=fake_db, collection_name="generated_qna")
    result = svc.diff_topic_between_sets(
        question_set_id_a="qs-a",
        question_set_id_b="qs-b",
        topic_name="geography",
    )
    assert result["skipped_reason"] is None
    assert result["nodes"]["added"] == ["eiffel"]
    assert result["edges"]["added"] == ["eiffel→paris"]
    assert result["question_set_id_a"] == "qs-a"
    assert result["question_set_id_b"] == "qs-b"
    assert result["topic_name"] == "geography"
