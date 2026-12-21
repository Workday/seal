"""Tests for graph export/import (ADR-008 deferred phase)."""
from __future__ import annotations

import csv
import io
import json

import pytest

from services.graph_export_service import (
    GraphExportService,
    SUPPORTED_EXPORT_FORMATS,
    SUPPORTED_IMPORT_FORMATS,
    default_graph_export,
    default_graph_import,
)


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------

@pytest.fixture
def simple_graph():
    return {
        "directed": True,
        "multigraph": False,
        "graph": {},
        "nodes": [
            {"id": "A", "label": "Alpha", "weight": 0.5},
            {"id": "B", "label": "Beta", "weight": 0.3},
            {"id": "C", "label": "Gamma"},
        ],
        "links": [
            {"source": "A", "target": "B", "relation": "related", "confidence": 0.9},
            {"source": "B", "target": "C", "relation": "related"},
        ],
    }


@pytest.fixture
def undirected_graph():
    return {
        "directed": False,
        "nodes": [{"id": "X"}, {"id": "Y"}],
        "links": [{"source": "X", "target": "Y"}],
    }


# ----------------------------------------------------------------------
# Export — format selection / guards
# ----------------------------------------------------------------------

def test_unknown_format_returns_skipped_reason():
    r = default_graph_export({"nodes": [], "links": []}, "random_thing")
    assert r["skipped_reason"] == "unknown_format"
    assert "supported_formats" in r


def test_none_format_returns_unknown():
    r = default_graph_export({"nodes": [], "links": []}, None)
    assert r["skipped_reason"] == "unknown_format"


def test_malformed_graph_returns_input_missing():
    r = default_graph_export("not a dict", "graphml")
    assert r["skipped_reason"] == "input_missing"


def test_graph_missing_nodes_key_rejected():
    r = default_graph_export({"links": []}, "graphml")
    assert r["skipped_reason"] == "input_missing"


def test_graph_missing_edges_key_rejected():
    r = default_graph_export({"nodes": []}, "graphml")
    assert r["skipped_reason"] == "input_missing"


def test_edges_key_alias_accepted():
    # NetworkX ≥3.6 uses "edges" instead of "links"
    g = {"nodes": [{"id": "A"}], "edges": []}
    r = default_graph_export(g, "graphml")
    assert r["skipped_reason"] is None
    assert r["node_count"] == 1


def test_supported_formats_frozen():
    assert set(SUPPORTED_EXPORT_FORMATS) == {
        "graphml", "dot", "cytoscape_json",
        "csv_pair", "node_link_json",
    }
    assert set(SUPPORTED_IMPORT_FORMATS) == {
        "graphml", "cytoscape_json", "node_link_json",
    }


def test_node_edge_counts_reported(simple_graph):
    r = default_graph_export(simple_graph, "cytoscape_json")
    assert r["node_count"] == 3
    assert r["edge_count"] == 2
    assert r["directed"] is True


# ----------------------------------------------------------------------
# Export — graphml
# ----------------------------------------------------------------------

def test_graphml_output_is_valid_xml(simple_graph):
    from xml.etree import ElementTree as ET
    r = default_graph_export(simple_graph, "graphml")
    assert r["format"] == "graphml"
    assert r["content"].startswith("<?xml")
    root = ET.fromstring(r["content"].split("?>", 1)[1])
    ns = "{http://graphml.graphdrawing.org/xmlns}"
    nodes = root.findall(f"{ns}graph/{ns}node")
    edges = root.findall(f"{ns}graph/{ns}edge")
    assert {n.attrib["id"] for n in nodes} == {"A", "B", "C"}
    assert len(edges) == 2


def test_graphml_preserves_attribute_types(simple_graph):
    r = default_graph_export(simple_graph, "graphml")
    # "weight" is a float on nodes, should be declared as double
    assert 'attr.name="weight"' in r["content"]
    assert 'attr.type="double"' in r["content"]


def test_graphml_directed_flag_preserved(undirected_graph, simple_graph):
    directed = default_graph_export(simple_graph, "graphml")["content"]
    undirected = default_graph_export(undirected_graph, "graphml")["content"]
    assert 'edgedefault="directed"' in directed
    assert 'edgedefault="undirected"' in undirected


def test_graphml_export_content_type_and_filename(simple_graph):
    r = default_graph_export(simple_graph, "graphml")
    assert r["content_type"] == "application/xml"
    assert r["filename"] == "graph.graphml"


def test_graphml_handles_mixed_attr_types_via_string_fallback():
    # weight is float on one row, int on another → type downgrades to string
    g = {
        "nodes": [
            {"id": "A", "weight": 1.5},
            {"id": "B", "weight": 2},
        ],
        "links": [],
    }
    r = default_graph_export(g, "graphml")
    # Ensure the generated XML is still valid
    from xml.etree import ElementTree as ET
    ET.fromstring(r["content"].split("?>", 1)[1])
    # Attr type should be "string" since float & int disagreed
    assert 'attr.name="weight"' in r["content"]
    assert 'attr.type="string"' in r["content"]


# ----------------------------------------------------------------------
# Export — dot
# ----------------------------------------------------------------------

def test_dot_directed_uses_digraph(simple_graph):
    r = default_graph_export(simple_graph, "dot")
    assert r["content"].startswith("digraph G {")
    assert "->" in r["content"]


def test_dot_undirected_uses_graph_and_double_dash(undirected_graph):
    r = default_graph_export(undirected_graph, "dot")
    assert r["content"].startswith("graph G {")
    assert " -- " in r["content"]


def test_dot_quotes_identifiers_with_special_chars():
    g = {
        "nodes": [{"id": "node with space"}, {"id": "another"}],
        "links": [{"source": "node with space", "target": "another"}],
    }
    r = default_graph_export(g, "dot")
    assert '"node with space"' in r["content"]


def test_dot_preserves_edge_attributes(simple_graph):
    r = default_graph_export(simple_graph, "dot")
    assert "relation=related" in r["content"] or 'relation="related"' in r["content"]


# ----------------------------------------------------------------------
# Export — cytoscape_json
# ----------------------------------------------------------------------

def test_cytoscape_json_shape(simple_graph):
    r = default_graph_export(simple_graph, "cytoscape_json")
    assert "elements" in r["content"]
    assert len(r["content"]["elements"]["nodes"]) == 3
    assert len(r["content"]["elements"]["edges"]) == 2


def test_cytoscape_json_nodes_flat_structure(simple_graph):
    r = default_graph_export(simple_graph, "cytoscape_json")
    first = r["content"]["elements"]["nodes"][0]
    assert first["group"] == "nodes"
    assert first["data"]["id"] == "A"
    assert first["data"]["label"] == "Alpha"


def test_cytoscape_json_edges_have_synthetic_ids(simple_graph):
    r = default_graph_export(simple_graph, "cytoscape_json")
    ids = [e["data"]["id"] for e in r["content"]["elements"]["edges"]]
    assert ids == ["e0", "e1"]


# ----------------------------------------------------------------------
# Export — csv_pair
# ----------------------------------------------------------------------

def test_csv_pair_has_both_blobs(simple_graph):
    r = default_graph_export(simple_graph, "csv_pair")
    assert "nodes_csv" in r["content"]
    assert "edges_csv" in r["content"]


def test_csv_pair_header_order_stable(simple_graph):
    r = default_graph_export(simple_graph, "csv_pair")
    node_reader = csv.DictReader(io.StringIO(r["content"]["nodes_csv"]))
    assert node_reader.fieldnames[0] == "id"
    edge_reader = csv.DictReader(io.StringIO(r["content"]["edges_csv"]))
    assert edge_reader.fieldnames[0] == "source"
    assert edge_reader.fieldnames[1] == "target"


def test_csv_pair_serialises_nested_attrs_as_json():
    g = {
        "nodes": [{"id": "A", "mentions": ["chunk1", "chunk2"]}],
        "links": [],
    }
    r = default_graph_export(g, "csv_pair")
    assert 'chunk1' in r["content"]["nodes_csv"]
    assert r["content"]["nodes_csv"].count("\n") >= 2  # header + 1 row


# ----------------------------------------------------------------------
# Export — node_link_json
# ----------------------------------------------------------------------

def test_node_link_json_is_passthrough(simple_graph):
    r = default_graph_export(simple_graph, "node_link_json")
    assert r["content"]["directed"] is True
    assert {n["id"] for n in r["content"]["nodes"]} == {"A", "B", "C"}
    assert len(r["content"]["links"]) == 2


# ----------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------

def test_import_unknown_format_returns_skipped_reason():
    r = default_graph_import("whatever", "xlsx")
    assert r["skipped_reason"] == "unknown_format"


def test_import_graphml_round_trip(simple_graph):
    exported = default_graph_export(simple_graph, "graphml")
    re_imported = default_graph_import(exported["content"], "graphml")
    nl = re_imported["node_link"]
    assert re_imported["node_count"] == 3
    assert re_imported["edge_count"] == 2
    assert nl["directed"] is True
    # Ensure node attributes survived
    alpha = next(n for n in nl["nodes"] if n["id"] == "A")
    assert alpha["label"] == "Alpha"
    assert alpha["weight"] == 0.5


def test_import_cytoscape_json_round_trip(simple_graph):
    exported = default_graph_export(simple_graph, "cytoscape_json")
    re_imported = default_graph_import(exported["content"], "cytoscape_json")
    nl = re_imported["node_link"]
    assert {n["id"] for n in nl["nodes"]} == {"A", "B", "C"}
    # Synthetic cytoscape edge ids should not leak back onto imported edges
    for edge in nl["links"]:
        assert "id" not in edge or not str(edge.get("id", "")).startswith("e")


def test_import_graphml_rejects_empty_content():
    with pytest.raises(ValueError, match="non-empty"):
        default_graph_import("", "graphml")


def test_import_graphml_rejects_malformed_xml():
    with pytest.raises(ValueError, match="invalid graphml"):
        default_graph_import("<graphml>not<valid/>", "graphml")


def test_import_cytoscape_rejects_non_dict():
    with pytest.raises(ValueError, match="dict"):
        default_graph_import("not a dict", "cytoscape_json")


def test_import_cytoscape_rejects_missing_elements():
    with pytest.raises(ValueError, match="elements"):
        default_graph_import({}, "cytoscape_json")


def test_import_node_link_json_rejects_malformed():
    with pytest.raises(ValueError, match="valid graph"):
        default_graph_import({"nope": "nope"}, "node_link_json")


def test_import_graphml_preserves_type_casts():
    xml = (
        '<?xml version="1.0"?>'
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">'
        '<key id="d0" for="node" attr.name="weight" attr.type="double"/>'
        '<key id="d1" for="node" attr.name="count" attr.type="int"/>'
        '<key id="d2" for="node" attr.name="flag" attr.type="boolean"/>'
        '<graph id="G" edgedefault="directed">'
        '<node id="A">'
        '<data key="d0">3.14</data>'
        '<data key="d1">42</data>'
        '<data key="d2">true</data>'
        '</node>'
        '</graph>'
        '</graphml>'
    )
    r = default_graph_import(xml, "graphml")
    node = r["node_link"]["nodes"][0]
    assert node["weight"] == 3.14
    assert node["count"] == 42
    assert node["flag"] is True


def test_import_cytoscape_skips_blocks_without_required_keys():
    payload = {
        "elements": {
            "nodes": [{"data": {"id": "A"}}, {"data": {}}, "not-a-dict"],
            "edges": [
                {"data": {"id": "e0", "source": "A", "target": "B"}},
                {"data": {"source": "A"}},  # no target
                {"data": {}},  # no source/target
            ],
        },
    }
    r = default_graph_import(payload, "cytoscape_json")
    assert r["node_count"] == 1
    assert r["edge_count"] == 1


# ----------------------------------------------------------------------
# Service layer
# ----------------------------------------------------------------------

def test_service_export_payload_delegates(fake_db, simple_graph):
    svc = GraphExportService(db=fake_db)
    r = svc.export_payload(simple_graph, "graphml")
    assert r["skipped_reason"] is None
    assert r["node_count"] == 3


def test_service_export_for_topic_loads_from_collection(fake_db, simple_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "question_set_id": "qs1",
        "topic_name": "geography",
        "networkx_json": simple_graph,
    })
    svc = GraphExportService(db=fake_db)
    r = svc.export_for_topic(
        question_set_id="qs1", topic_name="geography", fmt="cytoscape_json",
    )
    assert r["skipped_reason"] is None
    assert r["question_set_id"] == "qs1"
    assert r["topic_name"] == "geography"
    assert r["node_count"] == 3


def test_service_export_for_topic_missing_graph_flagged(fake_db):
    svc = GraphExportService(db=fake_db)
    r = svc.export_for_topic(
        question_set_id="qs1", topic_name="missing", fmt="graphml",
    )
    assert r["skipped_reason"] == "input_missing"


def test_service_export_for_topic_rejects_blank_ids(fake_db):
    svc = GraphExportService(db=fake_db)
    with pytest.raises(ValueError, match="question_set_id"):
        svc.export_for_topic(question_set_id="   ", topic_name="x", fmt="dot")
    with pytest.raises(ValueError, match="topic_name"):
        svc.export_for_topic(question_set_id="qs1", topic_name="", fmt="dot")


def test_service_export_for_topic_rejects_blank_user_name(fake_db):
    svc = GraphExportService(db=fake_db)
    with pytest.raises(ValueError, match="user_name"):
        svc.export_for_topic(
            question_set_id="qs1", topic_name="t", fmt="dot", user_name="   ",
        )


def test_service_export_for_topic_user_filter(fake_db, simple_graph):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {
            "question_set_id": "qs1", "topic_name": "t",
            "user_name": "alice", "networkx_json": simple_graph,
        },
        {
            "question_set_id": "qs1", "topic_name": "t",
            "user_name": "bob",
            "networkx_json": {"nodes": [], "links": []},
        },
    ])
    svc = GraphExportService(db=fake_db)
    r = svc.export_for_topic(
        question_set_id="qs1", topic_name="t", fmt="graphml",
        user_name="alice",
    )
    assert r["user_name"] == "alice"
    assert r["node_count"] == 3


def test_service_import_payload_delegates(simple_graph, fake_db):
    svc = GraphExportService(db=fake_db)
    exported = svc.export_payload(simple_graph, "cytoscape_json")
    re_imported = svc.import_payload(exported["content"], "cytoscape_json")
    assert re_imported["node_count"] == 3
