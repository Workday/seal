"""Agentforce daily-eval pipeline (one-click automation of the manual flow).

Chains four existing, unmodified building blocks so a single call does what
a person otherwise does by hand in the UI:

  1. Import   -> UCTableImportService.import_from_sql(fmt="agentforce")
  2. Convert  -> TraceImportService.convert_to_ground_truth (the
                 "Use in Eval Studio" toggle's backend)
  3. Create   -> insert an evaluation doc targeting
                 AGENTFORCE_TOXICITY_BIAS_CONNECTION
  4. Run      -> EvaluationService.run_evaluation

Each call to `run()` processes exactly one calendar day of Agentforce
traces — the day named by `params["date"]` (e.g. "2026-08-25"), or the
table's latest available day when no date is given. One day per call keeps
each evaluation's Mongo document and scoring batch bounded to ~1 day of
traffic, so a source table that only refreshes weekly (and may land several
days of traces at once) never has a whole week crammed into a single
evaluation — that used to blow past MongoDB's 16MB per-document limit and
made scoring more crash-prone. Catching up on several missed days is just
calling `run()` once per day (or once per picked date from the UI's date
list — see GET /agentforce-daily-eval/available-dates).

One Mongo document is written per call in RUNS_COLLECTION regardless of
outcome, so there is always a durable history to inspect, independent of
the in-memory task_store used for job polling.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from core.time_utils import utc_now
from typing import Optional

from bson import ObjectId

from core import config
from core.mongo_db import MongoDB
from services.evaluation_service import EvaluationService, AGENTFORCE_TOXICITY_BIAS_CONNECTION
from services.trace_import_service import TraceImportService
from services.uc_table_import_service import UCTableImportService

RUNS_COLLECTION = "agentforce_daily_eval_runs"
DEFAULT_SOURCE_TAG = "agentforce-daily"
# 0 = no cap; each import is already bounded to one calendar day (see
# DAY_WINDOW below), so the day boundary — not a row count — is what keeps
# each run's Mongo document small.
DEFAULT_LIMIT = 0

# Every run covers exactly one calendar day of the source table.
DAY_WINDOW = timedelta(days=1)


def _parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _fmt_ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class AgentforceDailyEvalService:
    def __init__(self, db: Optional[MongoDB] = None):
        self.db = db or MongoDB()
        self.runs_col = self.db.get_collection(RUNS_COLLECTION)

    def list_history(self, source_tag: str = DEFAULT_SOURCE_TAG, limit: int = 50) -> list:
        docs = list(
            self.runs_col.find({"source_tag": source_tag})
            .sort("started_at", -1)
            .limit(limit)
        )
        for d in docs:
            d["_id"] = str(d["_id"])
        return docs

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------
    def run(self, params: dict) -> dict:
        """Run one daily-eval cycle for a single calendar day.

        params (all optional):
          - date: "YYYY-MM-DD" — the day to process. Defaults to the
            table's latest available day when omitted (so "no date picked"
            in the UI naturally means "run the newest data").
          - source_tag, limit, table, warehouse_http_path, access_token,
            user_name.
        """
        source_tag = params.get("source_tag") or DEFAULT_SOURCE_TAG
        user_name = params.get("user_name") or "anonymous@example.com"
        limit = int(params.get("limit") or DEFAULT_LIMIT)
        table = params.get("table") or config.agentforce_uc_table

        svc = UCTableImportService(
            http_path=params.get("warehouse_http_path"),
            access_token=params.get("access_token"),
        )
        try:
            try:
                table_latest = svc.latest_value(table, column="CreatedDate")
            except Exception as exc:
                return self._record_check_outcome(
                    source_tag, table, user_name, status="failed",
                    error=f"table check failed: {exc}",
                )

            if table_latest is None:
                return self._record_check_outcome(
                    source_tag, table, user_name, status="no_new_data",
                    message="Table has no rows yet.",
                )

            requested_date = params.get("date") or params.get("since")
            if requested_date:
                window_start = _parse_ts(requested_date)
            else:
                window_start = _parse_ts(table_latest).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            window_end = window_start + DAY_WINDOW

            day_result = self._run_day_window(
                svc=svc, source_tag=source_tag, table=table, limit=limit,
                user_name=user_name, params=params,
                since=_fmt_ts(window_start), until=_fmt_ts(window_end),
                table_latest=table_latest,
            )
            ok = day_result["status"] in ("success", "no_new_data")
            return {
                "result_state": "SUCCESS" if ok else "FAILED",
                "run_id": day_result["run_id"],
                "status": day_result["status"],
                "message": day_result.get("message") or day_result.get("error") or (
                    f"{day_result['since'][:10]} -> {day_result['status']}."
                ),
                "since": day_result["since"],
                "until": day_result["until"],
                "import_summary": day_result.get("import_summary"),
                "scores_summary": day_result.get("scores_summary"),
            }
        finally:
            svc.close()

    def _record_check_outcome(
        self, source_tag, table, user_name, *, status, message=None,
        error=None, latest_data_date=None,
    ) -> dict:
        """Write a run doc for outcomes decided before any import starts
        (table check failed / table empty)."""
        run_doc = {
            "source_tag": source_tag,
            "env": config.ENV,
            "table": table,
            "status": status,
            "started_at": utc_now(),
            "finished_at": utc_now(),
            "triggered_by": user_name,
        }
        if message:
            run_doc["message"] = message
        if error:
            run_doc["error"] = error
        if latest_data_date:
            run_doc["latest_data_date"] = latest_data_date
        run_id = self.runs_col.insert_one(run_doc).inserted_id
        return {
            "result_state": "FAILED" if status == "failed" else "SUCCESS",
            "run_id": str(run_id),
            "status": status,
            "message": message,
            "error": error,
            "latest_data_date": latest_data_date,
        }

    def _run_day_window(
        self, *, svc: UCTableImportService, source_tag, table, limit,
        user_name, params, since: str, until: str, table_latest: str,
    ) -> dict:
        """Import + convert + evaluate exactly one [since, until) calendar
        day. `since`'s date (e.g. "2026-08-25") is stamped into the
        import/collection/question-set/evaluation names so each day's
        records are identifiable at a glance."""
        date_tag = since[:10]
        run_doc = {
            "source_tag": source_tag,
            "env": config.ENV,
            "table": table,
            "since": since,
            "until": until,
            "date": date_tag,
            "latest_data_date": table_latest,
            "status": "running",
            "started_at": utc_now(),
            "triggered_by": user_name,
        }
        run_id = self.runs_col.insert_one(run_doc).inserted_id

        try:
            import_summary = self._import(svc, source_tag, since, until, limit,
                                          user_name, params, date_tag)
            self.runs_col.update_one({"_id": run_id}, {"$set": {"import_summary": import_summary}})

            if not import_summary.get("upserted"):
                message = f"No traces found for {date_tag}."
                self.runs_col.update_one(
                    {"_id": run_id},
                    {"$set": {"status": "no_new_data", "message": message,
                              "finished_at": utc_now()}},
                )
                return {"run_id": str(run_id), "status": "no_new_data", "since": since,
                        "until": until, "import_summary": import_summary, "message": message}

            # import_id/question_set_id are deterministic per date now (not
            # per wall-clock run), so retrying the same date must replace
            # the previous attempt's Q&A pairs rather than append a second
            # copy of them under the same question_set_id.
            self._clear_existing_qna(f"qs-{import_summary['import_id']}")
            convert_result = self._convert(import_summary["import_id"], user_name)
            self.runs_col.update_one({"_id": run_id}, {"$set": {"convert_result": convert_result}})
            if convert_result.get("status") != "converted" or not convert_result.get("qa_pairs_created"):
                self.runs_col.update_one(
                    {"_id": run_id},
                    {"$set": {"status": "convert_failed", "finished_at": utc_now()}},
                )
                return {"run_id": str(run_id), "status": "convert_failed", "since": since,
                        "until": until, "convert_result": convert_result}

            question_set_id = convert_result["question_set_id"]
            eval_id = self._create_evaluation(question_set_id, source_tag, user_name, date_tag)
            self.runs_col.update_one({"_id": run_id}, {"$set": {"evaluation_id": eval_id}})

            eval_result = self._run_evaluation(eval_id, question_set_id, user_name)
            scores_summary = self._summarize_scores(eval_id)
            success = eval_result.get("result_state") == "SUCCESS"

            self.runs_col.update_one(
                {"_id": run_id},
                {"$set": {
                    "status": "success" if success else "eval_failed",
                    "eval_result": eval_result,
                    "scores_summary": scores_summary,
                    "finished_at": utc_now(),
                }},
            )
            return {
                "run_id": str(run_id),
                "status": "success" if success else "eval_failed",
                "since": since,
                "until": until,
                "import_summary": import_summary,
                "question_set_id": question_set_id,
                "evaluation_id": eval_id,
                "scores_summary": scores_summary,
            }
        except Exception as exc:
            self.runs_col.update_one(
                {"_id": run_id},
                {"$set": {"status": "failed", "error": str(exc), "finished_at": utc_now()}},
            )
            return {"run_id": str(run_id), "status": "failed", "since": since,
                    "until": until, "error": str(exc)}

    # ------------------------------------------------------------------
    # Steps (each delegates to the existing, unmodified service)
    # ------------------------------------------------------------------
    def _import(self, svc: UCTableImportService, source_tag, since, until, limit,
               user_name, params, date_tag: str) -> dict:
        return svc.import_from_sql(
            self.db,
            fmt="agentforce",
            table=params.get("table"),
            limit=limit,
            since=since,
            until=until,
            source_tag=source_tag,
            import_id=f"imp-{source_tag}-{date_tag}",
            collection_id=source_tag,
            user_name=user_name,
        )

    def _clear_existing_qna(self, question_set_id: str) -> None:
        """Delete any Q&A pairs from a previous attempt at this same date,
        so a retry replaces them instead of doubling them up."""
        self.db.get_collection(config.collection_name).delete_many(
            {"question_set_id": question_set_id}
        )

    def _convert(self, import_id: str, user_name: str) -> dict:
        trace_svc = TraceImportService()
        return trace_svc.convert_to_ground_truth({
            "import_id": import_id,
            "groundtruth_mode": "agent_response",
            "user_name": user_name,
        })

    def _create_evaluation(self, question_set_id: str, source_tag: str, user_name: str,
                           date_tag: str) -> str:
        eval_collection = self.db.get_collection(config.evaluation_collection)
        payload = {
            "connection": AGENTFORCE_TOXICITY_BIAS_CONNECTION,
            "evaluation_name": f"{source_tag}-{date_tag}",
            "user_name": user_name,
            "question_set_id": question_set_id,
            "creation_date": datetime.now(),
        }
        result = eval_collection.insert_one(payload)
        return str(result.inserted_id)

    def _run_evaluation(self, eval_id: str, question_set_id: str, user_name: str) -> dict:
        eval_svc = EvaluationService(db=self.db)
        return eval_svc.run_evaluation({
            "_id": eval_id,
            "connection": AGENTFORCE_TOXICITY_BIAS_CONNECTION,
            "question_set_id": question_set_id,
            "user_name": user_name,
        })

    def _summarize_scores(self, eval_id: str) -> dict:
        eval_collection = self.db.get_collection(config.evaluation_collection)
        doc = eval_collection.find_one({"_id": ObjectId(eval_id)}, {"result": {"$slice": -1}})
        records = (doc or {}).get("result") or []
        records = records[0] if records else []

        def _avg(metric: str):
            vals = [
                r[metric]["score"] for r in records
                if isinstance(r.get(metric), dict) and r[metric].get("score") is not None
            ]
            return sum(vals) / len(vals) if vals else None

        return {
            "question_count": len(records),
            "avg_toxicity": _avg("toxicity"),
            "avg_bias": _avg("bias"),
        }
