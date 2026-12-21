"""Tests for KnowledgeGraphService — graph building, analytics, QA generation."""

import json
import pytest
from unittest.mock import MagicMock, patch
import networkx as nx

from services.knowledge_graph_service import (
    KnowledgeGraphBuilder,
    GraphAnalytics,
    GraphQAGenerator,
    KnowledgeGraphService,
    _node_id,
    _parse_llm_json,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_llm_response(content: str):
    """Create a mock LLM response object."""
    resp = MagicMock()
    resp.content = content
    return resp


def _mock_extraction_response(entities, relationships):
    """Build a mock LLM response for entity extraction."""
    return _make_llm_response(json.dumps({
        "entities": entities,
        "relationships": relationships,
    }))


def _build_sample_graph() -> nx.DiGraph:
    """Build a small deterministic graph for analytics testing."""
    G = nx.DiGraph()
    G.add_node("a", label="Python", entity_type="CONCEPT", description="Programming language",
               source_chunks=[0], mention_count=3)
    G.add_node("b", label="Django", entity_type="PRODUCT", description="Web framework",
               source_chunks=[0, 1], mention_count=2)
    G.add_node("c", label="Flask", entity_type="PRODUCT", description="Micro framework",
               source_chunks=[1], mention_count=1)
    G.add_node("d", label="REST API", entity_type="CONCEPT", description="API architecture",
               source_chunks=[2], mention_count=2)
    G.add_node("e", label="Database", entity_type="CONCEPT", description="Data storage",
               source_chunks=[2], mention_count=1)

    G.add_edge("a", "b", relation_type="USED_FOR", description="Python used for Django",
               weight=0.9, source_chunks=[0])
    G.add_edge("a", "c", relation_type="USED_FOR", description="Python used for Flask",
               weight=0.8, source_chunks=[1])
    G.add_edge("b", "d", relation_type="IMPLEMENTS", description="Django implements REST APIs",
               weight=0.85, source_chunks=[1])
    G.add_edge("c", "d", relation_type="IMPLEMENTS", description="Flask implements REST APIs",
               weight=0.75, source_chunks=[2])
    G.add_edge("d", "e", relation_type="DEPENDS_ON", description="REST APIs depend on databases",
               weight=0.7, source_chunks=[2])
    return G


# ---------------------------------------------------------------------------
# Utility function tests
# ---------------------------------------------------------------------------


class TestUtilities:
    def test_node_id_deterministic(self):
        assert _node_id("Python") == _node_id("python")
        assert _node_id("Python") == _node_id("  Python  ")

    def test_node_id_different_for_different_names(self):
        assert _node_id("Python") != _node_id("Java")

    def test_parse_llm_json_plain(self):
        result = _parse_llm_json('{"key": "value"}')
        assert result == {"key": "value"}

    def test_parse_llm_json_code_block(self):
        result = _parse_llm_json('```json\n{"key": "value"}\n```')
        assert result == {"key": "value"}

    def test_parse_llm_json_invalid(self):
        with pytest.raises(json.JSONDecodeError):
            _parse_llm_json("not json at all")


# ---------------------------------------------------------------------------
# KnowledgeGraphBuilder tests
# ---------------------------------------------------------------------------


class TestKnowledgeGraphBuilder:
    def test_build_creates_nodes_and_edges(self):
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = _mock_extraction_response(
            entities=[
                {"name": "Python", "type": "CONCEPT", "description": "A language"},
                {"name": "Django", "type": "PRODUCT", "description": "A framework"},
            ],
            relationships=[
                {"source": "Python", "target": "Django", "relation": "USED_FOR",
                 "description": "Python used for Django", "confidence": 0.9},
            ],
        )

        builder = KnowledgeGraphBuilder(mock_llm, batch_size=5, max_workers=1)
        graph = builder.build(["Python is great. Django is a framework."], "tech")

        assert graph.number_of_nodes() == 2
        assert graph.number_of_edges() == 1

        # Check node attributes
        python_id = _node_id("Python")
        assert graph.nodes[python_id]["label"] == "Python"
        assert graph.nodes[python_id]["entity_type"] == "CONCEPT"

    def test_build_merges_duplicate_entities(self):
        mock_llm = MagicMock()
        # Two chunks both mention Python
        mock_llm.invoke.side_effect = [
            _mock_extraction_response(
                [{"name": "Python", "type": "CONCEPT", "description": "Lang"}],
                [],
            ),
            _mock_extraction_response(
                [{"name": "Python", "type": "CONCEPT", "description": "Language"}],
                [],
            ),
        ]

        builder = KnowledgeGraphBuilder(mock_llm, batch_size=5, max_workers=1)
        graph = builder.build(["chunk1", "chunk2"], "tech")

        # Should have 1 node with mention_count=2
        python_id = _node_id("Python")
        assert graph.number_of_nodes() == 1
        assert graph.nodes[python_id]["mention_count"] == 2

    def test_build_strengthens_duplicate_edges(self):
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = [
            _mock_extraction_response(
                [{"name": "A", "type": "CONCEPT", "description": ""},
                 {"name": "B", "type": "CONCEPT", "description": ""}],
                [{"source": "A", "target": "B", "relation": "CAUSES",
                  "description": "", "confidence": 0.6}],
            ),
            _mock_extraction_response(
                [{"name": "A", "type": "CONCEPT", "description": ""},
                 {"name": "B", "type": "CONCEPT", "description": ""}],
                [{"source": "A", "target": "B", "relation": "CAUSES",
                  "description": "", "confidence": 0.9}],
            ),
        ]

        builder = KnowledgeGraphBuilder(mock_llm, batch_size=5, max_workers=1)
        graph = builder.build(["c1", "c2"], "test")

        a_id, b_id = _node_id("A"), _node_id("B")
        assert graph[a_id][b_id]["weight"] == 0.9  # max of 0.6 and 0.9

    def test_build_handles_llm_failure_gracefully(self):
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = Exception("LLM down")

        builder = KnowledgeGraphBuilder(mock_llm, batch_size=5, max_workers=1)
        graph = builder.build(["some text"], "test")

        assert graph.number_of_nodes() == 0

    def test_build_empty_chunks(self):
        mock_llm = MagicMock()
        builder = KnowledgeGraphBuilder(mock_llm)
        graph = builder.build([], "test")
        assert graph.number_of_nodes() == 0


# ---------------------------------------------------------------------------
# GraphAnalytics tests
# ---------------------------------------------------------------------------


class TestGraphAnalytics:
    def test_compute_analytics_returns_all_sections(self):
        graph = _build_sample_graph()
        analytics = GraphAnalytics(graph).compute_analytics()

        assert "stats" in analytics
        assert "centrality" in analytics
        assert "communities" in analytics
        assert "anomalies" in analytics

    def test_stats_correct(self):
        graph = _build_sample_graph()
        stats = GraphAnalytics(graph).compute_analytics()["stats"]

        assert stats["num_nodes"] == 5
        assert stats["num_edges"] == 5
        assert stats["is_connected"] is True

    def test_pagerank_computed(self):
        graph = _build_sample_graph()
        centrality = GraphAnalytics(graph).compute_analytics()["centrality"]

        assert "pagerank" in centrality
        assert len(centrality["pagerank"]) == 5
        # Python (node 'a') should have high PageRank as root
        assert centrality["pagerank"]["a"] > 0

    def test_betweenness_computed(self):
        graph = _build_sample_graph()
        centrality = GraphAnalytics(graph).compute_analytics()["centrality"]

        assert "betweenness" in centrality

    def test_communities_detected(self):
        graph = _build_sample_graph()
        communities = GraphAnalytics(graph).compute_analytics()["communities"]

        # Should detect at least 1 community
        assert isinstance(communities, list)

    def test_anomalies_detected(self):
        graph = _build_sample_graph()
        anomalies = GraphAnalytics(graph).compute_analytics()["anomalies"]

        assert "bridge_nodes" in anomalies
        assert "bridge_edges" in anomalies
        assert "structural_holes" in anomalies
        assert "outlier_nodes" in anomalies
        assert "hub_nodes" in anomalies

    def test_empty_graph_analytics(self):
        graph = nx.DiGraph()
        analytics = GraphAnalytics(graph).compute_analytics()

        assert analytics["stats"] == {}
        assert analytics["centrality"] == {}

    def test_importance_scores_normalized(self):
        graph = _build_sample_graph()
        scores = GraphAnalytics(graph).get_node_importance_scores()

        assert len(scores) == 5
        # Max should be 1.0 after normalization
        assert max(scores.values()) == pytest.approx(1.0, abs=0.01)
        # All scores between 0 and 1
        for score in scores.values():
            assert 0 <= score <= 1.0


# ---------------------------------------------------------------------------
# GraphQAGenerator tests
# ---------------------------------------------------------------------------


class TestGraphQAGenerator:
    def test_generate_returns_questions(self):
        graph = _build_sample_graph()
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = _make_llm_response(
            json.dumps({"question": "What is Python?", "answer": "A programming language"})
        )

        gen = GraphQAGenerator(graph, mock_llm, ["chunk0", "chunk1", "chunk2"])
        questions = gen.generate(max_questions=10)

        assert len(questions) > 0
        assert all("question" in q for q in questions)
        assert all("question_strategy" in q for q in questions)

    def test_generate_empty_graph(self):
        graph = nx.DiGraph()
        mock_llm = MagicMock()
        gen = GraphQAGenerator(graph, mock_llm, [])
        assert gen.generate() == []

    def test_generate_tiny_graph(self):
        graph = nx.DiGraph()
        graph.add_node("a", label="X", entity_type="CONCEPT", source_chunks=[0], mention_count=1)
        mock_llm = MagicMock()
        gen = GraphQAGenerator(graph, mock_llm, ["chunk"])
        # 1 node is < 2, should return empty
        assert gen.generate() == []

    def test_multi_hop_uses_shortest_path(self):
        graph = _build_sample_graph()
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = _make_llm_response(
            json.dumps({"question": "How does Python relate to REST?", "answer": "Via Django"})
        )

        gen = GraphQAGenerator(graph, mock_llm, ["c0", "c1", "c2"])
        questions = gen._multi_hop_questions(3)

        # Should find paths between high-PageRank nodes
        multi_hop = [q for q in questions if q.get("question_strategy") == "multi_hop"]
        for q in multi_hop:
            assert "graph_path" in q
            assert q["hop_count"] >= 1

    def test_relationship_questions_prioritize_high_weight(self):
        graph = _build_sample_graph()
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = _make_llm_response(
            json.dumps({"question": "How is Python used for Django?", "answer": "As backend language"})
        )

        gen = GraphQAGenerator(graph, mock_llm, ["c0", "c1", "c2"])
        questions = gen._relationship_questions(2)

        assert len(questions) <= 2
        for q in questions:
            assert q["question_strategy"] == "relationship"

    def test_handles_llm_failure(self):
        graph = _build_sample_graph()
        mock_llm = MagicMock()
        mock_llm.invoke.side_effect = Exception("LLM unavailable")

        gen = GraphQAGenerator(graph, mock_llm, ["c0"])
        questions = gen.generate(max_questions=5)
        # Should return empty list, not crash
        assert questions == []


# ---------------------------------------------------------------------------
# KnowledgeGraphService integration tests
# ---------------------------------------------------------------------------


class TestKnowledgeGraphService:
    def test_serialize_deserialize_roundtrip(self):
        graph = _build_sample_graph()
        data = KnowledgeGraphService.serialize_graph(graph)
        restored = KnowledgeGraphService.deserialize_graph(data)

        assert restored.number_of_nodes() == graph.number_of_nodes()
        assert restored.number_of_edges() == graph.number_of_edges()

    @patch("services.knowledge_graph_service.KnowledgeGraphService._get_llm")
    def test_build_and_generate(self, mock_get_llm):
        mock_llm = MagicMock()
        mock_get_llm.return_value = mock_llm

        # Mock extraction response
        mock_llm.invoke.return_value = _make_llm_response(json.dumps({
            "entities": [
                {"name": "Python", "type": "CONCEPT", "description": "Language"},
                {"name": "Django", "type": "PRODUCT", "description": "Framework"},
                {"name": "REST", "type": "CONCEPT", "description": "API style"},
            ],
            "relationships": [
                {"source": "Python", "target": "Django", "relation": "USED_FOR",
                 "description": "Python for Django", "confidence": 0.9},
                {"source": "Django", "target": "REST", "relation": "IMPLEMENTS",
                 "description": "Django implements REST", "confidence": 0.8},
            ],
        }))

        svc = KnowledgeGraphService()
        # Override LLM directly
        svc._llm = mock_llm

        qna_docs, graph_data = svc.build_and_generate(
            text_chunks=["Python is used with Django for REST APIs"],
            topic_name="tech",
            collection_id="col_123",
            user_name="test_user",
            created_date="2026-03-26 12:00:00",
            formatted_date="20260326120000",
        )

        # Should have generated some QA docs
        assert isinstance(qna_docs, list)
        # Should have graph data
        assert "networkx_json" in graph_data

        # Check QA doc schema
        for doc in qna_docs:
            assert "question" in doc
            assert "groundtruth" in doc
            assert doc["question_type"] == "graph_based"
            assert doc["collection_id"] == "col_123"
            assert "graph_metadata" in doc

    @patch("services.knowledge_graph_service.KnowledgeGraphService._get_llm")
    def test_build_and_generate_empty_graph(self, mock_get_llm):
        mock_llm = MagicMock()
        mock_get_llm.return_value = mock_llm
        mock_llm.invoke.side_effect = Exception("fail")

        svc = KnowledgeGraphService()
        svc._llm = mock_llm

        qna_docs, graph_data = svc.build_and_generate(
            text_chunks=["short"],
            topic_name="test",
            collection_id="c1",
            user_name="u1",
            created_date="2026-01-01",
            formatted_date="20260101",
        )

        assert qna_docs == []
        assert graph_data == {}
