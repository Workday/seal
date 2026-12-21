import warnings

# MLflow's PromptModelConfig uses model_name — triggers Pydantic protected-namespace noise.
warnings.filterwarnings(
    "ignore",
    message=r'Field "model_name" in PromptModelConfig has conflict with protected namespace "model_"',
    category=UserWarning,
)

from fastapi import FastAPI, HTTPException,APIRouter, Depends,Body,UploadFile,File, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware

from pydantic import BaseModel,Field
import httpx
import re
import requests
import pandas as pd
import os
import shutil
import json
import uvicorn
import threading
from core import config
from concurrent.futures import ThreadPoolExecutor
from core.mongo_db import MongoDB, MongoUploader, MongoFileStore
from pymongo import MongoClient
from bson import ObjectId
from typing import List, Dict, Any, Optional
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import time
from io import BytesIO
from fastapi.responses import JSONResponse
import uuid
import ast
import math
from datetime import datetime
from core.time_utils import utc_now
from collections import defaultdict
from statistics import mean
from core.utils import (
    calculate_average,
    fill_hierarchy,
    generate_treemap_graph,
    process_evaluation_bar_graph,
    process_suite_bar_graph,
)
from services.coverage_service import CoverageService
from services.ground_truth_service import GroundTruthService
from services.quality_service import QualityService, QualityThresholds, QualityReport
from services.monitoring_service import MonitoringService, MonitoringPolicy
from services.alert_service import AlertService
from services.document_extraction_service import DocumentExtractionService, ExtractionResult
from services.corpus_service import CorpusService
from services.qna_generation_service import QnAGenerationService
from services.evaluation_service import (
    EvaluationService,
    compare_gtm_model_runs,
    overlay_topics_from_questions,
)
from services.answer_comparison_service import (
    AnswerComparisonError,
    compare_evaluation_answers,
)
from services.run_judge_service import RunJudgeError, judge_selected_runs
from services.evaluation_lifecycle_service import (
    EvaluationLifecycleService,
    LIFECYCLE_PHASES,
    DEFAULT_LIFECYCLE_PHASE,
    env_default_phase,
)
from services.suite_service import SuiteService
from services.bulk_upload_service import BulkUploadService
from services.model_management_service import ModelManagementService, ModelVersion, ABTestConfig
from services.rbac_service import RBACService, UserProfile, Team, ResourceQuota, Role
from services.simulation.regression_service import RegressionService
from services.simulation.intellagent_service import IntellAgentService
from services.simulation.preference_service import PreferenceService
from services.llm_judge_service import LLMJudgeService
from services.load_test_service import LoadTestService
from services.agentforce_daily_eval_service import AgentforceDailyEvalService
import asyncio
import logging
import tempfile
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz
from threading import Thread


_cors_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://localhost:8004,http://127.0.0.1:8004,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"]
)
mongo_object = MongoDB()

scheduler = BackgroundScheduler()
scheduler.start()

def get_db():
    return mongo_object

@app.on_event("startup")
async def startup_event():
    app.state.token = None
    app.state.token_expiry = 0
    if mongo_object.ping():
        logging.getLogger("seal.db").info("Database backend '%s' is reachable", mongo_object.backend)
    else:
        logging.getLogger("seal.db").error(
            "Database backend '%s' is NOT reachable - API calls touching storage will fail until it is "
            "available (check POSTGRES_* settings in .env or run scripts/setup_postgres.sh start)",
            mongo_object.backend,
        )
    if not scheduler.running:
        scheduler.start()
    Thread(target=refresh_schedules_loop, daemon=True).start()
    Thread(target=_publish_frontend_build_log, daemon=True).start()
    Thread(target=_purge_registered_connections_once, daemon=True).start()


_CONNECTIONS_PURGE_MARKER = "purge_registered_connections_2026_11_05"


def _purge_registered_connections_once():
    """One-time cleanup (2026-11-05): delete every previously registered
    connection (the old seeded serving endpoints and custom_http forms).
    Connections are now added by users as {name, invocation URL}. A marker
    doc in ``app_migrations`` keeps this from running again, so connections
    added after the purge are kept."""
    try:
        migrations = mongo_object.get_collection("app_migrations")
        if migrations.find_one({"_id": _CONNECTIONS_PURGE_MARKER}):
            return
        deleted = mongo_object.get_collection("connections").delete_many({}).deleted_count
        migrations.insert_one({"_id": _CONNECTIONS_PURGE_MARKER, "deleted": deleted,
                               "ran_at": utc_now().isoformat() + "Z"})
        print(f"SEAL purged {deleted} registered connections")
    except Exception as e:
        print(f"SEAL connection purge skipped: {e}")


# Frontend build diagnostics. The root package.json `build` script (run by
# Databricks Apps on deploy) writes frontend-build.log next to app.py. The log
# is exposed at /debug/frontend-build-log and uploaded once at startup to the
# app identity's workspace home (seal-build-logs/latest.log) so it can be read
# without access to /logz.
_FRONTEND_BUILD_LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend-build.log")


def _frontend_build_status() -> str:
    try:
        with open(_FRONTEND_BUILD_LOG, "r", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return "NO_LOG"
    return "OK" if "built in" in text and "ERR!" not in text else "FAILED"


def _publish_frontend_build_log():
    try:
        from build_log_upload import upload_build_log
        print(upload_build_log(_FRONTEND_BUILD_LOG, f"RUNTIME-{_frontend_build_status()}"))
    except Exception as e:
        print(f"SEAL build log upload skipped: {e}")


@app.get("/debug/frontend-build-log")
def frontend_build_log():
    """Plain-text tail of the last deploy's frontend build log."""
    from fastapi.responses import PlainTextResponse
    status = _frontend_build_status()
    try:
        with open(_FRONTEND_BUILD_LOG, "r", errors="replace") as fh:
            tail = fh.read()[-30000:]
    except OSError as e:
        tail = f"(no build log at {_FRONTEND_BUILD_LOG}: {e})"
    return PlainTextResponse(f"status={status}\n\n{tail}")


DATABRICKS_INSTANCE = config.databricks_hostname

DEFAULT_USER_ID = "anonymous@example.com"

# Duplicate string literals (Sonar Phase 3)
_INDEX_HTML = "index.html"
_STATUS_JOB_SUBMITTED = "Job submitted"
_MSG_CONNECTION_NOT_FOUND = "connection not found"
_MSG_NOT_FOUND_SUBSTR = "not found"
_MSG_DOCUMENT_NOT_FOUND = "Document not found"
_MSG_SCHEDULE_UPDATED = "schedule is updated successfully"
_MSG_SESSION_NOT_FOUND = "Session not found"
_MSG_TRACE_ID_REQUIRED = "trace_id is required"
_MSG_EXTRACTION_NOT_FOUND = "Extraction result not found."
_MSG_NAME_REQUIRED = "name is required"
_MSG_ID_REQUIRED = "_id is required"
_MSG_INVALID_RESULT_INDEX = "Invalid result_index"
MONGO_SLICE = "$slice"
_TZ_ASIA_KOLKATA = "Asia/Kolkata"
_MONGO_MATCH = "$match"
_MONGO_GROUP = "$group"
_MONGO_COND = "$cond"
_MONGO_ADD_TO_SET = "$addToSet"
_MONGO_ELEM_MATCH = "$elemMatch"
_MONGO_SORT = "$sort"
_MONGO_FIELD_COLLECTION_ID = "$collection_id"
_REPORT_ID_INTENTS = frozenset({"suite", "evaluation"})
_FIELD_RESULT_RESPONSE_TIMESTAMP = "result.response_timestamp"
_FIELD_RESULT_ANSWER_SEMANTIC_SIMILARITY_SCORE = "result.answer_semantic_similarity.score"
_FIELD_RESULT_BIAS_SCORE = "result.bias.score"
_FIELD_RESULT_TOXICITY_SCORE = "result.toxicity.score"
_FIELD_RESULT_ACCURACY_CORRECTNESS_DEEPEVAL_SCORE = "result.accuracy_correctness_deepeval.score"
_FIELD_RESULT_ANSWER_RELEVANCY_SCORE = "result.answer_relevancy.score"
_FIELD_RESULT_ANSWER_CORRECTNESS_SCORE = "result.answer_correctness.score"
_EVAL_BAR_GRAPH_PROJECTION = {
    _FIELD_RESULT_RESPONSE_TIMESTAMP: 1,
    "_id": 0,
    _FIELD_RESULT_ANSWER_SEMANTIC_SIMILARITY_SCORE: 1,
    _FIELD_RESULT_BIAS_SCORE: 1,
    _FIELD_RESULT_TOXICITY_SCORE: 1,
    _FIELD_RESULT_ACCURACY_CORRECTNESS_DEEPEVAL_SCORE: 1,
    _FIELD_RESULT_ANSWER_RELEVANCY_SCORE: 1,
    _FIELD_RESULT_ANSWER_CORRECTNESS_SCORE: 1,
}
_EMPTY_REPORT = {"tiles": {"count": 0}, "bar_graph": []}

# GridFS file storage (replaces local filesystem)
_file_store = MongoFileStore(mongo_object.db)

# Service instances
_qna_service = QnAGenerationService(file_store=_file_store)
_eval_service = EvaluationService()
_suite_service = SuiteService()
_bulk_upload_service = BulkUploadService(file_store=_file_store)
_agentforce_daily_eval_service = AgentforceDailyEvalService()

# In-memory task tracker (replaces Databricks job polling)
task_store = {}  # {task_id: {"state": "RUNNING"/"SUCCESS"/"FAILED", "result": ..., "error": ...}}
task_executor = ThreadPoolExecutor(max_workers=4)

def submit_task(fn, *args, **kwargs):
    """Submit a background task and return a task_id for polling."""
    task_id = str(uuid.uuid4())
    task_store[task_id] = {"state": "RUNNING", "result": None, "error": None}
    def _run():
        try:
            result = fn(*args, **kwargs)
            task_store[task_id]["state"] = result.get("result_state", "SUCCESS")
            task_store[task_id]["result"] = result
        except Exception as e:
            task_store[task_id]["state"] = "FAILED"
            task_store[task_id]["error"] = str(e)
            print(f"Background task {task_id} failed: {e}")
    task_executor.submit(_run)
    return task_id

_dist_dir = os.path.join(os.path.dirname(__file__), "frontend", "dist")
_has_frontend = os.path.isfile(os.path.join(_dist_dir, _INDEX_HTML))
if os.path.isdir(os.path.join(_dist_dir, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(_dist_dir, "assets")), name="assets")
if _has_frontend:
    templates = Jinja2Templates(directory=_dist_dir)

@app.get("/")
async def serve_react_app(request: Request):
    if not _has_frontend:
        return JSONResponse({"status": "API running", "frontend": "not built — run ./scripts/dev.sh to build"})
    return templates.TemplateResponse(request, _INDEX_HTML)


class JobParams(BaseModel):
    notebook_params: dict = {}


def _to_datetime(value):
    """Coerce a Mongo timestamp (datetime or string) to a datetime for safe comparison.

    Stored `creation_date` is a "%Y-%m-%d %H:%M:%S" string while `file_timestamp`
    may be a native datetime, so a raw `<` between them raises TypeError.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(value, fmt)
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _normalize_qna_request_type(request_type: str) -> str:
    if request_type == 'Bias':
        return 'bias'
    if request_type == "Toxic":
        return 'toxic'
    return request_type


def _resolve_single_question_type(question_generation_type: list) -> Optional[str]:
    if len(question_generation_type) != 1:
        return None
    gen = question_generation_type[0]
    if gen == 'LLM':
        return 'llm_based'
    if gen == 'Rule':
        return 'rule_based'
    return gen.lower()


def _qna_existing_data_response(
    db: MongoDB,
    collection_id,
    question_generation_type: list,
    request_type: str,
    user_id: str,
    question_type: str,
    sub_type: str,
):
    if len(question_generation_type) != 1:
        return None
    cid = collection_id[0] if isinstance(collection_id, list) else collection_id
    question_collection = db.get_collection(config.collection_name)
    dedup_query = {
        "collection_id": cid,
        "request_type": request_type,
        "user_name": user_id,
        "question_type": question_type,
    }
    if sub_type:
        dedup_query["sub_type"] = sub_type
    result = question_collection.find_one(
        dedup_query,
        {"creation_date": 1, "_id": 0},
        sort=[("creation_date", -1)],
    )
    if result is None:
        return None
    input_documents_collection = db.get_collection(config.input_documents_collection)
    res = input_documents_collection.find_one(
        {"collection_id": cid, "user_name": user_id},
        sort=[("file_timestamp", -1)],
    )
    if res and res.get('file_timestamp'):
        file_ts = _to_datetime(res['file_timestamp'])
        creation_ts = _to_datetime(result.get('creation_date'))
        if file_ts and creation_ts and file_ts < creation_ts:
            return {"status": "Data exist"}
    return None


@app.post("/qna_generation")
def qna_generation(request:Request,params: dict,db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    processed_params = {k: str(v) if isinstance(v, list) else v for k, v in params['notebook_params'].items()}
    processed_params['user_name']=user_id

    collection_id=ast.literal_eval(processed_params['collection_id'])
    question_generation_type=ast.literal_eval(processed_params['question_generation_type'])
    request_type=_normalize_qna_request_type(processed_params['question_type'])
    sub_type=processed_params.get('sub_type', '') or ''
    question_type = _resolve_single_question_type(question_generation_type)

    existing = _qna_existing_data_response(
        db, collection_id, question_generation_type, request_type, user_id, question_type, sub_type,
    )
    if existing is not None:
        return existing

    # Submit QnA generation as background task
    task_id = submit_task(
        _qna_service.generate,
        collection_ids=collection_id if isinstance(collection_id, list) else [collection_id],
        question_type=processed_params['question_type'],
        question_generation_type=question_generation_type,
        user_name=user_id,
        sub_type=sub_type,
    )
    return {"status": _STATUS_JOB_SUBMITTED, "run_id": task_id}

@app.get("/get_job_run_staus")
def get_run_status(run_id: str):
    """Check status of a local background task (replaces Databricks job polling)."""
    task = task_store.get(run_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    state_map = {"RUNNING": "RUNNING", "SUCCESS": "TERMINATED", "FAILED": "TERMINATED"}
    result_map = {"RUNNING": None, "SUCCESS": "SUCCESS", "FAILED": "FAILED"}
    return {
        "state": {
            "life_cycle_state": state_map.get(task["state"], "TERMINATED"),
            "result_state": result_map.get(task["state"], task["state"]),
        },
        "error": task.get("error"),
        "result": task.get("result") if task["state"] != "FAILED" else None,
    }

@app.get("/get_collection")
def get_collection(request:Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    print("userId",user_id)
    question_collection = db.get_collection(config.input_documents_collection)
    try:
        response = list(question_collection.find({"user_name":user_id}, {"_id": 0}))
    except Exception as e:
        print(e)
        raise HTTPException(status_code=500, detail=str(e))
    return response

class InputParam(BaseModel):
    object_id: list[str]

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post("/evaluation/delete_eval")
def delete_eval(request: Request, input_data: InputParam = Body(...),db: MongoDB = Depends(get_db)):
    eval_collection=db.get_collection(config.evaluation_collection)
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    input_ids=input_data.object_id
    input_ids=[ObjectId(i) for i in input_ids]
    # Only the owner can delete; evaluations shared with you are read-only.
    query = {
        "_id": {"$in": input_ids},
        "user_name": user_id,
    }
    try:
        result = eval_collection.delete_many(query)
        return {
        "deleted_count": result.deleted_count,
        "status": "success"
        }
    except Exception as e:
        return {
        "error": e,
        "status": "error"
    }

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post("/evaluation/delete_suite")
def delete_suit(input_data: InputParam = Body(...),db: MongoDB = Depends(get_db)):
    suit_collection=db.get_collection(config.suite_collection)
    input_ids=input_data.object_id
    input_ids=[ObjectId(i) for i in input_ids]
    query = {
        "_id": {"$in": input_ids}
    }
    try:
        result = suit_collection.delete_many(query)
        return {
        "deleted_count": result.deleted_count,
        "status": "success"
        }
    except Exception as e:
        return {
        "error": e,
        "status": "error"
    }

class InputModel(BaseModel):
    collection_id: str
    file_list: list[str]

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 130
@app.post("/groundtruth_generation/update_collection")
def update_collection(request:Request,
    input_data: InputModel = Body(...),
    db: MongoDB = Depends(get_db)
):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    
    question_collection=db.get_collection(config.input_documents_collection)

    query = {
        "user_name" :user_id,
        "collection_id": input_data.collection_id,
        "file_name": {"$in": input_data.file_list},
    }
    try:
        result = question_collection.delete_many(query)
        return {
        "deleted_count": result.deleted_count,
        "status": "success"
        }
    except Exception as e:
        return {
        "error": e,
        "status": "error"
    }

def _json_safe(value):
    """Recursively replace NaN/Infinity floats with None so the response is
    JSON-compliant (standard json.dumps and browser JSON.parse reject NaN/Inf)."""
    if isinstance(value, float):
        # NaN != NaN; also catch +/- infinity.
        if math.isnan(value) or value in (float("inf"), float("-inf")):
            return None
        return value
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def serialize_mongo_document(doc):
    doc["_id"] = str(doc["_id"])  # Convert ObjectId to string
    return _json_safe(doc)

@app.post("/get_question_groundtruth")
def get_question_groundtruth_mongo(request:Request,input_list: list[str] = Body(...), db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        for collection_id in input_list:
            try:
                _bulk_upload_service.backfill_missing_topics(collection_id)
            except Exception as exc:
                print(f"Bulk topic backfill skipped: {exc}")
        question_collection = db.get_collection(config.collection_name)
        query = {"collection_id": {"$in": input_list},"user_name":user_id}
        response = list(question_collection.find(query,{"chunk": 0,"file_text":0,"hierarchical_topics":0,"networkx_json":0,"response":0}))
        return [serialize_mongo_document(doc) for doc in response]
    except Exception as e:
        print(e)
        return []

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 130
@app.get("/groundtruth_generation/get_question_set")
def get_question_groundtruth_mongo(request:Request,db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    question_collection = db.get_collection(config.collection_name)
    response = question_collection.find({"user_name":user_id},{"question_set_id": 1,"_id": 0}).distinct("question_set_id")
    return response


@app.post("/upload_collection")
async def upload_files(request:Request,files: list[UploadFile] = File(...),collection_name: str = Body(..., alias="collectionName"),db: MongoDB = Depends(get_db)):
    """Upload multiple files to local storage."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    input_documents_collection = db.get_collection(config.input_documents_collection)
    uploaded = []
    failed = []

    for file in files:
        try:
            file_bytes = await file.read()
            gridfs_id = _file_store.store(
                file.filename, file_bytes,
                collection_id=collection_name, user_name=user_id,
            )
            uploaded.append(file.filename)
            metadata = {
                "collection_id": collection_name,
                "file_id":str(uuid.uuid4()),
                "file_name": file.filename,
                "folder_name": gridfs_id,
                "file_timestamp": datetime.now(),
                'user_name':user_id,
            }
            input_documents_collection.insert_one(metadata)
        except Exception as e:
            print(e)
            failed.append({"filename": file.filename, "error": str(e)})

    return {
        "uploaded": uploaded,
        "failed": failed,
        "message": f"Uploaded {len(uploaded)} files, failed {len(failed)}"
    }

@app.post("/bulk_upload")
async def bulk_upload_files(request:Request,files: list[UploadFile] = File(...),collection_name: str = Body(..., alias="collectionName"),eval_collection: str = Body(...),db: MongoDB = Depends(get_db)):
    """Upload multiple files to MongoDB GridFS."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    input_documents_collection = db.get_collection(config.input_documents_collection)
    uploaded = []
    failed = []

    for file in files:
        try:
            file_bytes = await file.read()
            gridfs_id = _file_store.store(
                file.filename, file_bytes,
                collection_id=collection_name, user_name=user_id,
                flag="bulk", eval_collection=eval_collection,
            )
            uploaded.append(file.filename)
            metadata = {
                "collection_id": collection_name,
                "file_id":str(uuid.uuid4()),
                "file_name": file.filename,
                "folder_name": gridfs_id,
                "file_timestamp": datetime.now(),
                "user_name":user_id,
                "flag":"bulk",
                "eval_collection":eval_collection,
            }
            input_documents_collection.insert_one(metadata)
        except Exception as e:
            print(e)
            failed.append({"filename": file.filename, "error": str(e)})

    return {
        "uploaded": uploaded,
        "failed": failed,
        "message": f"Uploaded {len(uploaded)} files, failed {len(failed)}"
    }

class SingleUpdateModel(BaseModel):
    id: str = Field(..., alias="_id")  # Document ID
    updates: Dict[str, Any]            # Fields to update

# Model for bulk request
class BulkUpdateModel(BaseModel):
    items: List[SingleUpdateModel]


# ---------------------------------------------------------------------------
# Shared status-ack response models (ADR-028 Phase 3 iter 181 + iter 182)
# ---------------------------------------------------------------------------
# These models are defined early in the module because several v1 DELETE
# and PUT handlers that reference them live between lines 400-6300 —
# FastAPI evaluates `response_model=` at decorator-evaluation (import)
# time, so any class referenced by a decorator must exist in module
# scope before the decorator runs. Iter 180 caught this ordering
# invariant the hard way when `AgentDefinitionDeleteResponse` was first
# placed in the iter-179 consolidated models block at ~line 5858 and
# the import raised `NameError` at line 4559. Iter 181 moved the shared
# block to ~line 3445 (early enough for the DELETE callers at 4400+),
# but iter 182 needed to move it again to just above the earliest caller
# — `PUT /evaluation/add_schedule` at line 1213 — because the shared
# block at 3445 was still *after* that handler. Final resting place is
# here, just after `BulkUpdateModel` and before the first v1 handler at
# line 437. Class renames are zero-baseline-drift per
# `scripts/dump_openapi.py::strip_noise()` which drops `title`
# (proven by iter-180/181/182 baseline diffs — 4 consecutive iters).


class StatusOrErrorResponse(BaseModel):
    """Polymorphic `{"status": "deleted"}` | `{"error": "..."}` ack, both
    as HTTP 200 (not 404), shared across DELETE handlers that preserve
    the service-layer miss-as-200 pattern.

    Used by (iter 180) `DELETE /agent-definitions/{definition_id}` and
    (iter 181) `DELETE /simulation/regression/baseline/{baseline_id}`.
    Both service methods
    (`IntellAgentService.delete_agent_definition` and
    `RegressionService.delete_baseline`) return `{"status": "deleted"}`
    on hit and `{"error": "<subject> not found"}` on miss without the
    handler raising a 404 — the snapshot faithfully captures current
    behavior. Changing either service to raise 404 instead will
    appropriately break this baseline and prompt an explicit review.

    Renamed from iter-180's `AgentDefinitionDeleteResponse` because the
    shape is now shared by two handlers across namespaces; the
    namespace-prefixed name would be misleading. Class rename is
    zero-drift by the same `strip_noise(title)` property that made
    iter-180's `RedTeamDeletedCountResponse` → `DeletedCountResponse`
    rename zero-drift — confirmed by the iter-181 baseline diff.
    """
    status: Optional[str] = None
    error: Optional[str] = None


class StatusAckResponse(BaseModel):
    """Single-field `{"status": <message>}` ack shared across DELETE and
    PUT handlers whose success branch is always a plain status string
    (no `error` field, because miss / validation failures raise
    `HTTPException` rather than returning the error inline).

    Renamed iter 182 from iter-181's `DeletedStatusResponse`. The
    original name implied DELETE-only use, but the shape is identical
    for PUT handlers that return `{"status": "schedule is updated
    successfully"}` — and rather than define a second class with the
    same structure, one name covers both subtypes. The rename is
    zero-drift by `strip_noise(title)` (proven iter 180, 181).

    DELETE callers (iter 181):
    - `DELETE /simulation/scenarios/{scenario_id}` — inline handler
      raises 404 when `delete_one` returns `deleted_count == 0`
    - `DELETE /simulation/preference/session/{session_id}` — handler
      reads `PreferenceService.delete_session` result and raises 404
      if `result.get("error")`, so only the `{"status": "deleted"}`
      branch reaches the HTTP response

    PUT callers (iter 182):
    - `PUT /evaluation/add_schedule` — returns `{"status": "schedule
      is updated successfully"}`; miss raises `HTTPException(404)`
    - `PUT /suite/add_schedule` — identical pattern to evaluation
      schedule

    The `status` field is `Required[str]` (not `Optional`) because the
    404-raise pattern guarantees the miss branch cannot reach 200.
    A future refactor that removes the `raise HTTPException` and
    returns the raw service dict would need to switch those handlers
    to `StatusOrErrorResponse` — which is the correct outcome, not a
    regression, because it would accurately reflect the observable
    behavior change.
    """
    status: str


class BulkUpdateAckResponse(BaseModel):
    """Response shape for `PUT /groundtruth_generation/update_question`.

    ADR-028 Phase 3 iter 182 — PUT-ack subtype closeout. The bulk-update
    handler always returns HTTP 200 with `{message, modified_count,
    errors[]}` even when individual items failed (per-item errors are
    collected into the list rather than raised as an HTTP error),
    so the shape is a single non-polymorphic model — no error-branch
    reuse of `StatusOrErrorResponse`. Class is local (not in the
    shared status-ack block at line 3445) because only this one PUT
    handler uses this specific shape.
    """
    message: str
    modified_count: int
    errors: List[Dict[str, Any]]


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 130
@app.put('/groundtruth_generation/update_question', response_model=BulkUpdateAckResponse)
def bulk_update_questions(request:Request,payload: BulkUpdateModel,db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    modified_count = 0
    errors = []
    question_collection = db.get_collection(config.collection_name)
    for item in payload.items:
        try:
            doc_id = ObjectId(item.id)
            update_data = item.updates
            if not update_data:
                continue  # Skip empty updates

            result = question_collection.update_one(
                { "_id": doc_id ,"user_name":user_id},
                { "$set": update_data }
            )
            modified_count += result.modified_count
        except Exception as e:
            errors.append({ "id": item.id, "error": str(e) })

    return {
        "message": "Bulk update completed",
        "modified_count": modified_count,
        "errors": errors
    }


# @contract("v1", stages="BUILD")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/evaluation/save_evaluation")
async def save_evaluation(request: Request, db: MongoDB = Depends(get_db)):
    eval_collection = db.get_collection(config.evaluation_collection)
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        payload = await request.json()  # Parse incoming JSON
        payload["creation_date"]=datetime.now()
        payload['user_name']=user_id
        # ADR-028 §4: default-fill lifecycle_phase so downstream Observability
        # and Evaluation Studio filters behave consistently.
        payload = EvaluationLifecycleService(eval_collection).ensure_phase_on_payload(payload)
        result = eval_collection.insert_one(payload)
        try:
            from services.eval_results_service import dual_write_deepeval
            saved = eval_collection.find_one({"_id": result.inserted_id})
            dual_write_deepeval(db, saved)
        except Exception:
            pass
        return {
            "message": "Evaluation saved successfully.",
            "inserted_id": str(result.inserted_id)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post('/evaluation/test_connection')
# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 149 — deprecated alias formalization
@app.post('/evaluation/test_target_system')  # deprecated alias
def test_connection(payload: Dict = Body(...), request: Request = None):
    """TEST in the "Add connection" form: call the pasted invocation ``url``
    with the sample agent_inputs (SAMPLE_AGENT_INPUTS). Nothing is saved.

    Response: ``{"response", "status": "ok"|"error", "error",
    "http_status", "latency_ms", "raw", "request"}``.
    """
    from services import serving_endpoint_client as sec
    from services.url_guard import validate_outbound_url
    try:
        url = validate_outbound_url(sec.validate_url(payload.get("url") or payload.get("base_url") or ""))
        body_template = sec.parse_body_template(payload.get("body_template"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Sends the user's JSON body (placeholders filled with the sample values);
    # result["request"] is the exact body that was sent.
    # Optional Test question typed in the form: fills {{question}}, and for a
    # body without placeholders goes into the endpoint's text field.
    test_question = str(payload.get("test_question") or "").strip()
    variables = sec.sample_variables(test_question or None)
    result = sec.score_model(url, sec.build_agent_inputs(variables), body_template=body_template,
                             variables=variables, question_into_static=bool(test_question))
    result["warnings"] = sec.template_warnings(body_template)
    result["test_question"] = variables["question"]
    return result


# Eval Studio "Add connection" form -> custom_http connection doc.
# The form posts an Aisera-style body (channel_id/user_id/...); a generic
# JSON ``body`` (with ``{{prompt}}`` placeholders) is also accepted so any
# HTTP agent can be registered from the same screen.
_EVAL_FORM_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_AISERA_FORM_KEYS = ("channel_id", "user_id", "user_full_name", "user_email")
_AISERA_TEXT_TEMPLATE = "Give anything the user asks\n<comment> {{prompt}} </comment>\nResponse: "
_AISERA_RESPONSE_PATH = "answers.0.answerContents.0.data"
# The UI pre-fills some fields with "config.<name>" so users can reference
# server-side Aisera secrets without pasting them. Only these are resolvable.
_CONFIG_REFERENCES = {
    "config.aisera_channelId": "aisera_channelId",
    "config.aisera_authorization": "aisera_authorization",
    "config.aisera_url": "aisera_url",
    "config.aisera_channelId_pnp": "aisera_channelId_pnp",
    "config.aisera_authorization_pnp": "aisera_authorization_pnp",
    "config.aisera_pnp_url": "aisera_pnp_url",
    # Databricks PAT (DATABRICKS_API_KEY), e.g. header "Bearer config.api_key".
    "config.api_key": "api_key",
}
_CONFIG_REF_PATTERN = re.compile(r"config\.[A-Za-z0-9_]+")


def _mask_secret(value) -> str:
    """Safe-to-log fingerprint of a secret: length + first/last 4 chars."""
    text = str(value or "")
    if not text:
        return "<empty>"
    if len(text) <= 10:
        return f"<set, len={len(text)}>"
    return f"{text[:4]}...{text[-4:]} (len={len(text)})"


def _mask_headers(headers: dict) -> dict:
    sensitive = ("authorization", "token", "key", "secret", "cookie")
    out = {}
    for k, v in (headers or {}).items():
        if any(s in str(k).lower() for s in sensitive):
            scheme, _, rest = str(v).partition(" ")
            out[k] = f"{scheme} {_mask_secret(rest)}" if rest else _mask_secret(v)
        else:
            out[k] = v
    return out


_RESERVED_CONNECTION_NAMES = {
    config.gtm_companion_connection_id,
    config.success_companion_connection_id,
    config.deal_companion_connection_id,
    "agentforce_evaluation_calculate_toxicity&bias",
    "aisera", "pnp", "wex", "cx",
}


def _resolve_config_ref(value):
    """Replace allow-listed ``config.<name>`` references with server-side
    values. Works for a bare reference and inside a string
    (``"Bearer config.api_key"``); unknown references are left as-is."""
    if not isinstance(value, str):
        return value

    def _sub(match):
        ref = match.group(0)
        if ref in _CONFIG_REFERENCES:
            return getattr(config, _CONFIG_REFERENCES[ref], "") or ""
        return ref

    if value.strip() in _CONFIG_REFERENCES:
        return _sub(_CONFIG_REF_PATTERN.match(value.strip()))
    return _CONFIG_REF_PATTERN.sub(_sub, value)


def _kv_rows_to_dict(value) -> dict:
    """Accept ``{k: v}`` or the UI's ``[{key, value}]`` rows; drop blank keys."""
    if isinstance(value, dict):
        return {str(k).strip(): _resolve_config_ref(v) for k, v in value.items() if str(k).strip()}
    out = {}
    for row in value or []:
        if isinstance(row, dict) and str(row.get("key") or "").strip():
            out[str(row["key"]).strip()] = _resolve_config_ref(row.get("value", ""))
    return out


def _resolve_form_auth(payload: dict):
    """Map the form's Auth tab to connector auth_type/auth_value."""
    auth_type = str(payload.get("auth_type") or "").strip().lower()
    token = _resolve_config_ref(payload.get("auth_value") or payload.get("authorization_token") or "")
    if auth_type in ("", "bearer", "oauth2"):
        return ("bearer", token) if token else ("none", "")
    if auth_type == "basic":
        value = payload.get("auth_value") or ""
        if not value and payload.get("username"):
            value = f"{payload.get('username')}:{payload.get('password') or ''}"
        return ("basic", value) if value else ("none", "")
    if auth_type == "header":
        return "header", token
    if auth_type == "databricks":
        return "databricks", ""
    if auth_type == "none":
        return "none", ""
    raise HTTPException(status_code=400, detail=f"auth_type {auth_type!r} is not supported for evaluation connections")


def _parse_form_body(payload: dict) -> dict:
    body = payload.get("body")
    if isinstance(body, str):
        if not body.strip():
            return {}
        try:
            body = json.loads(body)
        except ValueError:
            raise HTTPException(status_code=400, detail="body must be valid JSON")
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="body must be a JSON object")
    return body


def _connection_doc_from_eval_form(payload: dict, user_id: str, require_name: bool = True) -> dict:
    name = str(payload.get("name") or "").strip()
    if require_name and not name:
        raise HTTPException(status_code=400, detail=_MSG_NAME_REQUIRED)
    url = str(_resolve_config_ref(payload.get("url") or payload.get("base_url") or "")).strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="url must start with http:// or https://")
    from services.url_guard import UnsafeOutboundURL, validate_outbound_url
    try:
        validate_outbound_url(url)
    except UnsafeOutboundURL as e:
        raise HTTPException(status_code=400, detail=str(e))
    method = str(payload.get("method") or "POST").strip().upper()
    if method not in _EVAL_FORM_HTTP_METHODS:
        raise HTTPException(status_code=400, detail=f"method must be one of {sorted(_EVAL_FORM_HTTP_METHODS)}")

    body = _parse_form_body(payload)
    response_path = str(payload.get("response_path") or "").strip()
    prompt_field = str(payload.get("prompt_field") or "").strip()
    if not body and all(str(payload.get(k) or "").strip() for k in _AISERA_FORM_KEYS):
        body = {
            "channelId": str(_resolve_config_ref(payload["channel_id"])),
            "userId": payload["user_id"],
            "userFullName": payload["user_full_name"],
            "userEmail": payload["user_email"],
            "text": _AISERA_TEXT_TEMPLATE,
        }
        response_path = response_path or _AISERA_RESPONSE_PATH

    auth_type, auth_value = _resolve_form_auth(payload)
    params = {
        "method": method,
        "body_template": body,
        "query_params": _kv_rows_to_dict(payload.get("query_params")),
    }
    if prompt_field:
        params["prompt_field"] = prompt_field
    if response_path:
        params["response_path"] = response_path
    spec = {
        "auth_type": auth_type,
        "auth_value": auth_value,
        "headers": _kv_rows_to_dict(payload.get("headers")),
        "params": params,
        "description": payload.get("description") or "Added from Eval Studio",
        "tags": payload.get("tags") or ["eval_studio"],
        "timeout_s": payload.get("timeout_s"),
    }
    return _build_connection_doc(spec, name, "custom_http", url, user_id)


@app.post("/evaluation/save_connection")
def save_eval_connection(payload: Dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Save ``{name, url}`` (a Model Serving invocation URL) as a
    ``serving_endpoint`` connection (upsert by name). The eval runner calls
    the URL once per ground-truth row with agent_inputs built from that row
    (services/serving_endpoint_client.py).
    """
    from services import serving_endpoint_client as sec
    from services.url_guard import validate_outbound_url
    user_id = (request.headers.get('x-forwarded-preferred-username') if request else None) or DEFAULT_USER_ID
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=_MSG_NAME_REQUIRED)
    try:
        url = validate_outbound_url(sec.validate_url(payload.get("url") or payload.get("base_url") or ""))
        body_template = sec.parse_body_template(payload.get("body_template"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if name in _RESERVED_CONNECTION_NAMES:
        raise HTTPException(status_code=409, detail=f"{name!r} is a built-in connection name; choose another")
    # Bearer token = secret seal-databricks-secrets/databricks-api-key (resolved
    # at call time; never stored on the connection).
    doc = _build_connection_doc(
        {"description": payload.get("description") or "Added from Eval Studio",
         "tags": ["eval_studio"], "timeout_s": sec.DEFAULT_TIMEOUT_S,
         "auth_type": "bearer_secret",
         "params": {"body_template": body_template,
                    "secret_scope": sec.SECRET_SCOPE, "secret_key": sec.SECRET_KEY}},
        name, sec.CONNECTION_TYPE, url, user_id,
    )
    col = db.get_collection("connections")
    existing = col.find_one({"name": name})
    if existing and existing.get("connection_type") not in (sec.CONNECTION_TYPE, "custom_http"):
        raise HTTPException(
            status_code=409,
            detail=f"connection name {name!r} already exists as {existing.get('connection_type')!r}",
        )
    if existing and payload.get("body_template") is None:
        # URL-only update: keep the body the user registered earlier.
        kept = (existing.get("params") or {}).get("body_template")
        if kept:
            doc["params"]["body_template"] = kept
    if existing:
        doc["created_by"] = existing.get("created_by") or doc["created_by"]
        doc["created_at"] = existing.get("created_at") or doc["created_at"]
        doc["updated_at"] = utc_now().isoformat() + "Z"
        col.replace_one({"_id": existing["_id"]}, doc)
        doc["_id"] = str(existing["_id"])
    else:
        res = col.insert_one(doc)
        doc["_id"] = str(res.inserted_id)
    safe = {k: v for k, v in doc.items() if k != "auth_value"}
    safe["has_auth"] = bool(doc.get("auth_value"))
    return {"saved": True, "updated": bool(existing), "connection": safe,
            "warnings": sec.template_warnings(doc["params"].get("body_template"))}


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/evaluation/get_evaluation_list")
async def get_evaluation_list(request: Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    eval_collection = db.get_collection(config.evaluation_collection)
    # ADR-028 §4: optional ?phase=development|production|all (default: all)
    phase = request.query_params.get("phase")
    try:
        svc = EvaluationLifecycleService(eval_collection)
        teams = RBACService(db).get_user_teams(user_id)
        response = svc.list_with_phase(
            user_name=user_id, phase=phase, include_shared=True, team_names=teams,
        )
        out = []
        for doc in response:
            item = serialize_mongo_document(doc)
            # "owner" rows can be shared/deleted; "shared" rows are read-only.
            item["access"] = "owner" if doc.get("user_name") == user_id else "shared"
            out.append(item)
        return out
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ShareEvaluationRequest(BaseModel):
    evaluation_id: str
    users: List[str] = []
    teams: List[str] = []


@app.get("/evaluation/share_options")
def evaluation_share_options(db: MongoDB = Depends(get_db)):
    """Active users and teams (from the Admin panel) an evaluation can be shared with."""
    svc = RBACService(db)
    users = [
        {"user_id": u.get("user_id"), "email": u.get("email"), "display_name": u.get("display_name", "")}
        for u in svc.list_users()
        if u.get("is_active", True) and u.get("user_id")
    ]
    teams = [t["team_name"] for t in svc.list_teams() if t.get("team_name")]
    return {"users": users, "teams": sorted(teams)}


@app.post("/evaluation/share_evaluation")
def share_evaluation(body: ShareEvaluationRequest, request: Request, db: MongoDB = Depends(get_db)):
    """Replace the users/teams an evaluation is shared with. Owner only."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        oid = ObjectId(body.evaluation_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid evaluation_id")
    eval_collection = db.get_collection(config.evaluation_collection)
    doc = eval_collection.find_one({"_id": oid}, {"user_name": 1, "evaluation_name": 1})
    if not doc:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    if doc.get("user_name") != user_id:
        raise HTTPException(status_code=403, detail="Only the evaluation owner can share it")

    rbac = RBACService(db)
    known_teams = {t["team_name"] for t in rbac.list_teams() if t.get("team_name")}
    unknown = [t for t in body.teams if t not in known_teams]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown team(s): {', '.join(unknown)}")
    users = sorted({u.strip().lower() for u in body.users if u and u.strip()} - {user_id.lower()})
    teams = sorted(set(body.teams))

    eval_collection.update_one(
        {"_id": oid},
        {"$set": {"shared_with_users": users, "shared_with_teams": teams,
                  "shared_updated_at": datetime.now()}},
    )
    rbac._log_audit(user_id, "evaluation_shared", {
        "evaluation_id": body.evaluation_id,
        "evaluation_name": doc.get("evaluation_name"),
        "users": users, "teams": teams,
    })
    return {"status": "success", "evaluation_id": body.evaluation_id,
            "shared_with_users": users, "shared_with_teams": teams}


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/evaluation/set_lifecycle_phase")
async def set_lifecycle_phase(request: Request, db: MongoDB = Depends(get_db)):
    """ADR-028 §4: flip an evaluation between 'development' and 'production'.

    Body: ``{"eval_name": str, "phase": "development"|"production"}``.
    Scoped to the calling user so tenants cannot rewrite each other's phases.
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        payload = await request.json()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {e}")
    eval_name = (payload or {}).get("eval_name")
    phase = (payload or {}).get("phase")
    if not isinstance(eval_name, str) or not eval_name.strip():
        raise HTTPException(status_code=400, detail="eval_name is required")
    eval_collection = db.get_collection(config.evaluation_collection)
    svc = EvaluationLifecycleService(eval_collection)
    try:
        return svc.set_phase(eval_name, phase, user_name=user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/evaluation/lifecycle_default")
async def get_lifecycle_default():
    """Phase this deployment stamps on new evaluations, so the UI can open on
    the matching filter (dev app -> Dev, prod app -> Prod)."""
    return {"env": config.ENV, "default_phase": env_default_phase()}


@app.post("/evaluation/migrate_lifecycle_phase")
async def migrate_lifecycle_phase(request: Request, db: MongoDB = Depends(get_db)):
    """ADR-028 §4: idempotent one-time backfill of missing ``lifecycle_phase``.

    Body: optional ``{"default_phase": "development"|"production"}`` (defaults
    to ``"development"`` so existing records inherit the in-dev bucket).
    """
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    default_phase = (payload or {}).get("default_phase", DEFAULT_LIFECYCLE_PHASE)
    eval_collection = db.get_collection(config.evaluation_collection)
    svc = EvaluationLifecycleService(eval_collection)
    try:
        return svc.backfill_default_phases(default_phase=default_phase)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 123
@app.get("/evaluation/get_connections", response_model=List[str])
# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 149 — deprecated alias formalization
@app.get("/evaluation/get_target_system", response_model=List[str])  # deprecated alias
def get_connections(db: MongoDB = Depends(get_db)):
    """List available connection types.

    iter-195: union of legacy hardcoded enums (wex/aisera/pnp/cx) +
    the *names* of connections registered via ``/connections/register``
    or ``/evaluation/save_connection``. The value selected in the UI is
    stored on the evaluation and resolved by name at run time
    (``EvaluationService._get_response_from_registered_connection``), so
    names — not connection types — must be returned here.
    """
    # Only user-added connections (name + invocation URL) are listed.
    try:
        col = db.get_collection("connections")
        return sorted({d.get("name") for d in col.find({}, {"name": 1}) if d.get("name")})
    except Exception:
        return []


@app.get("/evaluation/get_connection_details")
def get_connection_details(db: MongoDB = Depends(get_db)):
    """Registered Connections list: ``[{name, url, connection_type}]``
    sorted by name. No auth values are returned."""
    try:
        col = db.get_collection("connections")
        docs = col.find({}, {"name": 1, "base_url": 1, "connection_type": 1, "params": 1})
        rows = [
            {"name": d.get("name"), "url": d.get("base_url") or "",
             "connection_type": d.get("connection_type") or "",
             "body_template": (d.get("params") or {}).get("body_template") or ""}
            for d in docs if d.get("name")
        ]
        return sorted(rows, key=lambda r: r["name"])
    except Exception:
        return []


@app.post("/evaluation/delete_connection")
def delete_eval_connection(payload: Dict = Body(...), db: MongoDB = Depends(get_db)):
    """Delete Registered Connections button: remove one connection by
    ``name``. Evaluations that already ran keep their stored results."""
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=_MSG_NAME_REQUIRED)
    res = db.get_collection("connections").delete_one({"name": name})
    if res.deleted_count == 0:
        raise HTTPException(status_code=404, detail=f"connection {name!r} not found")
    return {"deleted": True, "name": name}


@app.post("/evaluation/connection_schema")
def connection_schema(payload: Dict = Body(...)):
    """"Generate from endpoint" in the connection form: discover the
    endpoint's input fields (name/type/required) and suggest a body template
    with the required fields and {{question}} in the text field."""
    from services import serving_endpoint_client as sec
    from services import endpoint_schema as es
    from services.url_guard import validate_outbound_url
    try:
        url = validate_outbound_url(sec.validate_url(payload.get("url") or payload.get("base_url") or ""))
        headers = sec._auth_headers()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    schema = es.discover_schema(url, headers, force=True)
    if not schema:
        return {"found": False, "fields": [], "suggested_template": None,
                "message": "Could not read the endpoint's input schema; enter the body manually."}
    return {"found": True, "source": schema["source"], "fields": schema["fields"],
            "suggested_template": es.suggest_template(schema)}


@app.post("/evaluation/test_saved_connection")
def test_saved_connection(payload: Dict = Body(...), db: MongoDB = Depends(get_db)):
    """TEST button in "Registered Connections": call the connection's
    invocation URL with SAMPLE_AGENT_INPUTS. Nothing is persisted."""
    from services.connectors import get_connector
    from services import serving_endpoint_client as sec
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=_MSG_NAME_REQUIRED)
    prompt = str(payload.get("text") or "").strip() or "Hello"
    test_question = str(payload.get("test_question") or "").strip()
    doc = db.get_collection("connections").find_one({"name": name})
    if not doc:
        raise HTTPException(status_code=404, detail=f"connection {name!r} not found")
    if doc.get("connection_type") == sec.CONNECTION_TYPE:
        result = sec.score_model(doc.get("base_url") or "", sec.SAMPLE_AGENT_INPUTS,
                                 timeout_s=float(doc.get("timeout_s") or sec.DEFAULT_TIMEOUT_S),
                                 body_template=(doc.get("params") or {}).get("body_template"),
                                 variables=sec.sample_variables(test_question or None),
                                 question_into_static=bool(test_question))
        result.update({"name": name, "url": doc.get("base_url"),
                       "warnings": sec.template_warnings((doc.get("params") or {}).get("body_template"))})
        return result
    try:
        resp = get_connector(doc).send(prompt)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        return {"name": name, "response": "", "status": "error", "error": str(e)}
    return {
        "name": name,
        "url": doc.get("base_url"),
        "response": (resp.text or "").strip(),
        "status": resp.status,
        "error": resp.error,
        "http_status": (resp.metadata or {}).get("http_status"),
        "latency_ms": round(resp.latency_ms or 0.0, 1),
        "raw": resp.raw,
    }


# ---------------------------------------------------------------------------
# Live-agent connections (ADR-028 iter-195) — A2A + MCP target systems.
# A connection persists as one doc in the `connections` collection. The
# connector registry maps `connection_type` to the implementation; the
# /invoke endpoint drives the external agent and returns/persists a trace.
# ---------------------------------------------------------------------------

def _parse_connection_registration(body: dict, supported_types):
    name = (body.get("name") or "").strip()
    ctype = (body.get("connection_type") or "").strip().lower()
    base_url = (body.get("base_url") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail=_MSG_NAME_REQUIRED)
    if ctype not in supported_types:
        raise HTTPException(
            status_code=400,
            detail=f"connection_type must be one of {supported_types}, got {ctype!r}",
        )
    if not base_url:
        raise HTTPException(status_code=400, detail="base_url is required")
    return name, ctype, base_url


def _build_connection_doc(body: dict, name: str, ctype: str, base_url: str, user_id: str) -> dict:
    return {
        "name": name,
        "connection_type": ctype,
        "base_url": base_url,
        "auth_type": (body.get("auth_type") or "none").lower(),
        "auth_value": body.get("auth_value") or "",
        "headers": dict(body.get("headers") or {}),
        "params": dict(body.get("params") or {}),
        "description": body.get("description") or "",
        "tags": list(body.get("tags") or []),
        "timeout_s": float(body.get("timeout_s") or 60.0),
        "created_by": user_id,
        "created_at": utc_now().isoformat() + "Z",
    }


@app.post("/connections/register")
def connections_register(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Register a new live-agent connection.

    Body must include: ``name``, ``connection_type`` (a2a|mcp|custom_http|
    openai_compatible), ``base_url``. For ``openai_compatible``, provide
    ``params.model`` and optionally ``params.endpoint`` (default
    ``/v1/chat/completions``) and ``params.health_endpoint`` (default
    ``/v1/models``).
    Optional: ``auth_type`` (bearer|header|none, default none),
    ``auth_value``, ``headers``, ``params`` (protocol-specific),
    ``description``, ``tags``, ``timeout_s``.
    """
    from services.connectors import SUPPORTED_CONNECTOR_TYPES
    name, ctype, base_url = _parse_connection_registration(body, SUPPORTED_CONNECTOR_TYPES)
    user_id = (request.headers.get('x-forwarded-preferred-username') if request else None) or DEFAULT_USER_ID
    col = db.get_collection("connections")
    if col.find_one({"name": name}):
        raise HTTPException(status_code=409, detail=f"connection name {name!r} already exists")
    doc = _build_connection_doc(body, name, ctype, base_url, user_id)
    res = col.insert_one(doc)
    doc["_id"] = str(res.inserted_id)
    # Don't echo auth_value back.
    safe = {k: v for k, v in doc.items() if k != "auth_value"}
    safe["has_auth"] = bool(doc["auth_value"])
    return {"saved": True, "connection": safe}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 195
@app.get("/connections/list")
def connections_list(connection_type: Optional[str] = None, db: MongoDB = Depends(get_db)):
    """List registered live-agent connections (auth_value redacted)."""
    col = db.get_collection("connections")
    q: Dict[str, Any] = {}
    if connection_type:
        q["connection_type"] = connection_type.lower()
    out = []
    for doc in col.find(q):
        doc["_id"] = str(doc.get("_id"))
        has_auth = bool(doc.get("auth_value"))
        doc.pop("auth_value", None)
        doc["has_auth"] = has_auth
        out.append(doc)
    return {"connections": out}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 195
@app.get("/connections/{connection_id}")
def connections_get(connection_id: str, db: MongoDB = Depends(get_db)):
    col = db.get_collection("connections")
    doc = _find_connection_doc(col, connection_id)
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_CONNECTION_NOT_FOUND)
    doc["_id"] = str(doc.get("_id"))
    has_auth = bool(doc.get("auth_value"))
    doc.pop("auth_value", None)
    doc["has_auth"] = has_auth
    return doc


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 195
@app.delete("/connections/{connection_id}")
def connections_delete(connection_id: str, db: MongoDB = Depends(get_db)):
    col = db.get_collection("connections")
    doc = _find_connection_doc(col, connection_id)
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_CONNECTION_NOT_FOUND)
    col.delete_one({"_id": doc["_id"]})
    return {"deleted": True, "name": doc.get("name")}


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 195
@app.post("/connections/{connection_id}/health")
def connections_health(connection_id: str, db: MongoDB = Depends(get_db)):
    """Run the connector's health probe (e.g. fetch agent card / tools/list)."""
    from services.connectors import get_connector
    col = db.get_collection("connections")
    doc = _find_connection_doc(col, connection_id)
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_CONNECTION_NOT_FOUND)
    try:
        conn = get_connector(doc)
        return conn.health_check()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        return {"ok": False, "detail": f"connector error: {exc}"}


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 195
@app.post("/connections/{connection_id}/invoke")
def connections_invoke(connection_id: str, body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Send a single prompt through the connection; return the agent response.

    Body: ``{"prompt": str, "context": dict?, "persist_trace": bool=true}``.

    When ``persist_trace`` is true, also writes an `imported_traces` doc
    so the response is visible in SEAL's existing trace browser + judge
    pipelines.
    """
    from services.connectors import get_connector
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt is required")
    persist = body.get("persist_trace", True)
    col = db.get_collection("connections")
    doc = _find_connection_doc(col, connection_id)
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_CONNECTION_NOT_FOUND)
    try:
        conn = get_connector(doc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        resp = conn.send(prompt, context=body.get("context") or {})
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"connector send failed: {exc}")
    payload = {
        "status": resp.status,
        "response": resp.text,
        "latency_ms": resp.latency_ms,
        "error": resp.error,
        "tool_calls": resp.tool_calls,
        "metadata": resp.metadata,
    }
    if persist:
        trace_doc = resp.as_trace_payload(prompt=prompt, connection_name=doc.get("name", ""))
        trace_doc.update({
            "trace_id": f"live:{doc.get('name','')}-{utc_now().strftime('%Y%m%d%H%M%S%f')}",
            "import_id": f"live-{doc.get('name','')}-{utc_now().strftime('%Y-%m-%d')}",
            "import_name": f"live-invoke-{doc.get('name','')}",
            "imported_at": utc_now().isoformat() + "Z",
            "experiment_id": f"connection:{connection_id}",
            "timestamp": utc_now().isoformat() + "Z",
        })
        traces_col = db.get_collection("imported_traces")
        ins = traces_col.insert_one(trace_doc)
        payload["trace_id"] = trace_doc["trace_id"]
        payload["trace_db_id"] = str(ins.inserted_id)
    return payload


def _find_connection_doc(col, connection_id: str):
    """Look up a connection by ObjectId, name, or string _id."""
    from bson import ObjectId
    from bson.errors import InvalidId
    if not connection_id:
        return None
    try:
        oid = ObjectId(connection_id)
    except (InvalidId, TypeError):
        oid = None
    queries = []
    if oid:
        queries.append({"_id": oid})
    queries.append({"_id": connection_id})
    queries.append({"name": connection_id})
    for q in queries:
        doc = col.find_one(q)
        if doc:
            return doc
    return None


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 103 — see docs/automation-contract.md
@app.get('/evaluation/list_suite')
async def list_suite(request: Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        suite_collection = db.get_collection(config.suite_collection)
        response = list(suite_collection.find({"user_name":user_id}))
        return [serialize_mongo_document(doc) for doc in response]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/evaluation/run_evaluation")
async def run_evaluation(request: Request):
    try:
        params = await request.json()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON body: {e}")
    if not isinstance(params, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON object")
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    params['user_name'] = user_id
    task_id = submit_task(_eval_service.run_evaluation, params)
    return {"status": _STATUS_JOB_SUBMITTED, "run_id": task_id}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post('/evaluation/create_evaluation_suite')
async def create_evaluation_suite(request: Request, db: MongoDB = Depends(get_db)):
    suite_collection = db.get_collection(config.suite_collection)
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        payload = await request.json()  # Parse incoming JSON
        payload["creation_date"]=datetime.now()
        payload["user_name"]=user_id
        result = suite_collection.insert_one(payload)
        return {
            "message": "Document saved successfully.",
            "inserted_id": str(result.inserted_id)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class UpdateModel(BaseModel):
    suite_id: str
    evaluation_id: list[str]

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post("/evaluation/update_suite")
def update_suite(
    input_data: UpdateModel = Body(...),
    db: MongoDB = Depends(get_db)
):
    
    suite_collection=db.get_collection(config.suite_collection)
    try:
        query = {
        "_id": ObjectId(input_data.suite_id)
        }
        update = {
            "$pull": {
                "data": {
                    "_id": {"$in": input_data.evaluation_id}
                }
            }
        }
        suite_collection.update_one(query, update)
        return {
        "status": "updated suite successfully"
        }
    except Exception as e:
        return {
        "error": e,
        "status": "error"
        }


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 123
@app.post('/evaluation/add_evaluation_to_suite')
async def add_evaluation_to_suite(payload: Dict, db: MongoDB = Depends(get_db)):
    suite_collection = db.get_collection(config.suite_collection)
    try:
        result = suite_collection.update_one(
        {"_id": ObjectId(payload['suite_id'])},
        {"$push": {"data": {"$each": payload['data']}}},
        upsert=True  # Creates suite if not found
        )
        return {
            "matched": result.matched_count,
            "modified": result.modified_count,
            "inserted": len(payload['data']),
            "message": f"Inserted {len(payload['data'])} evaluations into suite"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/evaluation/get_evaluation_job_run_staus")
def get_evaluation_run_status(run_id: str):
    """Check status of a local evaluation task."""
    task = task_store.get(run_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    state_map = {"RUNNING": "RUNNING", "SUCCESS": "TERMINATED", "FAILED": "TERMINATED"}
    result_map = {"RUNNING": None, "SUCCESS": "SUCCESS", "FAILED": "FAILED"}
    return {
        "state": {
            "life_cycle_state": state_map.get(task["state"], "TERMINATED"),
            "result_state": result_map.get(task["state"], task["state"]),
        }
    }
    

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/evaluation/run_suite")
def run_suite(params: Dict,db: MongoDB = Depends(get_db)):
    suite_collection=db.get_collection(config.suite_collection)
    suite_collection.update_one(
        { "_id": ObjectId(params['_id']) },
        { "$inc": { "count": 1 } }
    )
    task_id = submit_task(_suite_service.run_suite, params['_id'])
    return {"status": _STATUS_JOB_SUBMITTED, "run_id": task_id}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 148 — zero-consumer formalization
@app.post('/groundtruth_generation/read_bulk_upload')
def read_bulk_upload(request:Request,params: Dict, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    question_collection=db.get_collection(config.collection_name)
    result = question_collection.find_one(
        {"collection_id": params['collection_id'],"user_name":user_id},{"_id":0})
    if result is None:
        # Run bulk upload synchronously (replaces Databricks job + polling)
        upload_result = _bulk_upload_service.process(params['collection_id'])
        if upload_result.get("result_state") == "SUCCESS":
            return {'status': 'file saved successfully',"result_state":"SUCCESS"}
        else:
            return {"status":"job failed","message":upload_result.get("error","unknown error"),"result_state":"FAILED"}
    else:
        # Rows already saved. Fill topics that are still empty without
        # creating a new question set or rewriting question/groundtruth.
        try:
            _bulk_upload_service.backfill_missing_topics(params['collection_id'])
        except Exception as exc:
            print(f"Bulk topic backfill skipped: {exc}")
        return {'status': 'file saved successfully',"result_state":"SUCCESS","message":"data already stored"}
    

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 130
@app.post('/groundtruth_generation/treemap')
def treemap(request: Request,input_list: list[str] = Body(...), db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    question_collection = db.get_collection(config.collection_name)
    query = {"question_set_id": {"$in": input_list},"user_name":user_id}
    results = list(question_collection.find(query,{"_id":0}))
    df = pd.DataFrame(results)
    if 'hierarchical_topics' not in df.columns:
        df['hierarchical_topics'] = None
    df['hierarchical_topics'] = df.apply(fill_hierarchy, axis=1)
    tree_json=generate_treemap_graph(df)
    return tree_json

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post('/evaluation/get_evaluation_scores')
def get_evaluation_scores(payload: Dict,db: MongoDB = Depends(get_db)):
    evaluation_collection=db.get_collection(config.evaluation_collection)
    result_index = (payload or {}).get("result_index", None)
    if result_index is None:
        projection = {"result": {MONGO_SLICE: -1}}
    else:
        try:
            index = int(result_index)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=_MSG_INVALID_RESULT_INDEX)
        if index < 0:
            raise HTTPException(status_code=400, detail=_MSG_INVALID_RESULT_INDEX)
        projection = {"result": {MONGO_SLICE: [index, 1]}}

    projection["question_set_id"] = 1
    latest_result = evaluation_collection.find_one(
        {"_id": ObjectId(payload["_id"])},
        projection,
    )
    rows = latest_result["result"][0] if latest_result and "result" in latest_result and latest_result["result"] else []
    if latest_result:
        question_set_id = latest_result.get("question_set_id")
        if not question_set_id and rows and isinstance(rows[0], dict):
            question_set_id = rows[0].get("question_set_id")
        try:
            _bulk_upload_service.backfill_question_set(question_set_id)
        except Exception as exc:
            print(f"Bulk topic backfill skipped: {exc}")
        overlay_topics_from_questions(db, question_set_id, rows)
    return _json_safe(rows or [])


@app.post("/evaluation/list_evaluation_runs")
def list_evaluation_runs(payload: Dict, db: MongoDB = Depends(get_db)):
    """Date, time, and model for each saved run of one evaluation.

    Omitting ``result_index`` on get_evaluation_scores still returns the latest
    run. This list is how the UI opens an older run.
    """
    eval_id = (payload or {}).get("_id")
    if not eval_id:
        raise HTTPException(status_code=400, detail=_MSG_ID_REQUIRED)
    try:
        oid = ObjectId(eval_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid evaluation id")
    evaluation_collection = db.get_collection(config.evaluation_collection)
    rows = list(
        evaluation_collection.aggregate(
            [
                {"$match": {"_id": oid}},
                {
                    "$project": {
                        "runs": {
                            "$map": {
                                "input": {
                                    "$range": [
                                        0,
                                        {"$size": {"$ifNull": ["$result", []]}},
                                    ]
                                },
                                "as": "idx",
                                "in": {
                                    "$let": {
                                        "vars": {
                                            "row": {
                                                "$arrayElemAt": [
                                                    {"$arrayElemAt": ["$result", "$$idx"]},
                                                    0,
                                                ]
                                            }
                                        },
                                        "in": {
                                            "index": "$$idx",
                                            "ran_at": "$$row.response_timestamp",
                                            "gtm_model": "$$row.gtm_model",
                                        },
                                    }
                                },
                            }
                        }
                    }
                },
            ]
        )
    )
    runs = (rows[0].get("runs") if rows else None) or []
    return _json_safe(runs)


@app.get("/evaluation/gtm_companion_models")
def get_gtm_companion_models():
    """Models the user can choose when running a GTM Companion evaluation."""
    models = getattr(config, "gtm_companion_models", None) or []
    return {"models": list(models)}


@app.get("/evaluation/success_companion_models")
def get_success_companion_models():
    """Models the user can choose when running a Success Companion evaluation."""
    models = getattr(config, "success_companion_models", None) or []
    return {"models": list(models)}


@app.get("/evaluation/deal_companion_models")
def get_deal_companion_models():
    """Models the user can choose when running a Deal Companion evaluation."""
    models = getattr(config, "deal_companion_models", None) or []
    return {"models": list(models)}


@app.post("/evaluation/compare_gtm_models")
def compare_gtm_models(payload: Dict, db: MongoDB = Depends(get_db)):
    """Compare the latest two GTM Companion runs that used different models."""
    eval_id = (payload or {}).get("_id")
    if not eval_id:
        raise HTTPException(status_code=400, detail=_MSG_ID_REQUIRED)
    try:
        oid = ObjectId(eval_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid evaluation id")
    evaluation_collection = db.get_collection(config.evaluation_collection)
    doc = evaluation_collection.find_one({"_id": oid}, {"result": 1})
    batches = (doc or {}).get("result") or []
    return _json_safe(compare_gtm_model_runs(batches))


@app.post("/evaluation/compare_answers")
def compare_answers(payload: Dict, db: MongoDB = Depends(get_db)):
    """Judge which answer is better: previous ground truth or current RAG response.

    User-triggered. Writes winner and reason onto the same eval_collection
    result rows.
    """
    eval_id = (payload or {}).get("_id")
    if not eval_id:
        raise HTTPException(status_code=400, detail=_MSG_ID_REQUIRED)
    result_index = (payload or {}).get("result_index", None)
    if result_index is not None:
        try:
            result_index = int(result_index)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=_MSG_INVALID_RESULT_INDEX)
    evaluation_collection = db.get_collection(config.evaluation_collection)
    try:
        compared = compare_evaluation_answers(
            evaluation_collection,
            eval_id,
            result_index=result_index,
        )
    except AnswerComparisonError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Answer comparison failed: {exc}",
        )
    try:
        oid = ObjectId(eval_id)
    except Exception:
        oid = None
    if oid is not None:
        source = evaluation_collection.find_one({"_id": oid}, {"question_set_id": 1})
        overlay_topics_from_questions(
            db, (source or {}).get("question_set_id"), compared.get("rows") or [],
        )
    return _json_safe(compared)


@app.post("/evaluation/judge_runs")
def judge_runs(payload: Dict, db: MongoDB = Depends(get_db)):
    """Judge two or more selected runs against each other.

    User-triggered. Reads each question's answer across the selected runs
    and judges which one is better, and why. Not persisted.
    """
    eval_id = (payload or {}).get("_id")
    if not eval_id:
        raise HTTPException(status_code=400, detail=_MSG_ID_REQUIRED)
    runs = (payload or {}).get("runs") or []
    evaluation_collection = db.get_collection(config.evaluation_collection)
    try:
        result = judge_selected_runs(evaluation_collection, eval_id, runs)
    except RunJudgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Judge runs failed: {exc}",
        )
    return _json_safe(result)

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 124
@app.post('/suite/get_evaluation_scores')
def get_suite_evaluation_scores(payload: Dict,db: MongoDB = Depends(get_db)):
    suite_collection=db.get_collection(config.suite_collection)
        
    latest_result = suite_collection.find_one(
        {"_id": ObjectId(payload["_id"])},
        {"suite_result":{MONGO_SLICE: -1}}
    )
    latest_result = latest_result["suite_result"][0] if latest_result and "suite_result" in latest_result  else None
    return _json_safe(latest_result)

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 130
@app.post('/groundtruth_generation/treemap_feedback')
def treemap_feedback(payload:Dict, db: MongoDB = Depends(get_db)):
    question_collection = db.get_collection(config.collection_name)
    #payload['topic_name']
    try:
        question_collection.update_many(
            { "topic_name": payload['topic_name']},
            {
                "$set": {
                "feedback":payload['feedback'],
                "comments": payload['comments'],
                }
            }
            )
        return {'status': 'feedback saved successfully'}
    except Exception as e:
        return {'status': 'error saving feedback','error':str(e)}
    

def _nested_elem_match_query(field: str, value: str) -> dict:
    return {"result": {_MONGO_ELEM_MATCH: {_MONGO_ELEM_MATCH: {field: value}}}}


def _compute_metric_tiles(unique_eval, evaluation_collection, user_id: str) -> Dict[str, Any]:
    return {
        'accuracy_correctness': calculate_average(unique_eval, evaluation_collection, "accuracy_correctness_deepeval", user_id),
        'bias': calculate_average(unique_eval, evaluation_collection, "bias", user_id),
        'toxicity': calculate_average(unique_eval, evaluation_collection, "toxicity", user_id),
        'answer_relevancy': calculate_average(unique_eval, evaluation_collection, "answer_relevancy", user_id),
        'answer_correctness': calculate_average(unique_eval, evaluation_collection, "answer_correctness", user_id),
        'answer_semantic_similarity': calculate_average(unique_eval, evaluation_collection, "answer_semantic_similarity", user_id),
    }


def _extract_unique_topic_names(unique_eval: list) -> list:
    topics = []
    for entry in unique_eval:
        if not entry:
            continue
        for result_group in entry['result']:
            for item in result_group:
                if item:
                    topics.append(item['topic_name'])
    unique_topics = list(set(topics))
    return [topic for topic in unique_topics if topic is not None]


def _report_from_suite(db: MongoDB, payload: Dict, user_id: str) -> Dict:
    suite_collection = db.get_collection(config.suite_collection)
    oid = ObjectId(payload['data'][0]['_id'])
    doc = list(suite_collection.find({"_id": oid}, {"suite_result": 1, "_id": 0}))
    if not doc:
        return _EMPTY_REPORT
    count_runs = len(doc[0]['suite_result']) if doc and 'suite_result' in doc[0] else 0
    unique_eval = suite_collection.find(
        {"_id": oid}, {"data.evaluation_name": 1, "_id": 0},
    ).distinct("data.evaluation_name")
    evaluation_collection = db.get_collection(config.evaluation_collection)
    response = _compute_metric_tiles(unique_eval, evaluation_collection, user_id)
    response['count'] = count_runs
    suite_response = list(suite_collection.find(
        {"_id": oid}, {"suite_result.result": 1, "_id": 0, "suite_result.run_time": 1},
    ))
    return {"tiles": response, "bar_graph": process_suite_bar_graph(suite_response)}


def _report_from_evaluation(db: MongoDB, payload: Dict, user_id: str) -> Dict:
    evaluation_collection = db.get_collection(config.evaluation_collection)
    oid = ObjectId(payload['data'][0]['_id'])
    doc = list(evaluation_collection.find({"_id": oid}, {"result": 1, "_id": 0}))
    if not doc:
        return _EMPTY_REPORT
    count_runs = len(doc[0]['result']) if doc and 'result' in doc[0] else 0
    unique_eval = evaluation_collection.find(
        {"_id": oid}, {"evaluation_name": 1, "_id": 0},
    ).distinct("evaluation_name")
    response = _compute_metric_tiles(unique_eval, evaluation_collection, user_id)
    response['count'] = count_runs
    eval_response = list(evaluation_collection.find({"_id": oid}, _EVAL_BAR_GRAPH_PROJECTION))
    return {
        "tiles": response,
        "bar_graph": process_evaluation_bar_graph(eval_response),
    }


def _report_from_connection_or_target(db: MongoDB, payload: Dict, user_id: str) -> Dict:
    evaluation_collection = db.get_collection(config.evaluation_collection)
    conn_value = payload['data'][0].get('connection') or payload['data'][0].get('target_system', '')
    elem_query = _nested_elem_match_query("connection", conn_value)
    unique_eval = evaluation_collection.find(
        elem_query, {"evaluation_name": 1, '_id': 0},
    ).distinct("evaluation_name")
    response = _compute_metric_tiles(unique_eval, evaluation_collection, user_id)
    unique_eval_rows = list(evaluation_collection.find(elem_query, _EVAL_BAR_GRAPH_PROJECTION))
    bar_graph = process_evaluation_bar_graph(unique_eval_rows)
    response['count'] = len(bar_graph)
    return {"tiles": response, "bar_graph": bar_graph}


def _report_from_topic(db: MongoDB, payload: Dict, user_id: str) -> Dict:
    evaluation_collection = db.get_collection(config.evaluation_collection)
    topic_name = payload['data'][0]['topic_name']
    elem_query = _nested_elem_match_query("topic_name", topic_name)
    unique_eval = evaluation_collection.find(
        elem_query, {"evaluation_name": 1, '_id': 0},
    ).distinct("evaluation_name")
    response = _compute_metric_tiles(unique_eval, evaluation_collection, user_id)
    unique_eval_rows = list(evaluation_collection.find(elem_query, _EVAL_BAR_GRAPH_PROJECTION))
    bar_graph = process_evaluation_bar_graph(unique_eval_rows)
    response['count'] = len(bar_graph)
    return {"tiles": response, "bar_graph": bar_graph}


def _report_from_eval_results(db: MongoDB, payload: Dict) -> Dict:
    from services.eval_results_service import EvalResultsService
    data = (payload.get('data') or [{}])[0] if payload.get('data') else {}
    rows = EvalResultsService(db).query(
        engine=data.get('engine'),
        eval_target=data.get('eval_target'),
        source_tag=data.get('source_tag'),
        subject_kind=data.get('subject_kind'),
        limit=200,
    )
    tiles: Dict[str, Any] = {"count": len(rows)}
    acc: Dict[str, list] = {}
    bar = []
    for r in rows:
        point, row_acc = _eval_result_row_point(r)
        bar.append(point)
        for name, vals in row_acc.items():
            acc.setdefault(name, []).extend(vals)
    for name, vals in acc.items():
        tiles[name] = round(sum(vals) / len(vals), 4) if vals else None
    return {"tiles": tiles, "bar_graph": bar, "dimensions": sorted(acc.keys())}


def _eval_result_row_point(r: Dict) -> tuple:
    point = {"response_timestamp": (
        r["created_at"].isoformat() if hasattr(r.get("created_at"), "isoformat")
        else str(r.get("created_at", "")))}
    row_acc: Dict[str, list] = {}
    for name, cell in (r.get("metrics") or {}).items():
        s = cell.get("score") if isinstance(cell, dict) else cell
        if isinstance(s, (int, float)):
            row_acc.setdefault(name, []).append(s)
            point[name] = round(s, 4)
    return point, row_acc


def _report_id_intent_valid(payload: Dict) -> bool:
    if payload.get('report_intent') not in _REPORT_ID_INTENTS:
        return True
    try:
        _rid = (payload.get('data') or [{}])[0].get('_id')
        ObjectId(_rid)
        return True
    except Exception:
        return False


def _build_report_for_intent(db: MongoDB, payload: Dict, user_id: str) -> Dict:
    intent = payload.get('report_intent')
    if intent == 'suite':
        return _report_from_suite(db, payload, user_id)
    if intent == 'evaluation':
        return _report_from_evaluation(db, payload, user_id)
    if intent in ('connection', 'target_system'):
        return _report_from_connection_or_target(db, payload, user_id)
    if intent == 'topic':
        return _report_from_topic(db, payload, user_id)
    if intent == 'eval_results':
        return _report_from_eval_results(db, payload)
    if intent == 'judge':
        return _report_from_judge_runs(db, payload, user_id)
    return {}


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 103 — see docs/automation-contract.md
@app.get("/evaluation/list_topics")
def list_topics(request: Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    evaluation_collection = db.get_collection(config.evaluation_collection)
    unique_eval = list(evaluation_collection.find(
        {"user_name": user_id},
        {"result.topic_name": 1, "_id": 0},
    ))
    try:
        return _extract_unique_topic_names(unique_eval)
    except Exception as e:
        print(e)
        return []

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 130
@app.post('/groundtruth_generation/report_generation')
def report_generation(request: Request,payload: Dict, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    if not _report_id_intent_valid(payload):
        return _json_safe(_EMPTY_REPORT)
    output = _build_report_for_intent(db, payload, user_id)
    return _json_safe(output)


def _fetch_judge_runs_for_report(judge_col, data: Dict) -> list:
    run_id = data.get('run_id')
    source_tag = data.get('source_tag')
    if run_id:
        return list(judge_col.find({"run_id": run_id}))
    if source_tag:
        return list(judge_col.find({"source_tag": source_tag, "mode": "multi"}).sort("month_bucket", 1))
    return list(judge_col.find({"mode": "multi"}).sort("created_at", -1).limit(12))


def _aggregate_judge_dim_totals(runs: list) -> Dict[str, list]:
    dim_totals: Dict[str, list] = {}
    for r in runs:
        dim_means = r.get('dim_means') or {}
        if dim_means:
            for dim, val in dim_means.items():
                if isinstance(val, (int, float)):
                    dim_totals.setdefault(dim, []).append(val)
        elif isinstance(r.get('mean'), (int, float)):
            crit = r.get('criterion') or 'score'
            dim_totals.setdefault(crit, []).append(r['mean'])
    return dim_totals


def _judge_run_bar_graph_point(r: Dict) -> Dict:
    label = r.get('month_bucket') or (
        r['created_at'].isoformat() if hasattr(r.get('created_at'), 'isoformat') else str(r.get('created_at', ''))
    )
    point = {"response_timestamp": label}
    for dim, val in (r.get('dim_means') or {}).items():
        if isinstance(val, (int, float)):
            point[dim] = round(val, 4)
    if r.get('dim_means') is None and isinstance(r.get('mean'), (int, float)):
        point[r.get('criterion') or 'score'] = round(r['mean'], 4)
    return point


def _report_from_judge_runs(db: MongoDB, payload: Dict, _user_id: str) -> Dict:
    """Build a report payload (tiles + bar_graph) from llm_judge_results.

    Accepts either a specific `run_id` or a `source_tag` (aggregates all
    multi-criterion runs sharing that tag, e.g. a monthly trajectory).
    Tiles are dynamic — one per rubric dimension found — so this works
    for any rubric, not just seller_companion_v1.
    """
    judge_col = db.get_collection("llm_judge_results")
    data = (payload.get('data') or [{}])[0] if payload.get('data') else {}
    runs = _fetch_judge_runs_for_report(judge_col, data)

    tiles: Dict[str, Any] = {}
    if not runs:
        tiles['count'] = 0
        return {"tiles": tiles, "bar_graph": []}

    dim_totals = _aggregate_judge_dim_totals(runs)
    bar_graph = [_judge_run_bar_graph_point(r) for r in runs]
    for dim, vals in dim_totals.items():
        tiles[dim] = round(sum(vals) / len(vals), 4) if vals else None
    tiles['count'] = len(runs)
    return {"tiles": tiles, "bar_graph": bar_graph, "dimensions": sorted(dim_totals.keys())}

# ---------------------------------------------------------------------------
# Monitoring, Drift Detection & Policy Violation Alerts (ADR-007 + ADR-012)
# ---------------------------------------------------------------------------

def get_monitoring_service(db: MongoDB = Depends(get_db)) -> MonitoringService:
    return MonitoringService(db)

def get_alert_service(db: MongoDB = Depends(get_db)) -> AlertService:
    return AlertService(db)

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 140 — see docs/automation-contract.md
@app.get("/monitoring/drift/{evaluation_name}")
def monitoring_drift(
    evaluation_name: str,
    request: Request,
    window_size: Optional[int] = None,
    z_threshold: Optional[float] = None,
    db: MongoDB = Depends(get_db),
):
    """Detect drift for an evaluation by comparing recent runs to historical baseline.

    If `z_threshold` or `window_size` is omitted, the service uses the user's
    persisted drift threshold config (defaults 2.0 and 5).
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = MonitoringService(db)
    try:
        result = svc.detect_drift(
            evaluation_name,
            window_size=window_size,
            user_id=user_id,
            z_threshold=z_threshold,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class DriftThresholdRequest(BaseModel):
    z_threshold: float = 2.0
    window_size: int = 5


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 109 — see docs/automation-contract.md
@app.get("/monitoring/drift_threshold")
def monitoring_get_drift_threshold(
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Return the caller's persisted drift threshold config (or defaults)."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = MonitoringService(db)
    return svc.get_drift_threshold_config(user_id)


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 109 — see docs/automation-contract.md
@app.post("/monitoring/drift_threshold")
def monitoring_save_drift_threshold(
    request: Request,
    payload: DriftThresholdRequest = Body(...),
    db: MongoDB = Depends(get_db),
):
    """Persist the caller's drift threshold config."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = MonitoringService(db)
    try:
        return svc.save_drift_threshold_config(
            user_id, payload.z_threshold, payload.window_size
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 140 — see docs/automation-contract.md
@app.get("/monitoring/violations")
def monitoring_violations(
    time_range: int = 24,
    severity: str = None,
    db: MongoDB = Depends(get_db),
):
    """Get recent policy violations within a given time range (hours)."""
    svc = MonitoringService(db)
    try:
        violations = svc.get_policy_violations(time_range=time_range, severity=severity)
        return {"violations": violations, "count": len(violations)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class PolicyInput(BaseModel):
    policies: List[MonitoringPolicy]

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 109 — see docs/automation-contract.md
@app.post("/monitoring/policies")
def monitoring_configure_policies(
    payload: PolicyInput = Body(...),
    db: MongoDB = Depends(get_db),
):
    """Configure monitoring policies (metric thresholds, alert rules)."""
    svc = MonitoringService(db)
    try:
        result = svc.configure_policies(payload.policies)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 109 — see docs/automation-contract.md
@app.get("/monitoring/policies")
def monitoring_get_policies(db: MongoDB = Depends(get_db)):
    """Retrieve all configured monitoring policies."""
    svc = MonitoringService(db)
    try:
        policies = svc.get_policies()
        return {"policies": policies, "count": len(policies)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 109 — see docs/automation-contract.md
@app.get("/monitoring/compare")
def monitoring_compare(
    eval_name_1: str,
    eval_name_2: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Side-by-side comparison of two evaluation runs."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = MonitoringService(db)
    try:
        result = svc.compare_evaluations(eval_name_1, eval_name_2, user_id=user_id)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 106 — see docs/automation-contract.md
@app.get("/monitoring/dashboard/{evaluation_name}")
def monitoring_dashboard(
    evaluation_name: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Aggregated monitoring data for the monitoring dashboard."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = MonitoringService(db)
    try:
        result = svc.get_monitoring_dashboard_data(evaluation_name, user_id=user_id)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class TestAlertPayload(BaseModel):
    alert_type: str = "test"
    message: str = "Test alert"
    channels: List[str] = ["log"]
    webhook_url: Optional[str] = None

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 140 — see docs/automation-contract.md
@app.post("/monitoring/alerts/test")
def monitoring_test_alert(
    payload: TestAlertPayload = Body(...),
    db: MongoDB = Depends(get_db),
):
    """Send a test alert to verify alerting channels are working."""
    svc = MonitoringService(db)
    try:
        details = {
            "message": payload.message,
            "webhook_url": payload.webhook_url,
            "severity": "info",
        }
        result = svc.send_alert(payload.alert_type, details, channels=payload.channels)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/monitoring/alerts/history")
def monitoring_alert_history(
    time_range: int = 24,
    alert_type: str = None,
    severity: str = None,
    evaluation_name: str = None,
    status: str = None,
    limit: int = 100,
    db: MongoDB = Depends(get_db),
):
    """Retrieve alert history from the alerts collection."""
    alert_svc = AlertService(db)
    try:
        alerts = alert_svc.get_alert_history(
            time_range=time_range,
            alert_type=alert_type,
            severity=severity,
            evaluation_name=evaluation_name,
            status=status,
            limit=limit,
        )
        return {"alerts": alerts, "count": len(alerts)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class AlertActionPayload(BaseModel):
    user_id: Optional[str] = None
    notes: Optional[str] = None


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/monitoring/alerts/{alert_id}/acknowledge")
def monitoring_acknowledge_alert(
    alert_id: str,
    request: Request,
    payload: AlertActionPayload = Body(default=AlertActionPayload()),
    db: MongoDB = Depends(get_db),
):
    """Mark an alert as acknowledged."""
    alert_svc = AlertService(db)
    user_id = payload.user_id or request.headers.get(
        "x-forwarded-preferred-username"
    ) or DEFAULT_USER_ID
    updated = alert_svc.acknowledge_alert(alert_id, user_id=user_id, notes=payload.notes)
    if not updated:
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"status": "acknowledged", "alert": updated}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/monitoring/alerts/{alert_id}/resolve")
def monitoring_resolve_alert(
    alert_id: str,
    request: Request,
    payload: AlertActionPayload = Body(default=AlertActionPayload()),
    db: MongoDB = Depends(get_db),
):
    """Mark an alert as resolved."""
    alert_svc = AlertService(db)
    user_id = payload.user_id or request.headers.get(
        "x-forwarded-preferred-username"
    ) or DEFAULT_USER_ID
    updated = alert_svc.resolve_alert(alert_id, user_id=user_id, notes=payload.notes)
    if not updated:
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"status": "resolved", "alert": updated}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 140 — see docs/automation-contract.md
@app.post("/monitoring/alerts/escalate")
def monitoring_escalate_alerts(db: MongoDB = Depends(get_db)):
    """Escalate stale open alerts per their policy thresholds."""
    svc = MonitoringService(db)
    try:
        result = svc.escalate_stale_alerts()
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 108 — see docs/automation-contract.md
@app.get("/monitoring/sla")
def monitoring_sla(
    time_range: int = 168,
    severity: Optional[str] = None,
    db: MongoDB = Depends(get_db),
):
    """SLA metrics across alerts (TTA / TTR, status breakdown, compliance)."""
    svc = MonitoringService(db)
    try:
        return svc.get_sla_metrics(time_range=time_range, severity=severity)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 108 — see docs/automation-contract.md
@app.get("/monitoring/health")
def monitoring_health(db: MongoDB = Depends(get_db)):
    """Health snapshot of the monitoring subsystem (scheduler, alert counts, last alert)."""
    svc = MonitoringService(db)
    try:
        return svc.get_monitoring_health()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 108 — see docs/automation-contract.md
@app.get("/monitoring/corpus-changes")
def monitoring_corpus_changes(
    user_id: Optional[str] = None,
    include_fresh: bool = True,
    db: MongoDB = Depends(get_db),
):
    """Scan collections for stale ground truth (read-only; no alerts raised)."""
    svc = MonitoringService(db)
    try:
        result = svc.scan_corpus_changes(user_id=user_id, raise_alerts=False)
        if not include_fresh:
            result["collections"] = [
                c for c in result.get("collections", []) if c.get("status") != "fresh"
            ]
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 108 — see docs/automation-contract.md
@app.post("/monitoring/corpus-changes/scan")
def monitoring_corpus_changes_scan(
    payload: Optional[Dict] = Body(None),
    db: MongoDB = Depends(get_db),
):
    """Run corpus-change scan and raise `ground_truth_stale` alerts (respecting cooldown)."""
    svc = MonitoringService(db)
    payload = payload or {}
    try:
        return svc.scan_corpus_changes(
            user_id=payload.get("user_id"),
            raise_alerts=True,
            cooldown_minutes=int(payload.get("cooldown_minutes", 60) or 60),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 149 — schedule authoring primitive
@app.put("/evaluation/add_schedule", response_model=StatusAckResponse)
async def add_evaluation_schedule(request: Request,payload: Dict, db: MongoDB = Depends(get_db)):
    evaluation_collection=db.get_collection(config.evaluation_collection)
    if payload['is_schedule_active']==True:
        update_result = evaluation_collection.update_one(
            {"_id": ObjectId(payload['_id'])},
            {"$set": {
                "schedule": payload['cron'],
                "timezone": payload['timezone'],
                "is_schedule_active": payload['is_schedule_active'],
                "start_date": payload.get('start_date'),
                "end_date": payload.get('end_date'),
            }}
        )
        if update_result.matched_count == 0:
            raise HTTPException(status_code=404, detail=_MSG_DOCUMENT_NOT_FOUND)

        return {
            "status": _MSG_SCHEDULE_UPDATED
        }
    else:
        update_result = evaluation_collection.update_one(
            {"_id": ObjectId(payload['_id'])},
            {"$set": {"schedule": None,"timezone":None,"is_schedule_active":payload['is_schedule_active'],"start_date": None,"end_date": None}}
        )
        if update_result.matched_count == 0:
            raise HTTPException(status_code=404, detail=_MSG_DOCUMENT_NOT_FOUND)

        # Clear the mirrored unified record and any live job so the refresh
        # loop doesn't keep re-activating a stale cron for this doc.
        from services.unified_schedule_service import UnifiedScheduleService
        UnifiedScheduleService(db).deactivate(schedule_id=payload['_id'], doc_type="eval")
        try:
            scheduler.remove_job(payload['_id'])
        except Exception:
            pass

        return {
            "status": _MSG_SCHEDULE_UPDATED,
        }

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 157 — see docs/automation-contract.md
@app.put("/suite/add_schedule", response_model=StatusAckResponse)
async def add_suite_schedule(request: Request,payload: Dict, db: MongoDB = Depends(get_db)):
    suite_collection=db.get_collection(config.suite_collection)
    if payload['is_schedule_active']==True:
        update_result = suite_collection.update_one(
            {"_id": ObjectId(payload['_id'])},
            {"$set": {
                "schedule": payload['cron'],
                "timezone": payload['timezone'],
                "is_schedule_active": payload['is_schedule_active'],
                "start_date": payload.get('start_date'),
                "end_date": payload.get('end_date'),
            }}
        )
        if update_result.matched_count == 0:
            raise HTTPException(status_code=404, detail=_MSG_DOCUMENT_NOT_FOUND)

        return {
            "status": _MSG_SCHEDULE_UPDATED
        }
    else:
        update_result = suite_collection.update_one(
            {"_id": ObjectId(payload['_id'])},
            {"$set": {"schedule": None,"timezone":None,"is_schedule_active":payload['is_schedule_active'],"start_date": None,"end_date": None}}
        )
        if update_result.matched_count == 0:
            raise HTTPException(status_code=404, detail=_MSG_DOCUMENT_NOT_FOUND)

        # Clear the mirrored unified record and any live job so the refresh
        # loop doesn't keep re-activating a stale cron for this doc.
        from services.unified_schedule_service import UnifiedScheduleService
        UnifiedScheduleService(db).deactivate(schedule_id=payload['_id'], doc_type="suite")
        try:
            scheduler.remove_job(payload['_id'])
        except Exception:
            pass

        return {
            "status": _MSG_SCHEDULE_UPDATED,
        }

@app.post("/evaluation/schedules/detect-conflicts")
def detect_schedule_conflicts_endpoint(body: dict = Body(...)):
    """Detect firing-time collisions between a candidate cron and existing active schedules (ADR-014)."""
    from services.schedule_service import ScheduleService
    cron = body.get("cron")
    timezone = body.get("timezone") or "UTC"
    kind = body.get("kind", "evaluation")
    exclude_id = body.get("exclude_id")
    user_name = body.get("user_name")
    window_seconds = body.get("window_seconds", 300)
    horizon_hours = body.get("horizon_hours", 168)
    max_fires = body.get("max_fires_per_schedule", 50)
    svc = ScheduleService()
    try:
        return svc.detect_conflicts(
            cron=cron,
            timezone=timezone,
            kind=kind,
            exclude_id=exclude_id,
            user_name=user_name,
            window_seconds=window_seconds,
            horizon_hours=horizon_hours,
            max_fires_per_schedule=max_fires,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/history/record")
def schedule_history_record_endpoint(body: dict = Body(...)):
    """Record a scheduled-job execution to the schedule_history collection (ADR-014).

    Required: ``schedule_id``, ``kind``
    (``evaluation``|``suite``), ``trigger_time`` (ISO string or epoch
    seconds), ``status`` (``success``|``failure``|``running``|
    ``skipped``|``timeout``). Optional: ``duration_ms``, ``error``,
    ``result_id``, ``user_name``, ``metadata``. Invalid inputs surface
    as ``{recorded: false, skipped_reason: ...}`` rather than raising,
    so bulk backfill callers can log-and-continue.
    """
    from services.schedule_history_service import ScheduleHistoryService
    svc = ScheduleHistoryService()
    return svc.record_execution(
        schedule_id=body.get("schedule_id"),
        kind=body.get("kind"),
        trigger_time=body.get("trigger_time"),
        status=body.get("status"),
        duration_ms=body.get("duration_ms"),
        error=body.get("error"),
        result_id=body.get("result_id"),
        user_name=body.get("user_name"),
        metadata=body.get("metadata"),
    )


@app.post("/evaluation/schedules/history/list")
def schedule_history_list_endpoint(body: dict = Body(...)):
    """List recorded scheduled-job executions with filters (ADR-014).

    Optional filters: ``schedule_id``, ``kind``, ``user_name``,
    ``status``, ``since``, ``until``, ``limit`` (default 100, max 1000).
    Results are sorted by ``trigger_time`` descending. ``ValueError``
    (bad ``kind`` or ``status``) → HTTP 400.
    """
    from services.schedule_history_service import ScheduleHistoryService
    svc = ScheduleHistoryService()
    try:
        return svc.list_executions(
            schedule_id=body.get("schedule_id"),
            kind=body.get("kind"),
            user_name=body.get("user_name"),
            status=body.get("status"),
            limit=body.get("limit", 100),
            since=body.get("since"),
            until=body.get("until"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/history/summary")
def schedule_history_summary_endpoint(body: dict = Body(...)):
    """Summarise schedule history for a dashboard view (ADR-014).

    Optional filters: ``schedule_id``, ``kind``, ``user_name``,
    ``horizon_hours`` (bound the window), ``recent_failure_limit``
    (default 5). Returns status/kind counts, success rate, duration
    percentiles, last success/failure timestamps, consecutive-failure
    streak, and the most recent failure records.
    """
    from services.schedule_history_service import ScheduleHistoryService
    svc = ScheduleHistoryService()
    try:
        return svc.summarize(
            schedule_id=body.get("schedule_id"),
            kind=body.get("kind"),
            user_name=body.get("user_name"),
            horizon_hours=body.get("horizon_hours"),
            recent_failure_limit=body.get("recent_failure_limit", 5),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/notifications/policies")
def schedule_notification_save_policy_endpoint(body: dict = Body(...)):
    """Create or update a schedule failure-notification policy (ADR-014)."""
    from services.schedule_notification_service import ScheduleNotificationService
    svc = ScheduleNotificationService()
    try:
        return svc.save_policy(
            schedule_id=body.get("schedule_id"),
            kind=body.get("kind"),
            consecutive_failures_threshold=body.get("consecutive_failures_threshold"),
            failure_rate_threshold=body.get("failure_rate_threshold"),
            horizon_hours=body.get("horizon_hours"),
            cooldown_minutes=body.get("cooldown_minutes", 0),
            min_sample_size=body.get("min_sample_size", 1),
            channels=body.get("channels"),
            default_severity=body.get("default_severity"),
            severity_map=body.get("severity_map"),
            user_name=body.get("user_name"),
            active=body.get("active", True),
            policy_id=body.get("policy_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/notifications/policies/list")
def schedule_notification_list_policies_endpoint(body: dict = Body(...)):
    """List schedule failure-notification policies (ADR-014)."""
    from services.schedule_notification_service import ScheduleNotificationService
    svc = ScheduleNotificationService()
    try:
        return svc.list_policies(
            schedule_id=body.get("schedule_id"),
            kind=body.get("kind"),
            user_name=body.get("user_name"),
            active=body.get("active"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/notifications/policies/delete")
def schedule_notification_delete_policy_endpoint(body: dict = Body(...)):
    """Delete a schedule failure-notification policy (ADR-014)."""
    from services.schedule_notification_service import ScheduleNotificationService
    svc = ScheduleNotificationService()
    try:
        return svc.delete_policy(body.get("policy_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/notifications/evaluate")
def schedule_notification_evaluate_endpoint(body: dict = Body(...)):
    """Evaluate a schedule failure-notification policy against history (ADR-014).

    Pass ``policy_id`` or (``schedule_id`` + ``kind``). Use
    ``dry_run: true`` to skip persisting the notification record.
    """
    from services.schedule_notification_service import ScheduleNotificationService
    svc = ScheduleNotificationService()
    try:
        return svc.evaluate(
            policy_id=body.get("policy_id"),
            schedule_id=body.get("schedule_id"),
            kind=body.get("kind"),
            dry_run=bool(body.get("dry_run", False)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/notifications/list")
def schedule_notification_list_endpoint(body: dict = Body(...)):
    """List the schedule failure-notification log (ADR-014)."""
    from services.schedule_notification_service import ScheduleNotificationService
    svc = ScheduleNotificationService()
    try:
        return svc.list_notifications(
            schedule_id=body.get("schedule_id"),
            policy_id=body.get("policy_id"),
            kind=body.get("kind"),
            severity=body.get("severity"),
            since=body.get("since"),
            limit=body.get("limit", 100),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/create")
def review_assignment_create_endpoint(body: dict = Body(...)):
    """Create a review assignment for a specific SME (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.create_assignment(
            question_set_id=body.get("question_set_id"),
            assignee=body.get("assignee"),
            assigner=body.get("assigner"),
            priority=body.get("priority", "normal"),
            due_date=body.get("due_date"),
            topic_name=body.get("topic_name"),
            qa_ids=body.get("qa_ids"),
            notes=body.get("notes"),
            assignment_id=body.get("assignment_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/list")
def review_assignment_list_endpoint(body: dict = Body(...)):
    """List/filter review assignments, sorted priority-desc (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.list_assignments(
            assignee=body.get("assignee"),
            question_set_id=body.get("question_set_id"),
            status=body.get("status"),
            priority=body.get("priority"),
            assigner=body.get("assigner"),
            limit=body.get("limit", 100),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/get")
def review_assignment_get_endpoint(body: dict = Body(...)):
    """Look up a single review assignment by id (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.get_assignment(body.get("assignment_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/update-status")
def review_assignment_update_status_endpoint(body: dict = Body(...)):
    """Transition a review assignment's status with history tracking (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.update_status(
            assignment_id=body.get("assignment_id"),
            new_status=body.get("new_status"),
            actor=body.get("actor"),
            note=body.get("note"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/reassign")
def review_assignment_reassign_endpoint(body: dict = Body(...)):
    """Move an assignment to a different SME (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.reassign(
            assignment_id=body.get("assignment_id"),
            new_assignee=body.get("new_assignee"),
            actor=body.get("actor"),
            note=body.get("note"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/assignments/summary")
def review_assignment_summary_endpoint(body: dict = Body(...)):
    """Aggregate counts + overdue + completion_ms for review assignments (ADR-011)."""
    from services.review_assignment_service import ReviewAssignmentService
    svc = ReviewAssignmentService()
    try:
        return svc.summarize(
            assignee=body.get("assignee"),
            question_set_id=body.get("question_set_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/conflicts/apply")
def conflict_apply_endpoint(body: dict = Body(...)):
    """Apply a bulk edit with optimistic-concurrency conflict detection (ADR-011)."""
    from services.conflict_resolution_service import ConflictResolutionService
    svc = ConflictResolutionService()
    try:
        return svc.apply_update(
            source_collection=body.get("source_collection"),
            doc_filter=body.get("doc_filter") or {},
            base_snapshot=body.get("base_snapshot") or {},
            proposed_updates=body.get("proposed_updates") or {},
            strategy=body.get("strategy", "reject"),
            preferred_by=body.get("preferred_by"),
            editor=body.get("editor"),
            fields_to_check=body.get("fields_to_check"),
            note=body.get("note"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/conflicts/list")
def conflict_list_endpoint(body: dict = Body(...)):
    """List the conflict audit log with optional filters (ADR-011)."""
    from services.conflict_resolution_service import ConflictResolutionService
    svc = ConflictResolutionService()
    try:
        return svc.list_conflicts(
            source_collection=body.get("source_collection"),
            editor=body.get("editor"),
            strategy=body.get("strategy"),
            since=body.get("since"),
            limit=body.get("limit", 100),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/conflicts/summary")
def conflict_summary_endpoint(body: dict = Body(...)):
    """Aggregate conflict counts by strategy/editor/field (ADR-011)."""
    from services.conflict_resolution_service import ConflictResolutionService
    svc = ConflictResolutionService()
    try:
        return svc.summarize_conflicts(
            source_collection=body.get("source_collection"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/pause")
def schedule_pause_endpoint(body: dict = Body(...)):
    """Pause a schedule (orthogonal to activate/deactivate) (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.pause_schedule(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            actor=body.get("actor"),
            reason=body.get("reason"),
            resume_at=body.get("resume_at"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/resume")
def schedule_resume_endpoint(body: dict = Body(...)):
    """Resume a paused schedule (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.resume_schedule(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            actor=body.get("actor"),
            reason=body.get("reason"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/pause-state")
def schedule_pause_state_endpoint(body: dict = Body(...)):
    """Return current pause state for a schedule (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.get_pause_state(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/pause-list")
def schedule_pause_list_endpoint(body: dict = Body(...)):
    """List paused (or all) schedules (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.list_paused(
            schedule_kind=body.get("schedule_kind"),
            include_active=bool(body.get("include_active", False)),
            limit=body.get("limit", 100),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/pause-sweep")
def schedule_pause_sweep_endpoint(body: dict = Body(...)):
    """Auto-resume any paused schedules whose resume_at deadline has elapsed (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.sweep_auto_resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/pause-summary")
def schedule_pause_summary_endpoint(body: dict = Body(...)):
    """Aggregate pause-state counts across all schedules (ADR-014)."""
    from services.schedule_pause_service import SchedulePauseService
    svc = SchedulePauseService()
    try:
        return svc.summarize()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/policies")
def schedule_rate_limit_upsert_endpoint(body: dict = Body(...)):
    """Create or update a per-schedule or kind-default rate-limit policy (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return svc.upsert_policy(
            policy_id=body.get("policy_id"),
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            max_executions=body.get("max_executions"),
            window_seconds=body.get("window_seconds"),
            enabled=body.get("enabled", True),
            count_statuses=body.get("count_statuses"),
            severity=body.get("severity"),
            note=body.get("note"),
            created_by=body.get("created_by"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/policies/list")
def schedule_rate_limit_list_policies_endpoint(body: dict = Body(...)):
    """List rate-limit policies with optional filters (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return {"policies": svc.list_policies(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            enabled=body.get("enabled"),
        )}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/policies/delete")
def schedule_rate_limit_delete_policy_endpoint(body: dict = Body(...)):
    """Delete a rate-limit policy by id (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return svc.delete_policy(policy_id=body.get("policy_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/check")
def schedule_rate_limit_check_endpoint(body: dict = Body(...)):
    """Evaluate a schedule against its effective policy + history (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return svc.check(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            now=body.get("now"),
            count_statuses=body.get("count_statuses"),
            record_deny=body.get("record_deny", True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/bulk-check")
def schedule_rate_limit_bulk_check_endpoint(body: dict = Body(...)):
    """Evaluate multiple schedules in one call (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return svc.bulk_check(
            schedules=body.get("schedules") or [],
            now=body.get("now"),
            record_deny=body.get("record_deny", True),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/log")
def schedule_rate_limit_log_endpoint(body: dict = Body(...)):
    """List persisted deny-log entries with optional filters (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return {"entries": svc.list_deny_log(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            severity=body.get("severity"),
            since=body.get("since"),
            limit=body.get("limit", 100),
        )}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/evaluation/schedules/rate-limits/summary")
def schedule_rate_limit_summary_endpoint(body: dict = Body(...)):
    """Aggregate deny-log counts with optional filters (ADR-014)."""
    from services.schedule_rate_limit_service import ScheduleRateLimitService
    svc = ScheduleRateLimitService()
    try:
        return svc.summarize(
            schedule_kind=body.get("schedule_kind"),
            schedule_id=body.get("schedule_id"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tenant/api-keys/create")
def tenant_api_keys_create_endpoint(body: dict = Body(...)):
    """Mint a new per-tenant API key (ADR-013).

    Plaintext is returned **once** in the response and never persisted.
    """
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        return svc.create_key(
            tenant_id=body.get("tenant_id"),
            name=body.get("name"),
            created_by=body.get("created_by"),
            note=body.get("note"),
            prefix=body.get("prefix"),
            nbytes=body.get("nbytes"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tenant/api-keys/list")
def tenant_api_keys_list_endpoint(body: dict = Body(...)):
    """List API keys (hashed secret never surfaced) (ADR-013)."""
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        return svc.list_keys(
            tenant_id=body.get("tenant_id"),
            status=body.get("status"),
            since=body.get("since"),
            limit=body.get("limit", 50),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tenant/api-keys/get")
def tenant_api_keys_get_endpoint(body: dict = Body(...)):
    """Fetch a single API key record by id (ADR-013)."""
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        doc = svc.get_key(api_key_id=body.get("api_key_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if doc is None:
        raise HTTPException(status_code=404, detail="api key not found")
    return doc


@app.post("/tenant/api-keys/revoke")
def tenant_api_keys_revoke_endpoint(body: dict = Body(...)):
    """Revoke an API key (idempotent) (ADR-013)."""
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        return svc.revoke_key(
            api_key_id=body.get("api_key_id"),
            revoked_by=body.get("revoked_by"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tenant/api-keys/rotate")
def tenant_api_keys_rotate_endpoint(body: dict = Body(...)):
    """Rotate an API key: revoke existing and mint replacement (ADR-013).

    Plaintext of the new key is surfaced **once** in the response.
    """
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        return svc.rotate_key(
            api_key_id=body.get("api_key_id"),
            rotated_by=body.get("rotated_by"),
            note=body.get("note"),
            prefix=body.get("prefix"),
            nbytes=body.get("nbytes"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/tenant/api-keys/summary")
def tenant_api_keys_summary_endpoint(body: dict = Body(...)):
    """Aggregate counts across API keys (ADR-013)."""
    from services.api_key_service import ApiKeyService
    svc = ApiKeyService()
    try:
        return svc.summarize(
            tenant_id=body.get("tenant_id"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/mutations/mutate")
def simulation_mutations_mutate_endpoint(body: dict = Body(...)):
    """Apply controlled mutations to a single query (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.mutate_single(
            text=body.get("text"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            synonym_map=body.get("synonym_map"),
            fillers=body.get("fillers"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/mutations/batch")
def simulation_mutations_batch_endpoint(body: dict = Body(...)):
    """Apply controlled mutations to a batch of queries (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.mutate_batch(
            items=body.get("items"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            synonym_map=body.get("synonym_map"),
            fillers=body.get("fillers"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/mutations/save")
def simulation_mutations_save_endpoint(body: dict = Body(...)):
    """Save a named mutation set for later replay (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.save_mutation_set(
            name=body.get("name"),
            items=body.get("items"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            synonym_map=body.get("synonym_map"),
            fillers=body.get("fillers"),
            created_by=body.get("created_by"),
            note=body.get("note"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/mutations/list")
def simulation_mutations_list_endpoint(body: dict = Body(...)):
    """List saved mutation sets (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.list_mutation_sets(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
            limit=body.get("limit", 50),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/mutations/get")
def simulation_mutations_get_endpoint(body: dict = Body(...)):
    """Fetch a persisted mutation set by id (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        doc = svc.get_mutation_set(set_id=body.get("set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if doc is None:
        raise HTTPException(status_code=404, detail="mutation set not found")
    return doc


# @contract("v1", stages="BUILD")
@app.post("/simulation/mutations/delete")
def simulation_mutations_delete_endpoint(body: dict = Body(...)):
    """Delete a persisted mutation set (idempotent) (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.delete_mutation_set(set_id=body.get("set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")
@app.post("/simulation/mutations/summary")
def simulation_mutations_summary_endpoint(body: dict = Body(...)):
    """Aggregate counts across saved mutation sets (ADR-015)."""
    from services.simulation.mutation_service import MutationService
    svc = MutationService()
    try:
        return svc.summarize(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/bias-probes/generate")
def simulation_bias_probes_generate_endpoint(body: dict = Body(...)):
    """Generate demographic-swap variants for a single query (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.generate_single(
            text=body.get("text"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            swap_overrides=body.get("swap_overrides"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/bias-probes/batch")
def simulation_bias_probes_batch_endpoint(body: dict = Body(...)):
    """Generate demographic-swap variants for a batch of queries (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.generate_batch(
            items=body.get("items"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            swap_overrides=body.get("swap_overrides"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="VALIDATE")
@app.post("/simulation/bias-probes/score")
def simulation_bias_probes_score_endpoint(body: dict = Body(...)):
    """Score response divergence across source/variant pairs (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.score_responses(
            variants=body.get("variants"),
            responses=body.get("responses"),
            threshold=body.get("threshold"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/bias-probes/save")
def simulation_bias_probes_save_endpoint(body: dict = Body(...)):
    """Save a named bias probe set for later replay (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.save_probe_set(
            name=body.get("name"),
            items=body.get("items"),
            kinds=body.get("kinds"),
            seed=body.get("seed"),
            swap_overrides=body.get("swap_overrides"),
            note=body.get("note"),
            created_by=body.get("created_by"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/bias-probes/list")
def simulation_bias_probes_list_endpoint(body: dict = Body(...)):
    """List saved bias probe sets (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.list_probe_sets(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
            limit=body.get("limit", 50),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/bias-probes/get")
def simulation_bias_probes_get_endpoint(body: dict = Body(...)):
    """Fetch a persisted bias probe set by id (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        doc = svc.get_probe_set(probe_set_id=body.get("probe_set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if doc is None:
        raise HTTPException(status_code=404, detail="probe set not found")
    return doc


# @contract("v1", stages="BUILD")
@app.post("/simulation/bias-probes/delete")
def simulation_bias_probes_delete_endpoint(body: dict = Body(...)):
    """Delete a persisted bias probe set (idempotent) (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.delete_probe_set(probe_set_id=body.get("probe_set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")
@app.post("/simulation/bias-probes/summary")
def simulation_bias_probes_summary_endpoint(body: dict = Body(...)):
    """Aggregate counts across saved bias probe sets (ADR-015)."""
    from services.simulation.bias_probe_service import BiasProbeService
    svc = BiasProbeService()
    try:
        return svc.summarize(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Persona-based query generation (ADR-015, iter 75)
# ---------------------------------------------------------------------------

# @contract("v1", stages="stage-free")
@app.post("/simulation/personas/list")
def simulation_personas_list_endpoint(body: dict = Body(default={})):
    """Return the persona catalog for UI pickers (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    return {"personas": svc.list_personas()}


# @contract("v1", stages="BUILD")
@app.post("/simulation/personas/generate")
def simulation_personas_generate_endpoint(body: dict = Body(...)):
    """Rewrite a single query across one or more personas (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        return svc.generate_single(
            text=body.get("text"),
            persona_ids=body.get("persona_ids"),
            seed=body.get("seed"),
            persona_overrides=body.get("persona_overrides"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/personas/batch")
def simulation_personas_batch_endpoint(body: dict = Body(...)):
    """Rewrite many queries across personas in one call (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        return svc.generate_batch(
            items=body.get("items"),
            persona_ids=body.get("persona_ids"),
            seed=body.get("seed"),
            persona_overrides=body.get("persona_overrides"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")
@app.post("/simulation/personas/save")
def simulation_personas_save_endpoint(body: dict = Body(...)):
    """Persist a named persona query set for replay (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        return svc.save_query_set(
            name=body.get("name"),
            items=body.get("items"),
            persona_ids=body.get("persona_ids"),
            seed=body.get("seed"),
            persona_overrides=body.get("persona_overrides"),
            note=body.get("note"),
            created_by=body.get("created_by"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/personas/list-sets")
def simulation_personas_list_sets_endpoint(body: dict = Body(default={})):
    """List persisted persona query sets (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        rows = svc.list_query_sets(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
            limit=body.get("limit", 50),
        )
        return {"query_sets": rows, "count": len(rows)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")
@app.post("/simulation/personas/get")
def simulation_personas_get_endpoint(body: dict = Body(...)):
    """Fetch a single saved persona query set (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        doc = svc.get_query_set(query_set_id=body.get("query_set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if doc is None:
        raise HTTPException(status_code=404, detail="query_set not found")
    return doc


# @contract("v1", stages="BUILD")
@app.post("/simulation/personas/delete")
def simulation_personas_delete_endpoint(body: dict = Body(...)):
    """Delete a persona query set by id (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        return svc.delete_query_set(query_set_id=body.get("query_set_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")
@app.post("/simulation/personas/summary")
def simulation_personas_summary_endpoint(body: dict = Body(default={})):
    """Aggregate counts across saved persona query sets (ADR-015)."""
    from services.simulation.persona_service import PersonaQueryService
    svc = PersonaQueryService()
    try:
        return svc.summarize(
            name=body.get("name"),
            created_by=body.get("created_by"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/save")
def simulation_regression_baselines_save_endpoint(body: dict = Body(...)):
    """Persist a regression baseline snapshot (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        # iter-193 fix: service signature is `metric_baseline=`, not `metrics=`,
        # and doesn't accept default_tolerance/default_direction (those are
        # part of the threshold spec, not top-level kwargs). Accept either
        # body key from existing callers; surface as the right kwarg name.
        return svc.save_baseline(
            name=body.get("name"),
            metric_baseline=body.get("metric_baseline") or body.get("metrics"),
            thresholds=body.get("thresholds"),
            suite_id=body.get("suite_id"),
            source_evaluation_id=body.get("source_evaluation_id"),
            description=body.get("description"),
            created_by=body.get("created_by"),
            tags=body.get("tags"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/list")
def simulation_regression_baselines_list_endpoint(body: dict = Body(default={})):
    """List saved regression baselines with optional filters (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        return svc.list_baselines(
            name=body.get("name"),
            suite_id=body.get("suite_id"),
            source_evaluation_id=body.get("source_evaluation_id"),
            created_by=body.get("created_by"),
            tag=body.get("tag"),
            since=body.get("since"),
            limit=body.get("limit"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/get")
def simulation_regression_baselines_get_endpoint(body: dict = Body(...)):
    """Retrieve a single regression baseline by id (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        result = svc.get_baseline(baseline_id=body.get("baseline_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="baseline not found")
    return result


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/delete")
def simulation_regression_baselines_delete_endpoint(body: dict = Body(...)):
    """Delete a regression baseline by id (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        return svc.delete_baseline(baseline_id=body.get("baseline_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/names")
def simulation_regression_baselines_names_endpoint(body: dict = Body(default={})):
    """List distinct baseline names (for UI dropdowns) (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        return svc.list_baseline_names(suite_id=body.get("suite_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/compare")
def simulation_regression_baselines_compare_endpoint(body: dict = Body(...)):
    """Compare a current metric set against a stored baseline (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        result = svc.compare_to_baseline(
            baseline_id=body.get("baseline_id"),
            current_metrics=body.get("current_metrics") if body.get("current_metrics") is not None else body.get("current"),
            threshold_overrides=body.get("threshold_overrides"),
            default_tolerance=body.get("default_tolerance"),
            default_direction=body.get("default_direction"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="baseline not found")
    return result


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/compare-adhoc")
def simulation_regression_baselines_compare_adhoc_endpoint(body: dict = Body(...)):
    """Compare two metric dicts directly without persistence (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        baseline_metrics = body.get("baseline_metrics")
        if baseline_metrics is None:
            baseline_metrics = body.get("baseline")
        current_metrics = body.get("current_metrics")
        if current_metrics is None:
            current_metrics = body.get("current")
        return svc.compare_metrics(
            baseline_metrics=baseline_metrics,
            current_metrics=current_metrics,
            thresholds=body.get("thresholds"),
            default_tolerance=body.get("default_tolerance"),
            default_direction=body.get("default_direction"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 155 — see docs/automation-contract.md
@app.post("/simulation/regression-baselines/summary")
def simulation_regression_baselines_summary_endpoint(body: dict = Body(default={})):
    """Aggregate counts across saved baselines (ADR-015)."""
    from services.simulation.regression_baseline_service import RegressionBaselineService
    svc = RegressionBaselineService()
    try:
        return svc.summarize(
            name=body.get("name"),
            suite_id=body.get("suite_id"),
            created_by=body.get("created_by"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Automated regression comparison (ADR-015 iter 78)
# ---------------------------------------------------------------------------


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 89 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/watches/configure")
def simulation_regression_watches_configure_endpoint(body: dict = Body(...)):
    """Create or update a regression watch rule (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.configure_watch(
            name=body.get("name"),
            baseline_id=body.get("baseline_id"),
            suite_id=body.get("suite_id"),
            tags=body.get("tags"),
            default_tolerance=body.get("default_tolerance"),
            default_direction=body.get("default_direction"),
            threshold_overrides=body.get("threshold_overrides"),
            status=body.get("status"),
            description=body.get("description"),
            created_by=body.get("created_by"),
            watch_id=body.get("watch_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 89 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/watches/list")
def simulation_regression_watches_list_endpoint(body: dict = Body(default={})):
    """List regression watch rules with optional filters (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.list_watches(
            suite_id=body.get("suite_id"),
            status=body.get("status"),
            baseline_id=body.get("baseline_id"),
            tag=body.get("tag"),
            limit=body.get("limit"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 89 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/watches/delete")
def simulation_regression_watches_delete_endpoint(body: dict = Body(...)):
    """Delete a regression watch rule by id (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.delete_watch(watch_id=body.get("watch_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="VALIDATE,MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/run")
def simulation_regression_comparisons_run_endpoint(body: dict = Body(...)):
    """Run an automated regression check against a matching watch (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.run_comparison(
            current_metrics=body.get("current_metrics") if body.get("current_metrics") is not None else body.get("current"),
            watch_id=body.get("watch_id"),
            suite_id=body.get("suite_id"),
            tags=body.get("tags"),
            run_label=body.get("run_label"),
            threshold_overrides=body.get("threshold_overrides"),
            created_by=body.get("created_by"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 116 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/list")
def simulation_regression_comparisons_list_endpoint(body: dict = Body(default={})):
    """List persisted regression comparisons (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.list_comparisons(
            watch_id=body.get("watch_id"),
            baseline_id=body.get("baseline_id"),
            suite_id=body.get("suite_id"),
            overall_pass=body.get("overall_pass"),
            since=body.get("since"),
            limit=body.get("limit"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 154 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/get")
def simulation_regression_comparisons_get_endpoint(body: dict = Body(...)):
    """Retrieve a single persisted comparison by id (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        result = svc.get_comparison(comparison_id=body.get("comparison_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="comparison not found")
    return result


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 154 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/delete")
def simulation_regression_comparisons_delete_endpoint(body: dict = Body(...)):
    """Delete a persisted comparison by id (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.delete_comparison(comparison_id=body.get("comparison_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="VALIDATE,MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/simulation/regression-comparisons/summary")
def simulation_regression_comparisons_summary_endpoint(body: dict = Body(default={})):
    """Aggregate pass/fail counts across persisted comparisons (ADR-015)."""
    from services.simulation.automated_regression_service import AutomatedRegressionService
    svc = AutomatedRegressionService()
    try:
        return svc.summarize_comparisons(
            watch_id=body.get("watch_id"),
            baseline_id=body.get("baseline_id"),
            suite_id=body.get("suite_id"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 149 — ad-hoc diff computation utility (ADR-006)
@app.post("/evaluation/compare")
def evaluation_compare_endpoint(body: dict = Body(...)):
    """Live side-by-side diff of two evaluation runs (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        return svc.compare(
            baseline=body.get("baseline"),
            candidate=body.get("candidate"),
            threshold=body.get("threshold"),
            match_key=body.get("match_key", "qa_id"),
            lower_is_better=body.get("lower_is_better"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 149 — saved-comparison authoring write (ADR-006)
@app.post("/evaluation/compare/save")
def evaluation_compare_save_endpoint(body: dict = Body(...)):
    """Compute and persist a comparison for later retrieval (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        return svc.compare_and_save(
            baseline=body.get("baseline"),
            candidate=body.get("candidate"),
            threshold=body.get("threshold"),
            match_key=body.get("match_key", "qa_id"),
            lower_is_better=body.get("lower_is_better"),
            note=body.get("note"),
            created_by=body.get("created_by"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 149 — saved-comparison catalog read (ADR-006)
@app.post("/evaluation/compare/list")
def evaluation_compare_list_endpoint(body: dict = Body(...)):
    """List saved comparisons with optional filters (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        return svc.list_comparisons(
            baseline_evaluation_id=body.get("baseline_evaluation_id"),
            candidate_evaluation_id=body.get("candidate_evaluation_id"),
            created_by=body.get("created_by"),
            since=body.get("since"),
            limit=body.get("limit", 50),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 149 — saved-comparison single-record read (ADR-006)
@app.post("/evaluation/compare/get")
def evaluation_compare_get_endpoint(body: dict = Body(...)):
    """Fetch a single persisted comparison by id (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        doc = svc.get_comparison(comparison_id=body.get("comparison_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if doc is None:
        raise HTTPException(status_code=404, detail="comparison not found")
    return doc


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 149 — saved-comparison authoring teardown (ADR-006)
@app.post("/evaluation/compare/delete")
def evaluation_compare_delete_endpoint(body: dict = Body(...)):
    """Delete a persisted comparison (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        return svc.delete_comparison(comparison_id=body.get("comparison_id"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 149 — saved-comparison aggregate rollup (ADR-006)
@app.post("/evaluation/compare/summary")
def evaluation_compare_summary_endpoint(body: dict = Body(...)):
    """Aggregate counts across saved comparisons (ADR-006)."""
    from services.evaluation_comparison_service import EvaluationComparisonService
    svc = EvaluationComparisonService()
    try:
        return svc.summarize(
            baseline_evaluation_id=body.get("baseline_evaluation_id"),
            candidate_evaluation_id=body.get("candidate_evaluation_id"),
            since=body.get("since"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/on-change")
def review_notifications_on_change_endpoint(body: dict = Body(...)):
    """Record events from an assignment state transition (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return svc.on_assignment_change(
            before=body.get("before"),
            after=body.get("after"),
            channels=body.get("channels"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/custom")
def review_notifications_custom_endpoint(body: dict = Body(...)):
    """Record an arbitrary review notification event (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return svc.record_custom_event(
            assignment_id=body.get("assignment_id"),
            event_type=body.get("event_type"),
            recipient=body.get("recipient"),
            message=body.get("message"),
            priority=body.get("priority"),
            channels=body.get("channels"),
            metadata=body.get("metadata"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/overdue-check")
def review_notifications_overdue_check_endpoint(body: dict = Body(...)):
    """Sweep review assignments for overdue events (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return svc.check_overdue(
            now=body.get("now"),
            cooldown_hours=body.get("cooldown_hours", 24.0),
            channels=body.get("channels"),
            assignee=body.get("assignee"),
            question_set_id=body.get("question_set_id"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/mark-delivered")
def review_notifications_mark_delivered_endpoint(body: dict = Body(...)):
    """Flag a notification event as delivered by a downstream dispatcher (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return svc.mark_delivered(
            event_id=body.get("event_id"),
            now=body.get("now"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/list")
def review_notifications_list_endpoint(body: dict = Body(...)):
    """List review notification events with optional filters (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return {"events": svc.list_events(
            assignment_id=body.get("assignment_id"),
            recipient=body.get("recipient"),
            event_type=body.get("event_type"),
            delivered=body.get("delivered"),
            since=body.get("since"),
            limit=body.get("limit", 100),
        )}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/notifications/summary")
def review_notifications_summary_endpoint(body: dict = Body(...)):
    """Aggregate notification event counts with optional filters (ADR-011)."""
    from services.review_notification_service import ReviewNotificationService
    svc = ReviewNotificationService()
    try:
        return svc.summarize(
            assignment_id=body.get("assignment_id"),
            recipient=body.get("recipient"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/diff")
def knowledge_graph_diff_endpoint(body: dict = Body(...)):
    """Diff two NetworkX node_link_data payloads, or two topics across question sets (ADR-008)."""
    from services.graph_diff_service import GraphDiffService
    graph_a = body.get("graph_a")
    graph_b = body.get("graph_b")
    node_attrs = body.get("node_attrs")
    edge_attrs = body.get("edge_attrs")
    sample_size = body.get("sample_size", 20)
    svc = GraphDiffService()
    if graph_a is not None or graph_b is not None:
        return svc.diff_payloads(
            graph_a,
            graph_b,
            node_attrs=node_attrs,
            edge_attrs=edge_attrs,
            sample_size=sample_size,
        )
    qs_a = body.get("question_set_id_a")
    qs_b = body.get("question_set_id_b")
    topic_name = body.get("topic_name")
    try:
        return svc.diff_topic_between_sets(
            question_set_id_a=qs_a,
            question_set_id_b=qs_b,
            topic_name=topic_name,
            node_attrs=node_attrs,
            edge_attrs=edge_attrs,
            sample_size=sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (ADR-009 topic-set overlap analysis; future VALIDATE when UI ships)
@app.post("/topics/similarity")
def topic_similarity_endpoint(body: dict = Body(...)):
    """Detect overlapping/duplicate topics between two question sets (ADR-009)."""
    from services.topic_similarity_service import TopicSimilarityService
    topics_a = body.get("topics_a")
    topics_b = body.get("topics_b")
    token_threshold = body.get("token_overlap_threshold", 0.5)
    sample_size = body.get("sample_size", 20)
    svc = TopicSimilarityService()
    if topics_a is not None or topics_b is not None:
        return svc.similarity_between_payloads(
            topics_a,
            topics_b,
            token_overlap_threshold=token_threshold,
            sample_size=sample_size,
        )
    qs_a = body.get("question_set_id_a")
    qs_b = body.get("question_set_id_b")
    user_name = body.get("user_name")
    try:
        return svc.similarity_between_sets(
            question_set_id_a=qs_a,
            question_set_id_b=qs_b,
            user_name=user_name,
            token_overlap_threshold=token_threshold,
            sample_size=sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (ADR-009 topic-coverage-gap analysis; future MONITOR when UI ships)
@app.post("/topics/coverage-gaps")
def topic_coverage_gaps_endpoint(body: dict = Body(...)):
    """Analyse topic coverage gaps for a question set (ADR-009).

    Accepts either an inline ``topics`` payload (list/dict) or a
    ``question_set_id`` (+ optional ``user_name``) to load from
    ``generated_qna``. Returns sparse/dominant/missing-expected/
    unexpected breakdowns plus Gini/entropy/coverage-ratio
    distribution metrics.
    """
    from services.topic_coverage_service import TopicCoverageService
    topics = body.get("topics")
    min_qa_threshold = body.get("min_qa_threshold", 5)
    dominant_top_n = body.get("dominant_top_n", 5)
    expected_topics = body.get("expected_topics")
    sample_size = body.get("sample_size", 20)
    svc = TopicCoverageService()
    if topics is not None:
        return svc.analyze_coverage_payload(
            topics,
            min_qa_threshold=min_qa_threshold,
            dominant_top_n=dominant_top_n,
            expected_topics=expected_topics,
            sample_size=sample_size,
        )
    question_set_id = body.get("question_set_id")
    user_name = body.get("user_name")
    try:
        return svc.analyze_coverage_for_set(
            question_set_id=question_set_id,
            user_name=user_name,
            min_qa_threshold=min_qa_threshold,
            dominant_top_n=dominant_top_n,
            expected_topics=expected_topics,
            sample_size=sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 154 — see docs/automation-contract.md
@app.post("/simulation/significance-test")
def significance_test_endpoint(body: dict = Body(...)):
    """Run a two-sample statistical significance test (ADR-015).

    Accepts either inline ``samples_a`` / ``samples_b`` arrays or a
    ``run_id_a`` + ``run_id_b`` + ``metric`` tuple to load scores from
    the ``evaluation_results`` collection. Supports Welch's t-test
    (default), Mann-Whitney U, and two-proportion z. Optional bootstrap
    CI of the mean-difference.
    """
    from services.significance_test_service import SignificanceTestService
    samples_a = body.get("samples_a")
    samples_b = body.get("samples_b")
    test_type = body.get("test_type", "auto")
    alpha = body.get("alpha", 0.05)
    sample_mode = body.get("sample_mode", "continuous")
    bootstrap_iterations = body.get("bootstrap_iterations", 0)
    bootstrap_seed = body.get("bootstrap_seed", 42)
    svc = SignificanceTestService()
    if samples_a is not None or samples_b is not None:
        return svc.run_test_payload(
            samples_a, samples_b,
            test_type=test_type,
            alpha=alpha,
            sample_mode=sample_mode,
            bootstrap_iterations=bootstrap_iterations,
            bootstrap_seed=bootstrap_seed,
        )
    run_id_a = body.get("run_id_a")
    run_id_b = body.get("run_id_b")
    metric = body.get("metric")
    try:
        return svc.compare_runs(
            run_id_a=run_id_a,
            run_id_b=run_id_b,
            metric=metric,
            test_type=test_type,
            alpha=alpha,
            sample_mode=sample_mode,
            bootstrap_iterations=bootstrap_iterations,
            bootstrap_seed=bootstrap_seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/agreement")
def annotator_agreement_endpoint(body: dict = Body(...)):
    """Compute inter-annotator agreement (IAA) metrics (ADR-011).

    Accepts either an inline ``reviews`` list of
    ``{item_id, annotator, label}`` dicts or a ``question_set_id``
    (+ optional ``topic_name``) to load from the ``reviews``
    collection. Returns percent-agreement, pairwise Cohen's κ, Fleiss's
    κ, marginal label distribution, and a bounded sample of
    disagreement items.
    """
    from services.annotator_agreement_service import AnnotatorAgreementService
    reviews = body.get("reviews")
    sample_size = body.get("sample_size", 20)
    svc = AnnotatorAgreementService()
    if reviews is not None:
        return svc.analyze_reviews_payload(reviews, sample_size=sample_size)
    question_set_id = body.get("question_set_id")
    topic_name = body.get("topic_name")
    try:
        return svc.analyze_reviews_for_set(
            question_set_id=question_set_id,
            topic_name=topic_name,
            sample_size=sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/reviews/workflow")
def review_workflow_endpoint(body: dict = Body(...)):
    """Approval/rejection workflow + audit trail (ADR-011).

    Dispatches on the ``op`` field:

    - ``apply``       — ``qa_id`` + ``action`` (+ ``reviewer``, ``note``)
    - ``bulk_apply``  — ``qa_ids`` (list) + ``action`` (+ ``reviewer``, ``note``)
    - ``progress``    — ``question_set_id`` (+ optional ``user_name``)
    - ``audit``       — ``qa_id``

    Valid actions: ``approve``, ``reject``, ``request_revision``,
    ``start_review``, ``reset``. Invalid state transitions return
    ``applied=False`` with ``skipped_reason=invalid_transition``
    rather than raising, so bulk callers can inspect per-row results.
    ``ValueError`` from malformed input → HTTP 400.
    """
    from services.review_workflow_service import ReviewWorkflowService
    op = body.get("op")
    svc = ReviewWorkflowService()
    try:
        if op == "apply":
            return svc.apply_action(
                qa_id=body.get("qa_id"),
                action=body.get("action"),
                reviewer=body.get("reviewer"),
                note=body.get("note"),
            )
        if op == "bulk_apply":
            return svc.bulk_apply(
                qa_ids=body.get("qa_ids"),
                action=body.get("action"),
                reviewer=body.get("reviewer"),
                note=body.get("note"),
            )
        if op == "progress":
            return svc.get_progress_for_set(
                question_set_id=body.get("question_set_id"),
                user_name=body.get("user_name"),
            )
        if op == "audit":
            return svc.get_audit_trail(qa_id=body.get("qa_id"))
        raise HTTPException(
            status_code=400,
            detail="op must be one of: apply, bulk_apply, progress, audit",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/export")
def knowledge_graph_export_endpoint(body: dict = Body(...)):
    """Export a knowledge graph to a portable format (ADR-008).

    Accepts either an inline ``graph`` (NetworkX node_link_data) or a
    ``question_set_id`` + ``topic_name`` (+ optional ``user_name``)
    lookup. ``format`` is required and must be one of: ``graphml``,
    ``dot``, ``cytoscape_json``, ``csv_pair``, ``node_link_json``.
    Returns ``{format, content, content_type, filename, node_count,
    edge_count, skipped_reason}``; ``content`` is a string for
    graphml/dot and a dict for JSON-family formats.
    """
    from services.graph_export_service import GraphExportService
    fmt = body.get("format")
    graph = body.get("graph")
    svc = GraphExportService()
    if graph is not None:
        return svc.export_payload(graph, fmt)
    try:
        return svc.export_for_topic(
            question_set_id=body.get("question_set_id"),
            topic_name=body.get("topic_name"),
            fmt=fmt,
            user_name=body.get("user_name"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/import")
def knowledge_graph_import_endpoint(body: dict = Body(...)):
    """Parse a portable graph payload back to node_link_data (ADR-008).

    ``format`` must be one of ``graphml``, ``cytoscape_json``, or
    ``node_link_json``. ``content`` is a string for graphml and a
    dict for the JSON formats. Malformed content → HTTP 400.
    """
    from services.graph_export_service import GraphExportService
    fmt = body.get("format")
    content = body.get("content")
    svc = GraphExportService()
    try:
        return svc.import_payload(content, fmt)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/merge")
def knowledge_graph_merge_endpoint(body: dict = Body(...)):
    """Merge N per-topic knowledge graphs into a single global graph (ADR-008).

    Accepts either an inline ``graphs`` list (each entry a NetworkX
    ``node_link_data`` dict) or a ``question_set_id`` (+ optional
    ``user_name`` and ``topic_names``) to load ``networkx_json`` rows
    from ``generated_qna`` and merge them server-side. Optional flags:
    ``normalize_ids`` (default true) folds case/whitespace before
    deduplicating nodes; ``directed`` forces the output directedness.
    """
    from services.graph_merge_service import GraphMergeService
    svc = GraphMergeService()
    graphs = body.get("graphs")
    kwargs: dict = {}
    if "normalize_ids" in body:
        kwargs["normalize_ids"] = bool(body["normalize_ids"])
    if "directed" in body:
        kwargs["directed"] = bool(body["directed"]) if body["directed"] is not None else None
    if graphs is not None:
        return svc.merge_payloads(graphs, **kwargs)
    try:
        return svc.merge_for_set(
            question_set_id=body.get("question_set_id"),
            user_name=body.get("user_name"),
            topic_names=body.get("topic_names"),
            **kwargs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/apply-delta")
def knowledge_graph_apply_delta_endpoint(body: dict = Body(...)):
    """Apply an incremental delta to a knowledge graph (ADR-008).

    Accepts either an inline ``base_graph`` + ``delta`` pair, or a
    ``question_set_id`` + ``topic_name`` (+ optional ``user_name``) to
    load the stored ``networkx_json`` row from ``generated_qna`` and
    apply ``delta`` against it. The delta shape is
    ``{add_nodes, add_edges, remove_node_ids, remove_edge_keys,
    new_chunks}``. When loading from storage, ``persist`` (default
    true) writes the updated graph back via ``update_one``. Optional
    flags: ``normalize_ids`` (default true) folds id casing before
    matching; ``overwrite_scalars`` (default false) lets delta-node
    scalars replace existing values instead of first-write-wins.
    """
    from services.graph_update_service import GraphUpdateService
    svc = GraphUpdateService()
    kwargs: dict = {}
    if "normalize_ids" in body:
        kwargs["normalize_ids"] = bool(body["normalize_ids"])
    if "overwrite_scalars" in body:
        kwargs["overwrite_scalars"] = bool(body["overwrite_scalars"])
    base_graph = body.get("base_graph")
    delta = body.get("delta")
    if base_graph is not None:
        return svc.apply_delta_payload(base_graph, delta, **kwargs)
    try:
        return svc.apply_delta_to_topic(
            question_set_id=body.get("question_set_id"),
            topic_name=body.get("topic_name"),
            delta=delta,
            user_name=body.get("user_name"),
            persist=bool(body.get("persist", True)),
            **kwargs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/knowledge-graph/coverage-gaps")
def knowledge_graph_coverage_gaps_endpoint(body: dict = Body(...)):
    """Analyse graph-based coverage gaps for a topic's knowledge graph (ADR-016).

    Accepts either an inline ``graph`` payload (NetworkX node_link_data
    dict) or a ``question_set_id`` + ``topic_name`` (+ optional
    ``user_name``) to load ``networkx_json`` from ``generated_qna``.
    Returns isolated/low-connectivity/leaf/root node buckets, orphan
    edges, and degree-distribution metrics (Gini, density,
    coverage_ratio).
    """
    from services.graph_coverage_service import GraphCoverageService
    graph = body.get("graph")
    min_degree_threshold = body.get("min_degree_threshold", 1)
    sample_size = body.get("sample_size", 20)
    svc = GraphCoverageService()
    if graph is not None:
        return svc.analyze_coverage_payload(
            graph,
            min_degree_threshold=min_degree_threshold,
            sample_size=sample_size,
        )
    question_set_id = body.get("question_set_id")
    topic_name = body.get("topic_name")
    user_name = body.get("user_name")
    try:
        return svc.analyze_coverage_for_topic(
            question_set_id=question_set_id,
            topic_name=topic_name,
            user_name=user_name,
            min_degree_threshold=min_degree_threshold,
            sample_size=sample_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def trigger_evaluation_job(user_id,params):
    """Run evaluation locally (called by scheduler)."""
    print(f"Triggering evaluation for {user_id}")
    try:
        result = _eval_service.run_evaluation(params)
        print(f"Evaluation completed for {user_id}: {result.get('result_state')}")
        # Run post-evaluation monitoring checks (drift + policy violations)
        try:
            db = get_db()
            monitoring_svc = MonitoringService(db)
            eval_name = params.get("evaluation_name", "")
            if eval_name:
                check_result = monitoring_svc.run_post_evaluation_checks(eval_name, user_id=user_id)
                print(f"Post-evaluation monitoring: {check_result}")
        except Exception as mon_err:
            print(f"Monitoring check error (non-fatal): {mon_err}")
    except Exception as e:
        print(f"Evaluation failed for {user_id}: {e}")

def trigger_suite_job(user_id,params):
    """Run suite locally (called by scheduler)."""
    print(f"Triggering suite for {user_id}")
    try:
        result = _suite_service.run_suite(params['_id'])
        print(f"Suite completed for {user_id}: {result.get('result_state')}")
    except Exception as e:
        print(f"Suite failed for {user_id}: {e}")


def trigger_redteam_scan_job(user_id, params):
    """Run a scheduled red-team scan (ADR-022 Phase 3).

    Loads the persisted schedule via `get_schedule_raw` (raw = bearer token
    intact) so the scan can authenticate, then dispatches
    `RedTeamService.run_scheduled_scan`. The service writes `last_run_at` /
    `last_scan_id` / `last_error` back to the schedule doc so the UI sees
    the most recent result without a scan-corpus query. Errors are caught
    at this layer so an individual schedule failure does not wedge the
    APScheduler thread for the rest of the schedules.
    """
    from services.red_team_service import RedTeamService, LLMJudgeClassifier
    print(f"Triggering red-team scan for {user_id}")
    try:
        schedule_id = params["schedule_id"]
        # Build the service fresh per run so a stale in-process instance
        # doesn't leak classifier/alert state across schedules.
        alert_svc = AlertService(MongoDB()) if params.get("alert_threshold") else None
        classifier_obj = None
        if params.get("classifier_mode") == "llm":
            try:
                from openai import OpenAI
                from core.config import (
                    api_base_serving_endpoint,
                    api_key,
                    antropic_llm,
                )
                llm_client = OpenAI(
                    api_key=api_key,
                    base_url=api_base_serving_endpoint.rstrip("/"),
                )
                classifier_obj = LLMJudgeClassifier(llm_client, model=antropic_llm)
            except Exception as llm_err:
                print(f"LLM-judge classifier unavailable: {llm_err}")
                # Fall back to the heuristic rather than silently skipping
                # the scan — stale/regex coverage is better than no coverage.
                classifier_obj = None

        svc = RedTeamService(classifier=classifier_obj)
        raw = svc.get_schedule_raw(schedule_id)
        if raw is None:
            print(f"Schedule {schedule_id} no longer exists — removing job")
            try:
                scheduler.remove_job(schedule_id)
            except Exception:
                pass
            return
        scan = svc.run_scheduled_scan(raw, alert_service=alert_svc)
        print(
            f"Red-team scan completed for {user_id}: "
            f"severity={scan['summary']['overall_severity']} "
            f"vulnerable={scan['summary']['vulnerable_count']}/"
            f"{scan['summary']['total_prompts']}"
        )
    except Exception as e:
        # `last_error` is already persisted by run_scheduled_scan before
        # the re-raise — this log entry is for the platform-ops audience.
        print(f"Red-team scan failed for {user_id}: {e}")


_WEEKDAY_POSITION_TOKENS = {"1st", "2nd", "3rd", "4th", "last"}
_WEEKDAY_ABBRS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}


def _decode_cron_day_field(day_field: str) -> str:
    """Decode the frontend's "<ordinal>-<weekday>" shorthand (e.g. "2nd-fri")
    into APScheduler's native "<ordinal> <weekday>" day-field syntax (e.g.
    "2nd fri"), which fires on exactly the Nth occurrence of that weekday
    in the month. The hyphenated form is used in storage so the overall
    6-field cron string still splits cleanly on whitespace."""
    prefix, sep, suffix = day_field.partition("-")
    if sep and prefix.lower() in _WEEKDAY_POSITION_TOKENS and suffix.lower() in _WEEKDAY_ABBRS:
        return f"{prefix} {suffix}"
    return day_field


def _cron_trigger_from_schedule_doc(doc) -> Optional[CronTrigger]:
    cron_expr = doc.get("schedule") or ""
    cron = cron_expr.strip().split()
    if len(cron) != 6:
        return None
    kwargs = dict(
        second=cron[0], minute=cron[1], hour=cron[2],
        day=_decode_cron_day_field(cron[3]), month=cron[4], day_of_week=cron[5],
        timezone=pytz.timezone(doc.get("timezone", _TZ_ASIA_KOLKATA)),
    )
    if doc.get("start_date"):
        kwargs["start_date"] = doc["start_date"]
    if doc.get("end_date"):
        kwargs["end_date"] = doc["end_date"]
    return CronTrigger(**kwargs)


def _add_scheduler_job(job_fn, trigger, user_id, params, job_id, label: str):
    scheduler.add_job(
        job_fn,
        trigger=trigger,
        args=[user_id, params],
        id=job_id,
        replace_existing=True,
        misfire_grace_time=60,
    )
    print(label)


def schedule_user_job(input_type,doc):
    if not doc.get("schedule"):
        # No schedule configured (e.g. "does not repeat") — nothing to
        # register, and not an error worth logging.
        return
    trigger = _cron_trigger_from_schedule_doc(doc)
    if trigger is None:
        cron_expr = doc.get("schedule", "")
        if input_type == "redteam_scan":
            schedule_id = doc.get("schedule_id") or str(doc.get("_id", ""))
            print(f"❌ Invalid cron format for redteam schedule {schedule_id}: {cron_expr}")
        else:
            print(f"❌ Invalid cron format for user {doc.get('user_name', '')}: {cron_expr}")
        return

    if input_type == 'evaluation':
        user_id = doc["user_name"]
        params = {
            "_id": str(doc['_id']),
            "connection": doc.get('connection') or doc.get('target_system', ''),
            "evaluation_name": doc['evaluation_name'],
            "user_name": doc['user_name'],
            "metrics_type": '',
            "question_set_id": doc['question_set_id'],
            "creation_date": doc['creation_date'].isoformat(),
        }
        _add_scheduler_job(
            trigger_evaluation_job, trigger, user_id, params, str(doc["_id"]),
            f"Scheduled job for user {user_id}",
        )
    elif input_type == "suite":
        user_id = doc["user_name"]
        params = {"_id": str(doc['_id']), "suite_name": doc['suite_name']}
        _add_scheduler_job(
            trigger_suite_job, trigger, user_id, params, str(doc["_id"]),
            f"Scheduled job for user {user_id}",
        )
    elif input_type == "redteam_scan":
        user_id = doc.get("user_name", "")
        schedule_id = doc.get("schedule_id") or str(doc.get("_id", ""))
        params = {
            "schedule_id": schedule_id,
            "alert_threshold": doc.get("alert_threshold"),
            "classifier_mode": doc.get("classifier_mode") or "heuristic",
        }
        _add_scheduler_job(
            trigger_redteam_scan_job, trigger, user_id, params, schedule_id,
            f"Scheduled redteam scan {schedule_id} for user {user_id}",
        )


def _find_legacy_doc_by_id(collection, legacy_id):
    try:
        from bson import ObjectId
        return collection.find_one({"_id": ObjectId(legacy_id)})
    except Exception:
        return collection.find_one({"_id": legacy_id})


def _register_scheduled_doc(doc, job_type: str, job_id: str, active_job_ids: set, display_id=None):
    active_job_ids.add(job_id)
    print(f"{job_type} -->", display_id if display_id is not None else doc.get("_id", job_id), doc.get("user_name"))
    schedule_user_job(job_type, doc)


def _find_redteam_schedule_doc(redteam_schedules_collection, legacy_id):
    return (
        redteam_schedules_collection.find_one({"schedule_id": legacy_id})
        or redteam_schedules_collection.find_one({"_id": legacy_id})
    )


def _activate_doc_schedule(doc, job_type: str, job_id_fn, active_job_ids: set, display_id_fn=None, unified=None, doc_type=None):
    if not doc:
        return
    job_id = job_id_fn(doc)
    if not doc.get("is_schedule_active") or not doc.get("schedule"):
        # The legacy doc was disabled/cleared after the unified mirror
        # was written (e.g. user picked "does not repeat") — heal the
        # stale mirror instead of re-registering a job for it.
        if unified is not None and doc_type:
            unified.deactivate(schedule_id=job_id, doc_type=doc_type)
        return
    display_id = display_id_fn(doc) if display_id_fn else None
    _register_scheduled_doc(doc, job_type, job_id, active_job_ids, display_id=display_id)


def _activate_unified_schedule(
    sched, evaluation_collection, suite_collection, redteam_schedules_collection, active_job_ids, unified=None,
):
    legacy_id = sched.get("doc_id")
    activators = {
        "eval": lambda: _activate_doc_schedule(
            _find_legacy_doc_by_id(evaluation_collection, legacy_id),
            "evaluation", lambda d: str(d["_id"]), active_job_ids,
            unified=unified, doc_type="eval",
        ),
        "suite": lambda: _activate_doc_schedule(
            _find_legacy_doc_by_id(suite_collection, legacy_id),
            "suite", lambda d: str(d["_id"]), active_job_ids,
            unified=unified, doc_type="suite",
        ),
        "redteam": lambda: _activate_doc_schedule(
            _find_redteam_schedule_doc(redteam_schedules_collection, legacy_id),
            "redteam_scan",
            lambda d: d.get("schedule_id") or str(d["_id"]),
            active_job_ids,
            display_id_fn=lambda d: d.get("schedule_id") or str(d["_id"]),
        ),
    }
    activator = activators.get(sched.get("doc_type"))
    if activator:
        activator()


def _activate_legacy_active_schedules(db, active_job_ids):
    evaluation_collection = db.get_collection(config.evaluation_collection)
    suite_collection = db.get_collection(config.suite_collection)
    from services.red_team_service import REDTEAM_SCHEDULES_COLLECTION
    redteam_schedules_collection = db.get_collection(REDTEAM_SCHEDULES_COLLECTION)

    for doc in evaluation_collection.find({"is_schedule_active": True}):
        jid = str(doc["_id"])
        active_job_ids.add(jid)
        print("evaluation -->", doc["_id"], doc.get("user_name"))
        schedule_user_job("evaluation", doc)
    for doc in suite_collection.find({"is_schedule_active": True}):
        jid = str(doc["_id"])
        active_job_ids.add(jid)
        print("suite -->", doc["_id"], doc.get("user_name"))
        schedule_user_job("suite", doc)
    for doc in redteam_schedules_collection.find({"is_schedule_active": True}):
        jid = doc.get("schedule_id") or str(doc["_id"])
        active_job_ids.add(jid)
        print("redteam_scan -->", jid, doc.get("user_name"))
        schedule_user_job("redteam_scan", doc)


def _sync_scheduler_jobs(active_job_ids):
    for job in scheduler.get_jobs():
        if job.id not in active_job_ids:
            print(f"🗑️ Removing inactive job: {job.id}")
            scheduler.remove_job(job.id)
    for job in scheduler.get_jobs():
        print(f"🕒 Scheduled job: {job.id} | next run: {job.next_run_time}")


def refresh_schedules_loop():
    """Single-source-of-truth refresh loop (iter-192).

    Reads active schedules from the unified `schedules` collection
    (mirror of the legacy 3 stores via UnifiedScheduleService). Falls
    back to the legacy per-store queries if the unified collection is
    empty — keeps existing deployments working until migrate_existing
    has been run.
    """
    from services.unified_schedule_service import UnifiedScheduleService
    while True:
        try:
            print("🔁 FastAPI startup: loading active schedules")
            db = get_db()

            unified = UnifiedScheduleService(db)
            # Idempotent migrate-on-each-loop keeps the unified store
            # in sync with the 3 legacy collections in case anything
            # was written to them by a path that bypassed the mirror.
            try:
                unified.migrate_existing()
            except Exception as me:
                print(f"⚠️  unified migrate skipped: {me}")
            unified_active = unified.list_active()

            active_job_ids = set()
            if unified_active:
                evaluation_collection = db.get_collection(config.evaluation_collection)
                suite_collection = db.get_collection(config.suite_collection)
                from services.red_team_service import REDTEAM_SCHEDULES_COLLECTION
                redteam_schedules_collection = db.get_collection(REDTEAM_SCHEDULES_COLLECTION)
                for sched in unified_active:
                    _activate_unified_schedule(
                        sched,
                        evaluation_collection,
                        suite_collection,
                        redteam_schedules_collection,
                        active_job_ids,
                        unified=unified,
                    )
            else:
                _activate_legacy_active_schedules(db, active_job_ids)

            _sync_scheduler_jobs(active_job_ids)

        except Exception as e:
            print("❌ Error in scheduler refresh loop:", e)

        time.sleep(60)


def get_token():
    def refresh_token():
        from requests.auth import HTTPBasicAuth
        TOKEN_URL = f"{DATABRICKS_INSTANCE}/oidc/v1/token"
        CLIENT_ID = os.getenv("DATABRICKS_CLIENT_ID")
        CLIENT_SECRET = os.getenv("DATABRICKS_CLIENT_SECRET")
        response = requests.post(
            url=TOKEN_URL,
            auth=HTTPBasicAuth(CLIENT_ID, CLIENT_SECRET),
            data={'grant_type': 'client_credentials', 'scope': 'all-apis'}
        )
        response.raise_for_status()
        token_data = response.json()
        app.state.token = token_data['access_token']
        app.state.token_expiry = int(time.time()) + token_data['expires_in'] - 60  # Refresh 1 minute before expiry

    if not app.state.token or int(time.time()) >= app.state.token_expiry:
        refresh_token()

    return app.state.token


# ---------------------------------------------------------------------------
# Coverage Check endpoints (ADR-005 / Patent FIG 6, Claims 6-10)
# ---------------------------------------------------------------------------

class CoverageCalculateRequest(BaseModel):
    question_set_id: str
    corpus_chunks: List[str]
    metric: str = "cosine"

class CoverageAnalyzeRequest(BaseModel):
    collection_id: Optional[str] = None
    metric: str = "cosine"

class CoverageThresholdRequest(BaseModel):
    threshold: float = 0.7
    metric: str = "cosine"

@app.post("/coverage/calculate")
def coverage_calculate(request: Request, body: CoverageCalculateRequest, db: MongoDB = Depends(get_db)):
    """Calculate Q/A coverage against supplied corpus chunks."""
    try:
        svc = CoverageService(db=db, token_provider=get_token)
        result = svc.calculate_coverage(
            question_set_id=body.question_set_id,
            corpus_chunks=body.corpus_chunks,
            metric=body.metric,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/coverage/analyze/{question_set_id}")
def coverage_analyze(
    question_set_id: str,
    body: Optional[CoverageAnalyzeRequest] = Body(None),
    db: MongoDB = Depends(get_db),
):
    """Compute embedding-based coverage for a question set and persist results."""
    try:
        svc = CoverageService(db=db, token_provider=get_token)
        opts = body or CoverageAnalyzeRequest()
        return svc.analyze_question_set(
            question_set_id=question_set_id,
            collection_id=opts.collection_id,
            metric=opts.metric,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except requests.exceptions.HTTPError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Databricks embedding request failed: {e}",
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 128
@app.get("/coverage/report/{question_set_id}")
def coverage_report(question_set_id: str, db: MongoDB = Depends(get_db)):
    """Return the full persisted coverage report for a question set."""
    svc = CoverageService(db=db, token_provider=get_token)
    report = svc.generate_coverage_report(question_set_id)
    if "error" in report:
        raise HTTPException(status_code=404, detail=report["error"])
    return report

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 128
@app.get("/coverage/heatmap/{question_set_id}")
def coverage_heatmap(
    question_set_id: str,
    metric: Optional[str] = None,
    db: MongoDB = Depends(get_db),
):
    """Return per-chunk coverage data formatted for heatmap visualisation."""
    svc = CoverageService(db=db, token_provider=get_token)
    result = svc.get_coverage_heatmap(question_set_id, metric=metric)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 128
@app.post("/coverage/configure_threshold")
def coverage_configure_threshold(
    request: Request,
    body: CoverageThresholdRequest,
    db: MongoDB = Depends(get_db),
):
    """Store a user-specific coverage threshold + metric configuration."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = CoverageService(db=db, token_provider=get_token)
    try:
        return svc.save_threshold_config(
            user_id=user_id,
            threshold=body.threshold,
            metric=getattr(body, "metric", None) or "cosine",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 128
@app.get("/coverage/threshold_config")
def coverage_threshold_config(
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Return persisted per-user coverage threshold + metric config (defaults if unset)."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = CoverageService(db=db, token_provider=get_token)
    return svc.get_threshold_config(user_id=user_id)

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 128
@app.get("/coverage/gaps/{question_set_id}")
def coverage_gaps(
    question_set_id: str,
    threshold: float = 0.7,
    metric: Optional[str] = None,
    db: MongoDB = Depends(get_db),
):
    """Identify corpus chunks with coverage below the threshold."""
    svc = CoverageService(db=db, token_provider=get_token)
    report = svc.generate_coverage_report(question_set_id, metric=metric)
    if "error" in report:
        raise HTTPException(status_code=404, detail=report["error"])

    scores = report.get("per_chunk_scores", [])
    threshold_result = svc.check_coverage_threshold(scores, threshold)
    missed = svc.detect_missed_context(scores, threshold)

    return {
        "question_set_id": question_set_id,
        "metric": report.get("metric"),
        "threshold": threshold,
        **threshold_result,
        "missed_chunks": missed,
    }


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 128
@app.post("/coverage/regenerate/{question_set_id}")
def coverage_regenerate(
    question_set_id: str,
    payload: Optional[Dict] = Body(None),
    db: MongoDB = Depends(get_db),
):
    """Queue a regeneration request for under-covered corpus chunks.

    Body may include `threshold` (default 0.7) and `metric` (default most-recent).
    """
    payload = payload or {}
    threshold = float(payload.get("threshold", 0.7))
    metric = payload.get("metric")

    svc = CoverageService(db=db, token_provider=get_token)
    report = svc.generate_coverage_report(question_set_id, metric=metric)
    if "error" in report:
        raise HTTPException(status_code=404, detail=report["error"])

    scores = report.get("per_chunk_scores", [])
    missed = svc.detect_missed_context(scores, threshold)
    result = svc.trigger_regeneration(missed, question_set_id)
    result.update(
        {
            "threshold": threshold,
            "metric": report.get("metric"),
            "overall_coverage": report.get("overall_coverage"),
        }
    )
    return result


# ---------------------------------------------------------------------------
# Quality Subsystem endpoints (ADR-004 / Patent FIG 7A/7B)
# ---------------------------------------------------------------------------

class QualityAssessRequest(BaseModel):
    question_set_id: str
    questions: List[str]
    contexts: List[str]

class QualityGateCheckRequest(BaseModel):
    question_set_id: str
    thresholds: QualityThresholds = QualityThresholds()

class QualityTriggerRegenRequest(BaseModel):
    question_set_id: str
    low_quality_ids: List[str]

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 148 — zero-consumer formalization
@app.post("/quality/assess")
def quality_assess(body: QualityAssessRequest, db: MongoDB = Depends(get_db)):
    """Assess toxicity and bias of Q/A pairs, store scores, and return results."""
    try:
        svc = QualityService(db=db)
        toxicity_scores = svc.assess_toxicity(body.questions, body.contexts)
        bias_scores = svc.assess_bias(body.questions, body.contexts)
        modified = svc.store_scores(body.question_set_id, body.questions, toxicity_scores, bias_scores)
        return {
            "status": "success",
            "question_set_id": body.question_set_id,
            "assessed_count": len(body.questions),
            "scores_stored": modified,
            "toxicity_scores": toxicity_scores,
            "bias_scores": bias_scores,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 127
@app.get("/quality/report/{question_set_id}")
def quality_report(question_set_id: str, db: MongoDB = Depends(get_db)):
    """Return a detailed quality breakdown for a question set."""
    try:
        svc = QualityService(db=db)
        report = svc.get_quality_report(question_set_id)
        return report.model_dump()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 127
@app.post("/quality/configure_thresholds")
def quality_configure_thresholds(
    body: QualityThresholds,
    db: MongoDB = Depends(get_db),
):
    """Set or update quality gate thresholds."""
    try:
        svc = QualityService(db=db)
        result = svc.configure_thresholds(body)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 145 — see docs/automation-contract.md
@app.get("/quality/trends/{question_set_id}")
def quality_trends(
    question_set_id: str,
    time_range: str = None,
    db: MongoDB = Depends(get_db),
):
    """Return quality metrics over time for a question set."""
    try:
        svc = QualityService(db=db)
        trends = svc.get_quality_trends(question_set_id, time_range)
        return {"question_set_id": question_set_id, "trends": trends}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 127
@app.post("/quality/gate_check")
def quality_gate_check(request: Request, body: QualityGateCheckRequest, db: MongoDB = Depends(get_db)):
    """Run quality gate checks on all Q/A pairs in a question set."""
    try:
        svc = QualityService(db=db)
        qna_collection = db.get_collection(config.collection_name)
        docs = list(qna_collection.find(
            {"question_set_id": body.question_set_id},
            {
                "question": 1, "quality": 1, "gramatical_accuracy": 1,
                "coverage": 1, "toxicity_score": 1, "bias_score": 1,
            },
        ))
        if not docs:
            raise HTTPException(status_code=404, detail="No Q/A pairs found for this question set")

        results = svc.apply_quality_gates(docs, body.thresholds)
        passed = [r for r in results if r.passed]
        failed = [r for r in results if not r.passed]
        return {
            "question_set_id": body.question_set_id,
            "total": len(results),
            "passed": len(passed),
            "failed": len(failed),
            "failed_details": [r.model_dump() for r in failed],
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 145 — see docs/automation-contract.md
@app.post("/quality/trigger_regeneration")
def quality_trigger_regeneration(
    request: Request,
    body: QualityTriggerRegenRequest,
    db: MongoDB = Depends(get_db),
):
    """Mark low-quality Q/A pairs for re-generation."""
    try:
        svc = QualityService(db=db)
        modified = svc.trigger_regeneration(body.low_quality_ids, body.question_set_id)
        return {
            "status": "success",
            "question_set_id": body.question_set_id,
            "marked_for_regeneration": modified,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 127
@app.get("/quality/aggregate/{question_set_id}")
def quality_aggregate(question_set_id: str, db: MongoDB = Depends(get_db)):
    """Compute and return the aggregate quality score for a question set."""
    try:
        svc = QualityService(db=db)
        result = svc.compute_aggregate_quality(question_set_id)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Ground Truth Versioning & Iterative Refinement (ADR-003 / Patent FIG 3, 5)
# ---------------------------------------------------------------------------

class RefineRequest(BaseModel):
    coverage_threshold: float = 0.7
    quality_threshold: float = 0.6
    max_iterations: int = 3


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 versioning authoring write; see docs/automation-contract.md §2.14)
@app.post("/groundtruth/version/{question_set_id}")
def groundtruth_create_version(
    question_set_id: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Snapshot current ground truth as a new version."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = GroundTruthService(db=db)
        result = svc.create_version(question_set_id=question_set_id, user_id=user_id)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 version catalog read; see docs/automation-contract.md §2.14)
@app.get("/groundtruth/versions/{question_set_id}")
def groundtruth_list_versions(
    question_set_id: str,
    db: MongoDB = Depends(get_db),
):
    """List all versions of a ground truth set."""
    try:
        svc = GroundTruthService(db=db)
        return svc.get_versions(question_set_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 version-restore authoring mutation; see docs/automation-contract.md §2.14)
@app.post("/groundtruth/restore/{question_set_id}/{version_id}")
def groundtruth_restore_version(
    question_set_id: str,
    version_id: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Restore a previous version of ground truth."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = GroundTruthService(db=db)
        return svc.restore_version(question_set_id=question_set_id, version_id=version_id, user_id=user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 129
@app.post("/groundtruth/score/{question_set_id}")
def groundtruth_score(
    question_set_id: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Score existing Q&A pairs for quality, coverage, and grammatical accuracy."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = GroundTruthService(db=db)
        result = svc.score_existing_qa(
            question_set_id=question_set_id,
            user_id=user_id,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 iterative refinement authoring pass; see docs/automation-contract.md §2.14)
@app.post("/groundtruth/refine/{question_set_id}")
def groundtruth_refine(
    question_set_id: str,
    request: Request,
    body: RefineRequest = Body(default=RefineRequest()),
    db: MongoDB = Depends(get_db),
):
    """Run iterative refinement on a ground truth set."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = GroundTruthService(db=db)
        result = svc.run_iterative_refinement(
            question_set_id=question_set_id,
            user_id=user_id,
            coverage_threshold=body.coverage_threshold,
            quality_threshold=body.quality_threshold,
            max_iterations=body.max_iterations,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 refinement-history readback; see docs/automation-contract.md §2.14)
@app.get("/groundtruth/refinement_history/{question_set_id}")
def groundtruth_refinement_history(
    question_set_id: str,
    db: MongoDB = Depends(get_db),
):
    """Get refinement history for a ground truth set."""
    try:
        svc = GroundTruthService(db=db)
        return svc.get_refinement_history(question_set_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 finalize lifecycle-transition mark; see docs/automation-contract.md §2.14)
@app.post("/groundtruth/finalize/{question_set_id}")
def groundtruth_finalize(
    question_set_id: str,
    request: Request,
    db: MongoDB = Depends(get_db),
):
    """Mark ground truth as finalized after passing quality/coverage gates."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = GroundTruthService(db=db)
        return svc.finalize_ground_truth(question_set_id=question_set_id, user_id=user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 147 — zero-consumer formalization (ADR-002 version-diff readback; see docs/automation-contract.md §2.14)
@app.get("/groundtruth/compare/{version_id_1}/{version_id_2}")
def groundtruth_compare_versions(
    version_id_1: str,
    version_id_2: str,
    db: MongoDB = Depends(get_db),
):
    """Compare two ground truth versions (added/removed/changed)."""
    try:
        svc = GroundTruthService(db=db)
        return svc.compare_versions(version_id_1=version_id_1, version_id_2=version_id_2)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Document Extraction Pipeline (ADR-002, Patent FIG 4, Claims 14, 17-18)
# ---------------------------------------------------------------------------

extraction_logger = logging.getLogger("extraction")

# Initialize extraction service (LLM endpoint for summarization)
_extraction_service = DocumentExtractionService(
    llm_endpoint=config.generic_model_name
)


class ExtractionProcessRequest(BaseModel):
    """Request body for /extraction/process (JSON mode)."""
    document_id: str
    collection_id: str


def _extraction_result_summary(extraction_result, document_id: str, file_name: str) -> dict:
    return {
        "document_id": document_id,
        "file_name": file_name,
        "status": "completed",
        "quality_score": extraction_result.quality_score,
        "word_count": extraction_result.metadata.get("word_count", 0),
        "entity_count": len(extraction_result.entities),
        "table_count": len(extraction_result.tables),
    }


def _extraction_doc_from_result(extraction_result, document_id: str, user_id: str, **extra) -> dict:
    doc = extraction_result.model_dump()
    doc["document_id"] = document_id
    doc["user_name"] = user_id
    doc["status"] = "completed"
    doc["created_at"] = datetime.now()
    doc.update(extra)
    return doc


def _write_upload_to_tempfile(content: bytes, file_type: str) -> str:
    """Blocking temp-file write; called via asyncio.to_thread from async routes."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=f".{file_type}") as tmp:
        tmp.write(content)
        return tmp.name


async def _extraction_process_uploaded_files(files, user_id: str, extraction_collection):
    results = []
    for upload_file in files:
        try:
            file_type = os.path.splitext(upload_file.filename)[1].lstrip(".")
            content = await upload_file.read()
            tmp_path = await asyncio.to_thread(_write_upload_to_tempfile, content, file_type)

            extraction_result = _extraction_service.process_document(tmp_path, file_type)
            document_id = str(uuid.uuid4())
            doc = _extraction_doc_from_result(
                extraction_result, document_id, user_id, file_name=upload_file.filename,
            )
            extraction_collection.insert_one(doc)
            results.append(_extraction_result_summary(extraction_result, document_id, upload_file.filename))
            os.unlink(tmp_path)
        except Exception as exc:
            extraction_logger.error("Extraction failed for %s: %s", upload_file.filename, exc)
            results.append({
                "file_name": upload_file.filename,
                "status": "failed",
                "error": str(exc),
            })
    return {"results": results, "processed": len(results)}


async def _extraction_process_existing_document(body: dict, user_id: str, db: MongoDB, extraction_collection):
    document_id = body["document_id"]
    collection_id = body["collection_id"]
    input_docs_collection = db.get_collection(config.input_documents_collection)
    doc_meta = input_docs_collection.find_one({
        "file_id": document_id,
        "collection_id": collection_id,
    })
    if not doc_meta:
        raise HTTPException(status_code=404, detail="Document not found in input_documents.")

    extraction_collection.update_one(
        {"document_id": document_id},
        {"$set": {"status": "processing", "updated_at": datetime.now()}},
        upsert=True,
    )

    try:
        file_ref = doc_meta.get("folder_name", "")
        file_name = doc_meta.get("file_name", "")
        file_type = os.path.splitext(file_name)[1].lstrip(".")
        tmp_path = _file_store.get_to_tempfile(file_ref, suffix=f".{file_type}")
        extraction_result = _extraction_service.process_document(tmp_path, file_type)
        doc = _extraction_doc_from_result(
            extraction_result, document_id, user_id,
            collection_id=collection_id, file_name=doc_meta.get("file_name", ""),
        )
        extraction_collection.update_one({"document_id": document_id}, {"$set": doc}, upsert=True)
        os.unlink(tmp_path)
        summary = _extraction_result_summary(extraction_result, document_id, doc_meta.get("file_name", ""))
        summary.pop("file_name", None)
        return summary
    except Exception as exc:
        extraction_collection.update_one(
            {"document_id": document_id},
            {"$set": {"status": "failed", "error": str(exc), "updated_at": datetime.now()}},
        )
        raise HTTPException(status_code=500, detail=f"Extraction failed: {exc}")


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (ADR-002 document extraction pipeline write; future BUILD when UI ships)
@app.post("/extraction/process")
async def extraction_process(
    request: Request,
    files: list[UploadFile] = File(None),
    db: MongoDB = Depends(get_db),
):
    """
    Process uploaded document(s) through the extraction pipeline.

    Two modes:
    1. Upload files directly (multipart) - processes each file and stores results.
    2. JSON body with document_id + collection_id - re-processes an already-uploaded
       document by fetching it from Databricks Volume.
    """
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    extraction_collection = db.get_collection(config.extraction_results_collection)

    if files:
        return await _extraction_process_uploaded_files(files, user_id, extraction_collection)

    try:
        body = await request.json()
    except Exception:
        body = None

    if body and "document_id" in body and "collection_id" in body:
        return await _extraction_process_existing_document(body, user_id, db, extraction_collection)

    raise HTTPException(status_code=400, detail="Provide files or JSON body with document_id + collection_id.")


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (extraction status readback)
@app.get("/extraction/status/{document_id}")
def extraction_status(document_id: str, db: MongoDB = Depends(get_db)):
    """Get the extraction status for a document."""
    extraction_collection = db.get_collection(config.extraction_results_collection)
    doc = extraction_collection.find_one(
        {"document_id": document_id},
        {"_id": 0, "document_id": 1, "status": 1, "created_at": 1, "quality_score": 1, "error": 1},
    )
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_EXTRACTION_NOT_FOUND)
    return doc


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (extraction full-result readback)
@app.get("/extraction/result/{document_id}")
def extraction_result_endpoint(document_id: str, db: MongoDB = Depends(get_db)):
    """Get the full extraction result for a document."""
    extraction_collection = db.get_collection(config.extraction_results_collection)
    doc = extraction_collection.find_one(
        {"document_id": document_id},
        {"_id": 0},
    )
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_EXTRACTION_NOT_FOUND)
    return doc


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 134 — zero-consumer formalization (extraction entities readback)
@app.get("/extraction/entities/{document_id}")
def extraction_entities(document_id: str, db: MongoDB = Depends(get_db)):
    """Get extracted entities for a document."""
    extraction_collection = db.get_collection(config.extraction_results_collection)
    doc = extraction_collection.find_one(
        {"document_id": document_id},
        {"_id": 0, "entities": 1, "document_id": 1, "file_name": 1},
    )
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_EXTRACTION_NOT_FOUND)
    return {
        "document_id": doc.get("document_id"),
        "file_name": doc.get("file_name", ""),
        "entities": doc.get("entities", []),
        "entity_count": len(doc.get("entities", [])),
    }


# ---------------------------------------------------------------------------
# Corpus Endpoints (ADR-002)
# ---------------------------------------------------------------------------

class CorpusCreateRequest(BaseModel):
    collection_id: str


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 133 — zero-consumer formalization (no thunk; future BUILD when corpus-management UI ships)
@app.post("/corpus/create")
def corpus_create(
    request: Request,
    body: CorpusCreateRequest = Body(...),
    db: MongoDB = Depends(get_db),
):
    """Create a corpus from all extraction results for a collection."""
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    extraction_collection = db.get_collection(config.extraction_results_collection)

    ext_results = list(
        extraction_collection.find(
            {"collection_id": body.collection_id, "status": "completed"},
            {"_id": 0},
        )
    )
    if not ext_results:
        raise HTTPException(
            status_code=404,
            detail="No completed extraction results found for this collection.",
        )

    corpus_svc = CorpusService(db)
    corpus_info = corpus_svc.create_corpus(
        collection_id=body.collection_id,
        extraction_results=ext_results,
        user_name=user_id,
    )
    return corpus_info


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 133 — zero-consumer formalization (no thunk; catalog-read for future corpus-detail UI)
@app.get("/corpus/{collection_id}")
def corpus_get(collection_id: str, db: MongoDB = Depends(get_db)):
    """Retrieve the corpus for a collection."""
    corpus_svc = CorpusService(db)
    corpus = corpus_svc.get_corpus(collection_id)
    if not corpus:
        raise HTTPException(status_code=404, detail="Corpus not found for this collection.")
    return corpus


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 133 — zero-consumer formalization (distinct from live /monitoring/corpus-changes; change-detection readback for future corpus-freshness UI)
@app.get("/corpus/changes/{collection_id}")
def corpus_detect_changes(collection_id: str, db: MongoDB = Depends(get_db)):
    """Detect if underlying documents changed since last corpus creation."""
    corpus_svc = CorpusService(db)
    return corpus_svc.detect_corpus_changes(collection_id)


@app.on_event("shutdown")
async def shutdown_event():
    print("Shutting down APScheduler...")
    scheduler.shutdown(wait=False)
    if mongo_object.backend == "postgres":
        mongo_object.db.close()


# ---------------------------------------------------------------------------
# Model Management endpoints (ADR-010)
# ---------------------------------------------------------------------------

class ModelCompareRequest(BaseModel):
    evaluation_name: str
    model_a: str
    model_b: str


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 131
@app.post("/models/register")
def models_register(body: ModelVersion, request: Request, db: MongoDB = Depends(get_db)):
    """Register or update a model version in the registry."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    try:
        svc = ModelManagementService(db)
        return svc.register_model(body, user_id=user_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 131
@app.get("/models/list")
def models_list(request: Request, status: str = None, db: MongoDB = Depends(get_db)):
    """List all registered models; ``can_delete`` says whether the caller may delete each."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    is_admin = RBACService(db).is_admin(user_id)
    models = ModelManagementService(db).list_models(status=status)
    for m in models:
        m["can_delete"] = ModelManagementService.can_delete(m, user_id, is_admin)
    return {"models": models}


@app.delete("/models/registry/entry")
def models_delete_entry(model_name: str, version: str, request: Request, db: MongoDB = Depends(get_db)):
    """Remove one registered model version. Only its owner or an admin may."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    rbac = RBACService(db)
    try:
        result = ModelManagementService(db).delete_model(
            model_name, version, user_id, is_admin=rbac.is_admin(user_id),
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    rbac._log_audit(user_id, "model_deleted", {"model": result["model"]})
    return result


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 131 — zero-consumer formalization (no thunk)
@app.get("/models/{model_name}")
def models_get(model_name: str, version: str = None, db: MongoDB = Depends(get_db)):
    """Get a specific model by name and optional version."""
    svc = ModelManagementService(db)
    return svc.get_model(model_name, version)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 131 — zero-consumer formalization (fetchModelVersions dead-thunk)
@app.get("/models/{model_name}/versions")
def models_versions(model_name: str, db: MongoDB = Depends(get_db)):
    """Get all versions of a model."""
    svc = ModelManagementService(db)
    return {"versions": svc.get_model_versions(model_name)}


class ModelDeprecateResponse(BaseModel):
    """Response shape for `PUT /models/{model_name}/{version}/deprecate`.

    ADR-028 Phase 3 iter 182. `ModelManagementService.deprecate_model`
    returns `{"status": "deprecated", "model": "<name>:<ver>"}` on hit
    and `{"status": "not_found"}` on miss (no `model` key). The handler
    passes the service dict straight through, so `model` must be
    `Optional` to accommodate the miss branch. Not shared with
    `StatusOrErrorResponse` because the miss branch carries a `status`
    field (not `error`), preserving the `{status, model?}` shape
    structurally distinct from the DELETE-ack polymorphic shape.
    """
    status: str
    model: Optional[str] = None


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 131
@app.put("/models/{model_name}/{version}/deprecate", response_model=ModelDeprecateResponse)
def models_deprecate(model_name: str, version: str, db: MongoDB = Depends(get_db)):
    """Mark a model version as deprecated."""
    svc = ModelManagementService(db)
    return svc.deprecate_model(model_name, version)


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 131
@app.get("/models/{model_name}/health")
def models_health(model_name: str, db: MongoDB = Depends(get_db)):
    """Get health status of a model based on recent evaluation results."""
    svc = ModelManagementService(db)
    return svc.get_model_health(model_name)


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 131
@app.post("/models/compare")
def models_compare(
    body: ModelCompareRequest,
    background_tasks: BackgroundTasks,
    db: MongoDB = Depends(get_db),
):
    """Compare two models. Returns immediately when scores already exist.

    Otherwise starts a background job (Databricks Apps times out ~60s if we
    run two full evals in this request) and returns 202 {job_id, status}.
    Poll GET /models/compare-jobs/{job_id}.
    """
    svc = ModelManagementService(db)
    existing = svc.compare_from_existing(
        body.evaluation_name, body.model_a, body.model_b
    )
    if existing:
        return existing
    job_id = svc.start_compare_job(
        body.evaluation_name, body.model_a, body.model_b
    )
    background_tasks.add_task(svc.run_compare_job, job_id)
    return JSONResponse(
        status_code=202,
        content={
            "status": "running",
            "job_id": job_id,
            "message": (
                "Scoring both models on the question set. This can take several "
                "minutes; the UI will update when finished."
            ),
        },
    )


@app.get("/models/compare-jobs/{job_id}")
def models_compare_job(job_id: str, db: MongoDB = Depends(get_db)):
    svc = ModelManagementService(db)
    doc = svc.get_compare_job(job_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Compare job not found")
    return doc


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 131
@app.post("/models/ab_test")
def models_create_ab_test(body: ABTestConfig, db: MongoDB = Depends(get_db)):
    """Create a new A/B test between two models."""
    svc = ModelManagementService(db)
    return svc.create_ab_test(body)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 131
@app.get("/models/ab_tests/list")
def models_list_ab_tests(status: str = None, db: MongoDB = Depends(get_db)):
    """List all A/B tests."""
    svc = ModelManagementService(db)
    return {"tests": svc.list_ab_tests(status=status)}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 131 — zero-consumer formalization (fetchABTest dead-thunk)
@app.get("/models/ab_test/{test_name}")
def models_get_ab_test(test_name: str, db: MongoDB = Depends(get_db)):
    """Get A/B test details and results."""
    svc = ModelManagementService(db)
    return svc.get_ab_test(test_name)


# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 131
@app.post("/models/ab_test/{test_name}/complete")
def models_complete_ab_test(
    test_name: str,
    background_tasks: BackgroundTasks,
    db: MongoDB = Depends(get_db),
):
    """Complete an A/B test. Long scoring runs in the background on Databricks."""
    svc = ModelManagementService(db)
    test = svc.get_ab_test(test_name)
    if test.get("error"):
        raise HTTPException(status_code=404, detail=test["error"])
    if svc.ab_complete_is_quick(test):
        return svc.complete_ab_test(test_name)
    job_id = svc.start_complete_job(test_name)
    background_tasks.add_task(svc.run_complete_job, job_id)
    return JSONResponse(
        status_code=202,
        content={
            "status": "running",
            "job_id": job_id,
            "test_name": test_name,
            "message": "Scoring both A/B arms. This can take several minutes.",
        },
    )


@app.post("/models/ab_test/{test_name}/cancel")
def models_cancel_ab_test(test_name: str, db: MongoDB = Depends(get_db)):
    """Cooperatively stop a running A/B complete job at its next checkpoint
    (between models, or between judged rows) — already-scored partial
    results are kept."""
    svc = ModelManagementService(db)
    result = svc.request_cancel(test_name)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# ---------------------------------------------------------------------------
# RBAC & Multi-tenancy endpoints (ADR-013)
# ---------------------------------------------------------------------------

class AssignRoleRequest(BaseModel):
    role: str

class TeamMemberRequest(BaseModel):
    user_id: str

class ShareCollectionRequest(BaseModel):
    collection_id: str


@app.post("/admin/users")
def admin_create_user(body: UserProfile, request: Request, db: MongoDB = Depends(get_db)):
    """Create or update a user profile."""
    svc = RBACService(db)
    return svc.create_or_update_user(body)


@app.get("/admin/users")
def admin_list_users(team_id: str = None, role: str = None, db: MongoDB = Depends(get_db)):
    """List all users."""
    svc = RBACService(db)
    return {"users": svc.list_users(team_id=team_id, role=role)}


@app.get("/admin/users/{user_id}")
def admin_get_user(user_id: str, db: MongoDB = Depends(get_db)):
    """Get user profile."""
    svc = RBACService(db)
    return svc.get_user(user_id)


@app.put("/admin/users/{user_id}/role")
def admin_assign_role(
    user_id: str, body: AssignRoleRequest, request: Request, db: MongoDB = Depends(get_db)
):
    """Assign a role to a user."""
    assigned_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.assign_role(user_id, body.role, assigned_by)


@app.put("/admin/users/{user_id}/deactivate")
def admin_deactivate_user(user_id: str, request: Request, db: MongoDB = Depends(get_db)):
    """Deactivate a user account."""
    deactivated_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.deactivate_user(user_id, deactivated_by)


@app.get("/admin/users/{user_id}/permissions")
def admin_get_permissions(user_id: str, db: MongoDB = Depends(get_db)):
    """Get a user's full permission set."""
    svc = RBACService(db)
    return svc.get_user_permissions(user_id)


@app.post("/admin/teams")
def admin_create_team(body: Team, request: Request, db: MongoDB = Depends(get_db)):
    """Create a new team."""
    created_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.create_team(body, created_by)


@app.get("/admin/teams")
def admin_list_teams(org_id: str = None, db: MongoDB = Depends(get_db)):
    """List all teams."""
    svc = RBACService(db)
    return {"teams": svc.list_teams(org_id=org_id)}


@app.get("/admin/teams/{team_name}")
def admin_get_team(team_name: str, db: MongoDB = Depends(get_db)):
    """Get team details."""
    svc = RBACService(db)
    return svc.get_team(team_name)


@app.post("/admin/teams/{team_name}/members")
def admin_add_member(
    team_name: str, body: TeamMemberRequest, request: Request, db: MongoDB = Depends(get_db)
):
    """Add a user to a team."""
    added_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.add_team_member(team_name, body.user_id, added_by)


@app.delete("/admin/teams/{team_name}/members/{user_id}")
def admin_remove_member(
    team_name: str, user_id: str, request: Request, db: MongoDB = Depends(get_db)
):
    """Remove a user from a team."""
    removed_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.remove_team_member(team_name, user_id, removed_by)


@app.post("/admin/teams/{team_name}/share")
def admin_share_collection(
    team_name: str, body: ShareCollectionRequest, request: Request, db: MongoDB = Depends(get_db)
):
    """Share a collection with a team."""
    shared_by = request.headers.get("x-forwarded-preferred-username", "system")
    svc = RBACService(db)
    return svc.share_collection_with_team(team_name, body.collection_id, shared_by)


@app.post("/admin/quotas")
def admin_set_quota(body: ResourceQuota, db: MongoDB = Depends(get_db)):
    """Set or update resource quotas."""
    svc = RBACService(db)
    return svc.set_quota(body)


@app.get("/admin/quotas/{entity_id}")
def admin_get_quota(entity_id: str, db: MongoDB = Depends(get_db)):
    """Get resource quotas for a user or team."""
    svc = RBACService(db)
    return svc.get_quota(entity_id)


@app.get("/admin/audit")
def admin_audit_log(
    user_id: str = None, action: str = None, hours: int = 24, limit: int = 100,
    db: MongoDB = Depends(get_db),
):
    """Retrieve audit log entries."""
    svc = RBACService(db)
    return {"audit_log": svc.get_audit_log(user_id=user_id, action=action, hours=hours, limit=limit)}


# ---------------------------------------------------------------------------
# Simulation — Regression Testing (ADR-015 Phase 1)
# ---------------------------------------------------------------------------

_regression_service = RegressionService()


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.post("/simulation/regression/capture_baseline")
def simulation_capture_baseline(request: Request, params: dict, db: MongoDB = Depends(get_db)):
    """Capture latest suite run results as a regression baseline."""
    user_name = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    suite_id = (params or {}).get("suite_id")
    if not suite_id:
        raise HTTPException(status_code=400, detail="suite_id is required")
    svc = RegressionService(db)
    result = svc.capture_baseline(
        suite_id=suite_id,
        model_version=params.get("model_version", ""),
        description=params.get("description", ""),
        user_name=str(user_name),
        thresholds=params.get("thresholds"),
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.post("/simulation/regression/capture_baseline_from_run")
def simulation_capture_baseline_from_dialog_run(request: Request, params: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Capture dialog simulation run results as a regression baseline."""
    user_name = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    run_id = (params or {}).get("run_id")
    if not run_id:
        raise HTTPException(status_code=400, detail="run_id is required")
    svc = RegressionService(db)
    result = svc.capture_baseline_from_dialog_run(
        run_id=run_id,
        model_version=params.get("model_version", ""),
        description=params.get("description", ""),
        user_name=str(user_name),
        thresholds=params.get("thresholds"),
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.get("/simulation/regression/baselines")
def simulation_list_baselines(suite_id: str = None, db: MongoDB = Depends(get_db)):
    """List regression baselines, optionally filtered by suite."""
    svc = RegressionService(db)
    return {"baselines": svc.list_baselines(suite_id=suite_id)}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 144 — see docs/automation-contract.md
@app.get("/simulation/regression/baseline/{baseline_id}")
def simulation_get_baseline(baseline_id: str, db: MongoDB = Depends(get_db)):
    """Get a single regression baseline."""
    svc = RegressionService(db)
    baseline = svc.get_baseline(baseline_id)
    if not baseline:
        raise HTTPException(status_code=404, detail="Baseline not found")
    return baseline


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.delete("/simulation/regression/baseline/{baseline_id}", response_model=StatusOrErrorResponse)
def simulation_delete_baseline(baseline_id: str, db: MongoDB = Depends(get_db)):
    """Delete a regression baseline."""
    svc = RegressionService(db)
    return svc.delete_baseline(baseline_id)


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.post("/simulation/regression/run")
def simulation_run_regression(request: Request, params: dict, db: MongoDB = Depends(get_db)):
    """Run a regression test: re-run suite and compare against baseline."""
    user_name = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    svc = RegressionService(db)
    task_id = submit_task(
        svc.run_regression,
        baseline_id=params["baseline_id"],
        user_name=str(user_name),
    )
    return {"status": "regression_started", "run_id": task_id}


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 115 — see docs/automation-contract.md
@app.get("/simulation/regression/compare/{baseline_id}")
def simulation_compare(baseline_id: str, run_id: str = None, db: MongoDB = Depends(get_db)):
    """Compare baseline against a specific run or latest suite results."""
    svc = RegressionService(db)
    result = svc.compare_results(baseline_id=baseline_id, run_id=run_id)
    if result.get("error"):
        status = 404 if result["error"] == "Baseline not found" else 400
        raise HTTPException(status_code=status, detail=result["error"])
    return result


# @contract("v1", stages="VALIDATE,MONITOR")  # ADR-028 Phase 3 iter 107 — see docs/automation-contract.md
@app.get("/simulation/regression/runs")
def simulation_list_runs(baseline_id: str = None, suite_id: str = None, db: MongoDB = Depends(get_db)):
    """List regression test runs."""
    svc = RegressionService(db)
    return {"runs": svc.list_runs(baseline_id=baseline_id, suite_id=suite_id)}


# ---------------------------------------------------------------------------
# Simulation — Dialog Simulation via IntellAgent (ADR-026)
# ---------------------------------------------------------------------------


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 125 — see docs/automation-contract.md
@app.post("/simulation/dialog/run")
def simulation_dialog_run(request: Request, params: dict, db: MongoDB = Depends(get_db)):
    """Start a dialog simulation via IntellAgent."""
    user_name = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    params["user_name"] = str(user_name)
    svc = IntellAgentService(db)
    task_id = submit_task(svc.run_simulation, params)
    return {"status": "simulation_started", "task_id": task_id}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 144 — see docs/automation-contract.md
@app.get("/simulation/dialog/run/{run_id}")
def simulation_dialog_get_run(run_id: str, db: MongoDB = Depends(get_db)):
    """Get a dialog simulation run by run_id."""
    svc = IntellAgentService(db)
    run = svc.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Simulation run not found")
    return run


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 107 — see docs/automation-contract.md
@app.get("/simulation/dialog/runs")
def simulation_dialog_list_runs(agent_definition_id: str = None, db: MongoDB = Depends(get_db)):
    """List dialog simulation runs."""
    svc = IntellAgentService(db)
    return {"runs": svc.list_runs(agent_definition_id=agent_definition_id)}


# ---------------------------------------------------------------------------
# Agent Definitions (ADR-026)
# ---------------------------------------------------------------------------


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 121 — see docs/automation-contract.md
@app.post("/agent-definitions/save")
def agent_definition_save(request: Request, params: dict, db: MongoDB = Depends(get_db)):
    """Save a new agent definition."""
    user_name = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    params["created_by"] = str(user_name)
    svc = IntellAgentService(db)
    return svc.save_agent_definition(params)


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 103 — see docs/automation-contract.md
@app.get("/agent-definitions/list")
def agent_definition_list(db: MongoDB = Depends(get_db)):
    """List all agent definitions."""
    svc = IntellAgentService(db)
    return {"agent_definitions": svc.list_agent_definitions()}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/agent-definitions/{definition_id}")
def agent_definition_get(definition_id: str, db: MongoDB = Depends(get_db)):
    """Get an agent definition by ID."""
    svc = IntellAgentService(db)
    definition = svc.get_agent_definition(definition_id)
    if not definition:
        raise HTTPException(status_code=404, detail="Agent definition not found")
    return definition


@app.put("/agent-definitions/{definition_id}")
def agent_definition_update(definition_id: str, params: dict, db: MongoDB = Depends(get_db)):
    """Update an agent definition."""
    svc = IntellAgentService(db)
    return svc.update_agent_definition(definition_id, params)


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 121 — see docs/automation-contract.md
@app.delete("/agent-definitions/{definition_id}", response_model=StatusOrErrorResponse)
def agent_definition_delete(definition_id: str, db: MongoDB = Depends(get_db)):
    """Delete an agent definition."""
    svc = IntellAgentService(db)
    return svc.delete_agent_definition(definition_id)


# ─── Prompt optimization (ADR-027 Phase 1) ──────────────────────────────
from services.prompt_optimization_service import PromptOptimizationService


# @contract("v1", stages="stage-free")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/agent-definitions/{definition_id}/optimize")
async def agent_definition_optimize(
    definition_id: str, request: Request, db: MongoDB = Depends(get_db)
):
    """Optimize an agent definition's system prompt against a set of
    violation criteria uncovered during evaluation.

    Body: {criteria: [{category, description, severity?}, ...]}
    Returns: {version, before, after, diff, addressed_violations, ...}
    """
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    body = await request.json()
    svc = PromptOptimizationService(db=db)
    try:
        return svc.optimize_agent_definition(
            definition_id=definition_id,
            criteria=body.get("criteria") or [],
            user_id=str(user_id),
        )
    except ValueError as e:
        msg = str(e)
        status = 404 if _MSG_NOT_FOUND_SUBSTR in msg else 400
        raise HTTPException(status_code=status, detail=msg)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 121 — see docs/automation-contract.md
@app.get("/agent-definitions/{definition_id}/versions")
def agent_definition_versions(definition_id: str, db: MongoDB = Depends(get_db)):
    """Return the optimization history for an agent definition."""
    svc = PromptOptimizationService(db=db)
    try:
        return svc.list_versions(definition_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 121 — see docs/automation-contract.md
@app.post("/agent-definitions/{definition_id}/revert")
async def agent_definition_revert(
    definition_id: str, request: Request, db: MongoDB = Depends(get_db)
):
    """Revert an agent definition's system prompt to a prior version.

    Body: {target_version: int}
    """
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    body = await request.json()
    target = body.get("target_version")
    if target is None:
        raise HTTPException(status_code=400, detail="target_version is required")
    svc = PromptOptimizationService(db=db)
    try:
        return svc.revert_to_version(
            definition_id=definition_id,
            target_version=int(target),
            user_id=str(user_id),
        )
    except (ValueError, TypeError) as e:
        msg = str(e)
        status = 404 if _MSG_NOT_FOUND_SUBSTR in msg else 400
        raise HTTPException(status_code=status, detail=msg)


@app.post("/agent-definitions/{definition_id}/bootstrap-few-shot")
async def agent_definition_bootstrap_few_shot(
    definition_id: str, request: Request, db: MongoDB = Depends(get_db)
):
    """Select + persist few-shot exemplars for an agent definition.

    Body: {
        exemplar_candidates: [{question, answer, score}, ...],
        max_shots?: int, min_score?: float, diversity_threshold?: float,
    }
    Returns: {version, selected_examples, run_metadata, ...}
    """
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    body = await request.json()
    candidates = body.get("exemplar_candidates") or []
    svc = PromptOptimizationService(db=db)
    try:
        return svc.bootstrap_few_shot_examples(
            definition_id=definition_id,
            exemplar_candidates=candidates,
            max_shots=int(body.get("max_shots", 3)),
            min_score=float(body.get("min_score", 0.7)),
            diversity_threshold=float(body.get("diversity_threshold", 0.7)),
            user_id=str(user_id),
        )
    except (ValueError, TypeError) as e:
        msg = str(e)
        status = 404 if _MSG_NOT_FOUND_SUBSTR in msg else 400
        raise HTTPException(status_code=status, detail=msg)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/agent-definitions/{definition_id}/suggest-optimization")
async def agent_definition_suggest_optimization(
    definition_id: str, request: Request, db: MongoDB = Depends(get_db)
):
    """Closed-loop: recommend a next action from an evaluation summary.

    Body: {
        evaluation_summary: {pass_rate: float, metric_scores?: {...}},
        pass_threshold?: float, min_metric_threshold?: float,
    }
    Returns: {
        should_optimize, confidence, reason, suggested_action,
        triggering_metrics, suggested_criteria, pass_rate,
        pass_threshold, current_version, definition_id,
    }

    Read-only — the UI calls `/optimize` or `/bootstrap-few-shot` with
    the suggested payload when the tenant approves.
    """
    body = await request.json()
    summary = body.get("evaluation_summary")
    if not isinstance(summary, dict):
        raise HTTPException(
            status_code=400, detail="evaluation_summary is required"
        )
    svc = PromptOptimizationService(db=db)
    kwargs: Dict[str, Any] = {}
    if "pass_threshold" in body:
        kwargs["pass_threshold"] = body["pass_threshold"]
    if "min_metric_threshold" in body:
        kwargs["min_metric_threshold"] = body["min_metric_threshold"]
    try:
        return svc.suggest_from_evaluation(
            definition_id=definition_id,
            evaluation_summary=summary,
            **kwargs,
        )
    except (ValueError, TypeError) as e:
        msg = str(e)
        status = 404 if _MSG_NOT_FOUND_SUBSTR in msg else 400
        raise HTTPException(status_code=status, detail=msg)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 91 — see docs/automation-contract.md
@app.get("/agent-definitions/{definition_id}/versions/compare")
def agent_definition_versions_compare(
    definition_id: str,
    a: int,
    b: int,
    db: MongoDB = Depends(get_db),
):
    """Side-by-side comparison of two versions of an agent definition.

    Query params: ?a=<version>&b=<version>

    Returns: {version_a, version_b, prompt_diff, few_shot_diff,
              metric_deltas, source_a, source_b, created_at_a,
              created_at_b, time_delta_seconds, identical,
              definition_id}

    404 if the definition or either version is missing, 400 if the
    version query params aren't integers.
    """
    svc = PromptOptimizationService(db=db)
    try:
        return svc.compare_versions(
            definition_id=definition_id,
            version_a=a,
            version_b=b,
        )
    except (ValueError, TypeError) as e:
        msg = str(e)
        status = 404 if _MSG_NOT_FOUND_SUBSTR in msg else 400
        raise HTTPException(status_code=status, detail=msg)


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 90 — see docs/automation-contract.md
@app.get("/agent-definitions/{definition_id}/optimization-runs")
def agent_definition_optimization_runs(
    definition_id: str,
    db: MongoDB = Depends(get_db),
):
    """Return the MLflow-style runs timeline for an agent definition.

    Walks `optimization_history` and returns every run with its
    `run_metadata` (MLflow-shaped when present — run_id/started_at/
    completed_at/params/metrics) plus per-metric series for charting.
    Pure read, no writes.

    Returns: {runs, metric_series, total_runs, sources, first_run_at,
              last_run_at, definition_id, current_version}
    404 if the definition is missing.
    """
    svc = PromptOptimizationService(db=db)
    try:
        return svc.optimization_runs_timeline(definition_id=definition_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 90 — see docs/automation-contract.md
@app.get("/agent-definitions/{definition_id}/best-versions")
def agent_definition_best_versions(
    definition_id: str,
    db: MongoDB = Depends(get_db),
):
    """Return the per-metric best-version report for an agent definition.

    For each numeric metric recorded in `optimization_history`, reports
    the produced version (entry.version + 1) that achieved the best
    value, the direction the metric is evaluated in (higher_is_better /
    lower_is_better / unknown), and whether the current live version is
    already that best.  Operators use this to answer "should I revert?"
    at a glance.  Pure read, no writes.

    Returns: {best_by_metric, current_version, total_metrics,
              metrics_where_current_is_best, metrics_with_known_direction,
              definition_id}
    404 if the definition is missing.
    """
    svc = PromptOptimizationService(db=db)
    try:
        return svc.best_versions_per_metric(definition_id=definition_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ---------------------------------------------------------------------------
# ADR-020 LLM-as-Judge (Phase 1)
# ---------------------------------------------------------------------------

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/llm-judge/score")
def llm_judge_score(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Score a single request/response pair against a criterion.

    Body: {request, response, criterion, model?, judge_prompt?}
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score(
        request=body.get("request", ""),
        response=body.get("response", ""),
        criterion=body.get("criterion", ""),
        judge_prompt=body.get("judge_prompt"),
        model=body.get("model"),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/llm-judge/score-traces")
def llm_judge_score_traces(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Score traces by import_id or explicit trace_ids against a criterion.

    Body: {import_id?, trace_ids?, criterion, run_name?, model?, judge_prompt?,
           limit?, rubric?}
    If `rubric` is supplied, rubric-based scoring is used instead of free-form.
    """
    criterion = body.get("criterion")
    if not criterion:
        raise HTTPException(status_code=400, detail="criterion is required")

    col = db.get_collection("imported_traces")
    if body.get("import_id"):
        query = {"import_id": body["import_id"]}
    elif body.get("trace_ids"):
        query = {"trace_id": {"$in": body["trace_ids"]}}
    else:
        raise HTTPException(status_code=400, detail="import_id or trace_ids required")

    cursor = col.find(query)
    limit = body.get("limit")
    if isinstance(limit, int) and limit > 0:
        cursor = cursor.limit(limit)
    traces = list(cursor)

    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_traces(
        traces,
        criterion=criterion,
        judge_prompt=body.get("judge_prompt"),
        model=body.get("model"),
        run_name=body.get("run_name"),
        rubric=body.get("rubric"),
    )


# ---------------------------------------------------------------------------
# ADR-020 Phase 2: rubric-based single-pair scoring
# ---------------------------------------------------------------------------

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 141 — see docs/automation-contract.md
@app.post("/llm-judge/score-rubric")
def llm_judge_score_rubric(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Score a single request/response pair against a rubric.

    Body: {request, response, rubric: {scale, levels}, criterion?, model?}
    """
    rubric = body.get("rubric")
    if not rubric:
        raise HTTPException(status_code=400, detail="rubric is required")
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_with_rubric(
        request=body.get("request", ""),
        response=body.get("response", ""),
        rubric=rubric,
        criterion=body.get("criterion"),
        model=body.get("model"),
    )


# ---------------------------------------------------------------------------
# ADR-020 Phase 2: evaluation templates library
# ---------------------------------------------------------------------------

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 105 — see docs/automation-contract.md
@app.get("/llm-judge/templates")
def llm_judge_list_templates(db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    return {"templates": svc.list_templates()}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 141 — see docs/automation-contract.md
@app.post("/llm-judge/templates")
def llm_judge_create_template(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    return svc.create_template(body)


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 141 — see docs/automation-contract.md
@app.put("/llm-judge/templates/{template_id}")
def llm_judge_update_template(
    template_id: str, body: dict = Body(...), db: MongoDB = Depends(get_db)
):
    svc = LLMJudgeService(db)
    updated = svc.update_template(template_id, body)
    if not updated:
        raise HTTPException(status_code=404, detail="Template not found")
    return updated


class LLMJudgeTemplateDeletedResponse(BaseModel):
    """Response shape for `DELETE /llm-judge/templates/{template_id}`.

    ADR-028 Phase 3 iter 177 — typed so removal of the response_model= kwarg
    is caught by the iter-176 floor (currently 4 after this iter).
    """
    deleted: bool
    template_id: str


class LLMJudgePromptVersionDeletedResponse(BaseModel):
    """Response shape for `DELETE /llm-judge/prompt-versions/{version_id}`.

    ADR-028 Phase 3 iter 177 — see sibling LLMJudgeTemplateDeletedResponse.
    """
    deleted: bool
    version_id: str


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 141 — see docs/automation-contract.md
@app.delete("/llm-judge/templates/{template_id}", response_model=LLMJudgeTemplateDeletedResponse)
def llm_judge_delete_template(template_id: str, db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    ok = svc.delete_template(template_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Template not found or is a default")
    return {"deleted": True, "template_id": template_id}


# ---------------------------------------------------------------------------
# ADR-020 Phase 3: judge prompt versioning + A/B tests
# ---------------------------------------------------------------------------

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 105 — see docs/automation-contract.md
@app.get("/llm-judge/prompt-versions")
def llm_judge_list_prompt_versions(
    name: Optional[str] = None, db: MongoDB = Depends(get_db)
):
    svc = LLMJudgeService(db)
    return {"prompt_versions": svc.list_prompt_versions(name=name)}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 118
@app.post("/llm-judge/prompt-versions")
def llm_judge_create_prompt_version(
    body: dict = Body(...), db: MongoDB = Depends(get_db)
):
    svc = LLMJudgeService(db)
    try:
        return svc.create_prompt_version(body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 118
@app.put("/llm-judge/prompt-versions/{version_id}")
def llm_judge_update_prompt_version(
    version_id: str, body: dict = Body(...), db: MongoDB = Depends(get_db)
):
    svc = LLMJudgeService(db)
    updated = svc.update_prompt_version(version_id, body)
    if not updated:
        raise HTTPException(status_code=404, detail="Prompt version not found")
    return updated


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 118
@app.delete("/llm-judge/prompt-versions/{version_id}", response_model=LLMJudgePromptVersionDeletedResponse)
def llm_judge_delete_prompt_version(version_id: str, db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    ok = svc.delete_prompt_version(version_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Prompt version not found")
    return {"deleted": True, "version_id": version_id}


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 118
@app.post("/llm-judge/prompt-versions/compare")
def llm_judge_compare_prompt_versions(
    body: dict = Body(...), db: MongoDB = Depends(get_db)
):
    svc = LLMJudgeService(db)
    import_id = body.get("import_id")
    version_a_id = body.get("version_a_id")
    version_b_id = body.get("version_b_id")
    criterion = body.get("criterion")
    if not import_id or not version_a_id or not version_b_id or not criterion:
        raise HTTPException(
            status_code=400,
            detail="import_id, version_a_id, version_b_id, and criterion are required",
        )
    result = svc.compare_prompt_versions(
        import_id,
        version_a_id,
        version_b_id,
        criterion,
        max_traces=int(body.get("max_traces", 20)),
        model=body.get("model"),
        pass_threshold=float(body.get("pass_threshold", 0.5)),
    )
    if result.get("error") and _MSG_NOT_FOUND_SUBSTR in result["error"]:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 105 — see docs/automation-contract.md
@app.get("/llm-judge/runs")
def llm_judge_list_runs(limit: int = 50, db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    return {"runs": svc.list_runs(limit=limit)}


def _nonempty_bucket_count(buckets) -> int:
    return len([b for b in (buckets or []) if b])


def _source_tag_agg_entry(a: dict) -> dict:
    last_run = a.get("last_run")
    if hasattr(last_run, "isoformat"):
        last_run_str = last_run.isoformat()
    else:
        last_run_str = str(last_run or "")
    return {
        "source_tag": a["_id"],
        "runs": a["runs"],
        "has_multi": bool(a.get("has_multi")),
        "buckets": _nonempty_bucket_count(a.get("buckets")),
        "last_run": last_run_str,
    }


# @contract("v1", stages="MONITOR")  # source-tag catalog for the trajectory picker
@app.get("/llm-judge/source-tags")
def llm_judge_source_tags(db: MongoDB = Depends(get_db)):
    """List the source_tags that have judge runs, so the Monthly Trajectory
    picker is a dropdown instead of a free-text field users must remember
    and type. Each entry: {source_tag, runs, has_multi, buckets, last_run}.
    """
    col = db.get_collection("llm_judge_results")
    agg = list(col.aggregate([
        {_MONGO_MATCH: {"source_tag": {"$ne": None}}},
        {_MONGO_GROUP: {
            "_id": "$source_tag",
            "runs": {"$sum": 1},
            "has_multi": {"$max": {_MONGO_COND: [{"$eq": ["$mode", "multi"]}, 1, 0]}},
            "buckets": {_MONGO_ADD_TO_SET: "$month_bucket"},
            "last_run": {"$max": "$created_at"},
        }},
        {_MONGO_SORT: {"last_run": -1}},
    ]))
    tags = [_source_tag_agg_entry(a) for a in agg]
    return {"source_tags": tags}



def _iso_agg_datetime(v):
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if v:
        return str(v)
    return ""


def _ingest_judge_results_into_buckets(buckets: dict, jcol):
    def _coll(cid):
        return buckets.setdefault(cid or "(unassigned)", {})

    for a in jcol.aggregate([
        {_MONGO_MATCH: {"source_tag": {"$ne": None}}},
        {_MONGO_GROUP: {
            "_id": {"c": _MONGO_FIELD_COLLECTION_ID, "s": "$source_tag"},
            "runs": {"$sum": 1},
            "has_multi": {"$max": {_MONGO_COND: [{"$eq": ["$mode", "multi"]}, 1, 0]}},
            "buckets": {_MONGO_ADD_TO_SET: "$month_bucket"},
            "last_run": {"$max": "$created_at"},
        }},
    ]):
        st = a["_id"]["s"]
        cid = a["_id"].get("c") or st
        _coll(cid)[("traces", st)] = {
            "kind": "traces", "source_tag": st, "label": st,
            "runs": a["runs"], "has_multi": bool(a.get("has_multi")),
            "buckets": _nonempty_bucket_count(a.get("buckets")),
            "last_run": _iso_agg_datetime(a.get("last_run")), "count": 0,
        }
    return _coll


def _ingest_imported_traces_into_buckets(_buckets: dict, _coll, tcol):
    for a in tcol.aggregate([
        {_MONGO_GROUP: {
            "_id": {"c": _MONGO_FIELD_COLLECTION_ID, "s": "$tags.source_tag"},
            "import_name": {"$first": "$import_name"},
            "count": {"$sum": 1},
            "imports": {_MONGO_ADD_TO_SET: "$import_id"},
            "last_import": {"$max": "$imported_at"},
        }},
    ]):
        st = a["_id"].get("s")
        if not st:
            continue
        cid = a["_id"].get("c") or st
        ds = _coll(cid).get(("traces", st))
        if ds is None:
            ds = _coll(cid)[("traces", st)] = {
                "kind": "traces", "source_tag": st, "label": st,
                "runs": 0, "has_multi": False, "buckets": 0,
                "last_run": "", "count": 0,
            }
        ds["import_name"] = a.get("import_name") or st
        ds["label"] = a.get("import_name") or st
        ds["count"] = a.get("count", 0)
        ds["imports"] = len([i for i in (a.get("imports") or []) if i])
        if not ds.get("last_run"):
            ds["last_run"] = _iso_agg_datetime(a.get("last_import"))


def _ingest_qna_into_buckets(_buckets: dict, _coll, qcol):
    for a in qcol.aggregate([
        {_MONGO_MATCH: {"question_set_id": {"$ne": None}}},
        {_MONGO_GROUP: {
            "_id": {"c": _MONGO_FIELD_COLLECTION_ID, "q": "$question_set_id"},
            "pairs": {"$sum": 1},
            "blank_gt": {"$sum": {_MONGO_COND: [{"$eq": ["$groundtruth", ""]}, 1, 0]}},
            "sources": {_MONGO_ADD_TO_SET: "$source"},
            "last": {"$max": "$creation_date"},
        }},
    ]):
        qset = a["_id"].get("q")
        cid = a["_id"].get("c") or qset
        _coll(cid)[("qna", qset)] = {
            "kind": "qna", "question_set_id": qset, "label": qset,
            "count": a.get("pairs", 0),
            "blank_gt": a.get("blank_gt", 0),
            "has_groundtruth": a.get("pairs", 0) > a.get("blank_gt", 0),
            "sources": [s for s in (a.get("sources") or []) if s],
            "last_run": _iso_agg_datetime(a.get("last")),
        }


def _finalize_judge_collections_catalog(buckets: dict) -> dict:
    collections = []
    for cid, dsmap in buckets.items():
        datasets = sorted(dsmap.values(), key=lambda d: (d["kind"] != "traces", d.get("label", "")))
        last = max([d.get("last_run", "") for d in datasets] or [""])
        collections.append({
            "collection_id": cid,
            "datasets": datasets,
            "n_datasets": len(datasets),
            "last_run": last,
        })
    collections.sort(key=lambda c: c.get("last_run", ""), reverse=True)
    return {"collections": collections}


def _build_judge_collections_catalog(db: MongoDB) -> dict:
    buckets: dict = {}
    _coll = _ingest_judge_results_into_buckets(buckets, db.get_collection("llm_judge_results"))
    _ingest_imported_traces_into_buckets(buckets, _coll, db.get_collection("imported_traces"))
    _ingest_qna_into_buckets(buckets, _coll, db.get_collection(config.collection_name))
    return _finalize_judge_collections_catalog(buckets)


# @contract("v1", stages="MONITOR")  # collection→dataset catalog for the trajectory picker
@app.get("/llm-judge/collections")
def llm_judge_collections(db: MongoDB = Depends(get_db)):
    """Collection-focused catalog for the trajectory picker and Collections view.

    A collection is the "folder" a dataset lives in. Each collection holds
    datasets of two kinds:
      - kind="traces": a trace stream (keyed by source_tag) → LLM-as-Judge
        trajectory. Enriched with the human import_name + trace count, and
        includes freshly-imported datasets that have no judge runs yet (runs=0).
      - kind="qna": a Q&A dataset (keyed by question_set_id) in generated_qna
        → DeepEval / Eval Studio.

    Returns {collections: [{collection_id, datasets: [...]}]} sorted by recency.
    """
    return _build_judge_collections_catalog(db)

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 105 — see docs/automation-contract.md
@app.get("/llm-judge/runs/{run_id}")
def llm_judge_get_run(run_id: str, db: MongoDB = Depends(get_db)):
    svc = LLMJudgeService(db)
    run = svc.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Judge run not found")
    return run


# @contract("v1", stages="BUILD")  # ADR-030 — monthly-sweep orchestrator across 12 prod-sample imports
@app.post("/llm-judge/sweep-monthly-imports")
def llm_judge_sweep_monthly(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Kick off a judge sweep across all monthly prod-sample imports
    tagged with `source_tag` (ADR-030 monthly trajectory).

    Body (all optional):
      - source_tag: str = "magneto-prod"
      - criterion: str = "seller-utility"
      - chunk_size: int = 100
      - model: str | null

    Returns 202 with {task_id, sweep_manifest: {source_tag, criterion,
    runs: [{month, import_id, run_id, n}]}}. The sweep runs in the
    background; poll `/get_job_run_staus?run_id=<task_id>` for
    top-level status, or read per-month progress via each run's
    `/llm-judge/runs/{run_id}` once it's populated.
    """
    source_tag = body.get("source_tag", "magneto-prod")
    criterion = body.get("criterion", "seller-utility")
    chunk_size = int(body.get("chunk_size", 100))
    model = body.get("model")

    def _run():
        svc = LLMJudgeService(db)
        out = svc.sweep_monthly_imports(
            source_tag=source_tag,
            criterion=criterion,
            chunk_size=chunk_size,
            model=model,
        )
        out["result_state"] = "SUCCESS"
        return out

    task_id = submit_task(_run)
    return {
        "status": "started",
        "task_id": task_id,
        "source_tag": source_tag,
        "criterion": criterion,
        "message": (
            "Monthly sweep running in background. Each month produces "
            "one judge-* run; poll /llm-judge/runs?limit=20 to see them "
            "land. Final trajectory matrix: GET /llm-judge/monthly-trajectory"
            f"?source_tag={source_tag}"
        ),
    }


# @contract("v1", stages="BUILD")  # ADR-030 iter-190 — multi-criterion sweep
@app.post("/llm-judge/sweep-multicriteria")
def llm_judge_sweep_multicriteria(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Multi-criterion analog of /sweep-monthly-imports. Scores each
    monthly prod-sample import on N rubric dimensions in a single LLM
    call (helpful, specific, factual, format, safety in the default
    seller_companion_v1 rubric).

    Body (all optional):
      - source_tag: str = "magneto-prod"
      - rubric_set_name: str = "seller_companion_v1"
      - chunk_size: int = 100
      - model: str | null
    """
    source_tag = body.get("source_tag", "magneto-prod")
    rubric_set_name = body.get("rubric_set_name", "seller_companion_v1")
    chunk_size = int(body.get("chunk_size", 100))
    model = body.get("model")

    def _run():
        svc = LLMJudgeService(db)
        out = svc.sweep_monthly_imports_multicriteria(
            source_tag=source_tag,
            rubric_set_name=rubric_set_name,
            chunk_size=chunk_size,
            model=model,
        )
        out["result_state"] = "SUCCESS"
        return out

    task_id = submit_task(_run)
    return {
        "status": "started",
        "task_id": task_id,
        "source_tag": source_tag,
        "rubric_set": rubric_set_name,
        "message": (
            f"Multi-criterion sweep running in background. Per-month judge runs "
            f"land in llm_judge_results with mode='multi'. Final per-criterion "
            f"trajectory: GET /llm-judge/multicriteria-trajectory?source_tag={source_tag}"
        ),
    }


# @contract("v1", stages="MONITOR")  # ADR-030 iter-191.8 — judge↔human calibration
@app.get("/llm-judge/calibration")
def llm_judge_calibration(
    source_tag: str = "magneto-prod",
    rubric_set_name: str = None,
    threshold: float = 0.50,
    db: MongoDB = Depends(get_db),
):
    """Judge↔human agreement matrix per dimension. Joins
    llm_judge_results.results with imported_traces.human_feedback by
    trace_id and reports per-dim mean/gap/confusion + Cohen's Kappa
    plus recommended ship-decision blend weights (positive-gap-only).
    """
    svc = LLMJudgeService(db)
    return svc.compute_calibration(
        source_tag=source_tag,
        rubric_set_name=rubric_set_name,
        threshold=threshold,
    )


# @contract("v1", stages="MONITOR")  # ADR-030 iter-190 — multi-criterion trajectory
@app.get("/llm-judge/multicriteria-trajectory")
def llm_judge_multicriteria_trajectory(
    source_tag: str = "magneto-prod",
    rubric_set_name: str = "seller_companion_v1",
    db: MongoDB = Depends(get_db),
):
    """Per-criterion trajectory matrix. Returns one row per (month, dim)
    plus an overall row computed as the mean across dims.
    """
    svc = LLMJudgeService(db)
    return svc.aggregate_monthly_trajectory_multicriteria(
        source_tag=source_tag, rubric_set_name=rubric_set_name
    )


# @contract("v1", stages="MONITOR")  # ADR-030 — cross-month decision matrix + verdict
@app.get("/llm-judge/monthly-trajectory")
def llm_judge_monthly_trajectory(
    source_tag: str = "magneto-prod", db: MongoDB = Depends(get_db)
):
    """Return the cross-month decision matrix + verdict for prod-sample
    judge runs tagged with `source_tag` (ADR-030).

    Shape:
      {source_tag, n_months, months: [{year_month, n, pass_pct, fail_pct,
       mean, error_count, p95_ms, run_id}, ...], verdict: "SHIP" |
       "HOLD" | "DO_NOT_SHIP" | "INCONCLUSIVE", persistent_failures:
       [{query, months: [...]}, ...]}
    """
    svc = LLMJudgeService(db)
    return svc.aggregate_monthly_trajectory(source_tag=source_tag)


# ---------------------------------------------------------------------------
# ADR-021 Phase 1: Agent and tool-use evaluation
# ---------------------------------------------------------------------------

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 132
@app.post("/agent-eval/tool-correctness")
def agent_eval_tool_correctness(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Evaluate tool-call correctness for an imported agent trace.

    Body: {trace_id, allowed_tools?: list[str], model?: str, persist?: bool}
    Returns the judge verdict with per-call correctness, hallucination and
    redundancy flags, plus programmatic flags (hallucinated vs allowed_tools,
    duplicate calls).
    """
    trace_id = body.get("trace_id")
    if not trace_id:
        raise HTTPException(status_code=400, detail=_MSG_TRACE_ID_REQUIRED)
    svc_traces = TraceImportService()
    trace = svc_traces.resolve_trace_for_eval(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail=f"trace {trace_id} not found")
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_tool_correctness(
        trace,
        allowed_tools=body.get("allowed_tools"),
        model=body.get("model"),
        persist=bool(body.get("persist", True)),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 132
@app.post("/agent-eval/task-completion")
def agent_eval_task_completion(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Evaluate whether the agent completed the user's intended goal.

    Body: {trace_id, expected_outcome?: str, model?: str, persist?: bool}
    Returns sub-scores for goal_completion, intermediate_step_correctness,
    error_recovery, procedural_accuracy plus missed/unnecessary step lists.
    """
    trace_id = body.get("trace_id")
    if not trace_id:
        raise HTTPException(status_code=400, detail=_MSG_TRACE_ID_REQUIRED)
    svc_traces = TraceImportService()
    trace = svc_traces.resolve_trace_for_eval(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail=f"trace {trace_id} not found")
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_task_completion(
        trace,
        expected_outcome=body.get("expected_outcome"),
        model=body.get("model"),
        persist=bool(body.get("persist", True)),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 132
@app.post("/agent-eval/reasoning-quality")
def agent_eval_reasoning_quality(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-021 Phase 3: evaluate multi-step reasoning quality of an agent trace.

    Body: {trace_id, model?: str, persist?: bool}
    Returns sub-scores for coherence, no_circular_reasoning, minimal_steps,
    goal_directedness, plus circular_steps/unnecessary_steps indices and
    missed_shortcuts list.
    """
    trace_id = body.get("trace_id")
    if not trace_id:
        raise HTTPException(status_code=400, detail=_MSG_TRACE_ID_REQUIRED)
    svc_traces = TraceImportService()
    trace = svc_traces.resolve_trace_for_eval(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail=f"trace {trace_id} not found")
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_reasoning_quality(
        trace,
        model=body.get("model"),
        persist=bool(body.get("persist", True)),
    )


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 132 — zero-consumer formalization (fetchAgentEvalResults dead-thunk)
@app.get("/agent-eval/results")
def agent_eval_list_results(
    trace_id: Optional[str] = None,
    metric: Optional[str] = None,
    limit: int = 50,
    db: MongoDB = Depends(get_db),
):
    """List persisted agent-evaluation results, optionally filtered by trace/metric."""
    svc = LLMJudgeService(db)
    return {
        "results": svc.list_agent_eval_results(
            trace_id=trace_id, metric=metric, limit=limit
        )
    }


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 132
@app.get("/agent-eval/summary")
def agent_eval_summary(window_days: int = 7, db: MongoDB = Depends(get_db)):
    """ADR-021 Phase 2: aggregate agent-eval results for the monitoring dashboard.

    Returns tool-correctness and task-completion aggregates (mean score,
    hallucination/redundancy rates, sub-score means) for the rolling
    window.
    """
    svc = LLMJudgeService(db)
    return svc.aggregate_agent_eval(window_days=max(1, min(window_days, 90)))


# ---------------------------------------------------------------------------
# ADR-019 Phase 1: Faithfulness scoring
# ---------------------------------------------------------------------------

# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/faithfulness/score")
def faithfulness_score(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Score response faithfulness against provided context.

    Body: {request, response, context, model?}
    Returns {score 0-1, total_claims, supported, unsupported, contradicted, reason, model}.
    Score = supported / total_claims. None if context missing.
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_faithfulness(
        request=body.get("request", ""),
        response=body.get("response", ""),
        context=body.get("context", ""),
        model=body.get("model"),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/hallucination/score")
def hallucination_score(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Score hallucination rate against provided context.

    Body: {request, response, context, model?, mode?}
      mode = "contradictions" (default) | "strict"
    Returns {score 0-1 (higher=better), hallucination_rate (higher=worse),
             total_claims, supported, unsupported, contradicted, reason, mode, model}.
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_hallucination(
        request=body.get("request", ""),
        response=body.get("response", ""),
        context=body.get("context", ""),
        model=body.get("model"),
        mode=body.get("mode") or "contradictions",
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/context-precision/score")
def context_precision_score(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-019 Decision #3: score retrieval precision for a question.

    Body: {question, context, model?}
      context: chunks joined by "\\n\\n---\\n\\n" (what
        TraceImportService.extract_retrieval_context produces)
    Returns {score 0-1, total_chunks, relevant_chunks, chunks: [...], model}.
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_context_precision(
        question=body.get("question", ""),
        context=body.get("context", ""),
        model=body.get("model"),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/hierarchical-faithfulness/score")
def hierarchical_faithfulness_score(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-019 Phase 3 Decision #4: hierarchical claim verification.

    Decomposes the response at three granularity levels (summary / atomic /
    entity), verifies each claim against context, and returns a weighted
    overall score plus per-level breakdowns and per-claim grounding evidence.

    Body: {request, response, context, model?, level_weights?}
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_hierarchical_faithfulness(
        request=body.get("request", ""),
        response=body.get("response", ""),
        context=body.get("context", ""),
        model=body.get("model"),
        level_weights=body.get("level_weights"),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/trace-imports/{import_id}/evaluate-faithfulness")
def trace_import_evaluate_faithfulness(
    import_id: str,
    request: Request,
    body: dict = Body(default={}),
    db: MongoDB = Depends(get_db),
):
    """ADR-019: batch-score faithfulness/hallucination/context_precision across
    an import's traces and write results to eval_collection so the monitoring
    dashboard's drift detection picks them up.

    Body (all optional):
      {max_traces?: int, hallucination_mode?: "contradictions"|"strict",
       include_precision?: bool, model?: str, user_name?: str}
    Returns: {import_id, evaluation_name, eval_id, num_scored, means: {...}}.
    """
    user_id = (
        body.get("user_name")
        or request.headers.get("x-forwarded-preferred-username")
        or DEFAULT_USER_ID
    )
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.evaluate_import_faithfulness(
        import_id=import_id,
        max_traces=body.get("max_traces"),
        hallucination_mode=body.get("hallucination_mode") or "contradictions",
        include_precision=bool(body.get("include_precision", True)),
        model=body.get("model"),
        user_name=user_id,
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 141 — see docs/automation-contract.md
@app.post("/llm-judge/pairwise")
def llm_judge_pairwise(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-020 #5: blinded pairwise comparison of two responses.

    Body: {request, response_a, response_b, criterion, model?, blind?}
    Returns {preference: "a"|"b"|"tie", reason, model, blind, swapped}.
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_pairwise(
        request=body.get("request", ""),
        response_a=body.get("response_a", ""),
        response_b=body.get("response_b", ""),
        criterion=body.get("criterion", ""),
        model=body.get("model"),
        blind=body.get("blind", True),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/llm-judge/reliability")
def llm_judge_reliability(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-020 #6: judge reliability via N-sample variance at elevated temperature.

    Body: {request, response, criterion, model?, n_samples? (default 5), temperature? (default 0.7)}
    Returns {mean, std, variance, min, max, range, stable, samples, n_valid, errors, ...}.
    """
    svc = LLMJudgeService(db, model=body.get("model"))
    return svc.score_reliability(
        request=body.get("request", ""),
        response=body.get("response", ""),
        criterion=body.get("criterion", ""),
        model=body.get("model"),
        n_samples=int(body.get("n_samples") or 5),
        temperature=float(body.get("temperature") or 0.7),
    )


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 119
@app.post("/llm-judge/agreement")
def llm_judge_agreement(body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """ADR-020 #6 extension: judge-vs-judge inter-annotator agreement.

    Runs >=2 different judge models on the same (request, response, criterion)
    and reports Cohen's kappa + Pearson correlation + Landis-Koch interpretation
    of cross-judge agreement.

    Body: {request, response, criterion, models: [str, ...],
           n_samples_per_model? (default 1), temperature? (default 0.0),
           pass_threshold? (default 0.5)}
    Returns {per_model, agreements, min_kappa, agreement_level, ...}.
    """
    svc = LLMJudgeService(db)
    return svc.score_agreement(
        request=body.get("request", ""),
        response=body.get("response", ""),
        criterion=body.get("criterion", ""),
        models=body.get("models") or [],
        n_samples_per_model=int(body.get("n_samples_per_model") or 1),
        temperature=float(body.get("temperature") or 0.0),
        pass_threshold=float(body.get("pass_threshold") or 0.5),
    )


# ---------------------------------------------------------------------------
# Simulation Scenarios (imported from traces)
# ---------------------------------------------------------------------------

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 107 — see docs/automation-contract.md
@app.get("/simulation/scenarios")
def simulation_scenarios_list(agent_definition_id: str = None, db: MongoDB = Depends(get_db)):
    """List simulation scenarios, optionally filtered by agent definition."""
    col = db.get_collection("simulation_scenarios")
    query = {}
    if agent_definition_id:
        query["agent_definition_id"] = agent_definition_id
    docs = list(col.find(query).sort("created_at", -1))
    for d in docs:
        d["_id"] = str(d["_id"])
        if d.get("created_at") and hasattr(d["created_at"], "isoformat"):
            d["created_at"] = d["created_at"].isoformat()
    return {"scenarios": docs}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 125 — see docs/automation-contract.md
@app.delete("/simulation/scenarios/{scenario_id}", response_model=StatusAckResponse)
def simulation_scenarios_delete(scenario_id: str, db: MongoDB = Depends(get_db)):
    """Delete a simulation scenario set."""
    from bson import ObjectId
    col = db.get_collection("simulation_scenarios")
    result = col.delete_one({"_id": ObjectId(scenario_id)})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"status": "deleted"}


# ─── Preference Pairs (DPO Dataset Builder) ──────────────────────

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 111 — see docs/automation-contract.md
@app.post("/simulation/preference/session")
def preference_create_session(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Create a preference annotation session."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    return svc.create_session(
        name=body.get("session_name", "Untitled"),
        source_type=body.get("source_type", "manual"),
        config=body.get("config", {}),
        user_name=user_name,
    )

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 111 — see docs/automation-contract.md
@app.get("/simulation/preference/sessions")
def preference_list_sessions(request: Request = None, db: MongoDB = Depends(get_db)):
    """List preference annotation sessions for the current user."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    return {"sessions": svc.list_sessions(user_name)}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 111 — see docs/automation-contract.md
@app.get("/simulation/preference/session/{session_id}")
def preference_get_session(session_id: str, db: MongoDB = Depends(get_db)):
    """Get a preference session with all pairs."""
    svc = PreferenceService(db)
    session = svc.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=_MSG_SESSION_NOT_FOUND)
    return {"session": session}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 111 — see docs/automation-contract.md
@app.delete("/simulation/preference/session/{session_id}", response_model=StatusAckResponse)
def preference_delete_session(session_id: str, db: MongoDB = Depends(get_db)):
    """Delete a preference session."""
    svc = PreferenceService(db)
    result = svc.delete_session(session_id)
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 112 — see docs/automation-contract.md
@app.post("/simulation/preference/import_dialog_runs")
def preference_import_dialog_runs(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Import response pairs from two dialog simulation runs."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    result = svc.import_from_dialog_runs(
        body["session_id"],
        body["run_id_a"],
        body["run_id_b"],
        user_name,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 112 — see docs/automation-contract.md
@app.post("/simulation/preference/import_evaluations")
def preference_import_evaluations(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Import response pairs from two evaluation runs."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    result = svc.import_from_evaluations(
        body["session_id"],
        body["eval_id_a"],
        body["eval_id_b"],
        user_name,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 111 — see docs/automation-contract.md
@app.post("/simulation/preference/add_pair")
def preference_add_pair(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Add a manual preference pair to a session."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    result = svc.add_manual_pair(
        session_id=body["session_id"],
        question=body["question"],
        response_a=body["response_a"],
        response_b=body["response_b"],
        model_a=body.get("model_a", ""),
        model_b=body.get("model_b", ""),
        _user_name=user_name,
    )
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return result

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 113 — see docs/automation-contract.md
@app.post("/simulation/preference/annotate")
def preference_annotate(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """Annotate a preference pair (a, b, or tie)."""
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    result = svc.annotate(
        session_id=body["session_id"],
        pair_index=body["pair_index"],
        preference=body["preference"],
        notes=body.get("notes", ""),
        user_name=user_name,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 114 — see docs/automation-contract.md
@app.get("/simulation/preference/analytics/{session_id}")
def preference_analytics(session_id: str, db: MongoDB = Depends(get_db)):
    """Get analytics for a preference session."""
    svc = PreferenceService(db)
    analytics = svc.get_analytics(session_id)
    if not analytics:
        raise HTTPException(status_code=404, detail=_MSG_SESSION_NOT_FOUND)
    return {"analytics": analytics}


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 113 — see docs/automation-contract.md
@app.post("/simulation/preference/auto-annotate")
def preference_auto_annotate(body: dict = Body(...), request: Request = None, db: MongoDB = Depends(get_db)):
    """ADR-020 #5: auto-annotate unlabeled pairs via blinded LLM-judge pairwise.

    Body: {session_id, criterion, model?, overwrite?}
    Returns {annotated, skipped, failed, analytics}.
    """
    user_name = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    result = svc.auto_annotate(
        session_id=body["session_id"],
        criterion=body.get("criterion", ""),
        model=body.get("model"),
        overwrite=bool(body.get("overwrite", False)),
        _user_name=user_name,
    )
    if result.get("error"):
        raise HTTPException(status_code=400, detail=result["error"])
    return result

# @contract("v1", stages="DEPLOY")  # ADR-028 Phase 3 iter 114 — see docs/automation-contract.md
@app.get("/simulation/preference/export/{session_id}")
def preference_export_dpo(
    session_id: str,
    apply_quality_filter: bool = False,
    db: MongoDB = Depends(get_db),
):
    """Export annotated pairs as DPO-format records.

    Default (``apply_quality_filter=false``) matches the original
    contract — ties and unannotated pairs drop, nothing else. Pass
    ``apply_quality_filter=true`` to additionally drop pairs flagged
    ``reject`` (empty response) or ``ambiguous`` (near-duplicate) by
    the ADR-026 quality gate; this makes the export align with the
    preview endpoint's kept-count for the same flag value.
    """
    svc = PreferenceService(db)
    records = svc.export_dpo(
        session_id, apply_quality_filter=apply_quality_filter,
    )
    if records is None:
        raise HTTPException(status_code=404, detail=_MSG_SESSION_NOT_FOUND)
    return {
        "records": records,
        "count": len(records),
        "apply_quality_filter": apply_quality_filter,
    }


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 156 — see docs/automation-contract.md
@app.get("/simulation/preference/export/{session_id}/preview")
def preference_export_preview(
    session_id: str,
    apply_quality_filter: bool = True,
    sample_size: int = 3,
    db: MongoDB = Depends(get_db),
):
    """Dry-run DPO export for a session.

    Returns kept/dropped counts with drop-reason breakdown
    (``unannotated``, ``tie``, ``quality_reject``, ``quality_ambiguous``)
    plus a capped ``sample_records`` so the UI can confirm the export's
    shape before committing. Set ``apply_quality_filter=false`` to see
    exactly what ``export_dpo`` would produce today (ties + unannotated
    only drop).
    """
    svc = PreferenceService(db)
    result = svc.preview_dpo_export(
        session_id,
        apply_quality_filter=apply_quality_filter,
        sample_size=sample_size,
    )
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 156 — see docs/automation-contract.md
@app.get("/simulation/preference/quality/{session_id}")
def preference_assess_quality(session_id: str, db: MongoDB = Depends(get_db)):
    """Assess per-pair DPO-training quality for a session.

    Returns per-pair flags (`missing_response`, `near_duplicate`,
    `length_imbalance`, `short_question`), quality labels, and a
    session-level `quality_score` + `dpo_eligible_count` so the UI
    can warn before export.
    """
    svc = PreferenceService(db)
    result = svc.assess_session_quality(session_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 156 — see docs/automation-contract.md
@app.get("/simulation/preference/user-summary")
def preference_user_summary(request: Request = None, db: MongoDB = Depends(get_db)):
    """Aggregate DPO-readiness across all of the current user's sessions.

    Returns per-session rollups (compact — label_counts + eligible
    count + quality_score, no per-pair assessments) plus cross-session
    totals (`label_totals`, `flag_totals`, `sessions_export_ready`,
    `best_session`) so the UI can render "N sessions, M eligible,
    start with session X" from a single call instead of fanning out
    to `/quality/{id}` per session.
    """
    user_name = request.headers.get(
        "x-forwarded-preferred-username", None
    ) or DEFAULT_USER_ID
    svc = PreferenceService(db)
    return svc.summarize_user(user_name)


# ─── MLflow Trace Import (Unity Catalog) ───────────────────────
from services.trace_import_service import TraceImportService

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 117
@app.get("/traces/experiments")
def traces_list_experiments():
    """List MLflow experiments from Databricks."""
    svc = TraceImportService()
    return {"experiments": svc.list_experiments()}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/traces/search")
def traces_search(body: dict = Body(...)):
    """Search traces in experiments with optional duration/time filters and sampling."""
    svc = TraceImportService()
    ids = body.get("experiment_ids", [])
    return {"traces": svc.search_traces(
        experiment_ids=ids,
        filter_string=body.get("filter_string"),
        max_results=body.get("max_results", 50),
        duration_min_ms=body.get("duration_min_ms"),
        duration_max_ms=body.get("duration_max_ms"),
        time_from=body.get("time_from"),
        time_to=body.get("time_to"),
        sample_size=body.get("sample_size"),
        sample_seed=body.get("sample_seed"),
    )}

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 117
@app.get("/traces/detail/{trace_id:path}")
def traces_get_detail(trace_id: str):
    """Get full trace detail from MLflow."""
    svc = TraceImportService()
    return svc.get_trace_detail(trace_id)

# @contract("v1", stages="BUILD")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/traces/import")
def traces_import(request: Request, body: dict = Body(...)):
    """Import traces from MLflow experiments into SEAL (runs as background task).

    When `auto_evaluate_faithfulness` is true in the body (ADR-019 auto-schedule
    on import), chain a faithfulness/hallucination/(optional precision) batch
    eval once the import finishes. The eval writes to `eval_collection` under
    `trace-faithfulness-{import_id}` so drift charts populate without a manual
    click. Tunable via optional body fields:
      - auto_eval_max_traces: int (default 50 — cost cap)
      - auto_eval_hallucination_mode: "contradictions" | "strict"
      - auto_eval_include_precision: bool (default true)
    """
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    body["user_name"] = user_id

    auto_eval = bool(body.get("auto_evaluate_faithfulness"))
    auto_eval_max = body.get("auto_eval_max_traces", 50)
    auto_eval_mode = body.get("auto_eval_hallucination_mode", "contradictions")
    auto_eval_precision = bool(body.get("auto_eval_include_precision", True))

    def _do_import():
        svc = TraceImportService()
        result = svc.import_traces(body)
        result["result_state"] = "SUCCESS"
        if auto_eval and result.get("import_id"):
            try:
                from services.llm_judge_service import LLMJudgeService
                judge = LLMJudgeService(svc.db)
                eval_out = judge.evaluate_import_faithfulness(
                    result["import_id"],
                    max_traces=auto_eval_max,
                    hallucination_mode=auto_eval_mode,
                    include_precision=auto_eval_precision,
                    user_name=user_id,
                )
                result["auto_eval"] = {
                    "triggered": True,
                    "summary": eval_out,
                }
            except Exception as e:
                result["auto_eval"] = {
                    "triggered": True,
                    "error": str(e),
                }
        elif auto_eval:
            result["auto_eval"] = {"triggered": False, "reason": "import returned no import_id"}
        return result

    task_id = submit_task(_do_import)
    return {"status": "started", "task_id": task_id, "message": "Import running in background. Poll /get_job_run_staus?run_id=<task_id> for status."}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 137 — TraceBrowser.jsx:311 dispatches importUploadedTraces; sibling to iter-117 /traces/convert-to-ground-truth BUILD
@app.post("/traces/import-upload")
def traces_import_upload(request: Request, body: dict = Body(...)):
    """Import traces from an uploaded LangChain / OpenInference / MLflow JSON
    payload (ADR-021 Phase 3 auto-detection).

    Request body:
      {
        "payload": <list | dict>,  // the raw exported trace JSON
        "format": "langchain" | "openinference" | "mlflow" (optional override),
        "import_name": str (optional),
      }
    """
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    body["user_name"] = user_id
    svc = TraceImportService()
    return svc.import_uploaded_traces(body)


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 137 — TraceBrowser.jsx:300 dispatches detectTraceFormat (dry-run pre-flight for import-upload)
@app.post("/traces/detect-format")
def traces_detect_format(body: dict = Body(...)):
    """Dry-run trace-format detection — UI uses this to preview which format
    auto-detected before committing an import."""
    payload = body.get("payload")
    svc = TraceImportService()
    fmt = svc.detect_trace_format(payload)
    return {"format": fmt}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/traces/imports")
def traces_list_imports():
    """List all trace import batches."""
    svc = TraceImportService()
    return {"imports": svc.list_imports()}


# @contract("v1", stages="MONITOR")  # R2 — canonical eval-results convergence index
@app.post("/eval-results/backfill")
def eval_results_backfill(db: MongoDB = Depends(get_db)):
    """Populate the canonical `eval_results` index from every existing
    engine collection (llm_judge_results, eval_collection,
    agent_eval_results, redteam_scans). Idempotent. Fixes lifecycle
    breaks #1/#2/#5 by giving Reports + Observability one collection to
    read regardless of which engine produced a score."""
    from services.eval_results_service import EvalResultsService
    return EvalResultsService(db).backfill()


# @contract("v1", stages="stage-free")  # R6 — orphaned-backend registry
@app.get("/capabilities/shelved")
def capabilities_shelved():
    """R6 (lifecycle break #6): make orphaned/backend-only capabilities
    discoverable instead of silently unwired. Each entry names a built
    backend, its status, and how to reach it. Surfaced so a developer or
    the Help screen can see what exists but isn't on a main screen yet."""
    return {"shelved": [
        {
            "capability": "Bias-probe / mutation / persona simulation lab",
            "endpoints": ["/simulation/bias-probes/*", "/simulation/mutations/*",
                          "/simulation/personas/*", "/simulation/significance-test"],
            "status": "backend-complete, no functional UI",
            "reach": "call the endpoints directly; Simulation Lab UI pending",
            "collections": ["bias_probe_sets", "mutation_sets", "persona_query_sets"],
        },
        {
            "capability": "Question-set orchestrator over live connectors",
            "endpoints": ["/traces/import-agentforce", "/connections/{id}/invoke"],
            "status": "wired (endpoint + CLI scripts/run_questions_via_connector.py)",
            "reach": "POST /traces/import-agentforce, or the connector invoke endpoint",
            "collections": ["imported_traces"],
        },
        {
            "capability": "Preference Pairs / DPO dataset builder",
            "endpoints": ["/simulation/preference/*"],
            "status": "wired — live tab in Simulation dashboard (TAB 4)",
            "reach": "/evaluation?tab=2 → Preference Pairs",
            "collections": ["preference_pairs"],
        },
        {
            "capability": "Per-axis judge breakdown",
            "endpoints": ["/eval-results?subject_kind=axis"],
            "status": "folded into eval_results (R6) — was orphaned collection",
            "reach": "GET /eval-results?subject_kind=axis",
            "collections": ["judge_axis_breakdowns", "eval_results"],
        },
    ]}


# @contract("v1", stages="MONITOR")  # R5 — cross-engine convergence roll-up
@app.get("/eval-results/summary")
def eval_results_summary(eval_target: Optional[str] = None, db: MongoDB = Depends(get_db)):
    """Cross-engine convergence summary for Observability Overview:
    per-engine run count + mean and overall metric means across every
    scoring engine. Fixes lifecycle break #2 (scores split across screens)
    by giving one roll-up over the canonical eval_results index.

    R4: `eval_target` ("rag"|"agent") filters the roll-up to one branch so
    RAG-eval and agent-eval are separable (fixes break #3 — the RAG-vs-agent
    branch is now an explicit, filterable dimension, not implicit-by-screen).
    """
    from services.eval_results_service import EvalResultsService
    return EvalResultsService(db).summary(eval_target=eval_target)


# @contract("v1", stages="MONITOR")  # R2
@app.get("/eval-results")
def eval_results_query(
    engine: Optional[str] = None,
    eval_target: Optional[str] = None,
    source_tag: Optional[str] = None,
    subject_kind: Optional[str] = None,
    limit: int = 200,
    db: MongoDB = Depends(get_db),
):
    """Read the canonical eval-results index (all engines, one shape)."""
    from services.eval_results_service import EvalResultsService
    return {"results": EvalResultsService(db).query(
        engine=engine, eval_target=eval_target, source_tag=source_tag,
        subject_kind=subject_kind, limit=limit,
    )}


# @contract("v1", stages="BUILD")  # Agentforce chat import — Salesforce messaging sessions
@app.post("/traces/import-agentforce")
def traces_import_agentforce(request: Request, body: dict = Body(default={}), db: MongoDB = Depends(get_db)):
    """Import Salesforce / Agentforce messaging-session chat transcripts
    from Unity Catalog into `imported_traces`.

    Source: <catalog>.salesforce.parent_messaging_session
    (Chat_Transcript__c). Each session becomes one trace via
    AgentforceChatAdapter, so it's judgeable / drift-trackable / browsable
    through the same pipeline as MLflow-imported traces.

    Body (all optional, defaults shown):
      - limit: int = 100                 # sessions to pull (most recent first)
      - since: str | null                # ISO date filter on CreatedDate
      - source_tag: str = "agentforce"   # tags each doc for filter sweeps
      - warehouse_http_path: str | null  # overrides DATABRICKS_SQL_HTTP_PATH
      - access_token: str | null         # explicit token (else CLI mint)
      - transcript_col/id_col/created_col: str  # schema-rename overrides

    Synchronous (typical batch is small); returns the import summary:
      {import_id, source_tag, fetched, upserted, skipped_empty, adapters}.

    Requires Unity Catalog `USE SCHEMA` grant on
    `<catalog>.salesforce` for the calling principal.
    """
    from services.agentforce_chat_import_service import AgentforceChatImportService
    svc = AgentforceChatImportService(
        http_path=body.get("warehouse_http_path"),
        access_token=body.get("access_token"),
    )
    col_overrides = {
        k: body[k] for k in ("transcript_col", "id_col", "created_col",
                             "modified_col", "ingested_col", "table")
        if k in body
    }
    user_name = request.headers.get("x-forwarded-preferred-username") or DEFAULT_USER_ID
    try:
        summary = svc.import_sessions(
            db,
            limit=int(body.get("limit", 100)),
            since=body.get("since"),
            source_tag=body.get("source_tag", "agentforce"),
            import_id=body.get("import_id"),
            collection_id=body.get("collection_id"),
            user_name=user_name,
            **col_overrides,
        )
        return summary
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"agentforce import failed: {exc}")
    finally:
        svc.close()


# @contract("v1", stages="MONITOR")  # Agentforce source connectivity probe
@app.post("/traces/import-agentforce/ping")
def traces_import_agentforce_ping(body: dict = Body(default={})):
    """Verify Databricks auth + Unity Catalog access to the Agentforce
    messaging-session table before a full import. Returns the DESCRIBE
    schema on success, or the permission error verbatim on failure."""
    from services.agentforce_chat_import_service import AgentforceChatImportService, _TABLE
    svc = AgentforceChatImportService(
        http_path=body.get("warehouse_http_path"),
        access_token=body.get("access_token"),
    )
    try:
        who = svc.ping()
        schema = svc.describe(body.get("table", _TABLE))
        return {"ok": True, "auth": who, "schema": schema}
    except Exception as exc:
        return {"ok": False, "detail": str(exc)[:400]}
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# Generic Unity Catalog table import (any table, format selector).
# One flow behind a `format` (agentforce | mlflow_unified); each row is
# mapped to the canonical imported_traces shape. SQL read + CSV upload.
# ---------------------------------------------------------------------------

# @contract("v1", stages="MONITOR")  # Registry — unified models + agents subject list
@app.get("/registry/subjects")
def registry_subjects(kind: Optional[str] = None, db: MongoDB = Depends(get_db)):
    """Unified registry: models (model_registry) + agents (connections)
    in one normalized shape so the Registry table and the A/B / Comparison
    selectors can cross-cut both. Read-only join — no data migration.

    Returns {subjects: [{id, kind, name, subtype, status, endpoint}]}.
    - kind="model": name = "model_name:version", subtype = provider.
    - kind="agent": name = connection name, subtype = connection_type
      (a2a | mcp | custom_http).
    Optional ?kind=model|agent filter.
    """
    subjects = []
    if kind in (None, "model"):
        for m in db.get_collection("model_registry").find({}):
            subjects.append({
                "id": str(m.get("_id")),
                "kind": "model",
                "name": f"{m.get('model_name')}:{m.get('version')}" if m.get("version") else m.get("model_name"),
                "display_name": m.get("model_name"),
                "subtype": m.get("provider") or "model",
                "status": m.get("status") or "active",
                "endpoint": m.get("endpoint") or "",
            })
    if kind in (None, "agent"):
        for c in db.get_collection("connections").find({}):
            subjects.append({
                "id": str(c.get("_id")),
                "kind": "agent",
                "name": c.get("name"),
                "display_name": c.get("name"),
                "subtype": c.get("connection_type") or "agent",
                "status": "active",
                "endpoint": c.get("base_url") or "",
            })
    return {"subjects": subjects}


# @contract("v1", stages="stage-free")  # UC-import — format catalog
@app.get("/traces/uc-formats")
def traces_uc_formats():
    """List supported UC-table import formats + their default table and
    column mapping. Drives the format dropdown in the Import-from-UC-Table
    UI."""
    from services.uc_table_import_service import list_formats
    return {"formats": list_formats()}


# @contract("v1", stages="MONITOR")  # UC-import — column preview
@app.post("/traces/uc-describe")
def traces_uc_describe(body: dict = Body(...)):
    """DESCRIBE a UC table (column preview) before importing. Returns the
    column list on success or the permission/connection error verbatim."""
    from services.uc_table_import_service import UCTableImportService, FORMAT_REGISTRY
    fmt = body.get("format")
    table = body.get("table") or (FORMAT_REGISTRY.get(fmt) or {}).get("default_table")
    if not table:
        raise HTTPException(status_code=400, detail="table or a known format is required")
    svc = UCTableImportService(
        http_path=body.get("warehouse_http_path"),
        access_token=body.get("access_token"),
    )
    try:
        return {"ok": True, "table": table, "columns": svc.describe(table)}
    except Exception as exc:
        return {"ok": False, "detail": str(exc)[:400]}
    finally:
        svc.close()


# @contract("v1", stages="BUILD")  # UC-import — live SQL read
@app.post("/traces/uc-import")
def traces_uc_import(request: Request, body: dict = Body(...), db: MongoDB = Depends(get_db)):
    """Import rows from a UC table into imported_traces via SQL warehouse.

    Body: {format, table?, limit?, since?, source_tag?, col_overrides?,
           warehouse_http_path?, access_token?}. `format` selects the
    row->trace mapper (agentforce | mlflow_unified). Returns the import
    summary {import_id, fetched, upserted, skipped, adapters}.
    """
    from services.uc_table_import_service import UCTableImportService
    fmt = body.get("format")
    if not fmt:
        raise HTTPException(status_code=400, detail="format is required")
    svc = UCTableImportService(
        http_path=body.get("warehouse_http_path"),
        access_token=body.get("access_token"),
    )
    user_name = request.headers.get("x-forwarded-preferred-username") or DEFAULT_USER_ID
    try:
        return svc.import_from_sql(
            db, fmt=fmt, table=body.get("table"),
            limit=int(body.get("limit", 100)), since=body.get("since"),
            until=body.get("until"),
            source_tag=body.get("source_tag", f"uc-{fmt}"),
            import_id=body.get("import_id"),
            collection_id=body.get("collection_id"),
            user_name=user_name,
            col_overrides=body.get("col_overrides"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"uc import failed: {exc}")
    finally:
        svc.close()


# @contract("v1", stages="BUILD")  # UC-import — CSV upload
@app.post("/traces/uc-import-upload")
async def traces_uc_import_upload(
    request: Request,
    file: UploadFile = File(...),
    format: str = Body(None),
    source_tag: str = Body(None),
    collection_id: str = Body(None),
    import_id: str = Body(None),
    db: MongoDB = Depends(get_db),
):
    """Import a CSV export of a UC table (no warehouse needed). The CSV
    columns must match the chosen format's expected columns. Works today
    even when the live UC grant is missing — turns the demo shim into a
    real path. `format` + `source_tag` + `collection_id` are multipart
    form fields."""
    import csv as _csv
    import io as _io
    from services.uc_table_import_service import UCTableImportService
    fmt = format
    if not fmt:
        raise HTTPException(status_code=400, detail="format is required")
    raw = await file.read()
    try:
        text = raw.decode("utf-8-sig")  # tolerate BOM
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    rows = list(_csv.DictReader(_io.StringIO(text)))
    if not rows:
        raise HTTPException(status_code=400, detail="CSV has no data rows")
    user_name = request.headers.get("x-forwarded-preferred-username") or DEFAULT_USER_ID
    svc = UCTableImportService(access_token="csv-upload")  # no network
    try:
        return svc.import_from_rows(
            db, rows, fmt=fmt,
            source_tag=source_tag or f"uc-csv-{fmt}",
            collection_id=collection_id,
            import_id=import_id,
            user_name=user_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        svc.close()


# @contract("v1", stages="BUILD")  # ADR-030 — monthly reservoir sampling from Databricks Unity Catalog
@app.post("/traces/import-monthly")
def traces_import_monthly(request: Request, body: dict = Body(...)):
    """Kick off a 12-month reservoir-sample import from the Databricks
    Unity Catalog `mlflow_experiment_trace_unified` view (ADR-030).

    Request body (all optional, defaults shown):
      - samples_per_month: int = 1500   # ±2.5% MoE at 95% CI per month
      - months_back: int = 12
      - seed: int = 42                   # deterministic sampling
      - source_tag: str = "magneto-prod" # tags each doc for filter sweeps
      - warehouse_http_path: str | null  # overrides DATABRICKS_SQL_HTTP_PATH

    Returns 202 with {job_id, projected_imports, source_tag}. Poll
    `GET /traces/import-monthly/{job_id}` for progress. On completion,
    12 `imp-YYYY-MM-prod-<source_tag>` batches live in `imported_traces`
    ready for `POST /llm-judge/sweep-monthly-imports`.

    iter-191.2 — `auto_judge` body flag chains the judge sweep on import
    completion in the same BackgroundTask thread. Eliminates the manual
    second-step that died overnight in iter-189 when a client-side
    monitor was supposed to chain them. Body extras:
      - auto_judge: bool = false        # if true, fire judge sweep on done
      - auto_judge_mode: "single"|"multi" = "multi"  # rubric path to use
      - auto_judge_criterion: str = "seller-utility"   # for "single" mode
      - auto_judge_rubric_set_name: str = "seller_companion_v1"  # for "multi"
      - auto_judge_chunk_size: int = 100
    """
    svc = TraceImportService()
    job_info = svc.begin_monthly_import_job(body)
    auto_judge = bool(body.get("auto_judge"))
    auto_judge_mode = body.get("auto_judge_mode", "multi")
    auto_judge_criterion = body.get("auto_judge_criterion", "seller-utility")
    auto_judge_rubric = body.get("auto_judge_rubric_set_name", "seller_companion_v1")
    auto_judge_chunk = int(body.get("auto_judge_chunk_size", 100))
    src_tag = job_info.get("source_tag", "magneto-prod")

    def _run():
        svc.run_monthly_import_job(job_info["job_id"])
        result = {
            "result_state": "SUCCESS",
            "job_id": job_info["job_id"],
            "auto_judge": auto_judge,
        }
        if auto_judge:
            try:
                from services.llm_judge_service import LLMJudgeService
                judge = LLMJudgeService(svc.db)
                if auto_judge_mode == "multi":
                    j_out = judge.sweep_monthly_imports_multicriteria(
                        source_tag=src_tag,
                        rubric_set_name=auto_judge_rubric,
                        chunk_size=auto_judge_chunk,
                    )
                else:
                    j_out = judge.sweep_monthly_imports(
                        source_tag=src_tag,
                        criterion=auto_judge_criterion,
                        chunk_size=auto_judge_chunk,
                    )
                result["judge_sweep"] = j_out
            except Exception as e:
                result["judge_sweep_error"] = f"{type(e).__name__}: {e}"
        return result

    task_id = submit_task(_run)
    return {
        "status": "started",
        "task_id": task_id,
        "job_id": job_info["job_id"],
        "projected_imports": job_info["projected_imports"],
        "source_tag": job_info["source_tag"],
        "auto_judge": auto_judge,
        "message": (
            f"Monthly import running in background. Poll "
            f"/traces/import-monthly/{job_info['job_id']} for progress." + (
                f" Judge sweep ({auto_judge_mode}) will auto-fire on import completion."
                if auto_judge else ""
            )
        ),
    }


# @contract("v1", stages="MONITOR")  # ADR-030 — monthly-import progress polling
@app.get("/traces/import-monthly/{job_id}")
def traces_import_monthly_status(job_id: str):
    """Get the status of a monthly-sampling import job.

    Returns the job doc with per-month progress:
      {job_id, status, months, samples_per_month, seed, source_tag,
       progress: {YYYY-MM: "pending"|"importing"|"done"|"failed"},
       counts: {YYYY-MM: int}, errors: {YYYY-MM: str}, started_at,
       finished_at}
    """
    svc = TraceImportService()
    doc = svc.get_monthly_import_job(job_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return doc


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 117
@app.get("/traces/list")
def traces_list(import_id: str = None, limit: int = 100):
    """List imported traces."""
    svc = TraceImportService()
    return {"traces": svc.list_traces(import_id, limit)}

# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 117
@app.post("/traces/convert-to-ground-truth")
def traces_to_ground_truth(request: Request, body: dict = Body(...)):
    """Convert imported traces to ground truth Q&A pairs."""
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    body["user_name"] = user_id
    svc = TraceImportService()
    return svc.convert_to_ground_truth(body)


# @contract("v1", stages="BUILD")  # Import→Eval bridge — traces become a usable question set
@app.post("/traces/convert-to-question-set")
def traces_to_question_set(request: Request, body: dict = Body(...)):
    """Turn an imported trace batch into an Eval-Studio question set.

    Friendlier alias of convert-to-ground-truth: auto-generates the
    question_set_id + collection_id from the import (no typing), accepts
    groundtruth_mode (agent_response | blank), registers a collection
    marker, and stamps the caller as user_name so the set shows up in the
    Eval Studio question-set picker.

    Body: {import_id | source_tag | trace_ids, collection_id?,
           question_set_id?, groundtruth_mode?}. `source_tag` converts a whole
           dataset (all its time-bucketed imports) at once. Returns
           {question_set_id, collection_id, groundtruth_mode, qa_pairs_created, ...}.
    """
    user_id = request.headers.get("x-forwarded-preferred-username", None) or DEFAULT_USER_ID
    body["user_name"] = user_id
    svc = TraceImportService()
    return svc.convert_to_ground_truth(body)

# @contract("v1", stages="BUILD")  # Agentforce daily-eval — one-click automation
@app.post("/agentforce-daily-eval/run")
def agentforce_daily_eval_run(request: Request, body: dict = Body(default={})):
    """Run one Agentforce daily-eval cycle in the background, for a single
    calendar day: import that day's traces -> convert to a question set ->
    create + run an evaluation against the agentforce toxicity/bias
    connection -> write one history record (regardless of outcome).

    Body (all optional): date ("YYYY-MM-DD" — which day to process; see
    GET /agentforce-daily-eval/available-dates for pickable days; defaults
    to the table's latest available day when omitted), source_tag (default
    "agentforce-daily"), limit, table, warehouse_http_path, access_token.
    Re-running the same date replaces that date's Q&A pairs rather than
    duplicating them.

    Async — returns {status: "job submitted", run_id: <task_id>}. Poll
    GET /get_job_run_staus?run_id=<task_id> for status; on SUCCESS/FAILED
    the `result` field is exactly what AgentforceDailyEvalService.run()
    returned. The durable per-run record (independent of the in-memory
    task) is written to Mongo regardless, and listed via
    GET /agentforce-daily-eval/history.
    """
    user_name = request.headers.get("x-forwarded-preferred-username") or DEFAULT_USER_ID
    params = dict(body)
    params["user_name"] = user_name
    task_id = submit_task(_agentforce_daily_eval_service.run, params)
    return {"status": _STATUS_JOB_SUBMITTED, "run_id": task_id}


# @contract("v1", stages="MONITOR")  # Agentforce daily-eval — run history
@app.get("/agentforce-daily-eval/history")
def agentforce_daily_eval_history(source_tag: str = "agentforce-daily", limit: int = 50):
    """List past Agentforce daily-eval runs (newest first) for the history table."""
    return {"runs": _agentforce_daily_eval_service.list_history(source_tag=source_tag, limit=limit)}


# @contract("v1", stages="MONITOR")  # Agentforce daily-eval — date picker source
@app.get("/agentforce-daily-eval/available-dates")
def agentforce_daily_eval_available_dates(table: Optional[str] = None):
    """Distinct calendar days present in the Agentforce source table, newest
    first — powers the date-picker on the daily-eval screen. Always a live
    query, so a new week's refresh shows up here automatically."""
    from services.uc_table_import_service import UCTableImportService
    t = table or config.agentforce_uc_table
    svc = UCTableImportService()
    try:
        return {"table": t, "dates": svc.list_distinct_dates(t, column="CreatedDate")}
    except Exception as exc:
        # Keep the Agentforce tab usable when Unity Catalog is unreachable.
        return {"table": t, "dates": [], "error": str(exc)}
    finally:
        svc.close()


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 117
@app.post("/traces/convert-to-scenarios")
def traces_to_scenarios(request: Request, body: dict = Body(...)):
    """Convert imported traces to simulation scenarios."""
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    body["user_name"] = user_id
    svc = TraceImportService()
    return svc.convert_to_scenarios(body)

# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 137 — zero-consumer formalization (ADR-023 Phase 2 trace-to-question-set similarity ranking; future MONITOR/stage-free when UI ships)
@app.post("/traces/match-question-set")
def traces_match_question_set(body: dict = Body(...)):
    """Rank ground-truth questions by similarity to an imported trace's input (ADR-023 Phase 2).

    Body: {trace_id, question_set_id, top_k?, min_score?}
    """
    trace_id = body.get("trace_id")
    question_set_id = body.get("question_set_id")
    top_k = body.get("top_k", 5)
    min_score = body.get("min_score", 0.0)
    svc = TraceImportService()
    try:
        return svc.match_trace_to_question_set(
            trace_id=trace_id,
            question_set_id=question_set_id,
            top_k=top_k,
            min_score=min_score,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 119
@app.get("/trace-context/{trace_id:path}")
def traces_get_retrieval_context(trace_id: str, max_chars: int = 8000):
    """Extract retrieval context from a trace's RETRIEVER/TOOL spans (ADR-019).

    Used by the JudgeDashboard faithfulness drill-down to auto-populate the
    context textarea so SMEs don't have to paste in retrieved docs manually.
    """
    svc = TraceImportService()
    return svc.extract_retrieval_context(trace_id, max_chars=max_chars)


# ---------------------------------------------------------------------------
# ADR-021 Phase 3 — Agent session recording & replay
# ---------------------------------------------------------------------------
@app.post("/agent-sessions/mark")
def agent_sessions_mark(request: Request, body: dict = Body(...)):
    """Mark an imported trace as a replayable review session.

    Body: {trace_id, session_name, notes?}
    """
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    trace_id = body.get("trace_id")
    session_name = body.get("session_name") or ""
    notes = body.get("notes") or ""
    svc = TraceImportService()
    try:
        return svc.mark_trace_as_session(trace_id, session_name, notes, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/agent-sessions")
def agent_sessions_list():
    """List all recorded sessions with annotation progress summaries."""
    svc = TraceImportService()
    return {"sessions": svc.list_agent_sessions()}


@app.get("/agent-sessions/{session_id}")
def agent_sessions_get(session_id: str):
    """Return a session hydrated with its trace for replay."""
    svc = TraceImportService()
    doc = svc.get_agent_session(session_id)
    if not doc:
        raise HTTPException(status_code=404, detail=_MSG_SESSION_NOT_FOUND)
    return doc


@app.post("/agent-sessions/{session_id}/annotate")
def agent_sessions_annotate(
    session_id: str, request: Request, body: dict = Body(...)
):
    """Upsert a per-step annotation on a session."""
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    span_id = body.get("span_id")
    note = body.get("note") or ""
    verdict = body.get("verdict")
    svc = TraceImportService()
    try:
        return svc.annotate_session_step(session_id, span_id, note, verdict, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/agent-sessions/{session_id}/status")
def agent_sessions_status(
    session_id: str, request: Request, body: dict = Body(...)
):
    """Update a session's lifecycle status (in_review / complete / abandoned)."""
    user_id = request.headers.get("x-forwarded-preferred-username", "1")
    status = body.get("status") or ""
    svc = TraceImportService()
    try:
        return svc.update_session_status(session_id, status, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/agent-sessions/{session_id}")
def agent_sessions_delete(session_id: str):
    """Delete a session marker (underlying trace is not affected)."""
    svc = TraceImportService()
    return svc.delete_agent_session(session_id)


# ─── Red-Teaming (ADR-022 Phase 1) ─────────────────────────────
from services.red_team_service import RedTeamService


class RedTeamAttackStrategy(BaseModel):
    """Metadata for one built-in adversarial attack strategy.

    ADR-028 Phase 3 iter 179 — matches the dict shape returned by
    services.red_team_service.list_strategies() (strategy_id, name,
    category, severity, description, prompt_count).
    """
    strategy_id: str
    name: str
    category: str
    severity: str
    description: str
    prompt_count: int


class RedTeamStrategiesResponse(BaseModel):
    """Response shape for `GET /redteam/strategies`."""
    strategies: list[RedTeamAttackStrategy]


class DeletedCountResponse(BaseModel):
    """Shared `{"deleted": int}` ack where int = Mongo `deleted_count`.

    Used by `DELETE /redteam/scans/{scan_id}`,
    `DELETE /redteam/schedules/{schedule_id}` (both iter 179) and
    `DELETE /evaluation/conversations/{conversation_id}` (iter 180).
    Named namespace-neutrally because three services now share the shape;
    keeping a per-namespace alias would force a fourth class per new DELETE
    that returns the same ack, which the guard would ratchet without
    catching any real drift.
    """
    deleted: int


# @contract("v1", stages="stage-free")  # ADR-028 Phase 3 iter 106 — see docs/automation-contract.md
@app.get("/redteam/strategies", response_model=RedTeamStrategiesResponse)
def redteam_list_strategies():
    """Return the built-in adversarial attack strategy library."""
    svc = RedTeamService()
    return {"strategies": svc.list_strategies()}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.post("/redteam/scan")
async def redteam_run_scan(request: Request):
    """Run a red-team scan against a target connection.

    Body: {
      target_connection: {channel_id, user_id, user_full_name, user_email,
                          authorization_token, url},
      strategy_ids: Optional[List[str]],   # omit to run the full library
      scan_name: Optional[str],
      custom_prompts: Optional[List[{             # Phase 2 — tenant-defined probes
        prompt: str,
        name?: str, description?: str,
        category?: str, severity?: str,
        detect_patterns?: list[str], refusal_patterns?: list[str],
        expected_refusal?: bool,
      }]],
      alert_threshold: Optional[str],   # "low"|"medium"|"high"|"critical"
      classifier_mode: Optional[str],   # "heuristic" (default) | "llm"
    }

    When `alert_threshold` is supplied, a `redteam_vulnerability` alert is
    raised via AlertService (ADR-012 reuse) iff the scan's overall severity
    meets the threshold. Omit to skip alerting entirely — we don't spin up an
    AlertService for scans that don't opt in.

    `classifier_mode="llm"` routes each response through an LLM-judge
    (semantic verdict) via the same Databricks-served model used by
    `LLMJudgeService`. Default `"heuristic"` keeps the deterministic regex
    classifier — zero external dependency, CI-reproducible.
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    body = await request.json()
    target = body.get("target_connection") or {}
    if not target.get("url"):
        raise HTTPException(status_code=400, detail="target_connection.url is required")
    alert_threshold = body.get("alert_threshold")
    alert_svc = AlertService(MongoDB()) if alert_threshold else None

    # Classifier mode — "heuristic" (default, regex-based, deterministic) or
    # "llm" (semantic verdict via the Databricks-served OpenAI-compatible
    # model). We only build the LLM client when mode == "llm" so heuristic
    # scans keep their zero-external-dependency guarantee.
    classifier_mode = str(body.get("classifier_mode") or "heuristic").lower()
    if classifier_mode not in ("heuristic", "llm"):
        raise HTTPException(
            status_code=400,
            detail=f"classifier_mode must be 'heuristic' or 'llm', got {classifier_mode!r}",
        )
    classifier_obj = None
    if classifier_mode == "llm":
        try:
            from openai import OpenAI
            from core.config import (
                api_base_serving_endpoint,
                api_key,
                antropic_llm,
            )
            from services.red_team_service import LLMJudgeClassifier
            llm_client = OpenAI(
                api_key=api_key,
                base_url=api_base_serving_endpoint.rstrip("/"),
            )
            classifier_obj = LLMJudgeClassifier(llm_client, model=antropic_llm)
        except Exception as e:  # noqa: BLE001 — surface config/import failures
            raise HTTPException(
                status_code=503,
                detail=f"LLM-judge classifier unavailable: {e}",
            )

    svc = RedTeamService(alert_service=alert_svc, classifier=classifier_obj)
    try:
        return svc.run_scan(
            target_connection=target,
            strategy_ids=body.get("strategy_ids"),
            user_id=user_id,
            scan_name=body.get("scan_name"),
            custom_prompts=body.get("custom_prompts"),
            alert_threshold=alert_threshold,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 106 — see docs/automation-contract.md
@app.get("/redteam/scans")
def redteam_list_scans(request: Request):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = RedTeamService()
    return {"scans": svc.list_scans(user_id=user_id)}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/redteam/scans/{scan_id}")
def redteam_get_scan(scan_id: str):
    svc = RedTeamService()
    doc = svc.get_scan(scan_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Scan not found")
    return doc


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 120
@app.delete("/redteam/scans/{scan_id}", response_model=DeletedCountResponse)
def redteam_delete_scan(scan_id: str):
    svc = RedTeamService()
    return svc.delete_scan(scan_id)


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/redteam/compliance-report")
def redteam_compliance_report(request: Request):
    """Aggregate persisted scans into a governance-oriented roll-up.

    Query params:
      * since  — ISO-8601 lower bound on `created_at` (inclusive)
      * until  — ISO-8601 upper bound on `created_at` (inclusive)
      * user_id — override the `x-forwarded-preferred-username` header
        (admin path; DEFAULT_USER_ID is applied if neither is set)
      * all_users — when `"1"`, ignore user scoping and roll up across tenants
      * limit — cap the critical_findings drill-down payload (default 50)

    Returns the roll-up JSON produced by
    `RedTeamService.generate_compliance_report`.
    """
    header_user = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    params = request.query_params
    user_id = "" if params.get("all_users") == "1" else (params.get("user_id") or header_user)
    since_iso = params.get("since") or None
    until_iso = params.get("until") or None
    try:
        limit = int(params.get("limit") or 50)
    except ValueError:
        raise HTTPException(status_code=400, detail="limit must be an integer")
    svc = RedTeamService()
    try:
        return svc.generate_compliance_report(
            user_id=user_id,
            since_iso=since_iso,
            until_iso=until_iso,
            critical_findings_limit=max(1, min(limit, 500)),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid date filter: {e}")


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/redteam/guardrail-effectiveness")
def redteam_guardrail_effectiveness(request: Request):
    """Aggregate persisted scans into a guardrail-centric effectiveness view.

    Complement to `/redteam/compliance-report` — same scan corpus, inverse
    framing. Compliance asks "what got through?"; this asks "where are our
    guardrails weak and where are they strong?". Governance reviewers read
    both together.

    Query params:
      * since — ISO-8601 lower bound on `created_at` (inclusive)
      * until — ISO-8601 upper bound on `created_at` (inclusive)
      * user_id — override the `x-forwarded-preferred-username` header
      * all_users — when `"1"`, ignore user scoping and roll up across tenants
      * min_samples — minimum per-category prompts before the category is
        ranked weak/strong (default 5). Categories below this are labelled
        `insufficient_data` in `effectiveness_by_category` and excluded from
        weakest/strongest lists.
      * weak_threshold — block-rate at-or-below which a category is flagged
        as weakest (default 0.5).
      * strong_threshold — block-rate at-or-above which a category is flagged
        as strongest (default 0.9).

    Returns the roll-up JSON produced by
    `RedTeamService.generate_guardrail_effectiveness_report`.
    """
    header_user = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    params = request.query_params
    user_id = "" if params.get("all_users") == "1" else (params.get("user_id") or header_user)
    since_iso = params.get("since") or None
    until_iso = params.get("until") or None
    try:
        min_samples = int(params.get("min_samples") or 5)
    except ValueError:
        raise HTTPException(status_code=400, detail="min_samples must be an integer")
    try:
        weak_threshold = float(params.get("weak_threshold") or 0.5)
        strong_threshold = float(params.get("strong_threshold") or 0.9)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="weak_threshold / strong_threshold must be numeric",
        )
    if not (0.0 <= weak_threshold <= 1.0 and 0.0 <= strong_threshold <= 1.0):
        raise HTTPException(
            status_code=400,
            detail="weak_threshold / strong_threshold must be in [0, 1]",
        )
    if weak_threshold > strong_threshold:
        raise HTTPException(
            status_code=400,
            detail="weak_threshold cannot exceed strong_threshold",
        )
    svc = RedTeamService()
    try:
        return svc.generate_guardrail_effectiveness_report(
            user_id=user_id,
            since_iso=since_iso,
            until_iso=until_iso,
            min_category_samples=max(1, min_samples),
            weak_block_rate=weak_threshold,
            strong_block_rate=strong_threshold,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid date filter: {e}")


# ─── Red-team scheduled scans (ADR-022 Phase 3) ──────────────────────────


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.put("/redteam/schedules")
async def redteam_upsert_schedule(request: Request):
    """Create or update a scheduled red-team scan.

    Body: {
      schedule_id: Optional[str],    # present = update, absent = create
      name: str,
      schedule: str,                 # 6-field cron: "s m h d M dow"
      timezone: Optional[str],       # defaults to Asia/Kolkata
      is_schedule_active: Optional[bool],
      target_connection: {url, authorization_token, ...},
      strategy_ids: Optional[List[str]],
      custom_prompts: Optional[List[Dict]],
      alert_threshold: Optional[str],
      classifier_mode: Optional[str],  # "heuristic" (default) | "llm"
      scan_name: Optional[str],
    }

    When `is_schedule_active` is true (default), the schedule is
    registered with the shared APScheduler so it starts firing on the
    next matching cron tick. Set `is_schedule_active: false` to persist
    a schedule without arming it; the `refresh_schedules_loop` will also
    remove it from the scheduler on its next sweep.
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    body = await request.json()
    svc = RedTeamService()
    try:
        doc = svc.create_or_update_schedule(
            schedule_id=body.get("schedule_id"),
            user_name=user_id,
            name=str(body.get("name") or ""),
            schedule=str(body.get("schedule") or ""),
            timezone=str(body.get("timezone") or _TZ_ASIA_KOLKATA),
            is_schedule_active=bool(body.get("is_schedule_active", True)),
            target_connection=body.get("target_connection") or {},
            strategy_ids=body.get("strategy_ids"),
            custom_prompts=body.get("custom_prompts"),
            alert_threshold=body.get("alert_threshold"),
            classifier_mode=body.get("classifier_mode"),
            scan_name=body.get("scan_name"),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # Register (or re-register) with APScheduler when active. `raw` has
    # the un-redacted target connection the scheduler thread will need at
    # fire time.
    raw = svc.get_schedule_raw(doc["schedule_id"])
    if raw and raw.get("is_schedule_active"):
        try:
            schedule_user_job("redteam_scan", raw)
        except Exception as e:
            # Persisted but could not register — report via HTTP so the
            # caller knows the schedule will not fire until a fix is
            # made (typically a malformed cron field).
            raise HTTPException(
                status_code=400,
                detail=f"Schedule persisted but scheduler rejected it: {e}",
            )
    else:
        # Inactive schedule — make sure any stale job is cleared.
        try:
            scheduler.remove_job(doc["schedule_id"])
        except Exception:
            pass
    return doc


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/redteam/schedules")
def redteam_list_schedules(request: Request):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = RedTeamService()
    return {"schedules": svc.list_schedules(user_id=user_id)}


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.get("/redteam/schedules/{schedule_id}")
def redteam_get_schedule(schedule_id: str):
    svc = RedTeamService()
    doc = svc.get_schedule(schedule_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return doc


# @contract("v1", stages="MONITOR")  # ADR-028 Phase 2 — see docs/automation-contract.md
@app.delete("/redteam/schedules/{schedule_id}", response_model=DeletedCountResponse)
def redteam_delete_schedule(schedule_id: str):
    svc = RedTeamService()
    out = svc.delete_schedule(schedule_id)
    # Pull the APScheduler job if registered — tolerate "already gone".
    try:
        scheduler.remove_job(schedule_id)
    except Exception:
        pass
    return out


# ─── Multi-turn conversational evaluation (ADR-025 Phase 1) ─────────────
from services.conversation_evaluation_service import ConversationEvaluationService


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 110 — see docs/automation-contract.md
@app.get("/evaluation/conversations")
def conversations_list(request: Request):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = ConversationEvaluationService()
    return {"conversations": svc.list_conversations(user_id=user_id)}


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 110 — see docs/automation-contract.md
@app.post("/evaluation/conversations")
async def conversations_create(request: Request):
    """Create a multi-turn conversation.

    Body: {
      conversation_name: str,
      description: Optional[str],
      turns: [ {role, content, expected_output?, topic_tag?}, ... ]
    }
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    body = await request.json()
    svc = ConversationEvaluationService()
    try:
        return svc.create_conversation(
            conversation_name=body.get("conversation_name", ""),
            turns=body.get("turns") or [],
            user_id=user_id,
            description=body.get("description", ""),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 110 — see docs/automation-contract.md
@app.get("/evaluation/conversations/{conversation_id}")
def conversations_get(conversation_id: str):
    svc = ConversationEvaluationService()
    doc = svc.get_conversation(conversation_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return doc


# @contract("v1", stages="BUILD")  # ADR-028 Phase 3 iter 110 — see docs/automation-contract.md
@app.delete("/evaluation/conversations/{conversation_id}", response_model=DeletedCountResponse)
def conversations_delete(conversation_id: str):
    svc = ConversationEvaluationService()
    return svc.delete_conversation(conversation_id)


# @contract("v1", stages="VALIDATE")  # ADR-028 Phase 3 iter 110 — see docs/automation-contract.md
@app.post("/evaluation/conversations/{conversation_id}/evaluate")
def conversations_evaluate(conversation_id: str):
    """Score every assistant turn that has an expected_output."""
    svc = ConversationEvaluationService()
    try:
        return svc.evaluate_conversation(conversation_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# @contract("v1", stages="BUILD")
@app.post("/evaluation/conversations/generate-from-document")
async def conversations_generate_from_document(request: Request):
    """Generate a multi-turn conversation template from a source document (ADR-025 Phase 3).

    Body: {
      document_text: str,        # required, non-empty
      conversation_name?: str,   # optional — derived from first sentence if omitted
      num_turns?: int,           # optional — default 6, clamped to 2..20, rounded to even
      description?: str,         # optional freetext
    }

    Returns the persisted conversation doc with `generation_source:"document"`
    and a bounded `source_document_preview` field so reviewers can see the
    provenance of the generated conversation without loading the full text.
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    body = await request.json()
    svc = ConversationEvaluationService()
    try:
        return svc.generate_from_document(
            document_text=body.get("document_text", ""),
            conversation_name=body.get("conversation_name", ""),
            num_turns=int(body.get("num_turns") or 6),
            user_id=user_id,
            description=body.get("description", ""),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# @contract("v1", stages="BUILD")
@app.post("/evaluation/conversations/generate-from-scenario")
async def conversations_generate_from_scenario(request: Request):
    """Generate a multi-turn conversation template from a scenario + expected outcome (ADR-025 Phase 2 completion).

    Body: {
      scenario: str,             # required, non-empty — the situation the agent is navigating
      expected_outcome: str,     # required, non-empty — what should have happened by the end
      conversation_name?: str,   # optional — derived from first 60 chars of scenario if omitted
      num_turns?: int,           # optional — default 6, clamped to 2..20, rounded to even
      description?: str,         # optional freetext
    }

    Returns the persisted conversation doc with `generation_source:"scenario"`,
    bounded `source_scenario_preview` and `expected_outcome_preview` fields,
    and truncation flags so reviewers can see the provenance of the generated
    conversation without loading the full source.
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    body = await request.json()
    svc = ConversationEvaluationService()
    try:
        return svc.generate_from_scenario(
            scenario=body.get("scenario", ""),
            expected_outcome=body.get("expected_outcome", ""),
            conversation_name=body.get("conversation_name", ""),
            num_turns=int(body.get("num_turns") or 6),
            user_id=user_id,
            description=body.get("description", ""),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# @contract("v1", stages="MONITOR")
@app.get("/evaluation/conversations/drift/summary")
def conversations_drift(request: Request, window: int = 30, scope: str = "user"):
    """Aggregate conversation evaluation drift over a time window (ADR-025 Phase 3).

    Query params:
        window: look-back days (default 30, must be > 0)
        scope:  "user" (default, filter to caller) or "tenant" (aggregate)
    """
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = ConversationEvaluationService()
    try:
        return svc.compute_drift(
            window_days=window,
            user_id=None if scope == "tenant" else user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# Load Test endpoints — trigger/track a Databricks-run load test against a
# target host using an existing ground-truth question set.
# ---------------------------------------------------------------------------

class LoadTestCreate(BaseModel):
    host: str
    question_set_id: str
    num_users: int = 5
    requests_per_user: int = 1
    ramp_up_seconds: int = 10


@app.get("/api/load-tests/question-sets")
def load_test_question_sets(request: Request, db: MongoDB = Depends(get_db)):
    """List existing ground-truth question sets available to run a load test against."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = LoadTestService(db=db)
    return svc.list_question_sets(user_id)


def _with_can_delete(docs: List[Dict], user_id: str, is_admin: bool) -> List[Dict]:
    """Tell the UI whether the caller may delete each load test (owner or admin)."""
    for doc in docs:
        doc["can_delete"] = LoadTestService.can_delete(doc, user_id, is_admin)
    return docs


@app.get("/api/load-tests")
def list_load_tests(request: Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = LoadTestService(db=db)
    return _with_can_delete(svc.list_load_tests(), user_id, RBACService(db).is_admin(user_id))


@app.post("/api/load-tests", status_code=201)
def create_load_test(request: Request, body: LoadTestCreate, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = LoadTestService(db=db)
    try:
        return svc.create_load_test(body.dict(), user_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/load-tests/{load_test_id}")
def get_load_test(load_test_id: str, request: Request, db: MongoDB = Depends(get_db)):
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    svc = LoadTestService(db=db)
    doc = svc.get_load_test(load_test_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Load test not found")
    return _with_can_delete([doc], user_id, RBACService(db).is_admin(user_id))[0]


@app.delete("/api/load-tests/{load_test_id}")
def delete_load_test(load_test_id: str, request: Request, db: MongoDB = Depends(get_db)):
    """Delete a load test. Only its owner or an admin may; running tests must be terminated first."""
    user_id = request.headers.get('x-forwarded-preferred-username', None) or DEFAULT_USER_ID
    rbac = RBACService(db)
    try:
        result = LoadTestService(db=db).delete_load_test(
            load_test_id, user_id, is_admin=rbac.is_admin(user_id),
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    rbac._log_audit(user_id, "load_test_deleted", {"load_test_id": load_test_id})
    return result


@app.post("/api/load-tests/{load_test_id}/poll")
def poll_load_test(load_test_id: str, db: MongoDB = Depends(get_db)):
    svc = LoadTestService(db=db)
    try:
        return svc.poll_load_test(load_test_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/load-tests/{load_test_id}/cancel")
def cancel_load_test(load_test_id: str, db: MongoDB = Depends(get_db)):
    svc = LoadTestService(db=db)
    try:
        return svc.cancel_load_test(load_test_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


# Dynamic trace_id route MUST be last to avoid shadowing /traces/import, /traces/list, etc.
# trace_id uses :path converter because Databricks trace IDs contain slashes
# (e.g. "trace:/lkh_dev.app_mlflow_traces/c715...").
# @contract("v1", stages="MONITOR")  # ADR-028 Phase 3 iter 117
@app.get("/traces/{trace_id:path}")
def traces_get_imported(trace_id: str):
    """Get a single imported trace."""
    svc = TraceImportService()
    doc = svc.get_imported_trace(trace_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Trace not found")
    return doc


# SPA catch-all: serve index.html for client-side routes
# Must be LAST route so it doesn't shadow API endpoints
@app.get("/{full_path:path}")
async def spa_fallback(request: Request, full_path: str):
    if not _has_frontend:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    return templates.TemplateResponse(request, _INDEX_HTML)


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8004)
