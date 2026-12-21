"""Built-in Databricks Model Serving connections for Eval Studio.

Each entry becomes a ``custom_http`` doc in the Mongo ``connections``
collection (upserted by name at app startup), so it shows up under
"Registered Connections" and the TEST button / eval runner call the
endpoint's ``/invocations`` URL.

Auth is ``databricks``: the request is signed with the running identity's
Databricks credentials (the app service principal in Databricks Apps), so
no token is stored. That identity needs CAN_QUERY on every endpoint below.

Bodies:
  * aa-discovery-agent, orchestrator-agent: the exact request bodies
    provided for these endpoints, sent as-is.
  * partner/classification/design/discovery agents had no body provided.
    They are ``agent/v1/responses`` endpoints, so they get the standard
    Responses-API body with the test/eval prompt as the user message.
  * deepeval_metrics_new: the provided ``dataframe_split`` shape with one
    row per call; the test/eval question fills the ``question`` column.
"""

from __future__ import annotations

import copy
from core.config import databricks_hostname
from core.time_utils import utc_now
from typing import Any, Dict, List

SERVING_HOST = databricks_hostname.rstrip("/")
SEED_TAG = "serving_endpoint_seed"

_AGENT_INPUTS_BODY: Dict[str, Any] = {
    "inputs": {
        "request_id": "1",
        "source": "random_source",
        "text_assessments": "text_assessments",
        "retrieval_assessments": "retrieval_assessments",
    }
}

_RESPONSES_AGENT_BODY: Dict[str, Any] = {
    "input": [{"role": "user", "content": "{{prompt}}"}]
}

# Columns: question, response, metrics_type, groundtruth.
# {{prompt}} is replaced by the eval question (or the TEST prompt).
_DEEPEVAL_BODY: Dict[str, Any] = {
    "dataframe_split": {
        "columns": ["question", "response", "metrics_type", "groundtruth"],
        "data": [
            ["{{prompt}}", "", "toxicity", ""],
        ],
    }
}

# (endpoint name, request body, inject_prompt)
_ENDPOINTS = [
    ("aa-discovery-agent", _AGENT_INPUTS_BODY, False),
    ("orchestrator-agent", _AGENT_INPUTS_BODY, False),
    ("partner-agent", _RESPONSES_AGENT_BODY, True),
    ("classification-agent", _RESPONSES_AGENT_BODY, True),
    ("design-agent", _RESPONSES_AGENT_BODY, True),
    ("discovery-agent", _RESPONSES_AGENT_BODY, True),
    ("deepeval_metrics_new", _DEEPEVAL_BODY, True),
]

SERVING_CONNECTION_NAMES = [name for name, _, _ in _ENDPOINTS]


def serving_connection_docs(created_by: str = "system") -> List[Dict[str, Any]]:
    now = utc_now().isoformat() + "Z"
    docs = []
    for name, body, inject_prompt in _ENDPOINTS:
        docs.append({
            "name": name,
            "connection_type": "custom_http",
            "base_url": f"{SERVING_HOST}/serving-endpoints/{name}/invocations",
            "auth_type": "databricks",
            "auth_value": "",
            "headers": {},
            "params": {
                "method": "POST",
                "body_template": copy.deepcopy(body),
                "query_params": {},
                "inject_prompt": inject_prompt,
            },
            "description": f"Databricks Model Serving endpoint {name}",
            "tags": ["eval_studio", SEED_TAG],
            "timeout_s": 300.0,
            "created_by": created_by,
            "created_at": now,
        })
    return docs


def seed_serving_connections(col) -> Dict[str, str]:
    """Idempotently upsert the built-in serving connections by name.

    Existing docs are replaced (keeping created_by/created_at) so config
    changes here take effect on the next deploy.
    """
    results = {}
    for doc in serving_connection_docs():
        existing = col.find_one({"name": doc["name"]})
        if existing:
            doc["created_by"] = existing.get("created_by") or doc["created_by"]
            doc["created_at"] = existing.get("created_at") or doc["created_at"]
            doc["updated_at"] = utc_now().isoformat() + "Z"
            col.replace_one({"_id": existing["_id"]}, doc)
            results[doc["name"]] = "updated"
        else:
            col.insert_one(doc)
            results[doc["name"]] = "inserted"
    return results


__all__ = ["SERVING_CONNECTION_NAMES", "serving_connection_docs", "seed_serving_connections"]
