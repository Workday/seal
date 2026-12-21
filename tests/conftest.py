"""
Shared pytest fixtures for SEAL eval platform tests.

Provides:
- Mock MongoDB (dict-backed fake collections)
- Mock Databricks token provider
- Mock ChatDatabricks LLM
- Mock HTTP requests
- FastAPI TestClient
- Sample test data
"""

import sys
import os
import types
from unittest.mock import MagicMock, patch
from datetime import datetime

import pytest

# ---------------------------------------------------------------------------
# Ensure project root is on sys.path so imports resolve
# ---------------------------------------------------------------------------
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# ---------------------------------------------------------------------------
# Mock the config module BEFORE any service imports, because
# config.py may contain syntax errors (empty assignments) or require
# environment variables that are not set in CI/test environments.
# ---------------------------------------------------------------------------
_mock_config = types.ModuleType("config")
_mock_config.generic_model_name = "test-model"
_mock_config.llm_model = "test-llm"
_mock_config.faithful_model = "test-faithful"
_mock_config.embedding_model = "databricks-bge-large-en"
_mock_config.api_base_serving_endpoint = "https://test.databricks.com/serving-endpoints/"
_mock_config.chunk_size = 512
_mock_config.chunk_overlap = 0
_mock_config.databricks_host = "test.databricks.com"
_mock_config.databricks_hostname = "https://test.databricks.com"
_mock_config.collection_name = "generated_qna"
_mock_config.input_documents_collection = "input_documents"
_mock_config.evaluation_collection = "eval_collection"
_mock_config.suite_collection = "suite_collection"
_mock_config.extraction_results_collection = "extraction_results"
_mock_config.corpus_collection = "corpus"
_mock_config.gtm_companion_app_url = "https://test-gtm.databricksapps.com"
_mock_config.gtm_companion_default_user = "test@example.com"
_mock_config.gtm_companion_connection_id = "gtm_companion"
_mock_config.success_companion_app_url = "https://test-success.databricksapps.com"
_mock_config.deal_companion_app_url = "https://test-deal.databricksapps.com"
_mock_config.success_companion_connection_id = "success_companion"
_mock_config.deal_companion_connection_id = "deal_companion"
_mock_config.mlflow_unified_uc_table = "test.catalog.mlflow_traces"
_mock_config.gtm_labels_uc_table = "test.catalog.labels"
_mock_config.agentforce_uc_table = "test.catalog.agentforce"
_mock_config.aisera_url = "https://test.aisera.cloud/api/receive"
_mock_config.gtm_companion_models = [
    "databricks-claude-sonnet-5",
    "databricks-claude-sonnet-4-6",
    "databricks-claude-3-7-sonnet",
]
_mock_config.is_gtm_companion_connection = (
    lambda c: bool(c) and c.split(":", 1)[0] in ("gtm_companion", "gtm_companion_dev")
)
_mock_config.gtm_companion_model_override = (
    lambda c: (c.split(":", 1)[1].strip() or None)
    if c and ":" in c and c.split(":", 1)[0] in ("gtm_companion", "gtm_companion_dev")
    else None
)
_mock_config.success_companion_models = list(_mock_config.gtm_companion_models)
_mock_config.deal_companion_models = list(_mock_config.gtm_companion_models)
_mock_config.is_success_companion_connection = (
    lambda c: bool(c) and c.split(":", 1)[0] == "success_companion"
)
_mock_config.success_companion_model_override = (
    lambda c: (c.split(":", 1)[1].strip() or None)
    if c and ":" in c and c.split(":", 1)[0] == "success_companion"
    else None
)
_mock_config.is_deal_companion_connection = (
    lambda c: bool(c) and c.split(":", 1)[0] == "deal_companion"
)
_mock_config.deal_companion_model_override = (
    lambda c: (c.split(":", 1)[1].strip() or None)
    if c and ":" in c and c.split(":", 1)[0] == "deal_companion"
    else None
)
_mock_config.mongo_uri = "mongodb://localhost:27017"
_mock_config.database_name = "seal_test"
_mock_config.env = "TEST"
_mock_config.deepeval_metrics_endpoint = "https://test.databricks.com/serving-endpoints/deepeval_metrics/invocations"
_mock_config.api_key = "test-api-key"
_mock_config.antropic_llm = "test-anthropic"
sys.modules["config"] = _mock_config
sys.modules["core.config"] = _mock_config


# Also mock mongo_db to prevent real MongoDB connections at import time
_mock_mongo_module = types.ModuleType("mongo_db")


class _MockMongoDB:
    def __init__(self, uri=None, db_name=None):
        self.db = MagicMock()
    def get_collection(self, name):
        return MagicMock()
    def close(self):
        pass  # Test double: no persistent connection to close


class _MockMongoUploader:
    def __init__(self, *args, **kwargs):
        pass  # Accept ctor args; no upload state in tests


class _MockMongoFileStore:
    def __init__(self, *args, **kwargs):
        pass  # Accept ctor args; no file-store state in tests
    def store(self, filename, content, **metadata):
        return "mock_gridfs_id"
    def get(self, file_id):
        return b""
    def get_to_tempfile(self, file_id, suffix=""):
        import tempfile as _tf
        tmp = _tf.NamedTemporaryFile(delete=False, suffix=suffix)
        tmp.close()
        return tmp.name
    def delete(self, file_id):
        pass  # No-op: in-memory store has no delete side effects
    def exists(self, file_id):
        return False


_mock_mongo_module.MongoDB = _MockMongoDB
_mock_mongo_module.MongoUploader = _MockMongoUploader
_mock_mongo_module.MongoFileStore = _MockMongoFileStore
sys.modules["mongo_db"] = _mock_mongo_module
sys.modules["core.mongo_db"] = _mock_mongo_module


# ---------------------------------------------------------------------------
# Fake MongoDB layer
# ---------------------------------------------------------------------------

class FakeCursor:
    """Mimics a PyMongo cursor with sort/limit/chaining."""

    def __init__(self, docs):
        self._docs = list(docs)
        self._next_iter = None

    def sort(self, key, direction=-1):
        try:
            self._docs.sort(key=lambda d: d.get(key, ""), reverse=(direction == -1))
        except TypeError:
            pass
        self._next_iter = None
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        self._next_iter = None
        return self

    def __iter__(self):
        return iter(self._docs)

    def __next__(self):
        if self._next_iter is None:
            self._next_iter = iter(self._docs)
        return next(self._next_iter)

    def __list__(self):
        return self._docs


def _mongo_compare_op(val, op: str, opval, key, doc) -> bool | None:
    """Return False if comparison fails, True if op handled and passed, None if unknown op."""
    if op == "$in":
        return val in opval
    if op == "$ne":
        return val != opval
    if op == "$gte":
        return val is not None and val >= opval
    if op == "$lte":
        return val is not None and val <= opval
    if op == "$gt":
        return val is not None and val > opval
    if op == "$lt":
        return val is not None and val < opval
    if op == "$exists":
        return bool(opval) == (key in doc)
    return None


def _mongo_match_operator(val, op, opval, key, doc) -> bool:
    result = _mongo_compare_op(val, op, opval, key, doc)
    if result is None:
        return True
    return result


class FakeCollection:
    """In-memory MongoDB collection backed by a list of dicts."""

    def __init__(self, name="test"):
        self.name = name
        self._docs = []

    def _next_id(self):
        try:
            from bson import ObjectId as _OID
            return _OID()
        except Exception:
            self._seq = getattr(self, "_seq", 0) + 1
            return f"oid-{self._seq}"

    def _match(self, doc, query):
        """Simple query matcher supporting basic MongoDB operators."""
        for key, condition in query.items():
            if key == "$and":
                if not all(self._match(doc, sub) for sub in condition):
                    return False
                continue
            if key == "$or":
                if not any(self._match(doc, sub) for sub in condition):
                    return False
                continue

            if not self._match_scalar_field(doc, key, condition):
                return False
        return True

    def _match_scalar_field(self, doc, key, condition):
        val = doc.get(key)
        if isinstance(condition, dict):
            for op, opval in condition.items():
                if not _mongo_match_operator(val, op, opval, key, doc):
                    return False
            return True
        return val == condition

    def _project(self, doc, projection):
        if not projection:
            return dict(doc)
        include_keys = [k for k, v in projection.items() if v and k != "_id"]
        exclude_keys = [k for k, v in projection.items() if not v]
        if include_keys:
            result = {k: doc[k] for k in include_keys if k in doc}
            if "_id" not in exclude_keys and "_id" in doc:
                result["_id"] = doc["_id"]
            return result
        result = dict(doc)
        for k in exclude_keys:
            result.pop(k, None)
        return result

    def find(self, query=None, projection=None):
        query = query or {}
        matched = [d for d in self._docs if self._match(d, query)]
        if projection:
            matched = [self._project(d, projection) for d in matched]
        return FakeCursor(matched)

    def find_one(self, query=None, projection=None):
        query = query or {}
        for d in self._docs:
            if self._match(d, query):
                return self._project(d, projection) if projection else dict(d)
        return None

    def insert_one(self, doc):
        doc = dict(doc)
        if "_id" not in doc:
            doc["_id"] = self._next_id()
        self._docs.append(doc)
        result = MagicMock()
        result.inserted_id = doc["_id"]
        return result

    def insert_many(self, docs):
        ids = []
        for d in docs:
            d = dict(d)
            if "_id" not in d:
                d["_id"] = self._next_id()
            self._docs.append(d)
            ids.append(d["_id"])
        result = MagicMock()
        result.inserted_ids = ids
        return result

    def update_one(self, query, update, upsert=False):
        doc = None
        for d in self._docs:
            if self._match(d, query):
                doc = d
                break
        if doc is None and upsert:
            doc = dict(query)
            if "_id" not in doc:
                doc["_id"] = self._next_id()
            self._docs.append(doc)
        if doc is not None and "$set" in update:
            doc.update(update["$set"])
        result = MagicMock()
        result.modified_count = 1 if doc else 0
        result.upserted_id = doc["_id"] if doc and upsert else None
        return result

    def replace_one(self, query, replacement, upsert=False):
        replacement = dict(replacement)
        for i, d in enumerate(self._docs):
            if self._match(d, query):
                if "_id" in d and "_id" not in replacement:
                    replacement["_id"] = d["_id"]
                self._docs[i] = replacement
                result = MagicMock()
                result.modified_count = 1
                result.upserted_id = None
                return result
        if upsert:
            if "_id" not in replacement:
                try:
                    replacement["_id"] = self._next_id()
                except Exception:
                    replacement["_id"] = f"oid-{len(self._docs) + 1}"
            self._docs.append(replacement)
            result = MagicMock()
            result.modified_count = 0
            result.upserted_id = replacement["_id"]
            return result
        result = MagicMock()
        result.modified_count = 0
        result.upserted_id = None
        return result

    def count_documents(self, query=None):
        query = query or {}
        return sum(1 for d in self._docs if self._match(d, query))

    def update_many(self, query, update):
        count = 0
        for d in self._docs:
            if self._match(d, query):
                if "$set" in update:
                    d.update(update["$set"])
                count += 1
        result = MagicMock()
        result.modified_count = count
        return result

    def delete_one(self, query):
        for i, d in enumerate(self._docs):
            if self._match(d, query):
                self._docs.pop(i)
                result = MagicMock()
                result.deleted_count = 1
                return result
        result = MagicMock()
        result.deleted_count = 0
        return result

    def delete_many(self, query):
        before = len(self._docs)
        self._docs = [d for d in self._docs if not self._match(d, query)]
        result = MagicMock()
        result.deleted_count = before - len(self._docs)
        return result

    def aggregate(self, pipeline):
        """Very minimal aggregation -- returns empty list by default.

        Tests that need aggregation should pre-populate or mock this method.
        """
        return []


class FakeMongoDB:
    """Drop-in replacement for mongo_db.MongoDB."""

    def __init__(self):
        self._collections = {}

    def get_collection(self, name):
        if name not in self._collections:
            self._collections[name] = FakeCollection(name)
        return self._collections[name]

    def close(self):
        pass  # Test double: no persistent connection to close


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fake_db():
    """Provide a fresh in-memory FakeMongoDB instance."""
    return FakeMongoDB()


@pytest.fixture
def token_provider():
    """Return a callable that returns a static test token."""
    return lambda: "test-token"


@pytest.fixture
def mock_llm_response():
    """Factory that creates a mock LLM response object."""
    def _make(content: str):
        resp = MagicMock()
        resp.content = content
        return resp
    return _make


@pytest.fixture
def sample_qa_docs():
    """Sample Q/A documents as stored in MongoDB generated_qna collection."""
    return [
        {
            "question_set_id": "qs-001",
            "question": "What is the capital of France?",
            "groundtruth": "Paris is the capital of France.",
            "chunk": "France is a country in Europe. Its capital is Paris.",
            "topic_name": "geography",
            "quality": 0.9,
            "coverage": 0.85,
            "gramatical_accuracy": 0.95,
            "toxicity_score": 0.01,
            "bias_score": 0.02,
            "user_name": "test-user",
            "creation_date": datetime(2025, 1, 1),
        },
        {
            "question_set_id": "qs-001",
            "question": "What is the largest planet?",
            "groundtruth": "Jupiter is the largest planet in our solar system.",
            "chunk": "Jupiter is the largest planet in the solar system.",
            "topic_name": "astronomy",
            "quality": 0.85,
            "coverage": 0.8,
            "gramatical_accuracy": 0.9,
            "toxicity_score": 0.0,
            "bias_score": 0.0,
            "user_name": "test-user",
            "creation_date": datetime(2025, 1, 2),
        },
        {
            "question_set_id": "qs-001",
            "question": "Who wrote Romeo and Juliet?",
            "groundtruth": "William Shakespeare wrote Romeo and Juliet.",
            "chunk": "Shakespeare is a famous English playwright.",
            "topic_name": "literature",
            "quality": 0.7,
            "coverage": 0.6,
            "gramatical_accuracy": 0.88,
            "toxicity_score": 0.0,
            "bias_score": 0.05,
            "user_name": "test-user",
            "creation_date": datetime(2025, 1, 3),
        },
    ]


@pytest.fixture
def sample_corpus_chunks():
    """Sample corpus chunks for coverage tests."""
    return [
        "France is a country in Europe. Its capital is Paris.",
        "Jupiter is the largest planet in the solar system.",
        "Shakespeare wrote many plays including Romeo and Juliet.",
        "The theory of relativity was proposed by Albert Einstein.",
    ]


@pytest.fixture
def sample_evaluation_doc():
    """Sample evaluation document as stored in eval_collection."""
    return {
        "evaluation_name": "test-eval",
        "user_name": "test-user",
        "result": [
            [
                {
                    "accuracy_correctness_deepeval": {"score": 0.8},
                    "answer_relevancy": {"score": 0.75},
                    "bias": {"score": 0.1},
                    "toxicity": {"score": 0.05},
                    "answer_semantic_similarity": {"score": 0.85},
                    "answer_correctness": {"score": 0.9},
                },
                {
                    "accuracy_correctness_deepeval": {"score": 0.7},
                    "answer_relevancy": {"score": 0.8},
                    "bias": {"score": 0.15},
                    "toxicity": {"score": 0.02},
                    "answer_semantic_similarity": {"score": 0.82},
                    "answer_correctness": {"score": 0.88},
                },
            ],
            [
                {
                    "accuracy_correctness_deepeval": {"score": 0.85},
                    "answer_relevancy": {"score": 0.78},
                    "bias": {"score": 0.08},
                    "toxicity": {"score": 0.03},
                    "answer_semantic_similarity": {"score": 0.88},
                    "answer_correctness": {"score": 0.91},
                },
            ],
        ],
    }


@pytest.fixture
def sample_extraction_results():
    """Sample extraction results for corpus creation."""
    return [
        {
            "text": "France is a country in Europe. Its capital is Paris. Paris is known for the Eiffel Tower.",
            "entities": [
                {"text": "France", "label": "GPE", "start": 0, "end": 6},
                {"text": "Paris", "label": "GPE", "start": 42, "end": 47},
            ],
            "tables": [],
            "metadata": {"word_count": 18},
        },
        {
            "text": "Jupiter is the largest planet in the solar system. It has many moons.",
            "entities": [{"text": "Jupiter", "label": "CELESTIAL", "start": 0, "end": 7}],
            "tables": [{"headers": ["Planet", "Size"], "rows": [["Jupiter", "Large"]]}],
            "metadata": {"word_count": 13},
        },
    ]
