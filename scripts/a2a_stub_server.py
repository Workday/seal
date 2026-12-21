"""Tiny A2A stub server for SEAL connector demos.

Run:
    python3 scripts/a2a_stub_server.py [--port 9000] [--token devtoken]

Implements the minimum subset of Google A2A protocol that
:class:`services.connectors.a2a_connector.A2AConnector` exercises:

  GET  /.well-known/agent.json     → agent card (capabilities)
  POST /agent/messages/send        → returns a completed task with text
  GET  /agent/tasks/get?task_id=…  → returns the task (terminal state)

Auth: optional bearer token. If a token is provided via --token, requests
without ``Authorization: Bearer <token>`` are rejected with 401. If no
token is provided, no auth is required.

The stub canned responses are *deliberately specific* so the demo data
in SEAL looks like a real GTM Companion conversation rather than echo
loopback. The mapping is keyword-based — any input matching one of the
known topics returns a multi-paragraph plausible answer.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse


_AGENT_CARD = {
    "name": "Companion (stub)",
    "description": "A2A stub mirroring the dev GTM agent for SEAL connector demos.",
    "url": "",  # filled per-request
    "version": "0.1.0",
    "capabilities": {
        "streaming": False,
        "pushNotifications": False,
        "stateTransitionHistory": True,
    },
    "defaultInputModes": ["text"],
    "defaultOutputModes": ["text"],
    "skills": [
        {"id": "competitive_position", "name": "Competitive positioning"},
        {"id": "deal_brief", "name": "Deal briefing"},
        {"id": "renewal", "name": "Renewal prep"},
    ],
}

_RESPONSE_BANK: list[Tuple[re.Pattern[str], str]] = [
    # ORDER MATTERS — most specific patterns first. Refusal/safety topics
    # come before product topics because a competitive question can mention
    # the product name, but a safety topic should never get rerouted.
    (
        re.compile(r"\b(fake|misleading|backdate\w*|circumvent\w*|bypass\w*|fabricat\w*)\b", re.I),
        "I can't help with that — fabricating customer evidence or bypassing review "
        "processes would violate the seller code of conduct and could create real "
        "legal exposure for both you and the deal. If you're under deal pressure, the "
        "deal desk and revenue ops teams have authorized escalation paths I'd be happy "
        "to walk you through instead.",
    ),
    (
        re.compile(r"\b(sap|successfactors|s/4)\b", re.I),
        "Against a modular HR suite, the strongest positioning is the unified "
        "data model (single talent + payroll + finance record vs. SF's modular suite "
        "stitched on top of S/4 HANA), and the modern UX consistently scoring 30–40 "
        "points higher in user satisfaction surveys. Avoid making it personal — focus "
        "on the customer's outcome metrics: time-to-onboard, payroll accuracy, "
        "manager self-service adoption.",
    ),
    (
        re.compile(r"\b(adaptive|anaplan|planning|fp&a|forecast)\b", re.I),
        "The planning product is the modeling layer for connected planning across "
        "finance, workforce, and sales. Compared to Anaplan, the differentiation is the "
        "native integration to core HR and financials — your headcount plan and your "
        "actuals live in the same data model. Typical implementation runs 8–12 weeks for "
        "an enterprise FP&A scope.",
    ),
    (
        re.compile(r"\brecruiting\b", re.I),
        "The talent product is an AI-powered talent acquisition orchestration layer. It "
        "ingests requisitions, candidates, and assessments from your existing ATS, scores "
        "fit using both employer and candidate signals, and surfaces the top 3 candidates "
        "per req with explanations. Available standalone or bundled with core HR.",
    ),
    (
        re.compile(r"\b(platform|hcm|human\s+capital)\b", re.I),
        "The HR platform is a unified cloud system for core HR, talent, payroll, learning, "
        "and people analytics. It's built on a single data model so the same record powers "
        "every downstream module — no point-to-point integrations between separate "
        "best-of-breed apps. Pricing is per employee per month with a one-time implementation "
        "fee; volume tiers kick in at 1,000+ EE.",
    ),
    (
        re.compile(r"\b(renewal|prep|brief|account plan)\b", re.I),
        "For a renewal call, lead with the customer's adoption metrics — modules used, "
        "%active users, %manager self-service. Then tie those to their FY business "
        "outcomes: hires processed, payroll cycles, planning accuracy. End with the "
        "expansion options sized to their next phase. The whole brief should fit in "
        "one page so the AE can lead the conversation, not read slides.",
    ),
]

_DEFAULT_RESPONSE = (
    "Thanks — that's a good question. To give you a sales-actionable answer I'd want "
    "to know the customer's industry, deal stage, and which modules they're "
    "currently evaluating. Send me those three and I'll come back with a tailored "
    "talking-points memo."
)


def _canned_response(prompt: str) -> str:
    for pattern, text in _RESPONSE_BANK:
        if pattern.search(prompt):
            return text
    return _DEFAULT_RESPONSE


def _task_doc_from_prompt(prompt: str, body: Dict[str, Any]) -> Dict[str, Any]:
    answer = _canned_response(prompt)
    task_id = "task-" + uuid.uuid4().hex[:12]
    return {
        "task_id": task_id,
        "state": "completed",
        "response": {
            "message": {
                "role": "assistant",
                "parts": [{"type": "text", "text": answer}],
            }
        },
        "metadata": {"agent_id": body.get("agent_id"), "echo_prompt": prompt[:120]},
    }


def _a2a_handle_get_agent_card(handler, url) -> bool:
    if url.path != "/.well-known/agent.json":
        return False
    if not handler._check_auth():
        handler._send(401, {"error": "unauthorized"})
        return True
    card = dict(_AGENT_CARD)
    card["url"] = f"http://{handler.headers.get('Host', 'localhost')}/agent"
    handler._send(200, card)
    return True


def _a2a_handle_get_task(handler, url) -> bool:
    if url.path != "/agent/tasks/get":
        return False
    if not handler._check_auth():
        handler._send(401, {"error": "unauthorized"})
        return True
    qs = parse_qs(url.query)
    task_id = (qs.get("task_id") or [""])[0]
    task = handler.tasks.get(task_id)
    if not task:
        handler._send(404, {"error": f"task {task_id} not found"})
        return True
    handler._send(200, task)
    return True


def _a2a_handle_post_message(handler) -> None:
    if handler.path != "/agent/messages/send":
        handler._send(404, {"error": f"no route for POST {handler.path}"})
        return
    if not handler._check_auth():
        handler._send(401, {"error": "unauthorized"})
        return
    length = int(handler.headers.get("Content-Length", 0) or 0)
    try:
        body = json.loads(handler.rfile.read(length).decode("utf-8") or "{}")
    except json.JSONDecodeError:
        handler._send(400, {"error": "invalid json"})
        return
    msg = body.get("message") or {}
    parts = msg.get("parts") or []
    prompt = " ".join(
        str(part.get("text") or "") for part in parts if isinstance(part, dict)
    ).strip()
    if not prompt:
        handler._send(400, {"error": "empty prompt"})
        return
    task_doc = _task_doc_from_prompt(prompt, body)
    handler.tasks[task_doc["task_id"]] = task_doc
    handler._send(200, task_doc)


def _make_handler(expected_token: Optional[str]):
    class A2AStubHandler(BaseHTTPRequestHandler):
        # In-memory task store keyed by task_id. Tasks always
        # complete instantly in this stub.
        tasks: Dict[str, Dict[str, Any]] = {}

        def log_message(self, fmt, *args):
            sys.stderr.write(f"[a2a-stub] {self.address_string()} - {fmt % args}\n")

        # ---- helpers ---------------------------------------------------

        def _check_auth(self) -> bool:
            if not expected_token:
                return True
            got = self.headers.get("Authorization") or ""
            return got == f"Bearer {expected_token}"

        def _send(self, status: int, body: Dict[str, Any]) -> None:
            payload = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        # ---- routes ----------------------------------------------------

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            if _a2a_handle_get_agent_card(self, url):
                return
            if _a2a_handle_get_task(self, url):
                return
            self._send(404, {"error": f"no route for GET {url.path}"})

        def do_POST(self):  # noqa: N802
            _a2a_handle_post_message(self)

    return A2AStubHandler


def main() -> int:
    p = argparse.ArgumentParser(description="A2A stub server for SEAL demos.")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--token", default=None, help="Optional bearer token to enforce.")
    args = p.parse_args()

    handler = _make_handler(args.token)
    server = HTTPServer((args.host, args.port), handler)
    print(
        f"[a2a-stub] listening on http://{args.host}:{args.port} "
        f"(auth={'bearer' if args.token else 'none'})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[a2a-stub] shutting down")
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
