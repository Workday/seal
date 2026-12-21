"""Tiny HTTP client for the SEAL REST API.

Uses `urllib` so the CLI install has zero transitive deps beyond PyYAML. The
client surface is intentionally minimal — just the endpoints ADR-024 Phase 1
calls out: run_evaluation, get_evaluation_job_run_staus, get_evaluation_scores,
monitoring drift, test_connection, list_evaluations.

Auth: SEAL's API uses the `x-forwarded-preferred-username` header for user
attribution (see app.py). An optional bearer token is sent when present so a
reverse proxy upstream of SEAL can still enforce it without breaking the CLI.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, Optional


class APIError(RuntimeError):
    """Non-2xx response from SEAL."""


def _connection(parts: urllib.parse.SplitResult, timeout: int) -> http.client.HTTPConnection:
    """Open a stdlib connection for an http(s) URL. Only http/https are
    accepted, so a configured base_url can never switch to another scheme."""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise APIError("base_url must be an http(s) URL")
    try:
        port = parts.port
    except ValueError as e:
        raise APIError(f"base_url has an invalid port: {e}") from e
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    return cls(parts.hostname, port, timeout=timeout)


@dataclass
class SealClient:
    base_url: str
    user: str
    api_key: Optional[str] = None
    timeout: int = 30

    def _headers(self) -> Dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-forwarded-preferred-username": self.user,
        }
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
    ) -> Any:
        parts = urllib.parse.urlsplit(self.base_url.rstrip("/") + path)
        target = parts.path or "/"
        query = urllib.parse.urlencode(params) if params else parts.query
        if query:
            target += "?" + query
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        conn = _connection(parts, self.timeout)
        try:
            conn.request(method, target, body=data, headers=self._headers())
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            if resp.status >= 300:
                raise APIError(
                    f"{method} {path} -> HTTP {resp.status}: {raw[:500]}"
                )
            if not raw:
                return None
            return json.loads(raw)
        except (OSError, http.client.HTTPException) as e:
            raise APIError(f"{method} {path} -> connection error: {e}") from e
        finally:
            conn.close()

    def list_evaluations(self) -> Any:
        return self._request("GET", "/evaluation/get_evaluation_list")

    def resolve_evaluation_id(self, name: str) -> str:
        """Lookup the _id of an evaluation by its evaluation_name. Raises if
        zero or multiple matches to avoid the CLI silently running the wrong
        suite."""
        evals = self.list_evaluations() or []
        matches = [
            e for e in evals
            if isinstance(e, dict) and e.get("evaluation_name") == name
        ]
        if not matches:
            raise APIError(f"no evaluation named {name!r} found")
        if len(matches) > 1:
            raise APIError(
                f"multiple evaluations named {name!r} found; "
                f"use evaluation.id in config instead"
            )
        doc = matches[0]
        _id = doc.get("_id")
        if not _id:
            raise APIError(f"evaluation {name!r} has no _id in response")
        return str(_id)

    def run_evaluation(self, eval_id: str) -> str:
        """Trigger an evaluation run. Returns the job run_id."""
        resp = self._request(
            "POST",
            "/evaluation/run_evaluation",
            body={"_id": eval_id},
        )
        if not isinstance(resp, dict) or "run_id" not in resp:
            raise APIError(f"run_evaluation returned unexpected shape: {resp!r}")
        return str(resp["run_id"])

    def get_job_status(self, run_id: str) -> Dict[str, Any]:
        resp = self._request(
            "GET",
            "/evaluation/get_evaluation_job_run_staus",
            params={"run_id": run_id},
        )
        if not isinstance(resp, dict):
            raise APIError(f"status endpoint returned non-dict: {resp!r}")
        return resp

    def wait_for_completion(
        self,
        run_id: str,
        deadline_seconds: int = 900,
        poll_interval: float = 3.0,
    ) -> str:
        """Block until the job reaches a terminal state. Returns the terminal
        result_state ('SUCCESS' | 'FAILED'). Raises on timeout."""
        start = time.monotonic()
        while True:
            status = self.get_job_status(run_id)
            state = (status.get("state") or {}) if isinstance(status, dict) else {}
            life = state.get("life_cycle_state")
            result = state.get("result_state")
            if life == "TERMINATED":
                return str(result or "UNKNOWN")
            if time.monotonic() - start > deadline_seconds:
                raise APIError(
                    f"timed out after {deadline_seconds}s waiting for run {run_id} "
                    f"(last state: {life} / {result})"
                )
            time.sleep(poll_interval)

    def get_latest_scores(self, eval_id: str) -> Optional[list]:
        """Latest result batch from /evaluation/get_evaluation_scores. Returns
        `None` when no runs have landed yet, so the caller can distinguish
        'new evaluation' from 'regressed to empty'."""
        resp = self._request(
            "POST",
            "/evaluation/get_evaluation_scores",
            body={"_id": eval_id},
        )
        if resp is None:
            return None
        if isinstance(resp, list):
            return resp
        # Defensive: some shapes wrap under `result`.
        if isinstance(resp, dict) and isinstance(resp.get("result"), list):
            return resp["result"]
        raise APIError(f"get_evaluation_scores returned unexpected shape: {type(resp)}")

    def get_drift(
        self,
        evaluation_name: str,
        window_size: int = 5,
        z_threshold: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"window_size": window_size}
        if z_threshold is not None:
            params["z_threshold"] = z_threshold
        resp = self._request(
            "GET",
            f"/monitoring/drift/{urllib.parse.quote(evaluation_name)}",
            params=params,
        )
        if not isinstance(resp, dict):
            raise APIError(f"drift endpoint returned non-dict: {resp!r}")
        return resp

    def test_connection(self, connection_payload: Dict[str, Any]) -> Any:
        """Calls the deprecated-alias-aware /evaluation/test_connection. The
        payload shape is forwarded verbatim — the CLI only validates that the
        server returns a value (no exception)."""
        return self._request(
            "POST",
            "/evaluation/test_connection",
            body=connection_payload,
        )

    def run_redteam_scan(
        self,
        target_connection: Dict[str, Any],
        strategy_ids: Optional[list] = None,
        scan_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Trigger an ADR-022 red-team scan and return the full scan document
        (scan_id, findings, summary). Synchronous — the server runs the full
        strategy library against the target and returns when done.
        """
        body: Dict[str, Any] = {"target_connection": target_connection}
        if strategy_ids:
            body["strategy_ids"] = list(strategy_ids)
        if scan_name:
            body["scan_name"] = scan_name
        resp = self._request("POST", "/redteam/scan", body=body)
        if not isinstance(resp, dict):
            raise APIError(f"/redteam/scan returned non-dict: {resp!r}")
        return resp

    def get_redteam_compliance_report(
        self,
        user_id: Optional[str] = None,
        all_users: bool = False,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Fetch the ADR-022 Phase 3 compliance report aggregate.

        When neither `user_id` nor `all_users` is supplied, the backend scopes
        the report to the calling user (via the x-forwarded-preferred-username
        header) — matches SEAL's default multi-tenant behaviour.
        """
        params: Dict[str, Any] = {}
        if all_users:
            params["all_users"] = "1"
        elif user_id:
            params["user_id"] = user_id
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        if limit is not None:
            params["limit"] = int(limit)
        resp = self._request("GET", "/redteam/compliance-report", params=params)
        if not isinstance(resp, dict):
            raise APIError(
                f"/redteam/compliance-report returned non-dict: {resp!r}"
            )
        return resp
