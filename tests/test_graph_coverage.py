"""Tests for graph-based coverage gap analysis (ADR-016 deferred phase)."""
from __future__ import annotations

import json
from typing import Any

import pytest

from services.graph_coverage_service import (
    GraphCoverageService,
    default_graph_coverage_gap_analysis,
)


def _g(nodes, edges, edges_key="edges"):
    """Build a node_link_data dict with configurable edges-key."""
    node_list = [
        {"id": n} if isinstance(n, str) else n for n in nodes
    ]
    edge_list = [{"source": s, "target": t} for s, t in edges]
    return {"nodes": node_list, edges_key: edge_list}


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_none_input_returns_empty_with_reason():
    result = default_graph_coverage_gap_analysis(None)
    assert result["summary"]["total_nodes"] == 0
    assert result["skipped_reason"] == "input_missing"


def test_non_dict_input_returns_empty_with_reason():
    result = default_graph_coverage_gap_analysis("not a graph")
    assert result["skipped_reason"] == "invalid_graph_payload"


def test_missing_nodes_key_returns_empty_with_reason():
    result = default_graph_coverage_gap_analysis({"edges": []})
    assert result["skipped_reason"] == "invalid_graph_payload"


def test_missing_edges_key_returns_empty_with_reason():
    result = default_graph_coverage_gap_analysis({"nodes": []})
    assert result["skipped_reason"] == "invalid_graph_payload"


def test_empty_graph_returns_zero_counts_no_reason():
    result = default_graph_coverage_gap_analysis({"nodes": [], "edges": []})
    assert result["summary"]["total_nodes"] == 0
    assert result["summary"]["total_edges"] == 0
    assert result["skipped_reason"] is None


def test_isolated_node_detected_when_zero_degree():
    g = _g(["a", "b", "c"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g)
    isolated = [n["node_id"] for n in result["isolated_nodes"]]
    assert isolated == ["c"]
    assert result["isolated_node_count"] == 1


def test_leaf_node_has_in_degree_but_no_out_degree():
    g = _g(["a", "b"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g)
    leaves = [n["node_id"] for n in result["leaf_nodes"]]
    assert leaves == ["b"]
    # 'a' has in_degree=0 but out_degree=1 → root, not isolated.
    roots = [n["node_id"] for n in result["root_nodes"]]
    assert roots == ["a"]


def test_isolated_nodes_excluded_from_leaf_and_root():
    g = _g(["a", "b", "orphan"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g)
    isolated = [n["node_id"] for n in result["isolated_nodes"]]
    leaves = [n["node_id"] for n in result["leaf_nodes"]]
    roots = [n["node_id"] for n in result["root_nodes"]]
    assert "orphan" in isolated
    assert "orphan" not in leaves
    assert "orphan" not in roots


def test_low_connectivity_nodes_flagged_when_below_threshold():
    # a has degree 2, b degree 1, c degree 1
    g = _g(["a", "b", "c"], [("a", "b"), ("a", "c")])
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=2)
    low_conn = [n["node_id"] for n in result["low_connectivity_nodes"]]
    assert "b" in low_conn and "c" in low_conn
    assert "a" not in low_conn
    # Deficit = 2 - 1 = 1 for both.
    assert all(n["deficit"] == 1 for n in result["low_connectivity_nodes"])


def test_low_connectivity_sorted_by_deficit_desc():
    # a->b->c->d chain, then extra a->d edge
    # degrees: a=2, b=2, c=2, d=2
    # Add isolated 'e' → degree 0 → isolated, not low-conn
    # Add 'f' with single edge a->f → f degree 1
    g = _g(
        ["a", "b", "c", "d", "e", "f"],
        [("a", "b"), ("b", "c"), ("c", "d"), ("a", "d"), ("a", "f")],
    )
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=3)
    # Deficits: a=3-3=0? a degree=3 (out to b,d,f) → not low-conn
    # Actually wait: a has out_degree=3, in=0, total=3, not low-conn.
    # b has in=1, out=1, total=2, deficit=1
    # c has in=1, out=1, total=2, deficit=1
    # d has in=2, out=0, total=2, deficit=1
    # f has in=1, out=0, total=1, deficit=2 (highest)
    deficits = [n["deficit"] for n in result["low_connectivity_nodes"]]
    assert deficits == sorted(deficits, reverse=True)
    first = result["low_connectivity_nodes"][0]
    assert first["node_id"] == "f"


def test_threshold_one_suppresses_low_connectivity_bucket():
    g = _g(["a", "b", "c"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=1)
    assert result["low_connectivity_nodes"] == []
    assert result["low_connectivity_node_count"] == 0


def test_threshold_zero_suppresses_low_connectivity_and_sets_coverage_ratio_one():
    g = _g(["a", "b", "c"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=0)
    assert result["low_connectivity_node_count"] == 0
    assert result["degree_distribution"]["coverage_ratio"] == 1.0


def test_orphan_edges_detected_when_endpoint_missing():
    g = {
        "nodes": [{"id": "a"}, {"id": "b"}],
        "edges": [
            {"source": "a", "target": "b"},
            {"source": "a", "target": "missing"},
            {"source": "phantom", "target": "b"},
        ],
    }
    result = default_graph_coverage_gap_analysis(g)
    assert result["orphan_edge_count"] == 2
    orphans = result["orphan_edges"]
    targets = [(o["source"], o["target"]) for o in orphans]
    assert ("a", "missing") in targets
    assert ("phantom", "b") in targets
    # Valid edge_count does not include orphans.
    assert result["summary"]["total_edges"] == 1


def test_links_key_supported_for_networkx_3_5():
    g = {
        "nodes": [{"id": "a"}, {"id": "b"}],
        "links": [{"source": "a", "target": "b"}],
    }
    result = default_graph_coverage_gap_analysis(g)
    assert result["summary"]["total_edges"] == 1
    # 'a' is root (out_degree=1, in=0), 'b' is leaf (in=1, out=0).
    assert [n["node_id"] for n in result["root_nodes"]] == ["a"]
    assert [n["node_id"] for n in result["leaf_nodes"]] == ["b"]


def test_edges_key_preferred_over_links_when_both_present():
    g = {
        "nodes": [{"id": "a"}, {"id": "b"}],
        "edges": [{"source": "a", "target": "b"}],
        "links": [{"source": "a", "target": "b"}, {"source": "a", "target": "b"}],
    }
    result = default_graph_coverage_gap_analysis(g)
    # If edges is non-empty, it wins → 1 edge, not 2.
    assert result["summary"]["total_edges"] == 1


def test_malformed_nodes_without_id_ignored():
    g = {
        "nodes": [{"id": "a"}, {"label": "no_id_here"}, {"id": "b"}],
        "edges": [{"source": "a", "target": "b"}],
    }
    result = default_graph_coverage_gap_analysis(g)
    assert result["summary"]["total_nodes"] == 2


def test_malformed_edges_without_source_or_target_ignored():
    g = {
        "nodes": [{"id": "a"}, {"id": "b"}],
        "edges": [
            {"source": "a", "target": "b"},
            {"source": "a"},  # missing target
            {"target": "b"},  # missing source
            {"source": None, "target": "b"},
            "not a dict",
        ],
    }
    result = default_graph_coverage_gap_analysis(g)
    assert result["summary"]["total_edges"] == 1
    # None-source/missing-field edges are dropped silently, not flagged
    # as orphans (same contract as graph_diff_service).
    assert result["orphan_edge_count"] == 0


def test_density_computed_correctly():
    # Complete digraph on 3 nodes: 3 * 2 = 6 possible edges.
    # 3 actual edges → density = 3/6 = 0.5.
    g = _g(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
    result = default_graph_coverage_gap_analysis(g)
    assert result["degree_distribution"]["density"] == 0.5


def test_density_zero_for_single_node():
    g = _g(["only"], [])
    result = default_graph_coverage_gap_analysis(g)
    assert result["degree_distribution"]["density"] == 0.0


def test_degree_stats_computed():
    # a: out=2, in=1 → degree=3
    # b: out=1, in=1 → degree=2
    # c: out=0, in=1 → degree=1
    # d: out=1, in=1 → degree=2
    g = _g(["a", "b", "c", "d"], [("a", "b"), ("a", "c"), ("b", "d"), ("d", "a")])
    result = default_graph_coverage_gap_analysis(g)
    dist = result["degree_distribution"]
    assert dist["max"] == 3
    assert dist["min"] == 1
    assert dist["mean"] == round((3 + 2 + 1 + 2) / 4, 4)


def test_coverage_ratio_reflects_above_threshold_fraction():
    # degrees: a=3, b=2, c=1, d=2
    g = _g(["a", "b", "c", "d"], [("a", "b"), ("a", "c"), ("b", "d"), ("d", "a")])
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=2)
    # a, b, d have degree >= 2 → 3/4 = 0.75
    assert result["degree_distribution"]["coverage_ratio"] == 0.75


def test_gini_zero_for_regular_graph():
    # 3-cycle: every node has degree 2.
    g = _g(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])
    result = default_graph_coverage_gap_analysis(g)
    assert result["degree_distribution"]["gini"] == 0.0


def test_sample_size_caps_bounded_lists():
    # 30 isolated nodes
    nodes = [f"n{i}" for i in range(30)]
    g = _g(nodes, [])
    result = default_graph_coverage_gap_analysis(g, sample_size=5)
    assert len(result["isolated_nodes"]) == 5
    assert result["isolated_node_count"] == 30


def test_sample_size_zero_drops_samples_but_keeps_counts():
    nodes = [f"n{i}" for i in range(5)]
    g = _g(nodes, [])
    result = default_graph_coverage_gap_analysis(g, sample_size=0)
    assert result["isolated_nodes"] == []
    assert result["isolated_node_count"] == 5


def test_invalid_threshold_falls_back_to_default():
    g = _g(["a", "b"], [("a", "b")])
    bad_threshold: Any = "nope"
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=bad_threshold)
    assert result["summary"]["min_degree_threshold"] == 1


def test_negative_threshold_coerced_to_zero():
    g = _g(["a", "b"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g, min_degree_threshold=-3)
    assert result["summary"]["min_degree_threshold"] == 0


def test_result_is_json_serialisable():
    g = _g(["a", "b", "orphan"], [("a", "b")])
    result = default_graph_coverage_gap_analysis(g)
    roundtrip = json.loads(json.dumps(result))
    assert "isolated_nodes" in roundtrip
    assert roundtrip["summary"]["total_nodes"] == 3


def test_empty_nodes_with_orphan_edges_preserved():
    # No nodes declared but edges reference phantoms → everything is
    # orphan.
    g = {"nodes": [], "edges": [{"source": "a", "target": "b"}]}
    result = default_graph_coverage_gap_analysis(g)
    assert result["summary"]["total_nodes"] == 0
    assert result["orphan_edge_count"] == 1


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_payload_delegates(fake_db):
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_payload(
        {"nodes": [{"id": "a"}, {"id": "b"}], "edges": [{"source": "a", "target": "b"}]},
    )
    assert result["summary"]["total_nodes"] == 2


def test_service_rejects_blank_question_set_id(fake_db):
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    with pytest.raises(ValueError, match="question_set_id"):
        svc.analyze_coverage_for_topic(question_set_id="", topic_name="X")


def test_service_rejects_blank_topic_name(fake_db):
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    with pytest.raises(ValueError, match="topic_name"):
        svc.analyze_coverage_for_topic(question_set_id="qs-1", topic_name="  ")


def test_service_missing_topic_graph_returns_skip_reason(fake_db):
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_topic(
        question_set_id="qs-1", topic_name="geography",
    )
    assert result["skipped_reason"] == "topic_graph_missing"
    assert result["question_set_id"] == "qs-1"
    assert result["topic_name"] == "geography"


def test_service_loads_networkx_json_from_generated_qna(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs-a",
        "topic_name": "geography",
        "networkx_json": {
            "nodes": [{"id": "paris"}, {"id": "france"}, {"id": "solo"}],
            "edges": [{"source": "paris", "target": "france"}],
        },
    })
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_topic(
        question_set_id="qs-a", topic_name="geography",
    )
    assert result["summary"]["total_nodes"] == 3
    assert result["isolated_node_count"] == 1
    assert result["isolated_nodes"][0]["node_id"] == "solo"


def test_service_filters_by_user_name(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs-a",
            "topic_name": "T",
            "user_name": "alice",
            "networkx_json": {"nodes": [{"id": "alice_node"}], "edges": []},
        },
        {
            "question_set_id": "qs-a",
            "topic_name": "T",
            "user_name": "bob",
            "networkx_json": {"nodes": [{"id": "bob_node"}], "edges": []},
        },
    ])
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    alice = svc.analyze_coverage_for_topic(
        question_set_id="qs-a", topic_name="T", user_name="alice",
    )
    assert alice["summary"]["total_nodes"] == 1
    assert alice["isolated_nodes"][0]["node_id"] == "alice_node"


def test_service_passes_threshold_through(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs-a",
        "topic_name": "T",
        "networkx_json": {
            "nodes": [{"id": "a"}, {"id": "b"}, {"id": "c"}],
            "edges": [{"source": "a", "target": "b"}, {"source": "a", "target": "c"}],
        },
    })
    svc = GraphCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_topic(
        question_set_id="qs-a", topic_name="T", min_degree_threshold=2,
    )
    # b and c have degree 1, should be low-connectivity under threshold=2.
    assert result["low_connectivity_node_count"] == 2
