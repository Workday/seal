"""Inclusion projection in the PostgreSQL store must match MongoDB.

Dotted paths through arrays keep the array shape and apply to every element,
at any depth. The Reports endpoints project ``result.<metric>.score`` from
``result: [[row, ...], ...]`` (one list per run); the old code returned no
``result`` at all, so every Reports chart was empty. No database needed.
"""

from datetime import datetime

import pytest

pg_store = pytest.importorskip("core.pg_store")
from core.utils import process_evaluation_bar_graph, process_suite_bar_graph  # noqa: E402

_project = pg_store._project

# Same paths as app._EVAL_BAR_GRAPH_PROJECTION.
EVAL_BAR_GRAPH_PROJECTION = {
    "result.response_timestamp": 1,
    "_id": 0,
    "result.answer_semantic_similarity.score": 1,
    "result.bias.score": 1,
    "result.toxicity.score": 1,
    "result.accuracy_correctness_deepeval.score": 1,
    "result.answer_relevancy.score": 1,
    "result.answer_correctness.score": 1,
}

T1 = datetime(2026, 11, 30, 10, 0, 5)
T2 = datetime(2026, 11, 30, 11, 30, 7)


def _row(ts, similarity, topic="leave"):
    return {
        "question": "q",
        "actual_output": "long answer",
        "topic_name": topic,
        "response_timestamp": ts,
        "answer_semantic_similarity": {"score": similarity, "reason": "r"},
        "bias": {"score": 0.0},
        "toxicity": {"score": 0.0},
        "answer_relevancy": {"score": 0.8},
        "answer_correctness": {"score": 0.5},
        "accuracy_correctness_deepeval": {"score": 0.55},
    }


def _eval_doc():
    return {
        "_id": "e1",
        "evaluation_name": "partner_test",
        "result": [[_row(T1, 0.8), _row(T1, 0.84)], [_row(T2, 0.82, topic="pay")]],
    }


def test_bar_graph_projection_keeps_nested_run_lists():
    got = _project(_eval_doc(), EVAL_BAR_GRAPH_PROJECTION)
    assert set(got) == {"result"}
    assert [len(run) for run in got["result"]] == [2, 1]
    first = got["result"][0][0]
    assert first["response_timestamp"] == T1
    assert first["answer_semantic_similarity"] == {"score": 0.8}  # "reason" dropped
    assert "actual_output" not in first and "question" not in first


def test_bar_graph_has_one_point_per_run():
    bars = process_evaluation_bar_graph([_project(_eval_doc(), EVAL_BAR_GRAPH_PROJECTION)])
    assert [b["run_time"] for b in bars] == [T1.replace(second=0), T2.replace(second=0)]
    assert bars[0]["answer_semantic_similarity"] == pytest.approx(0.82)
    assert bars[1]["answer_semantic_similarity"] == pytest.approx(0.82)
    assert bars[0]["answer_correctness"] == pytest.approx(0.5)


def test_suite_projection_feeds_suite_bar_graph():
    suite = {
        "_id": "s1",
        "data": [{"evaluation_name": "a"}, {"evaluation_name": "b"}],
        # Each run is [run metadata, run results] (see core.utils._flatten_suite_runs).
        "suite_result": [
            [{"run_time": T1, "extra": 1}, {"result": [_row(T1, 0.6)], "extra": 1}],
            [{"run_time": T2, "extra": 2}, {"result": [_row(T2, 0.9)], "extra": 2}],
        ],
    }
    got = _project(suite, {"suite_result.result": 1, "_id": 0, "suite_result.run_time": 1})
    assert got["suite_result"][1][0] == {"run_time": T2}
    assert "extra" not in got["suite_result"][0][1]
    bars = process_suite_bar_graph([got])
    assert [b["answer_semantic_similarity"] for b in bars] == pytest.approx([0.6, 0.9])
    names = _project(suite, {"data.evaluation_name": 1, "_id": 0})
    assert names == {"data": [{"evaluation_name": "a"}, {"evaluation_name": "b"}]}


def test_topic_projection_returns_every_row():
    got = _project(_eval_doc(), {"result.topic_name": 1, "_id": 0})
    topics = [item["topic_name"] for group in got["result"] for item in group if item]
    assert topics == ["leave", "leave", "pay"]


def test_mongo_edge_cases():
    doc = {"_id": 7, "a": [1, {"b": 2, "c": 3}, {"c": 4}, [{"b": 5}]], "s": 5, "m": {}}
    # Scalars in arrays are dropped, documents without the field become {}.
    assert _project(doc, {"a.b": 1}) == {"_id": 7, "a": [{"b": 2}, {}, [{"b": 5}]]}
    # Outside arrays, a path through a scalar or to a missing field is omitted.
    assert _project(doc, {"s.x": 1, "m.x": 1, "_id": 0}) == {}
    assert _project({"b": {"c": 1}}, {"b.x": 1, "_id": 0}) == {}
    # Parent and child paths together keep the whole parent.
    assert _project(doc, {"a": 1, "a.b": 1, "_id": 0}) == {"a": doc["a"]}
    assert _project(doc, {"a.b": 1, "a": 1, "_id": 0}) == {"a": doc["a"]}


def test_flat_and_exclusion_projections_unchanged():
    doc = {"_id": "x", "k": 3, "g": "odd", "meta": {"user": "u1", "n": 2}}
    assert _project(doc, {"k": 1, "_id": 0}) == {"k": 3}
    assert _project(doc, {"k": 1}) == {"_id": "x", "k": 3}
    assert _project(doc, {"meta.user": 1, "_id": 0}) == {"meta": {"user": "u1"}}
    assert _project(doc, {"meta": 0}) == {"_id": "x", "k": 3, "g": "odd"}
    assert _project(doc, None) is doc


def test_projection_copies_values():
    doc = _eval_doc()
    got = _project(doc, EVAL_BAR_GRAPH_PROJECTION)
    got["result"][0][0]["bias"]["score"] = 99
    assert doc["result"][0][0]["bias"]["score"] == pytest.approx(0.0)
