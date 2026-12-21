"""Tests for local-to-global knowledge graph merge (ADR-008 deferred phase)."""
from __future__ import annotations

import pytest

from services.graph_merge_service import (
    GraphMergeService,
    default_merge_graphs,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def graph_a():
    return {
        "directed": True,
        "nodes": [
            {
                "id": "paris",
                "label": "Paris",
                "entity_type": "LOCATION",
                "mention_count": 3,
                "source_chunks": ["c1", "c2"],
            },
            {
                "id": "eiffel_tower",
                "label": "Eiffel Tower",
                "entity_type": "LANDMARK",
                "mention_count": 2,
                "source_chunks": ["c1"],
            },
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
        ],
    }


@pytest.fixture
def graph_b():
    return {
        "directed": True,
        "nodes": [
            {
                "id": "Paris",  # different case, same entity
                "label": "Paris (city)",
                "entity_type": "LOCATION",
                "mention_count": 4,
                "source_chunks": ["c3"],
            },
            {
                "id": "seine",
                "label": "Seine",
                "entity_type": "WATERWAY",
                "mention_count": 1,
                "source_chunks": ["c3"],
            },
        ],
        "links": [
            {
                "source": "seine",
                "target": "Paris",
                "relation_type": "FLOWS_THROUGH",
                "confidence": 0.7,
                "weight": 1,
                "mention_count": 1,
                "source_chunks": ["c3"],
            },
            {
                "source": "Paris",
                "target": "seine",
                "relation_type": "CONTAINS",
                "confidence": 0.6,
            },
        ],
    }


@pytest.fixture
def graph_c_overlap():
    """Third graph that exercises edge-merge (same triple as graph_a's edge)."""
    return {
        "directed": True,
        "nodes": [
            {
                "id": "eiffel-tower",  # different separators, same entity
                "label": "Eiffel Tower",
                "entity_type": "LANDMARK",
                "mention_count": 5,
                "source_chunks": ["c9"],
            },
            {"id": "paris", "label": "Paris", "mention_count": 1},
        ],
        "links": [
            {
                "source": "eiffel-tower",
                "target": "paris",
                "relation_type": "LOCATED_IN",
                "confidence": 0.9,
                "weight": 2,
                "mention_count": 1,
                "source_chunks": ["c9"],
            },
        ],
    }


@pytest.fixture
def undirected_graph():
    return {
        "directed": False,
        "nodes": [{"id": "X"}, {"id": "Y"}],
        "links": [{"source": "X", "target": "Y", "relation_type": "REL"}],
    }


# ---------------------------------------------------------------------------
# Input validation / empty-path
# ---------------------------------------------------------------------------

def test_none_input_returns_input_missing():
    r = default_merge_graphs(None)
    assert r["skipped_reason"] == "input_missing"
    assert r["nodes"] == []
    assert r["links"] == []
    assert r["summary"]["source_graph_count"] == 0


def test_non_list_input_returns_input_missing():
    r = default_merge_graphs({"nodes": [], "links": []})
    assert r["skipped_reason"] == "input_missing"


def test_empty_list_returns_empty_graphs():
    r = default_merge_graphs([])
    assert r["skipped_reason"] == "empty_graphs"
    assert r["summary"]["accepted_graph_count"] == 0


def test_all_malformed_entries_returns_empty_graphs():
    r = default_merge_graphs(["not a dict", 42, None])
    assert r["skipped_reason"] == "empty_graphs"
    assert r["summary"]["skipped_graphs"] == 3
    assert r["summary"]["accepted_graph_count"] == 0


def test_single_graph_passthrough(graph_a):
    r = default_merge_graphs([graph_a])
    ids = {n["id"] for n in r["nodes"]}
    assert ids == {"paris", "eiffel_tower"}
    assert r["summary"]["accepted_graph_count"] == 1
    assert r["summary"]["merged_node_count"] == 2
    assert r["summary"]["merged_edge_count"] == 1
    assert r["skipped_reason"] is None


# ---------------------------------------------------------------------------
# Normalisation / collision handling
# ---------------------------------------------------------------------------

def test_case_insensitive_node_merge(graph_a, graph_b):
    r = default_merge_graphs([graph_a, graph_b])
    ids = {n["id"] for n in r["nodes"]}
    # "Paris" from graph_b collapses into "paris" from graph_a
    assert "paris" in ids
    assert "Paris" not in ids
    assert r["summary"]["node_collisions"] >= 1


def test_separators_folded_to_single_id(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    ids = [n["id"] for n in r["nodes"]]
    # "eiffel_tower" and "eiffel-tower" should both collapse
    assert ids.count("eiffel_tower") == 1
    assert "eiffel-tower" not in ids


def test_normalize_ids_false_keeps_raw_case():
    g1 = {"nodes": [{"id": "Paris"}], "links": []}
    g2 = {"nodes": [{"id": "paris"}], "links": []}
    r = default_merge_graphs([g1, g2], normalize_ids=False)
    ids = {n["id"] for n in r["nodes"]}
    assert ids == {"Paris", "paris"}


def test_node_mention_counts_summed(graph_a, graph_b):
    r = default_merge_graphs([graph_a, graph_b])
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert paris["mention_count"] == 7  # 3 + 4


def test_node_source_chunks_unioned(graph_a, graph_b):
    r = default_merge_graphs([graph_a, graph_b])
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert set(paris["source_chunks"]) == {"c1", "c2", "c3"}


def test_first_seen_label_wins(graph_a, graph_b):
    r = default_merge_graphs([graph_a, graph_b])
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    # graph_a's label was "Paris" and arrived first
    assert paris["label"] == "Paris"


def test_source_graphs_track_provenance(graph_a, graph_b):
    r = default_merge_graphs([graph_a, graph_b])
    paris = next(n for n in r["nodes"] if n["id"] == "paris")
    assert paris["source_graphs"] == [0, 1]
    eiffel = next(n for n in r["nodes"] if n["id"] == "eiffel_tower")
    assert eiffel["source_graphs"] == [0]


# ---------------------------------------------------------------------------
# Edge merging
# ---------------------------------------------------------------------------

def test_edge_merge_on_same_triple(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    edges = r["links"]
    same = [e for e in edges if e["source"] == "eiffel_tower" and e["target"] == "paris"]
    assert len(same) == 1
    assert same[0]["relation_type"] == "LOCATED_IN"


def test_edge_weight_and_mention_count_summed(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    edge = next(
        e for e in r["links"]
        if e["source"] == "eiffel_tower" and e["target"] == "paris"
    )
    assert edge["weight"] == 3  # 1 + 2
    assert edge["mention_count"] == 3  # 2 + 1


def test_edge_confidence_averaged(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    edge = next(
        e for e in r["links"]
        if e["source"] == "eiffel_tower" and e["target"] == "paris"
    )
    # (0.8 + 0.9) / 2
    assert edge["confidence"] == pytest.approx(0.85)


def test_edge_different_relation_types_not_merged(graph_b):
    # graph_b has Paris→seine and seine→Paris with different relations
    r = default_merge_graphs([graph_b])
    edges = r["links"]
    assert len(edges) == 2
    rels = {e["relation_type"] for e in edges}
    assert rels == {"FLOWS_THROUGH", "CONTAINS"}


def test_edge_source_chunks_unioned_across_graphs(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    edge = next(
        e for e in r["links"]
        if e["source"] == "eiffel_tower" and e["target"] == "paris"
    )
    assert set(edge["source_chunks"]) == {"c1", "c9"}


def test_edge_source_graphs_tracked(graph_a, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_c_overlap])
    edge = next(
        e for e in r["links"]
        if e["source"] == "eiffel_tower" and e["target"] == "paris"
    )
    assert edge["source_graphs"] == [0, 1]


# ---------------------------------------------------------------------------
# Directed flag
# ---------------------------------------------------------------------------

def test_all_undirected_preserved(undirected_graph):
    r = default_merge_graphs([undirected_graph, undirected_graph])
    assert r["directed"] is False


def test_mixed_directed_flag_wins(graph_a, undirected_graph):
    r = default_merge_graphs([graph_a, undirected_graph])
    # Any directed vote defaults to directed=True
    assert r["directed"] is True


def test_explicit_directed_override(graph_a, undirected_graph):
    r = default_merge_graphs([graph_a, undirected_graph], directed=False)
    assert r["directed"] is False


# ---------------------------------------------------------------------------
# NetworkX key alias / malformed records
# ---------------------------------------------------------------------------

def test_edges_key_accepted():
    g = {"nodes": [{"id": "A"}, {"id": "B"}], "edges": [{"source": "A", "target": "B"}]}
    r = default_merge_graphs([g])
    assert r["summary"]["merged_edge_count"] == 1


def test_malformed_nodes_skipped():
    g = {"nodes": [{"id": "A"}, "not-a-dict", {"label": "no id"}], "links": []}
    r = default_merge_graphs([g])
    assert r["summary"]["merged_node_count"] == 1


def test_malformed_edges_skipped():
    g = {
        "nodes": [{"id": "A"}, {"id": "B"}],
        "links": [
            {"source": "A", "target": "B"},
            {"source": "A"},   # no target
            "not-a-dict",
        ],
    }
    r = default_merge_graphs([g])
    assert r["summary"]["merged_edge_count"] == 1


def test_dangling_edge_creates_stub_node():
    # Edge references a node not declared up front — merged graph still
    # must stay self-consistent.
    g = {
        "nodes": [{"id": "A"}],
        "links": [{"source": "A", "target": "B", "relation_type": "REL"}],
    }
    r = default_merge_graphs([g])
    ids = {n["id"] for n in r["nodes"]}
    assert ids == {"a", "b"}


def test_summary_counts_match_inputs(graph_a, graph_b, graph_c_overlap):
    r = default_merge_graphs([graph_a, graph_b, graph_c_overlap])
    assert r["summary"]["source_graph_count"] == 3
    assert r["summary"]["accepted_graph_count"] == 3
    assert r["summary"]["input_node_count"] == 6  # 2+2+2
    assert r["summary"]["input_edge_count"] == 4  # 1+2+1
    # 5 unique canonical entities: paris, eiffel_tower, seine — so 3 nodes
    assert r["summary"]["merged_node_count"] == 3
    assert r["summary"]["node_collisions"] >= 2


def test_custom_node_sum_attrs_widened():
    g1 = {"nodes": [{"id": "A", "degree": 2}], "links": []}
    g2 = {"nodes": [{"id": "a", "degree": 3}], "links": []}
    r = default_merge_graphs([g1, g2], node_sum_attrs=("degree",))
    node = next(n for n in r["nodes"] if n["id"] == "a")
    assert node["degree"] == 5


def test_custom_edge_avg_attrs_widened():
    g1 = {
        "nodes": [{"id": "A"}, {"id": "B"}],
        "links": [{"source": "A", "target": "B", "score": 0.4}],
    }
    g2 = {
        "nodes": [{"id": "A"}, {"id": "B"}],
        "links": [{"source": "A", "target": "B", "score": 0.8}],
    }
    r = default_merge_graphs([g1, g2], edge_avg_attrs=("score",))
    edge = r["links"][0]
    assert edge["score"] == pytest.approx(0.6)


def test_sum_tolerates_non_numeric_seed():
    g1 = {"nodes": [{"id": "A", "mention_count": "x"}], "links": []}
    g2 = {"nodes": [{"id": "A", "mention_count": 3}], "links": []}
    r = default_merge_graphs([g1, g2])
    node = r["nodes"][0]
    # base seed is non-numeric so the sum falls back to incoming only
    assert node["mention_count"] == 3


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------

def test_service_merge_payloads_delegates(fake_db, graph_a, graph_b):
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_payloads([graph_a, graph_b])
    assert r["summary"]["merged_node_count"] == 3


def test_service_merge_for_set_loads_from_collection(fake_db, graph_a, graph_b):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs1", "topic_name": "a",
            "networkx_json": graph_a,
        },
        {
            "question_set_id": "qs1", "topic_name": "b",
            "networkx_json": graph_b,
        },
        {
            "question_set_id": "qs2", "topic_name": "other",
            "networkx_json": {"nodes": [{"id": "Z"}], "links": []},
        },
    ])
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(question_set_id="qs1")
    assert r["question_set_id"] == "qs1"
    assert r["loaded_topic_count"] == 2
    assert sorted(r["loaded_topics"]) == ["a", "b"]
    ids = {n["id"] for n in r["nodes"]}
    assert ids == {"paris", "eiffel_tower", "seine"}


def test_service_merge_for_set_missing_docs_flagged(fake_db):
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(question_set_id="nope")
    assert r["skipped_reason"] == "input_missing"
    assert r["loaded_topic_count"] == 0


def test_service_merge_for_set_rejects_blank_set_id(fake_db):
    svc = GraphMergeService(db=fake_db)
    with pytest.raises(ValueError, match="question_set_id"):
        svc.merge_for_set(question_set_id="   ")


def test_service_merge_for_set_rejects_blank_user_name(fake_db):
    svc = GraphMergeService(db=fake_db)
    with pytest.raises(ValueError, match="user_name"):
        svc.merge_for_set(question_set_id="qs1", user_name="")


def test_service_merge_for_set_user_name_filter(fake_db, graph_a, graph_b):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs1", "topic_name": "a",
            "user_name": "alice", "networkx_json": graph_a,
        },
        {
            "question_set_id": "qs1", "topic_name": "b",
            "user_name": "bob", "networkx_json": graph_b,
        },
    ])
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(question_set_id="qs1", user_name="alice")
    assert r["user_name"] == "alice"
    assert r["loaded_topic_count"] == 1
    ids = {n["id"] for n in r["nodes"]}
    assert ids == {"paris", "eiffel_tower"}


def test_service_merge_for_set_topic_filter(fake_db, graph_a, graph_b, graph_c_overlap):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs1", "topic_name": "a", "networkx_json": graph_a},
        {"question_set_id": "qs1", "topic_name": "b", "networkx_json": graph_b},
        {"question_set_id": "qs1", "topic_name": "c", "networkx_json": graph_c_overlap},
    ])
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(
        question_set_id="qs1", topic_names=["a", "c"],
    )
    assert r["loaded_topic_count"] == 2
    assert sorted(r["loaded_topics"]) == ["a", "c"]
    assert sorted(r["requested_topics"]) == ["a", "c"]


def test_service_merge_for_set_rejects_empty_topic_filter(fake_db):
    svc = GraphMergeService(db=fake_db)
    with pytest.raises(ValueError, match="topic_names"):
        svc.merge_for_set(question_set_id="qs1", topic_names=["   "])


def test_service_no_user_name_echo_when_absent(fake_db, graph_a):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs1", "topic_name": "a",
        "networkx_json": graph_a,
    })
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(question_set_id="qs1")
    assert "user_name" not in r
    assert "requested_topics" not in r


def test_service_skips_non_dict_networkx_json(fake_db, graph_a):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs1", "topic_name": "a", "networkx_json": graph_a},
        {"question_set_id": "qs1", "topic_name": "b", "networkx_json": None},
        {"question_set_id": "qs1", "topic_name": "c", "networkx_json": "oops"},
    ])
    svc = GraphMergeService(db=fake_db)
    r = svc.merge_for_set(question_set_id="qs1")
    assert r["loaded_topic_count"] == 1
