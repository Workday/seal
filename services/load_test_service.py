"""
Load Test Service

Runs a load test against a target Databricks App in-process: opens a
WebSocket connection per simulated request (matching the app's real chat
protocol — see ``_run_single_request``), authenticates with a Databricks
OAuth token (same client-credentials flow used for GTM Companion in
evaluation_service.py), and classifies the streamed chunks to compute
TTFT / inter-token / total / complete timings. Progress and results are
written to Mongo as the run progresses; there is no external job — polling
just re-reads Mongo.

Chunk-classification rules (verified against real traffic — see the
chat_metrics.ipynb this was ported from):
  - skip empty deltas
  - skip anything where custom_outputs.stream_mode != "messages" (status
    messages like "Working..." use a different stream_mode)
  - the chunk with custom_outputs.message_status == "last_message" is the
    end-of-response signal, not a token — it ends the read loop
  - the chunk whose content equals that final aggregated content is a
    duplicate, not a new token — skip it
"""

import ast
import asyncio
import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from core.time_utils import utc_now
from typing import Any, Dict, List, Optional, Tuple

import requests
import websockets

from core import config
from core.mongo_db import MongoDB

logger = logging.getLogger(__name__)

MAX_USERS = 50
MAX_REQUESTS_PER_USER = 50
WS_TIMEOUT_S = 120.0
CONNECT_TIMEOUT_S = 20.0
# Matches GTM_TIMEOUT_SECONDS in evaluation_service.py — same target app,
# same tolerance for how long a single response can take under load.
REQUEST_TIMEOUT_S = 300.0

# load_test_id -> cancellation flag for the in-flight background run.
# Process-local (this app runs as a single uvicorn process) — same pattern
# as the existing BackgroundScheduler's in-memory job registry in app.py.
_CANCEL_EVENTS: Dict[str, threading.Event] = {}

# A test in one of these states is still generating load and must be
# terminated before it can be deleted.
_ACTIVE_STATUSES = frozenset({"RUNNING", "PENDING"})

# Databricks Model Serving endpoints speak HTTP (no WebSocket); Databricks
# Apps speak the WebSocket chat protocol on /ws.
_SERVING_PATH = "/serving-endpoints/"
# Longest stored question we try to parse as a request object.
_MAX_PARSE_CHARS = 100_000


def _is_serving_endpoint(host: str) -> bool:
    return _SERVING_PATH in (host or "")


def _invocations_url(host: str) -> str:
    """Accept .../serving-endpoints/<name> or .../serving-endpoints/<name>/invocations."""
    url = host.strip().rstrip("/")
    if "://" not in url:
        url = f"https://{url}"
    return url if url.endswith("/invocations") else f"{url}/invocations"


def _content_text(content: Any) -> str:
    """Text of a message ``content`` that is a string or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(p.get("text") or "") for p in content
            if isinstance(p, dict) and p.get("type") in (None, "text", "input_text", "output_text")
        )
    return ""


def _parse_question(raw: Any) -> Tuple[str, Dict[str, Any]]:
    """Return ``(question_text, custom_inputs)`` for a stored question.

    Questions imported from MLflow traces are stored as the text of the whole
    agent request, e.g. ``"{'req': {..., 'input': [{'role': 'user',
    'content': '...'}], 'custom_inputs': {...}}}"``. Sending that verbatim
    makes the agent answer a Python dict, so pull out the last user message.
    Plain questions are returned unchanged. ``ast.literal_eval`` only accepts
    literals, so stored text is never executed.
    """
    text = raw if isinstance(raw, str) else str(raw)
    stripped = text.strip()
    if not stripped.startswith("{") or len(stripped) > _MAX_PARSE_CHARS:
        return text, {}
    try:
        obj = json.loads(stripped)
    except ValueError:
        try:
            obj = ast.literal_eval(stripped)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            return text, {}
    if not isinstance(obj, dict):
        return text, {}
    req = obj.get("req") if isinstance(obj.get("req"), dict) else obj
    messages = req.get("input") or req.get("messages") or []
    if isinstance(messages, str):
        user_texts = [messages]
    else:
        user_texts = [
            _content_text(m.get("content")) for m in messages
            if isinstance(m, dict) and m.get("role") == "user"
        ]
    user_texts = [t for t in user_texts if t and t.strip()]
    if not user_texts:
        return text, {}
    custom = req.get("custom_inputs")
    return user_texts[-1], (custom if isinstance(custom, dict) else {})


def _item_text(item: Any) -> str:
    """Text of a Responses API output item (only assistant messages count)."""
    if not isinstance(item, dict) or item.get("type") != "message":
        return ""
    return _content_text(item.get("content"))


def _json_response_text(data: Any) -> str:
    """Answer text from a non-streaming Responses or chat-completions body."""
    if not isinstance(data, dict):
        return ""
    if isinstance(data.get("output"), list):
        return "".join(_item_text(i) for i in data["output"])
    choices = data.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return _content_text((choices[0].get("message") or {}).get("content"))
    return ""


def _empty_result(user_idx: int, req_idx: int, question: str) -> Dict[str, Any]:
    return {
        "user": user_idx,
        "request": req_idx,
        "question": question,
        "t_send_epoch": None,
        "ttft_ms": None,
        "total_time_ms": None,
        "complete_time_ms": None,
        "inter_token_ms": [],
        "chunks": 0,
        "content_length": 0,
        "success": False,
        "error": None,
        "response_preview": "",
    }


class LoadTestService:
    """Service for creating, running in-process, and tracking load tests."""

    def __init__(self, db: MongoDB):
        self.db = db

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize(doc: dict) -> dict:
        doc = dict(doc)
        doc["_id"] = str(doc["_id"])
        if "created_at" in doc and doc["created_at"] is not None:
            doc["created_at"] = str(doc["created_at"])
        if "updated_at" in doc and doc["updated_at"] is not None:
            doc["updated_at"] = str(doc["updated_at"])
        return doc

    def _load_tests(self):
        return self.db.get_collection(config.load_tests_collection)

    def _questions(self):
        return self.db.get_collection(config.collection_name)

    def _update(self, load_test_id: str, fields: Dict[str, Any]) -> None:
        fields = {**fields, "updated_at": utc_now()}
        self._load_tests().update_one({"load_test_id": load_test_id}, {"$set": fields})

    @staticmethod
    def _get_oauth_token() -> str:
        """Mint a Databricks OAuth token via client-credentials — same flow
        used for GTM Companion in evaluation_service.py."""
        token_url = f"{config.databricks_hostname.rstrip('/')}/oidc/v1/token"
        response = requests.post(
            token_url,
            data={"grant_type": "client_credentials", "scope": "all-apis"},
            auth=(config.databricks_client_id, config.databricks_client_secret),
            timeout=15,
        )
        response.raise_for_status()
        token = response.json().get("access_token", "")
        if not token:
            raise RuntimeError("Databricks OAuth token missing from response")
        return token

    # ------------------------------------------------------------------
    # Question sets (reuses existing ground-truth question sets — no
    # separate Questions CRUD feature)
    # ------------------------------------------------------------------

    def list_question_sets(self, user_id: str) -> List[Dict[str, Any]]:
        pipeline = [
            {"$match": {"user_name": user_id, "question_set_id": {"$ne": None}}},
            {"$group": {"_id": "$question_set_id", "count": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        ]
        rows = list(self._questions().aggregate(pipeline))
        return [
            {"question_set_id": r["_id"], "name": r["_id"], "count": r["count"]}
            for r in rows
        ]

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def list_load_tests(self) -> List[Dict[str, Any]]:
        docs = list(self._load_tests().find().sort("created_at", -1))
        return [self._serialize(d) for d in docs]

    def get_load_test(self, load_test_id: str) -> Optional[Dict[str, Any]]:
        doc = self._load_tests().find_one({"load_test_id": load_test_id})
        return self._serialize(doc) if doc else None

    def create_load_test(self, payload: Dict[str, Any], user_id: str) -> Dict[str, Any]:
        question_set_id = payload["question_set_id"]
        questions = [
            q.get("question")
            for q in self._questions().find(
                {"user_name": user_id, "question_set_id": question_set_id},
                {"question": 1, "_id": 0},
            )
            if q.get("question")
        ]
        if not questions:
            raise ValueError(f"Question set '{question_set_id}' not found")

        num_users = payload.get("num_users", 5)
        requests_per_user = payload.get("requests_per_user", 1)
        if not 1 <= num_users <= MAX_USERS:
            raise ValueError(f"num_users must be between 1 and {MAX_USERS}")
        if not 1 <= requests_per_user <= MAX_REQUESTS_PER_USER:
            raise ValueError(f"requests_per_user must be between 1 and {MAX_REQUESTS_PER_USER}")

        load_test_id = str(uuid.uuid4())
        now = utc_now()
        ramp_up_seconds = payload.get("ramp_up_seconds", 10)

        doc = {
            "load_test_id": load_test_id,
            "host": payload["host"],
            "num_users": num_users,
            "requests_per_user": requests_per_user,
            "ramp_up_seconds": ramp_up_seconds,
            "question_set_id": question_set_id,
            "question_set_name": question_set_id,
            "status": "RUNNING",
            "results": None,
            "error_message": None,
            "created_at": now,
            "updated_at": now,
            "created_by": user_id,
        }
        self._load_tests().insert_one(doc)

        _CANCEL_EVENTS[load_test_id] = threading.Event()
        threading.Thread(
            target=self._run_load_test,
            args=(load_test_id, doc["host"], questions, num_users, requests_per_user, ramp_up_seconds, user_id),
            daemon=True,
        ).start()

        return self._serialize(doc)

    # ------------------------------------------------------------------
    # In-process load generation (WebSocket, matches the target app's real
    # chat protocol)
    # ------------------------------------------------------------------

    def _run_load_test(
        self,
        load_test_id: str,
        host: str,
        questions: List[str],
        num_users: int,
        requests_per_user: int,
        ramp_up_seconds: float,
        user_id: str,
    ) -> None:
        try:
            oauth_token = self._get_oauth_token()
        except Exception as exc:
            logger.warning(
                "Load test %s: could not authenticate with Databricks (%s)",
                load_test_id, type(exc).__name__,
            )
            self._update(load_test_id, {"status": "FAILED", "error_message": f"OAuth token error: {exc}"})
            _CANCEL_EVENTS.pop(load_test_id, None)
            return

        cancel_event = _CANCEL_EVENTS.get(load_test_id) or threading.Event()
        results: List[Dict[str, Any]] = []
        results_lock = threading.Lock()
        delay_step = (ramp_up_seconds / num_users) if num_users > 1 else 0

        def run_user(user_idx: int) -> None:
            time.sleep(delay_step * user_idx)
            for req_idx in range(requests_per_user):
                if cancel_event.is_set():
                    return
                raw_question = questions[(user_idx * requests_per_user + req_idx) % len(questions)]
                question, custom_inputs = _parse_question(raw_question)
                if _is_serving_endpoint(host):
                    result = self._run_serving_request(
                        host, question, custom_inputs, user_idx, req_idx, oauth_token,
                    )
                else:
                    result = self._run_single_request(host, question, user_idx, req_idx, oauth_token, user_id)
                with results_lock:
                    results.append(result)

        try:
            with ThreadPoolExecutor(max_workers=num_users) as pool:
                futures = [pool.submit(run_user, i) for i in range(num_users)]
                for f in as_completed(futures):
                    f.result()
            status = "CANCELLED" if cancel_event.is_set() else "COMPLETED"
            self._update(load_test_id, {"status": status, "results": results})
        except Exception as exc:
            logger.exception("Load test %s failed", load_test_id)
            self._update(load_test_id, {
                "status": "FAILED",
                "error_message": str(exc),
                "results": results,
            })
        finally:
            _CANCEL_EVENTS.pop(load_test_id, None)

    @staticmethod
    def _run_serving_request(
        host: str,
        question: str,
        custom_inputs: Dict[str, Any],
        user_idx: int,
        req_idx: int,
        oauth_token: str,
    ) -> Dict[str, Any]:
        """Send one question to a Model Serving endpoint over HTTP and time it.

        Uses the Responses API body with ``stream: true``. TTFT is the time to
        the first streamed event; agents that do not stream tokens emit one
        ``response.output_item.done`` per tool call / message, so ``chunks``
        counts events. The answer is the text of the assistant message items
        (or the concatenated text deltas for token-streaming agents).
        """
        result = _empty_result(user_idx, req_idx, question)
        body: Dict[str, Any] = {"input": [{"role": "user", "content": question}], "stream": True}
        if custom_inputs:
            body["custom_inputs"] = custom_inputs
        event_times: List[float] = []
        message_texts: List[str] = []
        deltas: List[str] = []
        t_send = time.time()
        result["t_send_epoch"] = t_send

        def elapsed_ms() -> float:
            return round((time.time() - t_send) * 1000, 2)

        try:
            with requests.post(
                _invocations_url(host),
                headers={"Authorization": f"Bearer {oauth_token}"},
                json=body,
                stream=True,
                timeout=(CONNECT_TIMEOUT_S, WS_TIMEOUT_S),
            ) as resp:
                if resp.status_code != 200:
                    result["error"] = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    result["total_time_ms"] = elapsed_ms()
                    return result
                if "text/event-stream" not in resp.headers.get("content-type", ""):
                    event_times.append(time.time())
                    message_texts.append(_json_response_text(resp.json()))
                else:
                    for line in resp.iter_lines(decode_unicode=True):
                        if time.time() - t_send > REQUEST_TIMEOUT_S:
                            result["error"] = f"Request timed out after {REQUEST_TIMEOUT_S:.0f}s"
                            break
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            event = json.loads(payload)
                        except ValueError:
                            continue
                        event_times.append(time.time())
                        kind = event.get("type")
                        if kind == "response.output_text.delta":
                            deltas.append(str(event.get("delta") or ""))
                        elif kind == "response.output_item.done":
                            message_texts.append(_item_text(event.get("item")))
                        elif kind == "error" or event.get("error"):
                            result["error"] = str(event.get("error") or event.get("message") or event)[:300]
                        elif isinstance(event.get("choices"), list) and event["choices"]:
                            delta = (event["choices"][0] or {}).get("delta") or {}
                            deltas.append(_content_text(delta.get("content")))
        except requests.RequestException as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"[:300]
            result["total_time_ms"] = elapsed_ms()
            return result

        answer = "".join(message_texts) or "".join(deltas)
        if event_times:
            result["ttft_ms"] = round((event_times[0] - t_send) * 1000, 2)
            result["total_time_ms"] = round((event_times[-1] - t_send) * 1000, 2)
            result["inter_token_ms"] = [
                round((event_times[i] - event_times[i - 1]) * 1000, 2) for i in range(1, len(event_times))
            ]
        else:
            result["total_time_ms"] = elapsed_ms()
        result["complete_time_ms"] = elapsed_ms()
        result["chunks"] = len(event_times)
        result["content_length"] = len(answer)
        result["response_preview"] = answer[:500]
        if not answer and not result["error"]:
            result["error"] = "Endpoint returned no answer text"
        result["success"] = bool(answer) and not result["error"]
        return result

    @staticmethod
    def _run_single_request(
        host: str,
        question: str,
        user_idx: int,
        req_idx: int,
        oauth_token: str,
        user_id: str,
    ) -> Dict[str, Any]:
        """Send one question over WebSocket and capture streaming metrics.

        Stream anatomy (from real traffic):
            1. Empty delta                              -> skip
            2. "Working..." (stream_mode != "messages") -> skip (status, not content)
            3..N-2. real tokens (stream_mode=="messages") -> first/last = TTFT/total
            N-1. aggregated duplicate (content == final) -> skip
            N.   message_status == "last_message"       -> end signal, not a token
        """
        async def _do_request() -> Dict[str, Any]:
            hostname = host.split("://", 1)[1] if "://" in host else host
            ws_url = f"wss://{hostname.rstrip('/')}/ws"
            headers = {
                "Authorization": f"Bearer {oauth_token}",
                "x-forwarded-preferred-username": user_id,
                "x-forwarded-access-token": oauth_token,
            }
            payload = {
                "messages": [{"content": question, "role": "user"}],
                "stream": True,
                "agentic_flag": "false",
                "temperature": 0,
                "conversation_id": str(uuid.uuid4()),
                "message_id": str(uuid.uuid4()),
                "isWorkflow": False,
                "workflowParam": {},
                "run_as_user_id": user_id,
            }

            result: Dict[str, Any] = {
                "user": user_idx,
                "request": req_idx,
                "question": question,
                "t_send_epoch": None,
                "ttft_ms": None,
                "total_time_ms": None,
                "complete_time_ms": None,
                "inter_token_ms": [],
                "chunks": 0,
                "content_length": 0,
                "success": False,
                "error": None,
                "response_preview": "",
            }

            raw_chunks: List[Any] = []
            last_msg_content: Optional[str] = None
            t_complete: Optional[float] = None

            ws = await asyncio.wait_for(
                websockets.connect(ws_url, additional_headers=headers),
                timeout=CONNECT_TIMEOUT_S,
            )
            async with ws:
                t_send = time.time()
                result["t_send_epoch"] = t_send
                await ws.send(json.dumps(payload))

                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=WS_TIMEOUT_S)
                    except asyncio.TimeoutError:
                        break
                    except websockets.exceptions.ConnectionClosed:
                        # Server closed the socket to signal "response finished" —
                        # not every response sends an explicit last_message
                        # marker before doing so. Treat like a normal end of
                        # stream and process whatever was already received.
                        break
                    if not raw:
                        break
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    t_recv = time.time()
                    raw_chunks.append((t_recv, data))

                    if data.get("custom_outputs", {}).get("message_status") == "last_message":
                        last_msg_content = data.get("delta", {}).get("content", "")
                        t_complete = t_recv
                        break

            streaming_tokens = []
            for t, data in raw_chunks:
                content = data.get("delta", {}).get("content", "")
                custom = data.get("custom_outputs", {})
                if not content:
                    continue
                if custom.get("stream_mode", "") != "messages":
                    continue
                if custom.get("message_status") == "last_message":
                    continue
                if last_msg_content and content == last_msg_content:
                    continue
                streaming_tokens.append((t, content))

            if streaming_tokens:
                t_first = streaming_tokens[0][0]
                t_last = streaming_tokens[-1][0]
                ttft_ms = (t_first - t_send) * 1000
                total_ms = (t_last - t_send) * 1000
                inter_token = [
                    round((streaming_tokens[i][0] - streaming_tokens[i - 1][0]) * 1000, 2)
                    for i in range(1, len(streaming_tokens))
                ]
                full_response = last_msg_content or "".join(c for _, c in streaming_tokens)
                complete_ms = (t_complete - t_send) * 1000 if t_complete else round(total_ms, 2)
                result.update({
                    "ttft_ms": round(ttft_ms, 2),
                    "total_time_ms": round(total_ms, 2),
                    "complete_time_ms": round(complete_ms, 2),
                    "inter_token_ms": inter_token,
                    "chunks": len(streaming_tokens),
                    "content_length": len(full_response),
                    "success": True,
                    "response_preview": full_response[:500],
                })
            else:
                elapsed_ms = (time.time() - t_send) * 1000
                complete_ms = (t_complete - t_send) * 1000 if t_complete else round(elapsed_ms, 2)
                full_response = last_msg_content or ""
                result.update({
                    "total_time_ms": round(elapsed_ms, 2),
                    "complete_time_ms": round(complete_ms, 2),
                    "success": bool(last_msg_content),
                    "content_length": len(full_response),
                    "response_preview": full_response[:500],
                })

            return result

        try:
            return asyncio.run(asyncio.wait_for(_do_request(), timeout=REQUEST_TIMEOUT_S))
        except asyncio.TimeoutError:
            error = f"Request timed out after {REQUEST_TIMEOUT_S:.0f}s (no response from host)"
            logger.warning("Load test request to %s timed out for user=%s request=%s", host, user_idx, req_idx)
            return {
                "user": user_idx,
                "request": req_idx,
                "question": question,
                "t_send_epoch": time.time(),
                "ttft_ms": None,
                "total_time_ms": None,
                "complete_time_ms": None,
                "inter_token_ms": [],
                "chunks": 0,
                "content_length": 0,
                "success": False,
                "error": error,
                "response_preview": "",
            }
        except Exception as exc:
            logger.warning("Load test request to %s failed for user=%s request=%s: %s", host, user_idx, req_idx, exc)
            return {
                "user": user_idx,
                "request": req_idx,
                "question": question,
                "t_send_epoch": time.time(),
                "ttft_ms": None,
                "total_time_ms": None,
                "complete_time_ms": None,
                "inter_token_ms": [],
                "chunks": 0,
                "content_length": 0,
                "success": False,
                "error": str(exc),
                "response_preview": "",
            }

    # ------------------------------------------------------------------
    # Lifecycle: poll (re-reads Mongo — the background thread writes
    # progress directly, there is no external job to check) and cancel.
    # ------------------------------------------------------------------

    def poll_load_test(self, load_test_id: str) -> Dict[str, Any]:
        doc = self._load_tests().find_one({"load_test_id": load_test_id})
        if not doc:
            raise LookupError("Load test not found")
        return self._serialize(doc)

    def cancel_load_test(self, load_test_id: str) -> Dict[str, Any]:
        doc = self._load_tests().find_one({"load_test_id": load_test_id})
        if not doc:
            raise LookupError("Load test not found")
        if doc.get("status") != "RUNNING":
            raise ValueError("Only running tests can be cancelled")

        event = _CANCEL_EVENTS.get(load_test_id)
        if event:
            event.set()

        self._update(load_test_id, {"status": "CANCELLED"})
        doc["status"] = "CANCELLED"
        return self._serialize(doc)

    @staticmethod
    def can_delete(doc: Dict[str, Any], user_id: Optional[str], is_admin: bool = False) -> bool:
        """Only the user who created the test, or an admin, may delete it.

        Tests without a recorded owner can only be deleted by an admin.
        """
        if is_admin:
            return True
        owner = str(doc.get("created_by") or "").strip().lower()
        caller = str(user_id or "").strip().lower()
        return bool(owner) and owner == caller

    def delete_load_test(
        self, load_test_id: str, user_id: Optional[str], is_admin: bool = False,
    ) -> Dict[str, Any]:
        """Delete a finished load test (owner or admin only).

        Raises LookupError if it does not exist, PermissionError if the caller
        is neither its owner nor an admin, and ValueError while it is still
        running (terminate it first).
        """
        doc = self._load_tests().find_one({"load_test_id": load_test_id})
        if not doc:
            raise LookupError("Load test not found")
        if not self.can_delete(doc, user_id, is_admin):
            raise PermissionError("Only the owner or an admin can delete this load test")
        if doc.get("status") in _ACTIVE_STATUSES:
            raise ValueError("Terminate the running load test before deleting it")
        self._load_tests().delete_one({"load_test_id": load_test_id})
        _CANCEL_EVENTS.pop(load_test_id, None)
        return {"status": "deleted", "load_test_id": load_test_id}
