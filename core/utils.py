
from fastapi import FastAPI, HTTPException,APIRouter,Depends,Body,UploadFile,File,Request
from databricks.sdk.service.files import FileInfo
from io import BytesIO
from pydantic import BaseModel,Field
import httpx
import requests
import pandas as pd
import os
import json
import uvicorn
import threading
from core import config
from concurrent.futures import ThreadPoolExecutor
from core.mongo_db import MongoDB, MongoUploader
from pymongo import MongoClient,UpdateOne
from bson import ObjectId
from databricks.sdk import WorkspaceClient
from databricks.sdk.core import Config
from typing import List, Dict, Any
from datetime import datetime
import uuid
import ast
import math
from collections import defaultdict
from statistics import mean

_TREEMAP_METRIC_COLS = ('quality', 'gramatical_accuracy', 'coverage')
_TREEMAP_AVG_COLS = (
    'quality_average',
    'gramatical_accuracy_average',
    'coverage_average',
)


def _ensure_treemap_metric_columns(pandas_df):
    """Default missing quality metrics to 0 for unscored Q&A rows."""
    for col in _TREEMAP_METRIC_COLS:
        if col not in pandas_df.columns:
            pandas_df[col] = 0.0
        else:
            pandas_df[col] = pandas_df[col].fillna(0.0)


def _compute_topic_metric_lookup(pandas_df):
    """Group by topic_name and return {topic_name: {averages...}}."""
    agg_df = pandas_df.groupby('topic_name').agg({
        'quality': 'mean',
        'gramatical_accuracy': 'mean',
        'coverage': 'mean',
    }).reset_index()
    agg_df['quality_average'] = (agg_df['quality'] * 100).round(2)
    agg_df['gramatical_accuracy_average'] = (agg_df['gramatical_accuracy'] * 100).round(2)
    agg_df['coverage_average'] = (agg_df['coverage'] * 100).round(2)
    agg_df = agg_df[['topic_name', *_TREEMAP_AVG_COLS]]
    result_dict = agg_df.to_dict(orient='records')
    return result_dict, {m['topic_name']: m for m in result_dict}


def _topic_metrics_node(name, metric_lookup, children=None):
    metrics = metric_lookup.get(name, {})
    return {
        "topic_name": name,
        "quality_average": metrics.get("quality_average", 0.0),
        "gramatical_accuracy_average": metrics.get("gramatical_accuracy_average", 0.0),
        "coverage_average": metrics.get("coverage_average", 0.0),
        "children": children or [],
    }


def _has_real_hierarchy(hierarchical_topics):
    if not hierarchical_topics:
        return False
    for item in hierarchical_topics[0].values():
        if item.get("Child_Left_ID") or item.get("Child_Right_ID"):
            return True
    return False


def _build_bertopic_hierarchy(hierarchical_topics, metric_lookup):
    nodes = {}
    children_map = defaultdict(list)
    for item in hierarchical_topics[0].values():
        pid, pname = item["Parent_ID"], item["Parent_Name"]
        nodes[pid] = pname
        for cid, cname in [
            (item.get("Child_Left_ID"), item.get("Child_Left_Name")),
            (item.get("Child_Right_ID"), item.get("Child_Right_Name")),
        ]:
            if cid and cname:
                nodes[cid] = cname
                children_map[pid].append(cid)

    def build_tree(node_id):
        child_nodes = [
            build_tree(child_id) for child_id in children_map.get(node_id, [])
        ]
        return _topic_metrics_node(nodes[node_id], metric_lookup, child_nodes)

    all_children = {cid for children in children_map.values() for cid in children}
    root_ids = [nid for nid in nodes if nid not in all_children]
    if not root_ids:
        return json.dumps({})
    return build_tree(root_ids[0])


def _build_flat_topic_hierarchy(result_dict):
    if not result_dict:
        return json.dumps({})
    children = [
        _topic_metrics_node(
            m["topic_name"],
            {m["topic_name"]: m},
        )
        for m in result_dict
    ]
    n = len(children)
    return {
        "topic_name": "All Topics",
        "quality_average": round(sum(c["quality_average"] for c in children) / n, 2),
        "gramatical_accuracy_average": round(
            sum(c["gramatical_accuracy_average"] for c in children) / n, 2
        ),
        "coverage_average": round(sum(c["coverage_average"] for c in children) / n, 2),
        "children": children,
    }


def generate_treemap_graph(pandas_df):
    if pandas_df is None or pandas_df.empty:
        return json.dumps({})

    _ensure_treemap_metric_columns(pandas_df)
    if 'topic_name' not in pandas_df.columns:
        return json.dumps({})

    result_dict, metric_lookup = _compute_topic_metric_lookup(pandas_df)
    hierarchical_topics = pandas_df['hierarchical_topics'].dropna().tolist()

    if _has_real_hierarchy(hierarchical_topics):
        return _build_bertopic_hierarchy(hierarchical_topics, metric_lookup)
    return _build_flat_topic_hierarchy(result_dict)

def fill_hierarchy(row):
    ht = row.get('hierarchical_topics', None)
    # Handle missing, NaN, empty dict/list
    if ht is None or (isinstance(ht, float)) or (isinstance(ht, (dict, list)) and len(ht) == 0):
        return {0: {"Parent_Name": row.get('topic_name', 'unknown'), "Parent_ID": "1"}}
    return ht

def calculate_average(unique_eval, evaluation_collection, metric_name, _user_id=None):
    # _user_id is accepted for call-site compatibility but intentionally not used
    # to filter: evaluation docs store an unreliable top-level user_name, so
    # filtering by it would drop all matches. Scoping is already done via
    # unique_eval (the selected evaluation/suite names).
    pipeline = [
        {"$match": {"evaluation_name": {"$in": unique_eval}}},
        {"$unwind": "$result"},
        {"$unwind": "$result"}, 
        {"$project": {"score": f"$result.{metric_name}.score"}},
        {"$group": {
            "_id": None,
            "average_score": {"$avg": "$score"}
        }}
    ]
    average_result = list(evaluation_collection.aggregate(pipeline))
    average_score = average_result[0]["average_score"] if average_result else None
    return round(average_score, 2) if average_score is not None else None

def _scores_for_metric(items, metric_name):
    """Extract numeric scores for a metric; skip missing or NaN values."""
    scores = []
    for item in items:
        if not isinstance(item, dict):
            continue
        blob = item.get(metric_name)
        if not isinstance(blob, dict):
            continue
        score = blob.get("score")
        if score is None:
            continue
        if isinstance(score, float) and math.isnan(score):
            continue
        scores.append(score)
    return scores


def _flatten_suite_runs(all_runs):
    if len(all_runs) > 1:
        return [
            (entry[0]["run_time"], entry[1]["result"])
            for entry in all_runs
            if entry and len(entry) > 1
        ]
    return [
        (entry[0]["run_time"], entry[0]["result"])
        for entry in all_runs
        if entry
    ]


def process_suite_bar_graph(suite_response):
    if not suite_response:
        return []
    all_runs = suite_response[0].get("suite_result") or []
    if not all_runs:
        return []

    flattened = _flatten_suite_runs(all_runs)

    metric_keys = (
        "accuracy_correctness_deepeval",
        "answer_relevancy",
        "bias",
        "toxicity",
        "answer_semantic_similarity",
        "answer_correctness",
    )

    results = []
    for run_time, result in flattened:
        if not isinstance(result, list):
            continue
        entry = {"run_time": run_time}
        for metric in metric_keys:
            scores = _scores_for_metric(result, metric)
            if scores:
                entry[metric] = round(mean(scores), 2)
        if len(entry) > 1:
            results.append(entry)
    return results

def _accumulate_eval_score_map(all_results):
    score_map = defaultdict(lambda: defaultdict(list))
    for item in all_results:
        ts = item.get('response_timestamp')
        if ts is None:
            continue
        ts_minute = ts.replace(second=0, microsecond=0)
        for metric, value in item.items():
            if isinstance(value, dict) and 'score' in value:
                score = value['score']
                if score is None or (isinstance(score, float) and math.isnan(score)):
                    continue
                score_map[ts_minute][metric].append(score)
    return score_map


def _bar_graph_entries_from_score_map(score_map):
    result = []
    for ts, metric_scores in sorted(score_map.items()):
        entry = {"run_time": ts}
        for metric, scores in metric_scores.items():
            entry[metric] = round(sum(scores) / len(scores), 2)
        result.append(entry)
    return result


def process_evaluation_bar_graph(eval_response):
    # Guard: an evaluation may have no runs yet (no 'result' key / empty).
    if not eval_response or not eval_response[0].get('result'):
        return []
    all_results = sum(eval_response[0]['result'], [])
    return _bar_graph_entries_from_score_map(_accumulate_eval_score_map(all_results))


def pat_workspace_client() -> WorkspaceClient:
    """Databricks client using DATABRICKS_API_KEY (PAT) only."""
    return WorkspaceClient(
        config=Config(
            host=config.databricks_hostname,
            token=config.api_key,
            auth_type="pat",
        )
    )
