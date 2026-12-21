"""Pure Python replacement for Jobs/run_evaluation.ipynb.

Runs evaluation: fetches questions from MongoDB, calls connection APIs,
scores responses via Databricks deepeval_metrics endpoint, writes results back.
"""

import json
import time
import uuid
import asyncio
import requests
import pandas as pd
import numpy as np
from datetime import datetime
from typing import Any, Dict, List, Optional
from bson import ObjectId
from pymongo import UpdateOne
import websockets

from core import config
from core.mongo_db import MongoDB


def _blank_topic_name(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    text = str(value).strip()
    return text == "" or text.lower() == "nan"


def _topic_number_keys(number) -> list:
    if number is None or isinstance(number, bool):
        return []
    keys = [number]
    try:
        as_int = int(number)
    except (TypeError, ValueError):
        return keys
    keys.extend([as_int, str(as_int)])
    return keys


def overlay_topics_from_questions(db, question_set_id, rows) -> None:
    """Fill a blank evaluation-row topic from the current question set.

    Updates ``rows`` in place and returns nothing. A topic already stored on
    the evaluation row is left as it is. Questions and scores are not changed.
    Completed runs pick up topics that were added on ``generated_qna`` after
    the run finished.
    """
    if db is None or not question_set_id or not rows:
        return
    questions = list(
        db.get_collection(config.collection_name).find(
            {"question_set_id": question_set_id},
            {"question": 1, "question_number": 1, "topic_name": 1, "_id": 0},
        )
    )
    by_number = {}
    by_question = {}
    for question in questions:
        topic = question.get("topic_name")
        if _blank_topic_name(topic):
            continue
        topic = str(topic).strip()
        for key in _topic_number_keys(question.get("question_number")):
            by_number.setdefault(key, topic)
        text = question.get("question")
        if isinstance(text, str) and text.strip():
            by_question.setdefault(text, topic)

    for row in rows:
        if not isinstance(row, dict) or not _blank_topic_name(row.get("topic_name")):
            continue
        topic = None
        for key in _topic_number_keys(row.get("question_number")):
            topic = by_number.get(key)
            if topic:
                break
        if not topic:
            topic = by_question.get(row.get("question"))
        if topic:
            row["topic_name"] = topic


# Eval Studio connection for Agentforce trace question sets: score stored agent
# responses for toxicity + bias via deepeval_metrics_new (no live agent call).
AGENTFORCE_TOXICITY_BIAS_CONNECTION = "agentforce_evaluation_calculate_toxicity&bias"
_FRIENDLY_CHATBOT_FALLBACK = (
    "It's your friendly chatbot, please help me to rephrase the question"
)

# One evaluation = one Mongo document, and every response/result row gets
# $push-ed into it (see _collect_evaluation_responses / _score_and_persist_
# evaluation below). A few hundred Agentforce transcripts at full length can
# push that single document past MongoDB's 16MB BSON limit, so long text
# fields are capped before they're written (the full, untruncated text is
# still what gets sent to the judge/metrics endpoint — only storage is capped).
_MAX_STORED_FIELD_CHARS = 8_000

# Websocket frame type carrying the agent's JSON payload.
_MSG_TYPE_TEXT_JSON = "text/json"
# Answer stored when a request is cancelled. Keep the "error occured,"
# prefix: other code detects failed answers by it.
_ERR_CANCELLED_ANSWER = "error occured,cancelled"


def _truncate_stored_text(value):
    if isinstance(value, str) and len(value) > _MAX_STORED_FIELD_CHARS:
        return value[:_MAX_STORED_FIELD_CHARS] + "... [truncated]"
    return value


def _is_blank_value(v) -> bool:
    """True if v is None, NaN, or an empty/whitespace string. Matches the
    nested _blank() used in the scoring loop; hoisted so the pre-run
    groundtruth guard can share it."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return True
    return isinstance(v, str) and not v.strip()


def _resolve_metrics_type(request_types: list, is_agentforce_eval: bool) -> str:
    if is_agentforce_eval:
        return "agentforce_safety"
    if not request_types:
        return "accuracy"
    first = request_types[0]
    if first == "bias":
        return "bias"
    if first == "toxic":
        return "toxicity"
    return "accuracy"


def _blank_groundtruth_guard(
    cursor: list,
    is_agentforce_eval: bool,
    question_set_id: str,
) -> Optional[dict]:
    """Return an error payload when every row lacks usable groundtruth."""
    if not cursor:
        return None
    non_blank = [d for d in cursor if not _is_blank_value(d.get("groundtruth"))]
    if non_blank:
        return None
    mode = (cursor[0].get("groundtruth_mode") or "").lower()
    src = (cursor[0].get("source") or "").lower()
    steer = (
        "Reconvert traces with groundtruth_mode='agent_response' "
        "(Use agent response as groundtruth) so each row has the "
        "Agentforce reply to score."
    )
    if is_agentforce_eval:
        return {
            "status": "error",
            "error": (
                "This Agentforce question set has no stored agent responses. "
                f"{steer}"
            ),
            "question_set_id": question_set_id,
        }
    if mode == "blank" or "trace" in src:
        return {
            "status": "error",
            "error": (
                "This question set has no groundtruth (converted from traces "
                "in 'blank' mode). DeepEval metrics need reference answers — "
                "use the LLM-as-Judge path (Observability → Judge Runs, or the "
                "'Score with judge' action on the import) which scores without "
                "groundtruth. To use DeepEval, reconvert with groundtruth_mode="
                "'agent_response' or add reference answers via SME review."
            ),
            "question_set_id": question_set_id,
        }
    return None


def _first_metric_frame(eval_results: dict) -> Optional[pd.DataFrame]:
    for df in eval_results.values():
        if df is not None:
            return df
    return None


def _merge_metric_result_frames(
    merged_df: pd.DataFrame,
    eval_results: dict,
) -> pd.DataFrame:
    """Bring each metric's score column onto ``merged_df``.

    Joins on ``_row_id`` (a stable 1..N row index carried alongside the data,
    not on the question/response/groundtruth text) — Agentforce transcripts
    often repeat identical or blank text across rows, and a text-based join
    turns into a many-to-many match that duplicates rows and leaves stray
    NaN/NaT in unrelated columns for the unmatched combinations.
    """
    for metric, df in eval_results.items():
        if df is None or df.equals(merged_df):
            continue
        if "_row_id" not in df.columns or "_row_id" not in merged_df.columns:
            print(f"Skipping merge for metric '{metric}': missing _row_id")
            continue
        try:
            merged_df = merged_df.merge(
                df[["_row_id", metric]], on="_row_id", how="left"
            )
        except Exception as e:
            print(f"Failed to merge metric '{metric}': {e}")
    return merged_df


# ``gtm_model`` is stored only when the user picked a model.
# ``response_time_ms`` is the measured GTM call duration, including the default run.
# Both are stripped before deepeval scoring so the metrics request stays the same.
_GTM_RESULT_COLUMNS = ("gtm_model", "response_time_ms")
_GTM_QUALITY_FIELDS = (
    "bias",
    "toxicity",
    "answer_correctness",
    "answer_relevancy",
    "answer_semantic_similarity",
    "accuracy_correctness_deepeval",
)


def resolve_gtm_model(model: Optional[str]) -> Optional[str]:
    """Return a model name to send, or None when this run should stay as today.

    A blank value means the payload is unchanged. A name must be in
    ``config.gtm_companion_models``.
    """
    if model is None:
        return None
    text = str(model).strip()
    if not text:
        return None
    allowed = tuple(getattr(config, "gtm_companion_models", ()) or ())
    if text not in allowed:
        raise ValueError(f"Unknown GTM Companion model: {text}")
    return text


def resolve_success_model(model: Optional[str]) -> Optional[str]:
    """Same as `resolve_gtm_model`, validated against `config.success_companion_models`."""
    if model is None:
        return None
    text = str(model).strip()
    if not text:
        return None
    allowed = tuple(getattr(config, "success_companion_models", ()) or ())
    if text not in allowed:
        raise ValueError(f"Unknown Success Companion model: {text}")
    return text


def resolve_deal_model(model: Optional[str]) -> Optional[str]:
    """Same as `resolve_gtm_model`, validated against `config.deal_companion_models`."""
    if model is None:
        return None
    text = str(model).strip()
    if not text:
        return None
    allowed = tuple(getattr(config, "deal_companion_models", ()) or ())
    if text not in allowed:
        raise ValueError(f"Unknown Deal Companion model: {text}")
    return text


def build_gtm_companion_payload(question: str, model: Optional[str] = None) -> dict:
    """WebSocket body for one GTM Companion question.

    ``model`` is added only when the caller passed one. A normal evaluation
    keeps the payload that GTM Companion already receives.
    """
    payload = {
        "conversation_id": str(uuid.uuid4()),
        "message_id": str(uuid.uuid4()),
        "temperature": 0.0,
        "agentic_flag": False,
        "isWorkflow": False,
        "stream": True,
        "messages": [{"role": "user", "content": question}],
    }
    if model:
        payload["model"] = model
    return payload


def gtm_result_fields(model: Optional[str], elapsed_ms: Optional[float]) -> dict:
    """Fields saved on one GTM result row.

    A blank model leaves the row as a default run. The elapsed value is the
    wall-clock duration of that question's GTM call, saved either way.
    """
    fields = {}
    if model:
        fields["gtm_model"] = model
    if elapsed_ms is not None:
        fields["response_time_ms"] = round(float(elapsed_ms), 1)
    return fields


def metrics_frame_without_gtm_fields(input_df: pd.DataFrame) -> pd.DataFrame:
    """Copy of the scoring frame without per-run GTM comparison columns."""
    # Endpoint provenance columns (rag_source, rag_request, ...) are kept on
    # the stored rows but are not metric inputs.
    provenance = [c for c in input_df.columns if str(c).startswith("rag_") and c != "rag_response"]
    return input_df.drop(columns=list(_GTM_RESULT_COLUMNS) + provenance, errors="ignore")


def _gtm_question_key(row: dict):
    number = row.get("question_number")
    if number is not None:
        return ("n", number)
    return ("q", row.get("question"))


def _quality_snapshot(row: dict) -> dict:
    return {field: row.get(field) for field in _GTM_QUALITY_FIELDS}


def compare_gtm_model_runs(result_batches: list) -> dict:
    """Line up the latest run of each of the two most recent GTM models.

    Batches from a normal evaluation (no ``gtm_model``) are skipped, so a
    default run still shows in the usual results table and is left out of
    this comparison.
    """
    tagged = []
    for batch in result_batches or []:
        if not isinstance(batch, list) or not batch:
            continue
        model = next(
            (
                row.get("gtm_model")
                for row in batch
                if isinstance(row, dict) and row.get("gtm_model")
            ),
            None,
        )
        if model:
            tagged.append((model, batch))

    chosen = []
    seen = set()
    for model, batch in reversed(tagged):
        if model in seen:
            continue
        seen.add(model)
        chosen.append((model, batch))
        if len(chosen) == 2:
            break
    chosen.reverse()

    if len(chosen) < 2:
        return {
            "model_a": chosen[0][0] if chosen else None,
            "model_b": None,
            "rows": [],
        }

    (model_a, batch_a), (model_b, batch_b) = chosen
    by_key_b = {
        _gtm_question_key(row): row
        for row in batch_b
        if isinstance(row, dict)
    }
    rows = []
    for row in batch_a:
        if not isinstance(row, dict):
            continue
        other = by_key_b.get(_gtm_question_key(row), {})
        rows.append(
            {
                "question_number": row.get("question_number"),
                "question": row.get("question"),
                "answer_a": row.get("rag_response"),
                "answer_b": other.get("rag_response"),
                "time_ms_a": row.get("response_time_ms"),
                "time_ms_b": other.get("response_time_ms"),
                "quality_a": _quality_snapshot(row),
                "quality_b": _quality_snapshot(other),
            }
        )
    return {"model_a": model_a, "model_b": model_b, "rows": rows}


async def _fetch_one_gtm_response(
    service, sem, idx: int, question: str, user_name: str, model: Optional[str] = None,
    should_stop=None,
):
    async with sem:
        if should_stop and should_stop():
            return idx, _ERR_CANCELLED_ANSWER, None
        started = time.perf_counter()
        try:
            answer = await asyncio.wait_for(
                service._fetch_gtm_companion_response(question, user_name, model=model),
                timeout=service.GTM_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            answer = f"error occured,timed out after {service.GTM_TIMEOUT_SECONDS}s"
        except Exception as e:
            answer = f"error occured,{e}"
        elapsed_ms = (time.perf_counter() - started) * 1000
        return idx, answer, elapsed_ms


async def _retry_gtm_error_responses(
    service,
    targets,
    user_name: str,
    results: Dict[int, str],
    times: Dict[int, float],
    model: Optional[str] = None,
    should_stop=None,
):
    sem = asyncio.Semaphore(service.GTM_CONCURRENCY)
    for attempt in range(1, service.GTM_RESPONSE_RETRIES + 1):
        if should_stop and should_stop():
            break
        bad = [
            (idx, question)
            for idx, question in targets
            if service._is_gtm_error_response(results.get(idx, ""))
        ]
        if not bad:
            break
        print(
            f"Retrying {len(bad)}/{len(targets)} GTM error/timeout responses "
            f"(attempt {attempt}/{service.GTM_RESPONSE_RETRIES})"
        )
        await asyncio.sleep(service.GTM_RETRY_DELAY_SECONDS)
        if should_stop and should_stop():
            break
        retry_pairs = await asyncio.gather(
            *[
                _fetch_one_gtm_response(service, sem, i, q, user_name, model, should_stop)
                for i, q in bad
            ],
        )
        for idx, answer, elapsed_ms in retry_pairs:
            results[idx] = answer
            if elapsed_ms is not None:
                times[idx] = elapsed_ms
    return results, times


async def _gather_gtm_responses(
    service, targets, user_name: str, model: Optional[str] = None, should_stop=None,
):
    sem = asyncio.Semaphore(service.GTM_CONCURRENCY)
    initial = await asyncio.gather(
        *[
            _fetch_one_gtm_response(service, sem, i, q, user_name, model, should_stop)
            for i, q in targets
        ],
    )
    results: Dict[int, str] = {}
    times: Dict[int, float] = {}
    for idx, answer, elapsed_ms in initial:
        results[idx] = answer
        if elapsed_ms is not None:
            times[idx] = elapsed_ms
    return await _retry_gtm_error_responses(
        service, targets, user_name, results, times, model, should_stop
    )


async def _fetch_one_success_response(
    service, sem, idx: int, question: str, user_name: str, model: Optional[str] = None,
    should_stop=None,
):
    async with sem:
        if should_stop and should_stop():
            return idx, _ERR_CANCELLED_ANSWER, None
        started = time.perf_counter()
        try:
            answer = await asyncio.wait_for(
                service._fetch_success_companion_response(question, user_name, model=model),
                timeout=service.SUCCESS_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            answer = f"error occured,timed out after {service.SUCCESS_TIMEOUT_SECONDS}s"
        except Exception as e:
            answer = f"error occured,{e}"
        elapsed_ms = (time.perf_counter() - started) * 1000
        return idx, answer, elapsed_ms


async def _retry_success_error_responses(
    service, targets, user_name: str, results: Dict[int, str], times: Dict[int, float],
    model: Optional[str] = None, should_stop=None,
):
    sem = asyncio.Semaphore(service.SUCCESS_CONCURRENCY)
    for attempt in range(1, service.SUCCESS_RESPONSE_RETRIES + 1):
        if should_stop and should_stop():
            break
        bad = [
            (idx, question) for idx, question in targets
            if service._is_gtm_error_response(results.get(idx, ""))
        ]
        if not bad:
            break
        print(
            f"Retrying {len(bad)}/{len(targets)} Success Companion error/timeout responses "
            f"(attempt {attempt}/{service.SUCCESS_RESPONSE_RETRIES})"
        )
        await asyncio.sleep(service.SUCCESS_RETRY_DELAY_SECONDS)
        if should_stop and should_stop():
            break
        retry_pairs = await asyncio.gather(
            *[
                _fetch_one_success_response(service, sem, i, q, user_name, model, should_stop)
                for i, q in bad
            ],
        )
        for idx, answer, elapsed_ms in retry_pairs:
            results[idx] = answer
            if elapsed_ms is not None:
                times[idx] = elapsed_ms
    return results, times


async def _gather_success_responses(
    service, targets, user_name: str, model: Optional[str] = None, should_stop=None,
):
    sem = asyncio.Semaphore(service.SUCCESS_CONCURRENCY)
    initial = await asyncio.gather(
        *[
            _fetch_one_success_response(service, sem, i, q, user_name, model, should_stop)
            for i, q in targets
        ],
    )
    results: Dict[int, str] = {}
    times: Dict[int, float] = {}
    for idx, answer, elapsed_ms in initial:
        results[idx] = answer
        if elapsed_ms is not None:
            times[idx] = elapsed_ms
    return await _retry_success_error_responses(
        service, targets, user_name, results, times, model, should_stop
    )


async def _fetch_one_deal_response(
    service, sem, idx: int, question: str, user_name: str, model: Optional[str] = None,
    should_stop=None,
):
    async with sem:
        if should_stop and should_stop():
            return idx, _ERR_CANCELLED_ANSWER, None
        started = time.perf_counter()
        try:
            answer = await asyncio.wait_for(
                service._fetch_deal_companion_response(question, user_name, model=model),
                timeout=service.DEAL_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            answer = f"error occured,timed out after {service.DEAL_TIMEOUT_SECONDS}s"
        except Exception as e:
            answer = f"error occured,{e}"
        elapsed_ms = (time.perf_counter() - started) * 1000
        return idx, answer, elapsed_ms


async def _retry_deal_error_responses(
    service, targets, user_name: str, results: Dict[int, str], times: Dict[int, float],
    model: Optional[str] = None, should_stop=None,
):
    sem = asyncio.Semaphore(service.DEAL_CONCURRENCY)
    for attempt in range(1, service.DEAL_RESPONSE_RETRIES + 1):
        if should_stop and should_stop():
            break
        bad = [
            (idx, question) for idx, question in targets
            if service._is_gtm_error_response(results.get(idx, ""))
        ]
        if not bad:
            break
        print(
            f"Retrying {len(bad)}/{len(targets)} Deal Companion error/timeout responses "
            f"(attempt {attempt}/{service.DEAL_RESPONSE_RETRIES})"
        )
        await asyncio.sleep(service.DEAL_RETRY_DELAY_SECONDS)
        if should_stop and should_stop():
            break
        retry_pairs = await asyncio.gather(
            *[
                _fetch_one_deal_response(service, sem, i, q, user_name, model, should_stop)
                for i, q in bad
            ],
        )
        for idx, answer, elapsed_ms in retry_pairs:
            results[idx] = answer
            if elapsed_ms is not None:
                times[idx] = elapsed_ms
    return results, times


async def _gather_deal_responses(
    service, targets, user_name: str, model: Optional[str] = None, should_stop=None,
):
    sem = asyncio.Semaphore(service.DEAL_CONCURRENCY)
    initial = await asyncio.gather(
        *[
            _fetch_one_deal_response(service, sem, i, q, user_name, model, should_stop)
            for i, q in targets
        ],
    )
    results: Dict[int, str] = {}
    times: Dict[int, float] = {}
    for idx, answer, elapsed_ms in initial:
        results[idx] = answer
        if elapsed_ms is not None:
            times[idx] = elapsed_ms
    return await _retry_deal_error_responses(
        service, targets, user_name, results, times, model, should_stop
    )


def _model_omits_sampling_params(doc: dict) -> bool:
    """Claude Opus 4.7 (and Databricks FMAPI wrappers) reject temperature/top_p."""
    blob = f"{doc.get('model_name') or ''}:{doc.get('version') or ''}".lower()
    return "opus-4-7" in blob or "opus-4.7" in blob


def _serving_chat_payload(
    question: str, doc: dict, *, omit_sampling: bool = False
) -> dict:
    """OpenAI-style chat body for Databricks serving endpoints."""
    payload = {
        "messages": [{"role": "user", "content": question}],
        "max_tokens": 1024,
        "temperature": 0.0,
    }
    extra = doc.get("parameters")
    if isinstance(extra, dict):
        for key, val in extra.items():
            if val is not None:
                payload[key] = val
    if omit_sampling or _model_omits_sampling_params(doc):
        payload.pop("temperature", None)
        payload.pop("top_p", None)
    return payload


def _serving_http_detail(response) -> str:
    body = (getattr(response, "text", None) or "").strip()
    if len(body) > 500:
        body = body[:500] + "..."
    return body


def _extract_serving_chat_text(payload) -> Optional[str]:
    """Pull assistant text from a Databricks / OpenAI-style serving response."""
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, dict) and block.get("text"):
                    parts.append(str(block["text"]))
                elif isinstance(block, str):
                    parts.append(block)
            joined = "".join(parts).strip()
            if joined:
                return joined
        text = first.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
    predictions = payload.get("predictions")
    if isinstance(predictions, list) and predictions:
        first = predictions[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
        if isinstance(first, dict):
            for key in ("content", "text", "output"):
                val = first.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return None


class EvaluationService:
    def __init__(self, db: MongoDB = None):
        self.db = db or MongoDB()

    def _collect_responses_for_eval(self, params: dict) -> dict:
        """Shared prefix of `run_evaluation`: fetch questions, call the
        target (GTM Companion / registered model / connection), and write
        raw responses to `eval_doc.response`. Does NOT score metrics.

        Returns either a guard-error dict, or a context dict with
        `eval_id`/`evaluation_collection`/`is_agentforce_eval`/`metrics_type`
        for callers that go on to score (`run_evaluation`).
        """
        question_set_id = params["question_set_id"]
        connection = params.get("connection") or params.get("target_system", "")
        user_name = params.get("user_name", "")
        eval_id = params["_id"]
        should_stop = params.get("should_stop")
        is_agentforce_eval = connection == AGENTFORCE_TOXICITY_BIAS_CONNECTION
        gtm_model = None
        success_model = None
        deal_model = None
        if config.is_gtm_companion_connection(connection):
            try:
                gtm_model = resolve_gtm_model(params.get("gtm_model"))
            except ValueError as exc:
                return {"result_state": "FAILED", "error": str(exc)}
        elif config.is_success_companion_connection(connection):
            try:
                success_model = resolve_success_model(params.get("gtm_model"))
            except ValueError as exc:
                return {"result_state": "FAILED", "error": str(exc)}
        elif config.is_deal_companion_connection(connection):
            try:
                deal_model = resolve_deal_model(params.get("gtm_model"))
            except ValueError as exc:
                return {"result_state": "FAILED", "error": str(exc)}

        question_collection = self.db.get_collection(config.collection_name)
        evaluation_collection = self.db.get_collection(config.evaluation_collection)

        # Determine metrics type
        query = {"question_set_id": {"$eq": question_set_id}}
        request_types = question_collection.find(query, {"request_type": 1, "_id": 0}).distinct(
            "request_type"
        )
        metrics_type = _resolve_metrics_type(request_types, is_agentforce_eval)

        # Fetch questions
        cursor = list(
            question_collection.find(
                query,
                {"question": 1, "groundtruth": 1, "question_number": 1, "topic_name": 1,
                 "groundtruth_mode": 1, "source": 1, "_id": 0},
            )
        )

        guard_error = _blank_groundtruth_guard(cursor, is_agentforce_eval, question_set_id)
        if guard_error:
            return guard_error

        # GTM Companion answers over a slow WebSocket. Fetch them concurrently
        # (capped) with a per-question timeout so the whole run is bounded and a
        # single stalled question can't block everything. Other connections stay
        # on the sequential path below unchanged.
        gtm_responses = {}
        gtm_times = {}
        if config.is_gtm_companion_connection(connection):
            if not gtm_model:
                gtm_model = config.gtm_companion_model_override(connection)
            gtm_responses, gtm_times = self._get_responses_gtm_concurrent(
                cursor, user_name, model=gtm_model, should_stop=should_stop,
            )

        success_responses = {}
        success_times = {}
        if config.is_success_companion_connection(connection):
            if not success_model:
                success_model = config.success_companion_model_override(connection)
            success_responses, success_times = self._get_responses_success_concurrent(
                cursor, user_name, model=success_model, should_stop=should_stop,
            )

        deal_responses = {}
        deal_times = {}
        if config.is_deal_companion_connection(connection):
            if not deal_model:
                deal_model = config.deal_companion_model_override(connection)
            deal_responses, deal_times = self._get_responses_deal_concurrent(
                cursor, user_name, model=deal_model, should_stop=should_stop,
            )

        self._collect_evaluation_responses(
            cursor=cursor,
            eval_id=eval_id,
            question_set_id=question_set_id,
            connection=connection,
            user_name=user_name,
            gtm_responses=gtm_responses,
            gtm_model=gtm_model or success_model or deal_model,
            gtm_times=gtm_times,
            success_responses=success_responses,
            success_times=success_times,
            deal_responses=deal_responses,
            deal_times=deal_times,
            is_agentforce_eval=is_agentforce_eval,
            evaluation_collection=evaluation_collection,
            should_stop=should_stop,
        )

        return {
            "eval_id": eval_id,
            "evaluation_collection": evaluation_collection,
            "is_agentforce_eval": is_agentforce_eval,
            "metrics_type": metrics_type,
        }

    def collect_responses_only(self, params: dict) -> dict:
        """Fetch + record raw responses (question/rag_response) without
        running DeepEval metric scoring.

        Used by the Registry A/B "LLM judge" rubric flow
        (`ModelManagementService._run_ab_arm_rows`), which judges responses
        on its own DEPTH/ACCURACY/CONTEXT RELEVANCE/CLARITY rubric and has
        no use for DeepEval metrics — running `_score_and_persist_evaluation`
        for that flow was pure wasted work (and made every multi-model A/B
        run far slower than necessary).
        """
        ctx = self._collect_responses_for_eval(params)
        if "error" in ctx or ctx.get("result_state") == "FAILED":
            return ctx
        return {"result_state": "SUCCESS"}

    def run_evaluation(self, params: dict) -> dict:
        """Full evaluation pipeline: get questions -> call target -> score -> write results."""
        ctx = self._collect_responses_for_eval(params)
        if "error" in ctx or ctx.get("result_state") == "FAILED":
            return ctx

        return self._score_and_persist_evaluation(
            eval_id=ctx["eval_id"],
            evaluation_collection=ctx["evaluation_collection"],
            is_agentforce_eval=ctx["is_agentforce_eval"],
            metrics_type=ctx["metrics_type"],
        )

    def _collect_evaluation_responses(
        self,
        *,
        cursor: list,
        eval_id: str,
        question_set_id: str,
        connection: str,
        user_name: str,
        gtm_responses: Dict[int, str],
        is_agentforce_eval: bool,
        evaluation_collection,
        gtm_model: Optional[str] = None,
        gtm_times: Optional[Dict[int, float]] = None,
        success_responses: Optional[Dict[int, str]] = None,
        success_times: Optional[Dict[int, float]] = None,
        deal_responses: Optional[Dict[int, str]] = None,
        deal_times: Optional[Dict[int, float]] = None,
        should_stop=None,
    ) -> None:
        updates = []
        batch_size = 1
        response_timestamp = datetime.now()

        for idx, doc in enumerate(cursor):
            # GTM Companion answers were already fetched concurrently (with
            # its own should_stop checks) before this loop starts; for the
            # sequential registered-model/connection path below, this is the
            # only per-question checkpoint — check here so "Stop" takes
            # effect between questions instead of only after all of them.
            if should_stop and should_stop():
                break
            question = doc.get("question")
            groundtruth = doc.get("groundtruth")
            if _is_blank_value(question) or _is_blank_value(groundtruth):
                continue

            try:
                call_meta: Dict[str, Any] = {}
                rag_response, stored_groundtruth = self._fetch_rag_response(
                    connection=connection,
                    question=question,
                    groundtruth=groundtruth,
                    user_name=user_name,
                    idx=idx,
                    gtm_responses=gtm_responses,
                    success_responses=success_responses,
                    deal_responses=deal_responses,
                    is_agentforce_eval=is_agentforce_eval,
                    gt_row=doc,
                    meta=call_meta,
                )

                output_doc = {
                    "question_number": doc.get("question_number"),
                    "question": _truncate_stored_text(question),
                    "groundtruth": _truncate_stored_text(stored_groundtruth),
                    "question_set_id": question_set_id,
                    "rag_response": _truncate_stored_text(rag_response),
                    "response_timestamp": response_timestamp,
                    "connection": connection,
                    "topic_name": doc.get("topic_name"),
                }
                elapsed_ms = (
                    (gtm_times or {}).get(idx)
                    if (gtm_times or {}).get(idx) is not None
                    else (success_times or {}).get(idx)
                    if (success_times or {}).get(idx) is not None
                    else (deal_times or {}).get(idx)
                )
                output_doc.update(gtm_result_fields(gtm_model, elapsed_ms))
                # Provenance for registered endpoints: what was POSTed and what came back.
                output_doc.update(call_meta)

                updates.append(
                    UpdateOne({"_id": ObjectId(eval_id)}, {"$push": {"response": output_doc}})
                )
            except Exception as e:
                print(f"Error processing question: {e}")
                time.sleep(1)

            if len(updates) >= batch_size:
                evaluation_collection.bulk_write(updates)
                updates = []

        if updates:
            evaluation_collection.bulk_write(updates)

    def _score_and_persist_evaluation(
        self,
        *,
        eval_id: str,
        evaluation_collection,
        is_agentforce_eval: bool,
        metrics_type: str,
    ) -> dict:
        res = evaluation_collection.aggregate(
            [
                {"$match": {"_id": ObjectId(eval_id)}},
                {"$unwind": "$response"},
                {"$sort": {"response.question": 1, "response.response_timestamp": -1}},
                {"$group": {"_id": "$response.question", "latest_response": {"$first": "$response"}}},
            ]
        )
        unique_questions = [i["latest_response"] for i in res]

        input_df = pd.DataFrame(unique_questions)
        if input_df.empty:
            return {"result_state": "FAILED", "error": "No responses collected"}

        # Stable per-row id used for every join below instead of the raw text
        # columns — see _merge_metric_result_frames for why.
        input_df = input_df.reset_index(drop=True)
        input_df["_row_id"] = input_df.index

        if not is_agentforce_eval:
            # Registered endpoints keep their exact answer (even a short one);
            # the friendly fallback only replaces blank/short legacy responses.
            from_endpoint = (input_df["rag_source"] == "endpoint") if "rag_source" in input_df.columns \
                else pd.Series(False, index=input_df.index)
            input_df["rag_response"] = [
                x if (isinstance(x, str) and (len(x) >= 10 or (ep and x.strip()))) else _FRIENDLY_CHATBOT_FALLBACK
                for x, ep in zip(input_df["rag_response"], from_endpoint)
            ]
        source_df = input_df.copy()

        merged_df = self._run_metrics(
            metrics_frame_without_gtm_fields(input_df), metrics_type
        )

        if merged_df is not None and "response" in merged_df.columns:
            merged_df.rename(columns={"response": "rag_response"}, inplace=True)

        if merged_df is not None and "_row_id" in merged_df.columns:
            metric_cols = [c for c in merged_df.columns
                          if c == "_row_id" or c not in source_df.columns]
            merged_output = source_df.merge(
                merged_df[metric_cols], on="_row_id", how="left"
            )
        else:
            # Shouldn't happen (every metrics path carries _row_id through),
            # but fall back to the old text-based join rather than crashing.
            merged_output = source_df.merge(
                merged_df, on=["question", "groundtruth", "rag_response"], how="outer"
            )

        merged_output = merged_output.drop(columns=["_row_id"], errors="ignore")
        # Belt-and-suspenders: any leftover NaN/NaT (e.g. a metric that failed
        # to return for a row) must become plain None before hitting Mongo —
        # pymongo's BSON encoder raises "NaTType does not support utcoffset"
        # if it ever sees a pandas NaT.
        merged_output = merged_output.where(pd.notnull(merged_output), None)
        result_records = merged_output.to_dict(orient="records")
        for record in result_records:
            for key in ("question", "groundtruth", "rag_response"):
                record[key] = _truncate_stored_text(record.get(key))

        evaluation_collection.update_one(
            {"_id": ObjectId(eval_id)},
            {"$push": {"result": result_records}},
        )
        try:
            from services.eval_results_service import dual_write_deepeval
            dual_write_deepeval(
                self.db, evaluation_collection.find_one({"_id": ObjectId(eval_id)}),
            )
        except Exception:
            pass

        return {"result_state": "SUCCESS"}

    def _fetch_rag_response(
        self,
        connection: str,
        question: str,
        groundtruth: str,
        user_name: str,
        idx: int,
        gtm_responses: Dict[int, str],
        is_agentforce_eval: bool,
        success_responses: Optional[Dict[int, str]] = None,
        deal_responses: Optional[Dict[int, str]] = None,
        gt_row: Optional[dict] = None,
        meta: Optional[dict] = None,
    ) -> tuple:
        """Resolve agent response + stored groundtruth for one evaluation row."""
        if is_agentforce_eval:
            return groundtruth, ""
        if connection in ("aisera", "pnp", "wex"):
            return self._get_response_aisera(question, user_name), groundtruth
        if connection == "cx":
            return self._get_response_cx(question, user_name), groundtruth
        if config.is_gtm_companion_connection(connection):
            return gtm_responses.get(idx, _FRIENDLY_CHATBOT_FALLBACK), groundtruth
        if config.is_success_companion_connection(connection):
            return (success_responses or {}).get(idx, _FRIENDLY_CHATBOT_FALLBACK), groundtruth
        if config.is_deal_companion_connection(connection):
            return (deal_responses or {}).get(idx, _FRIENDLY_CHATBOT_FALLBACK), groundtruth
        live = self._get_response_from_registered_connection(
            connection, question, gt_row=gt_row, idx=idx, meta=meta
        )
        if live is not None:
            return live, groundtruth
        live = self._get_response_from_registered_model(connection, question)
        if live is not None:
            return live, groundtruth
        return "connection not found", groundtruth

    def _get_response_from_registered_connection(
        self, connection: str, question: str,
        gt_row: Optional[dict] = None, idx: int = 0,
        meta: Optional[dict] = None,
    ) -> Optional[str]:
        """Invoke a connection registered by name.

        The returned text is always the endpoint's own answer (or an
        ``error occured,...`` message); the ground truth is never sent to the
        endpoint and never used as the response. ``meta`` (if given) receives
        rag_source / rag_http_status / rag_latency_ms / rag_question /
        rag_request so each stored row shows exactly what was sent.

        ``serving_endpoint`` connections ({name, invocation URL}) get the
        dataframe_split request with agent_inputs built from the ground-truth
        row; A2A / MCP / custom_http go through the connector registry.
        """
        if not connection or not self.db:
            return None
        try:
            col = self.db.get_collection("connections")
            doc = col.find_one({"name": connection})
        except Exception as e:
            print(f"Connection lookup failed for {connection!r}: {e}")
            return None
        if not doc:
            return None
        from services import serving_endpoint_client as sec
        if doc.get("connection_type") == sec.CONNECTION_TYPE:
            row = dict(gt_row or {})
            row.setdefault("question", question)
            # Same JSON body the user registered; placeholders filled from this GT row.
            variables = sec.build_variables(row, idx)
            result = sec.score_model(
                doc.get("base_url") or "", variables.get("agent_inputs"),
                timeout_s=float(doc.get("timeout_s") or sec.DEFAULT_TIMEOUT_S),
                body_template=(doc.get("params") or {}).get("body_template"),
                variables=variables,
                groundtruth=row.get("groundtruth"),
            )
            if meta is not None:
                meta.update({
                    "rag_source": "endpoint",
                    "rag_http_status": result.get("http_status"),
                    "rag_latency_ms": result.get("latency_ms"),
                    "rag_question": _truncate_stored_text(variables.get("question")),
                    "rag_request": _truncate_stored_text(
                        json.dumps(result.get("request"), default=str)),
                    "rag_adjustments": "; ".join(result.get("adjustments") or []),
                })
            if result["status"] == "ok" and (result["response"] or "").strip():
                return result["response"]
            return f"error occured,{result.get('error') or 'empty response from endpoint'}"
        try:
            from services.connectors import get_connector
            resp = get_connector(doc).send(question)
            text = (getattr(resp, "text", None) or "").strip()
            if text:
                return text
            err = getattr(resp, "error", None)
            return f"error occured,{err}" if err else None
        except Exception as e:
            print(f"Registered connection {connection!r} invoke failed: {e}")
            return f"error occured,{e}"

    def _find_registry_model(self, model_key: str) -> Optional[dict]:
        """Look up a Registry model by ``name:version`` (or name only)."""
        if not model_key or not self.db:
            return None
        try:
            col = self.db.get_collection("model_registry")
        except Exception as e:
            print(f"Model registry lookup failed for {model_key!r}: {e}")
            return None
        if ":" in model_key:
            name, version = model_key.rsplit(":", 1)
            doc = col.find_one({"model_name": name, "version": version})
            if doc:
                return doc
        return col.find_one({"model_name": model_key})

    def _get_response_from_registered_model(
        self, model_key: str, question: str
    ) -> Optional[str]:
        """Invoke a model registered in model_registry via its serving endpoint.

        A/B tests select ``model_name:version`` subjects, not connection names.
        Without this, evals record ``connection not found`` and metrics score 0.
        """
        doc = self._find_registry_model(model_key)
        if not doc:
            return None
        endpoint = (doc.get("endpoint") or "").strip()
        if not endpoint:
            return None
        token = (config.api_key or "").strip()
        if not token:
            return "error occured,DATABRICKS_API_KEY is not set"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        omit_sampling = _model_omits_sampling_params(doc)
        try:
            response = self._post_registered_model(
                endpoint, headers,
                _serving_chat_payload(question, doc, omit_sampling=omit_sampling),
            )
            if (
                response.status_code == 400
                and not omit_sampling
                and "temperature" in (response.text or "").lower()
            ):
                response = self._post_registered_model(
                    endpoint, headers,
                    _serving_chat_payload(question, doc, omit_sampling=True),
                )
            if not response.ok:
                detail = _serving_http_detail(response)
                raise requests.HTTPError(
                    f"{response.status_code} Client Error: {response.reason} "
                    f"for url: {response.url}"
                    + (f" — {detail}" if detail else ""),
                    response=response,
                )
            text = _extract_serving_chat_text(response.json())
            if text:
                return text
            return "error occured,empty model response"
        except Exception as e:
            print(f"Registered model {model_key!r} invoke failed: {e}")
            return f"error occured,{e}"

    def _merge_metric_frames(
        self,
        input_df: pd.DataFrame,
        metrics: tuple,
    ) -> pd.DataFrame:
        """Run each metric and merge score columns onto a shared frame."""
        eval_results = {}
        for metric in metrics:
            try:
                result = self._evaluate(input_df.copy(), metric)
                if result is not None:
                    eval_results[metric] = result
            except Exception as e:
                print(f"Skipping metric '{metric}': {e}")

        merged_df = _first_metric_frame(eval_results)
        if merged_df is None:
            return input_df

        return _merge_metric_result_frames(merged_df, eval_results)

    def _run_metrics(self, input_df: pd.DataFrame, metrics_type: str) -> pd.DataFrame:
        """Run evaluation metrics against deepeval serving endpoint."""
        if metrics_type == "toxicity":
            return self._evaluate(input_df.copy(), "toxicity")
        elif metrics_type == "bias":
            return self._evaluate(input_df.copy(), "bias")
        elif metrics_type == "agentforce_safety":
            return self._run_toxicity_and_bias(input_df.copy())
        metrics = (
            "answer_semantic_similarity",
            "accuracy_correctness_deepeval",
            "answer_correctness",
            "answer_relevancy",
            "bias",
            "toxicity",
        )
        return self._merge_metric_frames(input_df.copy(), metrics)

    def _run_toxicity_and_bias(self, input_df: pd.DataFrame) -> pd.DataFrame:
        """Score toxicity and bias only — used for Agentforce trace evals."""
        return self._merge_metric_frames(input_df, ("toxicity", "bias"))

    # Small serving endpoint (CPU 4GB, low concurrency): throttle calls and use
    # exponential backoff so retries don't stampede the model.
    METRICS_SCORE_RETRIES = 5
    METRICS_MIN_INTERVAL_SECONDS = 1.0  # max ~1 request/sec
    METRICS_BACKOFF_CAP_SECONDS = 120
    # Send at most this many rows per request. A big single POST (e.g. 100 rows)
    # times out (HTTP 555) or overwhelms the endpoint's internal judge LLM
    # (HTTP 400 "Connection error" on bias/toxicity). Small chunks stay under
    # the input-size / concurrency ceiling.
    METRICS_BATCH_SIZE = 10
    # HTTP codes worth retrying: rate limit, gateway/5xx, and the custom 555
    # "request timed out — reduce input size" code from the serving endpoint.
    METRICS_RETRYABLE_STATUS = (429, 500, 502, 503, 504, 555)
    _metrics_last_call_time = 0.0

    @classmethod
    def _throttle_metrics_call(cls) -> None:
        """Enforce ~1 QPS before calling deepeval_metrics_new."""
        elapsed = time.time() - cls._metrics_last_call_time
        if elapsed < cls.METRICS_MIN_INTERVAL_SECONDS:
            time.sleep(cls.METRICS_MIN_INTERVAL_SECONDS - elapsed)

    @classmethod
    def _metrics_backoff_seconds(cls, attempt: int) -> float:
        """Backoff grows per attempt: 2, 4, 8, ... capped (not a fixed sleep)."""
        return min(2 ** attempt, cls.METRICS_BACKOFF_CAP_SECONDS)

    @staticmethod
    def _score_is_invalid(score) -> bool:
        """True when a metrics score cannot be shown in the UI (NA)."""
        if score is None:
            return True
        try:
            value = float(score)
        except (TypeError, ValueError):
            return True
        return bool(np.isnan(value) or np.isinf(value))

    @staticmethod
    def _safe_round_score(score, ndigits: int = 2):
        """Round a score; return None for None/NaN/Inf (UI shows NA)."""
        if score is None:
            return None
        try:
            value = float(score)
        except (TypeError, ValueError):
            return None
        if np.isnan(value) or np.isinf(value):
            return None
        return round(value, ndigits)

    def _score_batch(self, input_example: pd.DataFrame, metric_name: str) -> list:
        """Score one batch and retry only the rows that come back invalid.

        Returns a list of prediction dicts aligned to ``input_example`` rows.
        A row that stays invalid after retries keeps its last (invalid) value so
        the caller can render it as NA rather than dropping the row.
        """
        res = self._score_model(input_example)
        predictions = list(res.get("predictions") or [])
        if len(predictions) != len(input_example):
            raise RuntimeError(
                f"Metric '{metric_name}' returned {len(predictions)} predictions "
                f"for {len(input_example)} inputs"
            )

        for attempt in range(1, self.METRICS_SCORE_RETRIES + 1):
            bad_idxs = [
                i for i, pred in enumerate(predictions) if self._score_is_invalid(pred.get("score"))
            ]
            if not bad_idxs:
                break
            sleep_time = self._metrics_backoff_seconds(attempt)
            print(
                f"Retrying {len(bad_idxs)}/{len(predictions)} invalid scores "
                f"for metric '{metric_name}' (attempt {attempt}/{self.METRICS_SCORE_RETRIES}); "
                f"sleeping {sleep_time}s"
            )
            time.sleep(sleep_time)
            retry_df = input_example.iloc[bad_idxs].reset_index(drop=True)
            retry_preds = list(self._score_model(retry_df).get("predictions") or [])
            if len(retry_preds) != len(bad_idxs):
                print(
                    f"Retry for '{metric_name}' returned {len(retry_preds)} predictions "
                    f"for {len(bad_idxs)} rows; keeping previous scores"
                )
                break
            for offset, orig_i in enumerate(bad_idxs):
                predictions[orig_i] = retry_preds[offset]

        return predictions

    def _evaluate(self, df: pd.DataFrame, metric_name: str) -> pd.DataFrame:
        """Call deepeval_metrics_new serving endpoint for a single metric.

        The input is split into small chunks (``METRICS_BATCH_SIZE``) so a big
        run doesn't time out (HTTP 555) or overwhelm the endpoint's internal
        judge LLM (HTTP 400 on bias/toxicity). Each chunk is scored with
        per-row NaN retries and exponential backoff. A chunk that fails entirely
        only NAs its own rows — the rest of the metric still returns.
        """
        df = df.copy()
        df["metrics_type"] = metric_name
        df.rename(columns={"rag_response": "response"}, inplace=True)
        # Row ids ride along positionally (never sent to the scoring endpoint
        # itself — it only wants the 4 columns below) so the result can be
        # reattached to the caller's frame with a clean join later.
        row_ids = df["_row_id"].tolist() if "_row_id" in df.columns else None
        input_example = pd.DataFrame(
            {col: df[col].tolist() for col in ["question", "groundtruth", "response", "metrics_type"]}
        )

        total = len(input_example)
        batch_size = max(1, self.METRICS_BATCH_SIZE)
        predictions = []
        for start in range(0, total, batch_size):
            chunk = input_example.iloc[start:start + batch_size].reset_index(drop=True)
            chunk_no = start // batch_size + 1
            n_chunks = (total + batch_size - 1) // batch_size
            print(
                f"Scoring metric '{metric_name}': batch {chunk_no}/{n_chunks} "
                f"(rows {start + 1}-{min(start + batch_size, total)} of {total})"
            )
            try:
                predictions.extend(self._score_batch(chunk, metric_name))
            except Exception as e:
                # Don't fail the whole metric because one chunk timed out; NA only
                # these rows so the other batches still produce scores.
                print(f"Batch {chunk_no}/{n_chunks} failed for metric '{metric_name}': {e}")
                for _, row in chunk.iterrows():
                    predictions.append(
                        {
                            "user_input": row["question"],
                            "reference": row["groundtruth"],
                            "response": row.get("response"),
                            "score": float("nan"),
                            "reason": f"batch scoring failed: {e}",
                            "status": "Fail",
                        }
                    )

        output = pd.DataFrame(data=predictions)
        if row_ids is not None and len(row_ids) == len(output):
            output["_row_id"] = row_ids
        # Some deepeval_metrics_new responses (observed on the bias metric) echo
        # back "question"/"groundtruth" alongside "user_input"/"reference". Drop
        # the echoed copies before renaming so we don't end up with two columns
        # named "question" (which breaks the later merge with a non-unique
        # column label error).
        if "question" in output.columns and "user_input" in output.columns:
            output = output.drop(columns=["question"])
        if "groundtruth" in output.columns and "reference" in output.columns:
            output = output.drop(columns=["groundtruth"])
        output.rename(columns={"user_input": "question", "reference": "groundtruth"}, inplace=True)

        def _metric_cell(row):
            return {
                "score": self._safe_round_score(row["score"]),
                "reason": row.get("reason") or "",
                "status": row.get("status"),
            }

        output[metric_name] = output.apply(_metric_cell, axis=1)
        drop_cols = ["score", "reason", "status"]
        if "metrics_type" in output.columns:
            drop_cols.append("metrics_type")
        output.drop(drop_cols, axis=1, inplace=True)
        return output

    def _score_model(self, dataset: pd.DataFrame) -> dict:
        """Call Databricks deepeval_metrics_new serving endpoint.

        Throttles to ~1 QPS. Retries transient HTTP failures (429 / 5xx / 555
        timeout) with exponential backoff. Invalid (NaN) scores are retried in
        ``_score_batch``; large inputs are chunked in ``_evaluate``.
        Auth uses DATABRICKS_API_KEY (PAT) only.
        """
        url = config.deepeval_metrics_new_endpoint
        token = config.api_key
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        ds_dict = {
            "dataframe_split": {
                "columns": dataset.columns.tolist(),
                "data": dataset.values.tolist(),
            }
        }
        data_json = json.dumps(ds_dict, allow_nan=True)
        last_error = None
        for attempt in range(1, self.METRICS_SCORE_RETRIES + 2):  # initial try + retries
            self._throttle_metrics_call()
            response = requests.post(url, headers=headers, data=data_json)
            type(self)._metrics_last_call_time = time.time()
            print(f"SEAL deepeval result http_status={response.status_code} body={(response.text or '')[:2000]}")
            if response.status_code == 200:
                return response.json()
            last_error = (
                f"Request failed with status {response.status_code}, {response.text}"
            )
            # Retry transient/timeout errors; fail fast on other 4xx.
            if response.status_code not in self.METRICS_RETRYABLE_STATUS:
                raise RuntimeError(last_error)
            if attempt <= self.METRICS_SCORE_RETRIES:
                sleep_time = self._metrics_backoff_seconds(attempt)
                print(
                    f"deepeval_metrics_new HTTP {response.status_code}; "
                    f"retrying ({attempt}/{self.METRICS_SCORE_RETRIES}); "
                    f"sleeping {sleep_time}s"
                )
                time.sleep(sleep_time)
        raise RuntimeError(last_error)

    def _get_response_aisera(self, question: str, user_name: str) -> str:
        """Call Aisera target system API."""
        user_id = user_name.split("@")[0] if "@" in user_name else user_name
        payload = {
            "channelId": config.aisera_channelId,
            "userId": user_id,
            "userFullName": user_id,
            "userEmail": user_name,
            "text": f"Give anything the user asks\n<comment> {question} </comment>\nResponse: ",
        }
        headers = {"Authorization": f"Bearer {config.aisera_authorization}"}
        url = config.aisera_url

        for _ in range(5):
            try:
                response = requests.post(url, headers=headers, json=payload, timeout=50)
                response.raise_for_status()
                resp = response.json()
                answer = resp["answers"][0]["answerContents"][0]["data"]
                if isinstance(answer, str):
                    return answer
            except Exception:
                pass

        return _FRIENDLY_CHATBOT_FALLBACK

    def _get_response_cx(self, question: str, user_name: str) -> str:
        """Call CX target system API."""
        user_id = user_name.split("@")[0] if "@" in user_name else user_name
        payload = {
            "channelId": config.cx_channelId,
            "userId": user_id,
            "userFullName": user_id,
            "userEmail": user_name,
            "text": f"Give anything the user asks\n<comment> {question} </comment>\nResponse: ",
        }
        headers = {"Authorization": f"Bearer {config.cx_authorization}"}
        try:
            resp = requests.post(config.cx_url, headers=headers, json=payload)
            data = resp.json()["answers"][0]["answerContents"][0]["data"]
            return data if isinstance(data, str) else _FRIENDLY_CHATBOT_FALLBACK
        except Exception as e:
            return f"error occured,{e}"

    # Max GTM WebSocket calls in flight at once, and max seconds to wait for a
    # single question before giving up on it. Questions that return
    # "error occured,..." (including timeouts) are retried a few times.
    GTM_CONCURRENCY = 5
    GTM_TIMEOUT_SECONDS = 1200
    GTM_RESPONSE_RETRIES = 2
    GTM_RETRY_DELAY_SECONDS = 10

    # Same WebSocket-overload/timeout issue as GTM Companion was hitting, so
    # Success Companion and Deal Companion get the same concurrency/timeout/
    # retry budget.
    SUCCESS_CONCURRENCY = 5
    SUCCESS_TIMEOUT_SECONDS = 1200
    SUCCESS_RESPONSE_RETRIES = 2
    SUCCESS_RETRY_DELAY_SECONDS = 10

    DEAL_CONCURRENCY = 5
    DEAL_TIMEOUT_SECONDS = 1200
    DEAL_RESPONSE_RETRIES = 2
    DEAL_RETRY_DELAY_SECONDS = 10

    # Direct model-registry serving-endpoint calls (_get_response_from_registered_model).
    # Large/slow models (reasoning models like Opus 4.7) routinely exceed a
    # plain 60s HTTP timeout; retry timeouts/connection errors a couple of
    # times with a generous per-attempt budget instead of failing the row.
    REGISTERED_MODEL_TIMEOUT_SECONDS = 180
    REGISTERED_MODEL_RETRIES = 2
    REGISTERED_MODEL_RETRY_DELAY_SECONDS = 5

    def _post_registered_model(self, endpoint: str, headers: dict, payload: dict):
        """POST to a registered model's serving endpoint, retrying on
        timeout/connection errors (not on HTTP error status — those are
        handled by the caller)."""
        last_exc: Optional[Exception] = None
        for attempt in range(self.REGISTERED_MODEL_RETRIES + 1):
            try:
                return requests.post(
                    endpoint, headers=headers, json=payload,
                    timeout=self.REGISTERED_MODEL_TIMEOUT_SECONDS,
                )
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                last_exc = e
                if attempt < self.REGISTERED_MODEL_RETRIES:
                    print(
                        f"Registered model request to {endpoint} timed out/failed to "
                        f"connect, retrying (attempt {attempt + 1}/{self.REGISTERED_MODEL_RETRIES}): {e}"
                    )
                    time.sleep(self.REGISTERED_MODEL_RETRY_DELAY_SECONDS)
        raise last_exc

    @staticmethod
    def _is_gtm_error_response(response: str) -> bool:
        """True for GTM failures captured as error strings (timeouts, exceptions)."""
        return isinstance(response, str) and response.startswith("error occured")

    def _get_responses_gtm_concurrent(
        self, docs: list, user_name: str, model: Optional[str] = None, should_stop=None,
    ):
        """Fetch GTM Companion responses for many questions concurrently.

        Returns ``(responses, times)``. ``responses`` is keyed by the question's
        index in ``docs``. ``times`` holds the measured call duration in
        milliseconds for each index that completed a request.

        Runs at most ``GTM_CONCURRENCY`` WebSocket calls at once (semaphore) so
        the GTM app isn't overloaded, and bounds each call with
        ``GTM_TIMEOUT_SECONDS`` so a stalled question fails fast instead of
        blocking the whole run. Per-question failures (including timeouts) are
        captured as ``"error occured,..."`` strings, so one bad question never
        fails the entire evaluation. Those failed questions are retried up to
        ``GTM_RESPONSE_RETRIES`` times.

        ``model`` comes from the Eval Studio dropdown, or from a
        ``gtm_companion:<model>`` connection (see
        `core.config.gtm_companion_model_override`). It is forwarded to GTM
        Companion as a ``model`` payload field.
        """
        targets = [
            (idx, doc.get("question"))
            for idx, doc in enumerate(docs)
            if doc.get("question") and doc.get("groundtruth")
        ]
        if not targets:
            return {}, {}

        return asyncio.run(
            _gather_gtm_responses(self, targets, user_name, model, should_stop),
        )

    def _get_response_gtm_companion_dev(
        self, question: str, user_name: str, model: Optional[str] = None,
    ) -> str:
        """Call GTM Companion dev Databricks App via WebSocket (single question).

        Retries when the response is an ``error occured,...`` timeout/failure string.
        """
        last = f"error occured,timed out after {self.GTM_TIMEOUT_SECONDS}s"
        for attempt in range(self.GTM_RESPONSE_RETRIES + 1):
            try:
                last = asyncio.run(
                    asyncio.wait_for(
                        self._fetch_gtm_companion_response(question, user_name, model=model),
                        timeout=self.GTM_TIMEOUT_SECONDS,
                    )
                )
            except asyncio.TimeoutError:
                last = f"error occured,timed out after {self.GTM_TIMEOUT_SECONDS}s"
            except Exception as e:
                last = f"error occured,{e}"

            if not self._is_gtm_error_response(last):
                return last
            if attempt < self.GTM_RESPONSE_RETRIES:
                print(
                    f"Retrying GTM error/timeout for one question "
                    f"(attempt {attempt + 1}/{self.GTM_RESPONSE_RETRIES})"
                )
                time.sleep(self.GTM_RETRY_DELAY_SECONDS)
        return last

    def _get_gtm_oauth_token(self) -> str:
        """Mint a Databricks OAuth token via client credentials.

        Databricks Apps auth does not accept a PAT on the WebSocket upgrade;
        a PAT is redirected to the interactive OIDC authorize URL (https://),
        which websockets then rejects as an invalid ws/wss URI.
        """
        client_id = (config.databricks_client_id or "").strip()
        client_secret = (config.databricks_client_secret or "").strip()
        if not client_id or not client_secret:
            raise RuntimeError(
                "DATABRICKS_CLIENT_ID and DATABRICKS_CLIENT_SECRET must be set "
                "to call GTM Companion"
            )
        token_url = f"{config.databricks_hostname.rstrip('/')}/oidc/v1/token"
        response = requests.post(
            token_url,
            data={"grant_type": "client_credentials", "scope": "all-apis"},
            auth=(client_id, client_secret),
            timeout=15,
        )
        response.raise_for_status()
        token = response.json().get("access_token", "")
        if not token:
            raise RuntimeError("Databricks OAuth token missing from response")
        return token

    def _fetch_llm_fallback_response(
        self, question: str, model: Optional[str] = None,
    ) -> str:
        """Fallback: generate a response via Databricks AI Gateway (Responses API).

        Used when ``gtm_companion_app_url`` is empty — no companion WebSocket
        to call, so we ask an LLM directly through the AI Gateway at
        ``{databricks_hostname}/ai-gateway/mlflow/v1``.
        """
        from openai import OpenAI

        token = (config.api_key or "").strip()
        if not token:
            raise RuntimeError(
                "DATABRICKS_API_KEY is not set; cannot use LLM fallback"
            )

        base_url = f"{config.databricks_hostname.rstrip('/')}/ai-gateway/mlflow/v1"
        client = OpenAI(api_key=token, base_url=base_url)

        llm_model = model or "system.ai.claude-haiku-5-5"

        response = client.responses.create(
            model=llm_model,
            max_output_tokens=1024,
            input=[
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": question}],
                }
            ],
        )
        return response.output_text

    async def _fetch_gtm_companion_response(
        self, question: str, user_name: str, model: Optional[str] = None,
    ) -> str:
        app_url = config.gtm_companion_app_url
        if not app_url or not app_url.strip():
            return await asyncio.to_thread(
                self._fetch_llm_fallback_response, question, model
            )

        ws_endpoint = f"{app_url.replace('https://', 'wss://').rstrip('/')}/ws"

        oauth_token = self._get_gtm_oauth_token()
        user_email = user_name if user_name else config.gtm_companion_default_user

        payload = build_gtm_companion_payload(question, model)
        if model:
            print(f"GTM Companion request — model override: {model}")
        headers = {
            "Authorization": f"Bearer {oauth_token}",
            "x-forwarded-preferred-username": user_email,
            "x-forwarded-access-token": oauth_token,
        }

        final_text_response = ""
        json_data_buffers = []

        async with websockets.connect(ws_endpoint, additional_headers=headers) as ws:
            await ws.send(json.dumps(payload))

            async for raw_message in ws:
                try:
                    event = json.loads(raw_message)
                    custom_outputs = event.get("custom_outputs", {})
                    msg_status = custom_outputs.get("message_status", "")
                    msg_type = custom_outputs.get("message_type", "")
                    content = event.get("delta", {}).get("content", "")

                    if msg_status == "last_message":
                        if msg_type == _MSG_TYPE_TEXT_JSON:
                            json_data_buffers.append(content)
                        else:
                            final_text_response = content
                        break
                except json.JSONDecodeError:
                    continue

        if final_text_response:
            return final_text_response

        if json_data_buffers:
            full_raw_str = "".join(json_data_buffers).strip()
            try:
                return json.dumps(json.loads(full_raw_str))
            except Exception:
                return full_raw_str

        return _FRIENDLY_CHATBOT_FALLBACK

    def _get_responses_success_concurrent(
        self, docs: list, user_name: str, model: Optional[str] = None, should_stop=None,
    ):
        """Fetch Success Companion responses for many questions concurrently.

        Same pattern as `_get_responses_gtm_concurrent`: bounded concurrency
        (`SUCCESS_CONCURRENCY`), a per-question timeout (`SUCCESS_TIMEOUT_SECONDS`),
        and error/timeout retries (`SUCCESS_RESPONSE_RETRIES`).
        """
        targets = [
            (idx, doc.get("question"))
            for idx, doc in enumerate(docs)
            if doc.get("question") and doc.get("groundtruth")
        ]
        if not targets:
            return {}, {}

        return asyncio.run(
            _gather_success_responses(self, targets, user_name, model, should_stop),
        )

    async def _fetch_success_companion_response(
        self, question: str, user_name: str, model: Optional[str] = None,
    ) -> str:
        """Call Success Companion dev/prod Databricks App via WebSocket (single question)."""
        app_url = config.success_companion_app_url
        if not app_url or not app_url.strip():
            return await asyncio.to_thread(
                self._fetch_llm_fallback_response, question, model
            )

        ws_endpoint = f"{app_url.replace('https://', 'wss://').rstrip('/')}/ws"

        oauth_token = self._get_gtm_oauth_token()
        user_email = user_name if user_name else config.gtm_companion_default_user

        payload = build_gtm_companion_payload(question, model)
        if model:
            print(f"Success Companion request — model override: {model}")
        headers = {
            "Authorization": f"Bearer {oauth_token}",
            "x-forwarded-preferred-username": user_email,
            "x-forwarded-access-token": oauth_token,
        }

        final_text_response = ""
        json_data_buffers = []

        async with websockets.connect(ws_endpoint, additional_headers=headers) as ws:
            await ws.send(json.dumps(payload))

            async for raw_message in ws:
                try:
                    event = json.loads(raw_message)
                    custom_outputs = event.get("custom_outputs", {})
                    msg_status = custom_outputs.get("message_status", "")
                    msg_type = custom_outputs.get("message_type", "")
                    content = event.get("delta", {}).get("content", "")

                    if msg_status == "last_message":
                        if msg_type == _MSG_TYPE_TEXT_JSON:
                            json_data_buffers.append(content)
                        else:
                            final_text_response = content
                        break
                except json.JSONDecodeError:
                    continue

        if final_text_response:
            return final_text_response

        if json_data_buffers:
            full_raw_str = "".join(json_data_buffers).strip()
            try:
                return json.dumps(json.loads(full_raw_str))
            except Exception:
                return full_raw_str

        return _FRIENDLY_CHATBOT_FALLBACK

    def _get_responses_deal_concurrent(
        self, docs: list, user_name: str, model: Optional[str] = None, should_stop=None,
    ):
        """Fetch Deal Companion responses for many questions concurrently.

        Same pattern as `_get_responses_gtm_concurrent`: bounded concurrency
        (`DEAL_CONCURRENCY`), a per-question timeout (`DEAL_TIMEOUT_SECONDS`),
        and error/timeout retries (`DEAL_RESPONSE_RETRIES`).
        """
        targets = [
            (idx, doc.get("question"))
            for idx, doc in enumerate(docs)
            if doc.get("question") and doc.get("groundtruth")
        ]
        if not targets:
            return {}, {}

        return asyncio.run(
            _gather_deal_responses(self, targets, user_name, model, should_stop),
        )

    async def _fetch_deal_companion_response(
        self, question: str, user_name: str, model: Optional[str] = None,
    ) -> str:
        """Call Deal Companion dev/prod Databricks App via WebSocket (single question)."""
        app_url = config.deal_companion_app_url
        if not app_url or not app_url.strip():
            return await asyncio.to_thread(
                self._fetch_llm_fallback_response, question, model
            )

        ws_endpoint = f"{app_url.replace('https://', 'wss://').rstrip('/')}/ws"

        oauth_token = self._get_gtm_oauth_token()
        user_email = user_name if user_name else config.gtm_companion_default_user

        payload = build_gtm_companion_payload(question, model)
        if model:
            print(f"Deal Companion request — model override: {model}")
        headers = {
            "Authorization": f"Bearer {oauth_token}",
            "x-forwarded-preferred-username": user_email,
            "x-forwarded-access-token": oauth_token,
        }

        final_text_response = ""
        json_data_buffers = []

        async with websockets.connect(ws_endpoint, additional_headers=headers) as ws:
            await ws.send(json.dumps(payload))

            async for raw_message in ws:
                try:
                    event = json.loads(raw_message)
                    custom_outputs = event.get("custom_outputs", {})
                    msg_status = custom_outputs.get("message_status", "")
                    msg_type = custom_outputs.get("message_type", "")
                    content = event.get("delta", {}).get("content", "")

                    if msg_status == "last_message":
                        if msg_type == _MSG_TYPE_TEXT_JSON:
                            json_data_buffers.append(content)
                        else:
                            final_text_response = content
                        break
                except json.JSONDecodeError:
                    continue

        if final_text_response:
            return final_text_response

        if json_data_buffers:
            full_raw_str = "".join(json_data_buffers).strip()
            try:
                return json.dumps(json.loads(full_raw_str))
            except Exception:
                return full_raw_str

        return _FRIENDLY_CHATBOT_FALLBACK
