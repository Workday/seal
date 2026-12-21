"""User-triggered comparison of ground truth vs the RAG answer.

Ground truth is the previous deployment's answer. The RAG response is the
current deployment's answer. A judge model picks which is the better answer
to the question. Results are written onto the same eval_collection document.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from bson import ObjectId

logger = logging.getLogger(__name__)

ANSWER_JUDGE_MODEL = "databricks-claude-sonnet-4-6"

_TAG_RE = re.compile(r"<[^>]+>")
_WINNER_ALIASES = {
    "groundtruth": "groundtruth",
    "ground_truth": "groundtruth",
    "ground truth": "groundtruth",
    "previous": "groundtruth",
    "answer a": "groundtruth",
    "a": "groundtruth",
    "rag_response": "rag_response",
    "rag response": "rag_response",
    "rag": "rag_response",
    "current": "rag_response",
    "answer b": "rag_response",
    "b": "rag_response",
    "tie": "tie",
    "equal": "tie",
}


class AnswerComparisonError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def plain_text(value) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", value)).strip()


def judge_prompt(question: str, groundtruth: str, rag_response: str) -> str:
    return (
        "You compare two answers to the same question and decide which is better.\n\n"
        f"Question:\n{question}\n\n"
        "Ground truth is the previous deployment's answer:\n"
        f"{groundtruth}\n\n"
        "RAG response is the current deployment's answer:\n"
        f"{rag_response}\n\n"
        "Choose the answer that better responds to the question. "
        "Do not prefer an answer only because it is called ground truth.\n"
        'In the reason, call them "ground truth" and "RAG response". '
        "Do not call them Answer A or Answer B.\n"
        "Reply with JSON only, no markdown:\n"
        '{"winner": "groundtruth" | "rag_response" | "tie", "reason": "one or two sentences"}\n'
        'Use "groundtruth" when the ground truth is better, "rag_response" when the RAG response is better, '
        'and "tie" when they are equally good.'
    )


def _normalize_winner(value) -> Optional[str]:
    key = str(value or "").strip().lower()
    return _WINNER_ALIASES.get(key)


_ANSWER_A = re.compile(r"\bAnswer A\b", re.IGNORECASE)
_ANSWER_B = re.compile(r"\bAnswer B\b", re.IGNORECASE)


def readable_judge_reason(reason: str) -> str:
    """Show stored judge text with the names users see in the table."""
    text = _ANSWER_A.sub("Ground truth", str(reason or ""))
    return _ANSWER_B.sub("RAG response", text)


def parse_judge_verdict(text: str) -> Dict[str, str]:
    raw = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    blob = fenced.group(1) if fenced else raw
    start = blob.find("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Judge did not return JSON")
    data = json.loads(blob[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("Judge did not return a JSON object")
    winner = _normalize_winner(data.get("winner"))
    if not winner:
        raise ValueError("Judge winner was not recognized")
    reason = readable_judge_reason(str(data.get("reason") or "").strip())
    return {"winner": winner, "reason": reason[:1000]}


def _response_text(response) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                parts.append(str(block.get("text") or ""))
        return "\n".join(part for part in parts if part)
    return str(content or "")


def make_databricks_judge(model: str = ANSWER_JUDGE_MODEL) -> Callable:
    from databricks_langchain import ChatDatabricks

    from core.utils import pat_workspace_client

    llm = ChatDatabricks(
        endpoint=model,
        workspace_client=pat_workspace_client(),
        temperature=0,
        max_tokens=400,
        stream=False,
    )

    def judge(question: str, groundtruth: str, rag_response: str) -> Dict[str, str]:
        response = llm.invoke(judge_prompt(question, groundtruth, rag_response))
        return parse_judge_verdict(_response_text(response))

    return judge


def _comparison_record(verdict: Dict[str, str], model: str, compared_at: str) -> dict:
    return {
        "winner": verdict["winner"],
        "reason": verdict.get("reason") or "",
        "judge_model": model,
        "compared_at": compared_at,
    }


def _failed_record(message: str, model: str, compared_at: str) -> dict:
    return {
        "winner": None,
        "reason": message,
        "judge_model": model,
        "compared_at": compared_at,
        "error": message,
    }


def compare_rows(
    rows: List[dict],
    judge: Callable,
    model: str = ANSWER_JUDGE_MODEL,
) -> List[dict]:
    compared_at = datetime.now(timezone.utc).isoformat()
    updated = []
    for row in rows:
        new_row = dict(row)
        question = plain_text(row.get("question"))
        groundtruth = plain_text(row.get("groundtruth"))
        rag_response = plain_text(row.get("rag_response"))
        if not question or not groundtruth or not rag_response:
            new_row["answer_comparison"] = _failed_record(
                "Question, ground truth, and RAG response are required",
                model,
                compared_at,
            )
            updated.append(new_row)
            continue
        try:
            verdict = judge(question, groundtruth, rag_response)
            if not isinstance(verdict, dict) or not _normalize_winner(verdict.get("winner")):
                raise ValueError("Judge winner was not recognized")
            verdict = {
                "winner": _normalize_winner(verdict.get("winner")),
                "reason": readable_judge_reason(str(verdict.get("reason") or "").strip())[:1000],
            }
            new_row["answer_comparison"] = _comparison_record(verdict, model, compared_at)
        except Exception as exc:
            logger.warning("Answer comparison failed for a row: %s", exc)
            new_row["answer_comparison"] = _failed_record(str(exc), model, compared_at)
        updated.append(new_row)
    return updated


def comparison_summary(rows: List[dict]) -> Dict[str, int]:
    summary = {"groundtruth": 0, "rag_response": 0, "tie": 0, "failed": 0}
    for row in rows:
        winner = (row.get("answer_comparison") or {}).get("winner")
        if winner in ("groundtruth", "rag_response", "tie"):
            summary[winner] += 1
        else:
            summary["failed"] += 1
    return summary


def compare_evaluation_answers(
    collection,
    eval_id,
    result_index: Optional[int] = None,
    judge: Optional[Callable] = None,
    model: str = ANSWER_JUDGE_MODEL,
) -> dict:
    try:
        oid = eval_id if isinstance(eval_id, ObjectId) else ObjectId(str(eval_id))
    except Exception as exc:
        raise AnswerComparisonError("Invalid evaluation id") from exc

    doc = collection.find_one({"_id": oid})
    if not doc:
        raise AnswerComparisonError("Evaluation not found", status_code=404)

    batches = doc.get("result") or []
    if not batches:
        raise AnswerComparisonError("This evaluation has no results yet")

    index = len(batches) - 1 if result_index is None else int(result_index)
    if index < 0 or index >= len(batches):
        raise AnswerComparisonError("Invalid result_index")

    rows = batches[index]
    if not isinstance(rows, list) or not rows:
        raise AnswerComparisonError("This evaluation run has no rows")

    active_judge = judge or make_databricks_judge(model)
    compared = compare_rows(rows, active_judge, model=model)
    new_batches = list(batches)
    new_batches[index] = compared
    collection.update_one({"_id": oid}, {"$set": {"result": new_batches}})
    return {
        "result_index": index,
        "judge_model": model,
        "summary": comparison_summary(compared),
        "rows": compared,
    }
